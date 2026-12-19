from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from h4wk.core.db import JobRow, get_engine
from h4wk.jobs.journal import append_event


def test_jobs_page_filters_and_paginates(client: TestClient) -> None:
    now = datetime(2025, 1, 1, tzinfo=UTC)
    with Session(get_engine()) as session:
        for job_id, job_status, created in [
            ("a", "queued", now),
            ("b", "running", now),
            ("c", "done", now + timedelta(seconds=1)),
            ("d", "failed", now + timedelta(seconds=2)),
            ("e", "future", now + timedelta(seconds=3)),
            ("f", "waiting", now + timedelta(seconds=4)),
        ]:
            session.add(
                JobRow(
                    id=job_id,
                    target="url",
                    video_id="video",
                    level="full",
                    trigger="manual",
                    status=job_status,
                    created_at=created,
                    updated_at=created,
                )
            )
        session.commit()

    def page(**params):
        response = client.get("/api/jobs/page", params=params)
        assert response.status_code == 200
        body = response.json()
        return [item["id"] for item in body["items"]], body["total"]

    assert page() == (["f", "e", "d", "c", "b", "a"], 6)
    assert page(scope="active") == (["f", "b", "a"], 3)
    assert page(scope="history") == (["e", "d", "c"], 3)
    assert page(scope="all", offset=1, limit=2) == (["e", "d"], 6)
    assert page(scope="active", offset=3) == ([], 3)
    assert page(offset=2**63) == ([], 6)
    assert len(client.get("/api/jobs").json()) == 6
    assert client.get("/api/jobs/page").json()["items"][0].get("video_title") is None
    with get_engine().begin() as conn:
        conn.execute(text("CREATE TABLE catalog_videos (id TEXT PRIMARY KEY, title TEXT NOT NULL)"))
        conn.execute(text("INSERT INTO catalog_videos VALUES ('video', 'Saved video title')"))
    items = client.get("/api/jobs/page?limit=2").json()["items"]
    assert [item["video_title"] for item in items] == ["Saved video title"] * 2


def test_job_events_filters_and_paginates(client: TestClient) -> None:
    engine = get_engine()
    now = datetime(2025, 1, 1, tzinfo=UTC)
    with Session(engine) as session:
        for id_ in ("a", "b"):
            session.add(
                JobRow(
                    id=id_,
                    target="url",
                    video_id="v",
                    level="full",
                    trigger="manual",
                    created_at=now,
                    updated_at=now,
                )
            )
        session.commit()
    first = append_event(engine, "a", "collect", "started", at=now)
    retry = append_event(engine, "a", "collect", "retry", provider="ytdlp", error_code="timeout")
    last = append_event(engine, "a", "collect", "completed")
    append_event(engine, "b", "collect", "failed", error_code="unknown")
    path = "/api/jobs/a/events"
    page = client.get(path, params={"limit": 2}).json()
    assert [e["id"] for e in page["items"]] == [last, retry]
    assert page["next_before_id"] == retry
    old = client.get(path, params={"before_id": retry}).json()
    assert [e["id"] for e in old["items"]] == [first] and old["next_before_id"] is None
    assert [e["id"] for e in client.get(path, params={"view": "tasks"}).json()["items"]] == [
        last,
        first,
    ]
    assert [e["id"] for e in client.get(path, params={"view": "errors"}).json()["items"]] == [retry]
    for query in ("view=wrong", "before_id=0", "limit=101"):
        assert client.get(f"{path}?{query}").status_code == 422
    assert client.get("/api/jobs/missing/events").status_code == 404


def test_jobs_page_requires_auth(anon_client: TestClient) -> None:
    assert anon_client.get("/api/jobs/page").status_code == 401
    assert anon_client.get("/api/jobs/a/events").status_code == 401


@pytest.mark.parametrize("query", ["scope=other", "offset=-1", "offset=x", "limit=0", "limit=101"])
def test_jobs_page_rejects_bad_query(client: TestClient, query: str) -> None:
    assert client.get(f"/api/jobs/page?{query}").status_code == 422
