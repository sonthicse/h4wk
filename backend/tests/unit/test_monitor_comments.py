from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

from sqlalchemy import create_engine, text

from h4wk.collectors.models import Comment
from h4wk.monitor.comments import CommentPage, MonitorComments

NOW = datetime(2025, 1, 1, tzinfo=UTC)


def test_versions_queue_retry_and_stale_ack(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'comments.db'}")
    store = MonitorComments(engine)
    item = Comment(id="c", text="first", like_count=1)
    store.ingest(CommentPage("v", "api", "all", True, [item]), NOW)
    claim = store.claim()
    assert claim and claim.version == 1 and claim.text == "first"
    store.ingest(
        CommentPage("v", "api", "all", True, [item.model_copy(update={"like_count": 2})]),
        NOW + timedelta(seconds=1),
    )
    assert store.claim() is None
    store.ingest(
        CommentPage("v", "api", "all", True, [item.model_copy(update={"text": "edited"})]),
        NOW + timedelta(seconds=2),
    )
    assert not store.ack(claim)
    edited = store.claim()
    assert edited and edited.version == 2 and edited.text == "edited"
    assert store.retry(edited)
    again = store.claim()
    assert again and again.token != edited.token
    assert not store.ack(edited)
    with engine.connect() as conn:
        transaction = conn.begin()
        assert store.ack(again, conn=conn)
        transaction.rollback()
    assert store.ack(again)
    assert store.claim() is None
    with engine.connect() as conn:
        versions = conn.execute(
            text("SELECT version, content, source FROM monitor_comment_versions ORDER BY version")
        ).all()
    assert versions == [(1, "first", "api"), (2, "edited", "api")]


def test_reconcile_only_complete_equivalent_scope(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'comments.db'}")
    store = MonitorComments(engine)
    root = Comment(id="root", text="root")
    reply = Comment(id="reply", parent_id="root", text="reply")
    store.ingest(CommentPage("v", "api", "all", True, [root, reply]), NOW)
    store.ingest(CommentPage("v", "api", "all", False, []), NOW + timedelta(seconds=1))
    store.ingest(CommentPage("v", "other", "all", True, []), NOW + timedelta(seconds=2))
    store.ingest(CommentPage("v", "api", "partial", True, []), NOW + timedelta(seconds=3))
    with engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM monitor_comments WHERE observed = 1")
            ).scalar_one()
            == 2
        )
    store.ingest(CommentPage("v", "api", "all", True, [root]), NOW + timedelta(seconds=4))
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT comment_id, parent_id, observed FROM monitor_comments ORDER BY comment_id")
        ).all()
    assert rows == [("reply", "root", 0), ("root", None, 1)]


def test_observations_are_independent_and_stale_pages_cannot_overwrite(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'comments.db'}")
    store = MonitorComments(engine)
    item = Comment(id="c", text="text")
    store.ingest(CommentPage("v", "a", "all", True, [item]), NOW)
    claim = store.claim()
    assert claim and store.ack(claim)
    store.ingest(CommentPage("v", "b", "all", True, [item]), NOW + timedelta(seconds=1))
    store.ingest(CommentPage("v", "a", "all", True, []), NOW + timedelta(seconds=2))
    store.ingest(CommentPage("v", "a", "all", True, [item]), NOW)
    assert store.claim() is None
    with engine.connect() as conn:
        observations = conn.execute(
            text("""SELECT source, scope, observed
            FROM monitor_comment_observations ORDER BY source""")
        ).all()
        current = conn.execute(text("SELECT observed FROM monitor_comments")).scalar_one()
        versions = conn.execute(text("SELECT count(*) FROM monitor_comment_versions")).scalar_one()
    assert observations == [("a", "all", 0), ("b", "all", 1)]
    assert current == 1
    assert versions == 1


def test_claim_concurrent_connections_and_ack_rollback(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'comments.db'}")
    store = MonitorComments(engine)
    store.ingest(CommentPage("v", "a", "all", True, [Comment(id="c", text="text")]), NOW)
    barrier = Barrier(2)

    def concurrent_claim():
        barrier.wait(timeout=10)
        return store.claim()

    with ThreadPoolExecutor(max_workers=2) as executor:
        claims = list(executor.map(lambda _: concurrent_claim(), range(2)))
    assert sum(claim is not None for claim in claims) == 1
    claim = next(claim for claim in claims if claim is not None)
    with engine.connect() as conn:
        transaction = conn.begin()
        assert store.ack(claim, conn=conn)
        transaction.rollback()
    assert store.ack(claim)
    assert store.claim() is None
