import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from h4wk.alerts.service import FindingInput, apply, decide, mark
from h4wk.analysis.models import Finding
from h4wk.core.db import finding_row, get_engine
from h4wk.jobs import pipeline

SAMPLE = Path(__file__).parents[1] / "fixtures" / "captures" / "h4wkDemo001"
RUN = "r_20261118T160500"


@pytest.fixture
def sample(client: TestClient, data_dir: Path) -> list[Finding]:
    shutil.copytree(SAMPLE, data_dir / "videos" / "h4wkDemo001")
    path = SAMPLE / "derived" / "20261118T160000" / "analysis" / RUN / "findings.json"
    findings = [Finding.model_validate(f) for f in json.loads(path.read_text(encoding="utf-8"))]
    with Session(get_engine()) as s:
        for f in findings:
            s.add(finding_row(f))
        s.commit()
    return findings


def test_alert_dashboard_auth(anon_client: TestClient) -> None:
    assert anon_client.get("/api/dashboard/alerts").status_code == 401


def test_alert_dashboard(client: TestClient) -> None:
    path = "/api/dashboard/alerts"
    assert client.get(path).json() == {
        "pending": 0,
        "by_status": {"pending": 0, "confirmed": 0, "false_positive": 0, "needs_evidence": 0},
        "by_severity": {"low": 0, "medium": 0, "high": 0, "critical": 0},
    }

    def finding(source: str, severity: str) -> FindingInput:
        return FindingInput(
            source_kind="comment",
            source_id=source,
            location="body",
            content="text",
            entity=None,
            category="hate",
            severity=severity,
        )

    apply("multiple", [finding("a", "low"), finding("b", "critical")], 0, True)
    apply("reviewed", [finding("c", "high")], 0, True)
    decide("reviewed", "confirmed", "user:test", "", 1)
    fp = finding("d", "critical")
    apply("fp", [fp], 0, True)
    mark("fp", fp.key, True, 1)
    apply("withdrawn", [finding("e", "critical")], 0, True)
    apply("withdrawn", [], 1, True)
    assert client.get(path).json() == {
        "pending": 2,
        "by_status": {"pending": 2, "confirmed": 1, "false_positive": 0, "needs_evidence": 0},
        "by_severity": {"low": 0, "medium": 0, "high": 1, "critical": 1},
    }


def test_dashboard_counts_match_index(client: TestClient, sample) -> None:
    catalog = pipeline.RunCatalog(get_engine(), pipeline.data_dir())
    catalog.register_capture(pipeline.data_dir() / "videos/h4wkDemo001/captures/20261118T160000")
    d = client.get("/api/dashboard").json()
    assert d["video_count"] == 1 and d["capture_count"] == 1 and d["channel_count"] == 0
    assert len(d["activity"]) == 14
    assert d["video_status"] == {
        "with_alert": 0,
        "no_findings": 0,
        "incomplete": 0,
        "not_analyzed": 1,
    }
    assert d["running_jobs"] == 0
    assert d["featured_video"]["id"] == "h4wkDemo001"
    assert d["featured_video"]["title"] != "h4wkDemo001"
    assert d["featured_video"]["preview_url"].startswith("/api/videos/h4wkDemo001/")
    assert d["featured_video"]["media_height"] == 360
    media = client.get(d["featured_video"]["media_url"], headers={"Range": "bytes=0-15"})
    assert media.status_code == 206 and len(media.content) == 16
    assert d["coverage"] == {"timeline": 0, "speech_to_text": 0, "ocr": 0}


def test_featured_prefers_saved_video_over_newer_metadata(client: TestClient, sample, data_dir):
    from datetime import datetime

    from h4wk.collectors.models import Normalized, Video
    from h4wk.core.types import VN_TZ
    from h4wk.evidence.models import Trigger
    from h4wk.evidence.writer import CaptureWriter

    catalog = pipeline.RunCatalog(get_engine(), data_dir)
    catalog.register_capture(data_dir / "videos/h4wkDemo001/captures/20261118T160000")
    for video_id in ("h4wkDemo001", "newest"):
        path = CaptureWriter(
            data_dir / "videos" / video_id / "captures",
            source_url="https://example.org",
            collector="system:test",
            trigger=Trigger(type="manual"),
            level="full",
            now=datetime(2026, 11, 19, tzinfo=VN_TZ),
        ).finalize(
            Normalized(
                schema="h4wk.normalized/1",
                video=Video(id=video_id, channel_id="channel", title=video_id),
            ),
            [],
        )
        catalog.register_capture(path)
    featured = client.get("/api/dashboard").json()["featured_video"]
    assert featured["id"] == "h4wkDemo001"
    assert "capture=20261118T160000" in featured["media_url"]


def test_dashboard_counts_finished_collect_analysis(client: TestClient) -> None:
    job = pipeline.create_job("fixture", "vid", "full", False, "user:test")
    pipeline._update(job.id, status="done", step="analyze", run_id="r_fixture")
    current_day = client.get("/api/dashboard").json()["activity"][-1]
    assert current_day["analyzed"] == 1


def test_empty_dashboard(client: TestClient) -> None:
    d = client.get("/api/dashboard").json()
    assert (d["channel_count"], d["video_count"], d["capture_count"]) == (0, 0, 0)
    assert all(day["captures"] == day["analyzed"] == 0 for day in d["activity"])
    assert not {"youtube_quota", "supadata_credits", "jev_usage"}.intersection(d)


def test_legacy_event_feed_is_retired(client: TestClient) -> None:
    assert client.get("/api/events").status_code == 404
