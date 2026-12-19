import copy
import json
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from h4wk.alerts.query import AlertDashboard, AlertPage, AlertSummary
from h4wk.alerts.service import FindingInput
from h4wk.analysis.models import (
    AnalysisEvidence,
    AnalysisFinding,
    AnalysisResult,
    EntityHit,
    Finding,
    ReviewDecision,
)
from h4wk.api.alerts import AlertPreview, DecisionBody, FindingBody
from h4wk.api.jobs import JobPage
from h4wk.api.monitor import (
    MonitorChannel,
    MonitorChannelDetail,
    MonitorChannelPage,
    MonitorCommentQueue,
    MonitorSchedule,
    MonitorSubscribers,
    MonitorVideo,
    MonitorVideoPage,
)
from h4wk.api.videos import CatalogCapture, CatalogDetail, CatalogPage, CatalogRun, CatalogVideo
from h4wk.collectors.models import Cap, CollectLevel, Normalized, Video
from h4wk.core.ai_settings import DEFAULT, AISettings
from h4wk.core.config import REPO_ROOT
from h4wk.core.config_models import SourcesConfig, WatchlistConfig, load_toml
from h4wk.core.entities import EntitiesConfig, Entity
from h4wk.evidence.models import Manifest
from h4wk.media.run import RunEvidence
from h4wk.media.timeline import Timeline


def test_capture_coverage_contract():
    from h4wk.api.captures import CaptureCoverage
    from h4wk.evidence.models import SourceCall

    coverage = {"what": "video.comments", "status": "partial"}
    source = {"what": "video.comments", "status": "ok", "provider": "fixture"}
    assert CaptureCoverage.model_validate(coverage).status == "partial"
    assert (
        SourceCall.model_validate(source | {"comments_complete": False}).comments_complete is False
    )
    with pytest.raises(ValidationError, match="literal_error"):
        CaptureCoverage.model_validate(coverage | {"status": "ok"})
    with pytest.raises(ValidationError, match="bool_type"):
        SourceCall.model_validate(source | {"comments_complete": "false"})


def test_video_dislike_count_contract():
    sample = {
        "id": "v",
        "channel_id": "c",
        "title": "Title",
        "dislike_count": 0,
    }
    assert Video.model_validate(sample).dislike_count == 0
    with pytest.raises(ValidationError, match="greater_than_equal"):
        Video.model_validate({**sample, "dislike_count": -1})
    with pytest.raises(ValidationError, match="extra_forbidden"):
        Video.model_validate(
            {key: value for key, value in sample.items() if key != "dislike_count"} | {"extra": 1}
        )


def test_video_catalog_contract():
    video = {
        "id": "v",
        "title": "Title",
        "channel_id": None,
        "published_at": None,
        "current_run_id": None,
        "version": 0,
    }
    capture = {"capture": "20261118T160000"}
    run = {
        "id": "r",
        "capture": capture["capture"],
        "status": "draft",
        "base_version": 0,
        "model": "m",
        "question": "q",
        "incomplete": False,
    }
    samples = [
        (CatalogVideo, video),
        (CatalogCapture, capture),
        (CatalogRun, run),
        (CatalogPage, {"items": [video]}),
        (CatalogDetail, {"video": video, "captures": [capture], "runs": [run], "latest_run": run}),
    ]
    for model, sample in samples:
        assert model.model_validate(sample)
        with pytest.raises(ValidationError, match="extra_forbidden"):
            model.model_validate({**sample, "path": "secret"})


def test_monitor_contracts():
    channel = {
        "id": "UC123",
        "active": True,
        "title": "Example",
        "workspace_videos": 2,
        "subscriber_count": 0,
    }
    schedule = {
        "kind": "new_videos",
        "interval_seconds": 60,
        "next_at": "2026-12-16T12:00:00+07:00",
        "running": False,
    }
    subscribers = {"value": 0, "source": "youtube_api", "observed_at": schedule["next_at"]}
    detail = {**channel, "schedules": [schedule], "subscribers": subscribers}
    video = {
        "id": "v",
        "title": "Title",
        "published_at": None,
        "statistics": {"view_count": subscribers},
    }
    queue = {
        "pending": 0,
        "provider_state": "disabled",
        "last_processed_at": None,
        "last_error_at": None,
        "last_error": None,
    }
    with pytest.raises(ValidationError, match="literal_error"):
        MonitorCommentQueue.model_validate({**queue, "provider_state": "unknown"})
    for model, sample in (
        (MonitorCommentQueue, queue),
        (MonitorVideo, video),
        (MonitorVideoPage, {"items": [video], "total": 1}),
        (MonitorChannel, channel),
        (MonitorChannelPage, {"items": [channel], "total": 1}),
        (MonitorSchedule, schedule),
        (MonitorSubscribers, subscribers),
        (MonitorChannelDetail, detail),
        (MonitorChannelDetail, {**channel, "schedules": [], "subscribers": None}),
    ):
        assert model.model_validate(sample)
        with pytest.raises(ValidationError, match="extra_forbidden"):
            model.model_validate({**sample, "unexpected": True})
    with pytest.raises(ValidationError, match="greater_than_equal"):
        MonitorChannel.model_validate({**channel, "workspace_videos": -1})
    with pytest.raises(ValidationError, match="literal_error"):
        MonitorVideo.model_validate({**video, "alert_status": "unknown"})
    with pytest.raises(ValidationError, match="literal_error"):
        MonitorSchedule.model_validate({**schedule, "kind": "unknown"})
    with pytest.raises(ValidationError, match="greater_than_equal"):
        MonitorSubscribers.model_validate({**subscribers, "value": -1})
    with pytest.raises(ValidationError, match="greater_than_equal"):
        MonitorChannelPage.model_validate({"items": [], "total": -1})


