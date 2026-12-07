"""Drift: is tonight's population still the one the model was trained on.

Two things are asserted. The arithmetic, with numbers worked out by hand so the
test can disagree with the code: PSI is a share-of-population moved between two
bins, and an identical population has to score exactly zero. And the wiring: a
scoring run under a promoted model writes one drift row for its as_of, the run's
own result carries the reading, and the endpoint serves it with the thresholds
that produced the band.
"""

from __future__ import annotations

from datetime import date

import pytest

from api.repositories import models as registry
from api.tests.fixtures import AS_OF
from worker import drift, training
from worker.drift import decile_edges, psi, reference_distribution

#: Two bins, so the arithmetic is small enough to check by eye.
EDGES = [0.0, 1.5, 3.0]


def test_an_unchanged_population_scores_exactly_zero():
    reference = [1.0] * 80 + [2.0] * 20
    assert psi(reference, reference, EDGES) == 0.0


def test_a_shifted_population_scores_the_hand_computed_value():
    reference = [1.0] * 80 + [2.0] * 20  # shares 0.8 / 0.2
    current = [1.0] * 60 + [2.0] * 40  # shares 0.6 / 0.4
    # (0.6-0.8)*ln(0.6/0.8) + (0.4-0.2)*ln(0.4/0.2) = 0.1962
    assert psi(reference, current, EDGES) == pytest.approx(0.1962, abs=1e-4)
    assert registry.drift_status(psi(reference, current, EDGES)) == "watch"


def test_a_large_shift_crosses_into_alert():
    reference = [1.0] * 90 + [2.0] * 10  # shares 0.9 / 0.1
    current = [1.0] * 70 + [2.0] * 30  # shares 0.7 / 0.3
    # (0.7-0.9)*ln(0.7/0.9) + (0.3-0.1)*ln(0.3/0.1) = 0.2700
    value = psi(reference, current, EDGES)
    assert value == pytest.approx(0.27, abs=1e-4)
    assert registry.drift_status(value) == "alert"


def test_an_emptied_bin_is_penalised_but_finite():
    """A share of zero would make the log infinite; the floor keeps it a number."""
    reference = [1.0] * 50 + [2.0] * 50
    current = [2.0] * 100
    value = psi(reference, current, EDGES)
    assert value > 1.0
    assert value < 20.0
    assert registry.drift_status(value) == "alert"


def test_decile_edges_of_a_constant_feature_still_make_two_bins():
    edges = decile_edges([0.0] * 100)
    assert len(edges) >= 2
    assert edges[0] < edges[-1]
    assert psi([0.0] * 100, [0.0] * 100, edges) == 0.0


def test_compute_reports_a_feature_with_no_current_values_rather_than_zero():
    reference = reference_distribution(
        [{"recency_days": float(value)} for value in range(100)],
        [0.1] * 100,
    )
    feature_psi, prediction_psi = drift.compute(reference, [{"other": 1.0}], [0.1] * 5)
    assert feature_psi[0]["feature"] == "recency_days"
    assert feature_psi[0]["psi"] is None
    assert feature_psi[0]["reason"] == "no current values"
    assert prediction_psi is not None


# ---------------------------------------------------------------------------
# A scoring run writes the reading
# ---------------------------------------------------------------------------


@pytest.fixture()
def promoted(db, settings, monkeypatch):
    """A promoted model, built from a controlled frame, ready to score the fixtures."""
    from datetime import timedelta

    from worker import training as trainer

    train_as_ofs = (date(2011, 6, 9), date(2011, 7, 9), date(2011, 8, 9))
    holdout = date(2011, 9, 9)
    frame = []
    for as_of in train_as_ofs + (holdout,):
        for index in range(60):
            recency = float(index * 4)
            frame.append(
                {
                    "as_of": as_of,
                    "customer_id": f"cid_{80000 + index}",
                    "segment": "champions" if index % 2 else "hibernating",
                    "features": {
                        "recency_days": recency,
                        "frequency_orders": float(1 + index % 7),
                        "log_monetary_net": 2.0 + index / 10,
                        "avg_order_value": 20.0 + index,
                        "distinct_products": float(1 + index % 20),
                        "active_months": float(1 + index % 12),
                        "return_rate": (index % 5) / 20,
                        "trend_ratio": 1.0 - index / 200,
                    },
                    "label": 1 if recency > 120 else 0,
                }
            )
    monkeypatch.setattr(
        trainer, "snapshot_as_ofs", lambda db, **kwargs: list(train_as_ofs) + [holdout]
    )
    monkeypatch.setattr(
        trainer,
        "build_frame",
        lambda db, paths, *, as_ofs: (frame, list(train_as_ofs) + [holdout], []),
    )
    row = trainer.train(
        db,
        settings,
        as_of=holdout,
        run_id="job-train-drift",
        min_train_rows=60,
        min_holdout_rows=30,
    )
    assert row["status"] == registry.STATUS_PROMOTED
    assert row["holdout_as_of"] == holdout
    assert holdout < AS_OF, "the reference window must be older than the scored snapshot"
    return row


