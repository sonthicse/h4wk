import json
from pathlib import Path

import httpx2
import pytest
from sqlmodel import Session

from h4wk.collectors import registry
from h4wk.collectors.providers import apify
from h4wk.core.config_models import SourcesConfig
from h4wk.core.db import JobRow, get_engine
from h4wk.core.settings import save_sources
from h4wk.jobs import pipeline, recovery

VIDEO = "h4wkDemo001"
URL = f"https://www.youtube.com/watch?v={VIDEO}"


@pytest.mark.parametrize("incomplete", [True, False])
def test_pipeline_resumes_paid_run_after_abort(
    data_dir: Path, dotenv, monkeypatch: pytest.MonkeyPatch, incomplete: bool
) -> None:
    dotenv["APIFY_API_TOKEN"] = "fake-token"
    save_sources(SourcesConfig.model_validate({"sources": {"apify": {"enabled": True}}}))
    calls = []
    interrupted = False

    def handler(request):
        nonlocal interrupted
        calls.append(request)
        if request.method == "POST":
            return httpx2.Response(
                201, json={"data": {"id": f"run{sum(r.method == 'POST' for r in calls)}"}}
            )
        if "/actor-runs/" in request.url.path:
            if not interrupted:
                interrupted = True
                raise SystemExit("worker crashed")
            return httpx2.Response(
                200, json={"data": {"status": "SUCCEEDED", "defaultDatasetId": "dataset"}}
            )
        offset = request.url.params["offset"]
        rows = [{"id": VIDEO, "channelId": "UCfake", "title": "test"}] if offset == "0" else []
        return httpx2.Response(
            200,
            json=rows,
            headers={
                "x-apify-pagination-total": "2" if incomplete else "1",
                "x-apify-pagination-offset": offset,
                "x-apify-pagination-count": str(len(rows)),
            },
        )

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    original = apify.Apify
    monkeypatch.setattr(apify, "Apify", lambda token: original(token, client=client, page_size=1))
    limit = [10]
    monkeypatch.setattr(registry, "COLLECTORS", {"apify": lambda: apify.ApifyCollector(limit[0])})
    monkeypatch.setattr(pipeline, "media", lambda _: None)
    monkeypatch.setattr("h4wk.collectors.orchestrator.time.sleep", lambda _: None)
    job = pipeline.create_job(URL, VIDEO, "metadata", True, "user:test")
    with pytest.raises(SystemExit):
        pipeline.collect.call_local(job.id)
    limit[0] = 30
    collect = pipeline.collect
    pending = []
    with monkeypatch.context() as m:
        m.setattr(pipeline, "collect", pending.append)
        assert recovery.recover("default") == [job.id]
    assert pending == [job.id]
    collect.call_local(pending[0])
    with Session(get_engine()) as session:
        first = session.get(JobRow, job.id)
        row = session.get(apify.ApifyRunRow, (job.id, "videos", URL))
        assert row.run_id == "run1" and row.limit == 10
        if incomplete:
            assert first.status == "failed"
            assert "no source returned video metadata" in first.error
        else:
            assert first.status == "done"
            child = session.get(JobRow, first.analysis_job_id)
            assert child.status == "queued" and child.step == "media"
            assert child.capture == first.capture
            path = data_dir / "videos" / VIDEO / "captures" / first.capture / "manifest.json"
            manifest = json.loads(path.read_text(encoding="utf-8"))
    assert len([r for r in calls if r.method == "POST" and "youtube-scraper" in r.url.path]) == 1
    if incomplete:
        count = len(calls)
        collect.call_local(job.id)
        with Session(get_engine()) as session:
            assert session.get(JobRow, job.id).status == "failed"
        assert len(calls) == count
        return
    assert any(x["provider"] == "apify" and x["status"] == "ok" for x in manifest["sources"])
    other = pipeline.create_job(URL, VIDEO, "metadata", True, "user:test")
    pipeline.collect.call_local(other.id)
    posts = [r for r in calls if r.method == "POST" and "youtube-scraper" in r.url.path]
    assert len(posts) == 2
    assert [json.loads(r.content)["maxResults"] for r in posts] == [10, 30]
