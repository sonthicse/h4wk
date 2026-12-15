from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine

from h4wk.monitor.schedule import MonitorSchedule, sync_video_due


@pytest.fixture
def clock():
    return datetime(2025, 1, 10, tzinfo=UTC)


def test_independent_claims_restart_and_completion(tmp_path, clock):
    engine = create_engine(f"sqlite:///{tmp_path / 'monitor.db'}")
    monitor = MonitorSchedule(engine)
    for channel in ("one", "two"):
        monitor.configure(channel, {"new_videos": 60, "comments": 120, "statistics": 180}, clock)
    claims = [monitor.claim(clock) for _ in range(6)]
    assert all(claims)
    assert len({(c.channel_id, c.kind) for c in claims}) == 6
    assert monitor.claim(clock) is None
    first = claims[0]
    monitor.complete(first, clock + timedelta(seconds=10))
    assert monitor.claim(clock + timedelta(seconds=69)) is None
    again = monitor.claim(clock + timedelta(seconds=70))
    assert (again.channel_id, again.kind) == (first.channel_id, first.kind)
    assert not monitor.complete(first, clock + timedelta(seconds=71))
    # Chỉ gọi khôi phục khi tiến trình cũ chắc chắn đã dừng.
    monitor = MonitorSchedule(engine)
    monitor.recover(clock + timedelta(days=1))
    recovered = [monitor.claim(clock + timedelta(days=1)) for _ in range(6)]
    assert all(recovered)
    assert not monitor.complete(again, clock + timedelta(days=1))
    assert monitor.claim(clock + timedelta(days=1)) is None
    for claim in recovered:
        monitor.complete(claim, clock + timedelta(days=1))
    assert monitor.claim(clock + timedelta(days=1)) is None


def test_archive_restore_and_stale_claim(tmp_path, clock):
    monitor = MonitorSchedule(create_engine(f"sqlite:///{tmp_path / 'monitor.db'}"))
    monitor.configure("one", {"new_videos": 10, "comments": 20, "statistics": 30}, clock)
    claim = monitor.claim(clock)
    monitor.archive("one")
    assert monitor.claim(clock) is None
    monitor.restore("one", clock)
    claims = [monitor.claim(clock) for _ in range(3)]
    assert sum(item is not None for item in claims) == 2
    assert monitor.complete(claim, clock)
    assert monitor.claim(clock) is None
    assert monitor.claim(clock + timedelta(seconds=10)) is not None


def test_concurrent_claims_are_atomic(tmp_path, clock):
    monitor = MonitorSchedule(create_engine(f"sqlite:///{tmp_path / 'monitor.db'}"))
    monitor.configure("one", {"new_videos": 10, "comments": 20, "statistics": 30}, clock)
    with ThreadPoolExecutor(max_workers=12) as pool:
        claims = list(pool.map(lambda _: monitor.claim(clock), range(12)))
    claimed = [claim for claim in claims if claim is not None]
    assert len(claimed) == 3
    assert len({claim.kind for claim in claimed}) == 3


def test_video_seven_day_boundary_and_missing_date(clock):
    assert sync_video_due(clock - timedelta(days=7) + timedelta(microseconds=1), clock)
    assert not sync_video_due(clock - timedelta(days=7), clock)
    assert not sync_video_due(clock + timedelta(seconds=1), clock)
    assert not sync_video_due(None, clock)
    with pytest.raises(ValueError):
        sync_video_due(datetime(2025, 1, 1), clock)
