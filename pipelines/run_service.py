"""Run a service on demand.

    python -m pipelines.run_service rfm      --as-of 2011-12-09
    python -m pipelines.run_service cohort   --as-of 2011-12-09
    python -m pipelines.run_service clv      --as-of 2011-12-09
    python -m pipelines.run_service forecast --as-of 2011-12-09
    python -m pipelines.run_service all      --as-of 2011-12-09

Exit status is 0 when every service published and 1 when one refused to. A
service refuses rather than publishes a failing run, so a non-zero exit means
nothing new reached an output directory.

``--root`` puts the artifacts somewhere other than ``$ORA_DATA_DIR/outputs``.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cip.config import paths as default_paths  # noqa: E402
from cip.storage.store import open_store  # noqa: E402

SERVICES = ("rfm", "cohort", "clv", "forecast")


def _runner(name: str):
    if name == "rfm":
        from services.rfm import service
    elif name == "cohort":
        from services.cohort import service
    elif name == "clv":
        from services.clv import service
    elif name == "forecast":
        from services.forecast import service
    else:
        raise SystemExit(f"unknown service {name!r}; one of {', '.join(SERVICES)}")
    return service.run


def _summary(name: str, content: dict) -> str:
    payload = content["payload"]
    if name == "rfm":
        return (
            f"{payload['population']['customers']:,} customers  |  "
            f"{len(payload['segments'])} segments  |  "
            f"champions {_segment(payload, 'champions')}  |  "
            f"legacy moved {payload['stability']['legacy_rank_first']['customers_moved_segment']:,} "
            f"on a shuffle"
        )
    if name == "cohort":
        return (
            f"{payload['population']['cohorts']} cohorts x {payload['population']['periods']} periods  |  "
            f"{payload['cells']['observed']} observed, {payload['cells']['partial']} partial, "
            f"{payload['cells']['censored']} censored  |  "
            f"month-1 weighted {payload['series'][1]['weighted']}"
        )
    if name == "clv":
        return (
            f"holdout {payload['holdout']['window']}  |  "
            f"model MAE {payload['evaluation']['bgnbd_gamma_gamma']['mae']} vs "
            f"trailing-90 {payload['evaluation']['trailing_90d']['mae']} vs "
            f"seasonal naive {payload['evaluation']['seasonal_naive']['mae']}  |  "
            f"winner: {payload['winner']}"
        )
    if name == "forecast":
        return (
            f"{payload['series']['complete_months']} complete months  |  "
            f"reference seasonal naive MAE {payload['backtest']['models']['seasonal_naive']['mae']}  |  "
            f"winner: {payload['backtest']['winner']} "
            f"(beats reference: {payload['backtest']['beats_reference']})"
        )
    return ""


def _segment(payload: dict, name: str) -> str:
    for segment in payload["segments"]:
        if segment["segment"] == name:
            return f"{segment['customers']:,} ({segment['revenue_share']:.1%} of revenue)"
    return "n/a"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("service", choices=SERVICES + ("all",))
    parser.add_argument("--as-of", required=True, help="business date, YYYY-MM-DD")
    parser.add_argument("--root", default=None, help="artifact root (default $ORA_DATA_DIR/outputs)")
    parser.add_argument("--json", action="store_true", help="print the envelope instead of a summary")
    args = parser.parse_args(argv)

    as_of = date.fromisoformat(args.as_of)
    paths = default_paths()
    root = Path(args.root) if args.root else paths.root / "outputs"
    store = open_store(paths)

    wanted = SERVICES if args.service == "all" else (args.service,)
    failed = 0
    try:
        for name in wanted:
            try:
                artifact = _runner(name)(as_of, paths=paths, store=store, root=root)
            except Exception as error:  # noqa: BLE001 - the CLI is the boundary
                failed += 1
                print(f"FAIL  {name:<9} {type(error).__name__}: {error}", file=sys.stderr)
                continue
            content = artifact.content
            if args.json:
                print(json.dumps(content, indent=2, sort_keys=True))
            else:
                print(f"OK    {name:<9} {artifact.payload_hash[:19]}  {artifact.path}")
                print(f"      {_summary(name, content)}")
    finally:
        store.close()
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
