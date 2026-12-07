"""Parquet materialisation of facts and links.

Layout::

    warehouse/facts/business_month=2009-12/part-<batch>-000.parquet
    warehouse/fact_links/business_month=2009-12/part-<batch>-000.parquet
    warehouse/quarantine/<batch>.parquet

Partitioning by ``business_month`` is what makes a single month replayable and
a trailing-window query cheap: a rescore over 25 months reads 25 files, and a
"what changed last month" query reads one.

One file per batch per partition. Files are never rewritten, so a batch can be
identified, re-read and, if it was wrong, ignored by filtering on
``load_batch_id``. The logical fact table is the deduplicated view in
:mod:`cip.warehouse.duck`, not the pile of files.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from ..config import Paths
from .facts import FACT_COLUMNS, LINK_COLUMNS

MONEY = pa.decimal128(18, 4)
PRICE = pa.decimal128(12, 4)

FACT_ARROW_SCHEMA = pa.schema(
    [
        ("fact_id", pa.string()),
        ("fact_key", pa.string()),
        ("fact_role", pa.string()),
        ("supersedes_fact_id", pa.string()),
        ("fact_kind", pa.string()),
        ("source_file_sha256", pa.string()),
        ("source_sheet", pa.string()),
        ("source_row_no", pa.int32()),
        ("source_line_no", pa.int32()),
        ("load_batch_id", pa.string()),
        ("recorded_at", pa.timestamp("us")),
        ("business_ts", pa.timestamp("us")),
        ("business_date", pa.date32()),
        ("invoice_no", pa.string()),
        ("stock_code", pa.string()),
        ("description", pa.string()),
        ("quantity", pa.int32()),
        ("unit_price", PRICE),
        ("line_revenue", MONEY),
        ("customer_key", pa.string()),
        ("country", pa.string()),
        ("line_type", pa.string()),
        ("is_product", pa.bool_()),
        ("is_price_valid", pa.bool_()),
        ("occurrences", pa.int32()),
    ]
)

LINK_ARROW_SCHEMA = pa.schema(
    [
        ("link_id", pa.string()),
        ("link_kind", pa.string()),
        ("credit_fact_id", pa.string()),
        ("reverses_fact_id", pa.string()),
        ("tier", pa.string()),
        ("confidence", pa.float64()),
        ("method", pa.string()),
        ("asserted_at", pa.timestamp("us")),
        ("load_batch_id", pa.string()),
    ]
)


@dataclass(frozen=True)
class WriteResult:
    files: tuple[Path, ...]
    rows: int


#: Money is quantised to four decimal places on the way in and stored as
#: DECIMAL. Floating point never reaches the warehouse, so a sum over a month
#: and a sum over the whole table agree to the penny, which is what makes the
#: incremental-equals-full comparison exact rather than approximate.
MONEY_QUANTUM = Decimal("0.0001")


def _decimal_array(values: pd.Series, precision: int) -> pa.Array:
    quantised = [
        Decimal(repr(float(value))).quantize(MONEY_QUANTUM)
        for value in values.to_numpy()
    ]
    return pa.array(quantised, type=pa.decimal128(precision, 4))


def _to_table(frame: pd.DataFrame, schema: pa.Schema) -> pa.Table:
    missing = [name for name in schema.names if name not in frame.columns]
    if missing:
        raise AssertionError(f"frame is missing columns required by the schema: {missing}")
    data = frame[list(schema.names)].copy()
    arrays = []
    for field in schema:
        if field.type == PRICE:
            arrays.append(_decimal_array(data[field.name], 12))
        elif field.type == MONEY:
            arrays.append(_decimal_array(data[field.name], 18))
        else:
            arrays.append(pa.array(data[field.name], type=field.type, from_pandas=True))
    return pa.Table.from_arrays(arrays, schema=schema)


def write_facts(frame: pd.DataFrame, paths: Paths, batch_id: str) -> WriteResult:
    return _write_partitioned(frame, paths.facts, batch_id, FACT_ARROW_SCHEMA, "business_month")


def write_links(frame: pd.DataFrame, paths: Paths, batch_id: str) -> WriteResult:
    if frame.empty:
        return WriteResult(files=(), rows=0)
    return _write_partitioned(
        frame, paths.fact_links, batch_id, LINK_ARROW_SCHEMA, "business_month"
    )


def write_quarantine(frames: list[tuple[str, pd.DataFrame]], paths: Paths, batch_id: str) -> WriteResult:
    if not frames:
        return WriteResult(files=(), rows=0)
    paths.quarantine.mkdir(parents=True, exist_ok=True)
    target = paths.quarantine / f"{batch_id}.parquet"
    blocks = []
    for reason, frame in frames:
        block = frame.copy()
        block["drop_reason"] = reason
        blocks.append(block)
    combined = pd.concat(blocks, ignore_index=True)
    combined.to_parquet(target, index=False)
    return WriteResult(files=(target,), rows=len(combined))


def _write_partitioned(
    frame: pd.DataFrame,
    root: Path,
    batch_id: str,
    schema: pa.Schema,
    partition_column: str,
) -> WriteResult:
    if frame.empty:
        return WriteResult(files=(), rows=0)
    written: list[Path] = []
    ordered = frame.sort_values([partition_column, "fact_id" if "fact_id" in frame else partition_column])
    for month, group in ordered.groupby(partition_column, sort=True):
        group = group.drop(columns=[partition_column])
        directory = root / f"{partition_column}={month}"
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"part-{batch_id}.parquet"
        table = _to_table(group, schema)
        pq.write_table(table, target, compression="zstd")
        written.append(target)
    return WriteResult(files=tuple(written), rows=len(frame))
