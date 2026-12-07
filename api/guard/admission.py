"""Admission control: the decision that a request may spend analytical capacity.

Two different resources, with two different failure modes, so two mechanisms:

**The job slot** (``acquire_job``)
    Counted from the ledger, not from memory: "how many jobs does this user have
    queued or running right now" is a query, so the limit holds across every API
    process and survives a restart. Cost: one indexed count on the submit path.

**The interactive slot** (``acquire_interactive``)
    An in-process semaphore, because the read path must not write to the
    database to be allowed to read from it. Cost, stated plainly: the effective
    limit is ``per_process_limit × API replicas``. That is the right trade for a
    read path and the wrong one for a job queue, which is why the two differ.

Both refuse immediately. Nothing here blocks and waits for a slot: a caller
that is over its limit gets a 429 with the limit it hit and a retry hint, which
is a better answer than a request that hangs and then times out somewhere the
user cannot see.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from auth.roles import Role

from .limits import (
    INTERACTIVE_LANE_CAPACITY,
    LANE_CAPACITY,
    ROLE_LIMITS,
    RoleLimits,
    limits_for,
)


class AdmissionDenied(Exception):
    """A refusal with the numbers behind it."""

    def __init__(
        self,
        reason: str,
        *,
        limit: int,
        current: int,
        retry_after_seconds: int = 5,
        detail: str = "",
    ):
        super().__init__(detail or reason)
        self.reason = reason
        self.limit = limit
        self.current = current
        self.retry_after_seconds = retry_after_seconds
        self.detail = detail


@dataclass
class Ticket:
    """One admitted unit of work. Releasing it is idempotent."""

    reason: str
    _release: Callable[[], None] | None = None
    _released: bool = field(default=False, init=False)

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        if self._release is not None:
            self._release()

    def __enter__(self) -> "Ticket":
        return self

    def __exit__(self, *exc_info) -> None:
        self.release()


class KillSwitch:
    """The operator switch that stops the analytical lane without a deploy.

    Backed by a settings row, cached for a few seconds so a read path does not
    hit the database on every request, and so flipping the switch takes effect
    within the cache window rather than instantly. A kill switch that needs a
    round trip to be read is a kill switch nobody reaches for at 3am.
    """

    KEY = "analytical_lane_paused"

    def __init__(self, read: Callable[[], str | None], ttl_seconds: float = 5.0):
        self._read = read
        self._ttl = ttl_seconds
        self._cached_at = 0.0
        self._cached: str | None = None
        self._lock = threading.Lock()

    def paused(self) -> tuple[bool, str | None]:
        with self._lock:
            now = time.monotonic()
            if now - self._cached_at > self._ttl:
                self._cached = self._read()
                self._cached_at = now
            value = self._cached
        if value is None or value == "":
            return False, None
        paused, _, reason = value.partition("|")
        return paused.strip().lower() in {"1", "true", "yes", "on"}, (reason or None)

    def invalidate(self) -> None:
        with self._lock:
            self._cached_at = 0.0


class Admission:
    """Per-role, per-user admission for jobs, and a bounded lane for reads."""

    def __init__(
        self,
        *,
        limits: dict[Role, RoleLimits] | None = None,
        lane_capacity: int = LANE_CAPACITY,
        interactive_capacity: int = INTERACTIVE_LANE_CAPACITY,
        kill_switch: KillSwitch | None = None,
        count_jobs: Callable[[Role, str], int] | None = None,
    ):
        self._limits = limits or ROLE_LIMITS
        self._lane_capacity = lane_capacity
        self._kill_switch = kill_switch
        self._count_jobs = count_jobs or (lambda role, user: 0)
        self._interactive = threading.BoundedSemaphore(interactive_capacity)
        self._interactive_capacity = interactive_capacity
        self._interactive_inflight = 0
        self._lock = threading.Lock()

    # -- shared ------------------------------------------------------------
    def check_kill_switch(self) -> None:
        if self._kill_switch is None:
            return
        paused, reason = self._kill_switch.paused()
        if paused:
            raise AdmissionDenied(
                "kill_switch",
                limit=0,
                current=0,
                retry_after_seconds=60,
                detail="the analytical lane is paused by an operator"
                + (f": {reason}" if reason else ""),
            )

    def limits_for(self, role: Role) -> RoleLimits:
        return self._limits[Role(role)]

    # -- jobs --------------------------------------------------------------
    def acquire_job(self, role: Role, user_id: str) -> Ticket:
        self.check_kill_switch()
        limits = self.limits_for(role)
        current = self._count_jobs(Role(role), user_id)
        if current >= limits.concurrent_jobs:
            raise AdmissionDenied(
                "role_job_limit",
                limit=limits.concurrent_jobs,
                current=current,
                retry_after_seconds=10,
                detail=(
                    f"{role.value} may have {limits.concurrent_jobs} job(s) queued or "
                    f"running; {current} are already in flight for this user"
                ),
            )
        return Ticket(reason="job_slot")

    # -- interactive reads -------------------------------------------------
    def acquire_interactive(self, role: Role) -> Ticket:
        self.check_kill_switch()
        if not self._interactive.acquire(blocking=False):
            raise AdmissionDenied(
                "interactive_lane_full",
                limit=self._interactive_capacity,
                current=self._interactive_capacity,
                retry_after_seconds=2,
                detail=(
                    "the bounded read lane is full; retry shortly, or submit a job "
                    "for a wide read"
                ),
            )
        with self._lock:
            self._interactive_inflight += 1

        def _release() -> None:
            with self._lock:
                self._interactive_inflight -= 1
            self._interactive.release()

        return Ticket(reason="interactive_slot", _release=_release)

    # -- reporting ---------------------------------------------------------
    def snapshot(self) -> dict:
        with self._lock:
            inflight = self._interactive_inflight
        return {
            "lane_capacity": self._lane_capacity,
            "interactive_lane_capacity": self._interactive_capacity,
            "interactive_inflight": inflight,
            "paused": (self._kill_switch.paused()[0] if self._kill_switch else False),
        }
