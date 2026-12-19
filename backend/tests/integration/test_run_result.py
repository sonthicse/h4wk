from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import text

from h4wk.alerts import service
from h4wk.analysis.models import AnalysisEvidence, AnalysisFinding, AnalysisResult
from h4wk.collectors.models import Comment, Normalized, Video
from h4wk.core.db import get_engine
from h4wk.core.types import VN_TZ
from h4wk.evidence.catalog import Changed, RunCatalog
from h4wk.evidence.models import Trigger
from h4wk.evidence.writer import CaptureWriter
from h4wk.jobs.run_result import apply_result, discard_result, publish_result


@pytest.fixture
def catalog(tmp_path):
    engine = get_engine(tmp_path)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO entity_snapshots VALUES ('snapshot', '[]')"))
    capture = CaptureWriter(
        tmp_path / "videos/v1/captures",
        source_url="https://example.org",
        collector="system:test",
        trigger=Trigger(type="manual"),
        level="full",
        now=datetime(2025, 1, 1, tzinfo=VN_TZ),
    ).finalize(
        Normalized(
            schema="h4wk.normalized/1",
            video=Video(id="v1", channel_id="c", title="title"),
            comments=[
                Comment(id="p", text="Bình luận cha"),
                Comment(id="c", text="Trích dẫn trong bản thu", parent_id="p"),
            ],
        ),
        [],
    )
    catalog = RunCatalog(engine, tmp_path)
    catalog.register_capture(capture)
    return catalog


def start(catalog, run_id):
    return catalog.start_run("v1", "20250101T000000", run_id, "snapshot", "model", "question", {})


def result(run_id):
    return AnalysisResult(run_id=run_id, findings=[], calls=[], question_version="t012/1")


def test_apply_run_uses_snapshot_quote_for_comment_finding(catalog, monkeypatch):
    from h4wk.api import videos
    from h4wk.jobs.comment_analysis import process_one
    from h4wk.monitor.comments import CommentPage, MonitorComments

    monkeypatch.setattr(service, "get_engine", lambda: catalog.engine)
    monkeypatch.setattr(videos, "get_engine", lambda: catalog.engine)
    monkeypatch.setattr(videos, "data_dir", lambda: catalog.root)
    run_id = "r_comment"
    version = start(catalog, run_id)
    (catalog.root / f"videos/v1/runs/{run_id}").mkdir(parents=True)
    finding = service.FindingInput(
        source_kind="comment",
        source_id="c",
        location="digest",
        content="digest",
        entity=None,
        category="insult",
        severity="high",
    )
    analysis = result(run_id)
    analysis.findings.append(
        AnalysisFinding(
            input=finding,
            evidence_ids=["comment:p", "comment:c"],
            evidence=[
                AnalysisEvidence(id="comment:p", kind="comment", quote="Bình luận cha"),
                AnalysisEvidence(id="comment:c", kind="comment", quote="Trích dẫn trong bản thu"),
            ],
        )
    )
    publish_result(catalog, analysis, complete=True, media_files=[])
    apply_result(catalog, "v1", run_id, version)
    stored = service.detail("v1").findings[0]
    assert stored.key == finding.key
    assert stored.finding.quote == "Trích dẫn trong bản thu"
    assert stored.finding.comment_ref == service.CommentRef(
        video_id="v1", comment_id="c", version=run_id, kind="run"
    )
    evidence = videos.get_comment_evidence("v1", "v1", "c", run_id, "run")
    assert evidence.comment.text == stored.finding.quote
    assert evidence.parent.text == "Bình luận cha"
    assert evidence.historical
    with pytest.raises(videos.HTTPException) as missing:
        videos.get_comment_evidence("v2", "v2", "c", run_id, "run")
    assert missing.value.status_code == 404
    monitor = MonitorComments(catalog.engine)
    monitor.ingest(
        CommentPage("v1", "fixture", "all", True, [evidence.comment]),
        datetime(2025, 1, 1, tzinfo=VN_TZ),
    )
    assert process_one(monitor, lambda claim: [finding])
    (merged,) = service.detail("v1").findings
    assert merged.key == stored.key
    assert merged.finding.comment_ref.kind == "monitor"


