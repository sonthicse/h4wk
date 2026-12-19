from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import Response
from pydantic import Field
from sqlalchemy import inspect, text

from h4wk.alerts.service import Status
from h4wk.api.alerts import ActorDep
from h4wk.collectors.targets import TargetKind, parse_target
from h4wk.core import ai_settings, audit
from h4wk.core.config import data_dir
from h4wk.core.db import get_engine
from h4wk.core.types import VN_TZ, Contract, VnDatetime
from h4wk.evidence.catalog import RunCatalog
from h4wk.monitor.query import MonitorQuery
from h4wk.monitor.schedule import KINDS, update_interval
from h4wk.monitor.sync import register_channel, set_channel_active

router = APIRouter(prefix="/api/monitor", tags=["monitor"])


class MonitorChannel(Contract):
    id: str
    active: bool
    title: str | None = None
    handle: str | None = None
    avatar_url: str | None = None
    subscriber_count: int | None = Field(default=None, ge=0)
    workspace_videos: int = Field(default=0, ge=0)


class MonitorChannelPage(Contract):
    items: list[MonitorChannel]
    total: int = Field(ge=0)


class MonitorSchedule(Contract):
    kind: Literal["new_videos", "comments", "statistics"]
    interval_seconds: int = Field(gt=0)
    next_at: VnDatetime
    running: bool


class MonitorSubscribers(Contract):
    value: int = Field(ge=0)
    source: str
    observed_at: VnDatetime


class MonitorChannelDetail(MonitorChannel):
    description: str | None = None
    joined_at: VnDatetime | None = None
    metadata_source: str | None = None
    schedules: list[MonitorSchedule]
    subscribers: MonitorSubscribers | None


class MonitorVideo(Contract):
    id: str
    title: str
    published_at: VnDatetime | None
    statistics: dict[str, MonitorSubscribers]
    alert_status: Status | None = None


class MonitorVideoPage(Contract):
    items: list[MonitorVideo]
    total: int = Field(ge=0)


@router.get("/videos")
def list_monitor_videos(
    channel_id: str | None = None,
    q: str = Query("", max_length=200),
    offset: int = Query(0, ge=0, le=2**63 - 1),
    limit: int = Query(50, ge=1, le=100),
) -> MonitorVideoPage:
    engine = get_engine()
    RunCatalog(engine, data_dir())
    source = """FROM catalog_videos v WHERE (:channel IS NULL OR v.channel_id=:channel)
        AND (:q='' OR instr(lower(v.title), lower(:q))>0 OR instr(lower(v.id), lower(:q))>0)"""
    params = {"channel": channel_id, "q": q.strip(), "offset": offset, "limit": limit}
    with engine.connect() as conn:
        total = conn.execute(text("SELECT count(*) " + source), params).scalar_one()
        rows = (
            conn.execute(
                text(
                    """SELECT v.id, v.title, v.published_at,
            (SELECT a.status FROM alerts_v2 a WHERE a.video_id=v.id AND EXISTS (
                SELECT 1 FROM alert_findings_v2 f WHERE f.video_id=v.id AND f.active=1
            )) AS alert_status """
                    + source
                    + " ORDER BY v.published_at DESC, v.id LIMIT :limit OFFSET :offset"
                ),
                params,
            )
            .mappings()
            .all()
        )
    statistics = MonitorQuery(engine).video_statistics([row["id"] for row in rows])
    return MonitorVideoPage(
        total=total,
        items=[
            MonitorVideo(
                id=row["id"],
                title=row["title"],
                published_at=row["published_at"],
                alert_status=row["alert_status"],
                statistics=statistics.get(row["id"], {}),
            )
            for row in rows
        ],
    )


@router.get("/videos/{video_id}/thumbnail", response_class=Response)
def video_thumbnail(video_id: str) -> Response:
    catalog = RunCatalog(get_engine(), data_dir())
    captures = catalog.list_captures(video_id, limit=1, offset=0)
    if captures:
        capture = captures[0]["capture"]
        try:
            data = catalog.read_capture(video_id, capture, verify_all=False)
            for image in data.thumbnails:
                if image.file and image.file.lower().endswith((".jpg", ".jpeg")):
                    payload = catalog.read_capture_image(video_id, capture, image.file)
                    if payload.startswith(b"\xff\xd8\xff"):
                        return Response(payload, media_type="image/jpeg")
        except ValueError:
            pass
    raise HTTPException(status.HTTP_404_NOT_FOUND, "Video thumbnail not found")


