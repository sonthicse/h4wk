from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field

from h4wk.alerts import query, service
from h4wk.api.deps import current_actor
from h4wk.core.config import data_dir
from h4wk.core.db import get_engine
from h4wk.core.types import CaptureTs, Contract, RelPath
from h4wk.evidence.catalog import RunCatalog

router = APIRouter(prefix="/api/alerts", tags=["alerts"])
ActorDep = Annotated[str, Depends(current_actor)]


class DecisionBody(Contract):
    expected_version: int = Field(ge=0)
    status: service.DecisionStatus
    note: str = ""


class FindingBody(Contract):
    expected_version: int = Field(ge=0)
    false_positive: bool


@router.get("")
def list_alerts(
    q: str | None = None,
    status: service.Status | None = None,
    severity: service.Severity | None = None,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    sort: query.AlertSort = "priority",
) -> query.AlertPage:
    return query.list_alerts(q, status, severity, offset, limit, sort)


@router.get("/{video_id}", responses={404: {"description": "Alert not found"}})
def detail(video_id: str) -> service.Alert:
    alert = service.detail(video_id)
    if alert is None:
        raise HTTPException(404, "alert not found")
    return alert


class AlertPreview(Contract):
    capture: CaptureTs
    title: str
    channel: str | None
    thumbnail: RelPath | None


@router.get("/{video_id}/preview")
def preview(video_id: str) -> AlertPreview | None:
    catalog = RunCatalog(get_engine(), data_dir())
    captures = catalog.list_captures(video_id, limit=1, offset=0)
    if not captures:
        return None
    capture = captures[0]["capture"]
    try:
        data = catalog.read_capture(video_id, capture, verify_all=False)
    except ValueError:
        return None
    return AlertPreview(
        capture=capture,
        title=data.video.title,
        channel=data.channel.title if data.channel else None,
        thumbnail=next((image.file for image in data.thumbnails if image.file), None),
    )


@router.post(
    "/{video_id}/decisions",
    responses={404: {"description": "Alert not found"}, 409: {"description": "Alert changed"}},
)
def decide(video_id: str, body: DecisionBody, actor: ActorDep) -> service.Alert:
    try:
        return service.decide(video_id, body.status, actor, body.note, body.expected_version)
    except service.NotFound:
        raise HTTPException(404, "alert not found") from None
    except service.Changed:
        raise HTTPException(409, "alert changed, reload") from None


@router.put(
    "/{video_id}/findings/{key}",
    responses={404: {"description": "Finding not found"}, 409: {"description": "Alert changed"}},
)
def mark(video_id: str, key: str, body: FindingBody, actor: ActorDep) -> service.Alert:
    try:
        return service.mark(video_id, key, body.false_positive, body.expected_version)
    except service.NotFound:
        raise HTTPException(404, "finding not found") from None
    except service.Changed:
        raise HTTPException(409, "alert changed, reload") from None
