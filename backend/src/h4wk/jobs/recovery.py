import logging
from datetime import datetime
from typing import Literal

from sqlalchemy import update
from sqlmodel import Session, select

from h4wk.core import audit
from h4wk.core.db import JobRow, get_engine
from h4wk.core.types import VN_TZ

Task = Literal["collect", "media", "analyze"]
QUEUE_TASKS: dict[str, set[str]] = {"default": {"collect", "analyze"}, "gpu": {"media"}}


def next_task(job: JobRow) -> Task:
    if job.step in (None, "collect"):
        return "media" if job.capture else "collect"
    if job.step == "analyze":
        return "analyze"
    return "analyze" if job.progress >= 70 else "media"


def recover(queue: Literal["default", "gpu"]) -> list[str]:
    from h4wk.jobs import pipeline

    with Session(get_engine()) as s:
        jobs = s.exec(select(JobRow).where(JobRow.status.in_(("queued", "running")))).all()
    started = {"collect": pipeline.collect, "media": pipeline.media, "analyze": pipeline.analyze}
    recovered = []
    for job in jobs:
        if job.trigger.startswith("system:watchlist:") or job.operation not in {
            "collect",
            "recollect",
            "analyze",
            "reanalyze",
        }:
            logging.getLogger(__name__).warning(
                "Skipping unfinished job with unknown operation: %s", job.id
            )
            continue
        task = next_task(job)
        if task not in QUEUE_TASKS[queue]:
            continue
        with pipeline.job_lock(job.id) as acquired:
            if not acquired:
                continue
            with Session(get_engine()) as s:
                res = s.execute(
                    update(JobRow)  # type: ignore[arg-type]
                    .where(
                        JobRow.id == job.id, JobRow.status == job.status, JobRow.step == job.step
                    )
                    .values(status="queued", step=task, updated_at=datetime.now(VN_TZ))
                )
                s.commit()
        if res.rowcount != 1:
            continue
        audit.log("system:recovery", "job.recover", job.id, {"task": task, "step": job.step})
        target = started[task]
        if task == "analyze" and job.operation == "reanalyze":
            target = pipeline.reanalyze
        target(job.id)
        recovered.append(job.id)
    return recovered