def test_alert_dashboard_contract():
    sample = {
        "pending": 0,
        "by_severity": {"low": 0, "medium": 1, "high": 0, "critical": 0},
        "by_status": {"pending": 0, "confirmed": 1, "false_positive": 0, "needs_evidence": 0},
    }
    assert AlertDashboard.model_validate(sample)
    with pytest.raises(ValidationError, match="literal_error"):
        AlertDashboard.model_validate({**sample, "by_status": {"unknown": 1}})
    with pytest.raises(ValidationError, match="extra_forbidden"):
        AlertDashboard.model_validate({**sample, "extra": True})
    with pytest.raises(ValidationError, match="extra_forbidden"):
        AlertDashboard.model_validate(
            {**sample, "by_severity": {**sample["by_severity"], "extra": 1}}
        )
    with pytest.raises(ValidationError, match="greater_than_equal"):
        AlertDashboard.model_validate({**sample, "pending": -1})
    with pytest.raises(ValidationError, match="greater_than_equal"):
        AlertDashboard.model_validate(
            {**sample, "by_severity": {**sample["by_severity"], "low": -1}}
        )


def test_analysis_contracts():
    evidence = {"id": "s1", "kind": "speech", "quote": "Nội dung", "start": 1, "end": 2}
    finding = {
        "evidence_ids": ["s1"],
        "evidence": [evidence],
        "input": {
            "source_kind": "evidence",
            "source_id": "v",
            "location": "x",
            "content": "x",
            "entity": None,
            "category": "hate",
            "severity": "high",
        },
    }
    result = {"run_id": "r_1", "findings": [finding], "calls": [], "question_version": "t012/1"}
    for model, sample in (
        (AnalysisEvidence, evidence),
        (AnalysisFinding, finding),
        (AnalysisResult, result),
    ):
        assert model.model_validate(sample)
        with pytest.raises(ValidationError, match="extra_forbidden"):
            model.model_validate({**sample, "unexpected": True})
    with pytest.raises(ValidationError, match="too_short"):
        AnalysisFinding.model_validate({**finding, "evidence_ids": []})
    with pytest.raises(ValidationError, match="greater_than_equal"):
        AnalysisEvidence.model_validate({**evidence, "start": -1})


def test_job_page_contract():
    item = {
        "id": "job",
        "target": "target",
        "video_id": "v",
        "video_title": "Sample",
        "level": "full",
        "trigger": "manual",
        "status": "queued",
        "step": None,
        "progress": 0,
        "capture": None,
        "run_id": None,
        "error": None,
        "created_at": "2026-12-18T12:00:00+07:00",
        "updated_at": "2026-12-18T12:00:00+07:00",
    }
    sample = {"items": [item], "total": 1}
    assert JobPage.model_validate(sample)
    with pytest.raises(ValidationError, match="extra_forbidden"):
        JobPage.model_validate({**sample, "items": [{**item, "unexpected": True}]})
    with pytest.raises(ValidationError, match="extra_forbidden"):
        JobPage.model_validate({**sample, "unexpected": True})
    with pytest.raises(ValidationError, match="greater_than_equal"):
        JobPage.model_validate({**sample, "total": -1})


def test_ai_settings_contract():
    sample = DEFAULT.model_dump()
    assert AISettings.model_validate(sample)
    with pytest.raises(ValidationError, match="extra_forbidden"):
        AISettings.model_validate({**sample, "key": "secret"})
    with pytest.raises(ValidationError, match="Both providers"):
        AISettings.model_validate({"providers": [sample["providers"][0]] * 2})
    with pytest.raises(ValidationError, match="OneJev URL"):
        AISettings.model_validate(
            {
                "providers": [
                    {**sample["providers"][0], "endpoint": "http://8.8.8.8:8001/v1/systemone"},
                    sample["providers"][1],
                ]
            }
        )


def test_run_evidence_contract():
    sample = {
        "schema_version": "h4wk.media-evidence/1",
        "run_id": "r_test",
        "video_id": "video",
        "capture": "20261118T154530",
        "items": [
            {"id": "speech:uploaded:000001", "kind": "speech", "text": "A", "start": 1, "end": 2},
            {"id": "thumbnail:thumb.jpg", "kind": "frame", "frame": "thumb.jpg", "start": None},
            {
                "id": "ocr:thumb.jpg:000001",
                "kind": "ocr",
                "frame": "thumb.jpg",
                "start": None,
                "text": "A",
                "bbox": [0, 0, 1, 1],
                "score": 0.9,
            },
        ],
    }
    assert RunEvidence.model_validate(sample)
    with pytest.raises(ValidationError, match="extra_forbidden"):
        RunEvidence.model_validate({**sample, "unexpected": True})
    with pytest.raises(ValidationError, match="duplicate evidence id"):
        RunEvidence.model_validate({**sample, "items": [sample["items"][0]] * 2})
    with pytest.raises(ValidationError, match="end must be >= start"):
        RunEvidence.model_validate({**sample, "items": [{**sample["items"][0], "end": 0}]})
    with pytest.raises(ValidationError, match="extra_forbidden"):
        RunEvidence.model_validate({**sample, "items": [{**sample["items"][1], "end": 5}]})


