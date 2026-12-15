import json
from pathlib import Path

import httpx2
import pytest

from h4wk.collectors.base import Blocked, NotFound, QuotaExceeded, Transient, Unsupported
from h4wk.collectors.models import TranscriptKind
from h4wk.collectors.providers.transcriptapi import fetch_transcript

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "transcriptapi"
VIDEO = "h4wkDemo001"
TOKEN = "fake-token"


def response() -> dict:
    return json.loads((FIXTURES / "transcript.json").read_text(encoding="utf-8"))


def client(handler):
    return httpx2.Client(transport=httpx2.MockTransport(handler), follow_redirects=True)


def test_fetch_transcript() -> None:
    def handler(request):
        assert str(request.url).startswith("https://transcriptapi.com/api/v2/youtube/transcript?")
        assert request.url.params["video_url"] == VIDEO
        assert request.url.params["language"] == "vi"
        assert request.url.params["format"] == "json"
        assert request.url.params["include_timestamp"] == "true"
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        assert TOKEN not in str(request.url)
        return httpx2.Response(200, json=response())

    transcript = fetch_transcript(VIDEO, "vi", TOKEN, client=client(handler))
    assert transcript.kind == TranscriptKind.AUTO
    assert transcript.lang == "vi"
    assert [(s.start, s.end, s.text) for s in transcript.segments] == [
        (1.0, 3.5, "Xin chào"),
        (4.0, 5.0, "Thử nghiệm"),
    ]


@pytest.mark.parametrize(
    "status,code,error",
    [
        (401, "bad", Blocked),
        (402, "bad", QuotaExceeded),
        (429, "bad", QuotaExceeded),
        (404, "video_unavailable", NotFound),
        (404, "no_captions", Unsupported),
        (503, "bad", Transient),
    ],
)
def test_error_status(status, code, error) -> None:
    def handler(request):
        return httpx2.Response(status, json={"code": code, "detail": TOKEN})

    with pytest.raises(error) as exc:
        fetch_transcript(VIDEO, "vi", TOKEN, client=client(handler))
    assert TOKEN not in str(exc.value)


def test_redirect_is_not_followed() -> None:
    requests = []

    def handler(request):
        requests.append(request)
        return httpx2.Response(302, headers={"Location": "https://example.org/"})

    with pytest.raises(Blocked):
        fetch_transcript(VIDEO, "vi", TOKEN, client=client(handler))
    assert len(requests) == 1


def test_unknown_kind_and_priority() -> None:
    from h4wk.media.transcripts import TRANSCRIPT_PRIORITY, choose_transcript

    data = response() | {"language": "vi"}
    unknown = fetch_transcript(
        VIDEO, "vi", TOKEN, client=client(lambda r: httpx2.Response(200, json=data))
    )
    assert unknown.kind == TranscriptKind.UNKNOWN
    known = unknown.model_copy(update={"kind": TranscriptKind.AUTO})
    assert choose_transcript([unknown, known], TRANSCRIPT_PRIORITY) == known
    assert choose_transcript([unknown], TRANSCRIPT_PRIORITY) == unknown


@pytest.mark.parametrize(
    "change",
    [
        {"video_id": "otherVideo1"},
        {"language": "asr-en"},
        {"transcript": [{"text": "x", "start": 1, "duration": -1}]},
        {"transcript": [{"text": "x", "start": 1, "duration": float("nan")}]},
        {"transcript": [{"text": "x", "start": -1, "duration": 1}]},
    ],
)
def test_invalid_response(change) -> None:
    data = response() | change
    with pytest.raises((Unsupported, Transient)):
        fetch_transcript(
            VIDEO, "vi", TOKEN, client=client(lambda r: httpx2.Response(200, text=json.dumps(data)))
        )


@pytest.mark.parametrize("start,duration", [(10**400, 1), (1, 10**400), (1e308, 1e308)])
def test_unrepresentable_timestamps(start, duration) -> None:
    data = response() | {"transcript": [{"text": "x", "start": start, "duration": duration}]}
    with pytest.raises(Transient):
        fetch_transcript(
            VIDEO, "vi", TOKEN, client=client(lambda r: httpx2.Response(200, json=data))
        )


@pytest.mark.parametrize("token", ["bí-mật", "x\x00y", "x\x7fy", "x\ty"])
def test_invalid_token_never_reaches_http(token) -> None:
    def handler(request):
        pytest.fail("invalid token must not reach HTTP")

    with pytest.raises(Blocked) as exc:
        fetch_transcript(VIDEO, "vi", token, client=client(handler))
    assert token not in str(exc.value)


@pytest.mark.parametrize("video,lang", [("bad", "vi"), (VIDEO, "vi&x=1"), (VIDEO, "")])
def test_invalid_input(video, lang) -> None:
    def handler(request):
        pytest.fail("invalid input must not reach HTTP")

    with pytest.raises(Blocked):
        fetch_transcript(video, lang, TOKEN, client=client(handler))
