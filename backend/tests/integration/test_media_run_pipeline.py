import json
import os
import shutil
from pathlib import Path

import pytest

from h4wk.collectors.models import Transcript
from h4wk.core.types import TranscriptKind
from h4wk.media.run import process_capture


class FakeWorker:
    def transcribe(self, wav, path):
        assert wav.is_file()
        transcript = Transcript(kind=TranscriptKind.STT, lang="vi", segments=[])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(transcript.model_dump_json(), encoding="utf-8")
        return transcript


@pytest.mark.parametrize(
    "real_ocr",
    [
        False,
        pytest.param(
            True,
            marks=pytest.mark.skipif(
                os.getenv("H4WK_TEST_OCR") != "1", reason="Chạy model CUDA với H4WK_TEST_OCR=1"
            ),
        ),
    ],
)
def test_real_proxy_frames_and_ocr(tmp_path, monkeypatch, real_ocr):
    cap = tmp_path / "video" / "captures" / "20261118T154530"
    cap.mkdir(parents=True)
    clip = Path(__file__).parents[1] / "fixtures" / "clips" / "corner-text.mp4"
    shutil.copyfile(clip, cap / "video.mp4")
    (cap / "normalized.json").write_text(
        json.dumps(
            {
                "schema": "h4wk.normalized/1",
                "video": {"id": "v", "channel_id": "c", "title": "t"},
                "media": [{"kind": "video", "file": "video.mp4"}],
            }
        ),
        encoding="utf-8",
    )
    (cap / "manifest.json").write_text(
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
                "files": {"video.mp4": {"sha256": "a" * 64, "bytes": clip.stat().st_size}},
            }
        ),
        encoding="utf-8",
    )
    if not real_ocr:
        monkeypatch.setattr("h4wk.media.ocr._recognize", lambda paths: [[] for _ in paths])
    output = process_capture(cap, "r_test", worker=FakeWorker())
    assert (output / "proxy_720p.mp4").is_file()
    assert (output / "audio_16k.wav").is_file()
    assert (output / "transcripts/stt.vi.json").is_file()
    assert (output / "frames/index.json").is_file()
    assert (output / "ocr.json").is_file()
    evidence = json.loads((output / "evidence.json").read_text(encoding="utf-8"))
    assert any(item["kind"] == "frame" for item in evidence["items"])
    timeline = json.loads((output / "timeline.json").read_text(encoding="utf-8"))
    assert any(segment["frames"] for segment in timeline["segments"])
    if real_ocr:
        assert any(
            item["kind"] == "ocr" and "CHI TIẾT" in item["text"] for item in evidence["items"]
        )
