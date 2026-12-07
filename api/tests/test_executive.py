"""The executive view.

Every figure on this page has to be traceable to a table and a run, so the tests
compare the response against the fixture's own numbers: revenue is the sum of
``segment_daily`` at the latest as_of, the mix shares are those rows divided by
that total, the forecast is the row the forecast service published in
``forecast_run``/``forecast_point``, and the concentration decision quotes the
share that caused it.

The other half of the tests are about absence: with the history removed, the
fields that need it come back null with a reason, and nothing is filled in.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from api.repositories import jobs as jobs_repo
from api.tests.fixtures import AS_OF, CUSTOMERS


def overview(client, tokens, user="exec"):
    return client.get("/executive/overview", headers=tokens[user])


def test_revenue_and_mix_are_the_segment_aggregates(client, tokens):
    body = overview(client, tokens).json()
    assert body["available"] is True
    # champions 4200 + at_risk 1800 + hibernating 300
    assert Decimal(body["revenue"]["net"]) == Decimal("6300.0000")
    assert body["revenue"]["customers"] == len(CUSTOMERS)
    assert Decimal(body["revenue"]["avg_revenue_per_customer"]) == Decimal("787.5000")

    mix = {row["segment"]: row for row in body["segment_mix"]}
    assert Decimal(mix["champions"]["revenue_net"]) == Decimal("4200.0000")
    assert mix["champions"]["revenue_share"] == 0.6667
    assert mix["champions"]["customer_share"] == 0.375
    assert body["window"]["as_of"] == AS_OF.isoformat()
    assert body["window"]["run_id"] == "job-seed"
    assert body["basis"]["as_of"] == AS_OF.isoformat()


def test_the_forecast_is_the_published_one(client, tokens):
    body = overview(client, tokens).json()
    forecast = body["forecast"]
    assert forecast["available"] is True
    assert forecast["kind"] == "rolling_origin_backtest_winner"
    assert forecast["model"] == "seasonal_naive"
    assert forecast["model_version"] == "forecast-surface-v1"
    assert forecast["feature_set_version"] == "fs1"
    # The training window is the fit's, not the request's.
    assert forecast["training_window"] == {
        "start": "2009-12-01",
        "end": "2011-11-01",
        "complete_months": 24,
    }
    assert forecast["backtest"]["origins"] == 33
    assert Decimal(forecast["backtest"]["mae"]) == Decimal("69594.8600")
    assert len(forecast["points"]) == 3
    first = forecast["points"][0]
    assert first["target_month"] == "2011-12-01"
    assert Decimal(first["point"]) == Decimal("758024.3700")
    assert Decimal(first["low_80"]) < Decimal(first["point"]) < Decimal(first["high_80"])
    # The losers travel with the winner, with their own numbers.
    rejected = {row["model"]: row for row in forecast["rejected"]}
    assert set(rejected) == {"trend_seasonal", "seasonal_naive_drift", "sarimax"}
    assert Decimal(str(rejected["trend_seasonal"]["mae"])) == Decimal("75255.08")
    assert rejected["sarimax"]["mape"] == 98.71
    # A timestamp, not a Python repr: ISO 8601 with the T and the offset.
    assert "T" in forecast["computed_at"]
    assert forecast["computed_at"][-6] in "+-"
    assert forecast["caveat"]
    assert forecast["run_id"] == "job-seed-forecast"


def test_the_forecast_route_serves_the_same_block(client, tokens):
    body = overview(client, tokens).json()
    response = client.get("/executive/forecast", headers=tokens["exec"])
    assert response.status_code == 200
    assert response.json()["model"] == body["forecast"]["model"]
    assert response.json()["points"] == body["forecast"]["points"]


def test_a_forecast_that_was_never_published_is_null_with_a_reason(client, tokens, db):
    from api.tests.fixtures import run

    run(db, "DELETE FROM forecast_point", [])
    run(db, "DELETE FROM forecast_run", [])
    body = overview(client, tokens).json()
    assert body["forecast"]["available"] is False
    assert "no forecast has been published" in body["forecast"]["reason"]
    assert any(w.startswith("forecast:") for w in body["warnings"])


def test_what_moved_is_a_comparison_against_the_previous_run(client, tokens):
    body = overview(client, tokens).json()
    change = body["change_since_last_run"]
    assert change["available"] is True
    assert change["to_as_of"] == AS_OF.isoformat()
    assert change["from_as_of"] < change["to_as_of"]
    moves = {row["segment"]: row for row in change["segments"]}
    # 4200 against 4200 x 0.91
    assert Decimal(moves["champions"]["revenue_delta_net"]) == Decimal("378.0000")
    assert moves["champions"]["customers_delta"] == 0


def test_concentration_is_measured_over_customers(client, tokens):
    body = overview(client, tokens).json()
    concentration = body["concentration"]
    assert concentration["available"] is True
    assert concentration["customers"] == len(CUSTOMERS)
    assert concentration["top_customers"] == 1  # one tenth of eight, at least one
    # The top customer holds 2750 of 15000.
    assert concentration["share"] == 0.1833
    assert Decimal(concentration["total_revenue_net"]) == Decimal("15000.0000")


def test_decisions_quote_the_numbers_that_caused_them(client, tokens):
    body = overview(client, tokens).json()
    decisions = {item["id"]: item for item in body["decisions"]}
    concentration = decisions["concentration:champions"]
    assert concentration["why"]["share"] == 0.6667
    assert Decimal(concentration["why"]["revenue_net"]) == Decimal("4200.0000")
    assert concentration["action"]
    assert "single_run" not in decisions


def test_a_failed_run_shows_up_as_a_decision(client, tokens, db):
    now = datetime.now(timezone.utc)
    job = jobs_repo.enqueue(
        db, kind="cohort", payload={}, as_of=AS_OF, requested_by="user-analyst", now=now
    )
    claimed = jobs_repo.claim(db, worker_id="w", lease_seconds=60, now=now)
    assert claimed["job_id"] == job["job_id"]
    jobs_repo.fail(db, job["job_id"], now=now, error="boom", retryable=False)

    body = overview(client, tokens).json()
    ids = {item["id"] for item in body["decisions"]}
    assert "failed_jobs" in ids
    failed = next(item for item in body["decisions"] if item["id"] == "failed_jobs")
    assert failed["why"]["failed_jobs"] == 1


def test_without_history_the_fields_are_null_and_say_why(client, tokens, db):
    db.execute(
        "DELETE FROM segment_daily WHERE as_of < " + db.placeholder, [AS_OF]
    )
    body = overview(client, tokens).json()
    assert body["available"] is True
    # The forecast is fitted on the fact table and published by the forecast run,
    # so removing the scoring runs does not remove it. What needs the runs is the
    # comparison against the previous one, and that goes null and says why.
    assert body["forecast"]["available"] is True
    assert body["change_since_last_run"]["available"] is False
    assert any("change_since_last_run:" in warning for warning in body["warnings"])
    ids = {item["id"] for item in body["decisions"]}
    assert "single_run" in ids
    # The revenue that can be computed is still there and still correct.
    assert Decimal(body["revenue"]["net"]) == Decimal("6300.0000")


def test_with_no_runs_at_all_nothing_is_invented(client, tokens, db):
    db.execute("DELETE FROM segment_daily")
    body = overview(client, tokens).json()
    assert body["available"] is False
    assert body["revenue"] is None
    assert body["segment_mix"] == []
    assert body["warnings"]


def test_an_analyst_cannot_read_the_executive_view(client, tokens):
    assert overview(client, tokens, user="analyst").status_code == 403


def test_an_admin_can(client, tokens):
    assert overview(client, tokens, user="admin").status_code == 200
