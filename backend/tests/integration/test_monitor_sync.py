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


def test_schedule_collection_id_is_stable_across_restart_and_changes_each_run(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'collection-id.db'}")
    dispatched = []
    ids = []
    source_channels = []
    clock = [NOW]

    class BoundSources:
        def __init__(self, collection_id):
            ids.append(collection_id)

        def list_videos(self, channel):
            source_channels.append(channel)
            return []

        def metadata(self, video_id):
            raise AssertionError("no videos should need metadata")

        def comments(self, video_id):
            raise AssertionError("no videos should need comments")

        def video_statistics(self, video_id):
            raise AssertionError("no videos should need statistics")

        def channel_statistics(self, channel_id):
            return Channel(id=channel_id, title=""), "fake"

    def make_sync():
        return MonitorSync(
            engine,
            lambda: clock[0],
            lambda channel: (_ for _ in ()).throw(AssertionError("unbound discovery")),
            None,
            None,
            None,
            lambda channel: (Channel(id=channel, title=""), "fake"),
            lambda conn, channel, video: video,
            dispatched.append,
            source_factory=BoundSources,
        )

    first = make_sync()
    first.add_channel("a", INTERVALS, 0)
    assert ids == []

    restarted = make_sync()
    restarted.run_due(lambda channel: [])
    assert ids == [
        "monitor:a:new_videos:1736294400.000000",
        "monitor:a:comments:1736294400.000000",
        "monitor:a:statistics:1736294400.000000",
    ]
    assert len(set(ids)) == 3
    assert source_channels == ["a"]
    assert dispatched == []

    retried = make_sync()
    retried.run_due(lambda channel: [])
    assert len(ids) == 3
    assert source_channels == ["a"]

    with engine.begin() as conn:
        conn.execute(
            text("UPDATE monitor_schedules SET next_at=:next WHERE channel_id='a'"),
            {"next": (NOW + timedelta(seconds=60)).timestamp()},
        )
    clock[0] = NOW + timedelta(seconds=60)
    next_run = make_sync()
    next_run.run_due(lambda channel: [])
    assert ids[-3:] == [
        "monitor:a:new_videos:1736294460.000000",
        "monitor:a:comments:1736294460.000000",
        "monitor:a:statistics:1736294460.000000",
    ]
    assert len(source_channels) == 2


def test_source_failure_does_not_block_other_schedules(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'failure.db'}")
    calls = []

    def listing(channel):
        calls.append(channel)
        if channel == "a" and calls.count("a") > 1:
            raise RuntimeError("source unavailable")
        return []

    def subscribers(channel):
        if channel == "a":
            raise RuntimeError("subscriber source unavailable")
        return Channel(id=channel, title="", subscriber_count=0), "fake"

    args = (
        engine,
        lambda: NOW,
        listing,
        None,
        None,
        None,
        subscribers,
    )
    sync = MonitorSync(*args, lambda conn, channel, video: video, lambda job: None)
    sync.add_channel("a", INTERVALS, 0)
    sync.add_channel("b", INTERVALS, 0)
    sync.statistics.save_channel(Channel(id="a", title="", subscriber_count=5), "last-good", NOW)
    with pytest.raises(ExceptionGroup, match="Monitor schedules failed") as caught:
        sync.run_due(lambda channel: [])
    assert {str(error) for error in caught.value.exceptions} == {
        "source unavailable",
        "subscriber source unavailable",
    }
    saved = sync.statistics.channel("a")["subscriber_count"]
    assert (saved.value, saved.source, saved.observed_at) == (5, "last-good", NOW)
    assert sync.statistics.channel("b")["subscriber_count"].value == 0
    assert calls == ["a", "b", "a", "b"]
    assert sync.schedule.claim(NOW) is None


def test_backward_clock_does_not_repeat_claims(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'clock.db'}")
    clock = [NOW]
    calls = []
    ticks = []

    def now():
        ticks.append(None)
        if len(ticks) > 50:
            raise AssertionError("schedule repeated")
        return clock[0]

    def listing(channel):
        calls.append(channel)
        if len(calls) > 4:
            raise AssertionError("schedule repeated")
        return []

    sync = MonitorSync(
        engine,
        now,
        listing,
        None,
        None,
        None,
        lambda channel: (Channel(id=channel, title=""), "fake"),
        lambda conn, channel, video: video,
        lambda job: None,
    )
    for channel in ("a", "b"):
        sync.add_channel(channel, INTERVALS, 0)
    clock[0] = NOW

    def backwards(channel):
        clock[0] = NOW - timedelta(minutes=2)
        return listing(channel)

    sync.list_videos = backwards
    sync.run_due(lambda channel: [])
    assert calls == ["a", "b", "a", "b"]
    with engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM monitor_schedules WHERE next_at<=:cutoff"),
                {"cutoff": NOW.timestamp()},
            ).scalar_one()
            == 0
        )


