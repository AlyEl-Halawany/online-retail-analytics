"""The service contract: determinism, tagging, idempotency, and the holdout.

These are the properties the brief asks each service to have. The ones that need
the real extract skip on a clone without a warehouse; the ones that do not, run
anywhere.
"""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from services.forecast import compute as forecast_compute

AS_OF = date(2011, 12, 9)


# ---------------------------------------------------------------------------
# Forecast: pure, so it can be tested without a warehouse
# ---------------------------------------------------------------------------


def _series(months: int = 24, seed: int = 2) -> pd.DataFrame:
    import numpy as np

    rng = np.random.default_rng(seed)
    rows = []
    for index in range(months):
        year, month = 2009 + (11 + index) // 12, (11 + index) % 12 + 1
        base = 600_000 + 20_000 * index
        seasonal = 1.0 + 0.6 * (1.0 if month in (10, 11) else 0.0) + 0.1 * rng.standard_normal()
        rows.append(
            {
                "month": date(year, month, 1),
                "month_end": date(year, month, 28),
                "days_in_month": 30,
                "days_observed": 30,
                "coverage": 1.0,
                "status": "complete",
                "sale_revenue": base * seasonal,
                "credit_revenue": 0.0,
                "net_revenue": base * seasonal,
                "sale_invoices": 1000,
                "customers": 800,
                "lines": 5000,
            }
        )
    frame = pd.DataFrame(rows)
    partial = frame.iloc[[-1]].copy()
    partial["status"] = "partial"
    partial["days_observed"] = 9
    partial["month"] = date(2011, 12, 1)
    return pd.concat([frame, partial], ignore_index=True)


def test_forecast_is_deterministic():
    monthly = _series()
    first, table = forecast_compute.compute(monthly, AS_OF)
    second, other = forecast_compute.compute(monthly.sample(frac=1.0, random_state=4), AS_OF)
    assert first["forecast"] == second["forecast"]
    assert first["backtest"]["models"] == second["backtest"]["models"]
    pd.testing.assert_frame_equal(table, other)


def test_seasonal_naive_is_the_reference_and_is_scored():
    payload, _ = forecast_compute.compute(_series(), AS_OF)
    assert payload["backtest"]["reference"] == "seasonal_naive"
    assert payload["backtest"]["models"]["seasonal_naive"]["origins"] > 0
    assert payload["backtest"]["models"]["seasonal_naive"]["mae"] > 0


def test_partial_month_is_excluded_from_fitting():
    payload, _ = forecast_compute.compute(_series(), AS_OF)
    assert payload["series"]["partial_months"]
    assert payload["series"]["complete_months"] == payload["series"]["months_total"] - len(
        payload["series"]["partial_months"]
    )


def test_intervals_never_go_below_zero():
    monthly = _series()
    # Force a large downward residual by making the last months collapse.
    monthly.loc[monthly.index[-3:], "net_revenue"] = 1000.0
    payload, _ = forecast_compute.compute(monthly, AS_OF)
    assert all(row["low_80"] is None or row["low_80"] >= 0 for row in payload["forecast"])


# ---------------------------------------------------------------------------
# The published artifacts, against the real warehouse
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def artifacts(loaded_paths, store, tmp_path_factory):
    root = tmp_path_factory.mktemp("outputs")
    from services.clv import service as clv_service
    from services.cohort import service as cohort_service
    from services.forecast import service as forecast_service
    from services.rfm import service as rfm_service

    return {
        "rfm": rfm_service.run(AS_OF, paths=loaded_paths, store=store, root=root),
        "cohort": cohort_service.run(AS_OF, paths=loaded_paths, store=store, root=root),
        "clv": clv_service.run(AS_OF, paths=loaded_paths, store=store, root=root),
        "forecast": forecast_service.run(AS_OF, paths=loaded_paths, store=store, root=root),
    }


@pytest.mark.integration
def test_every_artifact_carries_its_lineage(artifacts):
    for name, artifact in artifacts.items():
        content = artifact.content
        assert content["schema"] == "cip.service_output/1"
        assert content["service"] == name
        assert content["as_of"] == AS_OF.isoformat()
        assert content["feature_set_version"]
        assert content["model_version"]
        assert content["run_id"]
        assert content["payload_hash"].startswith("sha256:")
        assert content["assumptions"], f"{name} recorded no assumptions"


@pytest.mark.integration
def test_rerunning_for_the_same_as_of_reproduces_the_same_payload(artifacts, loaded_paths, store, tmp_path_factory):
    """Idempotent for a given as_of: same numbers, same hash, one artifact path."""
    from services.rfm import service as rfm_service

    root = tmp_path_factory.mktemp("rerun")
    again = rfm_service.run(AS_OF, paths=loaded_paths, store=store, root=root)
    assert again.payload_hash == artifacts["rfm"].payload_hash
    assert again.run_id != artifacts["rfm"].run_id  # a new run, the same answer


@pytest.mark.integration
def test_clv_holdout_is_temporal(artifacts):
    payload = artifacts["clv"].content["payload"]
    start, end = [
        part.strip(" ()") for part in payload["holdout"]["window"].split(",")
    ]
    assert payload["holdout"]["features_at"] == start
    assert payload["holdout"]["features_at"] < end
    assert payload["winner"] in payload["evaluation"]
    for name in ("bgnbd_gamma_gamma", "trailing_90d", "seasonal_naive"):
        assert payload["evaluation"][name]["customers"] == payload["holdout"]["customers"]


@pytest.mark.integration
def test_cohort_aggregates_ignore_censored_cells(artifacts):
    payload = artifacts["cohort"].content["payload"]
    assert payload["cells"]["censored"] > 0
    assert payload["cells"]["partial"] >= 1
    for row in payload["series"]:
        if row["period"] == 0:
            assert row["unweighted"] == pytest.approx(1.0)
