from datetime import datetime

import pytest
from sqlalchemy import text

from h4wk.collectors.models import Normalized, Video
from h4wk.core.db import get_engine
from h4wk.core.types import VN_TZ
from h4wk.evidence.catalog import RunCatalog
from h4wk.evidence.models import Trigger
from h4wk.evidence.writer import CaptureWriter
from h4wk.jobs.run_media import run_media


def test_media_runs_retry_and_failure(tmp_path, monkeypatch):
    catalog = RunCatalog(get_engine(tmp_path), tmp_path)
    with catalog.engine.begin() as conn:
        conn.execute(text("INSERT INTO entity_snapshots VALUES ('snapshot', '[]')"))
    writer = CaptureWriter(
        tmp_path / "videos/v/captures",
        source_url="https://example.org",
        collector="system:test",
        trigger=Trigger(type="manual"),
        level="full",
        now=datetime(2025, 1, 1, tzinfo=VN_TZ),
    )
    capture = writer.finalize(
        Normalized(schema="h4wk.normalized/1", video=Video(id="v", channel_id="c", title="t")), []
    )
    args = (catalog, capture, "r_one", "snapshot", "model", "question", {})
    from h4wk.jobs import run_media as module

    original = module.process_capture

    def crash_after_publish(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("interrupted")

    monkeypatch.setattr(module, "process_capture", crash_after_publish)
    with pytest.raises(RuntimeError, match="interrupted"):
        run_media(*args, worker=None)
    monkeypatch.setattr(module, "process_capture", original)
    first, version = run_media(*args, worker=None)
    second, _ = run_media(
        catalog, capture, "r_two", "snapshot", "model", "question", {}, worker=None
    )
    assert first != second and first.is_dir() and second.is_dir() and version == 0
    monkeypatch.setattr(
        "h4wk.jobs.run_media.process_capture", lambda *a, **k: pytest.fail("reprocessed")
    )
    assert run_media(*args, worker=None) == (first, version)
    timeline = first / "timeline.json"
    content = timeline.read_bytes()
    timeline.write_bytes(content + b" ")
    with pytest.raises(ValueError, match="Invalid media files"):
        run_media(*args, worker=None)
    timeline.unlink()
    with pytest.raises((ValueError, OSError)):
        run_media(*args, worker=None)
    assert catalog.get_video("v")["current_run_id"] is None
