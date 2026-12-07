"""The stated limit, per role.

These numbers are the answer to "what is an analyst allowed to spend". They are
in one table so an operator can read them, an endpoint can publish them
(``GET /ops/limits``), and a test can hold the guard to them.

What each column means:

``concurrent_jobs``
    How many jobs this role may have queued or running at once, counted across
    every API process from the ledger. Submitting past it is refused, not
    queued: a queue that accepts unlimited work is a way to take the system down
    slowly instead of quickly.
``job_timeout_seconds``
    Wall clock for one job. Past it the job is failed, its query interrupted,
    and the slot released.
``row_cap``
    The most rows a single analytical result may return to a caller. Past it the
    response is truncated and says so, rather than streaming a table into a web
    request.
``interactive_timeout_ms``
    Deadline for the one analytical read that is allowed on the request path
    (a customer's full transaction history). Past it the request is refused with
    a pointer to the job endpoint, rather than holding a connection.
``max_export_rows``
    The most rows one audience export may contain. Zero means the role may not
    export at all.
"""

from __future__ import annotations

from dataclasses import dataclass

from auth.roles import Role


@dataclass(frozen=True)
class RoleLimits:
    label: str
    concurrent_jobs: int
    job_timeout_seconds: float
    row_cap: int
    interactive_timeout_ms: int
    max_export_rows: int
    note: str


ROLE_LIMITS: dict[Role, RoleLimits] = {
    Role.EXECUTIVE: RoleLimits(
        label="executive",
        concurrent_jobs=1,
        job_timeout_seconds=20.0,
        row_cap=5_000,
        interactive_timeout_ms=400,
        max_export_rows=0,
        note="aggregates only, one job at a time, no exports",
    ),
    Role.ANALYST: RoleLimits(
        label="analyst",
        concurrent_jobs=2,
        job_timeout_seconds=120.0,
        row_cap=200_000,
        interactive_timeout_ms=1_500,
        max_export_rows=0,
        note="the heavy user: rescores and cohort rebuilds, two at a time",
    ),
    Role.MARKETING_MANAGER: RoleLimits(
        label="marketing_manager",
        concurrent_jobs=2,
        job_timeout_seconds=300.0,
        row_cap=250_000,
        interactive_timeout_ms=1_200,
        max_export_rows=250_000,
        note="campaign audiences: exports allowed up to the row cap",
    ),
    Role.ADMIN: RoleLimits(
        label="admin",
        concurrent_jobs=3,
        job_timeout_seconds=600.0,
        row_cap=500_000,
        interactive_timeout_ms=2_000,
        max_export_rows=500_000,
        note="operations: backfills and reruns, the largest budget",
    ),
}

#: Analytical jobs in flight across the whole deployment, whatever the role.
#: The per-role numbers bound one caller; this bounds the machine.
LANE_CAPACITY = 6

#: Bounded fact reads allowed on the request path at once, across all callers.
INTERACTIVE_LANE_CAPACITY = 4


def limits_for(role: Role) -> RoleLimits:
    return ROLE_LIMITS[Role(role)]


def describe_limits() -> dict:
    return {
        "lane_capacity": LANE_CAPACITY,
        "interactive_lane_capacity": INTERACTIVE_LANE_CAPACITY,
        "roles": {
            role.value: {
                "concurrent_jobs": limits.concurrent_jobs,
                "job_timeout_seconds": limits.job_timeout_seconds,
                "row_cap": limits.row_cap,
                "interactive_timeout_ms": limits.interactive_timeout_ms,
                "max_export_rows": limits.max_export_rows,
                "note": limits.note,
            }
            for role, limits in ROLE_LIMITS.items()
        },
    }
