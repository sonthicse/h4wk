import json
import re
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ValidationError

from h4wk.alerts import service as alerts
from h4wk.analysis.models import AnalysisFinding, AnalysisResult
from h4wk.api.alerts import ActorDep
from h4wk.api.jobs import Job
from h4wk.collectors.models import Cap, Channel, Comment, Normalized, Transcript, Video
from h4wk.core import ai_settings, audit
from h4wk.core.config import data_dir
from h4wk.core.db import get_engine
from h4wk.core.types import VN_TZ, CaptureTs, Contract, NonNegInt, VnDatetime
from h4wk.evidence.catalog import Changed, RunCatalog
from h4wk.evidence.models import FileEntry, Manifest
from h4wk.evidence.run_view import read_run_evidence
from h4wk.evidence.writer import list_captures, sha256_file
from h4wk.jobs import pipeline
from h4wk.jobs.run_result import apply_result, discard_result
from h4wk.media.run import RunEvidence
from h4wk.media.timeline import Timeline
from h4wk.monitor.comments import comment_version, observed_comments

router = APIRouter(prefix="/api/videos", tags=["videos"])
catalog_router = APIRouter(prefix="/api/video-catalog", tags=["video-catalog"])


class CatalogVideo(Contract):
    id: str
    title: str
    channel_id: str | None
    published_at: VnDatetime | None
    current_run_id: str | None
    version: NonNegInt


class CatalogCapture(Contract):
    capture: CaptureTs


class CatalogRun(Contract):
    id: str
    capture: CaptureTs
    status: str
    base_version: NonNegInt
    model: str
    question: str
    incomplete: bool


class CatalogPage(Contract):
    items: list[CatalogVideo]


class CatalogDetail(Contract):
    video: CatalogVideo
    captures: list[CatalogCapture]
    runs: list[CatalogRun]
    latest_run: CatalogRun | None


def _project(model: type[Contract], row: dict) -> Contract:
    return model.model_validate({key: row[key] for key in model.model_fields})


@catalog_router.get("")
def list_catalog_videos(
    offset: int = Query(0, ge=0, le=2**63 - 1),
    limit: int = Query(50, ge=1, le=100),
    channel_id: str | None = None,
) -> CatalogPage:
    catalog = RunCatalog(get_engine(), data_dir())
    return CatalogPage(
        items=[
            _project(CatalogVideo, row)
            for row in catalog.list_videos(offset=offset, limit=limit, channel_id=channel_id)
        ]
    )


@catalog_router.get("/{video_id}")
def get_catalog_video(
    video_id: str,
    capture_offset: int = Query(0, ge=0, le=2**63 - 1),
    run_offset: int = Query(0, ge=0, le=2**63 - 1),
    limit: int = Query(50, ge=1, le=100),
) -> CatalogDetail:
    catalog = RunCatalog(get_engine(), data_dir())
    video = catalog.get_video(video_id)
    if video is None:
        raise _not_found()
    latest = catalog.latest_run(video_id)
    return CatalogDetail(
        video=_project(CatalogVideo, video),
        latest_run=_project(CatalogRun, latest) if latest else None,
        captures=[
            _project(CatalogCapture, row)
            for row in catalog.list_captures(video_id, limit=limit, offset=capture_offset)
        ],
        runs=[
            _project(CatalogRun, row)
            for row in catalog.list_runs(video_id, limit=limit, offset=run_offset)
        ],
    )


class RunAnalysisView(Contract):
    run_id: str
    findings: list[AnalysisFinding]
    question_version: str
    finding_keys: list[str]


class RunComparisonSide(Contract):
    run: CatalogRun
    models: list[str]
    finished_at: VnDatetime | None
    input_tokens: NonNegInt | None
    output_tokens: NonNegInt | None
    finding_count: NonNegInt


class RunFindingChange(Contract):
    before: AnalysisFinding | None
    after: AnalysisFinding | None


