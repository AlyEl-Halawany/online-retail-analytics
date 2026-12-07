"""Role administration.

Two rules earn their tests here because both are ways to lock a tenant out of
its own product: an admin cannot demote themselves, and the last active admin
cannot be demoted at all. The third thing tested is that a role change is real
immediately, because the principal is rebuilt from the database on every request
rather than read from the token.
"""

from __future__ import annotations

import json

from api.tests.fixtures import CUSTOMERS, PASSWORD


def users(client, tokens):
    response = client.get("/admin/users", headers=tokens["admin"])
    assert response.status_code == 200, response.text
    return {row["email"]: row for row in response.json()["users"]}


def patch(client, tokens, user_id, **body):
    return client.patch(f"/admin/users/{user_id}", json=body, headers=tokens["admin"])


def test_users_are_listed_with_roles_and_assignments(client, tokens):
    listing = users(client, tokens)
    assert listing["analyst@example.com"]["role"] == "analyst"
    assert listing["manager@example.com"]["allowed_segments"] == ["champions"]
    assert listing["manager_none@example.com"]["allowed_segments"] is None
    assert listing["admin@example.com"]["is_active"] is True
    assert "password_hash" not in listing["analyst@example.com"]


def test_a_promotion_takes_effect_on_the_next_request(client, tokens):
    executive = users(client, tokens)["exec@example.com"]
    # An executive cannot read a customer today.
    assert client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["exec"]).status_code == 403

    promoted = patch(client, tokens, executive["user_id"], role="analyst")
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["role"] == "analyst"

    # The same token, one request later, now works: the role lives in the
    # database, not in the token.
    assert client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["exec"]).status_code == 200


def test_a_demotion_takes_effect_too(client, tokens):
    analyst = users(client, tokens)["analyst@example.com"]
    assert patch(client, tokens, analyst["user_id"], role="executive").status_code == 200
    assert client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["analyst"]).status_code == 403
    assert client.get("/segments", headers=tokens["analyst"]).status_code == 200


def test_segments_can_be_reassigned(client, tokens):
    manager = users(client, tokens)["manager_none@example.com"]
    assert client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["manager_none"]).status_code == 404
    assert patch(
        client, tokens, manager["user_id"], allowed_segments=["champions"]
    ).status_code == 200
    assert client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["manager_none"]).status_code == 200


def test_an_admin_cannot_change_their_own_role(client, tokens):
    admin = users(client, tokens)["admin@example.com"]
    response = patch(client, tokens, admin["user_id"], role="analyst")
    assert response.status_code == 409
    assert response.json()["error"]["detail"]["reason"] == "self_role_change"


def test_an_admin_cannot_lock_the_tenant_out_of_its_own_admin(client, tokens, db):
    """The invariant is that one active admin always remains.

    It holds structurally: an admin cannot change their own role, so the actor
    is always still an admin afterwards. The explicit count in the route is the
    backstop for the day someone relaxes that rule, so what is tested here is
    the reachable behaviour: another admin can demote this one, and then the
    remaining admin still cannot demote themselves.
    """
    from datetime import datetime, timezone

    from api.repositories import users as users_repo
    from auth.passwords import hash_password

    users_repo.create_user(
        db,
        user_id="user-second-admin",
        email="second@example.com",
        display_name="Second Admin",
        role="admin",
        password_hash=hash_password(PASSWORD),
        now=datetime.now(timezone.utc),
    )
    second = client.post(
        "/auth/token", json={"email": "second@example.com", "password": PASSWORD}
    ).json()["access_token"]
    second_headers = {"Authorization": f"Bearer {second}"}

    original = users(client, tokens)["admin@example.com"]
    demoted = client.patch(
        f"/admin/users/{original['user_id']}", json={"role": "analyst"}, headers=second_headers
    )
    assert demoted.status_code == 200, demoted.text
    assert client.get("/audit/events", headers=tokens["admin"]).status_code == 403

    # The remaining admin is the only one, and still cannot demote themselves.
    self_demote = client.patch(
        "/admin/users/user-second-admin", json={"role": "analyst"}, headers=second_headers
    )
    assert self_demote.status_code == 409
    assert self_demote.json()["error"]["detail"]["reason"] == "self_role_change"
    remaining = client.get("/admin/users", headers=second_headers).json()["users"]
    assert [row["role"] for row in remaining].count("admin") == 1


def test_an_unknown_role_is_refused(client, tokens):
    analyst = users(client, tokens)["analyst@example.com"]
    response = patch(client, tokens, analyst["user_id"], role="superuser")
    assert response.status_code == 422
    assert "unknown role" in response.json()["error"]["message"]


def test_an_empty_change_is_refused(client, tokens):
    analyst = users(client, tokens)["analyst@example.com"]
    assert patch(client, tokens, analyst["user_id"]).status_code == 422


def test_a_role_change_is_audited_with_before_and_after(client, tokens):
    analyst = users(client, tokens)["analyst@example.com"]
    patch(client, tokens, analyst["user_id"], role="executive")
    rows = client.get(
        "/audit/events?action=user:admin&resource_id=" + analyst["user_id"],
        headers=tokens["admin"],
    ).json()["events"]
    assert rows and rows[0]["outcome"] == "updated"
    detail = json.loads(rows[0]["detail"])
    assert detail["before"]["role"] == "analyst"
    assert detail["after"]["role"] == "executive"


def test_only_an_admin_may_administer_users(client, tokens):
    for name in ("analyst", "manager", "exec"):
        assert client.get("/admin/users", headers=tokens[name]).status_code == 403
    analyst = users(client, tokens)["analyst@example.com"]
    for name in ("analyst", "manager", "exec"):
        response = client.patch(
            f"/admin/users/{analyst['user_id']}", json={"role": "admin"}, headers=tokens[name]
        )
        assert response.status_code == 403
