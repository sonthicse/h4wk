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
from h4wk.jobs import pipeline

VIDEO = "h4wkDemo001"
URL = f"https://www.youtube.com/watch?v={VIDEO}"


def test_watchlist_listing_runs_are_distinct_and_resume(data_dir, dotenv, monkeypatch):
    from h4wk.watchlist import service

    dotenv["APIFY_API_TOKEN"] = "fake-token"
    save_sources(SourcesConfig.model_validate({"sources": {"apify": {"enabled": True}}}))
    posts = []
    failed = False

    def handler(request):
        nonlocal failed
        if request.method == "POST":
            run = f"run{len(posts) + 1}"
            posts.append(run)
            return httpx2.Response(201, json={"data": {"id": run}})
        if "/actor-runs/" in request.url.path:
            run = request.url.path.rsplit("/", 1)[-1]
            if run == "run1" and not failed:
                failed = True
                raise RuntimeError("interrupted")
            return httpx2.Response(
                200, json={"data": {"status": "SUCCEEDED", "defaultDatasetId": run}}
            )
        run = request.url.path.split("/")[-2]
        video = "aaaaaaaaaaa" if run == "run1" else "bbbbbbbbbbb"
        return httpx2.Response(
            200,
            json=[{"id": video, "channelId": "UCfake"}],
            headers={
                "x-apify-pagination-total": "1",
                "x-apify-pagination-offset": "0",
                "x-apify-pagination-count": "1",
            },
        )

    http = httpx2.Client(transport=httpx2.MockTransport(handler))
    original = apify.Apify
    monkeypatch.setattr(apify, "Apify", lambda token: original(token, client=http))
    monkeypatch.setattr(registry, "COLLECTORS", {"apify": apify.from_config})
    monkeypatch.setattr(service, "fetch_feed", lambda _: [])
    monkeypatch.setattr(service, "_start_job", lambda *_: "fake")
    item = service.create_item("UCJDyIKGZ9zpTKDTEXpivGZw", None, "", "metadata")
    service.update_item(item.id, initialized=True)
    with pytest.raises(RuntimeError, match="interrupted"):
        service.check(item.id, listing=True)
    assert service.check(item.id, listing=True) == ["aaaaaaaaaaa"]
    assert service.check(item.id, listing=True) == ["bbbbbbbbbbb"]
    assert posts == ["run1", "run2"]


def test_pipeline_resumes_paid_run_after_abort(
    data_dir: Path, dotenv, monkeypatch: pytest.MonkeyPatch
) -> None:
    dotenv["APIFY_API_TOKEN"] = "fake-token"
    save_sources(SourcesConfig.model_validate({"sources": {"apify": {"enabled": True}}}))
    calls = []
    interrupted = False
    incomplete = True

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
    pipeline.collect.call_local(job.id)
    with Session(get_engine()) as session:
        failed = session.get(JobRow, job.id)
        assert failed.status == "failed"
        assert "no source returned video metadata" in failed.error
        row = session.get(apify.ApifyRunRow, (job.id, "videos", URL))
        assert row.run_id == "run1" and row.limit == 10
    assert len([r for r in calls if r.method == "POST"]) == 1
    incomplete = False
    pipeline.collect.call_local(job.id)
    with Session(get_engine()) as session:
        first = session.get(JobRow, job.id)
        assert first.status == "queued"
        manifest = json.loads(
            (data_dir / "videos" / VIDEO / "captures" / first.capture / "manifest.json").read_text(
                encoding="utf-8"
            )
        )
    assert any(x["provider"] == "apify" and x["status"] == "ok" for x in manifest["sources"])
    other = pipeline.create_job(URL, VIDEO, "metadata", True, "user:test")
    pipeline.collect.call_local(other.id)
    posts = [r for r in calls if r.method == "POST"]
    assert len(posts) == 2
    assert [json.loads(r.content)["maxResults"] for r in posts] == [10, 30]