class RunComparison(Contract):
    current: RunComparisonSide | None
    draft: RunComparisonSide
    changes: list[RunFindingChange]
    unchanged: NonNegInt


_RUN_PROXY = "proxy_720p.mp4"


class CatalogRunDetail(Contract):
    has_video: bool
    run: CatalogRun
    evidence: RunEvidence
    analysis: RunAnalysisView
    comments: list[Comment]
    video: Video


@catalog_router.get(
    "/{video_id}/runs/{run_id}",
    responses={
        404: {"description": "Run not found"},
        409: {"description": "Run evidence unavailable"},
    },
)
def get_catalog_run(video_id: str, run_id: str) -> CatalogRunDetail:
    catalog, row = _published_run(video_id, run_id)
    try:
        view = read_run_evidence(catalog, video_id, run_id)
    except ValueError:
        raise HTTPException(status.HTTP_409_CONFLICT, "Run evidence is unavailable") from None
    return CatalogRunDetail(
        has_video=_RUN_PROXY in json.loads(row["files"]),
        run=_project(CatalogRun, row),
        evidence=view.evidence,
        analysis=RunAnalysisView(
            run_id=view.analysis.run_id,
            findings=view.analysis.findings,
            question_version=view.analysis.question_version,
            finding_keys=[finding.input.key for finding in view.analysis.findings],
        ),
        comments=view.comments,
        video=view.video,
    )


def _comparison_side(catalog: RunCatalog, row: dict, result: AnalysisResult) -> RunComparisonSide:
    def total(name: str) -> int | None:
        values = [
            usage.get(name)
            for call in result.calls
            if isinstance((usage := call.get("usage")), dict)
        ]
        known = [value for value in values if type(value) is int and value >= 0]
        return sum(known) if known else None

    path = catalog.root / "videos" / row["video_id"] / "runs" / row["id"] / "analysis.json"
    # ponytail: Run cũ chưa có mốc công bố trong DB; dùng mtime của kết quả đã lưu.
    finished = datetime.fromtimestamp(path.stat().st_mtime, VN_TZ)
    return RunComparisonSide(
        run=_project(CatalogRun, row),
        models=sorted(
            {
                model
                for call in result.calls
                if isinstance((model := call.get("model")), str) and model
            }
        ),
        finished_at=finished,
        input_tokens=total("input_tokens"),
        output_tokens=total("output_tokens"),
        finding_count=len(result.findings),
    )


