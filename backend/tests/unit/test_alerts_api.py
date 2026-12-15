from fastapi.testclient import TestClient

from h4wk.alerts.service import FindingInput, apply, decide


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
        ("post", "/api/alerts/v/decisions"),
        ("put", "/api/alerts/v/findings/k"),
    ]:
        assert getattr(anon_client, method)(path).status_code == 401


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
            {"video_id": "a", "version": 1, "status": "pending", "severity": "low", "active": True}
        ],
        "total": 3,
    }
    assert [x["video_id"] for x in client.get("/api/alerts").json()["items"]] == ["c", "a", "b"]
    assert (
        client.get(
            "/api/alerts", params={"q": "b", "status": "confirmed", "severity": "critical"}
        ).json()["total"]
        == 1
    )
    assert client.get("/api/alerts", params={"limit": 0}).status_code == 422
    assert client.get("/api/alerts", params={"status": "invalid"}).status_code == 422
    decide("a", "false_positive", "user:test", "", 1)
    items = client.get("/api/alerts").json()["items"]
    assert next(x for x in items if x["video_id"] == "a")["severity"] is None
    assert all(x["video_id"] != "removed" for x in items)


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
