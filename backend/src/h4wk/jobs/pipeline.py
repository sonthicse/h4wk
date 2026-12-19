import fcntl
import json
import logging
from contextlib import contextmanager
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Field, Session, SQLModel

from h4wk.analysis import refimages
from h4wk.analysis.models import AnalysisResult
from h4wk.analysis.providers import ProviderFailure
from h4wk.collectors.base import QuotaExceeded
from h4wk.collectors.models import CollectLevel, Normalized
from h4wk.collectors.orchestrator import Orchestrator
from h4wk.collectors.targets import Target, TargetKind, parse_target
from h4wk.core import ai_settings, audit, events
from h4wk.core.config import data_dir
from h4wk.core.db import JobRow, get_engine
from h4wk.core.entities import snapshot_entities
from h4wk.core.ids import new_ulid
from h4wk.core.settings import load_sources
from h4wk.core.types import VN_TZ, Cap
from h4wk.evidence.catalog import Changed, RunCatalog
from h4wk.evidence.models import Manifest, SourceStatus, Trigger
from h4wk.evidence.run_view import read_run_evidence
from h4wk.jobs import journal
from h4wk.jobs.queue import huey, huey_gpu
from h4wk.jobs.run_analysis import analyze_run, read_verified_run
from h4wk.jobs.run_media import run_media
from h4wk.jobs.run_result import apply_result, publish_result
from h4wk.media import stt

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
                            ~JobRow.trigger.startswith("system:watchlist:"),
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
            if step == "collect" and updated and updated.analysis_job_id:
                media(updated.analysis_job_id)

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


class MissingVideoMetadata(RuntimeError):
    pass


def _fail(job_id: str, step: str, e: Exception) -> None:
    message = (
        "no source returned video metadata"
        if isinstance(e, MissingVideoMetadata)
        else "no AI provider succeeded"
        if isinstance(e, ProviderFailure)
        else "job step failed; see recorded errors"
    )
    job = _update(job_id, status="failed", error=f"{step}: {message}")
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
        if isinstance(e, QuotaExceeded)
        else "timeout"
        if isinstance(e, TimeoutError)
        else "invalid_response"
        if isinstance(e, ValueError)
        else "unknown"
    )
    _journal(job_id, logged_step, "failed", error_code=reason)
    _event(job, "job_failed", f"Job failed for video {job.video_id} at {step}")
    audit.log(job.trigger, "job.run", job.id, {"step": step, "error": reason}, status="error")


def _recent_capture(job: JobRow) -> str | None:
    catalog = RunCatalog(get_engine(), data_dir())
    rows = catalog.list_captures(job.video_id, limit=1, offset=0)
    if not rows:
        return None
    capture = rows[0]["capture"]
    try:
        manifest = Manifest.model_validate_json(
            (_video_dir(job) / "captures" / capture / "manifest.json").read_bytes()
        )
        if _now() - manifest.collected_at < RECENT and manifest.level == CollectLevel.FULL:
            catalog.read_capture(job.video_id, capture)
            return capture
    except (OSError, ValueError):
        logger.warning("Recent capture is unavailable for job %s", job.id)
    return None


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
            orch = Orchestrator.from_config(root=data_dir())
            path = orch.collect(
                parse_target(job.target),
                CollectLevel.FULL,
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
                        job_id,
                        "collect",
                        "retry" if source.what in n.provenance else "failed",
                        provider=source.provider,
                        error_code=reason,
                    )
            if n.video is None:
                _update(job_id, capture=capture)
                raise MissingVideoMetadata("No source returned video metadata")
            RunCatalog(get_engine(), data_dir()).register_capture(path)
    except Exception as e:
        _fail(job_id, "collect", e)
        return
    if job.operation == "recollect":
        # Công bố job con và kết thúc job thu trong cùng giao dịch để phục hồi sau restart.
        with Session(get_engine()) as session:
            parent = session.get(JobRow, job_id)
            now = _now()
            child = JobRow(
                id=f"j_{new_ulid()}",
                target=job.target,
                video_id=job.video_id,
                level=job.level,
                trigger=job.trigger,
                operation="analyze",
                capture=capture,
                step="media",
                progress=40,
                created_at=now,
                updated_at=now,
            )
            parent.analysis_job_id = child.id
            parent.capture, parent.status, parent.progress = capture, "done", 100
            parent.updated_at = now
            session.add_all([parent, child])
            session.commit()
        return None
    _update(job_id, status="queued", step="media", capture=capture, progress=40)
    return media


