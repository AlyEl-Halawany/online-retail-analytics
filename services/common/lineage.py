"""Lineage: what every number on a screen is allowed to be traced back to.

A service output is one JSON document plus zero or more CSV tables. The document
carries the four tags the product requires (``feature_set_version``, ``as_of``,
``model_version``, ``run_id``), the assumptions the computation rests on, the
checks it ran on itself, and a ``payload_hash`` over the numbers it produced.

The hash is the determinism contract, and it is deliberately narrow:

* it covers the **payload** - the numbers and the definition that produced them;
* it excludes ``run_id`` and ``computed_at``, because two runs of the same
  computation are the same computation even though they are different runs;
* it is taken after every float has been rounded to :data:`FLOAT_PLACES`. That
  rounding is the boundary between "the same answer" and "the same answer to
  within the last bit of a float". Without it a determinism test would be a test
  of the BLAS kernel, not of the analysis.

Idempotency for a given ``as_of`` falls out of the same design: the artifact
path is keyed by ``(service, as_of, feature_set_version, model_version)``, so a
re-run overwrites the same file with the same payload hash rather than
accumulating a second answer. Every run is still recorded, once, in the
append-only ``runs.jsonl`` ledger beside it.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Mapping

import pandas as pd

SCHEMA = "cip.service_output/1"

#: Floats are rounded to this many decimal places before the payload is hashed
#: and written. Money keeps four, probabilities six; six covers both and is far
#: below the precision of anything this data can support.
FLOAT_PLACES = 6


# ---------------------------------------------------------------------------
# Canonical serialisation
# ---------------------------------------------------------------------------


def _default(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, float) and value != value:  # NaN
        return None
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        return value.item()
    if hasattr(value, "tolist"):
        return value.tolist()
    raise TypeError(f"{type(value).__name__} is not JSON serialisable in a service payload")


def canonical_json(obj: Any) -> str:
    """One serialisation, so a hash means something."""
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), default=_default, ensure_ascii=False
    )


def payload_hash(payload: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(_round(payload)).encode("utf-8")).hexdigest()


def _round(obj: Any) -> Any:
    """Round every float, recursively, to :data:`FLOAT_PLACES`.

    Booleans are checked before numbers because ``bool`` is an ``int``. NaN and
    the infinities are not numbers this data can produce, and if one appears it
    becomes ``None`` rather than a value that hashes differently every run.
    """
    if isinstance(obj, bool) or obj is None or isinstance(obj, (str, int)):
        return obj
    if isinstance(obj, float):
        if obj != obj or obj in (float("inf"), float("-inf")):
            return None
        return round(obj, FLOAT_PLACES)
    if isinstance(obj, Decimal):
        return round(float(obj), FLOAT_PLACES)
    if isinstance(obj, (date, datetime)):
        return obj.isoformat()
    if isinstance(obj, Mapping):
        return {str(k): _round(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_round(v) for v in obj]
    if hasattr(obj, "item") and not isinstance(obj, (str, bytes)):
        return _round(obj.item())
    if hasattr(obj, "tolist"):
        return _round(obj.tolist())
    raise TypeError(f"{type(obj).__name__} cannot be rounded for a payload")


def num(value: Any, places: int = FLOAT_PLACES) -> float | None:
    """A number ready for a payload: rounded, and ``None`` where there is none."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        value = float(value)
    try:
        as_float = float(value)
    except (TypeError, ValueError):
        return None
    if as_float != as_float or as_float in (float("inf"), float("-inf")):
        return None
    return round(as_float, places)


# ---------------------------------------------------------------------------
# Input fingerprint
# ---------------------------------------------------------------------------


def fingerprint(frame: pd.DataFrame, columns: Iterable[str] | None = None) -> str:
    """A hash of the input rows, order-independent.

    Two runs that saw the same customers and the same values get the same
    fingerprint even if the rows arrived in a different order, which is what
    makes it useful as evidence for a determinism claim.
    """
    columns = list(columns or frame.columns)
    view = frame[columns].copy()
    for column in view.columns:
        if pd.api.types.is_datetime64_any_dtype(view[column]):
            view[column] = view[column].astype(str)
    records = sorted(canonical_json(row) for row in view.astype(object).where(
        pd.notna(view), None
    ).itertuples(index=False, name=None))
    digest = hashlib.sha256()
    for record in records:
        digest.update(record.encode("utf-8"))
    return "sha256:" + digest.hexdigest()


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------


