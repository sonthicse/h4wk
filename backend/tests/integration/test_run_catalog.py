from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

from h4wk.alerts.service import ensure_schema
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
    start(store, "r_one")
    start(store, "r_two")
    finish(store, "r_one")
    finish(store, "r_two")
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
