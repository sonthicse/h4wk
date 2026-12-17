from datetime import datetime

import pytest
from sqlalchemy import text

from h4wk.analysis.models import AnalysisResult
from h4wk.collectors.models import Comment, Normalized, Video
from h4wk.core.db import get_engine
from h4wk.core.types import VN_TZ
from h4wk.evidence.catalog import RunCatalog
from h4wk.evidence.models import Trigger
from h4wk.evidence.run_view import read_run_evidence
from h4wk.evidence.writer import CaptureWriter
from h4wk.media.run import RunEvidence
from h4wk.media.timeline import Timeline
from h4wk.monitor.comments import CommentPage, MonitorComments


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
        Normalized(schema="h4wk.normalized/1", video=Video(id="v1", channel_id="c", title="title")),
        [],
    )
    catalog = RunCatalog(engine, tmp_path)
    catalog.register_capture(capture)
    return catalog


def start(catalog, run_id):
    return catalog.start_run("v1", "20250101T000000", run_id, "snapshot", "model", "question", {})


def publish(catalog, run_id):
    run_dir = catalog.root / "videos/v1/runs" / run_id
    run_dir.mkdir(parents=True)
    evidence = RunEvidence(
        schema_version="h4wk.media-evidence/1",
        video_id="v1",
        capture="20250101T000000",
        run_id=run_id,
        items=[],
    )
    timeline = Timeline(schema="h4wk.timeline/1", video_id="v1", capture="20250101T000000")
    analysis = AnalysisResult(run_id=run_id, findings=[], calls=[], question_version="test/1")
    files = {
        "evidence.json": evidence.model_dump_json(),
        "timeline.json": timeline.model_dump_json(by_alias=True),
        "analysis.json": analysis.model_dump_json(),
    }
    for name, payload in files.items():
        (run_dir / name).write_text(payload, encoding="utf-8")
    catalog.finish_run(run_id, "draft", list(files))


def test_reads_only_matching_published_run_snapshot_and_discarded_file(catalog):
    comments = MonitorComments(catalog.engine)
    comments.ingest(
        CommentPage("v1", "test", "all", True, [Comment(id="c1", text="old")]),
        datetime(2025, 1, 1, tzinfo=VN_TZ),
    )
    start(catalog, "r_one")
    publish(catalog, "r_one")
    comments.ingest(
        CommentPage("v1", "test", "all", True, [Comment(id="c1", text="new")]),
        datetime(2025, 1, 1, 0, 0, 1, tzinfo=VN_TZ),
    )
    start(catalog, "r_two")
    publish(catalog, "r_two")

    first = read_run_evidence(catalog, "v1", "r_one")
    second = read_run_evidence(catalog, "v1", "r_two")
    assert (first.analysis.run_id, first.comments[0].text) == ("r_one", "old")
    assert (second.analysis.run_id, second.comments[0].text) == ("r_two", "new")

    catalog.discard_run("r_one")
    assert read_run_evidence(catalog, "v1", "r_one").evidence.run_id == "r_one"
    with pytest.raises(ValueError, match="Unknown run"):
        read_run_evidence(catalog, "v2", "r_one")


def test_rejects_missing_failed_and_corrupted_evidence(catalog):
    start(catalog, "r_failed")
    catalog.finish_run("r_failed", "failed", [])
    with pytest.raises(ValueError, match="unavailable"):
        read_run_evidence(catalog, "v1", "r_failed")

    start(catalog, "r_corrupt")
    publish(catalog, "r_corrupt")
    (catalog.root / "videos/v1/runs/r_corrupt/evidence.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid run file"):
        read_run_evidence(catalog, "v1", "r_corrupt")
