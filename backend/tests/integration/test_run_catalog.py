from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

from h4wk.alerts.service import FindingInput, apply_in, ensure_schema, version_in
from h4wk.collectors.models import Comment, Normalized, Video
from h4wk.core.db import get_engine
from h4wk.core.types import VN_TZ
from h4wk.evidence.catalog import Changed, RunCatalog
from h4wk.evidence.models import Trigger
from h4wk.evidence.writer import CaptureWriter
from h4wk.monitor.comments import CommentPage, MonitorComments


@pytest.fixture
def catalog(tmp_path):
    engine = get_engine(tmp_path)
    ensure_schema(engine)
    comments = MonitorComments(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO entity_snapshots VALUES ('snapshot', '[]')"))
    now = datetime(2025, 1, 1, tzinfo=VN_TZ)
    writer = CaptureWriter(
        tmp_path / "videos" / "v1" / "captures",
        source_url="https://example.org",
        collector="system:test",
        trigger=Trigger(type="manual"),
        level="full",
        now=now,
    )
    capture = writer.finalize(
        Normalized.model_validate(
            {"schema": "h4wk.normalized/1", "video": Video(id="v1", channel_id="c", title="title")}
        ),
        [],
    )
    store = RunCatalog(engine, tmp_path)
    store.register_capture(capture)
    return store, comments, now


def make_capture(root, video, now):
    writer = CaptureWriter(
        root / "videos" / video.id / "captures",
        source_url="https://example.org",
        collector="system:test",
        trigger=Trigger(type="manual"),
        level="full",
        now=now,
    )
    return writer.finalize(Normalized(schema="h4wk.normalized/1", video=video), [])


def test_channel_metadata_pagination_and_capture_order(catalog):
    store, _, now = catalog
    old = store.root / "videos/v1/captures/20250101T000000"
    newer = make_capture(
        store.root,
        Video(id="v1", channel_id="new", title="new", published_at="2024-12-01T00:00:00Z"),
        now + timedelta(days=1),
    )
    store.register_capture(newer)
    store.register_capture(old)
    store.register_capture(newer)
    video = store.get_video("v1")
    assert (video["channel_id"], video["published_at"]) == ("new", "2024-12-01T07:00:00+07:00")
    missing = make_capture(store.root, Video(id="v2", channel_id="new", title="manual"), now)
    other = make_capture(store.root, Video(id="v3", channel_id="other", title="other"), now)
    store.register_capture(missing)
    store.register_capture(other)
    store.register_capture(
        make_capture(
            store.root, Video(id="v1", channel_id="new", title="x"), now + timedelta(days=2)
        )
    )
    assert store.get_video("v1")["published_at"] == "2024-12-01T07:00:00+07:00"
    assert store.get_video("v2")["published_at"] is None
    assert [v["id"] for v in store.list_videos(channel_id="new", limit=1, offset=0)] == ["v1"]
    assert [v["id"] for v in store.list_videos(channel_id="new", limit=1, offset=1)] == ["v2"]
    assert [v["id"] for v in store.list_videos(channel_id="other", limit=10, offset=0)] == ["v3"]
    assert len(store.list_videos(limit=10, offset=0)) == 3
    with pytest.raises(ValueError, match="pagination"):
        store.list_videos(channel_id="new", limit=0, offset=0)


def test_concurrent_capture_registration_and_retry(catalog):
    store, _, now = catalog
    captures = [
        make_capture(
            store.root,
            Video(id="v1", channel_id=channel, title=channel),
            now + timedelta(days=day),
        )
        for day, channel in [(1, "old"), (2, "new")]
    ]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(store.register_capture, captures * 2))
    assert store.get_video("v1")["channel_id"] == "new"
    with store.engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM catalog_captures")).scalar_one() == 3


def test_old_database_migration_and_backfill(tmp_path):
    engine = get_engine(tmp_path)
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE catalog_videos (id TEXT PRIMARY KEY, title TEXT NOT NULL, "
                "current_run_id TEXT, version INTEGER NOT NULL DEFAULT 0)"
            )
        )
        conn.execute(text("INSERT INTO catalog_videos VALUES ('v1', 'existing', 'r_old', 4)"))
    store = RunCatalog(engine, tmp_path)
    assert store.get_video("v1")["channel_id"] is None
    capture = make_capture(
        tmp_path,
        Video(id="v1", channel_id="c", title="new", published_at="2024-01-01T00:00:00+07:00"),
        datetime(2025, 1, 1, tzinfo=VN_TZ),
    )
    store.register_capture(capture)
    video = store.get_video("v1")
    assert (
        video["channel_id"],
        video["published_at"],
        video["title"],
        video["current_run_id"],
        video["version"],
    ) == ("c", "2024-01-01T00:00:00+07:00", "existing", "r_old", 4)
    RunCatalog(engine, tmp_path)
    with engine.connect() as conn:
        assert "catalog_videos_channel_published" in [
            row[1] for row in conn.exec_driver_sql("PRAGMA index_list(catalog_videos)")
        ]


