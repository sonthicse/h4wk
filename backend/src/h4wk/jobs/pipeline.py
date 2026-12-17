import fcntl
import json
import logging
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
from pydantic import TypeAdapter
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Field, Session, SQLModel, select

from h4wk.analysis import faces, refimages, runner, verdict
from h4wk.analysis.models import AnalysisResult, EntityHit, Finding
from h4wk.analysis.providers import ProviderFailure
from h4wk.collectors.base import QuotaExceeded
from h4wk.collectors.models import CollectLevel, Normalized
from h4wk.collectors.orchestrator import Orchestrator
from h4wk.collectors.targets import Target, TargetKind, parse_target
from h4wk.core import ai_settings, audit, events
from h4wk.core.config import data_dir
from h4wk.core.db import FindingRow, JobRow, finding_row, get_engine
from h4wk.core.entities import REF_FILE, load_entities, refs_dir, snapshot_entities
from h4wk.core.ids import new_ulid
from h4wk.core.settings import load_sources
from h4wk.core.types import VN_TZ
from h4wk.evidence.catalog import RunCatalog
from h4wk.evidence.models import Manifest, Trigger
from h4wk.evidence.run_view import read_run_evidence
from h4wk.evidence.writer import CAPTURE_TS_FORMAT, list_captures
from h4wk.jobs import journal, lanes
from h4wk.jobs.queue import huey, huey_gpu
from h4wk.jobs.run_analysis import analyze_run, read_verified_run
from h4wk.jobs.run_media import run_media
from h4wk.jobs.run_result import publish_result
from h4wk.media import ocr, stt, transcripts
from h4wk.media.enrich import enrich
from h4wk.media.keyframes import Keyframe, extract_keyframes, select_keyframes, write_selected
from h4wk.media.timeline import Timeline

_stt_worker = stt.SttWorker(stt.MODEL)
_ref_embedder = refimages.DinoEmbedder()
logger = logging.getLogger(__name__)

RECENT = timedelta(minutes=10)


def _now() -> datetime:
    return datetime.now(VN_TZ)


class PlaylistJob(SQLModel, table=True):
    __tablename__ = "playlist_job"
    collection_id: str = Field(primary_key=True)
    video_id: str = Field(primary_key=True)
    job_id: str
    dispatched: bool = False


def create_job(
    target: str,
    video_id: str,
    level: str,
    force: bool,
    trigger: str,
    *,
    collection_id: str | None = None,
    operation: str | None = None,
    capture: str | None = None,
    ai_config: str | None = None,
) -> JobRow:
    engine = get_engine()
    if collection_id:
        PlaylistJob.__table__.create(engine, checkfirst=True)
        with Session(engine) as session:
            link = session.get(PlaylistJob, (collection_id, video_id))
            if link:
                job = session.get(JobRow, link.job_id)
                assert job is not None
                return job
    now = _now()
    v2_reanalyze = operation == "reanalyze" and ai_config is not None
    job = JobRow(
        id=f"j_{new_ulid()}",
        target=target,
        video_id=video_id,
        level=level,
        force=force,
        trigger=trigger,
        operation=operation or ("recollect" if force else "collect"),
        capture=capture,
        ai_config=ai_config,
        step="media"
        if v2_reanalyze
        else "analyze"
        if operation in ("analyze", "reanalyze")
        else None,
        progress=40 if v2_reanalyze else 70 if operation in ("analyze", "reanalyze") else 0,
        created_at=now,
        updated_at=now,
    )
    with Session(engine) as s:
        s.add(job)
        if collection_id:
            s.add(PlaylistJob(collection_id=collection_id, video_id=video_id, job_id=job.id))
        try:
            s.commit()
        except IntegrityError:
            s.rollback()
            if not collection_id:
                raise
            link = s.get(PlaylistJob, (collection_id, video_id))
            if link is None:
                raise
            existing = s.get(JobRow, link.job_id)
            assert existing is not None
            return existing
        s.refresh(job)
    return job


def _update(job_id: str, **fields: object) -> JobRow:
    with Session(get_engine()) as s:
        job = s.get(JobRow, job_id)
        assert job is not None
        for k, v in fields.items():
            setattr(job, k, v)
        job.updated_at = _now()
        s.add(job)
        s.commit()
        s.refresh(job)
        return job


