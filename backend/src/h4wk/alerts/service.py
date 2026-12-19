import hashlib
import json
from datetime import datetime
from typing import Literal

from pydantic import Field as ContractField
from pydantic import model_validator
from sqlalchemy import Connection, Engine, text
from sqlmodel import Field, Session, SQLModel, select

from h4wk.core.db import get_engine
from h4wk.core.types import VN_TZ, Actor, Contract, VnDatetime

Severity = Literal["low", "medium", "high", "critical"]
Status = Literal["pending", "confirmed", "false_positive", "needs_evidence"]
DecisionStatus = Literal["confirmed", "false_positive", "needs_evidence"]
_ORDER = {name: index for index, name in enumerate(("low", "medium", "high", "critical"))}


class CommentRef(Contract):
    video_id: str = ContractField(min_length=1)
    comment_id: str = ContractField(min_length=1)
    version: str = ContractField(min_length=1)
    kind: Literal["monitor", "run"]
    parent_id: str | None = None
    parent_version: int | None = ContractField(default=None, ge=1, le=2**63 - 1)

    @model_validator(mode="after")
    def _version(self):
        if self.kind == "monitor" and not (
            self.version.isascii()
            and self.version.isdecimal()
            and self.version[0] != "0"
            and len(self.version) <= 19
            and int(self.version) <= 2**63 - 1
        ):
            raise ValueError("Invalid Monitor comment version")
        if self.kind == "run" and not self.version.startswith("r_"):
            raise ValueError("Invalid comment snapshot run")
        return self


class FindingInput(Contract):
    source_kind: str
    source_id: str
    location: str
    content: str
    entity: str | None
    category: str
    severity: Severity
    quote: str | None = None
    comment_ref: CommentRef | None = None
    run_id: str | None = None

    @property
    def key(self) -> str:
        identity = [
            self.source_kind,
            self.source_id,
            self.location,
            self.content,
            self.entity,
            self.category,
        ]
        return hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode("utf-8")).hexdigest()


class FindingView(Contract):
    key: str
    finding: FindingInput
    false_positive: bool


class Decision(Contract):
    status: DecisionStatus
    by: Actor
    at: VnDatetime
    note: str
    severity: Severity | None


class Alert(Contract):
    video_id: str
    version: int
    status: Status
    severity: Severity | None
    active: bool
    findings: list[FindingView]
    decisions: list[Decision]


class AlertRow(SQLModel, table=True):
    __tablename__ = "alerts_v2"
    video_id: str = Field(primary_key=True)
    version: int = 0
    status: str = "pending"
    reviewed_severity: str | None = None


class CleanVideoVersionRow(SQLModel, table=True):
    __tablename__ = "alert_clean_versions_v2"
    video_id: str = Field(primary_key=True)
    version: int


class AlertFindingRow(SQLModel, table=True):
    __tablename__ = "alert_findings_v2"
    video_id: str = Field(primary_key=True)
    key: str = Field(primary_key=True)
    data: str
    false_positive: bool = False
    active: bool = True


class AlertDecisionRow(SQLModel, table=True):
    __tablename__ = "alert_decisions_v2"
    id: int | None = Field(default=None, primary_key=True)
    video_id: str = Field(index=True)
    data: str


class Changed(Exception):
    """Phiên bản đã thay đổi; API ánh xạ thành HTTP 409."""


class NotFound(Exception):
    pass


def _engine():
    engine = get_engine()
    ensure_schema(engine)
    return engine


def ensure_schema(engine: Engine) -> None:
    # Engine có thể đã được tạo trước khi module này được import.
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        for table in (
            AlertRow.__table__,
            CleanVideoVersionRow.__table__,
            AlertFindingRow.__table__,
            AlertDecisionRow.__table__,
        ):
            table.create(conn, checkfirst=True)


def _lock(session: Session) -> None:
    session.exec(text("BEGIN IMMEDIATE"))


def _row(session: Session, video_id: str, version: int) -> AlertRow | None:
    row = session.get(AlertRow, video_id)
    clean = session.get(CleanVideoVersionRow, video_id) if row is None else None
    if (row.version if row else clean.version if clean else 0) != version:
        raise Changed(video_id)
    return row


def _view(session: Session, row: AlertRow) -> Alert:
    findings = session.exec(
        select(AlertFindingRow)
        .where(
            AlertFindingRow.video_id == row.video_id,
            AlertFindingRow.active == True,  # noqa: E712
        )
        .order_by(AlertFindingRow.key)
    ).all()
    views = [
        FindingView(
            key=f.key,
            finding=FindingInput.model_validate_json(f.data),
            false_positive=f.false_positive,
        )
        for f in findings
    ]
    severity = max(
        (f.finding.severity for f in views if not f.false_positive), key=_ORDER.get, default=None
    )
    history = session.exec(
        select(AlertDecisionRow)
        .where(AlertDecisionRow.video_id == row.video_id)
        .order_by(AlertDecisionRow.id)
    ).all()
    return Alert(
        video_id=row.video_id,
        version=row.version,
        status=row.status,
        severity=severity,
        active=bool(views),
        findings=views,
        decisions=[Decision.model_validate_json(d.data) for d in history],
    )


def current_version(video_id: str) -> int:
    with Session(_engine()) as session:
        row = session.get(AlertRow, video_id)
        clean = session.get(CleanVideoVersionRow, video_id) if row is None else None
        return row.version if row else clean.version if clean else 0


def version_in(conn: Connection, video_id: str) -> int:
    with Session(bind=conn) as session:
        row = session.get(AlertRow, video_id)
        clean = session.get(CleanVideoVersionRow, video_id) if row is None else None
        return row.version if row else clean.version if clean else 0


