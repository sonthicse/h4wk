import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from h4wk.core.db import get_engine
from h4wk.evidence.catalog import RunCatalog

SAMPLE = Path(__file__).parents[1] / "fixtures" / "captures" / "h4wkDemo001"
VID = "h4wkDemo001"
CAP = "20261118T160000"


@pytest.fixture
def catalog(client: TestClient, data_dir: Path) -> RunCatalog:
    shutil.copytree(SAMPLE, data_dir / "videos" / VID)
    catalog = RunCatalog(get_engine(), data_dir)
    catalog.register_capture(data_dir / "videos" / VID / "captures" / CAP)
    with get_engine().begin() as conn:
        conn.execute(text("INSERT INTO entity_snapshots (fingerprint, data) VALUES ('fp', '{}')"))
        conn.execute(
            text(
                "INSERT INTO catalog_runs (id, video_id, capture, entity_fingerprint, model, "
                "question, config, comments, alert_version, base_version, status, files) "
                "VALUES ('r1', :video, :capture, 'fp', 'model', 'question', '{}', '[]', "
                "0, 0, 'draft', 'secret')"
            ),
            {"video": VID, "capture": CAP},
        )
    return catalog


def test_catalog(client: TestClient, catalog: RunCatalog) -> None:
    response = client.get("/api/video-catalog")
    assert response.status_code == 200
    video = response.json()["items"][0]
    assert set(video) == {"id", "title", "channel_id", "published_at", "current_run_id", "version"}
    assert video["id"] == VID and video["current_run_id"] is None
    assert client.get("/api/video-catalog", params={"channel_id": "missing"}).json() == {
        "items": []
    }
    if video["channel_id"]:
        assert client.get("/api/video-catalog", params={"channel_id": video["channel_id"]}).json()[
            "items"
        ] == [video]
    detail = client.get(f"/api/video-catalog/{VID}").json()
    assert detail == {
        "video": video,
        "captures": [{"capture": CAP}],
        "runs": [
            {
                "id": "r1",
                "capture": CAP,
                "status": "draft",
                "base_version": 0,
                "model": "model",
                "question": "question",
            }
        ],
    }
    detail = client.get(f"/api/video-catalog/{VID}", params={"capture_offset": 1}).json()
    assert detail["captures"] == [] and len(detail["runs"]) == 1
    detail = client.get(f"/api/video-catalog/{VID}", params={"run_offset": 1}).json()
    assert len(detail["captures"]) == 1 and detail["runs"] == []
    assert client.get("/api/video-catalog/missing").status_code == 404
    assert client.get("/api/video-catalog", params={"offset": 2**63 - 1}).json() == {"items": []}
    assert (
        client.get(f"/api/video-catalog/{VID}", params={"run_offset": 2**63 - 1}).json()["runs"]
        == []
    )


def test_auth_and_pagination(anon_client: TestClient, client: TestClient) -> None:
    # client đăng nhập cùng instance; xóa cookie để kiểm tra auth.
    client.cookies.clear()
    assert anon_client.get("/api/video-catalog").status_code == 401
    assert anon_client.get("/api/video-catalog/v").status_code == 401


def test_invalid_pagination(client: TestClient) -> None:
    for path, params in [
        ("/api/video-catalog", {"offset": -1}),
        ("/api/video-catalog", {"offset": 2**63}),
        ("/api/video-catalog", {"limit": 101}),
        ("/api/video-catalog/v", {"capture_offset": 2**63}),
        ("/api/video-catalog/v", {"run_offset": -1}),
        ("/api/video-catalog/v", {"limit": 0}),
    ]:
        assert client.get(path, params=params).status_code == 422
