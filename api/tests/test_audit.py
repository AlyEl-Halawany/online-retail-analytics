"""The audit log: who saw which customer, who exported which audience, and can
anyone quietly change the record.

The four things asserted here are the four things an auditor asks: is the view
recorded, is the refusal recorded, can a row be altered or removed without it
showing, and does an export carry the numbers that let someone reproduce it.
"""

from __future__ import annotations

import json

import pytest

from api.repositories import audit as audit_repo
from api.tests.fixtures import AS_OF, CHAMPIONS, CUSTOMERS


def events(client, tokens, **params):
    query = "&".join(f"{key}={value}" for key, value in params.items())
    response = client.get(f"/audit/events?{query}", headers=tokens["admin"])
    assert response.status_code == 200, response.text
    return response.json()["events"]


def test_a_customer_view_is_recorded_with_who_what_and_when(client, tokens):
    response = client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["analyst"])
    assert response.status_code == 200

    rows = events(client, tokens, resource_id=CUSTOMERS[0])
    assert len(rows) == 1, "one view is one audit row"
    row = rows[0]
    assert row["actor_id"] == "user-analyst"
    assert row["actor_role"] == "analyst"
    assert row["action"] == "customer:read"
    assert row["resource_type"] == "customer"
    assert row["outcome"] == "allowed"
    assert row["as_of"] == AS_OF.isoformat()
    assert row["request_id"], "a row nobody can tie to a request is a row nobody can investigate"
    detail = json.loads(row["detail"])
    assert detail["scores_returned"] == 2
    assert detail["segments"] == ["champions"]


def test_a_refusal_is_recorded_too(client, tokens):
    # An executive is not allowed customer-level data at all.
    assert client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["exec"]).status_code == 403
    denied = events(client, tokens, actor_id="user-exec", outcome="denied")
    assert denied, "a refused read is the interesting one; it must not be silent"
    assert denied[0]["resource_type"] == "customer"
    assert denied[0]["resource_id"] == CUSTOMERS[0]
    assert denied[0]["reason"]

    # A segment-scoped manager gets a 404 for a customer outside their segment,
    # and the log says the read was refused rather than that nobody asked.
    outside = CUSTOMERS[4]  # at_risk, while this manager is scoped to champions
    assert client.get(f"/customers/{outside}/360", headers=tokens["manager"]).status_code == 404
    refused = events(client, tokens, actor_id="user-manager", resource_id=outside)
    assert refused[0]["outcome"] == "denied"
    assert refused[0]["reason"] == "segment_out_of_scope"


def test_an_unknown_customer_is_logged_as_not_found(client, tokens):
    assert client.get("/customers/cid_nobody/360", headers=tokens["analyst"]).status_code == 404
    rows = events(client, tokens, resource_id="cid_nobody")
    assert rows[0]["outcome"] == "not_found"


def test_the_log_is_append_only_at_the_application_layer(client, app):
    """No route offers a way to change or delete an audit row.

    On Postgres the database refuses it as well (triggers in
    ``api/sql/app_schema_postgres.sql``, exercised in ``test_postgres.py``).
    What is asserted here is the layer this process controls: the only methods
    the API exposes on ``/audit`` are reads.
    """
    schema = app.openapi()
    methods = set()
    for path, operations in schema["paths"].items():
        if path.startswith("/audit"):
            methods.update(operation.upper() for operation in operations)
    assert methods == {"GET"}, f"/audit exposes {sorted(methods)}; the log is write-once"


def test_the_hash_chain_verifies_and_detects_an_edit(client, tokens, db):
    for customer in CUSTOMERS[:3]:
        client.get(f"/customers/{customer}/360", headers=tokens["analyst"])
    client.get("/customers/cid_nobody/360", headers=tokens["analyst"])

    chain = client.get("/audit/verify", headers=tokens["admin"]).json()
    assert chain["ok"] is True
    assert chain["checked"] >= 4
    assert chain["head"]

    # Someone with database access edits a row in place. The chain is what
    # turns that from undetectable into an alarm.
    db.execute(
        "UPDATE audit_event SET actor_id = 'someone-else' WHERE seq = "
        "(SELECT min(seq) FROM audit_event)"
    )
    broken = client.get("/audit/verify", headers=tokens["admin"]).json()
    assert broken["ok"] is False
    assert broken["first_bad_seq"] is not None
    assert "row_hash" in broken["reason"]


