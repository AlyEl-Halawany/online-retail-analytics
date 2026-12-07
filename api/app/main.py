"""The application factory.

    uvicorn api.app.main:create_app --factory

Everything the app needs is built here and hung off ``app.state``: the state
store, the admission guard and its kill switch. Nothing is imported as a module
global, so a test can build an app against a temporary database and two apps can
exist in one process without sharing a connection.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from api.db.store import connect
from api.guard.admission import Admission, KillSwitch
from api.repositories import jobs as jobs_repo
from api.repositories import ops as ops_repo
from api.settings import Settings

from . import errors
from .deps import AppState, new_request_id, utcnow
from .routes import audit as audit_routes
from .routes import (
    admin,
    audiences,
    auth_routes,
    customers,
    jobs,
    models,
    ops,
    segments,
    watchlists,
)

LOG = logging.getLogger("api")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    db = connect(settings)

    kill_switch = KillSwitch(
        read=lambda: ops_repo.get_setting(db, ops_repo.SETTING_KILL_SWITCH),
        ttl_seconds=5.0,
    )
    admission = Admission(
        kill_switch=kill_switch,
        count_jobs=lambda role, user_id: jobs_repo.count_inflight(db, user_id=user_id),
    )
    state = AppState(settings=settings, db=db, admission=admission, started_at=utcnow())

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if settings.embedded_worker:
            from worker.runner import embedded_runner

            runner, stop, thread = embedded_runner(db, settings)
            thread.start()
            LOG.warning("embedded worker started (no Postgres: one writer, one process)")
            try:
                yield
            finally:
                stop.set()
        else:
            yield
        db.close()

    app = FastAPI(
        title="Retail customer intelligence API",
        version=state.version,
        description=(
            "Single-tenant customer intelligence: precomputed read models on the "
            "request path, a guarded analytical lane, a durable job ledger and an "
            "append-only audit log."
        ),
        lifespan=lifespan,
    )
    app.state.app_state = state

    @app.middleware("http")
    async def _request_id(request, call_next):
        request.state.request_id = request.headers.get("x-request-id") or new_request_id()
        response = await call_next(request)
        response.headers["X-Request-Id"] = request.state.request_id
        return response

    errors.install(app)
    app.include_router(auth_routes.router)
    app.include_router(customers.router)
    app.include_router(segments.router)
    app.include_router(jobs.router)
    app.include_router(audit_routes.router)
    app.include_router(ops.router)
    app.include_router(audiences.router)
    app.include_router(watchlists.router)
    app.include_router(admin.router)
    app.include_router(models.router)
    return app
