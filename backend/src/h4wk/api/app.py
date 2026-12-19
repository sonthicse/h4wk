from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response

from h4wk.api import (
    alerts,
    captures,
    dashboard,
    entities,
    jobs,
    monitor,
    settings,
    videos,
)
from h4wk.api import auth as auth_api
from h4wk.core import audit, auth
from h4wk.core.config import config_dir, data_dir
from h4wk.core.workspace import init_workspace
from h4wk.jobs import worker
from h4wk.jobs.worker import QUEUES


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    auth.account()
    init_workspace(data_dir(), config_dir())
    procs = worker.start()
    app.state.workers = dict(zip(QUEUES, procs, strict=False))
    try:
        yield
    finally:
        try:
            worker.stop(procs)
        finally:
            app.state.workers = {}


app = FastAPI(title="h4wk", lifespan=_lifespan)
app.include_router(auth_api.router)
app.include_router(alerts.router)
app.include_router(entities.router)
app.include_router(jobs.router)
app.include_router(monitor.router)
app.include_router(videos.router)
app.include_router(videos.catalog_router)
app.include_router(captures.router)
app.include_router(dashboard.router)
app.include_router(settings.router)

PUBLIC_PATHS = {"/api/health"}
PUBLIC_PREFIXES = ("/api/auth/",)


@app.middleware("http")
async def _require_login(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    path = request.url.path
    if path.startswith("/api/") and not (path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)):
        username = auth.session_user(request.cookies.get(auth.SESSION_COOKIE))
        if username is None:
            return JSONResponse({"detail": "not logged in"}, status_code=401)
        request.state.username = username
    return await call_next(request)


WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


@app.exception_handler(RequestValidationError)
async def _audit_invalid_write(request: Request, exc: RequestValidationError) -> Response:
    if request.method in WRITE_METHODS:
        audit.log(
            f"user:{getattr(request.state, 'username', '?')}",
            "request.invalid",
            f"{request.method} {request.url.path}",
            {"errors": len(exc.errors())},
            status="error",
        )
    return await request_validation_exception_handler(request, exc)


@app.get("/api/health", responses={503: {"description": "Background worker stopped"}})
def health(request: Request) -> dict[str, str]:
    stopped = [
        queue
        for queue, proc in getattr(request.app.state, "workers", {}).items()
        if proc.poll() is not None
    ]
    if stopped:
        raise HTTPException(503, f"Background worker stopped: {', '.join(stopped)}")
    return {"status": "ok"}
