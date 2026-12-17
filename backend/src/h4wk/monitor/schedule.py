"""Lịch SQLite độc lập; khôi phục chỉ khi các worker cũ đã dừng."""

from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import Connection, Engine, inspect, text

KINDS = ("new_videos", "comments", "statistics")


def update_interval(engine: Engine, channel_id: str, kind: str, seconds: int) -> bool:
    """Giữ hạn và claim hiện tại; lượt hoàn tất kế tiếp sẽ dùng chu kỳ mới."""
    if kind not in KINDS or type(seconds) is not int or not 1 <= seconds <= 2**31 - 1:
        raise ValueError("Invalid schedule interval")
    schema = inspect(engine)
    if not all(schema.has_table(table) for table in ("monitor_channels", "monitor_schedules")):
        return False
    with engine.begin() as conn:
        result = conn.execute(
            text("""UPDATE monitor_schedules SET interval_seconds=:seconds
                WHERE channel_id=:id AND kind=:kind AND EXISTS (
                    SELECT 1 FROM monitor_channels WHERE channel_id=:id
                )"""),
            {"id": channel_id, "kind": kind, "seconds": seconds},
        )
        return result.rowcount == 1


def _timestamp(value: datetime) -> float:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("A timezone-aware datetime is required")
    return value.timestamp()


def sync_video_due(published_at: datetime | None, now: datetime) -> bool:
    """Thiếu ngày đăng cần lấy metadata trước khi quyết định đồng bộ."""
    current = _timestamp(now)
    if published_at is None:
        return False
    published = _timestamp(published_at)
    return published <= current < published + timedelta(days=7).total_seconds()


@dataclass(frozen=True)
class Claim:
    channel_id: str
    kind: str
    token: str
    next_at: float


class MonitorSchedule:
    def __init__(self, engine: Engine):
        self.engine = engine
        with engine.begin() as conn:
            conn.execute(
                text("""
                CREATE TABLE IF NOT EXISTS monitor_schedules (
                    channel_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    interval_seconds INTEGER NOT NULL CHECK (interval_seconds > 0),
                    next_at REAL NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    claim_token TEXT,
                    PRIMARY KEY (channel_id, kind)
                )
            """)
            )

    def configure(
        self,
        channel_id: str,
        intervals: dict[str, int],
        now: datetime,
        *,
        connection: Connection | None = None,
    ) -> None:
        if (
            not channel_id
            or set(intervals) != set(KINDS)
            or any(
                not isinstance(v, int) or isinstance(v, bool) or v <= 0 for v in intervals.values()
            )
        ):
            raise ValueError("A channel and three positive intervals are required")
        timestamp = _timestamp(now)
        with self.engine.begin() if connection is None else nullcontext(connection) as conn:
            for kind in KINDS:
                conn.execute(
                    text("""
                    INSERT INTO monitor_schedules (channel_id, kind, interval_seconds, next_at)
                    VALUES (:channel, :kind, :interval, :now)
                    ON CONFLICT(channel_id, kind) DO UPDATE SET interval_seconds = :interval
                """),
                    {
                        "channel": channel_id,
                        "kind": kind,
                        "interval": intervals[kind],
                        "now": timestamp,
                    },
                )

    def claim(self, now: datetime) -> Claim | None:
        timestamp = _timestamp(now)
        token = uuid4().hex
        with self.engine.begin() as conn:
            row = conn.execute(
                text("""
                UPDATE monitor_schedules SET claim_token = :token
                WHERE rowid = (
                    SELECT rowid FROM monitor_schedules
                    WHERE active = 1 AND claim_token IS NULL AND next_at <= :now
                    ORDER BY next_at, channel_id, CASE kind
                        WHEN 'new_videos' THEN 0 WHEN 'comments' THEN 1 ELSE 2 END
                    LIMIT 1
                ) AND active = 1 AND claim_token IS NULL
                RETURNING channel_id, kind, next_at
            """),
                {"token": token, "now": timestamp},
            ).first()
        return Claim(row[0], row[1], token, row[2]) if row else None

    def complete(self, claim: Claim, finished_at: datetime) -> bool:
        with self.engine.begin() as conn:
            result = conn.execute(
                text("""
                UPDATE monitor_schedules
                SET claim_token = NULL, next_at = :finished + interval_seconds
                WHERE channel_id = :channel AND kind = :kind AND claim_token = :token
            """),
                {
                    "finished": _timestamp(finished_at),
                    "channel": claim.channel_id,
                    "kind": claim.kind,
                    "token": claim.token,
                },
            )
            return result.rowcount == 1

    def release(self, claim: Claim) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text("""UPDATE monitor_schedules SET claim_token=NULL
                WHERE channel_id=:channel AND kind=:kind AND claim_token=:token"""),
                {"channel": claim.channel_id, "kind": claim.kind, "token": claim.token},
            )

    def archive(self, channel_id: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text("""
                UPDATE monitor_schedules SET active = 0
                WHERE channel_id = :channel
            """),
                {"channel": channel_id},
            )

    def restore(self, channel_id: str, now: datetime) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text("""
                UPDATE monitor_schedules SET active = 1, next_at = :now
                WHERE channel_id = :channel AND active = 0
            """),
                {"channel": channel_id, "now": _timestamp(now)},
            )

    def recover(self, now: datetime) -> None:
        """Bỏ claim cũ sau khi chắc chắn không còn worker thuộc tiến trình trước."""
        _timestamp(now)
        with self.engine.begin() as conn:
            conn.execute(text("UPDATE monitor_schedules SET claim_token = NULL"))