def apply_comment(
    conn: Connection,
    video_id: str,
    comment_id: str,
    findings: list[FindingInput],
    expected_version: int,
) -> None:
    """Thay kết quả một bình luận trong giao dịch do bên gọi quản lý."""
    inputs = {f.key: f for f in findings}
    if len(inputs) != len(findings) or any(
        f.source_kind != "comment" or f.source_id != comment_id for f in findings
    ):
        raise ValueError("Invalid comment findings")
    with Session(bind=conn) as session:
        row = _row(session, video_id, expected_version)
        if row is None:
            clean = session.get(CleanVideoVersionRow, video_id)
            if not findings:
                if clean is None:
                    clean = CleanVideoVersionRow(video_id=video_id, version=0)
                clean.version += 1
                session.add(clean)
                session.flush()
                return
            row = AlertRow(video_id=video_id, version=expected_version)
            session.add(row)
            if clean is not None:
                session.delete(clean)
        existing = {
            f.key: f
            for f in session.exec(
                select(AlertFindingRow).where(AlertFindingRow.video_id == video_id)
            ).all()
        }
        for key, old in existing.items():
            source = FindingInput.model_validate_json(old.data)
            if (
                source.source_kind == "comment"
                and source.source_id == comment_id
                and key not in inputs
            ):
                old.active = False
                session.add(old)
        new_severities = []
        for key, finding in inputs.items():
            old = existing.get(key)
            if old is None:
                old = AlertFindingRow(video_id=video_id, key=key, data=finding.model_dump_json())
                new_severities.append(finding.severity)
            else:
                if not old.active:
                    new_severities.append(finding.severity)
                old.active = True
                old.data = finding.model_dump_json()
            session.add(old)
        if row.status != "pending" and any(
            row.reviewed_severity is None or _ORDER[s] > _ORDER[row.reviewed_severity]
            for s in new_severities
        ):
            row.status = "pending"
        row.version += 1
        session.add(row)
        session.flush()


def detail(video_id: str) -> Alert | None:
    with Session(_engine()) as session:
        row = session.get(AlertRow, video_id)
        return _view(session, row) if row else None


def apply(
    video_id: str, findings: list[FindingInput], expected_version: int, complete: bool
) -> Alert | None:
    with _engine().begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        return apply_in(conn, video_id, findings, expected_version, complete=complete)


def apply_in(
    conn: Connection,
    video_id: str,
    findings: list[FindingInput],
    expected_version: int,
    *,
    complete: bool,
) -> Alert | None:
    """Áp dụng kết quả trong giao dịch ghi do bên gọi quản lý."""
    inputs = {f.key: f for f in findings}
    if len(inputs) != len(findings):
        raise ValueError("Duplicate finding identity")
    with Session(bind=conn) as session:
        row = _row(session, video_id, expected_version)
        if row is None:
            clean = session.get(CleanVideoVersionRow, video_id)
            if not findings:
                if clean is None:
                    clean = CleanVideoVersionRow(video_id=video_id, version=0)
                clean.version += 1
                session.add(clean)
                session.flush()
                return None
            row = AlertRow(video_id=video_id, version=expected_version)
            session.add(row)
            if clean is not None:
                session.delete(clean)
        existing = {
            f.key: f
            for f in session.exec(
                select(AlertFindingRow).where(AlertFindingRow.video_id == video_id)
            ).all()
        }
        new_severities = []
        if complete:
            for key, old in existing.items():
                if key not in inputs:
                    old.active = False
                    session.add(old)
        for key, finding in inputs.items():
            old = existing.get(key)
            if old is None:
                old = AlertFindingRow(video_id=video_id, key=key, data=finding.model_dump_json())
                new_severities.append(finding.severity)
            else:
                if not old.active:
                    new_severities.append(finding.severity)
                old.active = True
                old.data = finding.model_dump_json()
            session.add(old)
        if row.status != "pending" and any(
            row.reviewed_severity is None or _ORDER[s] > _ORDER[row.reviewed_severity]
            for s in new_severities
        ):
            row.status = "pending"
        row.version += 1
        session.add(row)
        session.flush()
        return _view(session, row)


def decide(
    video_id: str, status: DecisionStatus, actor: str, note: str, expected_version: int
) -> Alert:
    with Session(_engine()) as session:
        _lock(session)
        row = _row(session, video_id, expected_version)
        if row is None:
            raise NotFound(video_id)
        before = _view(session, row)
        decision = Decision(
            status=status, by=actor, note=note, at=datetime.now(VN_TZ), severity=before.severity
        )
        if status == "false_positive":
            for finding in session.exec(
                select(AlertFindingRow).where(
                    AlertFindingRow.video_id == video_id,
                    AlertFindingRow.active == True,  # noqa: E712
                )
            ):
                finding.false_positive = True
                session.add(finding)
        row.status = status
        if before.severity is not None:
            row.reviewed_severity = before.severity
        row.version += 1
        session.add(row)
        session.add(AlertDecisionRow(video_id=video_id, data=decision.model_dump_json()))
        session.flush()
        result = _view(session, row)
        session.commit()
        return result


def mark(video_id: str, key: str, false_positive: bool, expected_version: int) -> Alert:
    with Session(_engine()) as session:
        _lock(session)
        row = _row(session, video_id, expected_version)
        finding = session.get(AlertFindingRow, (video_id, key))
        if row is None or finding is None or not finding.active:
            raise NotFound(key)
        finding.false_positive = false_positive
        row.version += 1
        session.add(finding)
        session.add(row)
        session.flush()
        result = _view(session, row)
        session.commit()
        return result
