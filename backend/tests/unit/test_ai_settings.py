import httpx2
import pytest
from sqlmodel import Session

from h4wk.analysis import providers as adapter
from h4wk.core import ai_settings


def test_roundtrip_and_validation(client, data_dir):
    response = client.get("/api/settings/ai")
    assert response.status_code == 200
    body = response.json()
    assert [p["provider"] for p in body["providers"]] == ["onejev", "jev"]
    assert not any(p["enabled"] for p in body["providers"])
    body["providers"].reverse()
    assert client.put("/api/settings/ai", json=body).json() == body
    assert client.get("/api/settings/ai").json() == body
    body["providers"][1] = body["providers"][0]
    assert client.put("/api/settings/ai", json=body).status_code == 422


def test_auth_and_provider_test(client, anon_client, monkeypatch, dotenv):
    # client và anon_client cùng phiên; xóa cookie để kiểm tra 401 rồi đăng nhập lại.
    cookie = dict(anon_client.cookies)
    anon_client.cookies.clear()
    assert anon_client.get("/api/settings/ai").status_code == 401
    assert anon_client.post("/api/settings/ai/jev/test").status_code == 401
    anon_client.cookies.update(cookie)
    assert client.post("/api/settings/ai/unknown/test").status_code == 422
    dotenv["TYPESAFE_API_KEY"] = "secret-example-value"
    requests = []

    def handler(request):
        requests.append(request)
        return httpx2.Response(200, json={"answers": {"test": {"noul": 0.5}}})

    real_ask = adapter.ask

    def fake_ask(*args, **kwargs):
        with httpx2.Client(transport=httpx2.MockTransport(handler)) as http:
            return real_ask(*args, **kwargs, client=http)

    monkeypatch.setattr(adapter, "ask", fake_ask)
    response = client.post("/api/settings/ai/jev/test")
    assert response.status_code == 200
    assert response.json()["text"]["ok"] and response.json()["image"]["ok"]
    assert len(requests) == 2 and all(r.url.host == "api.typesafe.ai" for r in requests)
    assert "secret-example-value" not in response.text
    from pathlib import Path

    assert b"secret-example-value" not in Path(ai_settings.get_engine().url.database).read_bytes()


def test_cooldown(data_dir):
    ai_settings.update_cooldowns(
        [{"provider": "onejev", "paused_until": "2099-01-01T00:00:00+00:00"}]
    )
    assert ai_settings.providers()[0].paused
    ai_settings.update_cooldowns(
        [{"provider": "onejev", "paused_until": "2098-01-01T00:00:00+00:00"}]
    )
    with Session(ai_settings.get_engine()) as session:
        assert session.get(ai_settings.AICooldownRow, "onejev").paused_until.year == 2099


@pytest.mark.parametrize("status", [429, 503])
def test_test_endpoint_respects_cooldown(client, monkeypatch, status):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx2.Response(status, headers={"Retry-After": "3600"})

    real_ask = adapter.ask

    def fake_ask(*args, **kwargs):
        with httpx2.Client(transport=httpx2.MockTransport(handler)) as http:
            return real_ask(*args, **kwargs, client=http)

    monkeypatch.setattr(adapter, "ask", fake_ask)
    response = client.post("/api/settings/ai/onejev/test")
    assert response.status_code == 200
    assert not response.json()["text"]["ok"] and not response.json()["image"]["ok"]
    assert len(requests) == 1
    response = client.post("/api/settings/ai/onejev/test")
    assert response.status_code == 200
    assert len(requests) == 1
    assert ai_settings.providers()[0].paused