@catalog_router.get(
    "/{video_id}/runs/{run_id}/comparison",
    responses={
        404: {"description": "Run not found"},
        409: {"description": "Comparison unavailable"},
    },
)
def compare_catalog_run(video_id: str, run_id: str) -> RunComparison:
    catalog, draft_row = _published_run(video_id, run_id)
    if draft_row["status"] not in ("draft", "partial"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Run is no longer a draft")
    video = catalog.get_video(video_id)
    if video is None:
        raise _not_found("video")
    current_id = video["current_run_id"]
    current = None
    before = {}
    try:
        draft_result = AnalysisResult.model_validate_json(
            catalog.read_run_file(run_id, "analysis.json", video_id=video_id)
        )
        if draft_result.run_id != run_id:
            raise ValueError("Draft identity mismatch")
        draft = _comparison_side(catalog, draft_row, draft_result)
        if current_id is not None:
            current_row = catalog.get_run(video_id, current_id)
            if current_row is None or current_row["status"] != "applied":
                raise ValueError("Current run unavailable")
            result = AnalysisResult.model_validate_json(
                catalog.read_run_file(current_id, "analysis.json", video_id=video_id)
            )
            if result.run_id != current_id:
                raise ValueError("Current run identity mismatch")
            current = _comparison_side(catalog, current_row, result)
            before = {item.input.key: item for item in result.findings}
    except (OSError, ValueError):
        raise HTTPException(status.HTTP_409_CONFLICT, "Run comparison is unavailable") from None
    after = {item.input.key: item for item in draft_result.findings}

    def changed(prior: AnalysisFinding, item: AnalysisFinding) -> bool:
        return prior.input.severity != item.input.severity or (
            {ref.id: ref for ref in prior.evidence} != {ref.id: ref for ref in item.evidence}
        )

    changes = [
        *[
            RunFindingChange(before=None, after=item)
            for key, item in after.items()
            if key not in before
        ],
        *[
            RunFindingChange(before=item, after=None)
            for key, item in before.items()
            if key not in after and not draft_row["incomplete"]
        ],
        *[
            RunFindingChange(before=before[key], after=item)
            for key, item in after.items()
            if key in before and changed(before[key], item)
        ],
    ]
    return RunComparison(
        current=current,
        draft=draft,
        changes=changes,
        unchanged=sum(
            key in before and not changed(before[key], item) for key, item in after.items()
        ),
    )


def _published_run(video_id: str, run_id: str) -> tuple[RunCatalog, dict]:
    catalog = RunCatalog(get_engine(), data_dir())
    row = catalog.get_run(video_id, run_id)
    if row is None:
        raise _not_found("run")
    if row["status"] not in ("draft", "partial", "applied", "discarded"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Run evidence is unavailable")
    return catalog, row


@catalog_router.get(
    "/{video_id}/runs/{run_id}/media",
    response_class=FileResponse,
    responses={200: {"content": {"video/mp4": {}}}, 206: {"description": "Partial video"}},
)
def get_run_media(video_id: str, run_id: str) -> FileResponse:
    catalog, row = _published_run(video_id, run_id)
    entry = json.loads(row["files"]).get(_RUN_PROXY)
    if entry is None:
        raise _not_found("run video")
    root = catalog.root / "videos" / video_id / "runs" / run_id
    path = root / _RUN_PROXY
    try:
        expected = FileEntry.model_validate(entry)
        stat = path.stat()
        # ponytail: Kiểm tra checksum mỗi yêu cầu Range; chỉ cache khi có số đo I/O.
        if (
            root.resolve() != root
            or path.resolve() != path
            or not path.is_file()
            or stat.st_size != expected.bytes
            or sha256_file(path) != expected.sha256
        ):
            raise ValueError("Invalid run video")
    except (OSError, ValueError):
        raise HTTPException(status.HTTP_409_CONFLICT, "Run video is unavailable") from None
    return FileResponse(
        path,
        stat_result=stat,
        media_type="video/mp4",
        headers={"Cache-Control": "private, no-store"},
    )


class SavedMedia(Contract):
    evidence: RunEvidence
    speech_to_text: Transcript | None


def _media_evidence(catalog: RunCatalog, video_id: str, row: dict, refs: dict) -> RunEvidence:
    run_id = row["id"]
    evidence = RunEvidence.model_validate_json(
        catalog.read_media_file(video_id, run_id, "evidence.json", refs)
    )
    if (evidence.video_id, evidence.run_id, evidence.capture) != (video_id, run_id, row["capture"]):
        raise ValueError("Invalid evidence identity")
    return evidence


@catalog_router.get("/{video_id}/media-evidence")
def get_saved_media(video_id: str) -> SavedMedia | None:
    catalog = RunCatalog(get_engine(), data_dir())
    for row in catalog.media_runs(video_id):
        try:
            refs = catalog.media_refs(video_id, row)
            if not refs:
                continue
            evidence = _media_evidence(catalog, video_id, row, refs)
            stt_path = "transcripts/stt.vi.json"
            stt = (
                Transcript.model_validate_json(
                    catalog.read_media_file(video_id, row["id"], stt_path, refs)
                )
                if stt_path in refs
                else None
            )
            return SavedMedia(evidence=evidence, speech_to_text=stt)
        except (OSError, ValueError):
            raise HTTPException(status.HTTP_409_CONFLICT, "Saved media is unavailable") from None
    return None


@catalog_router.get(
    "/{video_id}/runs/{run_id}/image",
    response_class=Response,
    responses={200: {"content": {"image/jpeg": {}, "image/png": {}, "image/webp": {}}}},
)
def get_run_image(
    video_id: str, run_id: str, evidence_id: str = Query(min_length=1, max_length=2048)
) -> Response:
    catalog = RunCatalog(get_engine(), data_dir())
    row = catalog.get_run(video_id, run_id)
    if row is None:
        raise _not_found("run")
    try:
        refs = catalog.media_refs(video_id, row)
        if not refs:
            raise ValueError("Missing media manifest")
        evidence = _media_evidence(catalog, video_id, row, refs)
        item = next((item for item in evidence.items if item.id == evidence_id), None)
        if item is None or item.kind == "speech":
            raise _not_found("run image")
        mime = {
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".webp": "image/webp",
        }.get(Path(item.frame).suffix.lower())
        if mime is None:
            raise _not_found("run image")
        if item.start is None:
            content = catalog.read_capture_image(video_id, row["capture"], item.frame)
        else:
            content = catalog.read_media_file(video_id, run_id, item.frame, refs)
    except (OSError, ValueError):
        raise HTTPException(status.HTTP_409_CONFLICT, "Run image is unavailable") from None
    return Response(
        content,
        media_type=mime,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )


class ApplyRunBody(Contract):
    expected_version: NonNegInt


def _draft_run(video_id: str, run_id: str) -> RunCatalog:
    catalog = RunCatalog(get_engine(), data_dir())
    row = catalog.get_run(video_id, run_id)
    if row is None:
        raise _not_found("run")
    if row["status"] not in ("draft", "partial"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Run is no longer a draft")
    return catalog


@catalog_router.post(
    "/{video_id}/runs/{run_id}/apply",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        404: {"description": "Run not found"},
        409: {"description": "Run cannot be applied"},
    },
)
def apply_catalog_run(video_id: str, run_id: str, body: ApplyRunBody, actor: ActorDep) -> None:
    catalog = _draft_run(video_id, run_id)
    try:
        read_run_evidence(catalog, video_id, run_id)
        apply_result(catalog, video_id, run_id, body.expected_version)
    except (Changed, alerts.Changed):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Video, run, comments, or alert changed. Open the latest draft before applying.",
        ) from None
    except ValueError:
        raise HTTPException(status.HTTP_409_CONFLICT, "Run cannot be applied") from None
    audit.log(actor, "run.apply", run_id, {"video_id": video_id})


@catalog_router.post(
    "/{video_id}/runs/{run_id}/discard",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        404: {"description": "Run not found"},
        409: {"description": "Run cannot be discarded"},
    },
)
def discard_catalog_run(video_id: str, run_id: str, actor: ActorDep) -> None:
    catalog = _draft_run(video_id, run_id)
    try:
        discard_result(catalog, run_id)
    except ValueError:
        raise HTTPException(status.HTTP_409_CONFLICT, "Run cannot be discarded") from None
    audit.log(actor, "run.discard", run_id, {"video_id": video_id})