class MonitorCommentQueue(Contract):
    pending: int = Field(ge=0)
    provider_state: Literal["ready", "disabled", "paused"]
    last_processed_at: VnDatetime | None
    last_error_at: VnDatetime | None
    last_error: str | None


@router.get("/comment-queue")
def get_monitor_comment_queue() -> MonitorCommentQueue:
    enabled = [p for p in ai_settings.providers() if p.enabled]
    provider_state = (
        "ready" if any(not p.paused for p in enabled) else "paused" if enabled else "disabled"
    )
    with get_engine().connect() as conn:
        schema = inspect(conn)
        pending = (
            conn.execute(text("SELECT count(*) FROM monitor_comment_queue")).scalar_one()
            if schema.has_table("monitor_comment_queue")
            else 0
        )
        latest = error = None
        if schema.has_table("monitor_comment_analysis"):
            latest = conn.execute(
                text("SELECT finished_at FROM monitor_comment_analysis ORDER BY id DESC LIMIT 1")
            ).scalar()
            error = conn.execute(
                text(
                    "SELECT finished_at, error FROM monitor_comment_analysis "
                    "WHERE error IS NOT NULL ORDER BY id DESC LIMIT 1"
                )
            ).first()
    return MonitorCommentQueue(
        pending=pending,
        provider_state=provider_state,
        last_processed_at=datetime.fromtimestamp(latest, VN_TZ) if latest is not None else None,
        last_error_at=datetime.fromtimestamp(error.finished_at, VN_TZ) if error else None,
        last_error=error.error if error else None,
    )


@router.get("/channels", response_model=MonitorChannelPage)
def list_monitor_channels(
    scope: Literal["monitored", "archived"] = "monitored",
    q: str = Query("", max_length=200),
    offset: int = Query(0, ge=0, le=2**63 - 1),
    limit: int = Query(50, ge=1, le=100),
) -> MonitorChannelPage:
    items, total = MonitorQuery(get_engine()).list_channels(
        active=scope == "monitored", offset=offset, limit=limit, q=q
    )
    return MonitorChannelPage(items=items, total=total)


class AddMonitorChannelBody(Contract):
    url: str = Field(min_length=1, max_length=2048)
    initial_videos: int = Field(default=10, strict=True, ge=0, le=100)


@router.post(
    "/channels",
    status_code=status.HTTP_201_CREATED,
    responses={
        400: {"description": "Invalid channel ID or URL"},
        409: {"description": "Channel already exists"},
    },
)
def add_monitor_channel(body: AddMonitorChannelBody, actor: ActorDep) -> MonitorChannel:
    try:
        target = parse_target(body.url)
    except ValueError:
        target = None
    if target is None or target.kind != TargetKind.CHANNEL:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Enter a YouTube channel ID or a /channel/ URL"
        )
    # ponytail: Ba lịch bắt đầu cùng mức 2 phút; có thể chỉnh riêng sau khi thêm.
    if not register_channel(
        get_engine(), target.id, dict.fromkeys(KINDS, 120), body.initial_videos, datetime.now(VN_TZ)
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "Channel already exists in Monitor")
    audit.log(actor, "monitor.add", target.id, {"initial_videos": body.initial_videos})
    return MonitorChannel(id=target.id, active=True)


@router.get("/channels/{channel_id}", response_model=MonitorChannelDetail)
def get_monitor_channel(channel_id: str) -> MonitorChannelDetail:
    result = MonitorQuery(get_engine()).get_channel(channel_id)
    if result is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "monitor channel not found")
    return MonitorChannelDetail.model_validate(result)


@router.post(
    "/channels/{channel_id}/{action}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={404: {"description": "Monitor channel not found"}},
)
def change_monitor_channel(
    channel_id: str, action: Literal["archive", "restore"], actor: ActorDep
) -> None:
    if not set_channel_active(get_engine(), channel_id, action == "restore", datetime.now(VN_TZ)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "monitor channel not found")
    audit.log(actor, f"monitor.{action}", channel_id, {})


class MonitorIntervalBody(Contract):
    interval_seconds: int = Field(strict=True, ge=1, le=2**31 - 1)


@router.patch(
    "/channels/{channel_id}/schedules/{kind}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={404: {"description": "Monitor schedule not found"}},
)
def change_monitor_interval(
    channel_id: str,
    kind: Literal["new_videos", "comments", "statistics"],
    body: MonitorIntervalBody,
    actor: ActorDep,
) -> None:
    if not update_interval(get_engine(), channel_id, kind, body.interval_seconds):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "monitor schedule not found")
    audit.log(
        actor,
        "monitor.interval",
        channel_id,
        {"kind": kind, "interval_seconds": body.interval_seconds},
    )
