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


def list_alerts(
    q: str | None, status: Status | None, severity: Severity | None, offset: int, limit: int
) -> AlertPage:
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
    if q:
        grouped = grouped.where(AlertRow.video_id.contains(q, autoescape=True))
    if status:
        grouped = grouped.where(AlertRow.status == status)
    if severity:
        grouped = grouped.having(
            func.max(rank) == {"low": 1, "medium": 2, "high": 3, "critical": 4}[severity]
        )
    rows = grouped.subquery()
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
