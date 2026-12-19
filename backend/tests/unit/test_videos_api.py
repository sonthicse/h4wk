import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from h4wk.analysis.models import Finding
from h4wk.collectors.models import Comment
from h4wk.core.db import finding_row, get_engine
from h4wk.core.types import VN_TZ
from h4wk.monitor.comments import CommentPage, MonitorComments

SAMPLE = Path(__file__).parents[1] / "fixtures" / "captures" / "h4wkDemo001"
CAP = "20261118T160000"
VID = "h4wkDemo001"


@pytest.fixture
def sample(client: TestClient, data_dir: Path) -> None:
    shutil.copytree(SAMPLE, data_dir / "videos" / VID)
    path = SAMPLE / "derived" / CAP / "analysis" / "r_20261118T160500" / "findings.json"
    with Session(get_engine()) as s:
        for raw in json.loads(path.read_text(encoding="utf-8")):
            f = Finding.model_validate(raw)
            s.add(finding_row(f))
        s.commit()


def test_list_and_detail(client: TestClient, sample) -> None:
    detail = client.get(f"/api/videos/{VID}").json()
    assert detail["video"]["id"] == VID
    cap = detail["captures"][0]
    assert cap["id"] == CAP and cap["level"] == "full"
    assert cap["collected_at"].endswith("+07:00")
    assert cap["has_media"] and cap["has_timeline"]


def test_timeline_transcripts_comments(client: TestClient, sample) -> None:
    timeline = client.get(f"/api/videos/{VID}/timeline").json()
    assert timeline["video_id"] == VID and timeline["segments"]
    tracks = client.get(f"/api/videos/{VID}/transcripts").json()
    assert any(track["kind"] in {"auto", "uploaded"} and track["segments"] for track in tracks)
    assert isinstance(client.get(f"/api/videos/{VID}/comments").json(), list)


def test_comments_overlay_monitor_without_changing_capture(client: TestClient, sample) -> None:
    url = f"/api/videos/{VID}/comments"
    snapshot = client.get(url, params={"capture": CAP}).json()
    assert snapshot
    store = MonitorComments(get_engine())
    now = datetime(2026, 12, 17, tzinfo=VN_TZ)
    original = Comment.model_validate(snapshot[0])
    edited = original.model_copy(update={"text": "Bản đã sửa", "like_count": 9})
    reply = Comment(id="monitor-reply", text="Trả lời mới", parent_id=edited.id)
    gone = Comment.model_validate(snapshot[1])
    store.ingest(CommentPage(VID, "fixture", "all", True, [edited, reply, gone]), now)
    store.ingest(
        CommentPage(VID, "fixture", "all", True, [edited, reply]), now + timedelta(seconds=1)
    )
    current = {item["id"]: item for item in client.get(url).json()}
    assert current == {
        **{item["id"]: item for item in snapshot if item["id"] != gone.id},
        edited.id: edited.model_dump(mode="json"),
        reply.id: reply.model_dump(mode="json"),
    }
    assert client.get(url, params={"capture": CAP}).json() == snapshot


def test_media_supports_range_and_frames(client: TestClient, sample) -> None:
    r = client.get(f"/api/videos/{VID}/media", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100
    frame = sorted((SAMPLE / "derived" / CAP / "frames").glob("*.jpg"))[0].name
    r = client.get(f"/api/videos/{VID}/frames/{frame}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"


def test_not_found_and_traversal(client: TestClient, sample) -> None:
    assert client.get("/api/videos/khongco").status_code == 404
    assert client.get(f"/api/videos/{VID}/timeline?capture=20990101T000000").status_code == 404
    assert client.get(f"/api/videos/{VID}/frames/..%2Fanalysis").status_code == 404
    assert client.get("/api/videos/..%2F..%2Findex.db").status_code == 404


def test_capture_manifest_and_download(client: TestClient, sample) -> None:
    detail = client.get(f"/api/videos/{VID}/captures/{CAP}").json()
    assert detail["manifest"]["level"] == "full"
    first = detail["files"][0]
    r = client.get(f"/api/videos/{VID}/captures/{CAP}/files/{first['path']}")
    assert r.status_code == 200 and len(r.content) == first["bytes"]
    assert client.get(f"/api/videos/{VID}/captures/{CAP}/files/../../index.db").status_code == 404


def test_capture_coverage_distinguishes_empty_partial_and_no_source(client, sample, data_dir):
    path = data_dir / "videos" / VID / "captures" / CAP
    normalized = path / "normalized.json"
    normalized.chmod(0o644)
    saved = json.loads(normalized.read_bytes())
    normalized.write_text(json.dumps({**saved, "comments": [], "media": []}), encoding="utf-8")
    manifest = path / "manifest.json"
    manifest.chmod(0o644)
    saved = json.loads(manifest.read_bytes())
    endpoint = f"/api/videos/{VID}/captures/{CAP}"
    for complete, expected in [(True, "empty"), (False, "partial"), (None, "unknown")]:
        saved["sources"] = [
            {
                "provider": "fixture",
                "what": "video.comments",
                "status": "ok",
                "comments_complete": complete,
            },
            {"provider": None, "what": "video.media", "status": "no_source"},
        ]
        manifest.write_text(json.dumps(saved), encoding="utf-8")
        coverage = {c["what"]: c["status"] for c in client.get(endpoint).json()["coverage"]}
        assert coverage["video.comments"] == expected
        assert coverage["video.media"] == "unavailable"


def test_verify_reports_changed_byte(client: TestClient, sample, data_dir: Path) -> None:
    url = f"/api/videos/{VID}/captures/{CAP}/verify"
    r = client.post(url).json()
    assert r["ok"] and {f["status"] for f in r["files"]} == {"OK"}
    cap_dir = data_dir / "videos" / VID / "captures" / CAP
    target = cap_dir / "normalized.json"
    target.chmod(0o644)
    data = bytearray(target.read_bytes())
    data[10] ^= 1
    target.write_bytes(bytes(data))
    r = client.post(url).json()
    bad = [f for f in r["files"] if f["status"] != "OK"]
    assert not r["ok"] and [f["path"] for f in bad] == ["normalized.json"]
    assert bad[0]["status"] == "FAIL" and bad[0]["actual_sha256"] != bad[0]["expected_sha256"]
    log = (data_dir / "log" / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(log[-1])["action"] == "capture.verify"


def test_falls_back_to_latest_capture_with_data(client: TestClient, sample, data_dir: Path) -> None:
    d = data_dir / "videos" / VID / "captures"
    newer = d / "20261119T090000"
    shutil.copytree(d / CAP, newer)
    newer.chmod(0o755)
    (newer / "normalized.json").chmod(0o644)
    raw = json.loads((newer / "normalized.json").read_text(encoding="utf-8"))
    raw.update(media=[], transcripts=[], comments=[])
    raw["provenance"].pop("comments", None)
    (newer / "normalized.json").write_text(json.dumps(raw), encoding="utf-8")
    caps = client.get(f"/api/videos/{VID}").json()["captures"]
    assert [c["has_media"] for c in caps] == [True, False]
    assert client.get(f"/api/videos/{VID}/media").status_code == 200
    assert client.get(f"/api/videos/{VID}/timeline").json()["capture"] == CAP
    assert client.get(f"/api/videos/{VID}/transcripts").json()
    assert client.get(f"/api/videos/{VID}/media?capture=20261119T090000").status_code == 404
