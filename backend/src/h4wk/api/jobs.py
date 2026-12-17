import fcntl
import hashlib
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import delete, func
from sqlalchemy.dialects.sqlite import insert
from sqlmodel import Field, Session, SQLModel, select

from h4wk.analysis.models import Finding
from h4wk.api.deps import current_actor
from h4wk.collectors.models import CollectLevel
from h4wk.collectors.targets import TargetKind, parse_target
from h4wk.core import audit
from h4wk.core.db import JobRow, as_aware, get_session
from h4wk.core.ids import new_ulid
from h4wk.core.types import Contract
from h4wk.evidence.models import Manifest
from h4wk.jobs import journal, pipeline

router = APIRouter(tags=["jobs"])
SessionDep = Annotated[Session, Depends(get_session)]
ActorDep = Annotated[str, Depends(current_actor)]


class PlaylistAttempt(SQLModel, table=True):
    __tablename__ = "playlist_attempt"
    actor: str = Field(primary_key=True)
    playlist_id: str = Field(primary_key=True)
    collection_id: str


def _playlist_attempt(actor: str, playlist_id: str) -> str:
    engine = pipeline.get_engine()
    PlaylistAttempt.__table__.create(engine, checkfirst=True)
    with Session(engine) as session:
        statement = (
            insert(PlaylistAttempt)
            .values(actor=actor, playlist_id=playlist_id, collection_id=f"playlist:{new_ulid()}")
            .on_conflict_do_update(
                index_elements=["actor", "playlist_id"],
                set_={"collection_id": PlaylistAttempt.collection_id},
            )
            .returning(PlaylistAttempt.collection_id)
        )
        collection_id = session.execute(statement).scalar_one()
        session.commit()
        return collection_id


def _finish_playlist_attempt(actor: str, playlist_id: str, collection_id: str) -> None:
    with Session(pipeline.get_engine()) as session:
        session.execute(
            delete(PlaylistAttempt).where(
                PlaylistAttempt.actor == actor,
                PlaylistAttempt.playlist_id == playlist_id,
                PlaylistAttempt.collection_id == collection_id,
            )
        )
        session.commit()


class CollectBody(BaseModel):
    url: str
    level: CollectLevel = CollectLevel.FULL
    force: bool = False


class Job(BaseModel):
    id: str
    target: str
    video_id: str
    level: str
    trigger: str
    status: str
    step: str | None
    progress: int
    capture: str | None
    run_id: str | None
    error: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, row: JobRow) -> "Job":
        data = row.model_dump()
        data["created_at"] = as_aware(row.created_at)
        data["updated_at"] = as_aware(row.updated_at)
        return cls.model_validate(data)


@contextmanager
def _playlist_lock(actor: str, playlist_id: str) -> Iterator[None]:
    digest = hashlib.sha256(f"{actor}\0{playlist_id}".encode()).hexdigest()
    path = pipeline.data_dir() / "locks" / f"playlist-{digest}.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Playlist collection is already in progress"
            ) from None
        yield


@router.post(
    "/api/collect",
    status_code=status.HTTP_202_ACCEPTED,
    responses={409: {"description": "Playlist collection is already in progress"}},
)
def collect(
    body: CollectBody,
    actor: ActorDep,
    idempotency_key: Annotated[str | None, Header(min_length=1, max_length=200)] = None,
) -> list[Job]:

    def reject(code: int, msg: str) -> HTTPException:
        audit.log(actor, "job.create", body.url, {"error": msg}, status="error")
        return HTTPException(code, msg)

    try:
        target = parse_target(body.url)
    except ValueError as e:
        raise reject(400, str(e)) from None
    if target.kind == TargetKind.PLAYLIST:
        with _playlist_lock(actor, target.id):
            return _collect_target(body, actor, target, idempotency_key, reject)
    return _collect_target(body, actor, target, idempotency_key, reject)