@contextmanager
def job_lock(job_id: str):
    path = data_dir() / "locks" / f"job-{job_id}.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            try:
                yield True
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)


def _journal(job_id: str, step: journal.Step, state: journal.State, **fields) -> None:
    try:
        journal.append_event(get_engine(), job_id, step, state, **fields)
    except Exception:
        # Không đổi kết quả phân tích nếu bảng nhật ký tạm thời không ghi được.
        logger.exception("Could not record job event for %s", job_id)


def _stage(step: journal.Step, progress: int, operations: tuple[str, ...]):
    def decorate(fn):
        @wraps(fn)
        def run(job_id: str):
            with job_lock(job_id) as acquired:
                if not acquired:
                    return
                with Session(get_engine()) as session:
                    condition = JobRow.step.is_(None) if step == "collect" else JobRow.step == step
                    if step == "collect":
                        condition = condition | (JobRow.step == "collect")
                    result = session.execute(
                        update(JobRow)
                        .where(
                            JobRow.id == job_id,
                            JobRow.status == "queued",
                            JobRow.operation.in_(operations),
                            condition,
                        )
                        .values(status="running", step=step, progress=progress, updated_at=_now())
                    )
                    session.commit()
                    if result.rowcount != 1:
                        return
                    job = session.get(JobRow, job_id)
                    assert job is not None
                    logged_step = (
                        "reanalyze" if step == "analyze" and job.operation == "reanalyze" else step
                    )
                _journal(job_id, logged_step, "started")
                next_task = fn(job_id)
                with Session(get_engine()) as session:
                    updated = session.get(JobRow, job_id)
                    completed = updated is not None and updated.status in ("queued", "done")
                if completed:
                    _journal(job_id, logged_step, "completed")
            if next_task:
                next_task(job_id)

        return run

    return decorate


def _video_dir(job: JobRow) -> Path:
    return data_dir() / "videos" / job.video_id


def _event(job: JobRow, kind: events.EventKind, message: str) -> None:
    watch = job.trigger.removeprefix(_WATCH) if job.trigger.startswith(_WATCH) else None
    events.record(kind, message, video_id=job.video_id, job_id=job.id, watch_item=watch)


_WATCH = "system:watchlist:"


def _trigger(job: JobRow) -> Trigger:
    if job.trigger.startswith(_WATCH):
        return Trigger(
            type="watchlist", watch_item=job.trigger.removeprefix(_WATCH), event="new_video"
        )
    if job.trigger.startswith("system:monitor:"):
        return Trigger(
            type="watchlist",
            watch_item=job.trigger.removeprefix("system:monitor:"),
            event="new_video",
        )
    return Trigger(type="manual")


def _next_in_lane(job: JobRow) -> None:
    if job.trigger.startswith(_WATCH):
        lanes.fill(job.trigger)


def _log_ai_attempts(job: JobRow, attempts: list[dict], *, succeeded: bool) -> None:
    step = "reanalyze" if job.operation == "reanalyze" else "analyze"
    for i, attempt in enumerate(attempts):
        provider = attempt.get("provider")
        if provider not in ("jev", "onejev"):
            continue
        calls = attempt.get("calls") or [{}]
        for j, call in enumerate(calls):
            final_call = j == len(calls) - 1
            last_attempt = i == len(attempts) - 1
            if succeeded and last_attempt and final_call:
                _journal(job.id, step, "completed", provider=provider)
                continue
            code = call.get("status")
            reason = (
                "rate_limited"
                if code == 429
                else "provider_unavailable"
                if code is None or code >= 500
                else "invalid_response"
            )
            _journal(
                job.id,
                step,
                "failed" if last_attempt and final_call else "retry",
                provider=provider,
                error_code=reason,
            )


def _fail(job_id: str, step: str, e: Exception) -> None:
    job = _update(job_id, status="failed", error=f"{step}: {e}")
    logged_step = (
        "reanalyze"
        if step == "analyze" and job.operation == "reanalyze"
        else step
        if step in ("collect", "analyze")
        else "media"
    )
    if isinstance(e, ProviderFailure):
        _log_ai_attempts(job, e.attempts, succeeded=False)
    reason = (
        "provider_unavailable"
        if isinstance(e, ProviderFailure)
        else "quota_exceeded"
        if isinstance(e, (AnalysisQuotaError, QuotaExceeded))
        else "timeout"
        if isinstance(e, TimeoutError)
        else "invalid_response"
        if isinstance(e, ValueError)
        else "unknown"
    )
    _journal(job_id, logged_step, "failed", error_code=reason)
    _event(job, "job_failed", f"Job failed for video {job.video_id} at {step}")
    audit.log(job.trigger, "job.run", job.id, {"step": step, "error": str(e)}, status="error")
    _next_in_lane(job)


