"""The authorization policy: one table, one function, no exceptions.

Every route asks :func:`authorize` whether its action is permitted, and gets
back a :class:`Decision` carrying the scope to apply. There is no second place
that decides, and no route that filters by role inline: the tests in
``api/tests/test_authorization.py`` walk the route table and fail if an endpoint
exists without going through this module.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .roles import Action, Principal, Role, Scope, ScopeLevel


@dataclass(frozen=True)
class RolePolicy:
    actions: frozenset[Action]
    level: ScopeLevel
    #: Job kinds this role may submit to the worker. Empty for a role that may
    #: read but not commission work.
    job_kinds: frozenset[str] = field(default_factory=frozenset)
    #: When true, the caller's assigned segments bound what they see.
    segment_scoped: bool = False
    note: str = ""


#: Analytics job kinds the worker knows how to run.
JOB_RESCORE = "rescore"
JOB_COHORT = "cohort"
JOB_EXPORT = "export_audience"
JOB_QUALITY = "quality_sweep"
#: Training fits a model and can promote it, which changes what every score
#: means. It is an analytical job, not a marketing one: the analyst role may
#: commission it, the marketing roles may not.
JOB_TRAIN = "train_model"
ALL_JOB_KINDS = frozenset({JOB_RESCORE, JOB_COHORT, JOB_EXPORT, JOB_QUALITY, JOB_TRAIN})


POLICY: dict[Role, RolePolicy] = {
    Role.EXECUTIVE: RolePolicy(
        actions=frozenset({Action.SEGMENT_READ, Action.OPS_READ, Action.EXECUTIVE_READ}),
        level=ScopeLevel.AGGREGATE,
        note="aggregates only: segment sizes, revenue, cohorts, freshness",
    ),
    Role.ANALYST: RolePolicy(
        actions=frozenset(
            {
                Action.CUSTOMER_READ,
                Action.CUSTOMER_TRANSACTIONS,
                Action.SEGMENT_READ,
                Action.ANALYTICS_JOB_SUBMIT,
                Action.AUDIENCE_READ,
                Action.AUDIENCE_WRITE,
                Action.SIMULATION_RUN,
                Action.WATCHLIST_READ,
                Action.WATCHLIST_WRITE,
                Action.OPS_READ,
            }
        ),
        level=ScopeLevel.CUSTOMER,
        job_kinds=frozenset({JOB_RESCORE, JOB_COHORT, JOB_QUALITY, JOB_TRAIN}),
        note="every customer, every segment; may commission analytical jobs",
    ),
    Role.MARKETING_MANAGER: RolePolicy(
        actions=frozenset(
            {
                Action.CUSTOMER_READ,
                Action.SEGMENT_READ,
                Action.ANALYTICS_JOB_SUBMIT,
                Action.AUDIENCE_EXPORT,
                Action.AUDIENCE_READ,
                Action.AUDIENCE_WRITE,
                Action.SIMULATION_RUN,
                Action.WATCHLIST_READ,
                Action.WATCHLIST_WRITE,
                Action.OPS_READ,
            }
        ),
        level=ScopeLevel.CUSTOMER,
        job_kinds=frozenset({JOB_COHORT, JOB_EXPORT}),
        segment_scoped=True,
        note="assigned segments only; may export an audience, not read line items",
    ),
    Role.ADMIN: RolePolicy(
        actions=frozenset(Action),
        level=ScopeLevel.CUSTOMER,
        job_kinds=ALL_JOB_KINDS,
        note="everything, including the audit log and the operator switches",
    ),
}


class DenialReason(str, Enum):
    ROLE_NOT_PERMITTED = "role_not_permitted"
    CUSTOMER_LEVEL_DENIED = "customer_level_denied"
    SEGMENT_NOT_ASSIGNED = "segment_not_assigned"
    JOB_KIND_NOT_PERMITTED = "job_kind_not_permitted"
    UNKNOWN_ROLE = "unknown_role"


@dataclass(frozen=True)
class Decision:
    allowed: bool
    action: Action
    role: Role
    scope: Scope
    reason: str
    detail: str = ""

    def raise_if_denied(self) -> None:
        if not self.allowed:
            raise PermissionDenied(self)


class PermissionDenied(Exception):
    """A refusal that carries the reason, so the response can say why."""

    def __init__(self, decision: Decision):
        super().__init__(decision.detail or decision.reason)
        self.decision = decision


def policy_for(role: Role) -> RolePolicy:
    try:
        return POLICY[Role(role)]
    except (KeyError, ValueError) as exc:  # pragma: no cover - guarded by the DB
        raise PermissionDenied(
            Decision(
                allowed=False,
                action=Action.OPS_READ,
                role=Role.EXECUTIVE,
                scope=Scope(ScopeLevel.AGGREGATE),
                reason=DenialReason.UNKNOWN_ROLE.value,
                detail=f"role {role!r} has no policy",
            )
        ) from exc


def scope_for(role: Role, allowed_segments: frozenset[str] | None) -> Scope:
    """The scope a principal gets. Segment scoping is per role, not per user.

    A role that is not segment-scoped ignores the user's assignments entirely,
    so an assignment left on an analyst's record cannot narrow or widen what
    they see by accident.
    """
    role_policy = policy_for(role)
    if not role_policy.segment_scoped:
        return Scope(level=role_policy.level, allowed_segments=None)
    return Scope(
        level=role_policy.level,
        allowed_segments=frozenset(allowed_segments or ()),
    )


def authorize(principal: Principal, action: Action) -> Decision:
    """The single decision point. Every protected route calls this."""
    role_policy = policy_for(principal.role)
    if action not in role_policy.actions:
        return Decision(
            allowed=False,
            action=action,
            role=principal.role,
            scope=principal.scope,
            reason=DenialReason.ROLE_NOT_PERMITTED.value,
            detail=f"role {principal.role.value!r} may not {action.value!r}",
        )
    customer_level_actions = {
        Action.CUSTOMER_READ,
        Action.CUSTOMER_TRANSACTIONS,
        Action.AUDIENCE_EXPORT,
    }
    if action in customer_level_actions and principal.scope.level is not ScopeLevel.CUSTOMER:
        return Decision(
            allowed=False,
            action=action,
            role=principal.role,
            scope=principal.scope,
            reason=DenialReason.CUSTOMER_LEVEL_DENIED.value,
            detail=f"role {principal.role.value!r} may read aggregates only",
        )
    return Decision(
        allowed=True,
        action=action,
        role=principal.role,
        scope=principal.scope,
        reason="ok",
    )


def authorize_job(principal: Principal, kind: str) -> Decision:
    """Job submission is an action plus a kind, so it gets its own check.

    Submitting a job is how a caller reaches the analytical lane, so this is the
    one place that decides which kinds a role may commission. Capacity is
    checked separately, by the guard.
    """
    decision = authorize(principal, Action.ANALYTICS_JOB_SUBMIT)
    if not decision.allowed:
        return decision
    role_policy = policy_for(principal.role)
    if kind not in role_policy.job_kinds:
        return Decision(
            allowed=False,
            action=Action.ANALYTICS_JOB_SUBMIT,
            role=principal.role,
            scope=principal.scope,
            reason=DenialReason.JOB_KIND_NOT_PERMITTED.value,
            detail=f"role {principal.role.value!r} may not submit {kind!r} jobs",
        )
    if kind == JOB_EXPORT:
        export_decision = authorize(principal, Action.AUDIENCE_EXPORT)
        if not export_decision.allowed:
            return export_decision
    return decision


def describe_policy() -> dict:
    """The policy as data, for ``GET /auth/policy`` and the docs."""
    return {
        role.value: {
            "actions": sorted(action.value for action in role_policy.actions),
            "scope_level": role_policy.level.value,
            "segment_scoped": role_policy.segment_scoped,
            "job_kinds": sorted(role_policy.job_kinds),
            "note": role_policy.note,
        }
        for role, role_policy in POLICY.items()
    }
