"""Customer 360 when one person holds two customer identities.

The rule under test: show the link, never merge. Nothing in a response may
silently add two identities together, and a link that has been proposed rather
than confirmed must not affect a single number.
"""

from __future__ import annotations

from api.tests.fixtures import CUSTOMERS


def link(client, tokens, a: str, b: str, status: str = "confirmed", method: str = "operator_asserted"):
    return client.post(
        f"/customers/{a}/links",
        json={
            "other_customer_id": b,
            "method": method,
            "status": status,
            "evidence": "same trading name and delivery address on two invoices",
        },
        headers=tokens["admin"],
    )


def test_confirmed_link_is_shown_and_not_merged(client, tokens):
    assert link(client, tokens, CUSTOMERS[0], CUSTOMERS[1]).status_code == 200

    body = client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["analyst"]).json()
    identity = body["identity"]
    assert identity["identity_status"] == "linked"
    assert identity["is_merged"] is False
    assert {entry["customer_id"] for entry in identity["identities"]} == {CUSTOMERS[0], CUSTOMERS[1]}
    assert identity["links"][0]["status"] == "confirmed"
    assert identity["links"][0]["other_customer_id"] == CUSTOMERS[1]
    assert "not merged" in identity["note"]

    # The primary identity's own numbers are untouched.
    assert body["profile"]["monetary_net"] == "1000.0000"
    assert body["linked_totals"] is None


def test_explicit_sum_is_labelled_and_optional(client, tokens):
    link(client, tokens, CUSTOMERS[0], CUSTOMERS[1])
    body = client.get(
        f"/customers/{CUSTOMERS[0]}/360?include_linked=true", headers=tokens["analyst"]
    ).json()
    totals = body["linked_totals"]
    assert totals["aggregation"] == "explicit_sum_of_identities"
    assert "not a merged customer record" in totals["caveat"]
    assert [entry["customer_id"] for entry in totals["identities"]] == [CUSTOMERS[0], CUSTOMERS[1]]
    assert totals["monetary_net"] == "2250.0000"  # 1000.00 + 1250.00
    assert body["profile"]["monetary_net"] == "1000.0000"


def test_proposed_link_changes_nothing(client, tokens):
    link(client, tokens, CUSTOMERS[0], CUSTOMERS[2], status="proposed", method="probabilistic")
    body = client.get(
        f"/customers/{CUSTOMERS[0]}/360?include_linked=true", headers=tokens["analyst"]
    ).json()
    assert body["identity"]["identity_status"] == "proposed_link"
    assert body["identity"]["is_merged"] is False
    assert body["linked_totals"] is None
    assert body["profile"]["monetary_net"] == "1000.0000"


def test_a_link_cannot_be_recorded_twice_in_two_directions(client, tokens, db):
    link(client, tokens, CUSTOMERS[0], CUSTOMERS[1])
    second = link(client, tokens, CUSTOMERS[1], CUSTOMERS[0])
    assert second.status_code >= 400
    rows = db.query("SELECT customer_id, other_customer_id FROM identity_link")
    assert len(rows) == 1
    assert rows[0]["customer_id"] < rows[0]["other_customer_id"]


def test_only_an_admin_can_assert_a_link(client, tokens):
    for name in ("analyst", "manager", "exec"):
        response = client.post(
            f"/customers/{CUSTOMERS[0]}/links",
            json={"other_customer_id": CUSTOMERS[1], "evidence": "guess"},
            headers=tokens[name],
        )
        assert response.status_code == 403, name


def test_self_link_is_rejected(client, tokens):
    response = link(client, tokens, CUSTOMERS[0], CUSTOMERS[0])
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_link_to_unknown_customer_is_404(client, tokens):
    assert link(client, tokens, CUSTOMERS[0], "cid_ghost").status_code == 404
