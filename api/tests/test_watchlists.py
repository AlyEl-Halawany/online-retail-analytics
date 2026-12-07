"""Watchlists.

The reason field is the point of the feature, so the tests treat it that way: a
watchlist without one is refused, a customer outside a manager's segments cannot
be added (and gets 404, not 403), and every read and change is in the audit log.
"""

from __future__ import annotations

import json

from api.tests.fixtures import CHAMPIONS, CUSTOMERS


def make_list(client, tokens, *, name="Renewal risk", reason="renewal call booked", user="analyst"):
    return client.post(
        "/watchlists", json={"name": name, "reason": reason}, headers=tokens[user]
    )


def test_a_watchlist_needs_a_reason(client, tokens):
    response = client.post(
        "/watchlists", json={"name": "No reason"}, headers=tokens["analyst"]
    )
    assert response.status_code == 422


def test_a_watchlist_round_trips(client, tokens):
    created = make_list(client, tokens)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["name"] == "Renewal risk"
    assert body["reason"] == "renewal call booked"
    assert body["created_by"] == "user-analyst"

    listed = client.get("/watchlists", headers=tokens["analyst"]).json()
    assert [row["watchlist_id"] for row in listed["watchlists"]] == [body["watchlist_id"]]
    assert listed["watchlists"][0]["member_count"] == 0


def test_members_are_added_listed_and_removed(client, tokens):
    watchlist = make_list(client, tokens).json()
    added = client.post(
        f"/watchlists/{watchlist['watchlist_id']}/members",
        json={"customer_id": CUSTOMERS[0], "note": "asked for a call back"},
        headers=tokens["analyst"],
    )
    assert added.status_code == 201, added.text
    assert added.json()["customer_id"] == CUSTOMERS[0]

    members = client.get(
        f"/watchlists/{watchlist['watchlist_id']}/members", headers=tokens["analyst"]
    ).json()
    assert [item["customer_id"] for item in members["items"]] == [CUSTOMERS[0]]
    assert members["items"][0]["note"] == "asked for a call back"
    assert members["items"][0]["segments"] == ["champions"]
    assert members["basis"]["as_of"] is not None

    removed = client.delete(
        f"/watchlists/{watchlist['watchlist_id']}/members/{CUSTOMERS[0]}",
        headers=tokens["analyst"],
    )
    assert removed.status_code == 200
    assert removed.json()["removed"] is True
    after = client.get(
        f"/watchlists/{watchlist['watchlist_id']}/members", headers=tokens["analyst"]
    ).json()
    assert after["count"] == 0


def test_adding_the_same_customer_twice_is_a_conflict(client, tokens):
    watchlist = make_list(client, tokens).json()
    path = f"/watchlists/{watchlist['watchlist_id']}/members"
    assert client.post(path, json={"customer_id": CUSTOMERS[0]}, headers=tokens["analyst"]).status_code == 201
    again = client.post(path, json={"customer_id": CUSTOMERS[0]}, headers=tokens["analyst"])
    assert again.status_code == 409


def test_an_unknown_customer_is_404_not_403(client, tokens):
    watchlist = make_list(client, tokens).json()
    response = client.post(
        f"/watchlists/{watchlist['watchlist_id']}/members",
        json={"customer_id": "cid_nobody"},
        headers=tokens["analyst"],
    )
    assert response.status_code == 404


def test_a_manager_cannot_watch_a_customer_outside_their_segments(client, tokens):
    watchlist = make_list(client, tokens, user="manager").json()
    # The manager is scoped to champions; at_risk is outside it.
    response = client.post(
        f"/watchlists/{watchlist['watchlist_id']}/members",
        json={"customer_id": CUSTOMERS[4]},
        headers=tokens["manager"],
    )
    assert response.status_code == 404

    inside = client.post(
        f"/watchlists/{watchlist['watchlist_id']}/members",
        json={"customer_id": CHAMPIONS[0]},
        headers=tokens["manager"],
    )
    assert inside.status_code == 201


def test_an_executive_cannot_use_watchlists(client, tokens):
    assert client.get("/watchlists", headers=tokens["exec"]).status_code == 403
    assert make_list(client, tokens, user="exec").status_code == 403


def test_every_change_is_audited(client, tokens):
    watchlist = make_list(client, tokens).json()
    client.post(
        f"/watchlists/{watchlist['watchlist_id']}/members",
        json={"customer_id": CUSTOMERS[0]},
        headers=tokens["analyst"],
    )
    rows = client.get(
        "/audit/events?action=watchlist:write&resource_id=" + watchlist["watchlist_id"],
        headers=tokens["admin"],
    ).json()["events"]
    outcomes = [row["outcome"] for row in rows]
    assert "created" in outcomes and "member_added" in outcomes
    added = next(row for row in rows if row["outcome"] == "member_added")
    assert json.loads(added["detail"])["customer_id"] == CUSTOMERS[0]
