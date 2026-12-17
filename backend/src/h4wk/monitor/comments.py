"""Lưu bình luận và hàng chờ phân tích theo phiên bản nội dung."""

from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4

from sqlalchemy import Connection, Engine, inspect, text

from h4wk.collectors.models import Comment
from h4wk.monitor.schedule import _timestamp


@dataclass(frozen=True)
class CommentPage:
    """Một tập trang đã thu; complete chỉ đúng khi đã đọc hết phạm vi."""

    video_id: str
    source: str
    scope: str
    complete: bool
    comments: list[Comment]


@dataclass(frozen=True)
class CommentClaim:
    video_id: str
    comment_id: str
    version: int
    text: str
    token: str
    parent_id: str | None = None
    parent_text: str | None = None


def observed_comments(engine: Engine, video_id: str) -> dict[str, Comment | None]:
    """Trả cả ID không còn quan sát được để không hiện lại từ bản thu cũ."""
    with engine.connect() as conn:
        if not inspect(conn).has_table("monitor_comments"):
            return {}
        rows = conn.execute(
            text("""SELECT c.comment_id AS id, c.parent_id, c.author_channel_id, c.author_name,
            c.published_at, c.like_count, v.content AS text, c.observed
            FROM monitor_comments c JOIN monitor_comment_versions v
            USING (video_id, comment_id, version)
            WHERE c.video_id=:video ORDER BY c.comment_id"""),
            {"video": video_id},
        ).mappings()
        return {
            row["id"]: Comment.model_validate({k: v for k, v in row.items() if k != "observed"})
            if row["observed"]
            else None
            for row in rows
        }


