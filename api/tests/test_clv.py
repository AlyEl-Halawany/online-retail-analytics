"""The served CLV model and what one customer's row means.

The rule under test is the same one the forecast follows: a number on the page
is traceable to a published run, and a customer without one reads unknown rather
than zero. Zero is a claim; unknown is the truth.
"""

from __future__ import annotations

from decimal import Decimal

from api.tests.fixtures import CUSTOMERS


def test_the_model_block_is_the_published_run(client, tokens):
    response = client.get("/executive/clv", headers=tokens["exec"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available"] is True
    assert body["kind"] == "temporal_holdout_bgnbd_gamma_gamma"
    assert body["model"] == "bgnbd_gamma_gamma"
    assert body["model_version"] == "clv-bgnbd-gg-v1"
    assert body["training_window"]["horizon_days"] == 90
    assert body["training_window"]["customers_scored"] == 5256
    assert body["holdout"]["customers"] == 5256
    # The model wins on MAE and on rank correlation, and it under-states level.
    assert Decimal(body["backtest"]["mae"]) == Decimal("383.1500")
    assert body["backtest"]["baseline_model"] == "trailing_90d"
    assert Decimal(body["backtest"]["baseline_mae"]) == Decimal("410.6400")
    assert body["backtest"]["spearman"] == 0.566345
    assert body["backtest"]["bias_share"] == -0.359389
    assert set(body["candidates"]) == {
        "bgnbd_gamma_gamma",
        "trailing_90d",
        "seasonal_naive",
        "zero",
    }
    assert "not to size a budget" in body["caveat"]
    assert body["run_id"] == "job-seed-clv"


def test_the_executive_overview_carries_the_same_block(client, tokens):
    overview = client.get("/executive/overview", headers=tokens["exec"]).json()
    clv = client.get("/executive/clv", headers=tokens["exec"]).json()
    assert overview["clv"] == clv


def test_a_scored_customer_gets_the_model_number(client, tokens):
    body = client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["analyst"]).json()
    clv = body["clv"]
    assert clv["available"] is True
    assert Decimal(clv["expected_90d_value"]) == Decimal("1200.5000")
    assert clv["p_alive"] == 0.83
    assert clv["unit"] == "GBP"
    assert clv["horizon_days"] == 90
    assert clv["model_version"] == "clv-bgnbd-gg-v1"
    assert Decimal(clv["backtest"]["mae"]) == Decimal("383.1500")


def test_an_unscored_customer_reads_unknown_not_zero(client, tokens):
    body = client.get(f"/customers/{CUSTOMERS[-1]}/360", headers=tokens["analyst"]).json()
    clv = body["clv"]
    assert clv["available"] is False
    assert "unknown, not zero" in clv["reason"]
    assert "expected_90d_value" not in clv
