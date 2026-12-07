"""Publish the CLV model into the tables the API reads.

Two things come out of one run:

* the **model block** - specification, version, training window, holdout
  evaluation, every candidate that was scored, and the caveat - from the
  artifact the CLV service wrote;
* the **per-customer scores** - expected 90-day value and probability alive at
  ``as_of`` - from a fit on the snapshot at ``as_of``, which is what a page
  showing one customer needs.

The two are published together because a number on a screen without the error
that justifies it is a number nobody can check.

    python -m pipelines.publish_clv --as-of 2011-12-09
    python -m pipelines.publish_clv --as-of 2011-12-09 --run

Idempotent per ``as_of``: rows for that as_of are replaced, never appended.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api.db.store import connect  # noqa: E402
from api.repositories.customers import surrogate_id  # noqa: E402
from api.settings import Settings  # noqa: E402
from cip.config import FEATURE_SET_VERSION, paths as default_paths  # noqa: E402
from cip.storage.store import open_store  # noqa: E402
from services.clv import compute, serving  # noqa: E402
from services.common import snapshots  # noqa: E402

COLUMNS = (
    "as_of",
    "model",
    "model_version",
    "feature_set_version",
    "features_at",
    "horizon_days",
    "customers_scored",
    "customers_excluded",
    "holdout_window",
    "holdout_customers",
    "backtest_mae",
    "backtest_rmse",
    "backtest_spearman",
    "backtest_capture",
    "backtest_bias_share",
    "baseline_model",
    "baseline_mae",
    "evaluation",
    "caveat",
    "run_id",
    "computed_at",
)

CAVEAT = (
    "Ranks customers well and under-states level: on the 90-day holdout the model "
    "has the lowest MAE of the candidates and the highest rank correlation, and it "
    "predicts about two thirds of what the population actually spends, because the "
    "holdout is a Q4 window and the model has no seasonal term. Use it to order "
    "customers, not to size a budget."
)


def newest_artifact(root: Path, as_of: date) -> Path:
    directory = root / "outputs" / "clv" / f"as_of={as_of.isoformat()}"
    candidates = sorted(directory.glob("*.json"), key=lambda path: path.stat().st_mtime)
    if not candidates:
        raise SystemExit(
            f"no CLV artifact under {directory}; run `python -m pipelines.run_service clv "
            f"--as-of {as_of.isoformat()}` first, or pass --artifact"
        )
    return candidates[-1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--as-of", required=True)
    parser.add_argument("--artifact", default=None)
    parser.add_argument("--run", action="store_true", help="run the CLV service first")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    as_of = date.fromisoformat(args.as_of)
    paths = default_paths()

    if args.run:
        from pipelines.run_service import main as run_service

        run_service(["clv", "--as-of", as_of.isoformat()])

    artifact_path = Path(args.artifact) if args.artifact else newest_artifact(paths.root, as_of)
    artifact = json.loads(artifact_path.read_text())
    payload = artifact["payload"]
    run_id = artifact.get("run_id")
    evaluation = payload["evaluation"]
    model_name = payload["winner"]
    model_numbers = evaluation[model_name]
    baseline = payload["verdict"]["best_baseline"]

    store = open_store(paths)
    try:
        snapshot = snapshots.load(store, as_of, FEATURE_SET_VERSION)
        if snapshot.empty:
            snapshot = snapshots.ensure(paths, store, as_of, FEATURE_SET_VERSION)
    finally:
        store.close()
    scored = serving.score(snapshot, as_of)
    customer_rows = serving.rows(scored)

    db = connect(Settings.from_env())
    try:
        placeholder = db.placeholder
        identity = {
            str(row["source_customer_key"]): str(row["customer_id"])
            for row in db.query("SELECT customer_id, source_customer_key FROM customer_identity")
        }
        run_row = {
            "as_of": as_of,
            "model": model_name,
            "model_version": payload.get("model_version", compute.MODEL_VERSION),
            "feature_set_version": FEATURE_SET_VERSION,
            "features_at": scored["features_at"],
            "horizon_days": scored["horizon_days"],
            "customers_scored": scored["customers_scored"],
            "customers_excluded": scored["customers_excluded"],
            "holdout_window": payload["holdout"]["window"],
            "holdout_customers": int(payload["holdout"]["customers"]),
            "backtest_mae": model_numbers["mae"],
            "backtest_rmse": model_numbers["rmse"],
            "backtest_spearman": model_numbers["spearman"],
            "backtest_capture": model_numbers["top_decile_capture"],
            "backtest_bias_share": model_numbers["bias_share"],
            "baseline_model": baseline,
            "baseline_mae": evaluation[baseline]["mae"],
            "evaluation": json.dumps(evaluation),
            "caveat": CAVEAT,
            "run_id": run_id,
            "computed_at": datetime.now(timezone.utc),
        }
        db.execute("DELETE FROM clv_customer WHERE as_of = " + placeholder, [as_of])
        db.execute("DELETE FROM clv_run WHERE as_of = " + placeholder, [as_of])
        db.execute(
            "INSERT INTO clv_run (" + ", ".join(COLUMNS) + ") VALUES ("
            + ", ".join([placeholder] * len(COLUMNS)) + ")",
            [run_row[column] for column in COLUMNS],
        )
        unmapped = 0
        for row in customer_rows:
            customer_id = identity.get(row["customer_key"])
            if customer_id is None:
                customer_id = surrogate_id(row["customer_key"])
                unmapped += 1
            db.execute(
                "INSERT INTO clv_customer (as_of, customer_id, expected_90d_value, p_alive) "
                "VALUES (" + ", ".join([placeholder] * 4) + ")",
                [as_of, customer_id, row["expected_90d_value"], row["p_alive"]],
            )
    finally:
        db.close()

    summary = (
        f"published {run_row['model']} {run_row['model_version']} for as_of {as_of}: "
        f"{len(customer_rows)} customers scored, {scored['customers_excluded']} excluded, "
        f"{unmapped} keyed by the surrogate fallback, holdout MAE {run_row['backtest_mae']} "
        f"against {baseline} {run_row['baseline_mae']}"
    )
    if args.json:
        print(
            json.dumps(
                {"artifact": str(artifact_path), "run": run_row, "customers": len(customer_rows)},
                indent=2,
                default=str,
            )
        )
    else:
        print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
