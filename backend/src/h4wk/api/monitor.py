from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import Field

from h4wk.api.alerts import ActorDep
from h4wk.core import audit
from h4wk.core.db import get_engine
from h4wk.core.types import VN_TZ, Contract, VnDatetime
from h4wk.monitor.query import MonitorQuery
from h4wk.monitor.schedule import update_interval
from h4wk.monitor.sync import set_channel_active

router = APIRouter(prefix="/api/monitor", tags=["monitor"])


class MonitorChannel(Contract):
    id: str
    active: bool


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


class MonitorChannelDetail(Contract):
    id: str
    active: bool
    schedules: list[MonitorSchedule]
    subscribers: MonitorSubscribers | None


@router.get("/channels", response_model=MonitorChannelPage)
def list_monitor_channels(
    scope: Literal["monitored", "archived"] = "monitored",
    offset: int = Query(0, ge=0, le=2**63 - 1),
    limit: int = Query(50, ge=1, le=100),
) -> MonitorChannelPage:
    items, total = MonitorQuery(get_engine()).list_channels(
        active=scope == "monitored", offset=offset, limit=limit
    )
    return MonitorChannelPage(items=items, total=total)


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