def start(store, run_id):
    return store.start_run(
        "v1", "20250101T000000", run_id, "snapshot", "model", "question", {"temperature": 0}
    )


def finish(store, run_id, status="draft"):
    directory = store.root / "videos" / "v1" / "runs" / run_id
    directory.mkdir(parents=True)
    (directory / "result.json").write_text("{}", encoding="utf-8")
    store.finish_run(run_id, status, ["result.json"])


def test_competing_runs_rollback_and_discard(catalog):
    store, _, _ = catalog
    store.register_capture(store.root / "videos/v1/captures/20250101T000000")
    start(store, "r_two")
    start(store, "r_one")
    finish(store, "r_one")
    finish(store, "r_two")
    with pytest.raises(Changed):
        store.apply_run(
            "r_two", 0, lambda *args, **kwargs: pytest.fail("Run cũ không được áp dụng")
        )
    with store.engine.begin() as conn:
        conn.execute(text("CREATE TABLE marker (value TEXT)"))

    def fail(conn, video_id, version, *, complete):
        conn.execute(text("INSERT INTO marker VALUES ('written')"))
        raise RuntimeError("interrupted")

    with pytest.raises(RuntimeError):
        store.apply_run("r_one", 0, fail)
    with store.engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM marker")).scalar_one() == 0
    store.apply_run("r_one", 0, lambda conn, video, version, *, complete: None)
    with pytest.raises(Changed):
        store.apply_run("r_two", 0, lambda conn, video, version, *, complete: None)
    store.discard_run("r_two")
    assert store.get_video("v1")["current_run_id"] == "r_one"
    assert len(store.list_videos(limit=10, offset=0)) == 1


def test_run_comments_freezes_content_and_parent(catalog):
    store, comments, now = catalog
    comments.ingest(
        CommentPage(
            "v1",
            "test",
            "all",
            True,
            [
                Comment(id="parent", text="parent"),
                Comment(id="reply", parent_id="parent", text="old"),
            ],
        ),
        now,
    )
    start(store, "r_comments")
    comments.ingest(
        CommentPage(
            "v1",
            "test",
            "all",
            True,
            [
                Comment(id="parent", text="parent"),
                Comment(id="reply", parent_id=None, text="new"),
            ],
        ),
        now + timedelta(seconds=1),
    )
    result = {comment.id: comment for comment in store.run_comments("r_comments")}
    assert result["reply"].text == "old"
    assert result["reply"].parent_id == "parent"
    assert result["parent"].text == "parent"
    with store.engine.begin() as conn:
        conn.execute(
            text("DELETE FROM monitor_comment_versions WHERE comment_id='reply' AND version=1")
        )
    with pytest.raises(ValueError, match="version"):
        store.run_comments("r_comments")


def test_snapshot_unobserved_and_like_only(catalog):
    store, comments, now = catalog

    def page(items):
        return CommentPage("v1", "test", "all", True, items)

    comments.ingest(page([Comment(id="c", text="old")]), now)
    comments.ingest(page([Comment(id="c", text="new")]), now + timedelta(seconds=1))
    comments.ingest(page([]), now + timedelta(seconds=2))
    start(store, "r_unobserved")
    assert store.run_comments("r_unobserved")[0].text == "new"
    comments.ingest(page([Comment(id="c", text="new", like_count=1)]), now + timedelta(seconds=3))
    start(store, "r_likes")
    finish(store, "r_likes")
    comments.ingest(page([Comment(id="c", text="new", like_count=2)]), now + timedelta(seconds=4))
    store.apply_run("r_likes", 0, lambda conn, video, version, *, complete: None)


def test_comment_changed_before_analysis_blocks_apply_and_partial(catalog):
    store, comments, now = catalog
    comments.ingest(CommentPage("v1", "test", "all", True, [Comment(id="c1", text="old")]), now)
    start(store, "r_one")
    finish(store, "r_one")
    comments.ingest(
        CommentPage("v1", "test", "all", True, [Comment(id="c1", text="new")]),
        now + timedelta(seconds=1),
    )
    with pytest.raises(Changed):
        store.apply_run("r_one", 0, lambda conn, video, version, *, complete: None)
    start(store, "r_partial")
    finish(store, "r_partial", "partial")
    calls = []
    store.apply_run(
        "r_partial", 0, lambda conn, video, version, *, complete: calls.append(complete)
    )
    assert calls == [False]


