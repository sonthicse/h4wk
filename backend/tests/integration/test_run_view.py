import json
from datetime import datetime

import pytest
from sqlalchemy import text

from h4wk.alerts.service import FindingInput
from h4wk.analysis.models import AnalysisEvidence, AnalysisFinding, AnalysisResult
from h4wk.collectors.models import Comment, Normalized, Video
from h4wk.core.db import get_engine
from h4wk.core.types import VN_TZ
from h4wk.evidence.catalog import RunCatalog
from h4wk.evidence.models import Trigger
from h4wk.evidence.run_view import read_run_evidence
from h4wk.evidence.writer import CaptureWriter
from h4wk.media.run import FrameEvidence, OcrEvidence, RunEvidence
from h4wk.media.timeline import Timeline
from h4wk.monitor.comments import CommentPage, MonitorComments


@pytest.fixture
def catalog(data_dir):
    engine = get_engine(data_dir)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO entity_snapshots VALUES ('snapshot', '[]')"))
    writer = CaptureWriter(
        data_dir / "videos/v1/captures",
        source_url="https://example.org",
        collector="system:test",
        trigger=Trigger(type="manual"),
        level="full",
        now=datetime(2025, 1, 1, tzinfo=VN_TZ),
    )
    (writer.workdir("fixture") / "thumb.jpg").write_bytes(b"capture thumbnail")
    capture = writer.finalize(
        Normalized(schema="h4wk.normalized/1", video=Video(id="v1", channel_id="c", title="title")),
        [],
    )
    catalog = RunCatalog(engine, data_dir)
    catalog.register_capture(capture)
    return catalog


def start(catalog, run_id):
    return catalog.start_run("v1", "20250101T000000", run_id, "snapshot", "model", "question", {})


def publish(catalog, run_id, *, media=False, findings=(), status="draft"):
    run_dir = catalog.root / "videos/v1/runs" / run_id
    run_dir.mkdir(parents=True)
    evidence = RunEvidence(
        schema_version="h4wk.media-evidence/1",
        video_id="v1",
        capture="20250101T000000",
        run_id=run_id,
        items=[
            FrameEvidence(id="frame:frames/01.jpg", frame="frames/01.jpg", start=2),
            FrameEvidence(id="thumbnail:fixture", frame="sources/fixture/thumb.jpg", start=None),
        ]
        if media
        else [],
    )
    timeline = Timeline(schema="h4wk.timeline/1", video_id="v1", capture="20250101T000000")
    analysis = AnalysisResult(
        run_id=run_id,
        findings=list(findings),
        calls=[{"model": "fixture-ai", "usage": {"input_tokens": 0, "output_tokens": 4}}],
        question_version="test/1",
    )
    files = {
        "evidence.json": evidence.model_dump_json(),
        "timeline.json": timeline.model_dump_json(by_alias=True),
        "analysis.json": analysis.model_dump_json(),
    }
    for name, payload in files.items():
        (run_dir / name).write_text(payload, encoding="utf-8")
    assets = []
    if media:
        (run_dir / "frames").mkdir()
        (run_dir / "frames/01.jpg").write_bytes(f"image {run_id}".encode())
        (run_dir / "proxy_720p.mp4").write_bytes(f"video {run_id}".encode())
        assets = ["frames/01.jpg", "proxy_720p.mp4"]
    catalog.finish_run(run_id, status, [*files, *assets])


def test_video_detail_distinguishes_current_and_latest_runs(catalog, client):
    path = "/api/video-catalog/v1"
    assert client.get(path).json()["latest_run"] is None
    version = start(catalog, "r_01")
    assert client.get(path).json()["latest_run"]["status"] == "running"
    publish(catalog, "r_01")
    assert (
        client.post(f"{path}/runs/r_01/apply", json={"expected_version": version}).status_code
        == 204
    )
    assert client.get(f"{path}/runs/r_01").json()["analysis"]["finding_keys"] == []
    start(catalog, "r_02")
    catalog.finish_run("r_02", "failed", [])
    state = client.get(f"{path}?run_offset=50").json()
    assert state["video"]["current_run_id"] == "r_01"
    assert state["latest_run"]["id"] == "r_02"
    assert state["latest_run"]["status"] == "failed"
    assert state["runs"] == []
    version = start(catalog, "r_03")
    publish(catalog, "r_03", status="partial")
    assert client.get(path).json()["latest_run"]["incomplete"] is True
    response = client.post(f"{path}/runs/r_03/apply", json={"expected_version": version})
    assert response.status_code == 204
    assert client.get(path).json()["video"]["current_run_id"] == "r_03"
    applied = client.get(f"{path}/runs/r_03").json()["run"]
    assert applied["status"] == "applied" and applied["incomplete"] is True
    status = client.get("/api/dashboard").json()["video_status"]
    assert status["no_findings"] == 0 and status["incomplete"] == 1


