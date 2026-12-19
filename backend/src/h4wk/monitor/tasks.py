"""Nối lịch Monitor vào consumer mặc định, không chạy ở tiến trình API."""

import logging
from datetime import datetime
from functools import partial
from types import SimpleNamespace

from huey import crontab
from sqlalchemy import Connection, inspect

from h4wk.analysis import context, providers, runner
from h4wk.collectors.models import CollectLevel, Comment, Video
from h4wk.collectors.orchestrator import Orchestrator
from h4wk.collectors.targets import VIDEO_ID, Target, TargetKind
from h4wk.core import ai_settings
from h4wk.core.config import data_dir
from h4wk.core.db import JobRow, get_engine
from h4wk.core.entities import load_entities
from h4wk.core.ids import new_ulid
from h4wk.core.types import VN_TZ
from h4wk.evidence.catalog import RunCatalog
from h4wk.evidence.run_view import read_run_evidence
from h4wk.jobs import comment_analysis, pipeline
from h4wk.jobs.queue import huey
from h4wk.monitor.comments import CommentClaim, MonitorComments
from h4wk.monitor.sources import MonitorSources
from h4wk.monitor.sync import MonitorSync

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(VN_TZ)


def _create_job(conn: Connection, channel_id: str, video_id: str) -> str:
    # Ghi cùng giao dịch với monitor_known_videos; không mở một session ghi thứ hai.
    if not VIDEO_ID.fullmatch(video_id):
        raise ValueError("Invalid monitor video ID")
    now = _now()
    job = JobRow(
        id=f"j_{new_ulid()}",
        target=Target(TargetKind.VIDEO, video_id).url,
        video_id=video_id,
        level=CollectLevel.FULL,
        trigger=f"system:monitor:{channel_id}",
        operation="collect",
        created_at=now,
        updated_at=now,
    )
    conn.execute(JobRow.__table__.insert().values(**job.model_dump()))
    return job.id


def _saved_videos(catalog: RunCatalog, channel_id: str):
    # ponytail: Đọc metadata gọn từ catalog, không xác minh lại media mỗi lượt đồng bộ.
    offset = 0
    while rows := catalog.list_videos(channel_id=channel_id, limit=100, offset=offset):
        for row in rows:
            yield Video(
                id=row["id"],
                channel_id=channel_id,
                title=row["title"],
                published_at=row["published_at"],
            )
        offset += len(rows)


@huey.periodic_task(crontab(minute="*"))
def sync_monitor() -> None:
    # Khóa liên tiến trình bao trùm cả lượt; claim còn sót lúc giữ khóa là từ lượt đã dừng.
    with pipeline.job_lock("monitor-periodic") as acquired:
        if not acquired:
            return
        engine = get_engine()
        if not inspect(engine).has_table("monitor_channels"):
            return
        root = data_dir()
        catalog = RunCatalog(engine, root)

        def sources(collection_id: str) -> MonitorSources:
            return MonitorSources(Orchestrator.from_config(root=root), collection_id)

        sync = MonitorSync(
            engine,
            _now,
            None,
            None,
            None,
            None,
            None,
            _create_job,
            pipeline.start,
            source_factory=sources,
        )
        sync.schedule.recover(_now())
        sync.run_due(lambda channel: _saved_videos(catalog, channel))


def _video_candidates(catalog, video_id, entities, cache):
    video = catalog.get_video(video_id)
    run_id = video["current_run_id"] if video else None
    captures = catalog.list_captures(video_id, limit=1, offset=0) if video and not run_id else []
    capture_id = captures[0]["capture"] if captures else None
    key = (video_id, run_id, capture_id)
    if key in cache:
        return cache[key]
    items = [{"text": video["title"]}] if video else []
    matches = {}
    if run_id:
        try:
            current = read_run_evidence(catalog, video_id, run_id)
        except ValueError:
            logger.warning("Current run evidence is unavailable for comment analysis")
        else:
            items.append({"text": current.video.description})
            items.extend(
                {"text": item.text}
                for item in current.evidence.items
                if item.kind in ("speech", "ocr")
            )
            matches = {"run": [f.input.entity for f in current.analysis.findings if f.input.entity]}
    elif capture_id:
        try:
            capture = catalog.read_capture(video_id, capture_id)
        except ValueError:
            logger.warning("Saved description is unavailable for comment analysis")
        else:
            if capture.video:
                items.append({"text": capture.video.description})
    cache[key] = context.candidates(items, entities, matches)
    return cache[key]


def _analyze_comment(catalog: RunCatalog, entities, provider_list, claim: CommentClaim, *, cache):
    comment = Comment(id=claim.comment_id, text=claim.text, parent_id=claim.parent_id)
    parent = (
        Comment(id=claim.parent_id, text=claim.parent_text)
        if claim.parent_id is not None and claim.parent_text is not None
        else None
    )
    candidates = _video_candidates(catalog, claim.video_id, entities, cache)
    run = SimpleNamespace(run_id=f"comment:{claim.video_id}:{claim.comment_id}:{claim.version}")
    try:
        result = runner.analyze_comment_delta(
            run, comment, parent, entities, provider_list, candidates
        )
    except providers.ProviderFailure as exc:
        if any(a.get("paused_until") for a in exc.attempts):
            ai_settings.update_cooldowns(exc.attempts)
            provider_list[:] = ai_settings.providers()
        raise
    paused = [a for call in result.calls for a in call["attempts"] if a.get("paused_until")]
    if paused:
        ai_settings.update_cooldowns(paused)
        provider_list[:] = ai_settings.providers()
    return result


@huey.periodic_task(crontab(minute="*"))
def analyze_comments() -> None:
    # Cùng khóa cho mọi lượt AI, độc lập với khóa đồng bộ Monitor.
    with pipeline.job_lock("monitor-comment-ai") as acquired:
        if not acquired:
            return
        engine = get_engine()
        if not inspect(engine).has_table("monitor_comment_queue"):
            return
        provider_list = ai_settings.providers()
        if not any(p.enabled and not p.paused for p in provider_list):
            return
        store = MonitorComments(engine)
        store.recover()
        catalog = RunCatalog(engine, data_dir())
        analyze = partial(_analyze_comment, catalog, load_entities(), provider_list, cache={})
        # ponytail: Một lô nhỏ mỗi phút; đo backlog trước khi tăng song song.
        for _ in range(20):
            if not any(p.enabled and not p.paused for p in provider_list):
                break
            try:
                if not comment_analysis.process_one(store, analyze, retry_delay=60):
                    break
            except providers.ProviderFailure:
                logger.warning("Monitor comment analysis failed; comment will be retried later")
            except Exception:
                logger.warning("Monitor comment processing failed; comment will be retried later")
