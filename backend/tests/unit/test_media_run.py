import json

import pytest

from h4wk.media import run
from h4wk.media.keyframes import Keyframe
from h4wk.media.ocr import OcrLine


@pytest.fixture
def capture(tmp_path):
    path = tmp_path / "videos" / "video1" / "captures" / "20261118T154530"
    path.mkdir(parents=True)
    data = {
        "schema": "h4wk.normalized/1",
        "video": {"id": "video1", "channel_id": "channel", "title": "Title"},
        "transcripts": [
            {
                "kind": "uploaded",
                "lang": "vi",
                "segments": [
                    {"start": 1, "end": 2, "text": "First."},
                    {"start": 3, "end": 4, "text": "Second."},
                ],
            }
        ],
        "media": [{"kind": "video", "file": "video.mp4"}],
    }
    (path / "normalized.json").write_text(json.dumps(data), encoding="utf-8")
    (path / "manifest.json").write_text(
        json.dumps(
            {
                "schema": "h4wk.manifest/1",
                "source_url": "https://example.org",
                "collected_at": "2026-11-18T15:45:30+07:00",
                "collector": "user:test",
                "trigger": {"type": "manual"},
                "level": "full",
                "tool_version": "test",
                "sources": [],
                "files": {"video.mp4": {"sha256": "a" * 64, "bytes": 8}},
            }
        ),
        encoding="utf-8",
    )
    (path / "video.mp4").write_bytes(b"original")
    return path


def test_separate_runs_keep_individual_evidence_and_capture(capture, monkeypatch):
    calls = []
    frames = [Keyframe(file="frames/000001.jpg", t=8, scene=1, hash="0" * 16)]
    lines = [OcrLine(frame=frames[0].file, t=8, text="Sign", bbox=[0, 0, 1, 1], score=0.9)]

    def transcribe(cap, out, worker):
        calls.append(out)
        (out / "proxy_720p.mp4").write_bytes(b"proxy")
        return "video.mp4"

    monkeypatch.setattr(run.stt, "transcribe_capture", transcribe)
    monkeypatch.setattr(run, "extract_keyframes", lambda out: frames)
    monkeypatch.setattr(run.ocr, "process_ocr", lambda cap, out: lines)
    before = {p.name: p.read_bytes() for p in capture.iterdir()}
    first = run.process_capture(capture, "r_first", worker=object())
    second = run.process_capture(capture, "r_second", worker=object())
    assert first != second and len(calls) == 2
    for out in (first, second):
        evidence = json.loads((out / "evidence.json").read_text(encoding="utf-8"))
        speech = [item for item in evidence["items"] if item["kind"] == "speech"]
        assert [(s["id"], s["start"], s["end"], s["text"]) for s in speech] == [
            ("speech:uploaded:000001", 1, 2, "First."),
            ("speech:uploaded:000002", 3, 4, "Second."),
        ]
        frame = next(item for item in evidence["items"] if item["kind"] == "frame")
        assert frame["start"] == 8 and frame["frame"] == frames[0].file and frame["scene"] == 1
        line = next(item for item in evidence["items"] if item["kind"] == "ocr")
        assert line["bbox"] == [0, 0, 1, 1] and line["start"] == 8
        timeline = json.loads((out / "timeline.json").read_text(encoding="utf-8"))
        assert any(segment["frames"] for segment in timeline["segments"])
    assert before == {p.name: p.read_bytes() for p in capture.iterdir()}
    with pytest.raises(FileExistsError):
        run.process_capture(capture, "r_first", worker=object())


def test_collision_between_thumbnail_and_frame_ocr(capture, monkeypatch):
    path = "frames/000001.jpg"
    normalized = json.loads((capture / "normalized.json").read_text(encoding="utf-8"))
    normalized["thumbnails"] = [{"name": "thumbnail", "file": path}]
    (capture / "normalized.json").write_text(json.dumps(normalized), encoding="utf-8")
    frames = [Keyframe(file=path, t=3, scene=1, hash="0" * 16)]
    lines = [
        OcrLine(frame=path, t=3, text="video text", bbox=[0, 0, 1, 1], score=0.9),
        OcrLine(frame=path, t=None, text="thumbnail text", bbox=[1, 1, 2, 2], score=0.8),
    ]
    monkeypatch.setattr(run.stt, "transcribe_capture", lambda *args: "video.mp4")
    monkeypatch.setattr(run, "extract_keyframes", lambda out: frames)
    monkeypatch.setattr(run.ocr, "process_ocr", lambda cap, out: lines)
    out = run.process_capture(capture, "r_collision", worker=object())
    timeline = json.loads((out / "timeline.json").read_text(encoding="utf-8"))
    assert [line["text"] for line in timeline["thumbnails"][0]["ocr"]] == ["thumbnail text"]
    assert [(line["text"], line["t"]) for seg in timeline["segments"] for line in seg["ocr"]] == [
        ("video text", 3)
    ]
    evidence = json.loads((out / "evidence.json").read_text(encoding="utf-8"))
    ocr_items = [item for item in evidence["items"] if item["kind"] == "ocr"]
    assert [(i["id"], i["text"], i["start"]) for i in ocr_items] == [
        (f"ocr:frame:{path}:000001", "video text", 3),
        (f"ocr:thumbnail:{path}:000001", "thumbnail text", None),
    ]


def test_failure_does_not_publish_or_change_prior_run(capture, monkeypatch):
    parent = capture.parent.parent / "runs"
    old = parent / "r_old"
    old.mkdir(parents=True)
    (old / "timeline.json").write_text("old", encoding="utf-8")

    def transcribe(cap, out, worker):
        (out / "proxy_720p.mp4").write_bytes(b"partial")
        return "video.mp4"

    def fail(out):
        raise RuntimeError("broken")

    monkeypatch.setattr(run.stt, "transcribe_capture", transcribe)
    monkeypatch.setattr(run, "extract_keyframes", fail)
    with pytest.raises(RuntimeError, match="broken"):
        run.process_capture(capture, "r_failed", worker=object())
    assert sorted(p.name for p in parent.iterdir()) == ["r_old"]
    assert (old / "timeline.json").read_text(encoding="utf-8") == "old"


@pytest.mark.parametrize("run_id", ["../bad", "", "/absolute", "."])
def test_invalid_run_id(capture, run_id):
    with pytest.raises(ValueError):
        run.process_capture(capture, run_id, worker=object())
