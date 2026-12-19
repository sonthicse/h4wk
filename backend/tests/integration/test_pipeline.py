# ruff: noqa: F811

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pipeline_fixtures import VIDEO, SampleCollector, _immediate, fake_source  # noqa: F401

from h4wk.analysis import providers
from h4wk.collectors.base import Blocked
from h4wk.collectors.models import Cap
from h4wk.core import ai_settings
from h4wk.core.db import get_engine
from h4wk.evidence.catalog import RunCatalog
from h4wk.evidence.run_view import read_run_evidence
from h4wk.media import stt


def _entity(client: TestClient) -> None:
    r = client.post(
        "/api/entities",
        json={"name": "Trần Văn Mẫu", "aliases": ["Mẫu Ca"], "abbreviations": ["TVM"]},
    )
    assert r.status_code == 201


def _lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("ai_fails", [False, True], ids=["applied", "provider-failure"])
def test_collect_analyzes_v2(client, data_dir, fake_source, monkeypatch, ai_fails):
    def answer(configured, _state, questions, **_kwargs):
        assert configured[0].enabled
        if ai_fails:
            raise providers.ProviderFailure([])
        answers = {
            name: {"choice": "high"} if question["type"] == "choice" else {"noul": 1}
            for name, question in questions.items()
        }
        return providers.Result(
            {"answers": answers},
            "onejev",
            "fixture",
            [
                {
                    "provider": "jev",
                    "error": "fixture-secret",
                    "calls": [{"status": 429, "error": "fixture-secret"}],
                },
                {"provider": "onejev", "calls": [{"status": 200}]},
            ],
        )

    settings = ai_settings.load()
    settings.providers[0].enabled = True
    settings.providers[0].endpoint = "http://localhost:8000/v1/systemone"
    ai_settings.save(settings)
    monkeypatch.setattr(providers, "ask", answer)
    response = client.post("/api/collect", json={"url": VIDEO})
    assert response.status_code == 202, response.text
    (queued,) = response.json()
    job = client.get(f"/api/jobs/{queued['id']}").json()
    assert job["status"] == ("failed" if ai_fails else "done"), job["error"]
    first_page = client.get(f"/api/jobs/{job['id']}/events", params={"limit": 100})
    assert first_page.status_code == 200, first_page.text
    events = first_page.json()["items"]
    cursor = first_page.json()["next_before_id"]
    while cursor is not None:
        page = client.get(
            f"/api/jobs/{job['id']}/events", params={"limit": 100, "before_id": cursor}
        ).json()
        events.extend(page["items"])
        cursor = page["next_before_id"]
    stages = {(e["step"], e["state"]) for e in events if e["provider"] is None}
    assert {("collect", "started"), ("collect", "completed"), ("media", "completed")} <= stages
    if ai_fails:
        assert ("analyze", "failed") in stages
    else:
        assert ("analyze", "completed") in stages
        assert any(
            e["provider"] == "jev" and e["state"] == "retry" and e["error_code"] == "rate_limited"
            for e in events
        )
        assert any(e["provider"] == "onejev" and e["state"] == "completed" for e in events)
    assert "fixture-secret" not in json.dumps(events)
    catalog = RunCatalog(get_engine(), data_dir)
    (run,) = catalog.list_runs(job["video_id"], limit=2, offset=0)
    assert (run["id"], run["capture"]) == (job["run_id"], job["capture"])
    assert run["status"] == ("failed" if ai_fails else "applied")
    if ai_fails:
        with pytest.raises(ValueError, match="unavailable"):
            read_run_evidence(catalog, job["video_id"], job["run_id"])
        return
    captures = data_dir / "videos" / job["video_id"] / "captures"
    assert [path.name for path in captures.iterdir() if path.is_dir()] == [job["capture"]]
    view = read_run_evidence(catalog, job["video_id"], job["run_id"])
    assert view.analysis.calls and view.analysis.findings
    evidence_ids = {"metadata:title", "metadata:description"}
    evidence_ids.update(item.id for item in view.evidence.items)
    evidence_ids.update(f"comment:{comment.id}" for comment in view.comments)
    assert all(set(finding.evidence_ids) <= evidence_ids for finding in view.analysis.findings)

    video_id = job["video_id"]
    base = f"/api/video-catalog/{video_id}"
    assert catalog.get_video(video_id)["current_run_id"] == job["run_id"]
    alert = client.get(f"/api/alerts/{video_id}")
    assert alert.status_code == 200, alert.text
    assert alert.json()["status"] == "pending"

    def no_collect(*_args, **_kwargs):
        pytest.fail("Reanalyze không được khởi tạo bộ thu video")

    from h4wk.collectors.orchestrator import Orchestrator

    monkeypatch.setattr(Orchestrator, "from_config", no_collect)
    response = client.post(f"{base}/captures/{job['capture']}/reanalyze")
    assert response.status_code == 202, response.text
    fresh = client.get(f"/api/jobs/{response.json()['id']}").json()
    assert fresh["status"] == "done", fresh["error"]
    assert fresh["run_id"] != job["run_id"] and fresh["capture"] == job["capture"]
    assert catalog.get_video(video_id)["current_run_id"] == job["run_id"]
    assert catalog.get_run(video_id, fresh["run_id"])["status"] == "draft"
    assert read_run_evidence(catalog, video_id, fresh["run_id"]).analysis.findings
    assert [path.name for path in captures.iterdir() if path.is_dir()] == [job["capture"]]
    assert client.post(f"{base}/captures/20000101T000000/reanalyze").status_code == 404

    def unavailable(*_args, **_kwargs):
        raise providers.ProviderFailure([])

    monkeypatch.setattr(providers, "ask", unavailable)
    response = client.post(f"{base}/captures/{job['capture']}/reanalyze")
    assert response.status_code == 202, response.text
    failed = client.get(f"/api/jobs/{response.json()['id']}").json()
    assert failed["status"] == "failed"
    assert catalog.get_run(video_id, failed["run_id"])["status"] == "failed"
    assert catalog.get_video(video_id)["current_run_id"] == job["run_id"]
    assert [path.name for path in captures.iterdir() if path.is_dir()] == [job["capture"]]
    settings.providers[0].enabled = False
    ai_settings.save(settings)
    assert client.post(f"{base}/captures/{job['capture']}/reanalyze").status_code == 409