def test_alert_finding_contract():
    sample = dict(
        source_kind="comment",
        source_id="c1",
        location="body",
        content="text",
        entity=None,
        category="hate",
        severity="critical",
    )
    old = FindingInput(**sample)
    assert old.severity == "critical" and old.quote is None
    quoted = FindingInput(**sample, quote="Trích nguyên văn")
    assert quoted.quote == "Trích nguyên văn" and quoted.key == old.key
    ref = {"video_id": "v1", "comment_id": "c1", "version": "1", "kind": "monitor"}
    linked = FindingInput(**sample, comment_ref=ref)
    assert linked.comment_ref.version == "1" and linked.key == old.key
    with pytest.raises(ValidationError, match="Invalid Monitor comment version"):
        FindingInput(**sample, comment_ref={**ref, "version": "0"})
    with pytest.raises(ValidationError, match="extra_forbidden"):
        FindingInput(**sample, comment_ref={**ref, "unexpected": True})
    with pytest.raises(ValidationError, match="string_type"):
        FindingInput(**sample, quote=123)
    with pytest.raises(ValidationError, match="extra_forbidden"):
        FindingInput(**sample, unexpected=True)
    with pytest.raises(ValidationError, match="severity"):
        FindingInput(**{**sample, "severity": "unknown"})


@pytest.mark.parametrize(
    ("model", "sample"),
    [
        (DecisionBody, {"expected_version": 1, "status": "confirmed", "note": ""}),
        (FindingBody, {"expected_version": 1, "false_positive": True}),
        (
            AlertSummary,
            {"video_id": "v", "version": 1, "status": "pending", "severity": None, "active": True},
        ),
        (AlertPage, {"items": [], "total": 0}),
        (
            AlertPreview,
            {
                "capture": "20261118T160000",
                "title": "Sample",
                "channel": None,
                "thumbnail": "sources/ytdlp/maxres.jpg",
            },
        ),
    ],
)
def test_alert_api_contracts(model, sample):
    assert model.model_validate(sample)
    with pytest.raises(ValidationError, match="extra_forbidden"):
        model.model_validate({**sample, "extra": True})


def test_new_sources_contract():
    sample = {
        "sources": {"apify": {"enabled": True}, "transcriptapi": {"enabled": False}},
        "priority": {"video.transcripts": ["transcriptapi"]},
    }
    cfg = SourcesConfig.model_validate(sample)
    assert cfg.sources.apify.enabled
    with pytest.raises(ValidationError, match="extra_forbidden"):
        SourcesConfig.model_validate({"sources": {"apify": {"token": "secret"}}})
    with pytest.raises(ValidationError, match="list has duplicate items"):
        SourcesConfig.model_validate({"priority": {"video.transcripts": ["apify", "apify"]}})


SHA = "a" * 64
FID = "f_01JD3Z8K5Q6R7S8T9V0W1X2Y3Z"


MANIFEST: dict[str, Any] = {
    "schema": "h4wk.manifest/1",
    "source_url": "https://www.youtube.com/watch?v=abc123",
    "collected_at": "2026-11-18T15:45:30+07:00",
    "collector": "system:watchlist:w_012",
    "trigger": {"type": "watchlist", "watch_item": "w_012", "event": "new_video"},
    "level": "full",
    "tool_version": "h4wk 0.1.0",
    "sources": [
        {
            "provider": "youtube_api",
            "what": "video.metadata",
            "status": "ok",
            "started_at": "2026-11-18T15:45:30+07:00",
            "duration_ms": 412,
            "cost": {"quota_units": 1},
        },
        {
            "provider": "ytdlp",
            "what": "video.media",
            "status": "blocked",
            "error": "Sign in to confirm you're not a bot",
            "version": "2026.10.26",
        },
        {"provider": "supadata", "what": "video.media", "status": "unsupported"},
        {"provider": None, "what": "video.comments", "status": "no_source"},
    ],
    "files": {
        "normalized.json": {"sha256": SHA, "bytes": 5120},
        "sources/ytdlp/video.mp4": {"sha256": SHA, "bytes": 182334112},
    },
    "previous_capture": None,
}

NORMALIZED: dict[str, Any] = {
    "schema": "h4wk.normalized/1",
    "video": {
        "id": "abc123",
        "channel_id": "UCabsTV34JwALXKGMqHpvUiA",
        "title": "Tiêu đề",
        "description": "Mô tả",
        "tags": ["tin tức"],
        "category": "News & Politics",
        "duration_s": 652.0,
        "published_at": "2026-11-18T15:00:00+07:00",
        "view_count": 10,
        "like_count": 1,
        "comment_count": 2,
        "availability": "public",
        "is_live": False,
    },
    "channel": {
        "id": "UCabsTV34JwALXKGMqHpvUiA",
        "handle": "@VTV24",
        "title": "VTV24",
        "subscriber_count": 1000,
        "links": ["https://vtv.vn"],
    },
    "video_ids": [],
    "transcripts": [
        {
            "kind": "auto",
            "lang": "vi",
            "segments": [{"start": 0.0, "end": 2.5, "text": "xin chào"}],
        }
    ],
    "comments": [
        {
            "id": "c1",
            "parent_id": None,
            "author_channel_id": "UCx",
            "author_name": "@nguoi1",
            "text": "hay",
            "like_count": 3,
        },
        {"id": "c1.r1", "parent_id": "c1", "author_channel_id": "UCy", "text": "đồng ý"},
    ],
    "thumbnails": [{"name": "maxres", "file": "sources/ytdlp/maxres.jpg", "width": 1280}],
    "media": [{"kind": "video", "file": "sources/ytdlp/video.mp4", "height": 720}],
    "provenance": {"video.metadata": "youtube_api", "video.media": "ytdlp"},
}