def _collect_target(body, actor, target, idempotency_key, reject):
    collection_id: str | None = None
    if target.kind == TargetKind.VIDEO:
        videos = [(target.url, target.id)]
        extra: dict[str, str] = {}
    elif target.kind == TargetKind.PLAYLIST:
        try:
            if idempotency_key is None:
                collection_id = _playlist_attempt(actor, target.id)
            else:
                identity = hashlib.sha256(
                    f"{actor}\0{target.id}\0{idempotency_key}".encode()
                ).hexdigest()
                collection_id = f"playlist:{identity}"
            ids = pipeline.playlist_video_ids(target.id, collection_id=collection_id)
        except Exception as e:
            raise reject(502, f"could not list playlist videos: {e}") from None
        if not ids:
            raise reject(400, "playlist has no videos")
        videos = [(parse_target(i).url, i) for i in ids]
        extra = {"playlist": target.id}
    else:
        raise reject(
            400,
            f"collecting a {target.kind} is not supported here; add the channel to the watchlist",
        )
    jobs = []
    for url, video_id in videos:
        if collection_id:
            job = pipeline.create_job(
                url, video_id, body.level, body.force, actor, collection_id=collection_id
            )
            if pipeline.dispatch_playlist_job(collection_id, video_id, job.id):
                audit.log(actor, "job.create", job.id, {"url": url, "level": body.level, **extra})
        else:
            job = pipeline.create_job(url, video_id, body.level, body.force, actor)
            audit.log(actor, "job.create", job.id, {"url": url, "level": body.level, **extra})
            pipeline.start(job.id)
        with Session(pipeline.get_engine()) as s:
            row = s.get(JobRow, job.id)
            assert row is not None
            jobs.append(Job.of(row))
    if collection_id and idempotency_key is None:
        _finish_playlist_attempt(actor, target.id, collection_id)
    return jobs


class ReanalyzeBody(BaseModel):
    video_ids: list[str] | None = None


@router.post("/api/reanalyze", status_code=status.HTTP_202_ACCEPTED)
def reanalyze(body: ReanalyzeBody, actor: ActorDep, session: SessionDep) -> list[Job]:
    root = pipeline.data_dir() / "videos"
    ids = body.video_ids
    if ids is None:
        ids = sorted(p.name for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
    jobs = []
    for video_id in ids:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", video_id):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"invalid video id: {video_id}")
        cap = pipeline.prepared_capture(video_id)
        if cap is None:
            if body.video_ids is not None:
                error = {"error": "no prepared capture"}
                audit.log(actor, "job.reanalyze", video_id, error, status="error")
                raise HTTPException(
                    status.HTTP_409_CONFLICT, f"video {video_id} has no processed capture yet"
                )
            continue
        manifest = (root / video_id / "captures" / cap / "manifest.json").read_bytes()
        level = Manifest.model_validate_json(manifest).level
        job = pipeline.create_reanalyze_job(video_id, cap, level, actor)
        audit.log(actor, "job.reanalyze", job.id, {"video_id": video_id, "capture": cap})
        row = session.get(JobRow, job.id)
        assert row is not None
        session.refresh(row)
        jobs.append(Job.of(row))
    return jobs


@router.get("/api/jobs")
def list_jobs(session: SessionDep) -> list[Job]:
    q = select(JobRow).order_by(JobRow.created_at.desc())  # type: ignore[union-attr]
    return [Job.of(r) for r in session.exec(q).all()]


class JobPage(Contract):
    items: list[Job]
    total: Annotated[int, Field(ge=0)]


@router.get("/api/jobs/page")
def list_jobs_page(
    session: SessionDep,
    scope: Literal["active", "history", "all"] = "all",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> JobPage:
    active = JobRow.status.in_(("waiting", "queued", "running"))  # type: ignore[union-attr]
    filters = [active if scope == "active" else ~active] if scope != "all" else []
    total = session.exec(select(func.count()).select_from(JobRow).where(*filters)).one()
    if offset >= total:
        return JobPage(items=[], total=total)
    query = (
        select(JobRow)
        .where(*filters)
        .order_by(JobRow.created_at.desc(), JobRow.id.desc())  # type: ignore[union-attr]
        .offset(offset)
        .limit(limit)
    )
    return JobPage(items=[Job.of(row) for row in session.exec(query).all()], total=total)


@router.get("/api/jobs/{job_id}")
def get_job(job_id: str, session: SessionDep) -> Job:
    row = session.get(JobRow, job_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "job not found")
    return Job.of(row)


class JobEventPage(Contract):
    items: list[journal.JobStepEvent]
    next_before_id: int | None


@router.get("/api/jobs/{job_id}/events", responses={404: {"description": "Job not found"}})
def get_job_events(
    job_id: Annotated[str, Field(min_length=1, max_length=128)],
    session: SessionDep,
    view: Literal["tasks", "logs", "errors"] = "logs",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    before_id: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
) -> JobEventPage:
    if session.get(JobRow, job_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "job not found")
    rows = journal.list_events(
        pipeline.get_engine(), job_id, limit=limit + 1, before_id=before_id, view=view
    )
    items = [journal.JobStepEvent.model_validate(row) for row in rows[:limit]]
    return JobEventPage(items=items, next_before_id=items[-1].id if len(rows) > limit else None)


@router.get("/api/findings")
def findings(latest_only: bool = False) -> list[Finding]:
    return pipeline.latest_findings(latest_only)
