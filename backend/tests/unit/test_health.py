from fastapi.testclient import TestClient

from h4wk.api.app import app


def test_health_returns_ok() -> None:
    resp = TestClient(app).get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_health_reports_stopped_worker(monkeypatch, data_dir):
    from types import SimpleNamespace

    from h4wk.api import app as app_module

    procs = [SimpleNamespace(poll=lambda: None), SimpleNamespace(poll=lambda: 1)]
    monkeypatch.setattr(app_module.worker, "start", lambda: procs)
    with TestClient(app) as client:
        response = client.get("/api/health")
    assert response.status_code == 503
    assert "gpu" in response.json()["detail"]