def new_run_id(service: str) -> str:
    return f"{service}-{uuid.uuid4().hex[:16]}"


@dataclass(frozen=True)
class RunContext:
    service: str
    as_of: date
    feature_set_version: str
    model_version: str
    root: Path
    run_id: str = field(default="")
    computed_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if not self.run_id:
            object.__setattr__(self, "run_id", new_run_id(self.service))

    @property
    def directory(self) -> Path:
        return self.root / self.service / f"as_of={self.as_of.isoformat()}"

    @property
    def stem(self) -> str:
        return f"{self.feature_set_version}__{self.model_version}"

    @property
    def artifact_path(self) -> Path:
        return self.directory / f"{self.stem}.json"

    def tags(self) -> dict:
        return {
            "service": self.service,
            "as_of": self.as_of.isoformat(),
            "feature_set_version": self.feature_set_version,
            "model_version": self.model_version,
            "run_id": self.run_id,
        }


@dataclass(frozen=True)
class Artifact:
    path: Path
    payload_hash: str
    run_id: str
    tables: dict = field(default_factory=dict)

    @property
    def content(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))


def write(
    ctx: RunContext,
    *,
    payload: Mapping,
    assumptions: Iterable[str],
    checks: Iterable[Mapping],
    inputs: Mapping,
    tables: Mapping[str, pd.DataFrame] | None = None,
    notes: str | None = None,
) -> Artifact:
    """Write the envelope, the tables, and the ledger row.

    The write is atomic (temp file plus ``os.replace``) because a half-written
    artifact that still parses is worse than no artifact: a consumer would read
    a number nobody computed.
    """
    ctx.directory.mkdir(parents=True, exist_ok=True)
    tables = tables or {}
    table_index = {}
    for name, frame in tables.items():
        path = ctx.directory / f"{name}__{ctx.stem}.csv"
        frame.to_csv(path, index=False)
        table_index[name] = {
            "path": str(path),
            "rows": int(len(frame)),
            "sha256": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
        }

    digest = payload_hash(payload)
    envelope = {
        "schema": SCHEMA,
        **ctx.tags(),
        "computed_at": ctx.computed_at.isoformat(),
        "inputs": dict(inputs),
        "assumptions": list(assumptions),
        "checks": list(checks),
        "payload_hash": digest,
        "payload": _round(payload),
        "tables": table_index,
        "notes": notes,
    }

    target = ctx.artifact_path
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(envelope, indent=2, sort_keys=True, default=_default), encoding="utf-8")
    os.replace(tmp, target)

    _ledger(ctx, digest, table_index)
    return Artifact(path=target, payload_hash=digest, run_id=ctx.run_id, tables=table_index)


def _ledger(ctx: RunContext, digest: str, tables: Mapping) -> None:
    """One line per run, append-only.

    The ledger is how a re-run is visible without the artifact changing: the
    artifact holds the answer, the ledger holds the fact that somebody asked for
    it again.
    """
    line = {
        "run_id": ctx.run_id,
        "as_of": ctx.as_of.isoformat(),
        "feature_set_version": ctx.feature_set_version,
        "model_version": ctx.model_version,
        "payload_hash": digest,
        "computed_at": ctx.computed_at.isoformat(),
        "tables": {name: info["rows"] for name, info in tables.items()},
    }
    path = ctx.root / ctx.service / "runs.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line, sort_keys=True, default=_default) + "\n")


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def check(name: str, ok: bool, detail: str = "") -> dict:
    return {"name": name, "status": "PASS" if ok else "FAIL", "detail": detail}


def require(checks: Iterable[Mapping], service: str) -> None:
    failed = [c for c in checks if c["status"] != "PASS"]
    if failed:
        names = ", ".join(f"{c['name']} ({c['detail']})" for c in failed)
        raise ValueError(f"{service}: refusing to publish a failing run: {names}")