@catalog_router.post(
    "/{video_id}/captures/{capture}/reanalyze",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        404: {"description": "Capture not found"},
        409: {"description": "Capture or AI unavailable"},
    },
)
def reanalyze_catalog_capture(video_id: str, capture: CaptureTs, actor: ActorDep) -> Job:
    if not _VIDEO_ID.fullmatch(video_id):
        raise _not_found("video")
    catalog = RunCatalog(get_engine(), data_dir())
    try:
        catalog.read_capture(video_id, capture)
        manifest_path = catalog.root / "videos" / video_id / "captures" / capture / "manifest.json"
        manifest = Manifest.model_validate_json(manifest_path.read_bytes())
    except (OSError, ValueError) as exc:
        if str(exc) == "Unknown capture":
            raise _not_found("capture") from None
        raise HTTPException(status.HTTP_409_CONFLICT, "Saved capture is unavailable") from None
    settings = ai_settings.load()
    if not any(provider.enabled for provider in settings.providers):
        raise HTTPException(status.HTTP_409_CONFLICT, "Enable an AI provider before reanalyzing")
    job = pipeline.create_job(
        manifest.source_url,
        video_id,
        manifest.level,
        False,
        actor,
        operation="reanalyze",
        capture=capture,
        ai_config=settings.model_dump_json(),
    )
    audit.log(actor, "job.reanalyze", job.id, {"video_id": video_id, "capture": capture})
    pipeline.media(job.id)
    return Job.of(job)


