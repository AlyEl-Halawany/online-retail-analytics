#!/usr/bin/env python
"""Run the data quality suite and print the report an on-call engineer reads.

    python scripts/check.py            # exits 1 if any check fails
    python scripts/check.py --json     # machine-readable, same exit status
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cip.config import paths  # noqa: E402
from cip.quality.checks import FAIL, run_checks, render  # noqa: E402
from cip.quality.parity import run_parity  # noqa: E402
from cip.warehouse import duck  # noqa: E402


def _header(p) -> str:
    con = duck.connect(p)
    try:
        row = con.execute(
            "SELECT count(*) AS facts, min(business_date) AS lo, max(business_date) AS hi, "
            "count(DISTINCT business_month) AS months FROM fact"
        ).fetchone()
    finally:
        con.close()
    facts, lo, hi, months = row
    return (
        f"online-retail-ii  |  {facts:,} facts  |  {lo} .. {hi}  |  {months} months"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit JSON instead of the report")
    args = parser.parse_args(argv)

    p = paths()
    results = run_checks(paths=p)
    # The two computation paths have to agree, so the comparison runs here, with
    # the rest of the suite, rather than as an optional script nobody runs.
    results += run_parity(paths=p)
    failed = [r for r in results if r.status == FAIL]

    if args.json:
        print(
            json.dumps(
                {
                    "ok": not failed,
                    "checks": [
                        {
                            "name": r.name,
                            "status": r.status,
                            "headline": r.headline,
                            "expected": r.expected,
                            "detail": r.detail,
                        }
                        for r in results
                    ],
                },
                indent=2,
            )
        )
    else:
        print(render(results, header=_header(p)))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
