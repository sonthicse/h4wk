from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine

from h4wk.collectors.models import Channel, Video
from h4wk.monitor.statistics import MonitorStatistics

NOW = datetime(2026, 1, 8, tzinfo=UTC)


def test_latest_metrics_and_missing_values(tmp_path):
    store = MonitorStatistics(create_engine(f"sqlite:///{tmp_path / 'stats.db'}"))
    channel = Channel(id="c", title="C", subscriber_count=0)
    store.save_channel(channel, "api", NOW)
    assert store.channel("c")["subscriber_count"].value == 0
    video = Video(
        id="v", channel_id="c", title="V", published_at=NOW, view_count=10, dislike_count=5
    )
    store.save_video(video, "api", NOW, extra={"share_count": 2})
    store.save_video(
        video.model_copy(update={"view_count": None, "like_count": 3}),
        "other",
        NOW + timedelta(seconds=1),
    )
    values = store.video("v")
    assert (values["view_count"].value, values["view_count"].source) == (10, "api")
    assert values["like_count"].value == 3
    assert values["dislike_count"].value == 5
    assert values["view_count"].observed_at.utcoffset() == timedelta(hours=7)
    store.save_video(
        video.model_copy(update={"view_count": 99, "dislike_count": None}),
        "other",
        NOW + timedelta(seconds=2),
    )
    values = store.video("v")
    assert values["view_count"].value == 99
    assert values["dislike_count"].value == 5
    store.save_video(
        video.model_copy(update={"view_count": 10}),
        "late",
        NOW - timedelta(seconds=1),
        initial=True,
    )
    assert store.video("v")["view_count"].value == 99
    store.save_channel(
        channel.model_copy(update={"subscriber_count": None}), "api", NOW + timedelta(days=30)
    )
    assert store.channel("c")["subscriber_count"].value == 0


def test_video_window_initial_and_validation(tmp_path):
    store = MonitorStatistics(create_engine(f"sqlite:///{tmp_path / 'stats.db'}"))
    video = Video(
        id="v", channel_id="c", title="V", published_at=NOW - timedelta(days=7), view_count=1
    )
    store.save_video(video, "api", NOW)
    assert store.video("v") == {}
    store.save_video(video, "api", NOW, initial=True)
    assert store.video("v")["view_count"].value == 1
    store.save_video(video.model_copy(update={"dislike_count": 4}), "api", NOW, initial=True)
    assert store.video("v")["dislike_count"].value == 4
    for published in (None, NOW + timedelta(seconds=2), NOW - timedelta(days=8)):
        store.save_video(
            video.model_copy(update={"published_at": published, "view_count": 2}),
            "api",
            NOW + timedelta(seconds=1),
        )
    assert store.video("v")["view_count"].value == 1
    with pytest.raises(ValueError):
        store.save_video(video, "api", NOW, initial=True, extra={"share_count": -1})
    with pytest.raises(ValueError):
        store.save_video(video, "api", NOW.replace(tzinfo=None), initial=True)
    assert store.video("v")["view_count"].value == 1
