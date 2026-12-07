"""The policy, on its own. No database, no HTTP: just the decision table.

If these fail, every endpoint's behaviour is suspect, so they run first and they
are the cheapest thing in the suite.
"""

from __future__ import annotations

import pytest

from auth.policy import (
    ALL_JOB_KINDS,
    JOB_EXPORT,
    JOB_RESCORE,
    POLICY,
    authorize,
    authorize_job,
    describe_policy,
    scope_for,
)
from auth.roles import Action, Principal, Role, Scope, ScopeLevel, ScopeViolation


def principal(role: Role, segments: frozenset[str] | None = None) -> Principal:
    return Principal(
        user_id=f"user-{role.value}",
        email=f"{role.value}@example.com",
        display_name=role.value,
        role=role,
        scope=scope_for(role, segments),
    )


@pytest.mark.parametrize(
    "role, action, expected",
    [
        (Role.ANALYST, Action.CUSTOMER_READ, True),
        (Role.ANALYST, Action.CUSTOMER_TRANSACTIONS, True),
        (Role.ANALYST, Action.AUDIENCE_EXPORT, False),
        (Role.ANALYST, Action.AUDIT_READ, False),
        (Role.MARKETING_MANAGER, Action.CUSTOMER_READ, True),
        (Role.MARKETING_MANAGER, Action.AUDIENCE_EXPORT, True),
        (Role.MARKETING_MANAGER, Action.CUSTOMER_TRANSACTIONS, False),
        (Role.EXECUTIVE, Action.CUSTOMER_READ, False),
        (Role.EXECUTIVE, Action.SEGMENT_READ, True),
        (Role.EXECUTIVE, Action.OPS_READ, True),
        (Role.EXECUTIVE, Action.ANALYTICS_JOB_SUBMIT, False),
        (Role.ADMIN, Action.AUDIT_READ, True),
        (Role.ADMIN, Action.OPS_ADMIN, True),
        (Role.ADMIN, Action.CUSTOMER_TRANSACTIONS, True),
    ],
)
def test_action_matrix(role, action, expected):
    decision = authorize(principal(role), action)
    assert decision.allowed is expected
    if not expected:
        assert decision.reason in {"role_not_permitted", "customer_level_denied"}


def test_executive_is_aggregate_only():
    decision = authorize(principal(Role.EXECUTIVE), Action.SEGMENT_READ)
    assert decision.allowed
    assert decision.scope.level is ScopeLevel.AGGREGATE
    assert decision.scope.allowed_segments is None


def test_segment_scoping_applies_only_to_roles_that_declare_it():
    assert scope_for(Role.ANALYST, frozenset({"champions"})).allowed_segments is None
    assert scope_for(Role.MARKETING_MANAGER, frozenset({"champions"})).allowed_segments == frozenset(
        {"champions"}
    )
    # No assignment is no access, not every segment.
    assert scope_for(Role.MARKETING_MANAGER, None).allowed_segments == frozenset()


def test_scope_guards():
    aggregate = Scope(level=ScopeLevel.AGGREGATE)
    with pytest.raises(ScopeViolation) as excinfo:
        aggregate.require_customer_level("the customer 360")
    assert excinfo.value.reason == "aggregate_only"

    scoped = Scope(level=ScopeLevel.CUSTOMER, allowed_segments=frozenset({"champions"}))
    scoped.require_segment("champions")
    with pytest.raises(ScopeViolation) as excinfo:
        scoped.require_segment("at_risk")
    assert excinfo.value.reason == "segment_out_of_scope"
    assert scoped.allows_segments(["champions", "at_risk"])
    assert not scoped.allows_segments(["at_risk"])
    assert not scoped.allows_segments([])


def test_job_kind_authority():
    analyst = principal(Role.ANALYST)
    assert authorize_job(analyst, JOB_RESCORE).allowed
    denied = authorize_job(analyst, JOB_EXPORT)
    assert not denied.allowed
    assert denied.reason == "job_kind_not_permitted"

    manager = principal(Role.MARKETING_MANAGER, frozenset({"champions"}))
    assert authorize_job(manager, JOB_EXPORT).allowed
    assert not authorize_job(manager, JOB_RESCORE).allowed

    executive = principal(Role.EXECUTIVE)
    assert not authorize_job(executive, JOB_RESCORE).allowed


def test_policy_is_describable_as_data():
    described = describe_policy()
    assert set(described) == {role.value for role in Role}
    assert described["executive"]["scope_level"] == "aggregate"
    assert described["marketing_manager"]["segment_scoped"] is True
    assert set(described["admin"]["job_kinds"]) == set(ALL_JOB_KINDS)
    assert set(POLICY) == set(Role)
