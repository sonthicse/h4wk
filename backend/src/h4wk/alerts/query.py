from pydantic import Field
from sqlalchemy import case, func
from sqlmodel import Session, select

from h4wk.alerts.service import AlertFindingRow, AlertRow, Severity, Status, _engine
from h4wk.core.types import Contract


class AlertSummary(Contract):
    video_id: str
    version: int
    status: Status
    severity: Severity | None
    active: bool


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
            func.max(rank).label("severity_rank"),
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
    return AlertDashboard(
        pending=sum(count for status, _, count in counts if status == "pending"),
        by_severity=AlertSeverityCounts(**severity),
    )


def list_alerts(
    q: str | None, status: Status | None, severity: Severity | None, offset: int, limit: int
) -> AlertPage:
    rows = _grouped_alerts()
    filtered = select(rows)
    if q:
        filtered = filtered.where(rows.c.video_id.contains(q, autoescape=True))
    if status:
        filtered = filtered.where(rows.c.status == status)
    if severity:
        filtered = filtered.where(
            rows.c.severity_rank == {"low": 1, "medium": 2, "high": 3, "critical": 4}[severity]
        )
    rows = filtered.subquery()
    with Session(_engine()) as session:
        total = session.exec(select(func.count()).select_from(rows)).one()
        page = session.execute(
            select(rows)
            .order_by(
                case((rows.c.status == "pending", 0), else_=1),
                rows.c.severity_rank.desc(),
                rows.c.video_id,
            )
            .offset(offset)
            .limit(limit)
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
            )
            for r in page
        ],
        total=total,
    )
