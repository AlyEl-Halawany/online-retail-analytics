"""Roles, actions and the scope a role is allowed to see.

Four roles, one tenant. The names are the brief's: Analyst, Marketing Manager,
Executive, Admin. What separates them is two things only, and keeping it to two
is what makes the policy small enough to read in one sitting:

* **which actions** a role may attempt, and
* **at what granularity** it may see data (aggregate rows, or customer rows),
  plus, for a role that is segment-scoped, which segments.

Capacity, timeouts and row caps are not here. They are in :mod:`api.guard`,
because "may you" and "can the system afford it" are different questions with
different owners, and a policy that answers both is a policy nobody re-reads.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Role(str, Enum):
    ANALYST = "analyst"
    MARKETING_MANAGER = "marketing_manager"
    EXECUTIVE = "executive"
    ADMIN = "admin"


class Action(str, Enum):
    """Every action the API can require. A route names exactly one."""

    CUSTOMER_READ = "customer:read"
    CUSTOMER_TRANSACTIONS = "customer:transactions"
    SEGMENT_READ = "segment:read"
    ANALYTICS_JOB_SUBMIT = "analytics:job_submit"
    AUDIENCE_EXPORT = "audience:export"
    AUDIENCE_READ = "audience:read"
    AUDIENCE_WRITE = "audience:write"
    SIMULATION_RUN = "simulation:run"
    WATCHLIST_READ = "watchlist:read"
    WATCHLIST_WRITE = "watchlist:write"
    EXECUTIVE_READ = "executive:read"
    AUDIT_READ = "audit:read"
    OPS_READ = "ops:read"
    OPS_ADMIN = "ops:admin"
    USER_ADMIN = "user:admin"


class ScopeLevel(str, Enum):
    """Granularity of what a caller may see.

    ``AGGREGATE`` means rows that describe a group: a segment's size, a cohort
    cell, a revenue total. ``CUSTOMER`` means rows that describe a person.
    """

    AGGREGATE = "aggregate"
    CUSTOMER = "customer"


class ScopeViolation(Exception):
    """Raised when a read would return rows outside the caller's scope.

    It is raised by the data layer, not by the route, so a handler that forgets
    to check still cannot leak: the repository refuses to build the query.
    """

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class Scope:
    """What one caller may see, decided once per request."""

    level: ScopeLevel
    #: ``None`` means every segment. A frozenset, including an empty one, means
    #: exactly those: an unassigned manager sees nothing, which is the safe
    #: reading of "no segments assigned".
    allowed_segments: frozenset[str] | None = None

    def require_customer_level(self, resource: str = "customer data") -> None:
        if self.level is not ScopeLevel.CUSTOMER:
            raise ScopeViolation(
                "aggregate_only",
                f"role may read aggregates only; {resource} is customer-level",
            )

    def require_segment(self, segment: str) -> None:
        if self.allowed_segments is None:
            return
        if segment not in self.allowed_segments:
            raise ScopeViolation(
                "segment_out_of_scope",
                f"segment {segment!r} is not assigned to this user",
            )

    def allows_segments(self, segments) -> bool:
        """Whether a customer holding these segments is inside the scope."""
        if self.allowed_segments is None:
            return True
        return bool(set(segments) & self.allowed_segments)

    def describe(self) -> dict:
        return {
            "level": self.level.value,
            "allowed_segments": (
                None
                if self.allowed_segments is None
                else sorted(self.allowed_segments)
            ),
        }


@dataclass(frozen=True)
class Principal:
    """The authenticated caller, with its role resolved from the database.

    The role is *not* carried in the token. A token proves who is asking; the
    database decides what they may do on this request, so revoking a role or
    deactivating a user takes effect on the next call rather than at token
    expiry.
    """

    user_id: str
    email: str
    display_name: str
    role: Role
    scope: Scope

    @property
    def is_authenticated(self) -> bool:
        return True
