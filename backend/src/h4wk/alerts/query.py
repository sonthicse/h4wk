from typing import Literal

from pydantic import Field
from sqlalchemy import case, column, func, literal_column, or_, table
from sqlmodel import Session, select

from h4wk.alerts.service import AlertFindingRow, AlertRow, Severity, Status, _engine
from h4wk.core.config import data_dir
from h4wk.core.types import Contract, NonNegInt, VnDatetime
from h4wk.evidence.catalog import RunCatalog

AlertSort = Literal["priority", "newest", "recent"]


class AlertSummary(Contract):
    video_id: str
    version: int
    status: Status
    severity: Severity | None
    active: bool
    title: str | None = None
    published_at: VnDatetime | None = None
    finding_count: NonNegInt = 0


class AlertPage(Contract):
    items: list[AlertSummary]
    total: int


class AlertSeverityCounts(Contract):
    low: int = Field(ge=0)
    medium: int = Field(ge=0)
    high: int = Field(ge=0)
    critical: int = Field(ge=0)


class AlertDashboard(Contract):
    pending: int = Field(ge=0)
    by_severity: AlertSeverityCounts
    by_status: dict[Status, int]


def _grouped_alerts():
    rank = case(
        (AlertFindingRow.false_positive == True, 0),  # noqa: E712
        (func.json_extract(AlertFindingRow.data, "$.severity") == "critical", 4),
        (func.json_extract(AlertFindingRow.data, "$.severity") == "high", 3),
        (func.json_extract(AlertFindingRow.data, "$.severity") == "medium", 2),
        (func.json_extract(AlertFindingRow.data, "$.severity") == "low", 1),
        else_=0,
    )
    grouped = (
        select(
            AlertRow.video_id.label("video_id"),
            AlertRow.version.label("version"),
            AlertRow.status.label("status"),
            literal_column("alerts_v2.rowid").label("created_order"),
            func.max(rank).label("severity_rank"),
            func.count().label("finding_count"),
        )
        .join(AlertFindingRow, AlertFindingRow.video_id == AlertRow.video_id)
        .where(AlertFindingRow.active == True)  # noqa: E712
        .group_by(AlertRow.video_id, AlertRow.version, AlertRow.status)
    )
    return grouped.subquery()


def dashboard_alerts() -> AlertDashboard:
    rows = _grouped_alerts()
    with Session(_engine()) as session:
        counts = session.execute(
            select(rows.c.status, rows.c.severity_rank, func.count()).group_by(
                rows.c.status, rows.c.severity_rank
            )
        ).all()
    severity = {
        name: sum(count for _, rank, count in counts if rank == index)
        for index, name in enumerate(("low", "medium", "high", "critical"), 1)
    }
    statuses: tuple[Status, ...] = ("pending", "confirmed", "false_positive", "needs_evidence")
    by_status = {
        name: sum(count for status, _, count in counts if status == name) for name in statuses
    }
    return AlertDashboard(
        pending=by_status["pending"],
        by_severity=AlertSeverityCounts(**severity),
        by_status=by_status,
    )


def list_alerts(
    q: str | None,
    status: Status | None,
    severity: Severity | None,
    offset: int,
    limit: int,
    sort: AlertSort = "priority",
) -> AlertPage:
    rows = _grouped_alerts()
    engine = _engine()
    RunCatalog(engine, data_dir())
    videos = table("catalog_videos", column("id"), column("title"), column("published_at"))
    filtered = select(rows, videos.c.title, videos.c.published_at).outerjoin(
        videos, videos.c.id == rows.c.video_id
    )
    if q:
        filtered = filtered.where(
            or_(
                rows.c.video_id.icontains(q, autoescape=True),
                videos.c.title.icontains(q, autoescape=True),
            )
        )
    if status:
        filtered = filtered.where(rows.c.status == status)
    if severity:
        filtered = filtered.where(
            rows.c.severity_rank == {"low": 1, "medium": 2, "high": 3, "critical": 4}[severity]
        )
    rows = filtered.subquery()
    if sort == "recent":
        order = (rows.c.created_order.desc(),)
    elif sort == "newest":
        order = (rows.c.published_at.desc(),)
    else:
        order = (case((rows.c.status == "pending", 0), else_=1), rows.c.severity_rank.desc())
    with Session(engine) as session:
        total = session.exec(select(func.count()).select_from(rows)).one()
        page = session.execute(
            select(rows).order_by(*order, rows.c.video_id).offset(offset).limit(limit)
        ).all()
    names = {0: None, 1: "low", 2: "medium", 3: "high", 4: "critical"}
    return AlertPage(
        items=[
            AlertSummary(
                video_id=r.video_id,
                version=r.version,
                status=r.status,
                severity=names[r.severity_rank],
                active=True,
                title=r.title,
                published_at=r.published_at,
                finding_count=r.finding_count,
            )
            for r in page
        ],
        total=total,
    )
