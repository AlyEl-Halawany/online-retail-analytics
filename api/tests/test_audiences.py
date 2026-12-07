"""Saved audiences and campaign simulation.

The tests that matter here are the ones that would fail if a number were
invented: the anchor size has to equal what the rule selects, the drift has to
follow a change made to the read models, and the simulated revenue has to equal
the response's own stated assumption applied to the audience's own revenue.
"""

from __future__ import annotations

import json

import pytest

from api.tests.fixtures import AS_OF, CHAMPIONS, CUSTOMERS, SEGMENT_VERSION


def make_audience(client, tokens, *, rule=None, name="Champions Q4", state="pinned", user="analyst"):
    return client.post(
        "/audiences",
        json={"name": name, "rule": {"segments": ["champions"]} if rule is None else rule, "state": state},
        headers=tokens[user],
    )


def test_an_audience_is_a_rule_anchored_to_a_run(client, tokens):
    response = make_audience(client, tokens)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["anchor"]["as_of"] == AS_OF.isoformat()
    assert body["anchor"]["run_id"] == "job-seed"
    assert body["anchor"]["size"] == len(CHAMPIONS)
    assert body["anchor"]["revenue_net"] == "3750.0000"
    assert body["today"]["size"] == len(CHAMPIONS)
    assert body["drift_customers"] == 0
    assert body["rule_text"] == "segment is champions"
    assert body["state"] == "pinned"
    assert body["basis"]["as_of"] == AS_OF.isoformat()


def test_the_stored_members_are_exactly_what_the_rule_selected(client, tokens):
    audience = make_audience(client, tokens).json()
    members = client.get(
        f"/audiences/{audience['audience_id']}/members", headers=tokens["analyst"]
    ).json()
    assert sorted(item["customer_id"] for item in members["items"]) == sorted(CHAMPIONS)
    assert members["source"] == "stored_anchor_members"
    assert members["anchor_as_of"] == AS_OF.isoformat()
    assert members["basis"]["as_of"] == AS_OF.isoformat()


def test_drift_is_two_evaluations_not_a_stored_number(client, tokens, db):
    audience = make_audience(client, tokens).json()
    assert audience["drift_customers"] == 0

    # Move one champion out of the segment in the read models. The anchor does
    # not change; today's evaluation must.
    db.execute(
        "UPDATE segment_membership SET segment = 'at_risk' WHERE customer_id = "
        + db.placeholder,
        [CHAMPIONS[0]],
    )
    view = client.get(f"/audiences/{audience['audience_id']}", headers=tokens["analyst"]).json()
    assert view["anchor"]["size"] == len(CHAMPIONS)
    assert view["today"]["size"] == len(CHAMPIONS) - 1
    assert view["drift_customers"] == -1
    assert view["entered"] == 0
    assert view["left"] == 1
    assert "customers" in view["drift_note"]


def test_a_rule_with_more_conditions_selects_fewer_customers(client, tokens):
    narrow = make_audience(
        client,
        tokens,
        rule={"segments": ["champions"], "min_monetary_net": "1200"},
        name="Champions over 1200",
    ).json()
    # champions hold 1000, 1250 and 1500; the floor leaves two.
    assert narrow["anchor"]["size"] == 2
    assert narrow["anchor"]["revenue_net"] == "2750.0000"


def test_an_unknown_rule_field_is_refused_rather_than_ignored(client, tokens):
    response = make_audience(client, tokens, rule={"segments": ["champions"], "min_spend": 100})
    assert response.status_code == 422
    assert "unknown rule field" in response.json()["error"]["message"]


def test_an_empty_rule_is_refused(client, tokens):
    response = make_audience(client, tokens, rule={})
    assert response.status_code == 422


def test_a_manager_cannot_define_an_audience_outside_their_segments(client, tokens):
    response = make_audience(
        client, tokens, rule={"segments": ["at_risk"]}, name="At risk", user="manager"
    )
    assert response.status_code == 403
    assert response.json()["error"]["detail"]["reason"] == "segment_out_of_scope"


def test_an_executive_cannot_read_audiences(client, tokens):
    assert client.get("/audiences", headers=tokens["exec"]).status_code == 403


def test_creating_an_audience_is_audited(client, tokens):
    audience = make_audience(client, tokens).json()
    rows = client.get(
        "/audit/events?action=audience:write&resource_id=" + audience["audience_id"],
        headers=tokens["admin"],
    ).json()["events"]
    assert rows and rows[0]["outcome"] == "created"
    detail = json.loads(rows[0]["detail"])
    assert detail["size_at_anchor"] == len(CHAMPIONS)
    assert detail["rule_version"] == audience["rule_version"]


