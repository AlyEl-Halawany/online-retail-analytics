"""Job submission and the ledger endpoints.

Submitting is where a caller reaches the analytical lane, so it is the endpoint
with the most to check: the action, the job kind, the shape of the request, and
whether the caller already has its quota of jobs in flight. All four checks
happen before a row is written, and each failure has its own answer: 403 for
"not allowed", 422 for "wrong request", 429 for "too many in flight".

Reading the ledger is what the on-call engineer uses. ``GET /jobs/{id}`` returns
the row, its transition history and its log tail; ``GET /jobs/dead-letter``
returns what needs attention, with the command that reruns each one.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field

from api.guard.limits import limits_for
from api.repositories import jobs as jobs_repo
from auth.policy import PermissionDenied, authorize_job
from auth.roles import Action, Principal, Role

from ..deps import AppState, audit_sink, get_state, require
from ..schemas import Job, JobAccepted, JobDetail, JobEvent, JobList, LogLine

router = APIRouter(tags=["jobs"])

NO_DATA = {"x-data-level": "none"}

JobKind = Literal["rescore", "cohort", "export_audience", "quality_sweep", "train_model"]

#: Kinds that cannot run without an as_of: they are defined against a snapshot.
KINDS_REQUIRING_AS_OF = {"rescore", "cohort", "export_audience"}

RERUN_COMMAND = "python -m worker --once --job-id {job_id}"


class JobSubmit(BaseModel):
    kind: JobKind
    as_of: date | None = Field(None, description="the snapshot the job works against")
    payload: dict = Field(default_factory=dict)
    idempotency_key: str | None = Field(
        None,
        description=(
            "Repeat the same key and the same job is returned instead of a second one. "
            "This is how a retried HTTP call avoids queueing a second rescore."
        ),
    )
    max_attempts: int = Field(3, ge=1, le=10)


def _job_detail(db, job: dict) -> JobDetail:
    return JobDetail(
        **Job.model_validate(job).model_dump(),
        events=[JobEvent.model_validate(event) for event in jobs_repo.events(db, job["job_id"])],
        log_tail=[
            LogLine.model_validate(line) for line in jobs_repo.log_tail(db, job["job_id"], limit=50)
        ],
        rerun_command=RERUN_COMMAND.format(job_id=job["job_id"]),
    )


def _visible(principal: Principal, job: dict) -> bool:
    return principal.role is Role.ADMIN or job.get("requested_by") == principal.user_id


@router.post(
    "/jobs",
    status_code=202,
    response_model=JobAccepted,
    openapi_extra=NO_DATA,
    summary="Submit an analytical job",
)
def submit_job(
    body: JobSubmit,
    request: Request,
    response: Response,
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.ANALYTICS_JOB_SUBMIT)),
) -> JobAccepted:
    decision = authorize_job(principal, body.kind)
    if not decision.allowed:
        audit_sink(request, state, principal).record(
            action=Action.ANALYTICS_JOB_SUBMIT.value,
            resource_type="job",
            resource_id=None,
            outcome="denied",
            reason=decision.reason,
            detail={"kind": body.kind},
        )
        raise PermissionDenied(decision)

    if body.kind in KINDS_REQUIRING_AS_OF and body.as_of is None:
        from ..errors import ApiError

        raise ApiError(
            422,
            "validation_error",
            f"a {body.kind} job needs an as_of: it is defined against a snapshot",
            detail={"kind": body.kind},
        )

    limits = limits_for(principal.role)
    payload = dict(body.payload)
    payload["requested_role"] = principal.role.value
    payload.setdefault("max_export_rows", limits.max_export_rows)
    if body.kind == "export_audience":
        if not payload.get("segment"):
            from ..errors import ApiError

            raise ApiError(
                422,
                "validation_error",
                "an export needs payload.segment and, for a pinned audience, "
                "payload.segment_version",
            )

    # Quota check last, so a malformed request is answered as malformed rather
    # than as rate-limited.
    state.admission.acquire_job(principal.role, principal.user_id).release()

    job = jobs_repo.enqueue(
        state.db,
        kind=body.kind,
        payload=payload,
        as_of=body.as_of,
        requested_by=principal.user_id,
        now=datetime.now(timezone.utc),
        max_attempts=body.max_attempts,
        idempotency_key=body.idempotency_key,
    )
    audit_sink(request, state, principal).record(
        action=Action.ANALYTICS_JOB_SUBMIT.value,
        resource_type="job",
        resource_id=job["job_id"],
        outcome="accepted",
        as_of=body.as_of,
        detail={"kind": body.kind, "idempotency_key": body.idempotency_key},
    )
    response.headers["Location"] = f"/jobs/{job['job_id']}"
    return JobAccepted(
        job=Job.model_validate(job),
        poll=f"/jobs/{job['job_id']}",
        limits={
            "concurrent_jobs": limits.concurrent_jobs,
            "job_timeout_seconds": limits.job_timeout_seconds,
            "row_cap": limits.row_cap,
        },
    )


@router.get("/jobs", response_model=JobList, openapi_extra=NO_DATA)
def list_jobs(
    status: str | None = Query(None),
    kind: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_READ)),
) -> JobList:
    rows = jobs_repo.list_jobs(state.db, status=status, kind=kind, limit=limit)
    visible = [row for row in rows if _visible(principal, row)]
    return JobList(jobs=[Job.model_validate(row) for row in visible], count=len(visible))


@router.get("/jobs/dead-letter", response_model=JobList, openapi_extra=NO_DATA)
def dead_letter(
    limit: int = Query(50, ge=1, le=200),
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_READ)),
) -> JobList:
    """Everything that failed terminally, with what it needs to be retried."""
    rows = []
    for status in (jobs_repo.DEAD_LETTER, jobs_repo.FAILED):
        rows.extend(jobs_repo.list_jobs(state.db, status=status, limit=limit))
    rows = [row for row in rows if _visible(principal, row)]
    rows.sort(key=lambda row: row["enqueued_at"], reverse=True)
    return JobList(jobs=[Job.model_validate(row) for row in rows[:limit]], count=len(rows[:limit]))


@router.get("/jobs/{job_id}", response_model=JobDetail, openapi_extra=NO_DATA)
def get_job(
    job_id: str,
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_READ)),
) -> JobDetail:
    job = jobs_repo.get(state.db, job_id)
    if not _visible(principal, job):
        from api.repositories import NotFound

        raise NotFound("job", job_id)
    return _job_detail(state.db, job)


@router.post("/jobs/{job_id}/retry", response_model=JobDetail, openapi_extra=NO_DATA)
def retry_job(
    job_id: str,
    request: Request,
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_ADMIN)),
) -> JobDetail:
    job = jobs_repo.retry(state.db, job_id, actor=principal.user_id, now=datetime.now(timezone.utc))
    audit_sink(request, state, principal).record(
        action="job:retry",
        resource_type="job",
        resource_id=job_id,
        outcome="allowed",
        detail={"kind": job["kind"], "attempt": job["attempt"]},
    )
    return _job_detail(state.db, job)


@router.post("/jobs/{job_id}/cancel", response_model=JobDetail, openapi_extra=NO_DATA)
def cancel_job(
    job_id: str,
    request: Request,
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_ADMIN)),
) -> JobDetail:
    job = jobs_repo.cancel(state.db, job_id, actor=principal.user_id, now=datetime.now(timezone.utc))
    audit_sink(request, state, principal).record(
        action="job:cancel",
        resource_type="job",
        resource_id=job_id,
        outcome="allowed",
        detail={"kind": job["kind"]},
    )
    return _job_detail(state.db, job)
