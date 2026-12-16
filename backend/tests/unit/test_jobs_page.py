from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from h4wk.core.db import JobRow, get_engine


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


def test_jobs_page_requires_auth(anon_client: TestClient) -> None:
    assert anon_client.get("/api/jobs/page").status_code == 401


@pytest.mark.parametrize("query", ["scope=other", "offset=-1", "offset=x", "limit=0", "limit=101"])
def test_jobs_page_rejects_bad_query(client: TestClient, query: str) -> None:
    assert client.get(f"/api/jobs/page?{query}").status_code == 422