@pytest.mark.parametrize("partial", [False, True])
def test_compares_draft_with_current_run(catalog, client, partial):
    def finding(key, severity):
        return AnalysisFinding(
            input=FindingInput(
                source_kind="evidence",
                source_id="v1",
                location=key,
                content=key,
                entity=None,
                category="insult",
                severity=severity,
            ),
            evidence_ids=["metadata:title"],
            evidence=[AnalysisEvidence(id="metadata:title", kind="title", quote=key)],
        )

    base = "/api/video-catalog/v1/runs"
    start(catalog, "r_current")
    publish(
        catalog,
        "r_current",
        findings=[finding("shared", "low"), finding("removed", "low"), finding("same", "low")],
    )
    assert client.get(f"{base}/r_current/comparison").json()["current"] is None
    assert client.post(f"{base}/r_current/apply", json={"expected_version": 0}).status_code == 204
    start(catalog, "r_draft")
    same = finding("same", "low")
    same.input.quote = "Chỉ đổi trích dẫn hiển thị"
    publish(
        catalog,
        "r_draft",
        findings=[finding("shared", "high"), finding("added", "low"), same],
        status="partial" if partial else "draft",
    )
    response = client.get(f"{base}/r_draft/comparison")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["current"]["run"]["id"] == "r_current"
    assert body["draft"]["run"]["id"] == "r_draft"
    assert body["draft"]["models"] == ["fixture-ai"]
    assert body["draft"]["input_tokens"] == 0 and body["draft"]["output_tokens"] == 4
    assert body["draft"]["finished_at"] is not None
    assert body["unchanged"] == 1
    assert [
        (
            item["before"] and item["before"]["input"]["location"],
            item["after"] and item["after"]["input"]["location"],
        )
        for item in body["changes"]
    ] == [
        (None, "added"),
        *([] if partial else [("removed", None)]),
        ("shared", "shared"),
    ]
    assert body["changes"][-1]["before"]["input"]["severity"] == "low"
    assert body["changes"][-1]["after"]["input"]["severity"] == "high"
    assert client.get(f"{base}/r_current/comparison").status_code == 409
    response = client.post(f"{base}/r_draft/apply", json={"expected_version": 1})
    assert response.status_code == 204, response.text
    alert = client.get("/api/alerts/v1").json()
    assert any(item["finding"]["location"] == "removed" for item in alert["findings"]) is partial


def test_opens_draft_from_video_history(catalog, client):
    start(catalog, "r_draft")
    publish(catalog, "r_draft")
    history = client.get("/api/video-catalog/v1")
    assert history.status_code == 200
    (run,) = history.json()["runs"]
    path = f"/api/video-catalog/v1/runs/{run['id']}"
    opened = client.get(path)
    assert opened.status_code == 200, opened.text
    body = opened.json()
    assert body["run"]["status"] == "draft"
    assert body["analysis"]["run_id"] == body["evidence"]["run_id"] == run["id"]
    assert client.get(path.replace("/v1/", "/v2/")).status_code == 404
    start(catalog, "r_running")
    assert client.get("/api/video-catalog/v1/runs/r_running").status_code == 409
    (catalog.root / "videos/v1/runs/r_draft/evidence.json").write_text("{}", encoding="utf-8")
    assert client.get(path).status_code == 409


def test_apply_and_discard_drafts_from_history(catalog, client):
    for run_id in ("r_stale", "r_apply"):
        start(catalog, run_id)
        publish(catalog, run_id)
    base = "/api/video-catalog/v1/runs"
    apply = f"{base}/r_apply/apply"
    assert (
        client.post(apply.replace("/v1/", "/v2/"), json={"expected_version": 0}).status_code == 404
    )
    assert client.post(apply, json={"expected_version": -1}).status_code == 422
    assert client.post(apply, json={"expected_version": 1}).status_code == 409
    assert client.post(apply, json={"expected_version": 0}).status_code == 204
    assert client.post(f"{base}/r_stale/apply", json={"expected_version": 1}).status_code == 409
    assert client.post(f"{base}/r_apply/discard").status_code == 409
    assert client.post(f"{base}/r_stale/discard").status_code == 204
    detail = client.get("/api/video-catalog/v1").json()
    assert (detail["video"]["current_run_id"], detail["video"]["version"]) == ("r_apply", 1)
    assert {r["id"]: r["status"] for r in detail["runs"]} == {
        "r_apply": "applied",
        "r_stale": "discarded",
    }
    assert client.get(f"{base}/r_stale").json()["run"]["status"] == "discarded"
    client.cookies.clear()
    assert client.post(apply, json={"expected_version": 0}).status_code == 401
    assert client.post(f"{base}/r_stale/discard").status_code == 401


