"""Danh mục bản thu và phiên phân tích trong SQLite."""

import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import Connection, Engine, text

from h4wk.alerts.service import ensure_schema, version_in
from h4wk.collectors.models import Comment, Normalized
from h4wk.evidence.models import FileEntry, Manifest
from h4wk.evidence.verify import FileStatus, verify
from h4wk.evidence.writer import sha256_file
from h4wk.monitor.comments import MonitorComments


class Changed(Exception):
    """Dữ liệu hiện hành đã đổi từ khi bắt đầu run."""


class RunCatalog:
    def __init__(self, engine: Engine, root: Path):
        self.engine = engine
        self.root = root.resolve()
        ensure_schema(engine)
        MonitorComments(engine)
        with engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            for sql in (
                """CREATE TABLE IF NOT EXISTS catalog_videos (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, current_run_id TEXT,
                    version INTEGER NOT NULL DEFAULT 0)""",
                """CREATE TABLE IF NOT EXISTS catalog_captures (
                    video_id TEXT NOT NULL, capture TEXT NOT NULL, path TEXT NOT NULL,
                    manifest_hash TEXT NOT NULL, PRIMARY KEY(video_id, capture),
                    FOREIGN KEY(video_id) REFERENCES catalog_videos(id))""",
                """CREATE TABLE IF NOT EXISTS catalog_runs (
                    id TEXT PRIMARY KEY, video_id TEXT NOT NULL, capture TEXT NOT NULL,
                    entity_fingerprint TEXT NOT NULL, model TEXT NOT NULL, question TEXT NOT NULL,
                    config TEXT NOT NULL, comments TEXT NOT NULL, alert_version INTEGER NOT NULL,
                    base_version INTEGER NOT NULL, status TEXT NOT NULL, files TEXT,
                    FOREIGN KEY(video_id, capture) REFERENCES catalog_captures(video_id, capture),
                    FOREIGN KEY(entity_fingerprint) REFERENCES entity_snapshots(fingerprint))""",
                "CREATE INDEX IF NOT EXISTS catalog_runs_video ON catalog_runs(video_id, id)",
            ):
                conn.execute(text(sql))
            run_columns = {
                row[1] for row in conn.exec_driver_sql("PRAGMA table_info(catalog_runs)")
            }
            if "incomplete" not in run_columns:
                conn.exec_driver_sql(
                    "ALTER TABLE catalog_runs ADD COLUMN incomplete INTEGER NOT NULL DEFAULT 0"
                )
                conn.exec_driver_sql("UPDATE catalog_runs SET incomplete=1 WHERE status='partial'")
            columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(catalog_videos)")}
            for column in ("channel_id", "published_at"):
                if column not in columns:
                    conn.exec_driver_sql(f"ALTER TABLE catalog_videos ADD COLUMN {column} TEXT")
            conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS catalog_videos_channel_published "
                "ON catalog_videos(channel_id, published_at)"
            )

    def register_capture(self, path: Path) -> None:
        path = path.resolve()
        if path.parent.name != "captures" or not re.fullmatch(r"\d{8}T\d{6}", path.name):
            raise ValueError("Invalid capture path")
        if path.parent.parent.parent != self.root / "videos":
            raise ValueError("Invalid capture path")
        manifest = Manifest.model_validate_json((path / "manifest.json").read_bytes())
        if "normalized.json" not in manifest.files or any(
            c.status != FileStatus.OK for c in verify(path)
        ):
            raise ValueError("Invalid capture files")
        data = Normalized.model_validate_json((path / "normalized.json").read_bytes())
        if data.video is None or data.video.id != path.parent.parent.name:
            raise ValueError("Capture video mismatch")
        params = {
            "video": data.video.id,
            "title": data.video.title,
            "channel": data.video.channel_id or None,
            "published": data.video.published_at.isoformat() if data.video.published_at else None,
            "capture": path.name,
            "path": str(path.relative_to(self.root)),
            "hash": sha256_file(path / "manifest.json"),
        }
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            conn.execute(
                text(
                    "INSERT INTO catalog_videos(id, title) VALUES (:video, :title) "
                    "ON CONFLICT(id) DO NOTHING"
                ),
                params,
            )
            existing = conn.execute(
                text(
                    "SELECT path, manifest_hash FROM catalog_captures "
                    "WHERE video_id=:video AND capture=:capture"
                ),
                params,
            ).first()
            if existing and (
                existing.path != params["path"] or existing.manifest_hash != params["hash"]
            ):
                raise ValueError("Capture already registered with different contents")
            latest = conn.execute(
                text("SELECT MAX(capture) FROM catalog_captures WHERE video_id=:video"), params
            ).scalar_one()
            params["newest"] = existing is None and (latest is None or params["capture"] > latest)
            conn.execute(
                text(
                    "UPDATE catalog_videos SET "
                    "channel_id=CASE WHEN :newest THEN COALESCE(:channel, channel_id) "
                    "ELSE COALESCE(channel_id, :channel) END, "
                    "published_at=CASE WHEN :newest THEN COALESCE(:published, published_at) "
                    "ELSE COALESCE(published_at, :published) END WHERE id=:video"
                ),
                params,
            )
            conn.execute(
                text(
                    "INSERT INTO catalog_captures VALUES (:video, :capture, :path, :hash) "
                    "ON CONFLICT DO NOTHING"
                ),
                params,
            )

    def _comments(self, conn: Connection, video: str) -> str:
        rows = conn.execute(
            text(
                "SELECT comment_id, version, observed, parent_id FROM monitor_comments "
                "WHERE video_id=:video ORDER BY comment_id"
            ),
            {"video": video},
        ).all()
        return json.dumps([list(row) for row in rows], separators=(",", ":"))

    def run_comments(self, run_id: str, *, video_id: str | None = None) -> list[Comment]:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT r.video_id, r.comments, c.path, c.manifest_hash FROM catalog_runs r "
                    "JOIN catalog_captures c ON c.video_id=r.video_id AND c.capture=r.capture "
                    "WHERE r.id=:id"
                ),
                {"id": run_id},
            ).first()
            if row is None or (video_id is not None and row.video_id != video_id):
                raise ValueError("Unknown run")
            if any(len(entry) != 4 for entry in json.loads(row.comments)):
                raise ValueError("Missing comment snapshot parent")
            versions = conn.execute(
                text(
                    "SELECT json_extract(j.value, '$[0]') AS id, "
                    "json_extract(j.value, '$[3]') AS parent, v.content "
                    "FROM json_each(:snapshot) j LEFT JOIN monitor_comment_versions v "
                    "ON v.video_id=:video AND v.comment_id=json_extract(j.value, '$[0]') "
                    "AND v.version=json_extract(j.value, '$[1]') ORDER BY j.key"
                ),
                {"snapshot": row.comments, "video": row.video_id},
            ).all()
        path = self.root / row.path
        try:
            if sha256_file(path / "manifest.json") != row.manifest_hash or any(
                item.status != FileStatus.OK for item in verify(path)
            ):
                raise ValueError("Invalid capture files")
            data = Normalized.model_validate_json((path / "normalized.json").read_bytes())
        except OSError as exc:
            raise ValueError("Invalid capture files") from exc
        result = {comment.id: comment for comment in data.comments}
        for version in versions:
            if version.content is None:
                raise ValueError("Missing comment version")
            base = result.get(version.id)
            result[version.id] = (base or Comment(id=version.id, text=version.content)).model_copy(
                update={"text": version.content, "parent_id": version.parent}
            )
        return list(result.values())

    def start_run(
        self,
        video_id: str,
        capture: str,
        run_id: str,
        entity_fingerprint: str,
        model: str,
        question: str,
        config: dict,
    ) -> int:
        if not re.fullmatch(r"r_[A-Za-z0-9_-]+", run_id):
            raise ValueError("Invalid run id")
        if not all(re.fullmatch(r"[A-Za-z0-9_.-]+", value) for value in (model, question)):
            raise ValueError("Invalid model or question id")
        allowed = {"temperature", "max_tokens", "timeout_s", "max_frames", "max_comments"}
        if not config.keys() <= allowed or any(
            type(v) not in (int, float, bool, type(None)) for v in config.values()
        ):
            raise ValueError("Invalid configuration")
        config_json = json.dumps(config, sort_keys=True, allow_nan=False)
        capture_params = {"video": video_id, "capture": capture}
        capture_query = text(
            "SELECT path, manifest_hash FROM catalog_captures "
            "WHERE video_id=:video AND capture=:capture"
        )
        with self.engine.connect() as conn:
            registered = conn.execute(capture_query, capture_params).first()
        if registered is None:
            raise ValueError("Unknown capture")
        path = self.root / registered.path
        try:
            if sha256_file(path / "manifest.json") != registered.manifest_hash or any(
                item.status != FileStatus.OK for item in verify(path)
            ):
                raise ValueError("Invalid capture files")
        except OSError as exc:
            raise ValueError("Invalid capture files") from exc
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            if conn.execute(capture_query, capture_params).first() != registered:
                raise Changed(video_id)
            video = conn.execute(
                text("SELECT version FROM catalog_videos WHERE id=:video"), {"video": video_id}
            ).first()
            if video is None:
                raise ValueError("Unknown video")
            params = dict(
                id=run_id,
                video=video_id,
                capture=capture,
                entity=entity_fingerprint,
                model=model,
                question=question,
                config=config_json,
                comments=self._comments(conn, video_id),
                alert=version_in(conn, video_id),
                base=video.version,
            )
            old = conn.execute(
                text(
                    "SELECT video_id, capture, entity_fingerprint, model, question, config, "
                    "base_version FROM catalog_runs WHERE id=:id"
                ),
                params,
            ).first()
            if old:
                if tuple(old[:6]) != (
                    video_id,
                    capture,
                    entity_fingerprint,
                    model,
                    question,
                    config_json,
                ):
                    raise ValueError("Run id already used")
                return old.base_version
            conn.execute(
                text("""INSERT INTO catalog_runs
                (id, video_id, capture, entity_fingerprint, model, question, config, comments,
                 alert_version, base_version, status)
                VALUES (:id, :video, :capture, :entity, :model, :question, :config, :comments,
                        :alert, :base, 'running')"""),
                params,
            )
            return video.version

    def finish_run(self, run_id: str, status: str, files: list[str]) -> None:
        if status not in ("draft", "failed", "partial"):
            raise ValueError("Invalid run status")
        with self.engine.connect() as conn:
            row = conn.execute(
                text("SELECT video_id, status, files FROM catalog_runs WHERE id=:id"),
                {"id": run_id},
            ).first()
        if row is None:
            raise ValueError("Unknown run")
        root = (self.root / "videos" / row.video_id / "runs" / run_id).resolve()
        refs = {}
        for file in files:
            path = (root / file).resolve()
            if not path.is_relative_to(root) or not path.is_file() or file in refs:
                raise ValueError("Invalid run file")
            refs[file] = {"sha256": sha256_file(path), "bytes": path.stat().st_size}
        if status in ("draft", "partial") and not refs:
            raise ValueError("Run requires published files")
        value = json.dumps(refs, sort_keys=True)
        with self.engine.begin() as conn:
            result = conn.execute(
                text(
                    "UPDATE catalog_runs SET status=:status, files=:files, "
                    "incomplete=(:status='partial') WHERE id=:id AND status='running'"
                ),
                {"id": run_id, "status": status, "files": value},
            )
            if not result.rowcount:
                current = conn.execute(
                    text("SELECT status, files FROM catalog_runs WHERE id=:id"), {"id": run_id}
                ).first()
                if current is None or current.status != status or current.files != value:
                    raise ValueError("Run already finished")

    def media_runs(self, video_id: str) -> list[dict]:
        with self.engine.connect() as conn:
            return [
                dict(row)
                for row in conn.execute(
                    text(
                        "SELECT id, capture, status, files FROM catalog_runs "
                        "WHERE video_id=:video AND status!='discarded' ORDER BY rowid DESC"
                    ),
                    {"video": video_id},
                ).mappings()
            ]

    def _run_root(self, video_id: str, run_id: str) -> Path:
        root = self.root / "videos" / video_id / "runs" / run_id
        if root.resolve() != root or not root.is_relative_to(self.root / "videos"):
            raise ValueError("Invalid run directory")
        return root

    def media_refs(self, video_id: str, row: dict) -> dict | None:
        if row["status"] not in ("running", "failed"):
            return json.loads(row["files"] or "{}")
        root = self._run_root(video_id, row["id"])
        manifest = root / ".media-files.json"
        try:
            if manifest.resolve() != manifest:
                raise ValueError("Invalid media manifest")
            refs = json.loads(manifest.read_bytes())
            if not isinstance(refs, dict) or "evidence.json" not in refs:
                raise ValueError("Invalid media manifest")
            return refs
        except FileNotFoundError:
            return None

    def read_run_file(self, run_id: str, name: str, *, video_id: str | None = None) -> bytes:
        with self.engine.connect() as conn:
            row = conn.execute(
                text("SELECT video_id, files FROM catalog_runs WHERE id=:id"), {"id": run_id}
            ).first()
        if row is None or not row.files or (video_id is not None and row.video_id != video_id):
            raise ValueError("Invalid run file")
        return self.read_media_file(row.video_id, run_id, name, json.loads(row.files))

    def read_media_file(self, video_id: str, run_id: str, name: str, refs: dict) -> bytes:
        if not name or Path(name).is_absolute() or "\\" in name or ".." in Path(name).parts:
            raise ValueError("Invalid run file")
        try:
            entry = FileEntry.model_validate(refs[name])
            root = self._run_root(video_id, run_id)
            path = (root / name).resolve()
            if (
                not path.is_relative_to(root)
                or not path.is_file()
                or path.stat().st_size != entry.bytes
            ):
                raise ValueError("Invalid run file")
            data = path.read_bytes()
            if len(data) != entry.bytes or hashlib.sha256(data).hexdigest() != entry.sha256:
                raise ValueError("Invalid run file")
            return data
        except (KeyError, TypeError, OSError) as exc:
            raise ValueError("Invalid run file") from exc

    def apply_run(
        self, run_id: str, expected_version: int, apply_alert: Callable[..., None]
    ) -> None:
        query = text("SELECT * FROM catalog_runs WHERE id=:id")
        with self.engine.connect() as conn:
            checked = conn.execute(query, {"id": run_id}).mappings().first()
        if checked is None or checked["status"] not in ("draft", "partial"):
            raise ValueError("Run cannot be applied")
        root = (self.root / "videos" / checked["video_id"] / "runs" / run_id).resolve()
        try:
            for name, entry in json.loads(checked["files"]).items():
                path = (root / name).resolve()
                if (
                    not path.is_relative_to(root)
                    or not path.is_file()
                    or path.stat().st_size != entry["bytes"]
                    or sha256_file(path) != entry["sha256"]
                ):
                    raise ValueError("Invalid run file")
        except OSError as exc:
            raise ValueError("Invalid run file") from exc
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            row = conn.execute(query, {"id": run_id}).mappings().first()
            if row != checked:
                raise Changed(run_id)
            if row is None or row["status"] not in ("draft", "partial"):
                raise ValueError("Run cannot be applied")
            video = row["video_id"]
            current = conn.execute(
                text("SELECT version FROM catalog_videos WHERE id=:id"), {"id": video}
            ).scalar_one()
            newer = conn.exec_driver_sql(
                "SELECT 1 FROM catalog_runs WHERE video_id=? "
                "AND status IN ('running','draft','partial','applied') "
                "AND rowid > (SELECT rowid FROM catalog_runs WHERE id=?) LIMIT 1",
                (video, run_id),
            ).first()
            if (
                newer is not None
                or current != expected_version
                or current != row["base_version"]
                or self._comments(conn, video) != row["comments"]
                or version_in(conn, video) != row["alert_version"]
            ):
                raise Changed(video)
            apply_alert(conn, video, row["alert_version"], complete=row["status"] == "draft")
            conn.execute(
                text(
                    "UPDATE catalog_videos SET current_run_id=:run, version=version+1 "
                    "WHERE id=:video"
                ),
                {"run": run_id, "video": video},
            )
            conn.execute(
                text("UPDATE catalog_runs SET status='applied' WHERE id=:id"), {"id": run_id}
            )

    def discard_run(self, run_id: str) -> None:
        with self.engine.begin() as conn:
            result = conn.execute(
                text(
                    "UPDATE catalog_runs SET status='discarded' WHERE id=:id "
                    "AND status IN ('draft', 'partial', 'failed')"
                ),
                {"id": run_id},
            )
            if not result.rowcount:
                raise ValueError("Run cannot be discarded")

    def list_captures(self, video_id: str, *, limit: int, offset: int) -> list[dict]:
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Invalid pagination")
        with self.engine.connect() as conn:
            return [
                dict(row)
                for row in conn.execute(
                    text(
                        "SELECT * FROM catalog_captures WHERE video_id=:video "
                        "ORDER BY capture DESC LIMIT :limit OFFSET :offset"
                    ),
                    {"video": video_id, "limit": limit, "offset": offset},
                ).mappings()
            ]

    def get_run(self, video_id: str, run_id: str) -> dict | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    text("SELECT * FROM catalog_runs WHERE video_id=:video AND id=:id"),
                    {"video": video_id, "id": run_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    def latest_run(self, video_id: str) -> dict | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT * FROM catalog_runs WHERE video_id=:video ORDER BY id DESC LIMIT 1"
                    ),
                    {"video": video_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    def list_runs(self, video_id: str, *, limit: int, offset: int) -> list[dict]:
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Invalid pagination")
        with self.engine.connect() as conn:
            return [
                dict(row)
                for row in conn.execute(
                    text(
                        "SELECT * FROM catalog_runs WHERE video_id=:video "
                        "ORDER BY id LIMIT :limit OFFSET :offset"
                    ),
                    {"video": video_id, "limit": limit, "offset": offset},
                ).mappings()
            ]

    def read_capture_image(self, video_id: str, capture: str, name: str) -> bytes:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT path, manifest_hash FROM catalog_captures "
                    "WHERE video_id=:video AND capture=:capture"
                ),
                {"video": video_id, "capture": capture},
            ).first()
        if row is None:
            raise ValueError("Unknown capture")
        root = self.root / "videos" / video_id / "captures" / capture
        try:
            manifest = (root / "manifest.json").resolve()
            path = (root / name).resolve()
            if (
                self.root / row.path != root
                or root.resolve() != root
                or manifest.parent != root
                or not path.is_relative_to(root)
            ):
                raise ValueError("Invalid capture image")
            payload = manifest.read_bytes()
            if hashlib.sha256(payload).hexdigest() != row.manifest_hash:
                raise ValueError("Invalid capture manifest")
            entry = Manifest.model_validate_json(payload).files.get(name)
            if entry is None or path.stat().st_size != entry.bytes:
                raise ValueError("Invalid capture image")
            data = path.read_bytes()
            if len(data) != entry.bytes or hashlib.sha256(data).hexdigest() != entry.sha256:
                raise ValueError("Invalid capture image")
            return data
        except OSError as exc:
            raise ValueError("Invalid capture image") from exc

    def read_capture(self, video_id: str, capture: str, *, verify_all: bool = True) -> Normalized:
        """Đọc metadata đã đăng ký; tùy chọn chỉ kiểm chứng manifest và metadata."""
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT path, manifest_hash FROM catalog_captures "
                    "WHERE video_id=:video AND capture=:capture"
                ),
                {"video": video_id, "capture": capture},
            ).first()
        if row is None:
            raise ValueError("Unknown capture")
        path = self.root / row.path
        try:
            payload = (path / "manifest.json").read_bytes()
            if hashlib.sha256(payload).hexdigest() != row.manifest_hash:
                raise ValueError("Invalid capture manifest")
            if verify_all and any(item.status != FileStatus.OK for item in verify(path)):
                raise ValueError("Invalid capture files")
            metadata = (path / "normalized.json").read_bytes()
            entry = Manifest.model_validate_json(payload).files.get("normalized.json")
            if entry is None or hashlib.sha256(metadata).hexdigest() != entry.sha256:
                raise ValueError("Invalid capture metadata")
            data = Normalized.model_validate_json(metadata)
        except OSError as exc:
            raise ValueError("Invalid capture files") from exc
        if data.video is None or data.video.id != video_id:
            raise ValueError("Invalid capture identity")
        return data

    def get_video(self, video_id: str) -> dict | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(text("SELECT * FROM catalog_videos WHERE id=:id"), {"id": video_id})
                .mappings()
                .first()
            )
            return dict(row) if row else None

    def list_videos(self, *, limit: int, offset: int, channel_id: str | None = None) -> list[dict]:
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Invalid pagination")
        with self.engine.connect() as conn:
            return [
                dict(row)
                for row in conn.execute(
                    text(
                        "SELECT * FROM catalog_videos "
                        + ("WHERE channel_id=:channel " if channel_id is not None else "")
                        + "ORDER BY id LIMIT :limit OFFSET :offset"
                    ),
                    {"channel": channel_id, "limit": limit, "offset": offset},
                ).mappings()
            ]