def test_concurrent_retry_and_capture_integrity(catalog):
    store, _, _ = catalog
    capture = store.root / "videos/v1/captures/20250101T000000"
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: store.register_capture(capture), range(2)))
        assert list(pool.map(lambda _: start(store, "r_same"), range(2))) == [0, 0]
    assert len(store.list_runs("v1", limit=10, offset=0)) == 1
    finish(store, "r_same")
    store.finish_run("r_same", "draft", ["result.json"])
    (capture / "normalized.json").chmod(0o644)
    (capture / "normalized.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid capture files"):
        store.register_capture(capture)


def test_failed_and_config_rejected(catalog):
    store, _, _ = catalog
    with pytest.raises(ValueError, match="configuration"):
        store.start_run(
            "v1", "20250101T000000", "r_bad", "snapshot", "model", "question", {"api_key": "secret"}
        )
    start(store, "r_failed")
    finish(store, "r_failed", "failed")
    with pytest.raises(ValueError):
        store.apply_run("r_failed", 0, lambda conn, video, version, *, complete: None)


def test_real_alert_transaction_partial_stale_and_empty(catalog):
    store, _, _ = catalog
    finding = FindingInput(
        source_kind="speech",
        source_id="s1",
        location="0",
        content="example",
        entity=None,
        category="abuse",
        severity="high",
    )

    def apply(findings, fail=False):
        def callback(conn, video, version, *, complete):
            apply_in(conn, video, findings, version, complete=complete)
            if fail:
                raise RuntimeError("interrupted after alert write")

        return callback

    def alert_state():
        with store.engine.connect() as conn:
            version = version_in(conn, "v1")
            keys = (
                conn.execute(
                    text("SELECT key FROM alert_findings_v2 WHERE video_id='v1' AND active=1")
                )
                .scalars()
                .all()
            )
            return version, keys

    start(store, "r_initial")
    finish(store, "r_initial")
    with pytest.raises(RuntimeError):
        store.apply_run("r_initial", 0, apply([finding], fail=True))
    assert alert_state() == (0, [])
    assert store.get_video("v1")["current_run_id"] is None
    store.apply_run("r_initial", 0, apply([finding]))
    assert alert_state() == (1, [finding.key])

    assert start(store, "r_stale") == 1
    assert start(store, "r_partial") == 1
    finish(store, "r_stale")
    finish(store, "r_partial", "partial")
    store.apply_run("r_partial", 1, apply([]))
    assert alert_state() == (2, [finding.key])
    with pytest.raises(Changed):
        store.apply_run("r_stale", 1, apply([]))
    assert alert_state() == (2, [finding.key])

    assert start(store, "r_empty") == 2
    finish(store, "r_empty")
    store.apply_run("r_empty", 2, apply([]))
    assert alert_state() == (3, [])


@pytest.mark.parametrize(
    "tamper", ["manifest_delete", "manifest_edit", "data_delete", "data_edit", "both"]
)
def test_start_rejects_tampered_capture(catalog, tamper):
    import hashlib
    import json

    store, _, _ = catalog
    capture = store.root / "videos/v1/captures/20250101T000000"
    manifest = capture / "manifest.json"
    normalized = capture / "normalized.json"
    capture.chmod(0o755)
    manifest.chmod(0o644)
    normalized.chmod(0o644)
    if tamper == "manifest_delete":
        manifest.unlink()
    elif tamper == "manifest_edit":
        manifest.write_text(manifest.read_text(encoding="utf-8") + " ", encoding="utf-8")
    elif tamper == "data_delete":
        normalized.unlink()
    else:
        data = normalized.read_bytes() + b" "
        normalized.write_bytes(data)
        if tamper == "both":
            obj = json.loads(manifest.read_text(encoding="utf-8"))
            obj["files"]["normalized.json"] = {
                "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data),
            }
            manifest.write_text(json.dumps(obj), encoding="utf-8")
    with pytest.raises((ValueError, Changed)):
        start(store, "r_bad_capture")
    assert store.list_runs("v1", limit=10, offset=0) == []


@pytest.mark.parametrize("delete", [False, True])
def test_apply_rejects_tampered_output(catalog, delete):
    store, _, _ = catalog
    start(store, "r_tampered")
    finish(store, "r_tampered")
    output = store.root / "videos/v1/runs/r_tampered/result.json"
    if delete:
        output.unlink()
    else:
        output.write_text("[]", encoding="utf-8")
    called = []
    with pytest.raises((ValueError, Changed)):
        store.apply_run("r_tampered", 0, lambda *args, **kwargs: called.append(True))
    assert not called
    assert store.get_video("v1")["current_run_id"] is None
    with store.engine.connect() as conn:
        assert version_in(conn, "v1") == 0
