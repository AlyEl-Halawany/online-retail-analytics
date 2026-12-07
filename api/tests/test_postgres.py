"""The same tier against a real Postgres server.

Everything else in this suite runs on the file-backed DuckDB path, because that
is what runs without Docker. This file covers the four things that only a
server can prove:

1. the app-tier schema and the append-only triggers apply cleanly;
2. the database itself refuses to update, delete or truncate an audit row;
3. the hash chain holds when several processes append at once (the advisory
   lock is doing the work here, not the in-process one);
4. two workers cannot claim the same job (``FOR UPDATE SKIP LOCKED``), and a
   rescore writes the same read models the API then serves.

Run it with a database you are willing to lose:

    ORA_TEST_DATABASE_URL=postgresql://user:pass@localhost:5432/cip_test \\
        python -m pytest api/tests/test_postgres.py -m postgres

The tables are dropped and recreated per test, so the database must be a
scratch one. Without the variable every test here skips.
"""

from __future__ import annotations

import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from api.db.store import APP_TABLES, Db, connect
from api.repositories import audit as audit_repo
from api.repositories import jobs as jobs_repo
from api.settings import Settings
from api.tests.fixtures import (
    AS_OF,
    CHAMPIONS,
    CUSTOMERS,
    PASSWORD,
    seed_read_models,
    seed_users,
    write_facts,
)

DSN = os.environ.get("ORA_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(not DSN, reason="set ORA_TEST_DATABASE_URL to run the Postgres tests"),
]


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        database_url=DSN,
        data_dir=tmp_path / "data",
        warehouse_dir=tmp_path / "data" / "warehouse",
        export_dir=tmp_path / "exports",
        jwt_secret="test-secret-not-a-deployment-secret",
        jwt_ttl_seconds=3600,
        embedded_worker=False,
        worker_id="worker-pg",
    )


def _open(settings: Settings) -> Db:
    """Open the store without re-applying the schema.

    ``connect`` applies the DDL, which is right for a process starting up and
    wrong for several threads opening the same database at once: Postgres
    answers two concurrent ``CREATE OR REPLACE FUNCTION`` calls with "tuple
    concurrently updated". The tests that need many connections create the
    schema once and then open plain handles.
    """
    from cip.storage.store import open_store

    return Db(open_store(settings.paths(), url=settings.database_url), settings)


def _reset(db: Db) -> None:
    """A clean slate. Triggers make TRUNCATE impossible, so drop instead."""
    for table in APP_TABLES:
        db.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    db.execute("DROP SEQUENCE IF EXISTS audit_event_seq CASCADE")
    db.apply_schema()


@pytest.fixture()
def pg_settings(tmp_path: Path) -> Settings:
    return _settings(tmp_path)


@pytest.fixture()
def pg_db(pg_settings: Settings):
    db = connect(pg_settings)
    _reset(db)
    yield db
    db.close()


@pytest.fixture()
def pg_app(pg_settings: Settings):
    """The real application, on Postgres, with the fixture warehouse."""
    from fastapi.testclient import TestClient

    from api.app.main import create_app

    write_facts(pg_settings.paths())
    application = create_app(pg_settings)
    db = application.state.app_state.db
    _reset(db)
    seed_users(db)
    seed_read_models(db)
    with TestClient(application) as client:
        yield application, client
    db.close()


def test_the_schema_and_the_triggers_are_there(pg_db: Db):
    triggers = pg_db.query(
        "SELECT tgname FROM pg_trigger WHERE tgrelid = 'audit_event'::regclass AND NOT tgisinternal"
    )
    names = {row["tgname"] for row in triggers}
    assert {"audit_event_no_update", "audit_event_no_truncate"} <= names


def test_the_database_refuses_to_change_or_remove_an_audit_row(pg_db: Db):
    sink = audit_repo.DbAuditLog(pg_db, actor_id="user-analyst", actor_role="analyst")
    sink.record(action="customer:read", resource_type="customer", resource_id=CUSTOMERS[0])
    assert int(pg_db.scalar("SELECT count(*) FROM audit_event")) == 1

    for statement in (
        "UPDATE audit_event SET actor_id = 'someone-else'",
        "DELETE FROM audit_event",
        "TRUNCATE audit_event",
    ):
        with pytest.raises(Exception) as refused:
            pg_db.execute(statement)
        assert "append-only" in str(refused.value), statement
        # The failed statement must not leave the session stuck mid-transaction.
        pg_db.store.conn.rollback()

    assert int(pg_db.scalar("SELECT count(*) FROM audit_event")) == 1
    assert pg_db.one("SELECT actor_id FROM audit_event")["actor_id"] == "user-analyst"