TIMELINE: dict[str, Any] = {
    "schema": "h4wk.timeline/1",
    "video_id": "abc123",
    "capture": "20261118T154530",
    "source_video_sha256": SHA,
    "transcript_kind": "stt",
    "thumbnails": [
        {
            "file": "thumbnails/maxres.jpg",
            "ocr": [{"text": "TIN NÓNG", "bbox": [10, 10, 200, 40]}],
        }
    ],
    "segments": [
        {
            "id": "seg_0007",
            "start": 92.4,
            "end": 104.1,
            "speech": "…",
            "ocr": [
                {"frame": "frames/000231.jpg", "t": 95.0, "text": "chữ", "bbox": [0, 0, 50, 10]}
            ],
            "frames": [{"frame": "frames/000231.jpg", "t": 95.0}],
        }
    ],
}

HIT: dict[str, Any] = {
    "entity": "e_01",
    "via": "face",
    "segment_id": "seg_0007",
    "comment_id": None,
    "frame": "frames/000231.jpg",
    "bbox": [10, 20, 30, 40],
    "score": 0.82,
}


def _finding(**over: Any) -> dict[str, Any]:
    f: dict[str, Any] = {
        "id": FID,
        "run_id": "r_20261118T160000",
        "video_id": "abc123",
        "capture": "20261118T154530",
        "analyzer": "jev",
        "analyzer_version": "0.1.0",
        "model": {"provider": "typesafe", "model": "jev-1.14.0"},
        "source_kind": "visual",
        "triggers": [
            {"via": "face", "frame": "frames/000231.jpg", "bbox": [10, 20, 30, 40], "score": 0.82}
        ],
        "segment_id": "seg_0007",
        "comment_id": None,
        "start": 92.4,
        "end": 104.1,
        "quote": "…",
        "frame": "frames/000231.jpg",
        "bbox": None,
        "entity": "e_01",
        "category": "insult",
        "severity": "high",
        "confidence": "likely",
        "reason": "Ảnh ghép khuôn mặt đối tượng với còng tay.",
    }
    f.update(over)
    return f


FINDING = _finding()

OCC_1 = {"segment_id": "seg_0007", "start": 92.4, "end": 104.1, "frame": "frames/000231.jpg"}
OCC_2 = {"segment_id": "seg_0009", "start": 120.0, "end": 131.5}

REVIEW: dict[str, Any] = {
    "finding_id": FID,
    "run_id": "r_20261118T160000",
    "status": "confirmed",
    "by": "user:thi",
    "at": "2026-11-18T16:30:00+07:00",
    "note": "",
}

SOURCES: dict[str, Any] = {
    "sources": {
        "ytdlp": {"enabled": True, "cookies_file": None},
        "youtube_api": {"enabled": True},
        "supadata": {"enabled": False, "fault_injection": False},
    },
    "priority": {
        "video.metadata": ["youtube_api", "ytdlp"],
        "video.media": ["ytdlp"],
    },
}


def _set(path: str, value: Any):

    def mutate(d: dict[str, Any]) -> dict[str, Any]:
        d = copy.deepcopy(d)
        *parents, last = path.split(".")
        node: Any = d
        for p in parents:
            node = node[int(p)] if isinstance(node, list) else node[p]
        if isinstance(node, list):
            node[int(last)] = value
        else:
            node[last] = value
        return d

    return mutate


ENTITIES: dict[str, Any] = {
    "entities": [
        {"id": "e_01", "name": "Nguyễn Văn A", "aliases": ["Ông A"], "abbreviations": ["NVA"]},
        {"id": "e_02", "name": "Công ty B", "description": "Doanh nghiệp"},
    ]
}
WATCHLIST: dict[str, Any] = {
    "channels": [
        {"id": "w_001", "channel_id": "UC1", "handle": "@a", "title": "Kênh A", "level": "full"},
        {"id": "w_002", "channel_id": "UC2", "level": "metadata", "enabled": False},
    ]
}


VALID: list[tuple[Any, dict[str, Any]]] = [
    (Manifest, MANIFEST),
    (Normalized, NORMALIZED),
    (Normalized, _set("transcripts.0.kind", "unknown")(NORMALIZED)),
    (Timeline, TIMELINE),
    (Timeline, _set("transcript_kind", "unknown")(TIMELINE)),
    (EntityHit, HIT),
    (Finding, FINDING),
    (Finding, _finding(category="incitement")),
    (Finding, _finding(category="state_secret")),
    (Finding, _finding(category="violence", entity=None)),
    (Finding, _finding(category="hate", entity=None)),
    (Finding, _finding(category="forgery", entity=None)),
    (Finding, _finding(occurrences=[OCC_1, OCC_2])),
    (ReviewDecision, REVIEW),
    (SourcesConfig, SOURCES),
    (EntitiesConfig, ENTITIES),
    (EntitiesConfig, {}),
    (WatchlistConfig, WATCHLIST),
    (WatchlistConfig, {}),
]


