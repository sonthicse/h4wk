from datetime import datetime, timedelta

from sqlalchemy import select, text

from h4wk.collectors.models import Channel, Comment, Normalized, Video
from h4wk.core.db import JobRow, get_engine
from h4wk.core.types import VN_TZ
from h4wk.evidence.catalog import RunCatalog
from h4wk.evidence.models import Trigger
from h4wk.evidence.writer import CaptureWriter
from h4wk.monitor.comments import CommentPage, MonitorComments
from h4wk.monitor.schedule import KINDS, MonitorSchedule
from h4wk.monitor.sync import register_channel


def test_periodic_monitor_recovers_claim_and_dispatches_once(data_dir, monkeypatch):
    from h4wk.monitor import tasks

    now = datetime(2026, 12, 17, tzinfo=VN_TZ)
    engine = get_engine()
    channel = "UC" + "a" * 22
    assert register_channel(engine, channel, dict.fromkeys(KINDS, 60), 1, now)
    assert MonitorSchedule(engine).claim(now) is not None
    recent = Video(id="h4wkDemo001", channel_id=channel, title="Recent", published_at=now)
    old = Video(
        id="h4wkDemo002", channel_id=channel, title="Old", published_at=now - timedelta(days=7)
    )
    catalog = RunCatalog(engine, data_dir)
    for video in (recent, old):
        capture = CaptureWriter(
            data_dir / "videos" / video.id / "captures",
            source_url="https://example.org",
            collector="system:test",
            trigger=Trigger(type="manual"),
            level="metadata",
            now=now,
        ).finalize(Normalized(schema="h4wk.normalized/1", video=video), [])
        catalog.register_capture(capture)
    calls = []

    class Sources:
        def __init__(self, _orchestrator, collection_id):
            calls.append(collection_id.rsplit(":", 2)[1])

        def list_videos(self, _channel):
            return [recent.id, recent.id, old.id]

        def metadata(self, video_id):
            raise AssertionError(f"Fixture có sẵn ngày đăng cho {video_id}")

        def comments(self, video_id):
            assert video_id == recent.id
            return [CommentPage(video_id, "fixture", "all", True, [Comment(id="c1", text="Mẫu")])]

        def channel_statistics(self, channel_id):
            return Channel(id=channel_id, title="Channel", subscriber_count=0), "fixture"

        def video_statistics(self, video_id):
            assert video_id == recent.id
            return recent.model_copy(update={"view_count": 8}), "fixture"

    dispatched = []

    def dispatch(job_id):
        with engine.connect() as conn:
            assert conn.execute(select(JobRow.id).where(JobRow.id == job_id)).scalar_one() == job_id
        dispatched.append(job_id)

    monkeypatch.setattr(tasks, "_now", lambda: now)
    monkeypatch.setattr(tasks, "MonitorSources", Sources)
    monkeypatch.setattr(tasks.Orchestrator, "from_config", lambda **_: object())
    monkeypatch.setattr(tasks.pipeline, "start", dispatch)
    assert any(task.name == "sync_monitor" for task in tasks.huey.read_periodic(now))
    with tasks.pipeline.job_lock("monitor-periodic") as acquired:
        assert acquired
        tasks.sync_monitor.call_local()
        assert not calls
    tasks.sync_monitor.call_local()
    tasks.sync_monitor.call_local()
    assert calls == list(KINDS)
    assert len(dispatched) == 1
    with engine.connect() as conn:
        job = conn.execute(select(JobRow.video_id, JobRow.operation, JobRow.status)).one()
        assert tuple(job) == (recent.id, "collect", "queued")
        assert conn.execute(text("SELECT count(*) FROM monitor_known_videos")).scalar_one() == 2
        assert (
            conn.execute(text("SELECT comment_id FROM monitor_comment_queue")).scalar_one() == "c1"
        )
        assert sorted(conn.execute(text("SELECT value FROM monitor_statistics")).scalars()) == [
            0,
            8,
        ]
        assert (
            conn.execute(
                text("SELECT count(*) FROM monitor_schedules WHERE claim_token IS NOT NULL")
            ).scalar_one()
            == 0
        )


def test_periodic_comment_ai_recovers_and_retries_without_losing_findings(data_dir, monkeypatch):
    from h4wk.alerts import service
    from h4wk.analysis import providers
    from h4wk.core import ai_settings
    from h4wk.monitor import tasks

    now = datetime(2026, 12, 17, tzinfo=VN_TZ)
    store = MonitorComments(get_engine())
    video = "h4wkDemo001"
    parent = Comment(id="p", text="Bình luận cha")
    reply = Comment(id="r", text="Bản đầu", parent_id=parent.id)
    store.ingest(CommentPage(video, "fixture", "all", False, [parent, reply]), now)
    with store.engine.begin() as conn:
        conn.execute(text("UPDATE monitor_comment_queue SET claim_token='interrupted'"))
    monkeypatch.setattr(ai_settings, "providers", lambda: [providers.Provider("onejev", "test")])
    seen = []

    def fake(_providers, state, questions, **kwargs):
        comment = state["evidence"][0]
        if "suspect_0" in questions:
            seen.append(comment["id"])
        if comment["id"] == "comment:r":
            assert state["evidence"][1]["text"] == parent.text
        if comment["text"] == "Bản sửa" and seen.count("comment:r") == 2:
            raise providers.ProviderFailure([])
        answers = {
            name: {"choice": "high"}
            if spec["type"] == "choice"
            else {"noul": int(comment["text"] == "Bản đầu" and name in {"suspect_0", "pair_0"})}
            for name, spec in questions.items()
        }
        return providers.Result({"answers": answers}, "onejev", "test", [])

    monkeypatch.setattr(providers, "ask", fake)
    assert any(task.name == "analyze_comments" for task in tasks.huey.read_periodic(now))
    tasks.analyze_comments.call_local()
    assert seen == ["comment:p", "comment:r"]
    before = service.detail(video)
    assert [(f.finding.source_id, f.finding.quote) for f in before.findings] == [
        (reply.id, reply.text)
    ]
    stored = before.findings[0]
    assert stored.finding.model_copy(update={"quote": None}).key == stored.key
    edited = reply.model_copy(update={"text": "Bản sửa"})
    store.ingest(CommentPage(video, "fixture", "all", False, [edited]), now + timedelta(seconds=1))
    tasks.analyze_comments.call_local()
    assert service.detail(video) == before
    tasks.analyze_comments.call_local()
    assert not service.detail(video).findings
    assert store.claim() is None
