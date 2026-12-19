from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest
from sqlalchemy import text
from sqlmodel import Session

from h4wk.analysis import providers as adapter
from h4wk.core import ai_settings
from h4wk.core.ai_settings import AISettings


def test_roundtrip_and_validation(client, data_dir):
    response = client.get("/api/settings/ai")
    assert response.status_code == 200
    body = response.json()
    assert [p["provider"] for p in body["providers"]] == ["onejev", "jev"]
    assert [p["enabled"] for p in body["providers"]] == [True, False]
    assert all("model" not in p for p in body["providers"])
    assert all("images" not in p for p in body["providers"])
    invalid = {"providers": [dict(body["providers"][0], images=False), body["providers"][1]]}
    assert client.put("/api/settings/ai", json=invalid).status_code == 422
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
    assert b"secret-example-value" not in Path(ai_settings.get_engine().url.database).read_bytes()


def test_job_settings_snapshot_keeps_model_priority_endpoint_and_secret_out(data_dir, dotenv):
    from h4wk.core.db import JobRow, get_engine

    current = AISettings.model_validate(ai_settings.load().model_dump())
    current.providers[0].enabled = True
    current.providers[0].endpoint = "http://127.0.0.1:8001/v1/systemone"
    current.providers[1].enabled = True
    ai_settings.save(current)

    job = JobRow(
        id="j_test",
        target="url",
        video_id="video",
        level="full",
        trigger="manual",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        ai_config=current.model_dump_json(),
    )
    current.providers[0].endpoint = "http://127.0.0.1:9000/v1/systemone"
    ai_settings.save(current)
    dotenv["TYPESAFE_API_KEY"] = "snapshot-test-secret"
    ai_settings.update_cooldowns(
        [{"provider": "onejev", "paused_until": "2099-01-01T00:00:00+00:00"}]
    )

    providers = ai_settings.providers(AISettings.model_validate_json(job.ai_config))
    assert [p.model for p in providers] == ["jev-latest", "jev-latest"]
    assert providers[0].endpoint == "http://127.0.0.1:8001/v1/systemone"
    assert providers[0].enabled and providers[1].enabled
    assert providers[1].secret == "snapshot-test-secret"
    assert providers[0].paused and not providers[1].paused
    assert "snapshot-test-secret" not in job.ai_config
    with Session(get_engine()) as session:
        session.add(job)
        session.commit()
        row = session.get(JobRow, "j_test")
        assert row is not None and row.ai_config == job.ai_config
    with get_engine().connect() as connection:
        blobs = connection.execute(
            text("SELECT ai_config FROM jobs WHERE id='j_test'")
        ).scalar_one()
    assert "snapshot-test-secret" not in blobs
    assert Path(get_engine().url.database).is_file()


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
    settings = ai_settings.load()
    settings.providers[0].endpoint = "http://localhost:8000/v1/systemone"
    ai_settings.save(settings)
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
    assert response.json()["text"]["detail"] == f"Provider returned HTTP {status}"
    assert len(requests) == 1
    response = client.post("/api/settings/ai/onejev/test")
    assert response.status_code == 200
    assert len(requests) == 1
    assert ai_settings.providers()[0].paused


def test_load_legacy_endpoint_does_not_accept_base_url_in_new_settings(client):
    settings = ai_settings.load()
    body = settings.model_dump()
    body["providers"][0]["endpoint"] = "http://localhost:8000"
    body["providers"][1]["images"] = False
    body["providers"][0]["model"] = "local"
    assert client.put("/api/settings/ai", json=body).status_code == 422
    with Session(ai_settings.get_engine()) as session:
        from json import dumps

        session.add(ai_settings.AISettingsRow(data=dumps(body, ensure_ascii=False)))
        session.commit()
    assert client.get("/api/settings/ai").json()["providers"][0]["endpoint"] == (
        "http://localhost:8000/v1/systemone"
    )
