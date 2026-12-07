#!/usr/bin/env python
"""Populate the product after a load.

    python scripts/bootstrap.py --as-of 2011-12-09

A load writes facts and stops, so before this script existed a freshly loaded
database served empty segments, empty cohorts and no customer profiles until
someone knew the job kinds and posted them by hand. This runs them, in order, in
this process, waits for each, and then says what is in the read models:

    rescore   feature snapshot, scores, profiles, segment membership, recent activity
    cohort    the cohort matrix
    forecast  fit the candidates, publish the winner (skip with --skip-forecast)
    account   create the first account if the database has none

Exit status is 0 when every step succeeded and 1 when one failed, so a compose
service that runs this is green only when the product is actually populated.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api.db.store import connect  # noqa: E402
from api.repositories import jobs as jobs_repo  # noqa: E402
from api.repositories import users as users_repo  # noqa: E402
from api.settings import Settings  # noqa: E402
from auth.passwords import hash_password  # noqa: E402
from auth.roles import Role  # noqa: E402
from cip.warehouse import duck  # noqa: E402
from worker.runner import Runner  # noqa: E402

#: The jobs that make the read models, in the order they must run. A cohort cell
#: is keyed by the snapshot's cohort definition, so the rescore comes first.
STEPS: tuple[tuple[str, dict], ...] = (
    ("rescore", {"mode": "full"}),
    ("cohort", {}),
)

#: The one campaign scenario a cold start runs, so the executive page has a
#: scenario to show instead of four empty money columns. It is a planning
#: projection from a named assumption table (``planning-assumptions-1``: 4%
#: incremental response to email at a 10% discount, bracketed 0.2x to 2x), not a
#: measured lift, and the stored row carries that in its model block and
#: warnings. The segment is the one the analysis memo's first recommendation
#: targets.
DEFAULT_SCENARIO = {
    "audience_name": "Cold-start scenario: at-risk customers",
    "segment": "at_risk",
    "channel": "email",
    "discount_pct": 10.0,
}


def latest_business_date(settings: Settings) -> date:
    con = duck.connect(settings.paths())
    try:
        value = con.execute("SELECT max(business_date) FROM fact").fetchone()[0]
    finally:
        con.close()
    if value is None:
        raise SystemExit("no facts in the warehouse; run scripts/load.py first")
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def ensure_account(db, *, email: str | None, password: str | None) -> dict | None:
    """Create the first account, and only the first one."""
    if users_repo.list_users(db):
        return None
    email = email or os.environ.get("APP_BOOTSTRAP_EMAIL") or "admin@example.com"
    generated = password is None and not os.environ.get("APP_BOOTSTRAP_PASSWORD")
    password = password or os.environ.get("APP_BOOTSTRAP_PASSWORD") or secrets.token_urlsafe(12)
    now = datetime.now(timezone.utc)
    users_repo.create_user(
        db,
        user_id=f"user-{secrets.token_hex(8)}",
        email=email,
        display_name=email.split("@")[0],
        role=Role.ADMIN,
        password_hash=hash_password(password),
        now=now,
    )
    return {"email": email, "password": password if generated else None}


def ensure_simulation(db) -> dict | None:
    """Run the default scenario once, so the product has one to show."""
    from api.repositories import audiences as audiences_repo
    from api.repositories import simulation as simulation_repo
    from api.repositories.audit import DbAuditLog
    from auth.policy import scope_for

    if int(db.scalar("SELECT count(*) FROM campaign_simulation") or 0):
        return None
    scope = scope_for(Role.ADMIN, None)
    audit = DbAuditLog(db=db, actor_id="bootstrap", actor_role=Role.ADMIN.value)
    audience = audiences_repo.create(
        db,
        name=DEFAULT_SCENARIO["audience_name"],
        rule={"segments": [DEFAULT_SCENARIO["segment"]]},
        state="pinned",
        scope=scope,
        audit=audit,
        created_by="bootstrap",
    )
    return simulation_repo.simulate(
        db,
        audience=audience,
        channel=DEFAULT_SCENARIO["channel"],
        offer={"discount_pct": DEFAULT_SCENARIO["discount_pct"]},
        scope=scope,
        audit=audit,
        requested_by="bootstrap",
    )


def read_model_counts(db) -> dict[str, int]:
    counts = {}
    for table in (
        "customer_score",
        "customer_profile",
        "segment_daily",
        "segment_membership",
        "cohort_cell",
        "customer_recent_activity",
        "forecast_run",
        "forecast_point",
        "audience",
        "campaign_simulation",
    ):
        try:
            counts[table] = int(db.scalar(f"SELECT count(*) FROM {table}") or 0)
        except Exception:  # pragma: no cover - a table the schema has not created
            counts[table] = 0
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--as-of", help="business date; defaults to the latest fact date")
    parser.add_argument("--skip-forecast", action="store_true", help="do not fit or publish a forecast")
    parser.add_argument("--email", help="first account's email (default admin@example.com)")
    parser.add_argument("--password", help="first account's password (default: generated, printed once)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    settings = Settings.from_env()
    as_of = date.fromisoformat(args.as_of) if args.as_of else latest_business_date(settings)
    db = connect(settings)
    report: dict = {"as_of": as_of.isoformat(), "engine": "postgres" if settings.database_url else "duckdb", "jobs": []}
    failed = False

    try:
        runner = Runner(db, settings, worker_id="bootstrap")
        now = datetime.now(timezone.utc)
        for kind, payload in STEPS:
            job = jobs_repo.enqueue(
                db,
                kind=kind,
                payload=payload,
                as_of=as_of,
                requested_by="bootstrap",
                now=now,
                idempotency_key=f"bootstrap:{kind}:{as_of.isoformat()}",
            )
            # The idempotency key means a second run finds the first run's job.
            # Re-running a finished job is a conflict, not a redo, so a
            # bootstrap on an already populated database says so and moves on.
            if job["status"] == "succeeded":
                print(f"{kind:<9} {job['job_id']}  already done", flush=True)
                report["jobs"].append({"kind": kind, "job_id": job["job_id"], "status": "succeeded", "result": job.get("result")})
                continue
            print(f"{kind:<9} {job['job_id']}  queued", flush=True)
            done = runner.run_job(job["job_id"])
            print(f"{kind:<9} {done['job_id']}  {done['status']}", flush=True)
            report["jobs"].append({"kind": kind, "job_id": done["job_id"], "status": done["status"], "result": done.get("result")})
            if done["status"] != "succeeded":
                failed = True
                print(f"  {kind} failed: {done.get('error')}", file=sys.stderr, flush=True)
                break

        if not failed and not args.skip_forecast:
            from pipelines.publish_forecast import main as publish_forecast

            print("forecast  fitting and publishing ...", flush=True)
            code = publish_forecast(["--as-of", as_of.isoformat(), "--run"])
            report["forecast"] = {"exit": code}
            if code != 0:
                failed = True
                print("  forecast failed; the executive page will say it has no forecast", file=sys.stderr)

        if not failed:
            scenario = ensure_simulation(db)
            if scenario is None:
                print("scenario  a simulation already exists, left alone", flush=True)
            elif scenario.get("status") == "ok":
                report["scenario"] = scenario
                print(
                    f"scenario  {scenario['audience_size']:,} customers, "
                    f"{scenario['channel']} at {DEFAULT_SCENARIO['discount_pct']:.0f}% off: "
                    f"{scenario['expected_incremental_revenue']} "
                    f"({scenario['revenue_low']} to {scenario['revenue_high']}) "
                    f"from {scenario['model']['name']}",
                    flush=True,
                )
            else:
                failed = True
                print(f"  scenario refused: {scenario.get('warnings')}", file=sys.stderr, flush=True)

        account = ensure_account(db, email=args.email, password=args.password)
        if account:
            report["account"] = account
            print(f"account   created {account['email']}", flush=True)

        counts = read_model_counts(db)
        report["read_models"] = counts
        print()
        print(f"  {'read model':<26} {'rows':>10}")
        for table, count in counts.items():
            print(f"  {table:<26} {count:>10,}")
        if account and account.get("password"):
            print()
            print(f"  first account: {account['email']} / {account['password']}")
            print("  change it after the first sign-in")
        if args.json:
            print(json.dumps(report, indent=2, default=str))
        return 1 if failed else 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