_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_FRAME = re.compile(r"^[0-9]{6,}\.jpg$")


class CaptureSummary(BaseModel):
    id: str
    level: str
    collected_at: VnDatetime
    transcript_kinds: list[str]
    comment_count: int
    keyframe_count: int
    has_media: bool
    has_timeline: bool


class VideoDetail(BaseModel):
    video: Video
    channel: Channel | None
    captures: list[CaptureSummary]


def _not_found(what: str = "video") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")


def _video_dir(video_id: str) -> Path:
    if not _VIDEO_ID.match(video_id):
        raise _not_found()
    d = data_dir() / "videos" / video_id
    if not list_captures(d / "captures"):
        raise _not_found()
    return d


def _captures(d: Path) -> list[str]:
    return list_captures(d / "captures")


def _capture(d: Path, capture: str | None) -> str:
    caps = _captures(d)
    if capture is None:
        return caps[-1]
    if capture not in caps:
        raise _not_found("capture")
    return capture


def _normalized(d: Path, capture: str) -> Normalized | None:
    try:
        path = d / "captures" / capture / "normalized.json"
        return Normalized.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError):
        return None


def _latest_with_video(d: Path) -> tuple[str, Normalized] | None:
    for cap in reversed(_captures(d)):
        n = _normalized(d, cap)
        if n is not None and n.video is not None:
            return cap, n
    return None


def _derived_transcripts(d: Path, capture: str) -> list[Transcript]:
    folder = d / "derived" / capture / "transcripts"
    out = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            out.append(Transcript.model_validate_json(path.read_text(encoding="utf-8")))
        except ValidationError:
            continue
    return out


@router.get("/{video_id}")
def get_video(video_id: str) -> VideoDetail:
    d = _video_dir(video_id)
    found = _latest_with_video(d)
    if found is None:
        raise _not_found()
    _, latest = found
    captures = []
    for cap in _captures(d):
        try:
            manifest = Manifest.model_validate_json(
                (d / "captures" / cap / "manifest.json").read_text(encoding="utf-8")
            )
        except (OSError, ValidationError):
            continue
        n = _normalized(d, cap)
        kinds = [t.kind for t in (n.transcripts if n else [])]
        kinds += [t.kind for t in _derived_transcripts(d, cap) if t.kind not in kinds]
        selected = d / "derived" / cap / "frames" / "selected.json"
        index = d / "derived" / cap / "frames" / "index.json"
        if selected.is_file():
            frames = json.loads(selected.read_text(encoding="utf-8"))
        elif index.is_file():
            frames = json.loads(index.read_text(encoding="utf-8")).get("frames", [])
        else:
            frames = []
        captures.append(
            CaptureSummary(
                id=cap,
                level=manifest.level,
                collected_at=manifest.collected_at,
                transcript_kinds=kinds,
                comment_count=len(n.comments) if n else 0,
                keyframe_count=len(frames),
                has_media=_media_path(d, cap) is not None,
                has_timeline=(d / "derived" / cap / "timeline.json").is_file(),
            )
        )
    assert latest.video is not None
    return VideoDetail(video=latest.video, channel=latest.channel, captures=captures)


def _candidates(d: Path, capture: str | None) -> list[str]:
    return [_capture(d, capture)] if capture else list(reversed(_captures(d)))


