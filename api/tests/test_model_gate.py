"""The promotion gate: what it takes to replace the model that is scoring.

The interesting cases are the ones where a candidate does **not** win, because
that is the case a registry is for: the incumbent keeps scoring, the candidate
keeps its numbers, and the reason it lost is written down rather than remembered.

Three layers are covered, and they are covered separately on purpose:

* :func:`worker.training.decide` with numbers, so the rule can be read as a rule;
* :func:`worker.training.train` against a controlled frame, so a candidate can be
  made to win or lose deterministically;
* the registry and the API, so a loser cannot be promoted by hand either.
"""

from __future__ import annotations

import random
from datetime import date, timedelta

import pytest

from api.repositories import models as registry
from api.tests.fixtures import AS_OF, CUSTOMERS
from worker import training
from worker.model import FEATURES
from worker.scoring import RULE_MODEL_VERSION, RegistryScoreSource

#: A controlled frame: three training snapshots and one holdout, so the split is
#: time-based and the holdout is the latest snapshot, as it is in production.
TRAIN_AS_OFS = (date(2011, 6, 9), date(2011, 7, 9), date(2011, 8, 9))
HOLDOUT_AS_OF = date(2011, 9, 9)


def _row(as_of: date, index: int, *, features: dict, label: int, segment: str) -> dict:
    return {
        "as_of": as_of,
        "customer_id": f"cid_{90000 + index}",
        "segment": segment,
        "features": features,
        "label": label,
    }


def _features(rng: random.Random, recency: float) -> dict:
    return {
        "recency_days": recency,
        "frequency_orders": float(rng.randint(1, 12)),
        "log_monetary_net": rng.uniform(2.0, 7.0),
        "avg_order_value": rng.uniform(10.0, 200.0),
        "distinct_products": float(rng.randint(1, 40)),
        "active_months": float(rng.randint(1, 12)),
        "return_rate": rng.uniform(0.0, 0.3),
        "trend_ratio": rng.uniform(0.2, 2.0),
    }


def predictive_frame(seed: int = 11) -> list[dict]:
    """Features carry the signal; the rule-based segment does not."""
    rng = random.Random(seed)
    rows = []
    for as_of in TRAIN_AS_OFS + (HOLDOUT_AS_OF,):
        for index in range(120):
            recency = rng.uniform(0, 240)
            label = 1 if recency > 120 else 0
            if rng.random() < 0.05:  # a little label noise, as in real data
                label = 1 - label
            rows.append(
                _row(
                    as_of,
                    index,
                    features=_features(rng, recency),
                    label=label,
                    segment=rng.choice(["champions", "loyal", "hibernating"]),
                )
            )
    return rows


def noise_frame(seed: int = 23) -> list[dict]:
    """The label is unrelated to the features but related to the incumbent's segment.

    That is the case where a fitted model has nothing to add: the rule-based
    source already ranks these customers by recency, and a candidate that cannot
    beat it has to be rejected rather than promoted for being newer.
    """
    rng = random.Random(seed)
    rows = []
    for as_of in TRAIN_AS_OFS + (HOLDOUT_AS_OF,):
        for index in range(120):
            label = 1 if rng.random() < 0.5 else 0
            churned_segment = "hibernating" if label == 1 else "champions"
            if rng.random() < 0.2:
                churned_segment = "at_risk"
            rows.append(
                _row(
                    as_of,
                    index,
                    features=_features(rng, rng.uniform(0, 240)),
                    label=label,
                    segment=churned_segment,
                )
            )
    return rows


@pytest.fixture()
def controlled(monkeypatch):
    """Replace the frame builder so a candidate's fate is decided by the test."""

    def install(frame: list[dict]):
        monkeypatch.setattr(
            training, "snapshot_as_ofs", lambda db, **kwargs: list(TRAIN_AS_OFS) + [HOLDOUT_AS_OF]
        )
        monkeypatch.setattr(
            training,
            "build_frame",
            lambda db, paths, *, as_ofs: (frame, list(TRAIN_AS_OFS) + [HOLDOUT_AS_OF], []),
        )

    return install


# ---------------------------------------------------------------------------
# The rule itself
# ---------------------------------------------------------------------------


def test_a_candidate_below_the_floor_is_rejected():
    decision, reason, delta = training.decide(
        {"auc": 0.51}, {"auc": 0.52}
    )
    assert decision == registry.DECISION_REJECTED
    assert "0.55" in reason and "below" in reason
    assert delta == pytest.approx(-0.01)


def test_a_candidate_that_wins_by_less_than_the_required_gain_is_rejected():
    decision, reason, delta = training.decide({"auc": 0.64}, {"auc": 0.635})
    assert decision == registry.DECISION_REJECTED
    assert "below the 0.01 required" in reason
    assert delta == pytest.approx(0.005)


