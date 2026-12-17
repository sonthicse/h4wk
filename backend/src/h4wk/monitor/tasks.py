"""Nối lịch Monitor vào consumer mặc định, không chạy ở tiến trình API."""

from datetime import datetime

from huey import crontab
from sqlalchemy import Connection, inspect

from h4wk.collectors.models import CollectLevel, Video
from h4wk.collectors.orchestrator import Orchestrator
from h4wk.collectors.targets import VIDEO_ID, Target, TargetKind
from h4wk.core.config import data_dir
from h4wk.core.db import JobRow, get_engine
from h4wk.core.ids import new_ulid
from h4wk.core.types import VN_TZ
from h4wk.evidence.catalog import RunCatalog
from h4wk.jobs import pipeline
from h4wk.jobs.queue import huey
from h4wk.monitor.sources import MonitorSources
from h4wk.monitor.sync import MonitorSync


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
