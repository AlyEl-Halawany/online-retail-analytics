"""Structural proof that authorization is in one place.

Three properties, checked against the live route table rather than by reading the
code:

1. every route declares what level of data it returns (``x-data-level``), so a
   new endpoint cannot be added without that decision being made;
2. every route except the two that must be open (sign-in, health) carries the
   ``require(action)`` dependency, so nothing is accidentally public;
3. every route that returns customer-level data returns a model carrying a
   ``basis``, so the frontend can always say how stale a number is.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

OPEN_ROUTES = {("POST", "/auth/token"), ("GET", "/health")}


def iter_api_routes(app):
    """FastAPI wraps included routers; walk through to the real routes."""
    found = []

    def walk(routes):
        for route in routes:
            if hasattr(route, "original_router"):
                walk(route.original_router.routes)
            elif hasattr(route, "endpoint") and hasattr(route, "openapi_extra"):
                found.append(route)

    walk(app.routes)
    return found


def dependant_calls(dependant, seen=None):
    seen = seen if seen is not None else set()
    for sub in getattr(dependant, "dependencies", []):
        call = sub.call
        if call is not None:
            seen.add(call)
        dependant_calls(sub, seen)
    return seen


def test_every_route_declares_its_data_level():
    from api.app.main import create_app
    from api.settings import Settings

    tmp = tempfile.mkdtemp()
    application = create_app(
        Settings(data_dir=Path(tmp), warehouse_dir=Path(tmp) / "wh", jwt_secret="s")
    )
    try:
        for route in iter_api_routes(application):
            level = (route.openapi_extra or {}).get("x-data-level")
            assert level in {"none", "aggregate", "customer"}, (
                f"{sorted(route.methods)} {route.path} does not declare x-data-level"
            )
    finally:
        application.state.app_state.db.close()


def test_every_route_is_protected_unless_it_must_be_open(app):
    unprotected = []
    for route in iter_api_routes(app):
        key = (sorted(route.methods)[0], route.path)
        if key in OPEN_ROUTES:
            continue
        calls = dependant_calls(route.dependant)
        actions = [getattr(call, "__authz_action__", None) for call in calls]
        authenticated = any(getattr(call, "__authz_principal__", False) for call in calls)
        # Either a policy action, or the principal dependency for a route that
        # only ever returns the caller's own identity (/auth/me, /auth/policy).
        if not any(action is not None for action in actions) and not authenticated:
            unprotected.append(key)
    assert unprotected == [], f"routes without an authorization dependency: {unprotected}"


def test_every_customer_level_route_returns_a_basis(app):
    for route in iter_api_routes(app):
        if (route.openapi_extra or {}).get("x-data-level") != "customer":
            continue
        model = route.response_model
        assert model is not None, f"{route.path} has no response model"
        fields = getattr(model, "model_fields", {})
        assert "basis" in fields, f"{route.path} returns customer data without a basis"


@pytest.mark.parametrize("path", ["/customers/cid_10001/360", "/customers/cid_10001/transactions"])
def test_executive_is_refused_customer_level_data(client, tokens, path):
    response = client.get(path, headers=tokens["exec"])
    assert response.status_code == 403
    body = response.json()["error"]
    assert body["code"] == "forbidden"
    assert body["detail"]["reason"] in {"role_not_permitted", "customer_level_denied"}


def test_aggregate_endpoints_stay_open_to_the_executive(client, tokens):
    for path in ("/segments", "/segments/cohort", "/segments/definitions", "/ops/freshness"):
        response = client.get(path, headers=tokens["exec"])
        assert response.status_code == 200, (path, response.text)


def test_audit_log_is_admin_only(client, tokens):
    for name in ("analyst", "manager", "exec"):
        response = client.get("/audit/events", headers=tokens[name])
        assert response.status_code == 403, (name, response.text)
    assert client.get("/audit/events", headers=tokens["admin"]).status_code == 200


def test_denials_are_audited(client, tokens, db):
    client.get("/customers/cid_10001/360", headers=tokens["exec"])
    rows = db.query(
        "SELECT action, outcome, reason, actor_id FROM audit_event WHERE outcome = 'denied'"
    )
    assert rows, "a refusal must leave a row in the audit log"
    assert any(
        row["action"] == "customer:read" and row["reason"] == "role_not_permitted" for row in rows
    )


def test_missing_or_bad_token_is_401(client):
    assert client.get("/segments").status_code == 401
    assert client.get("/segments", headers={"Authorization": "Bearer nonsense"}).status_code == 401
