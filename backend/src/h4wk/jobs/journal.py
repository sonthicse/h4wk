from datetime import datetime
from typing import Literal, get_args

from sqlalchemy import Engine, text
from sqlmodel import Session

from h4wk.core.db import JobRow, as_aware
from h4wk.core.types import VN_TZ, Contract, NonNegInt, VnDatetime

Step = Literal["collect", "media", "analyze", "reanalyze"]
State = Literal["started", "completed", "retry", "failed"]
Provider = Literal["youtube_api", "ytdlp", "supadata", "transcriptapi", "apify", "jev", "onejev"]
ErrorCode = Literal[
    "timeout",
    "rate_limited",
    "quota_exceeded",
    "provider_unavailable",
    "invalid_response",
    "unknown",
]


class JobStepEvent(Contract):
    id: NonNegInt
    job_id: str
    step: Step
    state: State
    provider: Provider | None
    error_code: ErrorCode | None
    at: VnDatetime


_STEPS = frozenset(get_args(Step))
_STATES = frozenset(get_args(State))
_PROVIDERS = frozenset(get_args(Provider))
_ERRORS = frozenset(get_args(ErrorCode))


def _ensure_table(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE IF NOT EXISTS job_step_events ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL, "
                "step TEXT NOT NULL, state TEXT NOT NULL, provider TEXT, error_code TEXT, "
                "at TEXT NOT NULL, FOREIGN KEY(job_id) REFERENCES jobs(id))"
            )
        )
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_job_step_events_job_id_id "
                "ON job_step_events(job_id, id)"
            )
        )


def append_event(
    engine: Engine,
    job_id: str,
    step: Step,
    state: State,
    *,
    provider: Provider | None = None,
    error_code: ErrorCode | None = None,
    at: datetime | None = None,
) -> int:
    if not isinstance(job_id, str) or not job_id or len(job_id) > 128:
        raise ValueError("Invalid job id")
    if step not in _STEPS or state not in _STATES:
        raise ValueError("Invalid job event step or state")
    if provider is not None and provider not in _PROVIDERS:
        raise ValueError("Invalid provider")
    if error_code is not None and error_code not in _ERRORS:
        raise ValueError("Invalid error code")
    if at is not None and (at.tzinfo is None or at.utcoffset() is None):
        raise ValueError("Event timestamp must be timezone-aware")
    timestamp = as_aware(at or datetime.now(VN_TZ)).isoformat()
    _ensure_table(engine)
    with Session(engine) as session:
        if session.get(JobRow, job_id) is None:
            raise ValueError("Unknown job")
        result = session.connection().execute(
            text(
                "INSERT INTO job_step_events(job_id, step, state, provider, error_code, at) "
                "VALUES (:job_id, :step, :state, :provider, :error_code, :at)"
            ),
            {
                "job_id": job_id,
                "step": step,
                "state": state,
                "provider": provider,
                "error_code": error_code,
                "at": timestamp,
            },
        )
        event_id = result.lastrowid
        session.commit()
    if event_id is None:
        raise RuntimeError("Job event insert did not return an id")
    return int(event_id)


def list_events(
    engine: Engine,
    job_id: str,
    *,
    limit: int = 50,
    before_id: int | None = None,
    view: Literal["tasks", "logs", "errors"] = "logs",
) -> list[dict[str, object]]:
    if not isinstance(job_id, str) or not job_id or len(job_id) > 128:
        raise ValueError("Invalid job id")
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 500:
        raise ValueError("Limit must be between 1 and 500")
    if before_id is not None and (
        not isinstance(before_id, int)
        or isinstance(before_id, bool)
        or not 1 <= before_id <= 2**63 - 1
    ):
        raise ValueError("Invalid cursor")
    _ensure_table(engine)
    condition = "job_id = :job_id"
    if view == "tasks":
        condition += " AND provider IS NULL AND state != 'retry'"
    elif view == "errors":
        condition += " AND (state IN ('failed', 'retry') OR error_code IS NOT NULL)"
    elif view != "logs":
        raise ValueError("Invalid job event view")
    params: dict[str, object] = {"job_id": job_id, "limit": limit}
    if before_id is not None:
        condition += " AND id < :before_id"
        params["before_id"] = before_id
    with engine.connect() as connection:
        rows = (
            connection.execute(
                text(
                    f"SELECT id, job_id, step, state, provider, error_code, at "
                    f"FROM job_step_events WHERE {condition} ORDER BY id DESC LIMIT :limit"
                ),
                params,
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]
