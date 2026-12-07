"""Expensive query protection: the property, tested four ways.

The claim is narrow and specific: **a request that needs analytical capacity
cannot delay a request that does not.** The tests below prove it structurally
(the cheap path never calls the analytical code at all), behaviourally (with the
lane saturated, the cheap path answers and the expensive one is refused in
milliseconds rather than hanging), and at the executor (a runaway query is
interrupted at its deadline instead of holding a slot until someone notices).

What is *not* asserted: wall-clock performance under load. This box has one
core, so a CPU-bound query in another thread would slow everything down for
reasons that have nothing to do with the design. The design property that
matters is that the two paths do not share a resource, and that is what is
tested.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

import pytest

from api.guard.executor import LaneTimeout, run_duckdb
from api.guard.limits import INTERACTIVE_LANE_CAPACITY, ROLE_LIMITS
from api.repositories import facts as facts_repo
from api.repositories import jobs as jobs_repo
from api.tests.fixtures import AS_OF, CUSTOMERS
from auth.roles import Role

#: A cheap request is allowed to be slow-ish on a one-core box; what it may not
#: do is wait for a slot or for another query to finish.
CHEAP_BUDGET_MS = 500.0


def test_the_cheap_path_does_not_touch_the_analytical_code(client, tokens, monkeypatch):
    """The 360 is assembled from precomputed tables and nothing else.

    This is the structural version of the guarantee: even if every analytical
    read were broken, the customer page would still answer.
    """

    def boom(*args, **kwargs):
        raise AssertionError("the 360 must not read the fact table")

    monkeypatch.setattr(facts_repo, "transactions", boom)
    response = client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["analyst"])
    assert response.status_code == 200
    assert client.get("/segments", headers=tokens["exec"]).status_code == 200


def test_a_saturated_lane_refuses_the_wide_read_and_still_serves_the_page(client, tokens, app):
    admission = app.state.app_state.admission
    held = [admission.acquire_interactive(Role.ANALYST) for _ in range(INTERACTIVE_LANE_CAPACITY)]
    try:
        started = time.perf_counter()
        cheap = client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["analyst"])
        cheap_ms = (time.perf_counter() - started) * 1000
        assert cheap.status_code == 200
        assert cheap_ms < CHEAP_BUDGET_MS, f"cheap read took {cheap_ms:.0f}ms"

        started = time.perf_counter()
        wide = client.get(f"/customers/{CUSTOMERS[0]}/transactions", headers=tokens["analyst"])
        refused_ms = (time.perf_counter() - started) * 1000
        assert wide.status_code == 429, wide.text
        assert refused_ms < CHEAP_BUDGET_MS, f"refusal took {refused_ms:.0f}ms"
        error = wide.json()["error"]
        assert error["code"] == "rate_limited"
        assert error["detail"]["reason"] == "interactive_lane_full"
        assert error["detail"]["limit"] == INTERACTIVE_LANE_CAPACITY
        assert int(wide.headers["Retry-After"]) >= 1
    finally:
        for ticket in held:
            ticket.release()

    # And the capacity comes back when the slots are released.
    assert (
        client.get(f"/customers/{CUSTOMERS[0]}/transactions", headers=tokens["analyst"]).status_code
        == 200
    )


def test_a_runaway_query_is_interrupted_not_awaited(settings):
    """The executor interrupts a query that outlives its deadline.

    The statement has to be one DuckDB cannot answer without doing the work:
    ``count(*)`` over a range is answered from the range's cardinality, which
    finishes inside the budget on a fast multi-core runner and leaves the timer
    with nothing to interrupt. A cross product that has to be evaluated cannot
    be shortcut on any machine, so the deadline is what ends it.
    """
    started = time.perf_counter()
    with pytest.raises(LaneTimeout):
        run_duckdb(
            settings.paths(),
            "SELECT sum(i * j) FROM range(100000) AS a(i), range(100000) AS b(j)",
            [],
            timeout_seconds=0.3,
            row_cap=10,
        )
    elapsed = time.perf_counter() - started
    assert elapsed < 5.0, f"the deadline did not interrupt the query ({elapsed:.1f}s)"


def test_a_timed_out_read_releases_its_slot(client, tokens, app, monkeypatch):
    def slow(*args, **kwargs):
        raise LaneTimeout("query exceeded its 0.4s budget and was interrupted")

    monkeypatch.setattr(facts_repo, "transactions", slow)
    response = client.get(f"/customers/{CUSTOMERS[0]}/transactions", headers=tokens["analyst"])
    assert response.status_code == 504
    assert response.json()["error"]["code"] == "query_timeout"
    assert "POST /jobs" in response.json()["error"]["detail"]["advice"]
    assert app.state.app_state.admission.snapshot()["interactive_inflight"] == 0


def test_kill_switch_stops_the_expensive_half_and_leaves_the_rest(client, tokens):
    paused = client.post(
        "/ops/kill-switch",
        json={"paused": True, "reason": "cohort rebuild is saturating the warehouse"},
        headers=tokens["admin"],
    )
    assert paused.status_code == 200

    wide = client.get(f"/customers/{CUSTOMERS[0]}/transactions", headers=tokens["analyst"])
    assert wide.status_code == 429
    assert wide.json()["error"]["detail"]["reason"] == "kill_switch"

    assert client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["analyst"]).status_code == 200
    assert client.get("/segments", headers=tokens["exec"]).status_code == 200

    job = client.post(
        "/jobs",
        json={"kind": "cohort", "as_of": AS_OF.isoformat(), "payload": {}},
        headers=tokens["analyst"],
    )
    assert job.status_code == 429
    assert job.json()["error"]["detail"]["reason"] == "kill_switch"

    resumed = client.post(
        "/ops/kill-switch",
        json={"paused": False, "reason": "rebuilt"},
        headers=tokens["admin"],
    )
    assert resumed.status_code == 200
    assert (
        client.get(f"/customers/{CUSTOMERS[0]}/transactions", headers=tokens["analyst"]).status_code
        == 200
    )


def test_job_quota_is_per_user_and_counted_from_the_ledger(client, tokens, db):
    limit = ROLE_LIMITS[Role.ANALYST].concurrent_jobs
    for _ in range(limit):
        jobs_repo.enqueue(
            db,
            kind="cohort",
            payload={},
            as_of=AS_OF,
            requested_by="user-analyst",
            now=datetime.now(timezone.utc),
        )
    response = client.post(
        "/jobs",
        json={"kind": "cohort", "as_of": AS_OF.isoformat(), "payload": {}},
        headers=tokens["analyst"],
    )
    assert response.status_code == 429
    error = response.json()["error"]
    assert error["detail"]["reason"] == "role_job_limit"
    assert error["detail"]["limit"] == limit
    assert error["detail"]["current"] == limit

    # A different user is not affected by this user's quota.
    assert (
        client.post(
            "/jobs",
            json={"kind": "cohort", "as_of": AS_OF.isoformat(), "payload": {}},
            headers=tokens["admin"],
        ).status_code
        == 202
    )


def test_limits_are_published(client, tokens):
    body = client.get("/ops/limits", headers=tokens["analyst"]).json()
    assert body["limits"]["roles"]["analyst"]["row_cap"] == ROLE_LIMITS[Role.ANALYST].row_cap
    assert body["limits"]["lane_capacity"] >= 1
    assert body["limits"]["roles"]["executive"]["max_export_rows"] == 0