def test_the_chain_detects_a_removed_row(client, tokens, db):
    for customer in CUSTOMERS[:4]:
        client.get(f"/customers/{customer}/360", headers=tokens["analyst"])
    assert client.get("/audit/verify", headers=tokens["admin"]).json()["ok"] is True

    db.execute(
        "DELETE FROM audit_event WHERE seq = (SELECT min(seq) + 1 FROM audit_event)"
    )
    broken = client.get("/audit/verify", headers=tokens["admin"]).json()
    assert broken["ok"] is False
    assert "prev_hash" in broken["reason"]


def test_an_export_is_audited_with_the_numbers_that_reproduce_it(client, tokens, runner):
    accepted = client.post(
        "/jobs",
        json={
            "kind": "export_audience",
            "as_of": AS_OF.isoformat(),
            "payload": {"segment": "champions", "segment_version": "rfm:fs1"},
        },
        headers=tokens["manager"],
    )
    assert accepted.status_code == 202, accepted.text
    finished = runner.run_job(accepted.json()["job"]["job_id"])
    assert finished["status"] == "succeeded", finished
    audience_id = finished["result"]["audience_id"]
    assert finished["result"]["row_count"] == len(CHAMPIONS)

    exported = events(client, tokens, action="audience:export")
    assert len(exported) == 1
    row = exported[0]
    assert row["actor_id"] == "user-manager"
    assert row["actor_role"] == "marketing_manager"
    assert row["resource_id"] == audience_id
    assert row["outcome"] == "exported"
    detail = json.loads(row["detail"])
    assert detail["segment"] == "champions"
    assert detail["segment_version"] == "rfm:fs1"
    assert detail["row_count"] == len(CHAMPIONS)
    assert detail["checksum"] == finished["result"]["checksum"]
    assert detail["definition_hash"] == finished["result"]["definition_hash"]

    # The export is listed for the person who made it, and its file still
    # matches its manifest.
    listed = client.get("/exports", headers=tokens["manager"]).json()
    assert [entry["audience_id"] for entry in listed["exports"]] == [audience_id]
    verified = client.post(f"/exports/{audience_id}/verify", headers=tokens["admin"]).json()
    assert verified["verify_result"] == "ok"
    verify_rows = events(client, tokens, action="audience:verify", resource_id=audience_id)
    assert verify_rows[0]["outcome"] == "ok"


def test_an_export_above_a_roles_cap_is_refused_and_recorded(client, tokens):
    # An analyst may not export at all (0 rows), so the refusal happens before a
    # job exists and is still audited.
    response = client.post(
        "/jobs",
        json={
            "kind": "export_audience",
            "as_of": AS_OF.isoformat(),
            "payload": {"segment": "champions"},
        },
        headers=tokens["analyst"],
    )
    assert response.status_code == 403
    rows = events(client, tokens, actor_id="user-analyst", outcome="denied")
    assert rows, "a refused export is still an attempted export"
    row = rows[0]
    assert row["action"] == "analytics:job_submit"
    assert json.loads(row["detail"])["kind"] == "export_audience"


def test_only_an_admin_reads_the_log(client, tokens):
    for name in ("analyst", "manager", "exec"):
        assert client.get("/audit/events", headers=tokens[name]).status_code == 403
        assert client.get("/audit/verify", headers=tokens[name]).status_code == 403


def test_a_non_admin_sees_only_their_own_exports(client, tokens, runner):
    for name in ("manager", "manager_none"):
        accepted = client.post(
            "/jobs",
            json={
                "kind": "export_audience",
                "as_of": AS_OF.isoformat(),
                "payload": {"segment": "champions", "segment_version": "rfm:fs1"},
            },
            headers=tokens[name],
        )
        assert accepted.status_code == 202, accepted.text
        runner.run_job(accepted.json()["job"]["job_id"])

    mine = client.get("/exports", headers=tokens["manager"]).json()["exports"]
    assert [entry["created_by"] for entry in mine] == ["user-manager"]

    everything = client.get("/exports", headers=tokens["admin"]).json()["exports"]
    assert {entry["created_by"] for entry in everything} == {"user-manager", "user-manager_none"}

    # And a non-admin cannot read someone else's audience by id.
    other = next(entry for entry in everything if entry["created_by"] == "user-manager_none")
    assert (
        client.get(f"/exports/{other['audience_id']}", headers=tokens["manager"]).status_code
        == 404
    )


def test_the_log_survives_a_restart(client, tokens, settings):
    """The record is in the state store, not in the process."""
    client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["analyst"])
    from api.app.main import create_app

    fresh = create_app(settings)
    try:
        chain = audit_repo.verify_chain(fresh.state.app_state.db)
        assert chain["ok"] is True
        assert chain["checked"] >= 1
    finally:
        fresh.state.app_state.db.close()
