import json
from datetime import datetime

import pytest
from sqlalchemy import text

from h4wk.collectors.models import Comment, Normalized, Video
from h4wk.core import config
from h4wk.core.db import get_engine
from h4wk.core.entities import snapshot_entities
from h4wk.core.types import VN_TZ
from h4wk.evidence.catalog import RunCatalog
from h4wk.evidence.models import Trigger
from h4wk.evidence.writer import CaptureWriter, sha256_file
from h4wk.jobs.run_analysis import analyze_run
from h4wk.jobs.run_media import run_media
from h4wk.media.run import RunEvidence


def _capture(tmp_path):
    writer = CaptureWriter(
        tmp_path / "videos/v/captures",
        source_url="https://example.org",
        collector="system:test",
        trigger=Trigger(type="manual"),
        level="full",
        now=datetime(2025, 1, 1, tzinfo=VN_TZ),
    )
    return writer.finalize(
        Normalized(
            schema="h4wk.normalized/1",
            video=Video(id="v", channel_id="c", title="title"),
            comments=[Comment(id="c1", text="captured comment")],
        ),
        [],
    )


def test_analyze_run_uses_open_run_snapshot_and_validates_identity(tmp_path, monkeypatch):
    from h4wk.jobs import run_analysis as module

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    catalog = RunCatalog(get_engine(tmp_path), tmp_path)
    fingerprint = snapshot_entities()
    capture = _capture(tmp_path)
    run_id = "r_analysis"
    run_dir, _ = run_media(
        catalog, capture, run_id, fingerprint, "model", "question", {}, worker=None
    )
    with catalog.engine.begin() as conn:
        conn.execute(
            text("UPDATE monitor_comments SET version=1 WHERE video_id='v' AND comment_id='c1'")
        )
        conn.execute(
            text(
                "INSERT INTO monitor_comment_versions VALUES "
                "('v', 'c1', 1, 'changed comment', 'test', '2025-01-02T00:00:00+07:00')"
            )
        )

    evidence = RunEvidence.model_validate_json((run_dir / "evidence.json").read_bytes())
    captured = catalog.run_comments(run_id)
    assert next(comment for comment in captured if comment.id == "c1").text == "captured comment"

    monkeypatch.setattr(module, "prepare_run_images", lambda *a, **k: ([], {}, {}))
    observed = {}

    def fake_analyze(run, data, timeline_arg, entities, provider_list, images, matches):
        observed["comments"] = [(item.id, item.text) for item in data.comments]
        observed["providers"] = provider_list
        observed["matches"] = matches
        return module.AnalysisResult(
            run_id=run.run_id, findings=[], calls=[], question_version="test"
        )

    monkeypatch.setattr(module, "analyze_v2", fake_analyze)
    providers = object()
    result = analyze_run(
        catalog, capture, run_dir, fingerprint, provider_list=providers, embedder=object()
    )
    assert result.run_id == run_id
    assert observed["comments"] == [("c1", "captured comment")]
    assert observed["providers"] is providers
    assert observed["matches"] == {}

    (run_dir / "evidence.json").write_text(
        evidence.model_copy(update={"run_id": "r_other"}).model_dump_json(), encoding="utf-8"
    )
    files_path = run_dir / ".media-files.json"

    files = json.loads(files_path.read_text(encoding="utf-8"))
    files["evidence.json"]["sha256"] = sha256_file(run_dir / "evidence.json")
    files["evidence.json"]["bytes"] = (run_dir / "evidence.json").stat().st_size
    files_path.write_text(json.dumps(files, sort_keys=True), encoding="utf-8")
    with pytest.raises(ValueError, match="identity"):
        analyze_run(catalog, capture, run_dir, fingerprint, provider_list=providers, embedder=None)

    (run_dir / "evidence.json").write_bytes(evidence.model_dump_json().encode("utf-8"))
    with pytest.raises(ValueError, match="media files"):
        analyze_run(
            catalog,
            capture,
            run_dir,
            "another-snapshot",
            provider_list=providers,
            embedder=None,
        )


def test_analyze_run_propagates_provider_error(tmp_path, monkeypatch):
    from h4wk.jobs import run_analysis as module

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    catalog = RunCatalog(get_engine(tmp_path), tmp_path)
    fingerprint = snapshot_entities()
    capture = _capture(tmp_path)
    run_dir, _ = run_media(
        catalog, capture, "r_failure", fingerprint, "model", "question", {}, worker=None
    )
    monkeypatch.setattr(module, "prepare_run_images", lambda *a, **k: ([], {}, {}))

    class ProviderFailure(RuntimeError):
        pass

    def fail(*_args, **_kwargs):
        raise ProviderFailure("provider failed")

    monkeypatch.setattr(module, "analyze_v2", fail)
    with pytest.raises(ProviderFailure, match="provider failed"):
        analyze_run(catalog, capture, run_dir, fingerprint, provider_list=[], embedder=None)