def _recent_capture(job: JobRow) -> str | None:
    caps = list_captures(_video_dir(job) / "captures")
    if not caps:
        return None
    at = datetime.strptime(caps[-1], CAPTURE_TS_FORMAT).replace(tzinfo=VN_TZ)
    if _now() - at >= RECENT:
        return None
    manifest = Manifest.model_validate_json(
        (_video_dir(job) / "captures" / caps[-1] / "manifest.json").read_bytes()
    )
    return caps[-1] if manifest.level == job.level else None


def playlist_video_ids(playlist_id: str, *, collection_id: str | None = None) -> list[str]:
    cfg = load_sources()
    ids = Orchestrator.from_config(root=data_dir()).list_video_ids(
        Target(TargetKind.PLAYLIST, playlist_id), collection_id=collection_id
    )
    return ids[: cfg.collect.playlist_max_videos]


def playlist_job_dispatched(collection_id: str, video_id: str) -> bool:
    with Session(get_engine()) as session:
        link = session.get(PlaylistJob, (collection_id, video_id))
        assert link is not None
        job = session.get(JobRow, link.job_id)
        assert job is not None
        return link.dispatched or job.status != "queued"


def dispatch_playlist_job(collection_id: str, video_id: str, job_id: str) -> bool:
    path = data_dir() / "locks" / f"playlist-job-{job_id}.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if playlist_job_dispatched(collection_id, video_id):
            return False
        start(job_id)
        mark_playlist_job_dispatched(collection_id, video_id)
        return True


def mark_playlist_job_dispatched(collection_id: str, video_id: str) -> None:
    with Session(get_engine()) as session:
        link = session.get(PlaylistJob, (collection_id, video_id))
        assert link is not None
        link.dispatched = True
        session.add(link)
        session.commit()


def start(job_id: str) -> None:
    collect(job_id)


@huey.task()
@_stage("collect", 5, ("collect", "recollect"))
def collect(job_id: str):
    with Session(get_engine()) as session:
        job = session.get(JobRow, job_id)
        assert job is not None
    try:
        capture = None if job.force else _recent_capture(job)
        if capture is None:
            now = _now()
            if (_video_dir(job) / "captures" / now.strftime(CAPTURE_TS_FORMAT)).exists():
                time.sleep(1 - now.microsecond / 1_000_000)
            orch = Orchestrator.from_config(root=data_dir())
            path = orch.collect(
                parse_target(job.target),
                CollectLevel(job.level),
                collector=job.trigger,
                trigger=_trigger(job),
                collection_id=job.id,
            )
            capture = path.name
            n = Normalized.model_validate_json((path / "normalized.json").read_text("utf-8"))
            manifest = Manifest.model_validate_json((path / "manifest.json").read_bytes())
            for source in manifest.sources:
                if source.provider not in (
                    "youtube_api",
                    "ytdlp",
                    "supadata",
                    "transcriptapi",
                    "apify",
                ):
                    continue
                if source.status == "ok":
                    _journal(job_id, "collect", "completed", provider=source.provider)
                elif source.status in ("failed", "blocked", "quota_exceeded", "not_found"):
                    reason = (
                        "quota_exceeded"
                        if source.status == "quota_exceeded"
                        else "provider_unavailable"
                    )
                    _journal(
                        job_id, "collect", "failed", provider=source.provider, error_code=reason
                    )
            if n.video is None:
                raise RuntimeError(f"no source returned video metadata (capture {capture})")
        if job.trigger.startswith("system:monitor:"):
            RunCatalog(get_engine(), data_dir()).register_capture(
                _video_dir(job) / "captures" / capture
            )
    except Exception as e:
        _fail(job_id, "collect", e)
        return
    _update(job_id, status="queued", step="media", capture=capture, progress=40)
    return media