def test_a_rescore_under_a_promoted_model_writes_a_drift_row(
    client, tokens, runner, db, promoted
):
    from api.repositories import jobs as jobs_repo

    job = jobs_repo.enqueue(
        db,
        kind="rescore",
        payload={},
        as_of=AS_OF,
        requested_by="user-analyst",
        now=__import__("datetime").datetime.now(__import__("datetime").timezone.utc),
    )
    finished = runner.run_job(job["job_id"])
    assert finished["status"] == jobs_repo.SUCCEEDED, finished
    reading = finished["result"]["drift"]
    assert reading["status"] in {"ok", "watch", "alert"}
    assert reading["reference_as_of"] == str(promoted["training_end"])
    assert reading["max_feature_psi"] is not None
    assert finished["result"]["model_version"] == promoted["model_version"]

    # The scores carry the promoted version: promotion changed what the worker
    # wrote, and nothing in the worker changed.
    row = db.one(
        "SELECT DISTINCT model_version FROM customer_score WHERE as_of = " + db.placeholder
        + " AND metric = " + db.placeholder,
        [AS_OF, "churn_risk_90d"],
    )
    assert row is not None
    assert row["model_version"] == promoted["model_version"]

    # And the reading is served, with its thresholds and what they mean.
    body = client.get("/models/drift", headers=tokens["analyst"]).json()
    assert body["model_version"] == promoted["model_version"]
    assert body["status"] == reading["status"]
    assert body["thresholds"]["watch"] == 0.10
    assert body["thresholds"]["alert"] == 0.25
    assert "population stability index" in body["threshold_meaning"]
    assert body["status_meaning"]
    assert body["rows"] == 8

    series = client.get("/models/drift/history", headers=tokens["analyst"]).json()
    assert series["count"] == 1
    assert series["series"][0]["as_of"] == AS_OF.isoformat()


def test_a_rescore_under_the_rule_source_records_no_drift(client, tokens, runner):
    from api.repositories import jobs as jobs_repo

    job = jobs_repo.enqueue(
        db=runner.db,
        kind="rescore",
        payload={},
        as_of=AS_OF,
        requested_by="user-analyst",
        now=__import__("datetime").datetime.now(__import__("datetime").timezone.utc),
    )
    finished = runner.run_job(job["job_id"])
    assert finished["status"] == jobs_repo.SUCCEEDED, finished
    reading = finished["result"]["drift"]
    assert reading["status"] == "not_applicable"
    assert "nothing to measure drift against" in reading["reason"]

    response = client.get("/models/drift", headers=tokens["analyst"])
    assert response.status_code == 404
    assert response.json()["error"]["detail"]["reason"] == "no_drift_row"


def test_a_rerun_of_the_same_as_of_replaces_the_reading(client, tokens, runner, db, promoted):
    from api.repositories import jobs as jobs_repo

    now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    for _ in range(2):
        job = jobs_repo.enqueue(
            db, kind="rescore", payload={}, as_of=AS_OF, requested_by="user-analyst", now=now
        )
        assert runner.run_job(job["job_id"])["status"] == jobs_repo.SUCCEEDED
    rows = db.query(
        "SELECT as_of FROM model_drift WHERE model_version = " + db.placeholder,
        [promoted["model_version"]],
    )
    assert len(rows) == 1, "one reading per model version and as_of, replaced not appended"


def test_the_training_reference_is_stored_with_the_artifact(db, settings, promoted):
    artifact = promoted["artifact"]
    reference = artifact["reference"]
    assert set(reference["features"]) == set(training.FEATURES)
    for spec in reference["features"].values():
        assert len(spec["edges"]) == len(spec["shares"]) + 1
        assert sum(spec["shares"]) == pytest.approx(1.0)
    assert sum(reference["prediction"]["shares"]) == pytest.approx(1.0)
