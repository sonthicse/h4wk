from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
from sqlalchemy import create_engine, event
from sqlmodel import Session, SQLModel

from h4wk.core.db import JobRow
from h4wk.core.types import VN_TZ
from h4wk.jobs.journal import append_event, list_events


def _job(job_id: str) -> JobRow:
    now = datetime(2026, 5, 1, 10, tzinfo=VN_TZ)
    return JobRow(
        id=job_id,
        target="video",
        video_id="video-id",
        level="full",
        trigger="manual",
        created_at=now,
        updated_at=now,
    )


def test_journal_orders_paginates_per_job_and_survives_restart(tmp_path):
    db = tmp_path / "journal.db"
    engine = create_engine(f"sqlite:///{db}")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all([_job("job-a"), _job("job-b")])
        session.commit()
    first = datetime(2026, 5, 1, 10, tzinfo=VN_TZ)
    a1 = append_event(engine, "job-a", "collect", "started", at=first)
    append_event(engine, "job-b", "media", "started", at=first)
    a2 = append_event(engine, "job-a", "collect", "retry", error_code="timeout", at=first)
    a3 = append_event(engine, "job-a", "collect", "completed", at=first)
    assert a1 < a2 < a3
    assert [event["id"] for event in list_events(engine, "job-a", limit=2)] == [a3, a2]
    assert [event["id"] for event in list_events(engine, "job-a", limit=2, before_id=a2)] == [a1]
    assert list_events(engine, "job-b")[0]["job_id"] == "job-b"
    assert list_events(engine, "job-a", limit=4)[1]["state"] == "retry"
    assert list_events(engine, "job-a", limit=4)[1]["error_code"] == "timeout"
    assert list_events(engine, "job-a", limit=4)[1]["at"].endswith("+07:00")
    assert append_event(engine, "job-a", "collect", "retry", error_code="timeout", at=first) > a3
    assert len(list_events(engine, "job-a", limit=10)) == 4
    engine.dispose()

    reopened = create_engine(f"sqlite:///{db}")
    assert [e["id"] for e in list_events(reopened, "job-a", limit=10)] == [5, 4, 3, 1]
    assert len(list_events(reopened, "job-a", limit=10)) == 4


def test_concurrent_appends_receive_unique_stable_ids(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'concurrent.db'}")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(_job("job-a"))
        session.commit()

    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(lambda _: append_event(engine, "job-a", "collect", "retry"), range(24)))
    assert len(ids) == len(set(ids)) == 24
    assert [event["id"] for event in list_events(engine, "job-a", limit=24)] == sorted(
        ids, reverse=True
    )


def test_journal_rejects_untrusted_event_fields(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'journal.db'}")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(_job("job-a"))
        session.commit()
    with pytest.raises(ValueError):
        append_event(
            engine, "job-a", "collect", "started", provider="https://secret.invalid/?key=abc"
        )
    with pytest.raises(ValueError):
        append_event(engine, "job-a", "collect", "started", error_code="/tmp/private")
    with pytest.raises(ValueError):
        append_event(engine, "job-a", "collect", "started", at=datetime(2026, 5, 1))
    with pytest.raises(ValueError):
        list_events(engine, "job-a", before_id=2**63)
    with pytest.raises(ValueError):
        append_event(engine, "job-a", "unknown", "started")
    with pytest.raises(ValueError):
        append_event(engine, "missing-job", "collect", "started")
