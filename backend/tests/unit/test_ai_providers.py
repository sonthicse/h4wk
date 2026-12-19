import json
from datetime import UTC, datetime

import httpx2
import pytest

from h4wk.analysis.providers import Provider, ProviderFailure, ask

QUESTIONS = {"safe": {"type": "noul", "instructions": "Is it safe?"}}
CHOICE = {"target": {"type": "choice", "criteria": {"none": "none", "other": "other"}}}


@pytest.mark.parametrize("choice", [None, 1, [], "missing"])
def test_invalid_choice_triggers_fallback(choice):
    calls = []

    def handler(request):
        calls.append(request)
        answer = {"probabilities": {"none": 1, "other": 0}}
        if choice is not None:
            answer["choice"] = choice
        if len(calls) == 2:
            answer["choice"] = "none"
        return httpx2.Response(200, json={"answers": {"target": answer}})

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    result = ask(
        [
            Provider("onejev", "local", "http://localhost:9000/v1/systemone"),
            Provider("jev", "cloud", secret="fake"),
        ],
        {},
        CHOICE,
        client=client,
    )
    assert len(calls) == 2
    assert result.reply["answers"]["target"]["choice"] == "none"


def test_valid_negative_choice_stops_fallback():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx2.Response(
            200,
            json={
                "answers": {"target": {"choice": "none", "probabilities": {"none": 1, "other": 0}}}
            },
        )

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    result = ask(
        [
            Provider("onejev", "local", "http://localhost:9000/v1/systemone"),
            Provider("jev", "cloud", secret="fake"),
        ],
        {},
        CHOICE,
        client=client,
    )
    assert len(calls) == 1
    assert result.reply["answers"]["target"]["choice"] == "none"


def test_huge_integer_answer_triggers_fallback():
    calls = []

    def handler(request):
        calls.append(request)
        value = 10**400 if len(calls) == 1 else 0
        return httpx2.Response(200, json={"answers": {"safe": {"noul": value}}})

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    result = ask(
        [
            Provider("onejev", "local", "http://localhost:9000/v1/systemone"),
            Provider("jev", "cloud", secret="fake"),
        ],
        {},
        QUESTIONS,
        client=client,
    )
    assert len(calls) == 2
    assert result.reply["answers"]["safe"]["noul"] == 0


def test_negative_is_valid_and_stops_fallback():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx2.Response(200, json={"model": "local", "answers": {"safe": {"noul": 0}}})

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    result = ask(
        [
            Provider("onejev", "local", "http://localhost:9000/v1/systemone"),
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
            Provider("onejev", "local", "http://localhost:9000/v1/systemone"),
            Provider("jev", "cloud", secret="fake"),
        ],
        {},
        QUESTIONS,
        images=[b"image"],
        client=client,
        retries=0,
    )
    assert result.provider == "jev"
    assert len(result.attempts) == 2
    assert json.loads(requests[0].content)["state"] == {"images": ["<image:1>"]}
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
        ask(
            [Provider("onejev", "x", "http://localhost:9000/v1/systemone")],
            {},
            QUESTIONS,
            client=client,
        )
    assert len(error.value.attempts) == 1


def test_retry_after_and_per_call_metadata(monkeypatch):
    delays = []
    monkeypatch.setattr("h4wk.analysis.providers.time.sleep", delays.append)
    responses = iter(
        [
            httpx2.Response(429, headers={"Retry-After": "2"}),
            httpx2.Response(
                200,
                json={
                    "model": "x",
                    "answers": {"safe": {"noul": 0}},
                    "usage": {
                        "input_tokens": 0,
                        "output_tokens": 3,
                        "tokens": 3,
                        "secret": "fake-secret",
                        "url": "https://internal.invalid/secret",
                        "extra": {"token": "raw"},
                    },
                },
            ),
        ]
    )
    client = httpx2.Client(transport=httpx2.MockTransport(lambda request: next(responses)))
    result = ask([Provider("jev", "x", secret="fake")], {}, QUESTIONS, client=client)
    assert delays == [2]
    assert [c["status"] for c in result.attempts[0]["calls"]] == [429, 200]
    assert result.attempts[0]["calls"][1]["usage"] == {
        "input_tokens": 0,
        "output_tokens": 3,
    }
    assert result.attempts[0]["usage"] == {"input_tokens": 0, "output_tokens": 3}


