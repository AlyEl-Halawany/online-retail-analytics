"""Publish the forecast artifact into the app-tier state the API reads.

The artifact under ``outputs/`` is the record of the run: assumptions, checks,
the backtest table, the payload. The request path cannot read a JSON file in a
warehouse directory, so this step projects the same run into ``forecast_run``
and ``forecast_point`` - one row for the run, one per horizon - and the API
serves that.

    python -m pipelines.publish_forecast --as-of 2011-12-09
    python -m pipelines.publish_forecast --as-of 2011-12-09 --run   # fit first

Idempotent per ``as_of``: the rows for that as_of are replaced, never appended,
so running it twice leaves one forecast, not two.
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
from api.settings import Settings  # noqa: E402
from cip.config import paths as default_paths  # noqa: E402
from services.forecast import readmodel  # noqa: E402

COLUMNS = (
    "as_of",
    "target_month_end",
    "model",
    "model_version",
    "feature_set_version",
    "training_start",
    "training_end",
    "training_months",
    "interval_method",
    "backtest_method",
    "backtest_origins",
    "backtest_mae",
    "backtest_mape",
    "backtest_bias",
    "caveat",
    "rejected",
    "run_id",
    "computed_at",
)


def newest_artifact(root: Path, as_of: date) -> Path:
    directory = root / "outputs" / "forecast" / f"as_of={as_of.isoformat()}"
    candidates = sorted(directory.glob("*.json"), key=lambda path: path.stat().st_mtime)
    if not candidates:
        raise SystemExit(
            f"no forecast artifact under {directory}; run `python -m pipelines.run_service "
            f"forecast --as-of {as_of.isoformat()}` first, or pass --artifact"
        )
    return candidates[-1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--as-of", required=True, help="the as_of of the artifact to publish")
    parser.add_argument("--artifact", default=None, help="path to the artifact JSON")
    parser.add_argument("--run", action="store_true", help="fit the forecast before publishing")
    parser.add_argument("--json", action="store_true", help="print the published row")
    args = parser.parse_args(argv)

    as_of = date.fromisoformat(args.as_of)
    paths = default_paths()

    if args.run:
        from pipelines.run_service import main as run_service

        run_service(["forecast", "--as-of", as_of.isoformat()])

    artifact_path = Path(args.artifact) if args.artifact else newest_artifact(paths.root, as_of)
    artifact = json.loads(artifact_path.read_text())
    payload = artifact["payload"]
    run_id = artifact.get("run_id")
    computed_at = datetime.now(timezone.utc)

    row = readmodel.run_row(payload, run_id=run_id, computed_at=computed_at)
    row["rejected"] = json.dumps(row["rejected"])
    points = readmodel.point_rows(payload)

    db = connect(Settings.from_env())
    try:
        placeholder = db.placeholder
        db.execute("DELETE FROM forecast_point WHERE as_of = " + placeholder, [as_of])
        db.execute("DELETE FROM forecast_run WHERE as_of = " + placeholder, [as_of])
        db.execute(
            "INSERT INTO forecast_run (" + ", ".join(COLUMNS) + ") VALUES ("
            + ", ".join([placeholder] * len(COLUMNS)) + ")",
            [row[column] for column in COLUMNS],
        )
        for point in points:
            db.execute(
                "INSERT INTO forecast_point (as_of, horizon, target_month, point, low_80, high_80) "
                "VALUES (" + ", ".join([placeholder] * 6) + ")",
                [
                    point["as_of"],
                    point["horizon"],
                    point["target_month"],
                    point["point"],
                    point["low_80"],
                    point["high_80"],
                ],
            )
    finally:
        db.close()

    summary = (
        f"published {row['model']} {row['model_version']} for as_of {row['as_of']}: "
        f"{len(points)} horizons to {row['target_month_end']}, backtest MAE {row['backtest_mae']}"
    )
    if args.json:
        print(json.dumps({"artifact": str(artifact_path), "run": row, "points": points}, indent=2, default=str))
    else:
        print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
