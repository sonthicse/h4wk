"""Queries de doc trang thai Monitor da luu trong SQLite."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import Engine, inspect, text

from h4wk.monitor.schedule import KINDS

VN_TZ = timezone(timedelta(hours=7))


class MonitorQuery:
    def __init__(self, engine: Engine):
        self.engine = engine

    def list_channels(self, *, active: bool, offset: int, limit: int) -> tuple[list[dict], int]:
        if not inspect(self.engine).has_table("monitor_channels"):
            return [], 0
        with self.engine.connect() as conn:
            total = conn.execute(
                text("SELECT count(*) FROM monitor_channels WHERE active=:active"),
                {"active": active},
            ).scalar_one()
            rows = conn.execute(
                text("""SELECT channel_id, active FROM monitor_channels WHERE active=:active
                    ORDER BY channel_id LIMIT :limit OFFSET :offset"""),
                {"active": active, "limit": limit, "offset": offset},
            )
            return ([{"id": row.channel_id, "active": bool(row.active)} for row in rows], total)

    def get_channel(self, channel_id: str) -> dict | None:
        if not inspect(self.engine).has_table("monitor_channels"):
            return None
        with self.engine.connect() as conn:
            channel = conn.execute(
                text("SELECT channel_id, active FROM monitor_channels WHERE channel_id=:id"),
                {"id": channel_id},
            ).first()
            if channel is None:
                return None
            schedules = conn.execute(
                text("""SELECT kind, interval_seconds, next_at, claim_token FROM monitor_schedules
                    WHERE channel_id=:id ORDER BY CASE kind WHEN 'new_videos' THEN 0
                    WHEN 'comments' THEN 1 ELSE 2 END"""),
                {"id": channel_id},
            )
            by_kind = {
                row.kind: {
                    "kind": row.kind,
                    "interval_seconds": row.interval_seconds,
                    "next_at": datetime.fromtimestamp(row.next_at, VN_TZ),
                    "running": row.claim_token is not None,
                }
                for row in schedules
            }
            stats = conn.execute(
                text("""SELECT value, source, observed_at FROM monitor_statistics
                    WHERE kind='channel' AND object_id=:id AND metric='subscriber_count'"""),
                {"id": channel_id},
            ).first()
        return {
            "id": channel.channel_id,
            "active": bool(channel.active),
            "schedules": [by_kind[kind] for kind in KINDS if kind in by_kind],
            "subscribers": {
                "value": stats.value,
                "source": stats.source,
                "observed_at": datetime.fromtimestamp(stats.observed_at, VN_TZ),
            }
            if stats
            else None,
        }