@pytest.mark.parametrize("limit", [0, 1])
def test_legacy_channel_waits_for_initial_limit(tmp_path, limit):
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE monitor_channels (channel_id TEXT PRIMARY KEY, "
                "active INTEGER NOT NULL DEFAULT 1, initialized INTEGER NOT NULL DEFAULT 0)"
            )
        )
        conn.execute(text("INSERT INTO monitor_channels VALUES ('a', 1, 0)"))
    dispatched = []
    sync = MonitorSync(
        engine,
        lambda: NOW,
        lambda channel: ["v1", "v2"],
        None,
        None,
        None,
        lambda channel: (Channel(id=channel, title=""), "fake"),
        lambda conn, channel, video: video,
        dispatched.append,
    )
    sync.schedule.configure("a", INTERVALS, NOW)
    sync.run_due(lambda channel: [])
    with engine.connect() as conn:
        assert conn.execute(text("SELECT initialized FROM monitor_channels")).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM monitor_known_videos")).scalar_one() == 0
    sync.add_channel("a", INTERVALS, limit)
    assert dispatched == (["v1"] if limit else [])
    with engine.connect() as conn:
        assert conn.execute(text("SELECT initialized FROM monitor_channels")).scalar_one() == 1
        assert conn.execute(text("SELECT count(*) FROM monitor_known_videos")).scalar_one() == 2


@pytest.mark.parametrize("legacy", [False, True])
def test_discovery_only_queues_new_uploads_after_initial_sync(tmp_path, legacy):
    engine = create_engine(f"sqlite:///{tmp_path / 'discovery.db'}")
    clock = [NOW]
    listed = ["initial"]
    published = {}
    checked, dispatched = [], []

    def metadata(video_id):
        checked.append(video_id)
        return Video(
            id=video_id, channel_id="a", title="", published_at=published.get(video_id)
        ), "fake"

    def make_sync():
        return MonitorSync(
            engine,
            lambda: clock[0],
            lambda _: listed,
            metadata,
            None,
            None,
            lambda channel: (Channel(id=channel, title=""), "fake"),
            lambda conn, channel, video: video,
            dispatched.append,
        )

    sync = make_sync()
    sync.add_channel("a", INTERVALS, 1)
    assert dispatched == ["initial"]
    assert checked == []
    if legacy:
        with engine.begin() as conn:
            conn.exec_driver_sql("DROP TABLE monitor_channels")
            conn.exec_driver_sql(
                "CREATE TABLE monitor_channels (channel_id TEXT PRIMARY KEY, active INTEGER, "
                "initialized INTEGER, initial_limit INTEGER)"
            )
            conn.exec_driver_sql("INSERT INTO monitor_channels VALUES ('a', 1, 1, 1)")
            conn.exec_driver_sql(
                'CREATE TABLE jobs ("trigger" TEXT, operation TEXT, created_at TEXT)'
            )
            conn.exec_driver_sql(
                "INSERT INTO jobs VALUES ('system:monitor:a', 'collect', '2025-01-08 00:00:00')"
            )

    clock[0] += timedelta(minutes=2)
    listed.extend(["old", "new", "undated"])
    published.update(old=NOW - timedelta(seconds=1), new=NOW + timedelta(seconds=1))
    sync = make_sync()
    sync.run_due(lambda _: [])
    assert dispatched == ["initial", "new"]

    clock[0] += timedelta(minutes=1)
    published["undated"] = NOW + timedelta(seconds=2)
    sync.run_due(lambda _: [])
    assert dispatched == ["initial", "new", "undated"]
    assert checked == ["old", "new", "undated", "undated"]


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
    assert sync.schedule.claim(NOW) is None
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


def test_failed_video_does_not_block_later_videos(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'videos.db'}")
    attempted = []

    def statistics(video_id):
        attempted.append(video_id)
        if video_id == "v1":
            raise RuntimeError("source unavailable")
        return Video(id=video_id, channel_id="a", title="", view_count=3), "fake"

    sync = MonitorSync(
        engine,
        lambda: NOW,
        lambda _: [],
        None,
        lambda _: [],
        statistics,
        lambda channel: (Channel(id=channel, title=""), "fake"),
        lambda *args: "job",
        lambda _: None,
    )
    sync.add_channel("a", INTERVALS, 0)
    with pytest.raises(RuntimeError, match="source unavailable"):
        sync.run_due(
            lambda _: [
                Video(id=v, channel_id="a", title="", published_at=NOW) for v in ("v1", "v2")
            ]
        )
    assert attempted == ["v1", "v2"]
