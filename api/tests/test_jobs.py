"""The job system: the ledger, retries, the dead-letter path, and the page.

What is asserted here is the operator's experience rather than the happy path:
after a failure, is the failure visible, is the reason recorded, can the one
broken thing be rerun, and does the ledger say what happened at each attempt.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from api.repositories import jobs as jobs_repo
from api.repositories import ops as ops_repo
from api.tests.fixtures import AS_OF, CUSTOMERS
from worker.handlers import PermanentJobError
from worker.runner import Runner


def submit(client, tokens, *, kind="rescore", as_of=AS_OF, payload=None, user="analyst", **extra):
    body = {"kind": kind, "payload": payload or {}, **extra}
    if as_of is not None:
        body["as_of"] = as_of.isoformat()
    return client.post("/jobs", json=body, headers=tokens[user])


def test_rescore_runs_and_refreshes_what_the_api_serves(client, tokens, runner, db):
    response = submit(client, tokens)
    assert response.status_code == 202, response.text
    accepted = response.json()
    assert accepted["job"]["status"] == "queued"
    assert accepted["poll"] == f"/jobs/{accepted['job']['job_id']}"

    job_id = accepted["job"]["job_id"]
    finished = runner.run_job(job_id)
    assert finished["status"] == "succeeded", finished
    assert finished["attempt"] == 1
    assert finished["started_at"] and finished["finished_at"]
    assert finished["duration_ms"] is not None
    assert finished["rows_out"] == 16  # two metrics for each of eight customers
    assert finished["result"]["as_of"] == AS_OF.isoformat()
    assert finished["result"]["feature_run_id"]
    assert finished["error"] is None

    # The read models the API serves now carry this run's id.
    body = client.get(f"/customers/{CUSTOMERS[0]}/360", headers=tokens["analyst"]).json()
    assert body["basis"]["run_id"] == job_id
    assert body["basis"]["stale"] is False
    assert {score["run_id"] for score in body["scores"]} == {job_id}

    # The page says the run worked.
    oncall = client.get("/ops/oncall", headers=tokens["admin"]).json()
    assert oncall["verdict"] == "ok"
    assert oncall["answer"]["fresh"] is True
    assert oncall["answer"]["last_successful_scoring_run"]["job_id"] == job_id


def test_the_ledger_keeps_every_transition(client, tokens, runner):
    job_id = submit(client, tokens).json()["job"]["job_id"]
    runner.run_job(job_id)
    detail = client.get(f"/jobs/{job_id}", headers=tokens["analyst"]).json()
    statuses = [event["status"] for event in detail["events"]]
    assert statuses == ["queued", "running", "succeeded"]
    assert detail["log_tail"], "a job with no log is a job nobody can debug"
    assert detail["rerun_command"] == f"python -m worker --once --job-id {job_id}"


def test_idempotent_submission_returns_the_first_job(client, tokens, db):
    first = submit(client, tokens, idempotency_key="nightly-2011-12-09")
    second = submit(client, tokens, idempotency_key="nightly-2011-12-09")
    assert first.json()["job"]["job_id"] == second.json()["job"]["job_id"]
    assert int(db.scalar("SELECT count(*) FROM app_job")) == 1


def test_a_job_without_an_as_of_is_refused(client, tokens):
    response = submit(client, tokens, as_of=None)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_an_unknown_kind_is_refused(client, tokens):
    response = client.post(
        "/jobs", json={"kind": "rm_rf", "as_of": AS_OF.isoformat()}, headers=tokens["analyst"]
    )
    assert response.status_code == 422


def test_roles_can_only_commission_what_they_may(client, tokens):
    assert submit(client, tokens, kind="rescore", user="manager").status_code == 403
    assert submit(client, tokens, kind="rescore", user="exec").status_code == 403
    assert submit(client, tokens, kind="cohort", user="manager").status_code == 202


def test_retryable_failure_is_rescheduled_with_backoff(db):
    now = datetime.now(timezone.utc)
    job = jobs_repo.enqueue(
        db, kind="cohort", payload={}, as_of=AS_OF, requested_by="user-analyst", now=now
    )
    claimed = jobs_repo.claim(db, worker_id="w1", lease_seconds=60, now=now)
    assert claimed["job_id"] == job["job_id"]
    failed = jobs_repo.fail(
        db, job["job_id"], now=now, error="warehouse lock", error_class="lock", retryable=True
    )
    assert failed["status"] == "queued"
    assert failed["attempt"] == 1
    assert failed["next_attempt_at"] > now
    assert failed["error"] == "warehouse lock"

    # The backoff has to elapse before the job is claimable again.
    assert jobs_repo.claim(db, worker_id="w1", lease_seconds=60, now=now) is None
    later = failed["next_attempt_at"] + timedelta(seconds=1)
    again = jobs_repo.claim(db, worker_id="w1", lease_seconds=60, now=later)
    assert again["job_id"] == job["job_id"]
    assert again["attempt"] == 2


def test_attempts_are_exhausted_into_the_dead_letter_queue(db):
    now = datetime.now(timezone.utc)
    job = jobs_repo.enqueue(
        db,
        kind="cohort",
        payload={},
        as_of=AS_OF,
        requested_by="user-analyst",
        now=now,
        max_attempts=2,
    )
    clock = now
    for attempt in (1, 2):
        claimed = jobs_repo.claim(db, worker_id="w1", lease_seconds=60, now=clock)
        assert claimed is not None, f"attempt {attempt} was not claimable"
        result = jobs_repo.fail(
            db, job["job_id"], now=clock, error="still broken", error_class="handler_error"
        )
        # Wait out the backoff the ledger asked for before trying again.
        clock = result["next_attempt_at"] + timedelta(seconds=1)
    assert result["status"] == jobs_repo.DEAD_LETTER
    assert result["finished_at"] is not None
    assert result["attempt"] == 2


def test_a_permanent_failure_does_not_waste_retries(client, tokens, app, db):
    def broken(ctx):
        raise PermanentJobError("the snapshot is empty for this as_of", "empty_input")

    runner = Runner(db, app.state.app_state.settings, handlers={"rescore": broken}, worker_id="w")
    job_id = submit(client, tokens, max_attempts=3).json()["job"]["job_id"]
    finished = runner.run_job(job_id)
    assert finished["status"] == jobs_repo.FAILED
    assert finished["attempt"] == 1
    assert finished["error_class"] == "empty_input"

    detail = client.get(f"/jobs/{job_id}", headers=tokens["analyst"]).json()
    assert detail["log_tail"][-1]["level"] == "error"

    oncall = client.get("/ops/oncall", headers=tokens["admin"]).json()
    assert oncall["verdict"] == "failing"
    failed = oncall["failed_runs"][0]
    assert failed["job_id"] == job_id
    assert failed["rerun_command"] == f"python -m worker --once --job-id {job_id}"
    assert failed["log_tail"]
    alert = next(alert for alert in oncall["alerts"] if alert["id"] == "failed_jobs")
    assert alert["status"] == "firing"


def test_an_operator_can_rerun_the_one_broken_job(client, tokens, app, db):
    def broken(ctx):
        raise PermanentJobError("nope", "empty_input")

    runner = Runner(db, app.state.app_state.settings, handlers={"rescore": broken}, worker_id="w")
    job_id = submit(client, tokens, max_attempts=1).json()["job"]["job_id"]
    assert runner.run_job(job_id)["status"] == jobs_repo.FAILED

    listed = client.get("/jobs/dead-letter", headers=tokens["admin"]).json()
    assert [job["job_id"] for job in listed["jobs"]] == [job_id]

    retried = client.post(f"/jobs/{job_id}/retry", headers=tokens["admin"])
    assert retried.status_code == 200
    assert retried.json()["status"] == "queued"
    assert retried.json()["max_attempts"] == 2

    # The real handler, on the same job, now succeeds.
    fixed = Runner(db, app.state.app_state.settings, worker_id="w").run_job(job_id)
    assert fixed["status"] == "succeeded"
    assert client.get("/jobs/dead-letter", headers=tokens["admin"]).json()["count"] == 0


def test_only_an_admin_can_retry(client, tokens, db):
    job = jobs_repo.enqueue(
        db,
        kind="cohort",
        payload={},
        as_of=AS_OF,
        requested_by="user-analyst",
        now=datetime.now(timezone.utc),
    )
    assert client.post(f"/jobs/{job['job_id']}/retry", headers=tokens["analyst"]).status_code == 403


def test_a_lost_lease_returns_the_job_to_the_queue(db):
    now = datetime.now(timezone.utc)
    job = jobs_repo.enqueue(
        db, kind="cohort", payload={}, as_of=AS_OF, requested_by="user-analyst", now=now
    )
    jobs_repo.claim(db, worker_id="w-doomed", lease_seconds=30, now=now)
    reclaimed = jobs_repo.reclaim_expired(db, now=now + timedelta(seconds=120))
    assert reclaimed == [job["job_id"]]
    row = jobs_repo.get(db, job["job_id"])
    assert row["status"] == jobs_repo.QUEUED
    assert row["attempt"] == 1  # the attempt is not given back
    assert row["error_class"] == "lease_expired"


def test_a_crashed_worker_does_not_strand_a_job(client, tokens, runner, db):
    job_id = submit(client, tokens).json()["job"]["job_id"]
    jobs_repo.claim(db, worker_id="w-doomed", lease_seconds=30, now=datetime.now(timezone.utc))
    # The next tick of a healthy worker picks it up after the lease expires.
    runner.lease_seconds = 30
    reclaimed = jobs_repo.reclaim_expired(
        db, now=datetime.now(timezone.utc) + timedelta(seconds=120)
    )
    assert job_id in reclaimed
    finished = runner.run_job(job_id)
    assert finished["status"] == "succeeded"


def test_the_page_answers_its_question_even_when_nothing_has_run(app):
    settings = app.state.app_state.settings
    db = app.state.app_state.db
    report = ops_repo.oncall_report(
        db,
        settings=settings,
        now=datetime.now(timezone.utc).replace(hour=9, minute=0, second=0, microsecond=0),
    )
    assert report["verdict"] == "failing"
    assert report["answer"]["last_successful_scoring_run"] is None
    alerts = {alert["id"]: alert for alert in report["alerts"]}
    assert alerts["no_score_run_today"]["status"] == "firing"
    assert alerts["null_rate_spike"]["status"] == "not_implemented"
    assert alerts["fact_volume_drop"]["status"] == "skipped"
    assert alerts["schema_drift"]["status"] == "ok"


def test_a_manager_cannot_read_someone_elses_job(client, tokens, db):
    job = jobs_repo.enqueue(
        db,
        kind="cohort",
        payload={},
        as_of=AS_OF,
        requested_by="user-analyst",
        now=datetime.now(timezone.utc),
    )
    assert client.get(f"/jobs/{job['job_id']}", headers=tokens["manager"]).status_code == 404
    assert client.get(f"/jobs/{job['job_id']}", headers=tokens["admin"]).status_code == 200