def _select_frames(
    job: JobRow, out: Path, candidates: list[Keyframe], lines: list[ocr.OcrLine]
) -> list[Keyframe]:
    texts: dict[str, list[tuple[str, float]]] = {}
    for line in lines:
        texts.setdefault(line.frame, []).append((line.text, line.score))
    try:
        images = [
            cv2.cvtColor(cv2.imread(str(out / f.file)), cv2.COLOR_BGR2RGB) for f in candidates
        ]
        vectors = _ref_embedder.embed(images)
    except Exception as e:
        logger.warning("Frame embedding failed, keeping near-duplicate frames: %s", e)
        audit.log(job.trigger, "media.frames", job.id, {"error": str(e)}, status="error")
        vectors = None
    frames = select_keyframes(candidates, texts, vectors)
    write_selected(out, frames)
    return frames


def _match(
    job: JobRow,
    cap_dir: Path,
    out: Path,
    frames: list[Keyframe],
    thumbnails: list[str],
    timeline: Timeline,
) -> None:
    (out / "ref_hits.json").unlink(missing_ok=True)
    refs = {}
    for entity in load_entities():
        folder = refs_dir(entity.id, "image")
        files = (
            sorted(p for p in folder.glob("*") if REF_FILE.match(p.name)) if folder.is_dir() else []
        )
        if files:
            refs[entity.id] = files
    if not refs:
        return
    images = [(f.file, out / f.file) for f in frames] + [
        (t, cap_dir / t) for t in thumbnails if (cap_dir / t).is_file()
    ]
    try:
        matches = refimages.match_refs(
            images,
            refs,
            _ref_embedder,
            None,
            out / "embeddings.npz",
        )
    except Exception as e:
        logger.warning("Reference image matching failed: %s", e)
        audit.log(job.trigger, "media.match", job.id, {"error": str(e)}, status="error")
        return
    hits = refimages.to_hits(matches, timeline, {f.file: f.t for f in frames})
    content = [h.model_dump(mode="json", by_alias=True) for h in hits]
    (out / "ref_hits.json").write_text(
        json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _faces(job, cap_dir, out, frames, thumbnails, timeline):
    target = out / "face_hits.json"
    target.unlink(missing_ok=True)
    try:
        refs = {
            entity.id: sorted(
                p for p in refs_dir(entity.id, "face").glob("*") if REF_FILE.match(p.name)
            )
            for entity in load_entities()
        }
        refs = {entity: paths for entity, paths in refs.items() if paths}
        if not refs:
            return
        images = [(f.file, out / f.file) for f in frames] + [
            (t, cap_dir / t) for t in thumbnails if (cap_dir / t).is_file()
        ]
        matches = faces.match_faces(images, refs)
        hits = faces.to_hits(matches, timeline, {f.file: f.t for f in frames})
        target.write_text(
            json.dumps([h.model_dump(mode="json", by_alias=True) for h in hits], ensure_ascii=False)
            + "\n",
            encoding="utf-8",
        )
    except Exception as e:
        logger.warning("Face matching failed: %s", e)
        audit.log(job.trigger, "media.face", job.id, {"error": str(e)}, status="error")


@huey_gpu.task()
@_stage("media", 45, ("collect", "recollect", "reanalyze"))
def media(job_id: str):
    with Session(get_engine()) as session:
        job = session.get(JobRow, job_id)
        assert job is not None
    catalog = None
    try:
        cap_dir = _video_dir(job) / "captures" / str(job.capture)
        settings = (
            ai_settings.AISettings.model_validate_json(job.ai_config)
            if job.ai_config
            else ai_settings.load()
        )
        enabled = [p for p in settings.providers if p.enabled]
        # ponytail: Giữ Collect v1 khi chưa bật AI v2; bỏ nhánh cũ khi chuyển hẳn sang v2.
        if enabled:
            if job.run_id is None:
                job = _update(
                    job_id, run_id=f"r_{new_ulid()}", ai_config=settings.model_dump_json()
                )
            catalog = RunCatalog(get_engine(), data_dir())
            saved = catalog.get_run(job.video_id, job.run_id)
            fingerprint = saved["entity_fingerprint"] if saved else snapshot_entities()
            run_media(
                catalog,
                cap_dir,
                job.run_id,
                fingerprint,
                "configured-ai",
                "t012.1",
                {},
                worker=_stt_worker,
            )
            _update(job_id, status="queued", step="analyze", progress=70)
            return reanalyze if job.operation == "reanalyze" else analyze
        if job.operation == "reanalyze":
            raise ValueError("Reanalyze v2 requires an enabled AI provider")
        out = _video_dir(job) / "derived" / str(job.capture)
        out.mkdir(parents=True, exist_ok=True)
        data = Normalized.model_validate_json((cap_dir / "normalized.json").read_bytes())
        frames = []
        source_hash = None
        has_video = any(m.kind == "video" for m in data.media)
        if job.level == CollectLevel.FULL and has_video:
            job = _update(job_id, step="transcribe", progress=48)
            video_file = stt.transcribe_capture(cap_dir, out, _stt_worker)
            manifest = Manifest.model_validate_json((cap_dir / "manifest.json").read_bytes())
            source_hash = manifest.files[video_file].sha256
            job = _update(job_id, step="frames", progress=55)
            frames = extract_keyframes(out)
        timeline = transcripts.read_capture_timeline(cap_dir, out)
        timeline.source_video_sha256 = source_hash
        if job.level == CollectLevel.METADATA:
            transcripts.write_timeline(out / "timeline.json", timeline)
        else:
            job = _update(job_id, step="ocr", progress=60)
            lines = ocr.process_ocr(cap_dir, out)
            thumbnails = list(dict.fromkeys(t.file for t in data.thumbnails if t.file))
            if frames:
                frames = _select_frames(job, out, frames, lines)
                kept = {f.file for f in frames} | set(thumbnails)
                lines = [line for line in lines if line.frame in kept]
            enrich(timeline, out, frames, thumbnails, lines)
            job = _update(job_id, step="match", progress=68)
            _match(job, cap_dir, out, frames, thumbnails, timeline)
            _faces(job, cap_dir, out, frames, thumbnails, timeline)
    except Exception as e:
        if catalog is not None:
            _fail_v2_run(catalog, job)
        _fail(job_id, job.step or "media", e)
        return
    _update(job_id, status="queued", step="analyze", progress=70)
    return analyze


class AnalysisQuotaError(RuntimeError):
    pass


def analyze_capture(video_dir: Path, cap: str, *, reject_quota: bool = False):
    derived = video_dir / "derived" / cap
    timeline = Timeline.model_validate_json((derived / "timeline.json").read_text("utf-8"))
    n = Normalized.model_validate_json(
        (video_dir / "captures" / cap / "normalized.json").read_text("utf-8")
    )
    run_id = f"r_{new_ulid()}"
    ref_hits = []
    for name in ("ref_hits.json", "face_hits.json"):
        path = derived / name
        if path.is_file():
            ref_hits.extend(TypeAdapter(list[EntityHit]).validate_json(path.read_bytes()))
    out = derived / "analysis" / run_id

    def check_quota(error: str | None) -> None:
        if (
            reject_quota
            and error
            and any(word in error.lower() for word in ("quota", "429", "resource_exhausted"))
        ):
            raise AnalysisQuotaError(error)

    def run(target: Path):
        _hits, findings, jev_error = runner.analyze(
            n,
            timeline,
            load_entities(),
            None,
            run_id,
            target,
            use_jev=True,
            extra_hits=ref_hits,
            derived_dir=derived,
            capture_dir=video_dir / "captures" / cap,
        )
        check_quota(jev_error)
        verdict.write(target / "verdict.json", verdict.decide(findings, run_id, timeline))
        return findings, jev_error

    if reject_quota:
        with TemporaryDirectory(prefix=".reanalyze-", dir=derived) as staging:
            target = Path(staging) / run_id
            findings, jev_error = run(target)
            check_quota(jev_error)
            out.parent.mkdir(parents=True, exist_ok=True)
            target.rename(out)
    else:
        findings, jev_error = run(out)
    with Session(get_engine()) as s:
        for f in findings:
            s.add(finding_row(f))
        s.commit()
    return run_id, findings, jev_error


def prepared_capture(video_id: str) -> str | None:
    video = data_dir() / "videos" / video_id
    for cap in reversed(list_captures(video / "captures")):
        if (video / "derived" / cap / "timeline.json").is_file():
            return cap
    return None


def create_reanalyze_job(video_id: str, capture: str, level: str, trigger: str) -> JobRow:
    job = create_job(
        parse_target(video_id).url,
        video_id,
        level,
        False,
        trigger,
        operation="reanalyze",
        capture=capture,
    )
    reanalyze(job.id)
    return job


@huey.task()
@_stage("analyze", 75, ("collect", "recollect", "analyze"))
def analyze(job_id: str) -> None:
    _analyze(job_id, reject_quota=False)


@huey.task()
@_stage("analyze", 75, ("reanalyze",))
def reanalyze(job_id: str) -> None:
    _analyze(job_id, reject_quota=True)


def _fail_v2_run(catalog: RunCatalog, job: JobRow) -> None:
    try:
        run = catalog.get_run(job.video_id, job.run_id)
        if run is not None and run["status"] == "running":
            catalog.finish_run(job.run_id, "failed", [])
    except Exception:
        logger.exception("Could not mark run %s as failed", job.run_id)


def _analyze_v2(job: JobRow, catalog: RunCatalog) -> AnalysisResult:
    run = catalog.get_run(job.video_id, job.run_id)
    if run is None or run["capture"] != job.capture:
        raise ValueError("Unknown analysis run")
    if run["status"] == "draft":
        return read_run_evidence(catalog, job.video_id, job.run_id).analysis
    if run["status"] != "running":
        raise ValueError("Analysis run is not running")
    video_dir = _video_dir(job)
    run_dir = video_dir / "runs" / job.run_id
    capture_dir = video_dir / "captures" / job.capture
    path = run_dir / "analysis.json"
    if path.is_file():
        # Lượt trước có thể đã ghi file nhưng chưa công bố vào catalog.
        read_verified_run(run_dir, capture_dir, catalog)
        result = AnalysisResult.model_validate_json(path.read_bytes())
        if result.run_id != job.run_id:
            raise ValueError("Analysis result does not match run")
    else:
        settings = ai_settings.AISettings.model_validate_json(job.ai_config)
        result = analyze_run(
            catalog,
            capture_dir,
            run_dir,
            run["entity_fingerprint"],
            provider_list=ai_settings.providers(settings),
            embedder=_ref_embedder,
        )
    files = json.loads((run_dir / ".media-files.json").read_text(encoding="utf-8"))
    publish_result(catalog, result, complete=True, media_files=list(files))
    return result


def _analyze(job_id: str, *, reject_quota: bool) -> None:
    with Session(get_engine()) as session:
        job = session.get(JobRow, job_id)
        assert job is not None
    catalog = None
    try:
        cap = str(job.capture)
        if job.ai_config and job.run_id:
            catalog = RunCatalog(get_engine(), data_dir())
            result = _analyze_v2(job, catalog)
            for call in result.calls:
                _log_ai_attempts(job, call.get("attempts", []), succeeded=True)
            run_id, findings, jev_error = result.run_id, result.findings, None
        else:
            run_id, findings, jev_error = analyze_capture(
                _video_dir(job), cap, reject_quota=reject_quota
            )
    except Exception as e:
        if catalog is not None:
            _fail_v2_run(catalog, job)
        _fail(job_id, "analyze", e)
        return
    job = _update(job_id, status="done", step=None, progress=100, run_id=run_id)
    message = f"Processed video {job.video_id}: {len(findings)} findings"
    detail = {"capture": cap, "run_id": run_id, "findings": len(findings)}
    notes = []
    if jev_error:
        short = jev_error[:200] + ("…" if len(jev_error) > 200 else "")
        notes.append(f"Jev analysis skipped: {short}")
        detail["jev_error"] = jev_error
    if notes:
        message += f" ({'; '.join(notes)})"
    _event(job, "job_done", message)
    audit.log(job.trigger, "job.run", job.id, detail)
    _next_in_lane(job)


def _latest_runs(root: Path) -> dict[tuple[str, str], str]:
    latest: dict[tuple[str, str], str] = {}
    for path in root.glob("videos/*/derived/*/analysis/*/findings.json"):
        run = path.parent
        key = (run.parents[3].name, run.parents[1].name)
        latest[key] = max(latest.get(key, ""), run.name)
    return latest


def latest_findings(latest_only: bool = False) -> list[Finding]:
    latest = _latest_runs(data_dir())
    newest: dict[str, str] = {}
    for vid, cap in latest:
        newest[vid] = max(newest.get(vid, ""), cap)
    with Session(get_engine()) as s:
        rows = s.exec(select(FindingRow)).all()
    return [
        Finding.model_validate_json(r.data)
        for r in rows
        if latest.get((r.video_id, r.capture)) == r.run_id
        and (not latest_only or newest[r.video_id] == r.capture)
    ]
