from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, text

from h4wk.collectors.models import Channel, Comment, Video
from h4wk.monitor.comments import CommentPage
from h4wk.monitor.schedule import MonitorSchedule
from h4wk.monitor.sync import MonitorSync

NOW = datetime(2025, 1, 8, tzinfo=UTC)
INTERVALS = {k: 60 for k in ("new_videos", "comments", "statistics")}


def test_claims_are_unique_and_restart_does_not_replay(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'schedule.db'}")
    first = MonitorSchedule(engine)
    for channel in ("a", "b"):
        first.configure(channel, INTERVALS, NOW)
    second = MonitorSchedule(engine)
    claims = [first.claim(NOW) for _ in range(6)]
    assert all(claims)
    assert len({(claim.channel_id, claim.kind) for claim in claims}) == 6
    assert second.claim(NOW) is None
    for claim in claims:
        assert first.complete(claim, NOW + timedelta(days=3))
    assert second.claim(NOW + timedelta(days=3)) is None
    assert second.claim(NOW + timedelta(days=3, seconds=60)) is not None


def test_initial_discovery_retries_after_restart(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'retry.db'}")
    attempts = []
    dispatched = []

    def listing(channel):
        attempts.append(channel)
        if len(attempts) == 1:
            raise RuntimeError("source unavailable")
        return ["v1", "v2"]

    args = (
        engine,
        lambda: NOW,
        listing,
        None,
        None,
        None,
        lambda channel: (Channel(id=channel, title=""), "fake"),
    )
    sync = MonitorSync(*args, lambda conn, channel, video: video, dispatched.append)
    with pytest.raises(RuntimeError, match="source unavailable"):
        sync.add_channel("a", INTERVALS, 1)
    sync = MonitorSync(*args, lambda conn, channel, video: video, dispatched.append)
    sync.run_due(lambda channel: [])
    assert dispatched == ["v1"]


def test_source_failure_does_not_block_other_schedules(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'failure.db'}")
    calls = []

    def listing(channel):
        calls.append(channel)
        if channel == "a" and calls.count("a") > 1:
            raise RuntimeError("source unavailable")
        return []

    args = (
        engine,
        lambda: NOW,
        listing,
        None,
        None,
        None,
        lambda channel: (Channel(id=channel, title=""), "fake"),
    )
    sync = MonitorSync(*args, lambda conn, channel, video: video, lambda job: None)
    sync.add_channel("a", INTERVALS, 0)
    sync.add_channel("b", INTERVALS, 0)
    with pytest.raises(RuntimeError, match="source unavailable"):
        sync.run_due(lambda channel: [])
    assert calls == ["a", "b", "a", "b"]
    assert sync.schedule.claim(NOW) is None


def test_monitor_lifecycle(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'monitor.db'}")
    calls, dispatched = [], []
    videos = [
        Video(id="recent", channel_id="a", title="", published_at=NOW - timedelta(days=6)),
        Video(id="old", channel_id="a", title="", published_at=NOW - timedelta(days=7)),
        Video(id="missing", channel_id="a", title=""),
    ]

    def metadata(video_id):
        calls.append(("metadata", video_id))
        return Video(
            id=video_id, channel_id="a", title="", published_at=NOW - timedelta(days=1)
        ), "metadata"

    def pages(video_id):
        calls.append(("comments", video_id))
        return [CommentPage(video_id, "fake", "all", False, [Comment(id="c", text="hello")])]

    def video_stats(video_id):
        calls.append(("statistics", video_id))
        return Video(
            id=video_id,
            channel_id="a",
            title="",
            published_at=NOW - timedelta(days=1),
            view_count=5,
        ), "stats"

    def job(conn, channel_id, video_id):
        conn.execute(text("INSERT INTO jobs VALUES (:id)"), {"id": video_id})
        return video_id

    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE jobs (id TEXT PRIMARY KEY)"))
    sync = MonitorSync(
        engine,
        lambda: NOW,
        lambda channel: ["recent", "old", "missing"],
        metadata,
        pages,
        video_stats,
        lambda channel: (Channel(id=channel, title="", subscriber_count=2), "channel"),
        job,
        dispatched.append,
    )
    sync.add_channel("a", INTERVALS, 1)
    sync.add_channel("b", INTERVALS, 0)
    assert dispatched == ["recent"]
    sync.run_due(lambda channel: videos if channel == "a" else [])
    assert ("comments", "old") not in calls
    assert ("statistics", "old") not in calls
    assert calls.index(("metadata", "missing")) < calls.index(("comments", "missing"))
    assert sync.statistics.channel("b")["subscriber_count"].value == 2
    claims = [sync.comments.claim(), sync.comments.claim()]
    assert all(claim and claim.text == "hello" for claim in claims)
    for claim in claims:
        sync.comments.ack(claim)
    sync.archive("a")
    sync.restore("a")
    sync.run_due(lambda channel: videos if channel == "a" else [])
    assert sync.comments.claim() is None
    assert dispatched == ["recent"]
    calls.clear()
    sync.run_due(lambda channel: videos if channel == "a" else [])
    assert calls == []


def test_job_creation_rolls_back_and_dispatch_failure_survives_restart(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'monitor.db'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE jobs (id TEXT PRIMARY KEY)"))

    def job(conn, channel, video):
        conn.execute(text("INSERT INTO jobs VALUES (:id)"), {"id": video})
        raise RuntimeError("failed")

    args = (engine, lambda: NOW, lambda channel: ["v"], None, None, None, None)
    sync = MonitorSync(*args, job, lambda job_id: None)
    with pytest.raises(RuntimeError):
        sync.add_channel("a", INTERVALS, 1)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM jobs")).scalar_one() == 0

    def good_job(conn, channel, video):
        conn.execute(text("INSERT INTO jobs VALUES (:id)"), {"id": video})
        return video

    def fail_dispatch(job_id):
        raise RuntimeError("dispatch")

    sync = MonitorSync(*args, good_job, fail_dispatch)
    with pytest.raises(RuntimeError):
        sync.add_channel("a", INTERVALS, 1)
    retried = []
    sync = MonitorSync(*args, good_job, retried.append)
    sync.add_channel("a", INTERVALS, 1)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM jobs")).scalar_one() == 1
        assert conn.execute(text("SELECT count(*) FROM monitor_known_videos")).scalar_one() == 1
    # Dispatch không được thử lại ở đây; worker phải khôi phục job queued bền vững.
    assert retried == []
