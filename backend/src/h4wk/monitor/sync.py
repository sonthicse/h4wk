"""Điều phối ba lịch bằng nguồn do caller cung cấp, không giữ kết nối khi thu."""

from datetime import datetime

from sqlalchemy import Engine, inspect, text

from h4wk.monitor.comments import MonitorComments
from h4wk.monitor.schedule import MonitorSchedule, sync_video_due
from h4wk.monitor.statistics import MonitorStatistics


def set_channel_active(engine: Engine, channel_id: str, active: bool, now: datetime) -> bool:
    """Đổi đồng thời trạng thái kênh và lịch, không gọi nguồn hoặc bỏ claim đang chạy."""
    if not inspect(engine).has_table("monitor_channels"):
        return False
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("A timezone-aware datetime is required")
    params = {"id": channel_id, "active": active, "now": now.timestamp()}
    with engine.begin() as conn:
        updated = conn.execute(
            text("UPDATE monitor_channels SET active=:active WHERE channel_id=:id"), params
        )
        if not updated.rowcount:
            return False
        conn.execute(
            text("""UPDATE monitor_schedules SET active=:active,
                next_at=CASE WHEN :active THEN :now ELSE next_at END
                WHERE channel_id=:id AND active != :active"""),
            params,
        )
    return True


def _ensure_channels(engine: Engine, now: datetime) -> None:
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        conn.execute(
            text("""CREATE TABLE IF NOT EXISTS monitor_channels (
            channel_id TEXT PRIMARY KEY, active INTEGER NOT NULL DEFAULT 1,
            initialized INTEGER NOT NULL DEFAULT 0, initial_limit INTEGER, tracking_since REAL)""")
        )
        columns = {row.name for row in conn.execute(text("PRAGMA table_info(monitor_channels)"))}
        if "initial_limit" not in columns:
            conn.execute(text("ALTER TABLE monitor_channels ADD COLUMN initial_limit INTEGER"))
        if "tracking_since" not in columns:
            conn.execute(text("ALTER TABLE monitor_channels ADD COLUMN tracking_since REAL"))
            if inspect(conn).has_table("jobs"):
                # shortcut: Job đầu chỉ gần đúng; dùng mốc đăng ký nếu có lịch sử nhập kênh.
                conn.execute(
                    text("""UPDATE monitor_channels SET tracking_since = (
                        SELECT CAST(strftime('%s', substr(min(created_at), 1, 19)) AS INTEGER)
                        FROM jobs
                        WHERE jobs."trigger" = 'system:monitor:' || monitor_channels.channel_id
                          AND operation = 'collect'
                    ) WHERE initialized = 1""")
                )
            conn.execute(
                text("""UPDATE monitor_channels SET tracking_since = :now
                    WHERE initialized = 1 AND tracking_since IS NULL"""),
                {"now": now.timestamp()},
            )
        conn.execute(
            text("""CREATE TABLE IF NOT EXISTS monitor_known_videos (
            channel_id TEXT NOT NULL, video_id TEXT NOT NULL,
            PRIMARY KEY(channel_id, video_id))""")
        )


