"""Truy vấn trạng thái Monitor đã lưu trong SQLite."""

from datetime import datetime

from sqlalchemy import Engine, bindparam, inspect, text

from h4wk.core.types import VN_TZ
from h4wk.monitor.schedule import KINDS


class MonitorQuery:
    def __init__(self, engine: Engine):
        self.engine = engine

    def _channels(self, conn):
        schema = inspect(conn)
        metadata = schema.has_table("monitor_channel_metadata")
        avatar = metadata and any(
            c["name"] == "avatar_url" for c in schema.get_columns("monitor_channel_metadata")
        )
        statistics = schema.has_table("monitor_statistics")
        catalog = schema.has_table("catalog_videos")
        return (
            "SELECT c.channel_id AS id, c.active, "
            + (
                "m.title, m.handle, m.description, m.joined_at, m.source AS metadata_source, "
                if metadata
                else "NULL AS title, NULL AS handle, NULL AS description, "
                "NULL AS joined_at, NULL AS metadata_source, "
            )
            + ("m.avatar_url, " if avatar else "NULL AS avatar_url, ")
            + ("s.value AS subscriber_count, " if statistics else "NULL AS subscriber_count, ")
            + (
                "(SELECT count(*) FROM catalog_videos v WHERE v.channel_id=c.channel_id) "
                if catalog
                else "0 "
            )
            + "AS workspace_videos FROM monitor_channels c "
            + (
                "LEFT JOIN monitor_channel_metadata m ON m.channel_id=c.channel_id "
                if metadata
                else ""
            )
            + (
                "LEFT JOIN monitor_statistics s ON s.object_id=c.channel_id "
                "AND s.kind='channel' AND s.metric='subscriber_count' "
                if statistics
                else ""
            )
        )

    def list_channels(
        self, *, active: bool, offset: int, limit: int, q: str = ""
    ) -> tuple[list[dict], int]:
        if not inspect(self.engine).has_table("monitor_channels"):
            return [], 0
        with self.engine.connect() as conn:
            source = f"FROM ({self._channels(conn)}) WHERE active=:active "
            if q.strip():
                source += (
                    "AND (instr(lower(id), lower(:q)) > 0 OR "
                    "instr(lower(title), lower(:q)) > 0 OR instr(lower(handle), lower(:q)) > 0) "
                )
            params = {"active": active, "q": q.strip(), "limit": limit, "offset": offset}
            total = conn.execute(text("SELECT count(*) " + source), params).scalar_one()
            rows = conn.execute(
                text(
                    "SELECT id, active, title, handle, avatar_url, "
                    "subscriber_count, workspace_videos "
                    + source
                    + "ORDER BY lower(COALESCE(title, id)), id LIMIT :limit OFFSET :offset"
                ),
                params,
            ).mappings()
            return ([{**row, "active": bool(row["active"])} for row in rows], total)

    def video_statistics(self, video_ids: list[str]) -> dict[str, dict]:
        if not video_ids or not inspect(self.engine).has_table("monitor_statistics"):
            return {}
        with self.engine.connect() as conn:
            rows = conn.execute(
                text("""SELECT object_id, metric, value, source, observed_at
                    FROM monitor_statistics WHERE kind='video' AND object_id IN :ids""").bindparams(
                    bindparam("ids", expanding=True)
                ),
                {"ids": video_ids},
            )
            result: dict[str, dict] = {}
            for row in rows:
                result.setdefault(row.object_id, {})[row.metric] = {
                    "value": row.value,
                    "source": row.source,
                    "observed_at": datetime.fromtimestamp(row.observed_at, VN_TZ),
                }
            return result

    def get_channel(self, channel_id: str) -> dict | None:
        if not inspect(self.engine).has_table("monitor_channels"):
            return None
        with self.engine.connect() as conn:
            channel = (
                conn.execute(
                    text(f"SELECT * FROM ({self._channels(conn)}) WHERE id=:id"),
                    {"id": channel_id},
                )
                .mappings()
                .first()
            )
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
            **channel,
            "active": bool(channel["active"]),
            "schedules": [by_kind[kind] for kind in KINDS if kind in by_kind],
            "subscribers": {
                "value": stats.value,
                "source": stats.source,
                "observed_at": datetime.fromtimestamp(stats.observed_at, VN_TZ),
            }
            if stats
            else None,
        }
