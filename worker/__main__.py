"""Run the worker.

    python -m worker                       # poll the queue until stopped
    python -m worker --once                # one job, then exit (for tests and cron)
    python -m worker --once --job-id ID    # that one job, retried if it had failed

The ``--job-id`` form is the command the on-call page prints for a failed run.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import threading

from api.db.store import connect
from api.settings import Settings

from .runner import Runner


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="run one job and exit")
    parser.add_argument("--job-id", help="run this job specifically")
    parser.add_argument("--poll-seconds", type=float, default=None)
    parser.add_argument("--worker-id", default=None)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    settings = Settings.from_env()
    if args.poll_seconds is not None:
        settings = Settings(**{**settings.__dict__, "worker_poll_seconds": args.poll_seconds})
    db = connect(settings)
    runner = Runner(db, settings, worker_id=args.worker_id)
    try:
        if args.job_id:
            job = runner.run_job(args.job_id)
            print(json.dumps({"job_id": job["job_id"], "status": job["status"]}, indent=2))
            return 0 if job["status"] == "succeeded" else 1
        if args.once:
            job = runner.run_once()
            print(json.dumps(job, indent=2, default=str) if job else "no runnable job")
            return 0
        runner.run_forever(threading.Event())
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