def _media_path(d: Path, cap: str, *, original: bool = False) -> Path | None:
    proxy = d / "derived" / cap / "proxy_720p.mp4"
    if not original and proxy.is_file():
        return proxy
    n = _normalized(d, cap)
    for m in n.media if n else []:
        if m.kind == "video" and (d / "captures" / cap / m.file).is_file():
            return d / "captures" / cap / m.file
    return None


@router.get("/{video_id}/timeline")
def get_timeline(video_id: str, capture: str | None = None) -> Timeline:
    d = _video_dir(video_id)
    for cap in _candidates(d, capture):
        path = d / "derived" / cap / "timeline.json"
        if path.is_file():
            return Timeline.model_validate_json(path.read_text(encoding="utf-8"))
    raise _not_found("timeline")


@router.get("/{video_id}/transcripts")
def get_transcripts(video_id: str, capture: str | None = None) -> list[Transcript]:
    d = _video_dir(video_id)
    for cap in _candidates(d, capture):
        n = _normalized(d, cap)
        found = [*(n.transcripts if n else []), *_derived_transcripts(d, cap)]
        if found:
            return found
    return []


@router.get("/{video_id}/comments")
def get_comments(video_id: str, capture: str | None = None) -> list[Comment]:
    d = _video_dir(video_id)
    comments: list[Comment] = []
    for cap in _candidates(d, capture):
        n = _normalized(d, cap)
        if n is not None and Cap.COMMENTS in n.provenance:
            comments = n.comments
            break
    if capture is not None:
        return comments
    current: dict[str, Comment | None] = {comment.id: comment for comment in comments}
    current.update(observed_comments(get_engine(), video_id))
    return [comment for comment in current.values() if comment is not None]


class CommentEvidence(Contract):
    comment: Comment
    parent: Comment | None
    historical: bool
    observed: bool


@router.get("/{video_id}/comment-evidence")
def get_comment_evidence(
    video_id: str,
    evidence_video_id: str,
    comment_id: str,
    version: str,
    kind: str,
    parent_id: str | None = None,
    parent_version: int | None = None,
) -> CommentEvidence:
    if video_id != evidence_video_id:
        raise _not_found("comment evidence")
    engine = get_engine()
    try:
        ref = alerts.CommentRef(
            video_id=video_id,
            comment_id=comment_id,
            version=version,
            kind=kind,
            parent_id=parent_id,
            parent_version=parent_version,
        )
        if ref.kind == "monitor":
            item = comment_version(
                engine,
                video_id,
                comment_id,
                int(version),
                parent_id=ref.parent_id,
                parent_version=ref.parent_version,
            )
            if item is None:
                raise ValueError("Missing comment version")
            comment, parent, historical, observed = item
        else:
            snapshot = {
                c.id: c
                for c in RunCatalog(engine, data_dir()).run_comments(version, video_id=video_id)
            }
            comment = snapshot[comment_id]
            parent = snapshot.get(comment.parent_id) if comment.parent_id else None
            current = observed_comments(engine, video_id)
            live = current.get(comment_id)
            observed = comment_id not in current or live is not None
            historical = True
    except (ValueError, KeyError):
        raise _not_found("comment evidence") from None
    return CommentEvidence(comment=comment, parent=parent, historical=historical, observed=observed)


@router.get("/{video_id}/media", response_class=FileResponse)
def get_media(video_id: str, capture: str | None = None, original: bool = False) -> FileResponse:
    d = _video_dir(video_id)
    for cap in _candidates(d, capture):
        path = _media_path(d, cap, original=original)
        if path is not None:
            return FileResponse(path, media_type=None if original else "video/mp4")
    raise _not_found("media")


@router.get("/{video_id}/frames/{file}", response_class=FileResponse)
def get_frame(video_id: str, file: str, capture: str | None = None) -> FileResponse:
    d = _video_dir(video_id)
    if _FRAME.match(file):
        for cap in _candidates(d, capture):
            path = d / "derived" / cap / "frames" / file
            if path.is_file():
                return FileResponse(path, media_type="image/jpeg")
    raise _not_found("frame")
