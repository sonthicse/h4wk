# ruff: noqa: F811

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
from fastapi.testclient import TestClient
from pipeline_fixtures import VIDEO, SampleCollector, _immediate, fake_source  # noqa: F401
from sqlmodel import Session

from h4wk.collectors.models import Cap
from h4wk.core.db import JobRow, get_engine
from h4wk.jobs import pipeline, recovery
from h4wk.media import ocr

pytestmark = pytest.mark.usefixtures("fake_source")


def _job(job_id: str) -> JobRow:
    with Session(get_engine()) as s:
        row = s.get(JobRow, job_id)
        assert row is not None
        return row


def _only_job() -> JobRow:
    with Session(get_engine()) as s:
        from sqlmodel import select

        rows = s.exec(select(JobRow)).all()
    assert len(rows) == 1
    return rows[0]


def _captures(data_dir: Path) -> list[str]:
    return sorted(p.name for p in (data_dir / "videos" / "h4wkDemo001" / "captures").iterdir())


def _post(client: TestClient) -> None:
    r = client.post("/api/collect", json={"url": VIDEO, "level": "text"})
    assert r.status_code == 202, r.text


def test_stopped_between_collect_and_media(
    client: TestClient, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fetched: list[Cap] = []
    original = SampleCollector.fetch

    def counting(self, cap, target, workdir):  # noqa: ANN001, ANN202
        fetched.append(cap)
        return original(self, cap, target, workdir)

    monkeypatch.setattr(SampleCollector, "fetch", counting)
    with monkeypatch.context() as m:
        m.setattr(pipeline, "media", lambda job_id: None)
        _post(client)
    job = _only_job()
    assert (job.status, job.step) == ("queued", "media") and job.capture
    assert recovery.next_task(job) == "media"
    calls, captures = len(fetched), _captures(data_dir)

    assert recovery.recover("default") == []
    assert recovery.recover("gpu") == [job.id]
    done = _job(job.id)
    assert done.status == "done", done.error
    assert len(fetched) == calls and _captures(data_dir) == captures


def test_stopped_inside_media(
    client: TestClient, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(ocr, "process_ocr", boom)
        _post(client)
    job = _only_job()
    assert (job.status, job.step) == ("running", "ocr")
    captures = _captures(data_dir)
    assert recovery.recover("default") == []
    assert recovery.recover("gpu") == [job.id]
    assert _job(job.id).status == "done"
    assert _captures(data_dir) == captures and len(captures) == 1


def test_stopped_after_media_resumes_at_analyze(client: TestClient) -> None:
    _post(client)
    job = _only_job()
    with Session(get_engine()) as s:
        row = s.get(JobRow, job.id)
        assert row is not None
        row.status, row.step, row.progress = "running", "match", 70
        s.add(row)
        s.commit()
        assert recovery.next_task(row) == "analyze"
    assert recovery.recover("gpu") == []
    assert recovery.recover("default") == [job.id]
    assert _job(job.id).status == "done"


def test_recover_does_not_enqueue_twice_and_audits(
    client: TestClient, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipeline, "collect", lambda job_id: None)
    job = pipeline.create_job(VIDEO, "h4wkDemo001", "text", False, "user:thi")
    pipeline._update(job.id, status="running", step="collect")
    assert recovery.recover("default") == [job.id]
    lines = (data_dir / "log" / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    rec = [json.loads(x) for x in lines if '"job.recover"' in x]
    assert len(rec) == 1 and rec[0]["target"] == job.id
    assert rec[0]["actor"] == "system:recovery"


def test_recover_does_not_duplicate_pending_huey_task(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from huey import SqliteHuey

    gpu = SqliteHuey("t46-gpu", filename=str(tmp_path / "q.db"))
    media_task = gpu.task()(lambda job_id: None)
    monkeypatch.setattr(pipeline, "media", media_task)
    job = pipeline.create_job(VIDEO, "h4wkDemo001", "text", False, "user:thi")
    pipeline._update(job.id, status="queued", capture="20261118T160000", progress=40)
    media_task(job.id)
    assert gpu.pending_count() == 1
    assert recovery.recover("gpu") == [job.id]
    assert gpu.pending_count() == 2


def test_duplicate_playlist_delivery_and_live_recovery(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered, release = Event(), Event()
    calls = []
    job = pipeline.create_job(VIDEO, "h4wkDemo001", "text", True, "user:test", collection_id="c1")

    def recent(_job):
        calls.append(1)
        entered.set()
        assert release.wait(5)
        return "20261118T160000"

    pipeline._update(job.id, force=False)
    monkeypatch.setattr(pipeline, "_recent_capture", recent)
    monkeypatch.setattr(pipeline, "media", lambda _: None)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(pipeline.collect.call_local, job.id)
        try:
            assert entered.wait(5)
            duplicate = pool.submit(pipeline.collect.call_local, job.id)
            duplicate.result(timeout=3)
            assert recovery.recover("default") == []
        finally:
            release.set()
        first.result(timeout=5)
    pipeline.collect.call_local(job.id)
    assert calls == [1]
    assert (_job(job.id).status, _job(job.id).step) == ("queued", "media")


@pytest.mark.parametrize("status", ["done", "failed"])
def test_terminal_jobs_ignore_all_deliveries(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    job = pipeline.create_job(VIDEO, "h4wkDemo001", "text", True, "user:test")
    pipeline._update(job.id, status=status, step="analyze")
    monkeypatch.setattr(pipeline, "analyze_capture", lambda *a, **kw: pytest.fail("analyzed"))
    pipeline.collect.call_local(job.id)
    pipeline.media.call_local(job.id)
    pipeline.analyze.call_local(job.id)
    assert (_job(job.id).status, _job(job.id).step) == (status, "analyze")


def test_reanalyze_recovery_preserves_operation_and_ignores_wrong_delivery(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    pending = []
    reanalyze = pipeline.reanalyze
    monkeypatch.setattr(pipeline, "reanalyze", pending.append)
    job = pipeline.create_reanalyze_job("h4wkDemo001", "20261118T160000", "text", "user:test")
    assert pending == [job.id]
    row = _job(job.id)
    assert (row.operation, row.step, row.capture) == ("reanalyze", "analyze", "20261118T160000")
    pipeline.analyze.call_local(job.id)
    assert _job(job.id).status == "queued"
    pipeline._update(job.id, status="running")
    pending.clear()
    assert recovery.recover("default") == [job.id]
    assert pending == [job.id]
    calls = []
    monkeypatch.setattr(
        pipeline,
        "analyze_capture",
        lambda *a, **kw: calls.append(kw["reject_quota"]) or ("r1", [], None),
    )
    reanalyze.call_local(job.id)
    reanalyze.call_local(job.id)
    assert calls == [True]
    assert _job(job.id).status == "done"


def test_legacy_job_schema_keeps_existing_rows(tmp_path: Path) -> None:
    path = tmp_path / "index.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, target TEXT)")
        conn.execute("INSERT INTO jobs (id, target) VALUES ('j_old', 'original')")
    engine = get_engine(tmp_path)
    with engine.connect() as conn:
        row = conn.exec_driver_sql("SELECT id, target, operation FROM jobs").one()
    assert tuple(row) == ("j_old", "original", None)


def test_unknown_operation_is_skipped_without_blocking_new_jobs(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    old = pipeline.create_job(VIDEO, "h4wkDemo001", "text", False, "user:test")
    pipeline._update(old.id, operation=None)
    new = pipeline.create_job(VIDEO, "h4wkDemo001", "text", False, "user:test")
    pending = []
    monkeypatch.setattr(pipeline, "collect", pending.append)
    assert recovery.recover("default") == [new.id]
    assert pending == [new.id]
    assert _job(old.id).operation is None and _job(old.id).status == "queued"
    assert "Skipping unfinished job with unknown operation" in caplog.text


def test_unknown_watchlist_job_does_not_block_lane(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from h4wk.jobs import lanes

    trigger = "system:watchlist:test"
    old = pipeline.create_job(VIDEO, "h4wkDemo001", "text", False, trigger)
    pipeline._update(old.id, operation=None)
    new = pipeline.create_job(VIDEO, "h4wkDemo001", "text", False, trigger)
    pipeline._update(new.id, status="waiting")
    pending = []
    monkeypatch.setattr(lanes, "threads_per_channel", lambda: 1)
    monkeypatch.setattr(pipeline, "start", pending.append)
    assert lanes.fill(trigger) == [new.id]
    assert pending == [new.id]


def test_startup_hook_recovers_once_per_process(monkeypatch: pytest.MonkeyPatch) -> None:
    from h4wk.jobs import queue

    calls: list[str] = []
    monkeypatch.setattr(recovery, "recover", lambda q: calls.append(q) or [])
    monkeypatch.setattr(queue, "_recovered", set())
    queue._recover("gpu")
    queue._recover("gpu")
    queue._recover("default")
    assert calls == ["gpu", "default"]