@pytest.mark.parametrize(("model", "data"), VALID, ids=lambda x: getattr(x, "__name__", ""))
def test_valid_examples(model: type[BaseModel], data: dict[str, Any]) -> None:
    obj = model.model_validate(data)
    assert model.model_validate_json(obj.model_dump_json()) == obj


REJECTED: list[tuple[type[BaseModel], dict[str, Any], str]] = [
    (Manifest, _set("schema", "h4wk.manifest/2")(MANIFEST), "sai phiên bản schema"),
    (Manifest, _set("sources.3.provider", "ytdlp")(MANIFEST), "no_source mà có provider"),
    (Manifest, _set("sources.0.provider", None)(MANIFEST), "ok mà không có provider"),
    (Manifest, _set("sources.0.status", "error")(MANIFEST), "status ngoài 9 giá trị"),
    (Manifest, _set("sources.0.what", "video.everything")(MANIFEST), "what không phải Cap"),
    (Manifest, _set("files", {"../x": {"sha256": SHA, "bytes": 1}})(MANIFEST), "đường dẫn .."),
    (
        Manifest,
        _set("files", {"/etc/x": {"sha256": SHA, "bytes": 1}})(MANIFEST),
        "đường dẫn tuyệt đối",
    ),
    (Manifest, _set("files", {"a.json": {"sha256": "A" * 64, "bytes": 1}})(MANIFEST), "sha256 hoa"),
    (
        Manifest,
        _set("previous_capture", "2026-11-18T15:45:30+07:00")(MANIFEST),
        "sai dạng capture ts",
    ),
    (Manifest, _set("collector", "thi")(MANIFEST), "actor thiếu tiền tố"),
    (
        Manifest,
        _set("collected_at", "2026-11-18T15:45:30")(MANIFEST),
        "thời gian không múi giờ",
    ),
    (Manifest, _set("level", "everything")(MANIFEST), "mức thu không tồn tại"),
    (Manifest, _set("trigger", {"type": "watchlist"})(MANIFEST), "watchlist thiếu watch_item"),
    (Manifest, _set("api_key", "sk-123")(MANIFEST), "trường lạ"),
    (Normalized, _set("transcripts.0.kind", "manual")(NORMALIZED), "loại transcript lạ"),
    (
        Normalized,
        _set("transcripts.0.segments.0", {"start": 3.0, "end": 1.0, "text": "x"})(NORMALIZED),
        "end < start",
    ),
    (Normalized, _set("video.view_count", -5)(NORMALIZED), "số đếm âm"),
    (Normalized, _set("provenance", {"video.all": "ytdlp"})(NORMALIZED), "provenance key lạ"),
    (Normalized, _set("media.0.kind", "subtitle")(NORMALIZED), "loại media lạ"),
    (Normalized, _set("comments.0.parent_id", "c1")(NORMALIZED), "comment tự trả lời chính nó"),
    (Normalized, _set("comments.0.author_name", 123)(NORMALIZED), "author_name không phải chuỗi"),
    (Normalized, _set("video.views", 1)(NORMALIZED), "trường lạ"),
    (Timeline, _set("segments.0.end", 90.0)(TIMELINE), "end < start"),
    (Timeline, _set("segments.0.ocr.0.t", 200.0)(TIMELINE), "khung hình ngoài đoạn"),
    (Timeline, _set("segments.0.frames.0.t", 200.0)(TIMELINE), "keyframe ngoài đoạn"),
    (Timeline, _set("segments.0.ocr.0.bbox", [0, 0, -1, 10])(TIMELINE), "bbox rộng âm"),
    (Timeline, _set("segments.0.ocr.0.bbox", [0, 0, 1])(TIMELINE), "bbox thiếu số"),
    (Timeline, _set("transcript_kind", "manual")(TIMELINE), "loại transcript lạ"),
    (Timeline, _set("segments.0.id", "7")(TIMELINE), "id đoạn sai dạng"),
    (Timeline, _set("capture", "hôm nay")(TIMELINE), "capture sai dạng"),
    (Timeline, _set("capture", "20261118T084530Z")(TIMELINE), "capture dạng UTC cũ"),
    (EntityHit, _set("via", "voice")(HIT), "via lạ"),
    (EntityHit, {**HIT, "via": "comment", "comment_id": None}, "via comment thiếu comment_id"),
    (EntityHit, {**HIT, "via": "face", "frame": None}, "via face thiếu frame"),
    (Finding, _finding(source_kind="visual", frame=None), "visual thiếu frame"),
    (
        Finding,
        _finding(source_kind="comment", segment_id=None, comment_id=None),
        "comment thiếu id",
    ),
    (Finding, _finding(model=None), "jev thiếu model"),
    (Finding, _finding(category="insult", entity=None), "xúc phạm thiếu đối tượng"),
    (
        Finding,
        _finding(analyzer="llm", model={"provider": "openrouter", "model": "x"}),
        "nghi vấn của LLM đã bỏ",
    ),
    (Finding, _finding(analyzer="llm", model=None), "nghi vấn llm cũ thiếu model"),
    (Finding, _finding(confidence="87%"), "mức tin cậy dạng phần trăm"),
    (Finding, _finding(category="spam"), "category lạ"),
    (Finding, _finding(case_id="2026-11_case-0007"), "case_id đã bỏ"),
    (Finding, _finding(id="f_0001"), "id không phải ULID"),
    (Finding, _finding(source_kind="speech", segment_id=None), "speech thiếu segment_id"),
    (Finding, _finding(source_kind="ocr", start=None), "ocr thiếu start"),
    (Finding, _finding(source_kind="visual", segment_id=None), "visual thiếu segment_id"),
    (Finding, _finding(id="f_01jd3z8k5q6r7s8t9v0w1x2y3z"), "id ULID chữ thường"),
    (Finding, _finding(key="b" * 64), "trường key đã bỏ"),
    (ReviewDecision, _set("status", "approved")(REVIEW), "status lạ"),
    (ReviewDecision, _set("by", "thi")(REVIEW), "actor thiếu tiền tố"),
    (ReviewDecision, _set("finding_id", "f_0001")(REVIEW), "finding_id sai dạng"),
    (ReviewDecision, {**REVIEW, "status": "rejected", "note": ""}, "reject không lý do"),
    (ReviewDecision, {**REVIEW, "status": "rejected", "note": "   "}, "reject lý do trắng"),
    (SourcesConfig, _set("priority", {"video.media": ["tiktok"]})(SOURCES), "nguồn lạ"),
    (SourcesConfig, _set("priority", {"video.media": ["ytdlp", "ytdlp"]})(SOURCES), "trùng nguồn"),
    (SourcesConfig, _set("sources.youtube_api.api_key", "AIza…")(SOURCES), "secret trong toml"),
    (SourcesConfig, {**SOURCES, "watchlist": {"threads_per_channel": 0}}, "0 luồng mỗi kênh"),
    (SourcesConfig, {**SOURCES, "watchlist": {"threads_per_channel": 9}}, "quá 8 luồng"),
    (EntitiesConfig, _set("entities.1.id", "e_01")(ENTITIES), "trùng id đối tượng"),
    (EntitiesConfig, _set("entities.0.id", "nva")(ENTITIES), "id đối tượng sai dạng"),
    (EntitiesConfig, _set("entities.0.name", "")(ENTITIES), "đối tượng thiếu tên"),
    (WatchlistConfig, _set("channels.1.channel_id", "UC1")(WATCHLIST), "trùng kênh"),
    (WatchlistConfig, _set("channels.1.id", "w_001")(WATCHLIST), "trùng id kênh"),
    (WatchlistConfig, _set("channels.0.level", "video")(WATCHLIST), "mức thu lạ"),
    (WatchlistConfig, _set("channels.0.id", "w_1")(WATCHLIST), "id kênh sai dạng"),
    (
        WatchlistConfig,
        _set("channels.0.initialized", True)(WATCHLIST),
        "trạng thái chạy trong file",
    ),
]