def test_a_candidate_that_beats_the_incumbent_by_the_required_gain_is_promoted():
    decision, reason, delta = training.decide({"auc": 0.72}, {"auc": 0.66})
    assert decision == registry.DECISION_PROMOTED
    assert "+0.0600" in reason
    assert delta == pytest.approx(0.06)


def test_an_unrankable_candidate_is_rejected_with_a_reason():
    decision, reason, delta = training.decide({"auc": None}, {"auc": 0.66})
    assert decision == registry.DECISION_REJECTED
    assert "one class" in reason
    assert delta is None


# ---------------------------------------------------------------------------
# A whole run
# ---------------------------------------------------------------------------


def test_a_losing_candidate_is_recorded_and_nothing_is_promoted(db, settings, controlled):
    controlled(noise_frame())
    row = training.train(db, settings, as_of=HOLDOUT_AS_OF, run_id="job-train-lose")

    assert row["decision"] == registry.DECISION_REJECTED
    assert row["status"] == registry.STATUS_CANDIDATE
    assert row["delta_auc"] is not None and row["delta_auc"] < training.GATE["min_gain"]
    assert row["metrics"]["auc"] is not None
    assert row["incumbent_metrics"]["auc"] is not None
    assert row["incumbent_version"] == RULE_MODEL_VERSION
    assert "incumbent" in row["decision_reason"]
    assert row["holdout_as_of"] == HOLDOUT_AS_OF
    assert row["train_rows"] == 360
    assert row["holdout_rows"] == 120

    # Nothing was promoted, so the worker is still scoring with the rules.
    assert registry.promoted(db) is None
    source = RegistryScoreSource(db)
    assert source.describe().model_version == RULE_MODEL_VERSION

    # The gate that made the call is on the row, with the incumbent named.
    assert row["gate"]["min_gain"] == training.GATE["min_gain"]
    assert row["gate"]["incumbent"] == RULE_MODEL_VERSION


def test_a_winning_candidate_is_promoted_and_the_worker_scores_with_it(
    db, settings, controlled
):
    controlled(predictive_frame())
    row = training.train(db, settings, as_of=HOLDOUT_AS_OF, run_id="job-train-win")

    assert row["decision"] == registry.DECISION_PROMOTED
    assert row["status"] == registry.STATUS_PROMOTED
    assert row["metrics"]["auc"] > row["incumbent_metrics"]["auc"]
    assert row["promoted_at"] is not None
    assert row["promoted_by"] == "worker:job-train-win"
    assert row["artifact"]["reference"]["features"], "a promoted model carries its reference window"

    live = registry.promoted(db)
    assert live["model_version"] == row["model_version"]

    # The worker asks the registry, so the promoted version scores without a code
    # change: the same class that served rule scores now serves model scores.
    source = RegistryScoreSource(db)
    descriptor = source.describe()
    assert descriptor.model_version == row["model_version"]
    assert descriptor.source == "model"
    assert descriptor.trained_through == TRAIN_AS_OFS[-1]


def test_a_second_candidate_retires_the_one_it_replaces(db, settings, controlled):
    controlled(predictive_frame(seed=11))
    first = training.train(db, settings, as_of=HOLDOUT_AS_OF, run_id="job-train-1")
    controlled(predictive_frame(seed=12))
    second = training.train(db, settings, as_of=HOLDOUT_AS_OF, run_id="job-train-2")

    assert first["model_version"] != second["model_version"]
    assert registry.get(db, first["model_version"])["status"] == registry.STATUS_RETIRED
    assert registry.get(db, second["model_version"])["status"] == registry.STATUS_PROMOTED
    assert registry.promoted(db)["model_version"] == second["model_version"]


def test_rerunning_the_same_training_job_returns_the_same_version(db, settings, controlled):
    controlled(predictive_frame())
    first = training.train(db, settings, as_of=HOLDOUT_AS_OF, run_id="job-train-1")
    again = training.train(db, settings, as_of=HOLDOUT_AS_OF, run_id="job-train-1")

    assert again["model_version"] == first["model_version"]
    assert len(registry.list_versions(db)) == 1
    assert registry.promoted(db)["model_version"] == first["model_version"]


def test_too_little_history_is_recorded_rather_than_fitted(db, settings, warehouse):
    """The fixture warehouse has three months, so no churn label can be observed.

    The honest answer is a registry row that says so: no artifact, no metrics, and
    a reason a reader can act on.
    """
    row = training.train(db, settings, as_of=AS_OF, run_id="job-train-short")

    assert row["decision"] == registry.DECISION_INSUFFICIENT
    assert row["status"] == registry.STATUS_INSUFFICIENT
    assert row["artifact"] is None
    assert row["metrics"] is None
    assert "90 days" in row["decision_reason"]
    assert "censored" in row["decision_reason"]
    assert registry.promoted(db) is None