class MonitorComments:
    def __init__(self, engine: Engine):
        self.engine = engine
        with engine.begin() as conn:
            for statement in (
                """CREATE TABLE IF NOT EXISTS monitor_comments (
                    video_id TEXT NOT NULL, comment_id TEXT NOT NULL,
                    parent_id TEXT, author_channel_id TEXT, author_name TEXT,
                    published_at TEXT, like_count INTEGER, observed INTEGER NOT NULL,
                    version INTEGER NOT NULL, source TEXT NOT NULL, scope TEXT NOT NULL,
                    observed_at REAL NOT NULL, PRIMARY KEY(video_id, comment_id))""",
                """CREATE TABLE IF NOT EXISTS monitor_comment_observations (
                    video_id TEXT NOT NULL, comment_id TEXT NOT NULL, source TEXT NOT NULL,
                    scope TEXT NOT NULL, observed INTEGER NOT NULL, observed_at REAL NOT NULL,
                    PRIMARY KEY(video_id, comment_id, source, scope))""",
                """CREATE TABLE IF NOT EXISTS monitor_comment_scopes (
                    video_id TEXT NOT NULL, source TEXT NOT NULL, scope TEXT NOT NULL,
                    observed_at REAL NOT NULL, PRIMARY KEY(video_id, source, scope))""",
                """CREATE TABLE IF NOT EXISTS monitor_comment_versions (
                    video_id TEXT NOT NULL, comment_id TEXT NOT NULL, version INTEGER NOT NULL,
                    content TEXT NOT NULL, source TEXT NOT NULL, observed_at REAL NOT NULL,
                    PRIMARY KEY(video_id, comment_id, version))""",
                """CREATE TABLE IF NOT EXISTS monitor_comment_queue (
                    video_id TEXT NOT NULL, comment_id TEXT NOT NULL, version INTEGER NOT NULL,
                    claim_token TEXT, PRIMARY KEY(video_id, comment_id))""",
            ):
                conn.execute(text(statement))

    def ingest(self, page: CommentPage, observed_at: datetime) -> None:
        timestamp = _timestamp(observed_at)
        ids = [item.id for item in page.comments]
        if not page.video_id or not page.source or not page.scope or len(ids) != len(set(ids)):
            raise ValueError("A video, source, scope and unique comment IDs are required")
        with self.engine.begin() as conn:
            scope_params = {
                "video": page.video_id,
                "source": page.source,
                "scope": page.scope,
                "time": timestamp,
            }
            accepted = conn.execute(
                text("""INSERT INTO monitor_comment_scopes
                (video_id, source, scope, observed_at) VALUES (:video, :source, :scope, :time)
                ON CONFLICT(video_id, source, scope) DO UPDATE SET observed_at=excluded.observed_at
                WHERE excluded.observed_at >= monitor_comment_scopes.observed_at
                RETURNING observed_at"""),
                scope_params,
            ).first()
            if accepted is None:
                return
            for item in page.comments:
                conn.execute(
                    text("""INSERT INTO monitor_comment_observations
                    (video_id, comment_id, source, scope, observed, observed_at)
                    VALUES (:video, :id, :source, :scope, 1, :time)
                    ON CONFLICT(video_id, comment_id, source, scope) DO UPDATE SET
                    observed=1, observed_at=excluded.observed_at
                    WHERE excluded.observed_at >= monitor_comment_observations.observed_at"""),
                    {**scope_params, "id": item.id},
                )
                params = {"video": page.video_id, "id": item.id}
                old = conn.execute(
                    text("""SELECT c.version, v.content, c.observed_at
                    FROM monitor_comments c JOIN monitor_comment_versions v
                    ON v.video_id=c.video_id AND v.comment_id=c.comment_id AND v.version=c.version
                    WHERE c.video_id=:video AND c.comment_id=:id"""),
                    params,
                ).first()
                if old and old.observed_at > timestamp:
                    continue
                changed = old is None or old.content != item.text
                version = (old.version + 1 if changed else old.version) if old else 1
                params.update(
                    {
                        "parent": item.parent_id,
                        "author_id": item.author_channel_id,
                        "author": item.author_name,
                        "published": item.published_at.isoformat() if item.published_at else None,
                        "likes": item.like_count,
                        "version": version,
                        "source": page.source,
                        "scope": page.scope,
                        "time": timestamp,
                        "content": item.text,
                    }
                )
                conn.execute(
                    text("""INSERT INTO monitor_comments
                    (video_id, comment_id, parent_id, author_channel_id, author_name, published_at,
                     like_count, observed, version, source, scope, observed_at)
                    VALUES (:video, :id, :parent, :author_id, :author, :published, :likes, 1,
                            :version, :source, :scope, :time)
                    ON CONFLICT(video_id, comment_id) DO UPDATE SET
                    parent_id=excluded.parent_id, author_channel_id=excluded.author_channel_id,
                    author_name=excluded.author_name, published_at=excluded.published_at,
                    like_count=excluded.like_count, observed=1, version=excluded.version,
                    source=excluded.source, scope=excluded.scope,
                    observed_at=excluded.observed_at"""),
                    params,
                )
                if changed:
                    conn.execute(
                        text("""INSERT INTO monitor_comment_versions
                        VALUES (:video, :id, :version, :content, :source, :time)"""),
                        params,
                    )
                    conn.execute(
                        text("""INSERT INTO monitor_comment_queue
                        (video_id, comment_id, version, claim_token)
                        VALUES (:video, :id, :version, NULL)
                        ON CONFLICT(video_id, comment_id) DO UPDATE SET
                        version=excluded.version, claim_token=NULL"""),
                        params,
                    )
            if page.complete:
                # Danh sách ID được giữ trong bảng tạm giao dịch, không nối dữ liệu vào SQL.
                conn.execute(
                    text(
                        "CREATE TEMP TABLE IF NOT EXISTS seen_monitor_comments "
                        "(id TEXT PRIMARY KEY)"
                    )
                )
                conn.execute(text("DELETE FROM seen_monitor_comments"))
                if ids:
                    conn.execute(
                        text("INSERT INTO seen_monitor_comments VALUES (:id)"),
                        [{"id": i} for i in ids],
                    )
                conn.execute(
                    text("""UPDATE monitor_comment_observations SET observed=0, observed_at=:time
                    WHERE video_id=:video AND source=:source AND scope=:scope AND observed_at<=:time
                    AND comment_id NOT IN (SELECT id FROM seen_monitor_comments)"""),
                    {
                        "video": page.video_id,
                        "source": page.source,
                        "scope": page.scope,
                        "time": timestamp,
                    },
                )
            conn.execute(
                text("""UPDATE monitor_comments SET observed=EXISTS (
                SELECT 1 FROM monitor_comment_observations o
                WHERE o.video_id=monitor_comments.video_id
                AND o.comment_id=monitor_comments.comment_id AND o.observed=1)
                WHERE video_id=:video"""),
                {"video": page.video_id},
            )

    def claim(self) -> CommentClaim | None:
        token = uuid4().hex
        with self.engine.begin() as conn:
            row = conn.execute(
                text("""UPDATE monitor_comment_queue SET claim_token=:token
                WHERE rowid=(SELECT rowid FROM monitor_comment_queue WHERE claim_token IS NULL
                             ORDER BY video_id, comment_id LIMIT 1) AND claim_token IS NULL
                RETURNING video_id, comment_id, version"""),
                {"token": token},
            ).first()
            if row is None:
                return None
            evidence = conn.execute(
                text("""SELECT v.content, c.parent_id, pv.content AS parent_text
                FROM monitor_comment_versions v JOIN monitor_comments c USING (video_id, comment_id)
                LEFT JOIN monitor_comments p ON p.video_id=c.video_id AND p.comment_id=c.parent_id
                LEFT JOIN monitor_comment_versions pv
                    ON pv.video_id=p.video_id AND pv.comment_id=p.comment_id
                    AND pv.version=p.version
                WHERE v.video_id=:video AND v.comment_id=:id AND v.version=:version"""),
                {"video": row.video_id, "id": row.comment_id, "version": row.version},
            ).one()
            return CommentClaim(
                row.video_id,
                row.comment_id,
                row.version,
                evidence.content,
                token,
                evidence.parent_id,
                evidence.parent_text,
            )

    def ack(self, claim: CommentClaim, *, conn: Connection | None = None) -> bool:
        """Cho phép xác nhận cùng giao dịch với kết quả phân tích."""
        if conn is not None:
            return self._finish_in(conn, claim, retry=False)
        return self._finish(claim, retry=False)

    def retry(self, claim: CommentClaim) -> bool:
        return self._finish(claim, retry=True)

    def _finish(self, claim: CommentClaim, *, retry: bool) -> bool:
        with self.engine.begin() as conn:
            return self._finish_in(conn, claim, retry=retry)

    def _finish_in(self, conn: Connection, claim: CommentClaim, *, retry: bool) -> bool:
        action = (
            "UPDATE monitor_comment_queue SET claim_token=NULL"
            if retry
            else "DELETE FROM monitor_comment_queue"
        )
        result = conn.execute(
            text(
                action
                + """ WHERE video_id=:video AND comment_id=:id
                AND version=:version AND claim_token=:token"""
            ),
            {
                "video": claim.video_id,
                "id": claim.comment_id,
                "version": claim.version,
                "token": claim.token,
            },
        )
        return result.rowcount == 1

    def recover(self) -> None:
        """Chỉ gọi sau khi toàn bộ worker cũ đã dừng."""
        with self.engine.begin() as conn:
            conn.execute(text("UPDATE monitor_comment_queue SET claim_token=NULL"))
