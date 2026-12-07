#!/usr/bin/env python
"""Load a source extract into the warehouse.

    python scripts/load.py --source data/raw/online_retail_II.xlsx

Prints one line per transform, then the totals. Re-running the same file is a
no-op and says so.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cip.config import paths  # noqa: E402
from cip.ingest.loader import load_source  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, help="path to the source workbook or CSV")
    parser.add_argument("--no-match", action="store_true", help="skip credit matching")
    args = parser.parse_args(argv)

    result = load_source(args.source, paths=paths(), match=not args.no_match)

    if result.skipped:
        print(f"already loaded: {result.source_name} (sha256 {result.source_sha256[:12]})")
        print(f"  batch {result.batch_id}  facts {result.facts_written:,}  no new facts written")
        return 0

    print(f"loaded {result.source_name}  batch {result.batch_id}")
    print(f"  sha256        {result.source_sha256}")
    print(f"  rows read     {result.rows_read:,}")
    print(f"  facts written {result.facts_written:,}")
    print(f"  quarantined   {result.quarantined:,}")
    print(f"  business      {result.business_min} .. {result.business_max}")
    print()
    print(f"  {'transform':<26} {'policy':<10} {'rows in':>10} {'rows out':>10} {'dropped':>8} {'flagged':>8}")
    for stat in result.stats:
        print(
            f"  {stat['transform']:<26} {stat['policy']:<10} {stat['rows_in']:>10,} "
            f"{stat['rows_out']:>10,} {stat['dropped']:>8,} {stat['flagged']:>8,}"
        )
    if result.match_stats:
        tiers = result.match_stats["tiers"]
        print()
        print(
            "  credits matched  exact {exact:,}  quantity {quantity:,}  price {price:,}  none {none:,}".format(
                **tiers
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
