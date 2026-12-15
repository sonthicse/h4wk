import json

import httpx2
import pytest

from h4wk.analysis.providers import Provider, ProviderFailure, ask

QUESTIONS = {"safe": {"type": "noul", "instructions": "Is it safe?"}}


def test_negative_is_valid_and_stops_fallback():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx2.Response(200, json={"model": "local", "answers": {"safe": {"noul": 0}}})

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    result = ask(
        [
            Provider("onejev", "local", "http://localhost:9000"),
            Provider("jev", "cloud", secret="fake"),
        ],
        {"text": "hello"},
        QUESTIONS,
        client=client,
    )
    assert result.reply["answers"]["safe"]["noul"] == 0
    assert len(requests) == 1
    assert "authorization" not in requests[0].headers


def test_image_fallback_uses_correct_payload_and_secret():
    requests = []

    def handler(request):
        requests.append(request)
        if len(requests) == 1:
            return httpx2.Response(500)
        return httpx2.Response(200, json={"model": "cloud", "answers": {"safe": {"noul": 1}}})

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    result = ask(
        [
            Provider("onejev", "local", "http://localhost:9000", images=True),
            Provider("jev", "cloud", images=True, secret="fake"),
        ],
        {},
        QUESTIONS,
        images=[b"image"],
        client=client,
        retries=0,
    )
    assert result.provider == "jev"
    assert len(result.attempts) == 2
    assert json.loads(requests[0].content)["state"] == ["<image:1>", {}]
    assert "media" in json.loads(requests[0].content)
    assert "assets" in json.loads(requests[1].content)
    assert requests[1].headers["authorization"] == "Bearer fake"


def test_invalid_reply_and_error_do_not_become_negative():
    client = httpx2.Client(
        transport=httpx2.MockTransport(
            lambda request: httpx2.Response(200, json={"model": "x", "answers": {}})
        )
    )
    with pytest.raises(ProviderFailure) as error:
        ask([Provider("onejev", "x", "http://localhost:9000")], {}, QUESTIONS, client=client)
    assert len(error.value.attempts) == 1


def test_retry_after_and_per_call_metadata(monkeypatch):
    delays = []
    monkeypatch.setattr("h4wk.analysis.providers.time.sleep", delays.append)
    responses = iter(
        [
            httpx2.Response(429, headers={"Retry-After": "2"}),
            httpx2.Response(
                200, json={"model": "x", "answers": {"safe": {"noul": 0}}, "usage": {"tokens": 3}}
            ),
        ]
    )
    client = httpx2.Client(transport=httpx2.MockTransport(lambda request: next(responses)))
    result = ask([Provider("jev", "x", secret="fake")], {}, QUESTIONS, client=client)
    assert delays == [2]
    assert [c["status"] for c in result.attempts[0]["calls"]] == [429, 200]
    assert result.attempts[0]["calls"][1]["usage"] == {"tokens": 3}


def test_skips_disabled_paused_and_text_only_for_image():
    client = httpx2.Client(transport=httpx2.MockTransport(lambda request: pytest.fail("called")))
    providers = [
        Provider("jev", "a", enabled=False, images=True),
        Provider("jev", "b", paused=True, images=True),
        Provider("jev", "c", images=False),
    ]
    with pytest.raises(ProviderFailure) as error:
        ask(providers, {}, QUESTIONS, images=[b"image"], client=client)
    assert error.value.attempts == []


def test_two_failures_and_endpoint_rejected():
    client = httpx2.Client(transport=httpx2.MockTransport(lambda request: httpx2.Response(401)))
    providers = [
        Provider("onejev", "local", "http://localhost:8000"),
        Provider("jev", "cloud", secret="fake"),
    ]
    with pytest.raises(ProviderFailure) as error:
        ask(providers, {}, QUESTIONS, client=client, retries=0)
    assert len(error.value.attempts) == 2
    assert all("error" in attempt for attempt in error.value.attempts)
    assert error.value.attempts[0]["requests"] == 0


def test_local_never_receives_client_authentication():
    def handler(request):
        assert "authorization" not in request.headers
        return httpx2.Response(200, json={"model": "local", "answers": {"safe": {"noul": 0}}})

    client = httpx2.Client(
        transport=httpx2.MockTransport(handler), headers={"Authorization": "Bearer wrong"}
    )
    ask([Provider("onejev", "local", "http://localhost:9000")], {}, QUESTIONS, client=client)