@pytest.mark.parametrize(
    ("model", "data", "why"), REJECTED, ids=[f"{m.__name__}:{w}" for m, _, w in REJECTED]
)
def test_rejected_examples(model: type[BaseModel], data: dict[str, Any], why: str) -> None:
    with pytest.raises(ValidationError):
        model.model_validate(data)


@pytest.mark.parametrize(
    ("why", "message"),
    [
        ("jev thiếu model", "a jev finding needs model"),
        ("xúc phạm thiếu đối tượng", "category insult needs entity"),
        ("nghi vấn của LLM đã bỏ", "removed LLM providers"),
        ("nghi vấn llm cũ thiếu model", "removed LLM providers"),
    ],
)
def test_finding_analyzer_rejected_for_the_right_rule(why: str, message: str) -> None:
    data = next(d for m, d, w in REJECTED if m is Finding and w == why)
    with pytest.raises(ValidationError, match=message):
        Finding.model_validate(data)


@pytest.mark.parametrize(
    ("model", "why", "message"),
    [
        (EntitiesConfig, "trùng id đối tượng", "duplicate entity id"),
        (WatchlistConfig, "trùng kênh", "duplicate channel_id"),
        (WatchlistConfig, "trùng id kênh", "duplicate id"),
        (WatchlistConfig, "trạng thái chạy trong file", "Extra inputs are not permitted"),
    ],
)
def test_config_lists_rejected_for_the_right_rule(model, why: str, message: str) -> None:
    data = next(d for m, d, w in REJECTED if m is model and w == why)
    with pytest.raises(ValidationError, match=message):
        model.model_validate(data)


def test_legacy_jev_finding_becomes_jev() -> None:
    finding = Finding.model_validate(_finding(analyzer="llm"))
    assert finding.analyzer == "jev"
    assert finding == Finding.model_validate(_finding())


def test_frame_outside_segment_rejected_for_the_right_rule() -> None:
    data = next(d for m, d, why in REJECTED if m is Timeline and why == "keyframe ngoài đoạn")
    assert data["segments"][0]["frames"][0]["t"] == 200.0
    with pytest.raises(ValidationError, match="outside segment seg_0007"):
        Timeline.model_validate(data)


