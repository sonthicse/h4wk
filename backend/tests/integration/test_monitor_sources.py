from datetime import UTC, datetime

import httpx2
import pytest

from h4wk.collectors.base import FetchResult, QuotaExceeded
from h4wk.collectors.models import Cap, Channel, Normalized
from h4wk.collectors.orchestrator import Orchestrator, Settings
from h4wk.collectors.providers import apify
from h4wk.collectors.providers.youtube_api import YouTubeApiCollector
from h4wk.collectors.targets import Target, TargetKind
from h4wk.monitor.sources import MonitorSources


class Fake:
    version = None
    capabilities = {Cap.CHANNEL_METADATA}

    def __init__(self, fail=False):
        self.fail = fail

    def fetch(self, cap, target, workdir):
        if self.fail:
            raise QuotaExceeded("quota")
        return FetchResult(
            Normalized.model_validate(
                {"schema": "h4wk.normalized/1", "channel": Channel(id=target.id, title="")}
            )
        )


def test_priority_quota_fallback_and_provenance(tmp_path, monkeypatch):
    orch = Orchestrator(
        {"first": Fake(True), "second": Fake()},
        Settings(priority={Cap.CHANNEL_METADATA: ["first", "second"]}),
        tmp_path,
        now=lambda: datetime(2025, 1, 1, tzinfo=UTC),
    )
    monkeypatch.setattr(orch.state, "suspended", lambda name: False)
    monkeypatch.setattr(orch.state, "record", lambda *args, **kwargs: None)
    sources = MonitorSources(orch, "stable")
    channel, provider = sources.channel_statistics("channel")
    assert channel.id == "channel" and provider == "second"
    assert [call.provider for call in sources.calls] == ["first", "second"]


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        ({"items": []}, True),
        ({"items": [], "_comments_disabled": True}, False),
        ({}, False),
        ({"items": None}, False),
    ],
)
def test_comments_completeness(tmp_path, monkeypatch, page, expected):
    source = YouTubeApiCollector()
    monkeypatch.setattr(source, "_get", lambda *args, **kwargs: page)
    result = source.fetch(Cap.COMMENTS, Target(TargetKind.VIDEO, "v"), tmp_path)
    assert result.normalized.comments == []
    assert result.comments_complete is expected


def test_duplicate_replies_are_incomplete(tmp_path, monkeypatch):
    source = YouTubeApiCollector()
    reply = {"id": "r1", "snippet": {"parentId": "top", "textOriginal": "reply"}}
    thread = {
        "id": "top",
        "snippet": {"topLevelComment": {"id": "top", "snippet": {}}, "totalReplyCount": 2},
    }

    def get(path, params, *args, **kwargs):
        if path == "commentThreads":
            return {"items": [thread]}
        return {
            "items": [reply],
            **({"nextPageToken": "next"} if "pageToken" not in params else {}),
        }

    monkeypatch.setattr(source, "_get", get)
    result = source.fetch(Cap.COMMENTS, Target(TargetKind.VIDEO, "v"), tmp_path)
    assert result.comments_complete is False


def test_apify_restart_reuses_run(data_dir, dotenv, monkeypatch, tmp_path):
    dotenv["APIFY_API_TOKEN"] = "fake-token"
    posts = []
    interrupted = [False]

    def handler(request):
        if request.method == "POST":
            posts.append(1)
            return httpx2.Response(201, json={"data": {"id": "run1"}})
        if "/actor-runs/" in request.url.path:
            if not interrupted[0]:
                interrupted[0] = True
                raise SystemExit("restart")
            return httpx2.Response(
                200, json={"data": {"status": "SUCCEEDED", "defaultDatasetId": "ds"}}
            )
        return httpx2.Response(
            200,
            json=[],
            headers={
                "x-apify-pagination-total": "0",
                "x-apify-pagination-offset": "0",
                "x-apify-pagination-count": "0",
            },
        )

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    original = apify.Apify
    monkeypatch.setattr(apify, "Apify", lambda token: original(token, client=client))

    def make():
        orch = Orchestrator(
            {"apify": apify.ApifyCollector()},
            Settings(priority={Cap.CHANNEL_VIDEOS: ["apify"]}),
            tmp_path,
        )
        return MonitorSources(orch, "channel/new_videos/2025-01-01")

    with pytest.raises(SystemExit):
        make().list_videos("UCfake")
    assert make().list_videos("UCfake") == []
    assert len(posts) == 1


def test_collection_id_required(tmp_path):
    with pytest.raises(ValueError):
        MonitorSources(Orchestrator({}, Settings(priority={}), tmp_path), "")