@pytest.mark.parametrize(
    "fake_source",
    [
        pytest.param(None, id="offline"),
        pytest.param(None, marks=pytest.mark.gpu, id="gpu"),
    ],
    indirect=True,
)
def test_recent_capture_is_not_collected_again(
    client: TestClient, fake_source: dict, data_dir: Path, caplog
) -> None:
    caplog.set_level("INFO", logger=stt.__name__)
    _entity(client)
    first = client.post("/api/collect", json={"url": VIDEO}).json()[0]
    second = client.post("/api/collect", json={"url": VIDEO}).json()[0]
    j1 = client.get(f"/api/jobs/{first['id']}").json()
    j2 = client.get(f"/api/jobs/{second['id']}").json()
    assert j2["status"] == "done" and j2["capture"] == j1["capture"]
    forced = client.post("/api/collect", json={"url": VIDEO, "force": True})
    j3 = client.get(f"/api/jobs/{forced.json()[0]['id']}").json()
    assert j3["status"] == "done", j3["error"]
    assert j3["capture"] != j1["capture"]
    assert j3["operation"] == "recollect" and j3["run_id"] is None
    child = client.get(f"/api/jobs/{j3['analysis_job_id']}").json()
    assert child["operation"] == "analyze" and child["status"] == "done"
    assert child["capture"] == j3["capture"] and child["run_id"]
    captures = data_dir / "videos" / j3["video_id"] / "captures"
    assert all((captures / job["capture"] / "manifest.json").is_file() for job in (j1, j3))


def test_failed_step_marks_job_failed_and_audits(
    client: TestClient, fake_source: dict, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _entity(client)
    fetch = SampleCollector.fetch

    def missing_metadata(self, cap, target, workdir):
        if cap == Cap.VIDEO_METADATA:
            raise Blocked("Metadata unavailable")
        return fetch(self, cap, target, workdir)

    with monkeypatch.context() as m:
        m.setattr(SampleCollector, "fetch", missing_metadata)
        r = client.post("/api/collect", json={"url": VIDEO})
    job = client.get(f"/api/jobs/{r.json()[0]['id']}").json()
    assert job["status"] == "failed" and job["error"]
    audit = _lines(data_dir / "log" / "audit.jsonl")
    assert audit[-1]["action"] == "job.run" and audit[-1]["status"] == "error"

    retry = client.post("/api/collect", json={"url": VIDEO})
    recovered = client.get(f"/api/jobs/{retry.json()[0]['id']}").json()
    assert recovered["status"] == "done", recovered["error"]
    assert recovered["capture"] != job["capture"]
    assert (data_dir / "videos" / job["video_id"] / "captures" / job["capture"]).is_dir()


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/@VTV24",
    ],
)
def test_channel_is_not_supported_here(client: TestClient, url: str) -> None:
    _entity(client)
    r = client.post("/api/collect", json={"url": url})
    assert r.status_code == 400 and "not supported" in r.json()["detail"]