def register_channel(
    engine: Engine, channel_id: str, intervals: dict[str, int], initial_limit: int, now: datetime
) -> bool:
    """Đăng ký kênh và ba lịch trong cùng giao dịch, không gọi nguồn thu."""
    schedule = MonitorSchedule(engine)
    MonitorStatistics(engine)
    _ensure_channels(engine, now)
    with engine.begin() as conn:
        inserted = conn.execute(
            text("""INSERT INTO monitor_channels(channel_id, initial_limit, tracking_since)
                VALUES (:id, :limit, :since) ON CONFLICT(channel_id) DO NOTHING"""),
            {"id": channel_id, "limit": initial_limit, "since": now.timestamp()},
        )
        if not inserted.rowcount:
            return False
        schedule.configure(channel_id, intervals, now, connection=conn)
    return True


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
        _ensure_channels(engine, now())

    def _discover(self, channel_id, list_videos, metadata):
        params = {"id": channel_id}
        lookup = text("""SELECT active, initialized, initial_limit, tracking_since
            FROM monitor_channels WHERE channel_id=:id""")
        with self.engine.connect() as conn:
            channel = conn.execute(lookup, params).first()
            if (
                not channel
                or not channel.active
                or (channel.initial_limit is None and not channel.initialized)
            ):
                return
            known = set(
                conn.execute(
                    text("SELECT video_id FROM monitor_known_videos WHERE channel_id=:id"), params
                ).scalars()
            )

        ids = list(dict.fromkeys(list_videos(channel_id)))
        if any(not isinstance(item, str) or not item.strip() for item in ids):
            raise ValueError("Video IDs must be non-empty strings")
        candidates, errors = [], []
        for index, video_id in enumerate(ids):
            if video_id in known:
                continue
            if not channel.initialized:
                candidates.append((video_id, index < channel.initial_limit))
                continue
            try:
                video, _ = metadata(video_id)
                if video.id != video_id or video.channel_id != channel_id:
                    raise ValueError("Video metadata mismatch")
                if video.published_at is not None:
                    candidates.append(
                        (video_id, video.published_at.timestamp() >= channel.tracking_since)
                    )
            except Exception as exc:
                errors.append(exc)

        jobs = []
        with self.engine.begin() as conn:
            if conn.execute(lookup, params).first() != channel:
                return
            for video_id, collect in candidates:
                inserted = conn.execute(
                    text("""INSERT INTO monitor_known_videos VALUES (:channel, :video)
                    ON CONFLICT DO NOTHING RETURNING video_id"""),
                    {"channel": channel_id, "video": video_id},
                ).first()
                if inserted and collect:
                    jobs.append(self.create_job(conn, channel_id, video_id))
            if not channel.initialized:
                conn.execute(
                    text("""UPDATE monitor_channels SET initialized=1,
                        tracking_since=COALESCE(tracking_since, :now) WHERE channel_id=:id"""),
                    {**params, "now": self.now().timestamp()},
                )
        for job_id in jobs:
            self.dispatch(job_id)
        if errors:
            raise ExceptionGroup("Monitor video metadata failed", errors)

    def add_channel(self, channel_id, intervals, initial_limit):
        if (
            not isinstance(channel_id, str)
            or not channel_id.strip()
            or type(initial_limit) is not int
            or initial_limit < 0
        ):
            raise ValueError("A channel and non-negative initial limit are required")
        now = self.now()
        self.schedule.configure(channel_id, intervals, now)
        with self.engine.begin() as conn:
            conn.execute(
                text("""INSERT INTO monitor_channels (channel_id, initial_limit, tracking_since)
                    VALUES (:id, :limit, :since) ON CONFLICT(channel_id) DO UPDATE SET
                    initial_limit=excluded.initial_limit, tracking_since=excluded.tracking_since
                    WHERE monitor_channels.initialized=0
                      AND monitor_channels.initial_limit IS NULL"""),
                {"id": channel_id, "limit": initial_limit, "since": now.timestamp()},
            )
        if not self.source_factory:
            self._discover(channel_id, self.list_videos, self.metadata)

    def archive(self, channel_id):
        set_channel_active(self.engine, channel_id, False, self.now())

    def restore(self, channel_id):
        set_channel_active(self.engine, channel_id, True, self.now())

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
                    self._discover(claim.channel_id, list_videos, collect_metadata)
                else:
                    if claim.kind == "statistics":
                        try:
                            channel, source = channel_statistics(claim.channel_id)
                            if channel.id != claim.channel_id:
                                raise ValueError("Channel ID mismatch")
                            self.statistics.save_channel(channel, source, self.now())
                        except Exception as exc:
                            errors.append(exc)
                    for video in saved_videos(claim.channel_id):
                        try:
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
                                result = result.model_copy(
                                    update={"published_at": video.published_at}
                                )
                                self.statistics.save_video(result, source, self.now())
                        except Exception as exc:
                            errors.append(exc)
                self.schedule.complete(claim, max(cutoff, self.now()))
            except Exception as exc:
                self.schedule.complete(claim, max(cutoff, self.now()))
                errors.append(exc)
        if len(errors) == 1:
            raise errors[0]
        if errors:
            raise ExceptionGroup("Monitor schedules failed", errors)