def test_legacy_timeline_visual_becomes_frames() -> None:
    legacy = copy.deepcopy(TIMELINE)
    legacy["segments"][0].pop("frames")
    legacy["segments"][0]["visual"] = [
        {
            "frame": "frames/000231.jpg",
            "t": 95.0,
            "description": "ảnh",
            "offensive_cues": [],
            "provider": "p",
            "model": "m",
        }
    ]
    legacy["thumbnails"][0]["visual"] = {
        "description": "d",
        "offensive_cues": [],
        "provider": "p",
        "model": "m",
    }
    timeline = Timeline.model_validate(legacy)
    assert timeline == Timeline.model_validate(TIMELINE)
    assert "visual" not in timeline.model_dump_json()
    legacy["segments"][0]["visual"][0]["t"] = 200.0
    with pytest.raises(ValidationError, match="outside segment"):
        Timeline.model_validate(legacy)


@pytest.mark.parametrize(
    "patch",
    [
        {"segments": None},
        {"segments": 42},
        {"segments": [{"id": "seg_0001", "start": 0, "end": 1, "visual": [{}]}]},
        {"segments": [{"id": "seg_0001", "start": 0, "end": 1, "visual": 5}]},
        {"segments": [{"id": "seg_0001", "start": 0, "end": 1, "visual": ["x"]}]},
        {"thumbnails": 7},
    ],
)
def test_legacy_validator_leaves_wrong_types_to_pydantic(patch: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Timeline.model_validate({**TIMELINE, **patch})


def test_datetime_serializes_vietnam_time() -> None:
    m = Manifest.model_validate(MANIFEST)
    dumped = json.loads(m.model_dump_json())
    assert dumped["collected_at"] == "2026-11-18T15:45:30+07:00"
    assert dumped["schema"] == "h4wk.manifest/1"


def test_utc_input_is_converted_to_vietnam_time() -> None:
    for value in ["2026-11-18T08:45:30Z", datetime(2026, 11, 18, 8, 45, 30, tzinfo=UTC)]:
        m = Manifest.model_validate({**MANIFEST, "collected_at": value})
        assert m.collected_at.utcoffset() == timedelta(hours=7)
        assert json.loads(m.model_dump_json())["collected_at"] == "2026-11-18T15:45:30+07:00"


def test_cap_values_match_manifest_what() -> None:
    assert Cap.VIDEO_METADATA.value == "video.metadata"
    assert Cap.MEDIA.value == "video.media"
    assert {lv.value for lv in CollectLevel} == {"metadata", "text", "full"}


@pytest.mark.parametrize(
    ("occurrences", "message"),
    [
        ([OCC_2, OCC_1], "first occurrence must match"),
        ([OCC_1, {**OCC_2, "start": 50.0}], "sorted by start"),
        ([OCC_1, {**OCC_2, "end": 100.0}], "end must be >= start"),
        ([OCC_1, {**OCC_2, "note": "x"}], "Extra inputs are not permitted"),
    ],
    ids=["chỗ đầu khác start", "chưa sắp theo thời gian", "end < start", "trường lạ"],
)
def test_finding_occurrences_rejected_for_the_right_rule(occurrences, message) -> None:
    with pytest.raises(ValidationError, match=message):
        Finding.model_validate(_finding(occurrences=occurrences))


def test_finding_start_zero_is_valid() -> None:
    Finding.model_validate(_finding(source_kind="speech", start=0.0, end=4.0))


def test_hits_and_findings_files_are_lists() -> None:
    TypeAdapter(list[EntityHit]).validate_python([HIT, HIT])
    TypeAdapter(list[Finding]).validate_python([FINDING])


@pytest.mark.parametrize(
    ("name", "model"),
    [
        ("sources", SourcesConfig),
        ("entities", EntitiesConfig),
    ],
)
def test_config_examples_load(name: str, model: type[BaseModel]) -> None:
    path = REPO_ROOT / "config" / f"{name}.toml.example"
    model.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))


def test_load_toml_reads_vietnamese_as_utf8(tmp_path: Path) -> None:
    path = tmp_path / "sources.toml"
    path.write_text('[sources.ytdlp]\ncookies_file = "/home/thi/tài liệu/cookies.txt"\n', "utf-8")
    cfg = load_toml(path, SourcesConfig)
    assert cfg.sources.ytdlp.cookies_file == "/home/thi/tài liệu/cookies.txt"


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"finding_ids": []}, "needs finding_ids"),
        ({"categories": []}, "needs categories"),
        ({"severity": None}, "needs severity"),
        ({"violation": "no"}, "must have no categories"),
        ({"categories": ["neutral"]}, "must be violations"),
    ],
)
def test_video_verdict_requires_evidence(fields, message):
    from h4wk.analysis.models import VideoVerdict

    valid = dict(
        run_id="r_x",
        video_id="v",
        capture="20261118T160000",
        at="2026-11-18T16:00:00+07:00",
        violation="yes",
        categories=["incitement"],
        severity="high",
        confidence="likely",
        finding_ids=[f"f_{0:026d}"],
    )
    assert VideoVerdict.model_validate(valid).violation == "yes"
    old_model = {"provider": "openrouter", "model": "x"}
    legacy = VideoVerdict.model_validate(valid | {"model": old_model})
    assert legacy == VideoVerdict.model_validate(valid)
    with pytest.raises(ValidationError, match=message):
        VideoVerdict.model_validate(valid | fields)


