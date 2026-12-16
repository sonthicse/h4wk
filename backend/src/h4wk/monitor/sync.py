"""Điều phối ba lịch bằng nguồn do caller cung cấp, không giữ kết nối khi thu."""

from sqlalchemy import text

from h4wk.monitor.comments import MonitorComments
from h4wk.monitor.schedule import MonitorSchedule, sync_video_due
from h4wk.monitor.statistics import MonitorStatistics


class MonitorSync:
    """Producer phải tạo job queued bền vững có operation/step hợp lệ để worker khôi phục.

    Dispatch chạy sau commit; worker phải gọi recovery khi khởi động nếu dispatch thất bại.
    Callback do caller cung cấp nên lớp này không thể kiểm chứng hợp đồng job.
    """

    def __init__(
        self,
        engine,
        now,
        list_videos,
        metadata,
        comments,
        video_statistics,
        channel_statistics,
        create_job,
        dispatch,
        source_factory=None,
    ):
        self.engine, self.now = engine, now
        self.list_videos, self.metadata, self.fetch_comments = list_videos, metadata, comments
        self.video_statistics, self.channel_statistics = video_statistics, channel_statistics
        self.create_job, self.dispatch = create_job, dispatch
        self.source_factory = source_factory
        self.schedule = MonitorSchedule(engine)
        self.comments = MonitorComments(engine)
        self.statistics = MonitorStatistics(engine)
        with engine.begin() as conn:
            conn.execute(
                text("""CREATE TABLE IF NOT EXISTS monitor_channels (
                channel_id TEXT PRIMARY KEY, active INTEGER NOT NULL DEFAULT 1,
                initialized INTEGER NOT NULL DEFAULT 0)""")
            )
            columns = {
                row.name for row in conn.execute(text("PRAGMA table_info(monitor_channels)"))
            }
            if "initial_limit" not in columns:
                conn.execute(text("ALTER TABLE monitor_channels ADD COLUMN initial_limit INTEGER"))
            conn.execute(
                text("""CREATE TABLE IF NOT EXISTS monitor_known_videos (
                channel_id TEXT NOT NULL, video_id TEXT NOT NULL,
                PRIMARY KEY(channel_id, video_id))""")
            )

    def _discover(self, channel_id, list_videos=None):
        source = list_videos if list_videos is not None else self.list_videos
        ids = list(dict.fromkeys(source(channel_id)))
        if any(not isinstance(item, str) or not item.strip() for item in ids):
            raise ValueError("Video IDs must be non-empty strings")
        jobs = []
        with self.engine.begin() as conn:
            channel = conn.execute(
                text(
                    "SELECT active, initialized, initial_limit FROM monitor_channels "
                    "WHERE channel_id=:id"
                ),
                {"id": channel_id},
            ).first()
            if (
                not channel
                or not channel.active
                or (not channel.initialized and channel.initial_limit is None)
            ):
                return
            initializing = not channel.initialized
            for index, video_id in enumerate(ids):
                inserted = conn.execute(
                    text("""INSERT INTO monitor_known_videos VALUES (:channel, :video)
                    ON CONFLICT DO NOTHING RETURNING video_id"""),
                    {"channel": channel_id, "video": video_id},
                ).first()
                if inserted and (
                    not initializing
                    or (channel.initial_limit is not None and index < channel.initial_limit)
                ):
                    jobs.append(self.create_job(conn, channel_id, video_id))
            if initializing:
                conn.execute(
                    text("UPDATE monitor_channels SET initialized=1 WHERE channel_id=:id"),
                    {"id": channel_id},
                )
        for job_id in jobs:
            self.dispatch(job_id)

    def add_channel(self, channel_id, intervals, initial_limit):
        if (
            not isinstance(channel_id, str)
            or not channel_id.strip()
            or type(initial_limit) is not int
            or initial_limit < 0
        ):
            raise ValueError("A channel and non-negative initial limit are required")
        self.schedule.configure(channel_id, intervals, self.now())
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO monitor_channels (channel_id, initial_limit) VALUES (:id, :limit) "
                    "ON CONFLICT(channel_id) DO UPDATE SET initial_limit=excluded.initial_limit "
                    "WHERE monitor_channels.initialized=0 "
                    "AND monitor_channels.initial_limit IS NULL"
                ),
                {"id": channel_id, "limit": initial_limit},
            )
        list_videos = self.list_videos
        if self.source_factory:
            with self.engine.connect() as conn:
                next_at = conn.execute(
                    text(
                        "SELECT next_at FROM monitor_schedules "
                        "WHERE channel_id=:id AND kind='new_videos'"
                    ),
                    {"id": channel_id},
                ).scalar_one()
            collection_id = f"monitor:{channel_id}:new_videos:initial:{next_at:.6f}"
            list_videos = self.source_factory(collection_id).list_videos
        self._discover(channel_id, list_videos)

    def archive(self, channel_id):
        with self.engine.begin() as conn:
            conn.execute(
                text("UPDATE monitor_channels SET active=0 WHERE channel_id=:id"),
                {"id": channel_id},
            )
            conn.execute(
                text("UPDATE monitor_schedules SET active=0 WHERE channel_id=:id"),
                {"id": channel_id},
            )

    def restore(self, channel_id):
        now = self.now().timestamp()
        with self.engine.begin() as conn:
            conn.execute(
                text("UPDATE monitor_channels SET active=1 WHERE channel_id=:id"),
                {"id": channel_id},
            )
            conn.execute(
                text(
                    "UPDATE monitor_schedules SET active=1, next_at=:now "
                    "WHERE channel_id=:id AND active=0"
                ),
                {"id": channel_id, "now": now},
            )

    def run_due(self, saved_videos):
        """Chạy các lịch đến hạn đầu lượt; báo mọi lỗi sau khi xử lý các lịch khác."""
        cutoff = self.now()
        errors = []
        while claim := self.schedule.claim(cutoff):
            try:
                list_videos = self.list_videos
                collect_metadata = self.metadata
                fetch_comments = self.fetch_comments
                video_statistics = self.video_statistics
                channel_statistics = self.channel_statistics
                if self.source_factory:
                    collection_id = f"monitor:{claim.channel_id}:{claim.kind}:{claim.next_at:.6f}"
                    sources = self.source_factory(collection_id)
                    list_videos = sources.list_videos
                    collect_metadata = sources.metadata
                    fetch_comments = sources.comments
                    video_statistics = sources.video_statistics
                    channel_statistics = sources.channel_statistics
                if claim.kind == "new_videos":
                    self._discover(claim.channel_id, list_videos)
                else:
                    if claim.kind == "statistics":
                        channel, source = channel_statistics(claim.channel_id)
                        if channel.id != claim.channel_id:
                            raise ValueError("Channel ID mismatch")
                        self.statistics.save_channel(channel, source, self.now())
                    for video in saved_videos(claim.channel_id):
                        if video.channel_id != claim.channel_id:
                            raise ValueError("Video channel mismatch")
                        if video.published_at is None:
                            video_metadata, _source = collect_metadata(video.id)
                            if (
                                video_metadata.id != video.id
                                or video_metadata.channel_id != claim.channel_id
                            ):
                                raise ValueError("Video metadata mismatch")
                            video = video_metadata
                        if not sync_video_due(video.published_at, self.now()):
                            continue
                        if claim.kind == "comments":
                            for page in fetch_comments(video.id):
                                if page.video_id != video.id:
                                    raise ValueError("Comment video mismatch")
                                self.comments.ingest(page, self.now())
                        else:
                            result, source = video_statistics(video.id)
                            if result.id != video.id or result.channel_id != claim.channel_id:
                                raise ValueError("Video statistics mismatch")
                            result = result.model_copy(update={"published_at": video.published_at})
                            self.statistics.save_video(result, source, self.now())
                self.schedule.complete(claim, max(cutoff, self.now()))
            except Exception as exc:
                self.schedule.complete(claim, max(cutoff, self.now()))
                errors.append(exc)
        if len(errors) == 1:
            raise errors[0]
        if errors:
            raise ExceptionGroup("Monitor schedules failed", errors)
