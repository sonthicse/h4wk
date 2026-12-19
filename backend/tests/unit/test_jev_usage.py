import io
import json
from datetime import datetime, timedelta
from urllib.error import HTTPError

import pytest
from _analysis_sample import ENTITY, _data
from fastapi.testclient import TestClient

from h4wk.analysis import jev
from h4wk.media.timeline import FrameOcr, Segment

SECRET = "tsk-THISISAFULLSECRETKEY0003"
TEXT_MARK = "NOIDUNGBIMAT"


def _answer(noul=0.9):
    return {
        "model": "jev-test",
        "usage": {"input_tokens": 100, "output_tokens": 10},
        "answers": {
            "category": {"probabilities": {"insult": 0.8}},
            "is_attack": {"noul": noul},
            "target": {"choice": ENTITY.id},
            "severity": {"score": 1.0},
        },
    }


def _lines(data_dir):
    path = data_dir / "jev_calls.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def _run(monkeypatch, replies):
    data, timeline = _data()
    data.video.title = TEXT_MARK
    data.video.description = ""
    data.comments = []
    timeline.thumbnails = []
    ocr = FrameOcr(text="Chữ trên ảnh", bbox=[0, 0, 1, 1], frame="f.jpg", t=0)
    timeline.segments = [Segment(id="seg_0001", start=0, end=1, ocr=[ocr])]
    replies = iter(replies)

    def urlopen(request, timeout):
        item = next(replies)
        if isinstance(item, Exception):
            raise item
        return io.BytesIO(json.dumps(item).encode("utf-8"))

    monkeypatch.setattr(jev.secrets, "get", lambda name: SECRET)
    monkeypatch.setattr(jev.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(jev.time, "sleep", lambda s: None)
    monkeypatch.setattr(jev, "CONCURRENCY", 1)
    return jev.classify(data.model_copy(update={"comments": []}), timeline, [ENTITY], [], "r_x")


def test_one_line_per_logical_request(data_dir, monkeypatch):
    http = lambda code: HTTPError(jev.URL, code, "", {"retry-after": "0"}, None)  # noqa: E731
    _run(monkeypatch, [_answer(), http(429), http(429), _answer(0.1)])
    rows = _lines(data_dir)
    sources = [r["source_kind"] for r in rows]
    assert sources.count("title") == 1
    title = next(r for r in rows if r["source_kind"] == "title")
    assert title["status"] == "ok" and title["kept"] is True and title["retries_429"] == 0
    assert (title["input_tokens"], title["output_tokens"]) == (100, 10)
    other = rows[1]
    assert other["status"] == "ok" and other["retries_429"] == 2 and other["kept"] is False
    assert [r["source_kind"] for r in rows] == ["title", "ocr"]
    assert datetime.fromisoformat(rows[0]["at"]).utcoffset() == timedelta(hours=7)


def test_error_line_keeps_status_only(data_dir, monkeypatch):
    _run(monkeypatch, [HTTPError(jev.URL, 500, "", {}, None) for _ in range(2)])
    rows = _lines(data_dir)
    assert rows and all(r["status"] == "HTTP 500" for r in rows)
    assert all(r["input_tokens"] is None for r in rows)


def test_log_never_contains_text_images_or_key(data_dir, monkeypatch):
    _run(monkeypatch, [_answer(), _answer()])
    text = (data_dir / "jev_calls.jsonl").read_text(encoding="utf-8")
    assert TEXT_MARK not in text and SECRET not in text and "base64" not in text
    assert set(json.loads(text.splitlines()[0])) == {
        "at",
        "video_id",
        "capture",
        "run_id",
        "source_kind",
        "images",
        "input_tokens",
        "output_tokens",
        "kept",
        "status",
        "retries_429",
    }


def test_legacy_usage_and_test_routes_are_retired(client: TestClient):
    assert client.get("/api/settings/jev/usage").status_code == 404
    assert client.post("/api/settings/jev/test").status_code == 404


@pytest.mark.parametrize("usage", [TEXT_MARK, {"input_tokens": True, "output_tokens": -1}])
def test_malformed_usage_records_null_tokens(data_dir, monkeypatch, usage):
    _run(monkeypatch, [{**_answer(), "usage": usage}, _answer()])
    first, second = _lines(data_dir)
    assert first["input_tokens"] is None and first["output_tokens"] is None
    assert second["input_tokens"] == 100
    assert TEXT_MARK not in json.dumps(first)