@pytest.mark.parametrize(
    "usage,expected",
    [
        ({"input_tokens": False, "output_tokens": -1, "tokens": 1}, {}),
        ({"input_tokens": 4.0, "output_tokens": 5, "tokens": float("inf")}, {"output_tokens": 5}),
        (None, None),
    ],
)
def test_usage_only_keeps_nonnegative_integer_token_fields(monkeypatch, usage, expected):
    monkeypatch.setattr("h4wk.analysis.providers.time.sleep", lambda _: None)
    body = json.dumps(
        {"model": "x", "answers": {"safe": {"noul": 0}}, "usage": usage},
        allow_nan=True,
    )
    response = httpx2.Response(200, content=body)
    client = httpx2.Client(transport=httpx2.MockTransport(lambda request: response))
    result = ask([Provider("jev", "x", secret="fake")], {}, QUESTIONS, client=client)
    actual = result.attempts[0].get("usage")
    assert actual == expected
    assert result.attempts[0]["calls"][0].get("usage") == expected
    if expected is None:
        assert "usage" not in result.attempts[0]
        assert "usage" not in result.attempts[0]["calls"][0]


def test_skips_disabled_and_paused_for_image():
    client = httpx2.Client(transport=httpx2.MockTransport(lambda request: pytest.fail("called")))
    providers = [
        Provider("jev", "a", enabled=False),
        Provider("jev", "b", paused=True),
    ]
    with pytest.raises(ProviderFailure) as error:
        ask(providers, {}, QUESTIONS, images=[b"image"], client=client)
    assert error.value.attempts == []


def test_two_failures_and_endpoint_rejected():
    client = httpx2.Client(transport=httpx2.MockTransport(lambda request: httpx2.Response(401)))
    providers = [
        Provider("onejev", "local", "http://localhost:8000?invalid=1"),
        Provider("jev", "cloud", secret="fake"),
    ]
    with pytest.raises(ProviderFailure) as error:
        ask(providers, {}, QUESTIONS, client=client, retries=0)
    assert len(error.value.attempts) == 2
    assert all("error" in attempt for attempt in error.value.attempts)
    assert error.value.attempts[0]["requests"] == 0


@pytest.mark.parametrize(
    "endpoint", ["http://localhost:8000", "http://localhost:8000/v1/systemone/"]
)
def test_onejev_requires_exact_url(endpoint):
    from h4wk.analysis.providers import _local_url

    with pytest.raises(ValueError, match="/v1/systemone"):
        _local_url(endpoint)


def test_local_never_receives_client_authentication():
    def handler(request):
        assert "authorization" not in request.headers
        assert str(request.url) == "http://localhost:8000/v1/systemone"
        return httpx2.Response(200, json={"model": "local", "answers": {"safe": {"noul": 0}}})

    client = httpx2.Client(
        transport=httpx2.MockTransport(handler), headers={"Authorization": "Bearer wrong"}
    )
    ask(
        [Provider("onejev", "local", "http://localhost:8000/v1/systemone")],
        {},
        QUESTIONS,
        client=client,
    )


@pytest.mark.parametrize("retry_after", ["60", "Thu, 01 Jan 2026 00:01:00 GMT"])
def test_long_retry_after_falls_back_without_early_retry(monkeypatch, retry_after):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 1, 1, tzinfo=UTC)

    monkeypatch.setattr("h4wk.analysis.providers.datetime", Clock)
    monkeypatch.setattr("h4wk.analysis.providers.time.sleep", lambda _: pytest.fail("early retry"))
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx2.Response(429, headers={"Retry-After": retry_after})
        return httpx2.Response(200, json={"answers": {"safe": {"noul": 0}}})

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    result = ask(
        [
            Provider("onejev", "local", "http://localhost:9000/v1/systemone"),
            Provider("jev", "cloud", secret="fake"),
        ],
        {},
        QUESTIONS,
        client=client,
    )
    assert len(calls) == 2
    assert result.attempts[0]["paused_until"] == "2026-01-01T00:01:00+00:00"
    assert result.model is None
    assert result.attempts[1]["configured_model"] == "cloud"
    assert result.attempts[1]["model"] is None


def test_no_echo_model_is_success_and_state_is_object():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx2.Response(200, json={"answers": {"safe": {"noul": 0}}})

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    result = ask(
        [
            Provider("onejev", "local", "http://localhost:9000/v1/systemone"),
            Provider("jev", "cloud", secret="fake"),
        ],
        {"task": "check"},
        QUESTIONS,
        images=[b"image"],
        client=client,
    )
    assert len(calls) == 1
    assert json.loads(calls[0].content)["state"] == {"task": "check", "images": ["<image:1>"]}
    assert result.model is None
    assert result.attempts[0]["configured_model"] == "local"


def test_secret_not_exposed_on_errors(caplog):
    def handler(request):
        raise httpx2.ConnectError("fake-secret", request=request)

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    provider = Provider("jev", "m", secret="fake-secret")
    with pytest.raises(ProviderFailure) as error:
        ask([provider], {}, QUESTIONS, client=client, retries=0)
    assert (
        "fake-secret"
        not in repr(provider) + str(error.value) + repr(error.value.attempts) + caplog.text
    )
