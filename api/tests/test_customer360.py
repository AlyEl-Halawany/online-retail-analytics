"""The customer 360 contract.

These tests are the contract: a frontend is built against this shape, so the
shape is asserted field by field, including the parts that exist only to make a
number explainable (``basis``) and the parts that exist to keep an identity
honest (``identity_status``, ``is_merged``).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from api.tests.fixtures import AS_OF, CUSTOMERS


def test_shape_and_basis(client, tokens):
    response = client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["analyst"])
    assert response.status_code == 200, response.text
    body = response.json()

    basis = body["basis"]
    assert basis["as_of"] == AS_OF.isoformat()
    assert basis["model_version"] == "rfm-rules-1"
    assert basis["feature_set_version"] == "fs1"
    assert basis["run_id"] == "job-seed"
    assert basis["stale"] is False
    assert basis["age_hours"] is not None and basis["age_hours"] < 36
    assert set(basis["datasets"]) == {"customer_profile", "customer_score"}

    assert body["identity"]["identity_status"] == "single"
    assert body["identity"]["is_merged"] is False
    assert body["identity"]["identities"][0]["customer_id"] == CUSTOMERS[0]

    assert body["profile"]["customer_id"] == CUSTOMERS[0]
    assert body["profile"]["monetary_net"] == "1000.0000"

    metrics = {score["metric"]: score for score in body["scores"]}
    assert set(metrics) == {"rfm_score", "monetary_net"}
    for score in metrics.values():
        assert score["model_version"] == "rfm-rules-1"
        assert score["feature_set_version"] == "fs1"
        assert score["run_id"] == "job-seed"
        assert score["source"] == "rule"

    assert [row["segment"] for row in body["segments"]] == ["champions"]

    transactions = body["transactions"]
    assert transactions["source"] == "precomputed_recent_window"
    assert len(transactions["items"]) == 3
    assert transactions["full_history_endpoint"] == f"/customers/{CUSTOMERS[0]}/transactions"

    action = body["recommended_next_action"]
    assert action["action"] == "protect_and_expand"
    assert action["is_estimate"] is False
    assert action["basis"]["source"] == "rule"
    assert action["basis"]["segment"] == "champions"
    assert "rfm_score" in action["basis"]["metrics_used"]


def test_stale_snapshot_is_shown_with_its_age_and_the_action_degrades(client, tokens, db):
    old = datetime.now(timezone.utc) - timedelta(hours=72)
    db.execute("UPDATE data_freshness SET refreshed_at = ? WHERE dataset = 'customer_score'", [old])

    body = client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["analyst"]).json()
    assert body["basis"]["stale"] is True
    assert any("past its" in warning for warning in body["basis"]["warnings"])
    # The numbers are still shown, with their age, rather than hidden.
    assert body["scores"]
    assert body["recommended_next_action"]["basis"]["source"] == "rule_fallback"


def test_missing_freshness_record_is_not_reported_as_fresh(client, tokens, db):
    db.execute("DELETE FROM data_freshness WHERE dataset = 'customer_profile'")
    body = client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["analyst"]).json()
    assert body["basis"]["stale"] is True
    assert body["basis"]["datasets"]["customer_profile"]["status"] == "unknown"
    assert any("no freshness record" in warning for warning in body["basis"]["warnings"])


def test_unattributed_identity_has_no_scores_and_says_so(client, tokens):
    body = client.get("/customers/cid_unattributed/360", headers=tokens["analyst"]).json()
    assert body["identity"]["identity_status"] == "unattributed"
    assert body["scores"] == []
    assert "unattributed" in body["identity"]["note"]


def test_segment_scope_withholds_a_customer_rather_than_confirming_it(client, tokens):
    # The manager is assigned champions only; this customer is at_risk.
    assert client.get(f"/customers/{CUSTOMERS[3]}/360", headers=tokens["manager"]).status_code == 404
    assert client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["manager"]).status_code == 200
    # A manager with no assignment sees nobody.
    assert client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["manager_none"]).status_code == 404


def test_out_of_scope_refusal_is_audited(client, tokens, db):
    client.get(f"/customers/{CUSTOMERS[3]}/360", headers=tokens["manager"])
    rows = db.query(
        "SELECT resource_id, outcome, reason FROM audit_event WHERE outcome = 'denied' "
        "AND resource_type = 'customer'"
    )
    assert any(row["resource_id"] == CUSTOMERS[3] and row["reason"] == "segment_out_of_scope" for row in rows)


def test_a_view_leaves_exactly_one_audit_row(client, tokens, db):
    before = db.scalar("SELECT count(*) FROM audit_event")
    client.get(f"/customers/{CUSTOMERS[1]}/360", headers=tokens["analyst"])
    rows = db.query(
        "SELECT actor_id, action, resource_type, resource_id, outcome, as_of, request_id "
        "FROM audit_event WHERE resource_id = ?",
        [CUSTOMERS[1]],
    )
    assert len(rows) == 1
    assert int(db.scalar("SELECT count(*) FROM audit_event")) == int(before) + 1
    assert rows[0]["action"] == "customer:read"
    assert rows[0]["outcome"] == "allowed"
    assert rows[0]["actor_id"] == "user-analyst"
    assert rows[0]["request_id"]


def test_unknown_customer_is_404_and_audited(client, tokens, db):
    response = client.get("/customers/cid_nope/360", headers=tokens["analyst"])
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
    rows = db.query("SELECT outcome FROM audit_event WHERE resource_id = 'cid_nope'")
    assert [row["outcome"] for row in rows] == ["not_found"]


def test_segment_member_list_is_scoped_and_audited(client, tokens, db):
    response = client.get("/segments/champions/members", headers=tokens["analyst"])
    assert response.status_code == 200
    body = response.json()
    assert {row["customer_id"] for row in body["items"]} == set(CUSTOMERS[:3])
    assert body["basis"]["as_of"] == AS_OF.isoformat()

    refused = client.get("/segments/at_risk/members", headers=tokens["manager"])
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "out_of_scope"


def test_aggregate_segment_summary(client, tokens):
    body = client.get("/segments", headers=tokens["exec"]).json()
    assert body["segment_version"] == "rfm:fs1"
    assert {row["segment"] for row in body["rows"]} == {"champions", "at_risk", "hibernating"}
    assert body["rows"][0]["revenue_net"] == "4200.0000"
    assert body["basis"]["as_of"] == AS_OF.isoformat()


def test_cohort_matrix_is_an_aggregate(client, tokens):
    body = client.get("/segments/cohort", headers=tokens["exec"]).json()
    assert len(body["cells"]) == 3
    assert body["cells"][0]["cohort_month"] == "2011-10-01"
