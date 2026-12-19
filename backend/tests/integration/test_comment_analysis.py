from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
from sqlalchemy import create_engine, text

from h4wk.alerts import service
from h4wk.collectors.models import Comment
from h4wk.jobs.comment_analysis import process_one
from h4wk.monitor.comments import CommentPage, MonitorComments

NOW = datetime(2025, 1, 1, tzinfo=UTC)


@pytest.fixture
def store(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setattr(service, "get_engine", lambda: engine)
    return MonitorComments(engine)


def ingest(store, content, second=0, comment_id="c"):
    store.ingest(
        CommentPage("v", "api", "all", False, [Comment(id=comment_id, text=content)]),
        NOW + timedelta(seconds=second),
    )


def finding(comment_id, content, severity="high", kind="comment"):
    return service.FindingInput(
        source_kind=kind,
        source_id=comment_id,
        location="0",
        content=content,
        entity=None,
        category="test",
        severity=severity,
    )


def test_deferred_failure_does_not_block_next_comment(store, monkeypatch):
    from h4wk.analysis.providers import ProviderFailure
    from h4wk.monitor import comments

    clock = NOW.timestamp()
    monkeypatch.setattr(comments, "time", lambda: clock)

    ingest(store, "bad", comment_id="a")
    ingest(store, "good", comment_id="b")
    seen = []

    def analyze(claim):
        seen.append(claim.comment_id)
        if claim.comment_id == "a":
            raise ProviderFailure([])
        return [finding(claim.comment_id, claim.text)]

    with pytest.raises(ProviderFailure):
        process_one(store, analyze, retry_delay=60)
    assert process_one(store, analyze, retry_delay=60)
    store.recover()
    assert not process_one(store, analyze, retry_delay=60)
    clock += 60
    with pytest.raises(ProviderFailure):
        process_one(store, analyze, retry_delay=60)
    assert not process_one(store, analyze, retry_delay=60)
    assert seen == ["a", "b", "a"]
    ingest(store, "edited", second=1, comment_id="a")
    assert store.claim().text == "edited"


def test_replace_only_comment_and_preserve_review(store):
    other = finding("video", "other", kind="video")
    service.apply("v", [other], 0, True)
    ingest(store, "first")
    assert process_one(store, lambda claim: [finding(claim.comment_id, claim.text)])
    before = service.detail("v")
    service.decide("v", "false_positive", "user:analyst", "review", before.version)
    ingest(store, "edited", 1)
    assert process_one(store, lambda claim: [finding(claim.comment_id, claim.text, "medium")])
    result = service.detail("v")
    assert result.status == "false_positive" and len(result.decisions) == 1
    assert {(f.finding.content, f.false_positive) for f in result.findings} == {
        ("other", True),
        ("edited", False),
    }
    ingest(store, "clean", 2)
    assert process_one(store, lambda claim: [])
    assert [f.finding.content for f in service.detail("v").findings] == ["other"]
    with store.engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM alert_findings_v2")).scalar_one() == 3


def test_failure_retry_edit_and_recovery_reject_stale(store):
    ingest(store, "first")

    def fail(claim):
        raise RuntimeError("analysis failed")

    with pytest.raises(RuntimeError):
        process_one(store, fail)
    assert process_one(store, lambda claim: [finding(claim.comment_id, claim.text)])
    ingest(store, "second", 1)

    def edit(claim):
        ingest(store, "third", 2)
        return [finding(claim.comment_id, claim.text)]

    assert not process_one(store, edit)
    assert service.detail("v").findings[0].finding.content == "first"

    def recover(claim):
        store.recover()
        return [finding(claim.comment_id, claim.text)]

    assert not process_one(store, recover)
    assert process_one(store, lambda claim: [finding(claim.comment_id, claim.text)])
    assert not process_one(store, lambda claim: [])
    assert service.detail("v").findings[0].finding.content == "third"


def test_concurrent_video_update_retries_without_overwrite(store):
    ingest(store, "first")

    def analyze(claim):
        service.apply("v", [finding("video", "new", kind="video")], 0, True)
        return [finding(claim.comment_id, claim.text)]

    assert not process_one(store, analyze)
    assert [f.finding.content for f in service.detail("v").findings] == ["new"]
    assert process_one(store, lambda claim: [finding(claim.comment_id, claim.text)])
    assert {f.finding.content for f in service.detail("v").findings} == {"new", "first"}


def test_concurrent_workers_retry_and_keep_both_comments(store):
    ingest(store, "first", comment_id="a")
    ingest(store, "second", comment_id="b")
    barrier = Barrier(2)

    def analyze(claim):
        barrier.wait(timeout=10)
        return [finding(claim.comment_id, claim.text)]

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: process_one(store, analyze), range(2)))
    assert sorted(results) == [False, True]
    assert process_one(store, lambda claim: [finding(claim.comment_id, claim.text)])
    assert not process_one(store, lambda claim: [])
    assert {f.finding.content for f in service.detail("v").findings} == {"first", "second"}


def test_preserve_unchanged_fp_and_review_threshold(store):
    ingest(store, "first")
    assert process_one(store, lambda claim: [finding(claim.comment_id, "same")])
    alert = service.detail("v")
    service.decide("v", "false_positive", "user:analyst", "review", alert.version)
    ingest(store, "edited", 1)
    assert process_one(store, lambda claim: [finding(claim.comment_id, "same")])
    alert = service.detail("v")
    assert alert.status == "false_positive" and alert.findings[0].false_positive
    ingest(store, "edited again", 2)
    assert process_one(store, lambda claim: [finding(claim.comment_id, "critical", "critical")])
    assert service.detail("v").status == "pending"


def test_invalid_result_rolls_back_ack(store):
    ingest(store, "first")
    with pytest.raises(ValueError):
        process_one(store, lambda claim: [finding("wrong", "bad")])
    assert process_one(store, lambda claim: [])
    assert service.detail("v") is None
    assert service.current_version("v") == 1