def test_the_chain_holds_when_several_writers_append_at_once(pg_settings: Settings):
    """Eight connections, twenty rows each, one chain.

    Each writer is its own process-equivalent: its own connection and its own
    transaction. Without the advisory lock the read-then-insert races and the
    chain forks; with it, ``seq`` and ``prev_hash`` stay one line.
    """
    setup = _open(pg_settings)
    _reset(setup)
    setup.close()

    errors: list[BaseException] = []

    def write(index: int) -> None:
        db = _open(pg_settings)
        try:
            sink = audit_repo.DbAuditLog(db, actor_id=f"user-{index}", actor_role="analyst")
            for line in range(20):
                sink.record(
                    action="customer:read",
                    resource_type="customer",
                    resource_id=CUSTOMERS[index % len(CUSTOMERS)],
                    detail={"line": line},
                )
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)
        finally:
            db.close()

    threads = [threading.Thread(target=write, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors, errors

    db = _open(pg_settings)
    try:
        assert int(db.scalar("SELECT count(*) FROM audit_event")) == 160
        chain = audit_repo.verify_chain(db)
        assert chain["ok"] is True, chain
        assert chain["checked"] == 160
    finally:
        db.close()


def test_two_workers_never_claim_the_same_job(pg_settings: Settings):
    setup = _open(pg_settings)
    _reset(setup)
    now = datetime.now(timezone.utc)
    submitted = [
        jobs_repo.enqueue(
            setup, kind="cohort", payload={}, as_of=AS_OF, requested_by="user-analyst", now=now
        )["job_id"]
        for _ in range(6)
    ]
    setup.close()

    claimed: list[str] = []
    lock = threading.Lock()

    def drain(worker_id: str) -> None:
        db = _open(pg_settings)
        try:
            while True:
                job = jobs_repo.claim(db, worker_id=worker_id, lease_seconds=60, now=now)
                if job is None:
                    return
                with lock:
                    claimed.append(job["job_id"])
        finally:
            db.close()

    threads = [threading.Thread(target=drain, args=(f"worker-{i}",)) for i in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(claimed) == sorted(submitted), "every job is claimed exactly once"
    assert len(set(claimed)) == len(claimed), "two workers claimed the same job"


def test_the_api_answers_on_postgres(pg_app):
    application, client = pg_app
    tokens = {}
    for email, role in (
        ("analyst@example.com", "analyst"),
        ("admin@example.com", "admin"),
        ("exec@example.com", "exec"),
    ):
        response = client.post("/auth/token", json={"email": email, "password": PASSWORD})
        assert response.status_code == 200, response.text
        tokens[role] = {"Authorization": f"Bearer {response.json()['access_token']}"}

    body = client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["analyst"]).json()
    assert body["customer_id"] == CUSTOMERS[0]
    assert body["basis"]["run_id"] == "job-seed"
    assert body["basis"]["stale"] is False
    assert len(body["scores"]) == 2

    assert client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["exec"]).status_code == 403
    events = client.get("/audit/events?resource_id=" + CUSTOMERS[0], headers=tokens["admin"]).json()
    assert events["count"] >= 2
    assert client.get("/audit/verify", headers=tokens["admin"]).json()["ok"] is True


def test_a_rescore_on_postgres_serves_what_it_wrote(pg_app):
    from worker.runner import Runner

    application, client = pg_app
    state = application.state.app_state
    token = client.post(
        "/auth/token", json={"email": "analyst@example.com", "password": PASSWORD}
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    accepted = client.post(
        "/jobs",
        json={"kind": "rescore", "as_of": AS_OF.isoformat(), "payload": {}},
        headers=headers,
    )
    assert accepted.status_code == 202, accepted.text
    job_id = accepted.json()["job"]["job_id"]

    finished = Runner(state.db, state.settings, worker_id="worker-pg").run_job(job_id)
    assert finished["status"] == "succeeded", finished
    assert finished["rows_out"] == 2 * len(CUSTOMERS)

    body = client.get(f"/customers/{CUSTOMERS[0]}/360", headers=headers).json()
    assert body["basis"]["run_id"] == job_id
    assert {score["run_id"] for score in body["scores"]} == {job_id}
    assert body["profile"]["customer_id"] == CUSTOMERS[0]

    oncall = client.get(
        "/ops/oncall",
        headers={
            "Authorization": "Bearer "
            + client.post(
                "/auth/token", json={"email": "admin@example.com", "password": PASSWORD}
            ).json()["access_token"]
        },
    ).json()
    assert oncall["verdict"] == "ok"
    assert oncall["answer"]["last_successful_scoring_run"]["job_id"] == job_id