def test_run_media_stays_with_selected_run(catalog, client):
    for run_id in ("r_one", "r_two", "r_metadata"):
        start(catalog, run_id)
        publish(catalog, run_id, media=run_id != "r_metadata")
    base = "/api/video-catalog/v1/runs"
    one = f"{base}/r_one"
    assert client.get(one).json()["has_video"] is True
    assert client.get(f"{base}/r_metadata").json()["has_video"] is False
    assert client.get(f"{base}/r_metadata/media").status_code == 404
    partial = client.get(f"{one}/media", headers={"Range": "bytes=6-10"})
    assert partial.status_code == 206
    assert partial.headers["content-type"] == "video/mp4"
    assert partial.content == b"r_one"
    assert client.get(f"{base}/r_two/media").content == b"video r_two"
    frame = f"{one}/image?evidence_id=frame:frames/01.jpg"
    assert client.get(frame).content == b"image r_one"
    assert client.get(f"{one}/image?evidence_id=thumbnail:fixture").content == b"capture thumbnail"
    assert client.get(f"{one}/image?evidence_id=../analysis.json").status_code == 404
    assert client.get(f"{one}/media".replace("/v1/", "/v2/")).status_code == 404
    (catalog.root / "videos/v1/runs/r_one/frames/01.jpg").write_bytes(b"tampered!!!")
    assert client.get(frame).status_code == 409
    (catalog.root / "videos/v1/runs/r_one/proxy_720p.mp4").write_bytes(b"video r_two")
    assert client.get(f"{one}/media").status_code == 409
    client.cookies.clear()
    assert client.get(frame).status_code == 401
    assert client.get(f"{one}/media").status_code == 401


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


def test_saved_media_is_visible_when_ai_failed(catalog, client):
    from h4wk.evidence.writer import sha256_file

    start(catalog, "r_media")
    run_dir = catalog.root / "videos/v1/runs/r_media"
    run_dir.mkdir(parents=True)
    (run_dir / "transcripts").mkdir()
    evidence = RunEvidence(
        schema_version="h4wk.media-evidence/1",
        video_id="v1",
        capture="20250101T000000",
        run_id="r_media",
        items=[
            OcrEvidence(
                id="ocr:sample",
                frame="sample.jpg",
                start=1,
                text="Chữ mẫu",
                bbox=(0, 0, 1, 1),
                score=0.9,
            )
        ],
    )
    files = {
        "evidence.json": evidence.model_dump_json().encode(),
        "transcripts/stt.vi.json": (
            b'{"kind":"stt","lang":"vi","segments":[{"start":1,"end":2,"text":"sample"}]}'
        ),
        "sample.jpg": b"sample frame",
    }
    for name, content in files.items():
        (run_dir / name).write_bytes(content)
    (run_dir / ".media-files.json").write_text(
        json.dumps(
            {
                name: {"sha256": sha256_file(run_dir / name), "bytes": len(data)}
                for name, data in files.items()
            }
        ),
        encoding="utf-8",
    )
    catalog.finish_run("r_media", "failed", [])
    start(catalog, "r_newer_without_media")
    base = "/api/video-catalog/v1"
    assert client.get(f"{base}/runs/r_media").status_code == 409
    response = client.get(f"{base}/media-evidence")
    assert response.status_code == 200
    assert response.json()["evidence"]["run_id"] == "r_media"
    assert response.json()["speech_to_text"]["segments"][0]["text"] == "sample"
    assert response.json()["evidence"]["items"][0]["text"] == "Chữ mẫu"
    image = f"{base}/runs/r_media/image?evidence_id=ocr:sample"
    assert client.get(image).content == b"sample frame"
    (run_dir / "sample.jpg").write_bytes(b"corrupt")
    assert client.get(image).status_code == 409