def test_publish_restart_apply_stale_discard_and_integrity(catalog, monkeypatch):
    version = start(catalog, "r_one")
    result_file = catalog.root / "videos/v1/runs/r_one/analysis.json"
    media = catalog.root / "videos/v1/runs/r_one/media.json"
    result_file.parent.mkdir(parents=True)
    media.write_text("{}", encoding="utf-8")
    publish_result(catalog, result("r_one"), complete=True, media_files=["media.json"])
    first_bytes = result_file.read_bytes()
    publish_result(catalog, result("r_one"), complete=True, media_files=["media.json"])
    assert result_file.read_bytes() == first_bytes
    result_file.unlink()
    import h4wk.jobs.run_result as module

    original_tempfile = module.tempfile.NamedTemporaryFile
    temp_paths = []

    def interrupted_tempfile(*args, **kwargs):
        stream = original_tempfile(*args, **kwargs)
        temp_paths.append(Path(stream.name))
        return stream

    def interrupted_fsync(fd):
        raise OSError("interrupted while writing")

    monkeypatch.setattr(module.os, "fsync", interrupted_fsync)
    monkeypatch.setattr(module.tempfile, "NamedTemporaryFile", interrupted_tempfile)
    with pytest.raises(OSError, match="interrupted"):
        publish_result(catalog, result("r_one"), complete=True, media_files=["media.json"])
    monkeypatch.undo()
    assert not result_file.exists()
    assert not temp_paths[0].exists()
    publish_result(catalog, result("r_one"), complete=True, media_files=["media.json"])
    restarted = RunCatalog(catalog.engine, catalog.root)
    apply_result(restarted, "v1", "r_one", version)
    assert restarted.get_video("v1")["current_run_id"] == "r_one"
    # Run đã hoàn tất vẫn có thể áp dụng dù không nằm trong 100 mục đầu.
    with restarted.engine.begin() as conn:
        for index in range(105):
            conn.execute(
                text(
                    "INSERT INTO catalog_runs "
                    "(id, video_id, capture, entity_fingerprint, model, question, config, "
                    "comments, "
                    "alert_version, base_version, status, files) "
                    "SELECT :id, video_id, capture, entity_fingerprint, model, question, config, "
                    "comments, alert_version, base_version, 'failed', '{}' "
                    "FROM catalog_runs WHERE id='r_one'"
                ),
                {"id": f"r_dummy_{index:03d}"},
            )
    start(restarted, "r_paged")
    (restarted.root / "videos/v1/runs/r_paged").mkdir(parents=True)
    publish_result(restarted, result("r_paged"), complete=False, media_files=[])
    # IDs được sắp xếp: r_paged nằm sau 100 run giả lập.
    apply_result(restarted, "v1", "r_paged", 1)
    assert restarted.get_video("v1")["current_run_id"] == "r_paged"

    start(restarted, "r_stale")
    (restarted.root / "videos/v1/runs/r_stale").mkdir(parents=True)
    publish_result(restarted, result("r_stale"), complete=False, media_files=[])
    with restarted.engine.begin() as conn:
        conn.execute(text("UPDATE catalog_videos SET version=version+1 WHERE id='v1'"))
    with pytest.raises(Changed):
        apply_result(restarted, "v1", "r_stale", 2)
    assert restarted.get_video("v1")["current_run_id"] == "r_paged"
    discard_result(restarted, "r_stale")
    with restarted.engine.connect() as conn:
        stale = conn.execute(
            text("SELECT status FROM catalog_runs WHERE id='r_stale'")
        ).scalar_one()
    assert stale == "discarded"


def test_rejects_cross_video_and_tampered_checksum(catalog):
    version = start(catalog, "r_bad")
    run_root = catalog.root / "videos/v1/runs/r_bad"
    run_root.mkdir(parents=True)
    publish_result(catalog, result("r_bad"), complete=True, media_files=[])
    run_root.joinpath("analysis.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        apply_result(catalog, "v2", "r_bad", version)
    with pytest.raises(ValueError, match="Invalid run file"):
        apply_result(catalog, "v1", "r_bad", version)
    assert catalog.get_video("v1")["current_run_id"] is None