@huey_gpu.task()
@_stage("media", 45, ("collect", "recollect", "reanalyze", "analyze"))
def media(job_id: str):
    with Session(get_engine()) as session:
        job = session.get(JobRow, job_id)
        assert job is not None
    catalog = None
    try:
        cap_dir = _video_dir(job) / "captures" / str(job.capture)
        settings = ai_settings.read_saved(job.ai_config) if job.ai_config else ai_settings.load()
        if job.run_id is None or job.ai_config is None:
            job = _update(job_id, run_id=f"r_{new_ulid()}", ai_config=settings.model_dump_json())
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
    except Exception as e:
        if catalog is not None:
            _fail_v2_run(catalog, job)
        _fail(job_id, job.step or "media", e)
        return
    _update(job_id, status="queued", step="analyze", progress=70)
    return reanalyze if job.operation == "reanalyze" else analyze


@huey.task()
@_stage("analyze", 75, ("collect", "recollect", "analyze"))
def analyze(job_id: str) -> None:
    _analyze(job_id)


@huey.task()
@_stage("analyze", 75, ("reanalyze",))
def reanalyze(job_id: str) -> None:
    _analyze(job_id)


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
    if run["status"] in ("draft", "partial", "applied"):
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
        settings = ai_settings.read_saved(job.ai_config)
        result = analyze_run(
            catalog,
            capture_dir,
            run_dir,
            run["entity_fingerprint"],
            provider_list=ai_settings.providers(settings),
            embedder=_ref_embedder,
        )
    files = json.loads((run_dir / ".media-files.json").read_text(encoding="utf-8"))
    manifest = Manifest.model_validate_json((capture_dir / "manifest.json").read_bytes())
    succeeded = {call.what for call in manifest.sources if call.status == SourceStatus.OK}
    missing = {call.what for call in manifest.sources} - succeeded
    if missing & {Cap.VIDEO_METADATA, Cap.COMMENTS, Cap.THUMBNAILS, Cap.MEDIA, Cap.TRANSCRIPTS}:
        evidence, _ = read_verified_run(run_dir, capture_dir, catalog)
        if any(item.kind == "speech" for item in evidence.items):
            missing.discard(Cap.TRANSCRIPTS)
    if any(
        call.what == Cap.COMMENTS and call.comments_complete is False for call in manifest.sources
    ):
        missing.add(Cap.COMMENTS)
    complete = not missing & {
        Cap.VIDEO_METADATA,
        Cap.COMMENTS,
        Cap.THUMBNAILS,
        Cap.MEDIA,
        Cap.TRANSCRIPTS,
    }
    publish_result(catalog, result, complete=complete, media_files=list(files))
    return result


def _analyze(job_id: str) -> None:
    with Session(get_engine()) as session:
        job = session.get(JobRow, job_id)
        assert job is not None
    catalog = RunCatalog(get_engine(), data_dir())
    try:
        if not job.run_id or not job.ai_config:
            raise ValueError("Restart analysis from the saved capture")
        result = _analyze_v2(job, catalog)
        run = catalog.get_run(job.video_id, result.run_id)
        if (
            job.operation != "reanalyze"
            and run["base_version"] == 0
            and run["status"] in ("draft", "partial")
        ):
            try:
                apply_result(catalog, job.video_id, result.run_id, run["base_version"])
            except Changed:
                # Giữ bản nháp nếu bằng chứng hoặc Alert đã đổi trong lúc phân tích.
                logger.info("Analysis %s was not applied because inputs changed", result.run_id)
        for call in result.calls:
            _log_ai_attempts(job, call.get("attempts", []), succeeded=True)
    except Exception as exc:
        _fail_v2_run(catalog, job)
        _fail(job_id, "analyze", exc)
        return
    job = _update(
        job_id,
        status="done",
        step="analyze",
        progress=100,
        run_id=result.run_id,
        finding_count=len(result.findings),
    )
    _event(job, "job_done", f"Processed video {job.video_id}: {len(result.findings)} findings")
    audit.log(
        job.trigger,
        "job.run",
        job.id,
        {
            "capture": job.capture,
            "run_id": result.run_id,
            "findings": len(result.findings),
        },
    )