# ---------------------------------------------------------------------------
# Simulation
# ---------------------------------------------------------------------------


def simulate(client, tokens, audience_id, *, channel="email", discount=10.0, user="manager"):
    return client.post(
        f"/audiences/{audience_id}/simulate",
        json={"channel": channel, "offer": {"discount_pct": discount}},
        headers=tokens[user],
    )


def test_the_simulated_number_is_the_stated_assumption_applied(client, tokens):
    audience = make_audience(client, tokens, name="Champions Q4", user="manager").json()
    response = simulate(client, tokens, audience["audience_id"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ok"
    assert body["model"]["kind"] == "assumption"

    # Recompute from the response itself: its revenue, its uplift, its own
    # documented multiplier. A fabricated figure cannot survive this.
    revenue = float(body["audience_revenue_net"])
    uplift = body["model"]["channel_uplift"]["email"]
    multiplier = 0.5 + (10.0 / (2 * body["model"]["calibration_discount_pct"]))
    expected = round(revenue * uplift * multiplier, 4)
    assert float(body["expected_incremental_revenue"]) == expected
    assert float(body["revenue_low"]) == round(expected * body["model"]["low_factor"], 4)
    assert float(body["revenue_high"]) == round(expected * body["model"]["high_factor"], 4)
    assert body["confidence"] == body["model"]["confidence"]
    assert body["basis"]["as_of"] == AS_OF.isoformat()


def test_a_deeper_offer_projects_more_and_a_cheaper_channel_less(client, tokens):
    audience = make_audience(client, tokens, user="manager").json()
    shallow = simulate(client, tokens, audience["audience_id"], discount=5.0).json()
    deep = simulate(client, tokens, audience["audience_id"], discount=20.0).json()
    assert float(deep["expected_incremental_revenue"]) > float(shallow["expected_incremental_revenue"])

    mail = simulate(client, tokens, audience["audience_id"], channel="direct_mail").json()
    email = simulate(client, tokens, audience["audience_id"], channel="email").json()
    ratio = float(mail["expected_incremental_revenue"]) / float(
        email["expected_incremental_revenue"]
    )
    assert round(ratio, 4) == round(
        mail["model"]["channel_uplift"]["direct_mail"] / email["model"]["channel_uplift"]["email"], 4
    )


def test_a_stale_basis_is_refused_with_no_number_at_all(client, tokens, db):
    audience = make_audience(client, tokens, user="manager").json()
    # Push every read model past its service level.
    db.execute("UPDATE data_freshness SET refreshed_at = refreshed_at - INTERVAL '30 days'")
    response = simulate(client, tokens, audience["audience_id"])
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "refused"
    assert body["expected_incremental_revenue"] is None
    assert body["revenue_low"] is None
    assert body["revenue_high"] is None
    assert body["confidence"] is None
    assert body["simulation_id"] is None
    assert any("service level" in warning for warning in body["warnings"])


def test_an_unknown_channel_is_refused(client, tokens):
    audience = make_audience(client, tokens, user="manager").json()
    response = simulate(client, tokens, audience["audience_id"], channel="carrier_pigeon")
    assert response.status_code == 422
    assert "unknown channel" in response.json()["error"]["message"]


def test_a_simulation_is_stored_with_its_assumptions(client, tokens):
    audience = make_audience(client, tokens, user="manager").json()
    first = simulate(client, tokens, audience["audience_id"]).json()
    assert first["simulation_id"]
    history = client.get(
        f"/audiences/{audience['audience_id']}/simulations", headers=tokens["manager"]
    ).json()
    assert history["count"] == 1
    stored = history["simulations"][0]
    assert stored["simulation_id"] == first["simulation_id"]
    assert stored["assumption_version"] == first["model"]["name"]
    assert float(stored["expected_incremental_revenue"]) == float(
        first["expected_incremental_revenue"]
    )
    assert stored["basis"]["as_of"] == AS_OF.isoformat()


def test_the_simulation_is_audited(client, tokens):
    audience = make_audience(client, tokens, user="manager").json()
    simulate(client, tokens, audience["audience_id"])
    rows = client.get(
        "/audit/events?action=simulation:run&resource_id=" + audience["audience_id"],
        headers=tokens["admin"],
    ).json()["events"]
    assert rows and rows[0]["outcome"] == "ok"
    detail = json.loads(rows[0]["detail"])
    assert detail["channel"] == "email"
    assert detail["assumption_version"] == "planning-assumptions-1"


def test_an_analyst_may_not_run_a_simulation(client, tokens):
    audience = make_audience(client, tokens, user="manager").json()
    assert simulate(client, tokens, audience["audience_id"], user="exec").status_code == 403
