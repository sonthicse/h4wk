import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from h4wk.alerts.service import FindingInput, apply, decide
from h4wk.core.db import get_engine
from h4wk.evidence.catalog import RunCatalog


def finding(source: str, severity: str) -> FindingInput:
    return FindingInput(
        source_kind="comment",
        source_id=source,
        location="body",
        content="text",
        entity=None,
        category="hate",
        severity=severity,
    )


def test_auth(anon_client: TestClient) -> None:
    for method, path in [
        ("get", "/api/alerts"),
        ("get", "/api/alerts/v"),
        ("get", "/api/alerts/v/preview"),
        ("post", "/api/alerts/v/decisions"),
        ("put", "/api/alerts/v/findings/k"),
    ]:
        assert getattr(anon_client, method)(path).status_code == 401


def test_retired_review_api_is_not_routed(client: TestClient) -> None:
    for path in (
        "/api/review/queue",
        "/api/review/videos",
        "/api/findings",
        "/api/videos/v/verdict",
        "/api/videos",
        "/api/watchlist",
        "/api/settings/watchlist",
    ):
        assert client.get(path).status_code == 404
    assert client.post("/api/findings/f/decision", json={"status": "confirmed"}).status_code == 404
    assert client.post("/api/reanalyze", json={}).status_code == 404
    assert (
        client.post("/api/collect", json={"url": "h4wkDemo001", "level": "text"}).status_code == 422
    )
    assert client.get("/api/alerts").json() == {"items": [], "total": 0}


def test_list_filters_order_and_pagination(client: TestClient) -> None:
    apply("a", [finding("a", "low")], 0, True)
    apply("b", [finding("b", "critical")], 0, True)
    apply("c", [finding("c", "high")], 0, True)
    decide("b", "confirmed", "user:test", "", 1)
    apply("removed", [finding("r", "critical")], 0, True)
    apply("removed", [], 1, True)
    r = client.get("/api/alerts", params={"offset": 1, "limit": 1})
    assert r.status_code == 200
    assert r.json() == {
        "items": [
            {
                "video_id": "a",
                "version": 1,
                "status": "pending",
                "severity": "low",
                "active": True,
                "title": None,
                "published_at": None,
                "finding_count": 1,
            }
        ],
        "total": 3,
    }
    assert [x["video_id"] for x in client.get("/api/alerts").json()["items"]] == ["c", "a", "b"]
    assert [
        x["video_id"] for x in client.get("/api/alerts?sort=recent&limit=2").json()["items"]
    ] == ["c", "b"]
    assert (
        client.get(
            "/api/alerts", params={"q": "b", "status": "confirmed", "severity": "critical"}
        ).json()["total"]
        == 1
    )
    with get_engine().begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO catalog_videos (id, title, published_at) VALUES (?, ?, ?), (?, ?, ?)",
            (
                "a",
                "Shared title A",
                "2026-01-02T09:00:00+07:00",
                "b",
                "Shared title B",
                "2026-01-01T09:00:00+07:00",
            ),
        )
    result = client.get(
        "/api/alerts", params={"q": "shared TITLE", "sort": "newest", "limit": 1}
    ).json()
    assert result["total"] == 2
    assert result["items"][0]["title"] == "Shared title A"
    assert result["items"][0]["finding_count"] == 1
    assert client.get("/api/alerts", params={"sort": "invalid"}).status_code == 422
    assert client.get("/api/alerts", params={"limit": 0}).status_code == 422
    assert client.get("/api/alerts", params={"status": "invalid"}).status_code == 422
    decide("a", "false_positive", "user:test", "", 1)
    items = client.get("/api/alerts").json()["items"]
    assert next(x for x in items if x["video_id"] == "a")["severity"] is None
    assert all(x["video_id"] != "removed" for x in items)


def test_preview_uses_saved_thumbnail(client: TestClient, data_dir: Path) -> None:
    video, capture = "h4wkDemo001", "20261118T160000"
    sample = Path(__file__).parents[1] / "fixtures" / "captures" / video / "captures" / capture
    target = data_dir / "videos" / video / "captures" / capture
    shutil.copytree(sample, target)
    RunCatalog(get_engine(), data_dir).register_capture(target)
    result = client.get(f"/api/alerts/{video}/preview").json()
    assert result["title"] != video and result["channel"]
    assert result["capture"] == capture
    assert client.get(
        f"/api/videos/{video}/captures/{capture}/files/{result['thumbnail']}"
    ).is_success
    assert client.get("/api/alerts/no-capture/preview").json() is None


def test_detail_decisions_and_mark(client: TestClient) -> None:
    f = finding("a", "high")
    apply("v", [f], 0, True)
    assert client.get("/api/alerts/v").json()["version"] == 1
    path = "/api/alerts/v/decisions"
    assert (
        client.post(
            path, json={"expected_version": 1, "status": "confirmed", "note": "", "actor": "fake"}
        ).status_code
        == 422
    )
    r = client.post(path, json={"expected_version": 1, "status": "confirmed", "note": ""})
    assert r.status_code == 200
    assert r.json()["decisions"][0]["by"].startswith("user:")
    assert (
        client.post(
            path, json={"expected_version": 1, "status": "confirmed", "note": ""}
        ).status_code
        == 409
    )
    mark = f"/api/alerts/v/findings/{f.key}"
    assert (
        client.put(
            mark, json={"expected_version": 2, "false_positive": True, "extra": 1}
        ).status_code
        == 422
    )
    assert (
        client.put(mark, json={"expected_version": 2, "false_positive": True}).json()["severity"]
        is None
    )
    assert (
        client.put(mark, json={"expected_version": 2, "false_positive": False}).status_code == 409
    )
    assert (
        client.put(
            "/api/alerts/v/findings/missing", json={"expected_version": 3, "false_positive": True}
        ).status_code
        == 404
    )
    assert client.get("/api/alerts/missing").status_code == 404
    assert (
        client.post(
            "/api/alerts/missing/decisions",
            json={"expected_version": 0, "status": "confirmed", "note": ""},
        ).status_code
        == 404
    )
