import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from h4wk.collectors import registry
from h4wk.collectors.base import Blocked, FetchResult
from h4wk.collectors.models import Cap, Normalized
from h4wk.jobs import pipeline

PLAYLIST = "https://www.youtube.com/playlist?list=PLx0sYbCqOb8TBPRdmBHs5Iftvv9TPboYG"
IDS = ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"]


class PlaylistCollector:
    name = "fake"
    capabilities = {Cap.PLAYLIST_VIDEOS}
    version = "fake-1"
    ids = IDS + [IDS[0]]
    error: Exception | None = None

    def fetch(self, cap, target, workdir: Path) -> FetchResult:  # noqa: ANN001
        if self.error:
            raise self.error
        return FetchResult(
            normalized=Normalized.model_validate(
                {"schema": "h4wk.normalized/1", "video_ids": self.ids}
            )
        )

    def health_check(self):  # noqa: ANN201
        raise NotImplementedError


@pytest.fixture
def source(monkeypatch: pytest.MonkeyPatch) -> PlaylistCollector:
    c = PlaylistCollector()
    monkeypatch.setattr(registry, "COLLECTORS", {"fake": lambda: c})
    monkeypatch.setattr(pipeline, "start", lambda job_id: None)
    return c


def _audit(data_dir: Path) -> list[dict]:
    path = data_dir / "log" / "audit.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def test_apify_playlist_resume(client, dotenv, monkeypatch):
    import httpx2

    from h4wk.collectors.providers import apify
    from h4wk.core.config_models import SourcesConfig
    from h4wk.core.settings import save_sources

    dotenv["APIFY_API_TOKEN"] = "fake-token"
    save_sources(SourcesConfig.model_validate({"sources": {"apify": {"enabled": True}}}))
    requests = []
    pending = True

    def handler(request):
        nonlocal pending
        requests.append(request)
        if request.method == "POST":
            return httpx2.Response(201, json={"data": {"id": "run1"}})
        if "/actor-runs/" in request.url.path:
            if pending:
                pending = False
                raise RuntimeError("request aborted")
            return httpx2.Response(
                200, json={"data": {"status": "SUCCEEDED", "defaultDatasetId": "ds"}}
            )
        return httpx2.Response(
            200,
            json=[{"id": IDS[0], "channelId": "UCfake"}],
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
    monkeypatch.setattr(pipeline, "start", lambda job_id: None)
    headers = {"Idempotency-Key": "request-1"}
    failed = client.post("/api/collect", json={"url": PLAYLIST}, headers=headers)
    assert failed.status_code == 502
    result = client.post("/api/collect", json={"url": PLAYLIST}, headers=headers)
    assert result.status_code == 202, result.text
    assert [j["video_id"] for j in result.json()] == IDS[:1]
    assert sum(r.method == "POST" for r in requests) == 1


@pytest.mark.parametrize("ambiguous", [False, True])
def test_apify_playlist_without_header_recovers(client, dotenv, monkeypatch, ambiguous):
    import httpx2

    from h4wk.collectors.providers import apify
    from h4wk.core.config_models import SourcesConfig
    from h4wk.core.settings import save_sources

    dotenv["APIFY_API_TOKEN"] = "fake-token"
    save_sources(SourcesConfig.model_validate({"sources": {"apify": {"enabled": True}}}))
    requests = []
    interrupted = False

    def handler(request):
        nonlocal interrupted
        requests.append(request)
        if request.method == "POST":
            if ambiguous:
                raise httpx2.ReadTimeout("unknown")
            return httpx2.Response(
                201, json={"data": {"id": f"run{sum(r.method == 'POST' for r in requests)}"}}
            )
        if "/actor-runs/" in request.url.path:
            if not interrupted:
                interrupted = True
                raise RuntimeError("aborted")
            return httpx2.Response(
                200, json={"data": {"status": "SUCCEEDED", "defaultDatasetId": "ds"}}
            )
        return httpx2.Response(
            200,
            json=[{"id": IDS[0], "channelId": "UCfake"}],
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
    monkeypatch.setattr(pipeline, "start", lambda _: None)
    first = client.post("/api/collect", json={"url": PLAYLIST})
    assert first.status_code == 502
    second = client.post("/api/collect", json={"url": PLAYLIST})
    assert sum(r.method == "POST" for r in requests) == 1
    if ambiguous:
        assert second.status_code == 502
    else:
        assert second.status_code == 202 and second.json()[0]["video_id"] == IDS[0]
        third = client.post("/api/collect", json={"url": PLAYLIST})
        assert third.status_code == 202
        assert sum(r.method == "POST" for r in requests) == 2


def test_playlist_makes_one_job_per_video(client: TestClient, source, data_dir: Path) -> None:
    r = client.post("/api/collect", json={"url": PLAYLIST})
    assert r.status_code == 202, r.text
    assert [j["video_id"] for j in r.json()] == IDS
    created = [a for a in _audit(data_dir) if a["action"] == "job.create"]
    assert len(created) == 3 and created[0]["detail"]["playlist"].startswith("PLx0")


def test_playlist_is_capped_by_config(client: TestClient, source, config_dir: Path) -> None:
    from h4wk.core.config_models import SourcesConfig
    from h4wk.core.settings import save_sources

    save_sources(SourcesConfig.model_validate({"collect": {"playlist_max_videos": 2}}))
    r = client.post("/api/collect", json={"url": PLAYLIST})
    assert [j["video_id"] for j in r.json()] == IDS[:2]


def test_blocked_source_is_502_and_audited(client: TestClient, source, data_dir: Path) -> None:
    source.error = Blocked("bị chặn")
    r = client.post("/api/collect", json={"url": PLAYLIST})
    assert r.status_code == 502 and "could not list playlist videos" in r.json()["detail"]
    last = _audit(data_dir)[-1]
    assert last["action"] == "job.create" and last["status"] == "error"


def test_empty_playlist_is_400(client: TestClient, source) -> None:
    source.ids = []
    r = client.post("/api/collect", json={"url": PLAYLIST})
    assert r.status_code == 400 and r.json()["detail"] == "playlist has no videos"


def test_list_video_ids_writes_nothing(client: TestClient, source, data_dir: Path) -> None:
    before = {p.name for p in data_dir.iterdir()}
    assert pipeline.playlist_video_ids("PLx0sYbCqOb8TBPRdmBHs5Iftvv9TPboYG") == IDS
    assert {p.name for p in data_dir.iterdir()} == before
    assert not (data_dir / "playlists").exists() and not (data_dir / "videos").exists()


def test_single_video_still_returns_one_job(client: TestClient, source) -> None:
    r = client.post("/api/collect", json={"url": "https://www.youtube.com/watch?v=h4wkDemo001"})
    assert r.status_code == 202 and [j["video_id"] for j in r.json()] == ["h4wkDemo001"]
