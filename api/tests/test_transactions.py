"""The one bounded analytical read on the request path."""

from __future__ import annotations

from api.tests.fixtures import CUSTOMERS


def test_history_comes_from_the_fact_table_within_its_cap(client, tokens):
    response = client.get(
        f"/customers/{CUSTOMERS[0]}/transactions?limit=3", headers=tokens["analyst"]
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["limit"] == 3
    assert len(body["items"]) == 3
    assert body["truncated"] is True  # more lines exist than the caller asked for
    assert body["row_cap"] == 200_000
    assert body["duration_ms"] >= 0
    assert body["basis"]["as_of"] is not None
    first = body["items"][0]
    assert first["customer_key"] == CUSTOMERS[0].removeprefix("cid_")
    assert first["fact_kind"] == "sale"
    assert first["line_revenue"] is not None


def test_row_cap_and_limit_are_both_applied(client, tokens):
    body = client.get(
        f"/customers/{CUSTOMERS[0]}/transactions?limit=500", headers=tokens["analyst"]
    ).json()
    assert len(body["items"]) <= 500
    assert body["row_cap"] == 200_000


def test_credits_can_be_excluded(client, tokens):
    body = client.get(
        f"/customers/{CUSTOMERS[0]}/transactions?include_credits=false", headers=tokens["analyst"]
    ).json()
    assert all(item["fact_kind"] == "sale" for item in body["items"])


def test_history_is_scoped_and_audited(client, tokens, db):
    client.get(f"/customers/{CUSTOMERS[0]}/transactions", headers=tokens["analyst"])
    rows = db.query(
        "SELECT action, outcome, detail FROM audit_event WHERE action = 'customer:transactions'"
    )
    assert rows and rows[-1]["outcome"] == "allowed"
    assert "rows_returned" in rows[-1]["detail"]

    # A segment-scoped role cannot read line items at all, so the refusal is at
    # the action, before the scope is consulted.
    assert (
        client.get(f"/customers/{CUSTOMERS[3]}/transactions", headers=tokens["manager"]).status_code
        == 403
    )


def test_a_manager_may_not_read_line_items(client, tokens):
    response = client.get(f"/customers/{CUSTOMERS[0]}/transactions", headers=tokens["manager"])
    assert response.status_code == 403
    assert response.json()["error"]["detail"]["reason"] == "role_not_permitted"


def test_linked_history_is_opt_in_and_labelled(client, tokens):
    client.post(
        f"/customers/{CUSTOMERS[0]}/links",
        json={
            "other_customer_id": CUSTOMERS[1],
            "status": "confirmed",
            "evidence": "same trading name on two invoices",
        },
        headers=tokens["admin"],
    )
    single = client.get(
        f"/customers/{CUSTOMERS[0]}/transactions?limit=100", headers=tokens["analyst"]
    ).json()
    linked = client.get(
        f"/customers/{CUSTOMERS[0]}/transactions?limit=100&include_linked=true",
        headers=tokens["analyst"],
    ).json()
    assert linked["include_linked"] is True
    assert len(linked["items"]) > len(single["items"])
    assert {item["customer_key"] for item in linked["items"]} == {"10001", "10002"}