def test_video_review_decision_contract():
    from h4wk.analysis.models import VideoReviewDecision

    fields = dict(
        video_id="v",
        run_id="r",
        status="rejected",
        by="user:thi",
        at="2026-11-18T16:00:00+07:00",
        note="Không đủ bằng chứng",
    )
    assert VideoReviewDecision.model_validate(fields).status == "rejected"
    with pytest.raises(ValidationError, match="Reject needs a note"):
        VideoReviewDecision.model_validate(fields | {"note": " "})
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        VideoReviewDecision.model_validate(fields | {"finding_id": "wrong"})


def test_run_analysis_view_contract():
    from h4wk.api.videos import RunAnalysisView

    fields = {
        "run_id": "r_example",
        "findings": [],
        "question_version": "t012/1",
        "finding_keys": [],
    }
    assert RunAnalysisView.model_validate(fields).run_id == "r_example"
    with pytest.raises(ValidationError) as exc:
        RunAnalysisView.model_validate(fields | {"calls": []})
    assert [(error["loc"], error["type"]) for error in exc.value.errors()] == [
        (("calls",), "extra_forbidden")
    ]


def test_apply_run_contract():
    from h4wk.api.videos import ApplyRunBody

    assert ApplyRunBody.model_validate({"expected_version": 0}).expected_version == 0
    with pytest.raises(ValidationError) as exc:
        ApplyRunBody.model_validate({"expected_version": -1, "run_id": "r_other"})
    assert {(error["loc"], error["type"]) for error in exc.value.errors()} == {
        (("expected_version",), "greater_than_equal"),
        (("run_id",), "extra_forbidden"),
    }


def test_run_comparison_side_contract():
    from h4wk.api.videos import RunComparisonSide

    fields = {
        "run": dict(
            id="r_example",
            capture="20250101T000000",
            status="draft",
            base_version=0,
            model="ai",
            question="q",
            incomplete=False,
        ),
        "models": ["fixture"],
        "finished_at": "2025-01-01T00:00:00+07:00",
        "input_tokens": None,
        "output_tokens": 0,
        "finding_count": 0,
    }
    assert RunComparisonSide.model_validate(fields).output_tokens == 0
    with pytest.raises(ValidationError) as exc:
        RunComparisonSide.model_validate(fields | {"input_tokens": -1, "calls": []})
    assert {(error["loc"], error["type"]) for error in exc.value.errors()} == {
        (("input_tokens",), "greater_than_equal"),
        (("calls",), "extra_forbidden"),
    }


def test_job_step_event_contract():
    from h4wk.jobs.journal import JobStepEvent

    fields = dict(
        id=1,
        job_id="j_1",
        step="analyze",
        state="retry",
        provider="jev",
        error_code="rate_limited",
        at="2025-01-01T00:00:00+07:00",
    )
    assert JobStepEvent.model_validate(fields).error_code == "rate_limited"
    with pytest.raises(ValidationError) as exc:
        JobStepEvent.model_validate(fields | {"error_code": "raw exception", "payload": {}})
    assert {(error["loc"], error["type"]) for error in exc.value.errors()} == {
        (("error_code",), "literal_error"),
        (("payload",), "extra_forbidden"),
    }


def test_monitor_interval_contract():
    from h4wk.api.monitor import MonitorIntervalBody

    assert MonitorIntervalBody.model_validate({"interval_seconds": 60}).interval_seconds == 60
    with pytest.raises(ValidationError) as exc:
        MonitorIntervalBody.model_validate({"interval_seconds": True, "next_at": 0})
    assert {(error["loc"], error["type"]) for error in exc.value.errors()} == {
        (("interval_seconds",), "int_type"),
        (("next_at",), "extra_forbidden"),
    }


def test_add_monitor_channel_contract():
    from h4wk.api.monitor import AddMonitorChannelBody

    valid = {"url": "UC" + "a" * 22, "initial_videos": 0}
    assert AddMonitorChannelBody.model_validate(valid).initial_videos == 0
    with pytest.raises(ValidationError) as exc:
        AddMonitorChannelBody.model_validate(valid | {"initial_videos": 101, "active": False})
    assert {(error["loc"], error["type"]) for error in exc.value.errors()} == {
        (("initial_videos",), "less_than_equal"),
        (("active",), "extra_forbidden"),
    }


def test_entity_description():
    entity = {"id": "e_01", "name": "Đối tượng mẫu"}
    assert Entity.model_validate(entity).description is None
    assert Entity.model_validate({**entity, "kind": "organization"}).kind == "organization"
    with pytest.raises(ValidationError, match="literal_error"):
        Entity.model_validate({**entity, "kind": "unknown"})
    assert Entity.model_validate({**entity, "description": "Mô tả mẫu"}).description == "Mô tả mẫu"
    with pytest.raises(ValidationError) as exc:
        Entity.model_validate({**entity, "description": ["Sai kiểu"]})
    assert [(e["loc"], e["type"]) for e in exc.value.errors()] == [
        (("description",), "string_type")
    ]


def test_saved_media_rejects_unexpected_analysis_fields():
    from h4wk.api.videos import SavedMedia

    payload = {
        "evidence": {
            "schema_version": "h4wk.media-evidence/1",
            "video_id": "v1",
            "capture": "20250101T000000",
            "run_id": "r_1",
            "items": [],
        },
        "speech_to_text": None,
    }
    assert SavedMedia.model_validate(payload).evidence.run_id == "r_1"
    with pytest.raises(ValidationError, match="extra_forbidden"):
        SavedMedia.model_validate(payload | {"analysis": {}})
