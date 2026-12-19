import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import text

from h4wk.collectors.models import Channel
from h4wk.core.db import get_engine
from h4wk.monitor.schedule import KINDS, MonitorSchedule
from h4wk.monitor.statistics import MonitorStatistics


def test_comment_queue_distinguishes_provider_state(client, monkeypatch):
    from h4wk.analysis.providers import Provider
    from h4wk.core import ai_settings

    for providers, state in [
        ([], "disabled"),
        ([Provider("onejev", "fixture", paused=True)], "paused"),
    ]:
        monkeypatch.setattr(ai_settings, "providers", lambda providers=providers: providers)
        assert client.get("/api/monitor/comment-queue").json() == {
            "pending": 0,
            "provider_state": state,
            "last_processed_at": None,
            "last_error_at": None,
            "last_error": None,
        }


def test_monitor_read_api(client: TestClient):
    engine = get_engine()
    MonitorSchedule(engine)
    MonitorStatistics(engine)
    with engine.begin() as conn:
        conn.execute(
            text("""CREATE TABLE monitor_channels (
            channel_id TEXT PRIMARY KEY, active INTEGER NOT NULL DEFAULT 1,
            initialized INTEGER NOT NULL DEFAULT 0, initial_limit INTEGER)""")
        )
        conn.execute(
            text("INSERT INTO monitor_channels VALUES ('active', 1, 0, 2), ('archived', 0, 0, 2)")
        )
    now = datetime(2026, 12, 16, 12, tzinfo=timezone(timedelta(hours=7)))
    MonitorSchedule(engine).configure("active", dict.fromkeys(KINDS, 60), now)
    MonitorSchedule(engine).archive("archived")
    with engine.begin() as conn:
        conn.execute(
            text("DELETE FROM monitor_schedules WHERE channel_id='active' AND kind='statistics'")
        )
        conn.execute(
            text("""UPDATE monitor_schedules SET next_at=0, claim_token='claimed'
                WHERE channel_id='active' AND kind='comments'""")
        )
    MonitorStatistics(engine).save_channel(
        Channel(
            id="active",
            title="Sample Channel",
            handle="@sample",
            subscriber_count=0,
            avatar_url="https://yt3.googleusercontent.com/sample",
        ),
        "ytapi",
        now,
    )

    assert client.get("/api/monitor/channels?q=sample").json() == {
        "items": [
            {
                "id": "active",
                "active": True,
                "title": "Sample Channel",
                "handle": "@sample",
                "avatar_url": "https://yt3.googleusercontent.com/sample",
                "subscriber_count": 0,
                "workspace_videos": 0,
            }
        ],
        "total": 1,
    }
    assert client.get("/api/monitor/channels?scope=archived").json() == {
        "items": [
            {
                "id": "archived",
                "active": False,
                "title": None,
                "handle": None,
                "avatar_url": None,
                "subscriber_count": None,
                "workspace_videos": 0,
            }
        ],
        "total": 1,
    }
    assert client.get("/api/monitor/channels?offset=1&limit=1").json() == {"items": [], "total": 1}
    detail = client.get("/api/monitor/channels/active")
    assert detail.status_code == 200
    body = detail.json()
    assert body["id"] == "active" and body["active"] is True
    assert (body["title"], body["handle"], body["metadata_source"]) == (
        "Sample Channel",
        "@sample",
        "ytapi",
    )
    assert client.get("/api/monitor/channels?q=missing").json()["total"] == 0
    assert [row["kind"] for row in body["schedules"]] == ["new_videos", "comments"]
    assert body["schedules"][1]["next_at"].startswith("1970-01-01T07:00:00+07:00")
    assert body["schedules"][1]["running"] is True
    assert body["schedules"][0]["running"] is False
    assert body["subscribers"] == {"value": 0, "source": "ytapi", "observed_at": now.isoformat()}
    assert client.get("/api/monitor/channels/missing").status_code == 404

    base = "/api/monitor/channels/active"
    assert client.post(f"{base}/archive").status_code == 204
    assert client.get("/api/monitor/channels").json()["total"] == 0
    archived = client.get(base).json()
    assert archived["active"] is False and archived["subscribers"] == body["subscribers"]
    assert archived["schedules"] == body["schedules"]
    assert MonitorSchedule(engine).claim(now) is None
    assert client.post(f"{base}/restore").status_code == 204
    restored = client.get(base).json()
    assert restored["active"] is True and restored["subscribers"] == body["subscribers"]
    assert restored["schedules"][1]["running"] is True
    assert restored["schedules"][1]["next_at"] != archived["schedules"][1]["next_at"]
    assert client.post(f"{base}/restore").status_code == 204
    assert client.get(base).json() == restored
    assert client.post("/api/monitor/channels/missing/archive").status_code == 404