# ---------------------------------------------------------------------------
# The registry refuses to be a way around the gate
# ---------------------------------------------------------------------------


def test_the_registry_refuses_to_promote_a_version_that_lost(db, settings, controlled):
    controlled(noise_frame())
    row = training.train(db, settings, as_of=HOLDOUT_AS_OF, run_id="job-train-lose")

    with pytest.raises(ValueError) as caught:
        registry.promote(db, row["model_version"], actor="user-admin")
    assert "was not judged promotable" in str(caught.value)
    assert registry.promoted(db) is None


def test_the_promote_endpoint_refuses_a_loser_and_says_why(client, tokens, db, settings, controlled):
    controlled(noise_frame())
    row = training.train(db, settings, as_of=HOLDOUT_AS_OF, run_id="job-train-lose")

    response = client.post(
        f"/models/{row['model_version']}/promote", headers=tokens["admin"]
    )
    assert response.status_code == 409, response.text
    assert response.json()["error"]["detail"]["reason"] == "gate_refused"
    assert registry.promoted(db) is None

    # An analyst cannot promote at all: it is an ops:admin action.
    refused = client.post(
        f"/models/{row['model_version']}/promote", headers=tokens["analyst"]
    )
    assert refused.status_code == 403


def test_a_winning_candidate_is_promoted_over_the_api_and_audited(
    client, tokens, db, settings, controlled
):
    controlled(predictive_frame())
    row = training.train(
        db, settings, as_of=HOLDOUT_AS_OF, run_id="job-train-win", promote=False
    )
    assert row["status"] == registry.STATUS_CANDIDATE

    response = client.post(f"/models/{row['model_version']}/promote", headers=tokens["admin"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == registry.STATUS_PROMOTED
    assert body["promoted_by"] == "user-admin"
    assert body["gate"]["min_gain"] == training.GATE["min_gain"]

    audit = client.get("/audit/events?limit=5", headers=tokens["admin"]).json()
    actions = [event["action"] for event in audit["events"]]
    assert "model:promote" in actions


# ---------------------------------------------------------------------------
# What the API publishes
# ---------------------------------------------------------------------------


def test_the_models_endpoint_reports_nothing_promoted_on_a_fresh_install(client, tokens, db):
    body = client.get("/models", headers=tokens["analyst"]).json()
    assert body["promoted"] is None
    assert body["versions"] == []
    assert body["gate"]["min_gain"] == training.GATE["min_gain"]
    assert any("rule-based" in warning for warning in body["warnings"])

    promoted = client.get("/models/promoted", headers=tokens["analyst"]).json()
    assert promoted["promoted"] is None
    assert promoted["warnings"]


def test_a_promoted_version_and_its_gate_are_readable(client, tokens, db, settings, controlled):
    controlled(predictive_frame())
    row = training.train(db, settings, as_of=HOLDOUT_AS_OF, run_id="job-train-win")

    listing = client.get("/models", headers=tokens["analyst"]).json()
    assert listing["promoted"]["model_version"] == row["model_version"]
    assert listing["promoted"]["delta_auc"] == pytest.approx(row["delta_auc"])

    detail = client.get(f"/models/{row['model_version']}", headers=tokens["analyst"]).json()
    assert detail["decision"] == registry.DECISION_PROMOTED
    assert detail["artifact"]["features"] == list(FEATURES)
    assert len(detail["artifact"]["weights"]) == len(FEATURES)
    assert detail["gate"]["min_auc"] == training.GATE["min_auc"]

    missing = client.get("/models/nope", headers=tokens["analyst"])
    assert missing.status_code == 404


def test_the_train_job_kind_is_accepted_from_an_analyst(client, tokens):
    response = client.post(
        "/jobs",
        json={"kind": "train_model", "as_of": (AS_OF + timedelta(days=1)).isoformat()},
        headers=tokens["analyst"],
    )
    assert response.status_code == 202, response.text
    assert response.json()["job"]["kind"] == "train_model"


def test_a_marketing_manager_cannot_commission_training(client, tokens):
    response = client.post(
        "/jobs",
        json={"kind": "train_model", "as_of": AS_OF.isoformat()},
        headers=tokens["manager"],
    )
    assert response.status_code == 403


def test_the_fixture_customers_still_score_under_the_rules(client, tokens, db):
    """A registry that has never seen a model must not change the default path."""
    body = client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["analyst"]).json()
    assert {score["model_version"] for score in body["scores"]} == {RULE_MODEL_VERSION}
