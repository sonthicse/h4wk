"""Chỉ số hiện hành theo từng đối tượng, không lưu chuỗi thời gian."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import Engine, text

from h4wk.collectors.models import Channel, Video
from h4wk.monitor.schedule import sync_video_due


@dataclass(frozen=True)
class Statistic:
    value: int
    source: str
    observed_at: datetime


class MonitorStatistics:
    def __init__(self, engine: Engine):
        self.engine = engine
        with engine.begin() as conn:
            conn.execute(
                text("""
                CREATE TABLE IF NOT EXISTS monitor_statistics (
                    kind TEXT NOT NULL, object_id TEXT NOT NULL, metric TEXT NOT NULL,
                    value INTEGER NOT NULL, source TEXT NOT NULL, observed_at REAL NOT NULL,
                    PRIMARY KEY (kind, object_id, metric)
                )
            """)
            )

            conn.exec_driver_sql("BEGIN IMMEDIATE")
            conn.exec_driver_sql("""CREATE TABLE IF NOT EXISTS monitor_channel_metadata (
                channel_id TEXT PRIMARY KEY, title TEXT NOT NULL, handle TEXT,
                description TEXT NOT NULL, joined_at TEXT, source TEXT NOT NULL,
                observed_at REAL NOT NULL, avatar_url TEXT)""")
            if "avatar_url" not in {
                row[1]
                for row in conn.exec_driver_sql("PRAGMA table_info(monitor_channel_metadata)")
            }:
                conn.exec_driver_sql(
                    "ALTER TABLE monitor_channel_metadata ADD COLUMN avatar_url TEXT"
                )

    def _save(
        self,
        kind: str,
        object_id: str,
        values: Mapping[str, int | None],
        source: str,
        observed_at: datetime,
    ) -> None:
        if (
            not isinstance(object_id, str)
            or not object_id.strip()
            or not isinstance(source, str)
            or not source.strip()
        ):
            raise ValueError("An object ID and source are required")
        if (
            not isinstance(observed_at, datetime)
            or observed_at.tzinfo is None
            or observed_at.utcoffset() is None
        ):
            raise ValueError("A timezone-aware datetime is required")
        if any(
            value is not None and (type(value) is not int or value < 0 or value > 2**63 - 1)
            for value in values.values()
        ):
            raise ValueError("Statistics must be non-negative integers or null")
        with self.engine.begin() as conn:
            for metric, value in values.items():
                if value is None:
                    continue
                conn.execute(
                    text("""
                    INSERT INTO monitor_statistics
                    VALUES (:kind, :id, :metric, :value, :source, :at)
                    ON CONFLICT(kind, object_id, metric) DO UPDATE SET
                        value = excluded.value, source = excluded.source,
                        observed_at = excluded.observed_at
                    WHERE excluded.observed_at > monitor_statistics.observed_at
                """),
                    {
                        "kind": kind,
                        "id": object_id,
                        "metric": metric,
                        "value": value,
                        "source": source,
                        "at": observed_at.timestamp(),
                    },
                )

    def save_channel(self, channel: Channel, source: str, observed_at: datetime) -> None:
        self._save(
            "channel",
            channel.id,
            {"subscriber_count": channel.subscriber_count},
            source,
            observed_at,
        )
        with self.engine.begin() as conn:
            conn.exec_driver_sql(
                """INSERT INTO monitor_channel_metadata
                    (channel_id, title, handle, description, joined_at, source,
                     observed_at, avatar_url)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(channel_id) DO UPDATE SET title=excluded.title,
                    handle=COALESCE(excluded.handle, monitor_channel_metadata.handle),
                    description=excluded.description, joined_at=excluded.joined_at,
                    source=excluded.source, observed_at=excluded.observed_at,
                    avatar_url=COALESCE(excluded.avatar_url, monitor_channel_metadata.avatar_url)
                WHERE excluded.observed_at > monitor_channel_metadata.observed_at""",
                (
                    channel.id,
                    channel.title,
                    channel.handle,
                    channel.description,
                    channel.created_at.isoformat() if channel.created_at else None,
                    source,
                    observed_at.timestamp(),
                    channel.avatar_url,
                ),
            )

    def save_video(
        self,
        video: Video,
        source: str,
        observed_at: datetime,
        *,
        initial: bool = False,
        extra: Mapping[str, int | None] | None = None,
    ) -> None:
        if type(initial) is not bool:
            raise ValueError("initial must be a boolean")
        if extra is not None and (
            not isinstance(extra, Mapping) or set(extra) - {"dislike_count", "share_count"}
        ):
            raise ValueError("Unsupported video statistic")
        if not initial and not sync_video_due(video.published_at, observed_at):
            return
        values = {
            "view_count": video.view_count,
            "like_count": video.like_count,
            "comment_count": video.comment_count,
            "dislike_count": video.dislike_count,
            "share_count": video.share_count,
        }
        values.update(extra or {})
        self._save("video", video.id, values, source, observed_at)

    def _read(self, kind: str, object_id: str) -> dict[str, Statistic]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text("""
                SELECT metric, value, source, observed_at FROM monitor_statistics
                WHERE kind = :kind AND object_id = :id
            """),
                {"kind": kind, "id": object_id},
            )
            return {
                row.metric: Statistic(
                    row.value,
                    row.source,
                    datetime.fromtimestamp(row.observed_at, timezone(timedelta(hours=7))),
                )
                for row in rows
            }

    def channel(self, channel_id: str) -> dict[str, Statistic]:
        return self._read("channel", channel_id)

    def video(self, video_id: str) -> dict[str, Statistic]:
        return self._read("video", video_id)
