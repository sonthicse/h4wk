import json
from pathlib import Path

import httpx2
import pytest

from h4wk.collectors.base import Blocked, QuotaExceeded, Transient
from h4wk.collectors.providers.apify import AmbiguousStart, Apify

TOKEN = "fake-token"


def test_start_resume_and_paginate():
    calls = []

    def handler(request):
        calls.append(request)
        assert request.url.host == "api.apify.com"
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        assert TOKEN not in str(request.url)
        if request.method == "POST":
            assert request.url.path == "/v2/acts/streamers~youtube-comments-scraper/runs"
            return httpx2.Response(201, json={"data": {"id": "run1"}})
        if request.url.path.endswith("/actor-runs/run1"):
            return httpx2.Response(
                200, json={"data": {"status": "SUCCEEDED", "defaultDatasetId": "ds1"}}
            )
        offset = int(request.url.params["offset"])
        rows = [
            {"cid": "a", "comment": "hello", "voteCount": 0},
            {"cid": "b", "replyToCid": "a", "comment": "reply", "voteCount": None},
        ]
        return httpx2.Response(
            200,
            json=rows[offset : offset + 1],
            headers={
                "x-apify-pagination-total": "2",
                "x-apify-pagination-offset": str(offset),
                "x-apify-pagination-count": "1",
            },
        )

    api = Apify(TOKEN, client=httpx2.Client(transport=httpx2.MockTransport(handler)), page_size=1)
    run = api.start("comments", "https://www.youtube.com/watch?v=h4wkDemo001")
    assert run == "run1"
    result = api.read("comments", run, limit=1000)
    assert result.complete
    assert [(c.id, c.parent_id, c.like_count) for c in result.comments] == [
        ("a", None, 0),
        ("b", "a", None),
    ]
    assert sum(r.method == "POST" for r in calls) == 1


def test_ambiguous_start_never_retries():
    calls = []

    def handler(request):
        calls.append(request)
        raise httpx2.ReadTimeout("secret fake-token")

    api = Apify(TOKEN, client=httpx2.Client(transport=httpx2.MockTransport(handler)))
    with pytest.raises(AmbiguousStart) as exc:
        api.start("videos", "https://www.youtube.com/@test")
    assert TOKEN not in str(exc.value)
    assert len(calls) == 1


def test_quota_and_retry_after():
    api = Apify(
        TOKEN,
        client=httpx2.Client(
            transport=httpx2.MockTransport(
                lambda r: httpx2.Response(429, headers={"Retry-After": "42"})
            )
        ),
    )
    with pytest.raises(QuotaExceeded) as exc:
        api.read("comments", "run1", limit=1000)
    assert exc.value.retry_after == "42"


@pytest.mark.parametrize(
    "rows,headers",
    [
        (
            [{"error": "failed"}],
            {
                "x-apify-pagination-total": "1",
                "x-apify-pagination-offset": "0",
                "x-apify-pagination-count": "1",
            },
        ),
        ([], {}),
        (
            [],
            {
                "x-apify-pagination-total": "2",
                "x-apify-pagination-offset": "0",
                "x-apify-pagination-count": "0",
            },
        ),
    ],
)
def test_missing_pages_and_errors_not_complete(rows, headers):
    def handler(request):
        if "/actor-runs/" in request.url.path:
            return httpx2.Response(
                200, json={"data": {"status": "SUCCEEDED", "defaultDatasetId": "ds1"}}
            )
        return httpx2.Response(200, json=rows, headers=headers)

    result = Apify(TOKEN, client=httpx2.Client(transport=httpx2.MockTransport(handler))).read(
        "comments", "run1", limit=1000
    )
    assert not result.complete


def test_video_fixture_and_limit():
    rows = json.loads(
        (Path(__file__).resolve().parents[1] / "fixtures/apify/videos.json").read_text(
            encoding="utf-8"
        )
    )

    def handler(request):
        if request.method == "POST":
            assert request.url.path.endswith("/streamers~youtube-scraper/runs")
            assert "transcript" not in request.content.decode().lower()
            return httpx2.Response(201, json={"data": {"id": "run1"}})
        if "/actor-runs/" in request.url.path:
            return httpx2.Response(
                200, json={"data": {"status": "SUCCEEDED", "defaultDatasetId": "ds1"}}
            )
        return httpx2.Response(
            200,
            json=rows,
            headers={
                "x-apify-pagination-total": "1",
                "x-apify-pagination-offset": "0",
                "x-apify-pagination-count": "1",
            },
        )

    api = Apify(TOKEN, client=httpx2.Client(transport=httpx2.MockTransport(handler)))
    run = api.start("videos", "https://www.youtube.com/@test", limit=1)
    result = api.read("videos", run, limit=1)
    assert not result.complete
    assert result.videos[0].view_count == 0
    assert result.videos[0].like_count is None
    assert result.channels[0].subscriber_count == 0


def test_resume_requires_original_limit():
    calls = []

    def handler(request):
        calls.append(request)
        if request.method == "POST":
            return httpx2.Response(201, json={"data": {"id": "run1"}})
        if "/actor-runs/" in request.url.path:
            return httpx2.Response(
                200, json={"data": {"status": "SUCCEEDED", "defaultDatasetId": "ds1"}}
            )
        return httpx2.Response(
            200,
            json=[{"cid": "a", "comment": "hello"}],
            headers={
                "x-apify-pagination-total": "1",
                "x-apify-pagination-offset": "0",
                "x-apify-pagination-count": "1",
            },
        )

    api = Apify(TOKEN, client=httpx2.Client(transport=httpx2.MockTransport(handler)))
    run = api.start("comments", "https://www.youtube.com/watch?v=h4wkDemo001", limit=1)
    with pytest.raises(TypeError):
        api.read("comments", run)
    assert not api.read("comments", run, limit=1).complete
    assert sum(r.method == "POST" for r in calls) == 1


@pytest.mark.parametrize("data", [{"status": []}, {"status": {}}, {}, {"status": None}])
def test_invalid_run_status_is_transient(data):
    api = Apify(
        TOKEN,
        client=httpx2.Client(
            transport=httpx2.MockTransport(lambda r: httpx2.Response(200, json={"data": data}))
        ),
    )
    with pytest.raises(Transient):
        api.read("comments", "run1", limit=1)


def test_redirect_not_followed():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx2.Response(302, headers={"Location": "https://example.org"})

    api = Apify(
        TOKEN, client=httpx2.Client(transport=httpx2.MockTransport(handler), follow_redirects=True)
    )
    with pytest.raises(Blocked):
        api.read("videos", "run1", limit=1000)
    assert len(seen) == 1