def test_monitor_video_thumbnail_uses_saved_capture(client, data_dir):
    from h4wk.evidence.catalog import RunCatalog

    video_id = "h4wkDemo001"
    sample = (
        Path(__file__).parents[1]
        / "fixtures"
        / "captures"
        / video_id
        / "captures"
        / "20261118T160000"
    )
    capture = data_dir / "videos" / video_id / "captures" / sample.name
    shutil.copytree(sample, capture)
    RunCatalog(get_engine(), data_dir).register_capture(capture)
    response = client.get(f"/api/monitor/videos/{video_id}/thumbnail")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content == (capture / "sources/ytdlp/maxres.jpg").read_bytes()
    assert client.get("/api/monitor/videos/missing/thumbnail").status_code == 404


def test_video_search_counts_before_paging(client, data_dir):
    from h4wk.evidence.catalog import RunCatalog

    engine = get_engine()
    RunCatalog(engine, data_dir)
    with engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO catalog_videos (id, title, channel_id, published_at) VALUES
            ('a', 'Shared video', 'ch', '2026-12-15T12:00:00+07:00'),
            ('b', 'Shared newest', 'ch', '2026-12-16T12:00:00+07:00'),
            ('c', 'Shared other channel', 'other', NULL)""")
        )
    page = client.get(
        "/api/monitor/videos", params={"channel_id": "ch", "q": "SHARED", "limit": 1}
    ).json()
    assert page["total"] == 2 and [item["id"] for item in page["items"]] == ["b"]
    assert page["items"][0]["alert_status"] is None
    assert client.get("/api/monitor/videos", params={"q": "%"}).json()["total"] == 0


def test_change_schedule_interval_preserves_current_claim_and_other_schedules(client):
    engine = get_engine()
    schedule = MonitorSchedule(engine)
    MonitorStatistics(engine)
    now = datetime(2026, 12, 16, 12, tzinfo=timezone(timedelta(hours=7)))
    with engine.begin() as conn:
        conn.execute(
            text("CREATE TABLE monitor_channels (channel_id TEXT PRIMARY KEY, active INTEGER)")
        )
        conn.execute(text("INSERT INTO monitor_channels VALUES ('a', 1)"))
    schedule.configure("a", dict.fromkeys(KINDS, 60), now)
    claim = schedule.claim(now)
    assert claim and claim.kind == "new_videos"
    base = "/api/monitor/channels/a"
    path = f"{base}/schedules/new_videos"
    before = client.get(base).json()["schedules"]
    for invalid in (0, True, 1.5, 2**31):
        assert client.patch(path, json={"interval_seconds": invalid}).status_code == 422
    assert client.patch(path, json={"interval_seconds": 120}).status_code == 204
    during = client.get(base).json()["schedules"]
    assert during[0] == before[0] | {"interval_seconds": 120}
    assert during[1:] == before[1:]
    assert schedule.complete(claim, now)
    after = client.get(base).json()["schedules"]
    assert after[0]["next_at"] == (now + timedelta(seconds=120)).isoformat()
    assert client.post(f"{base}/archive").status_code == 204
    assert client.patch(path, json={"interval_seconds": 180}).status_code == 204
    archived = client.get(base).json()
    assert not archived["active"]
    assert archived["schedules"][0] == after[0] | {"interval_seconds": 180}
    assert schedule.claim(now + timedelta(days=1)) is None
    assert (
        client.patch(path.replace("/a/", "/missing/"), json={"interval_seconds": 120}).status_code
        == 404
    )


def test_add_monitor_channel_without_collecting(client: TestClient):
    channel = "UC" + "a" * 22
    endpoint = "/api/monitor/channels"
    data = {"url": f"https://www.youtube.com/channel/{channel}", "initial_videos": 3}
    result = client.post(endpoint, json=data)
    assert result.status_code == 201, result.text
    assert result.json()["id"] == channel and result.json()["active"] is True
    detail = client.get(f"{endpoint}/{channel}").json()
    assert [row["kind"] for row in detail["schedules"]] == list(KINDS)
    assert all(row["interval_seconds"] > 0 and not row["running"] for row in detail["schedules"])
    assert client.get("/api/jobs").json() == []
    with get_engine().connect() as conn:
        row = conn.execute(text("SELECT initialized, initial_limit FROM monitor_channels")).one()
        assert tuple(row) == (0, 3)
    assert client.post(endpoint, json=data | {"initial_videos": 8}).status_code == 409
    assert client.get(f"{endpoint}/{channel}").json() == detail
    assert client.post(endpoint, json={"url": "h4wkDemo001"}).status_code == 400
    assert client.post(endpoint, json=data | {"initial_videos": True}).status_code == 422


def test_monitor_read_requires_login(anon_client: TestClient):
    assert anon_client.get("/api/monitor/channels").status_code == 401
    assert anon_client.get("/api/monitor/channels/anything").status_code == 401
    assert anon_client.post("/api/monitor/channels/anything/archive").status_code == 401
    assert anon_client.post("/api/monitor/channels/anything/restore").status_code == 401


def test_monitor_read_empty_list(client: TestClient):
    assert client.get("/api/monitor/channels").json() == {"items": [], "total": 0}


def test_monitor_scope_and_pagination_validation(client: TestClient):
    assert client.get("/api/monitor/channels?scope=invalid").status_code == 422
    assert client.get("/api/monitor/channels?limit=0").status_code == 422
    assert client.get("/api/monitor/channels?offset=-1").status_code == 422
