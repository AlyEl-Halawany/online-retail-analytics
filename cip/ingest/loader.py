"""The load: land, transform, write facts, assert links, record what happened.

Idempotency is enforced twice, on purpose:

1. The ledger. ``load_batch.source_sha256`` is unique, so the same file cannot
   be loaded twice and the second call is a no-op that returns the first one's
   outcome.
2. The facts themselves. ``fact_id`` is a hash of the fact's identity and the
   file that carried it, and ``v_fact`` keeps one row per id, so even a loader
   that bypassed the ledger cannot double count.

The first is a shortcut. The second is the guarantee.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pandas as pd

from ..config import FACT_SCHEMA_VERSION, Paths, paths as default_paths
from ..storage.store import BatchRecord, Ledger, Store, open_store
from ..warehouse import duck, parquet
from ..warehouse.facts import FACT_COLUMNS
from . import landing
from .identity import attach_identity
from .matching import match_credits
from .schema import DATASET_NAME
from .transforms import TransformContext, run_pipeline


@dataclass
class LoadResult:
    batch_id: str
    status: str
    source_sha256: str
    source_name: str
    rows_read: int
    facts_written: int
    quarantined: int
    business_min: str | None
    business_max: str | None
    stats: list = field(default_factory=list)
    match_stats: dict = field(default_factory=dict)
    part_files: tuple[Path, ...] = ()

    @property
    def skipped(self) -> bool:
        return self.status == "skipped"


def build_facts(frame: pd.DataFrame, batch_id: str, source_sha256: str) -> pd.DataFrame:
    """Turn a transformed frame into the fact contract, one row per line."""
    facts = attach_identity(frame, source_sha256)
    facts["load_batch_id"] = batch_id
    facts["source_file_sha256"] = source_sha256
    facts["fact_role"] = "original"
    facts["supersedes_fact_id"] = None
    facts["line_revenue"] = facts["quantity"] * facts["unit_price"]
    return facts[list(FACT_COLUMNS)]


def load_source(
    source: Path,
    *,
    paths: Paths | None = None,
    store: Store | None = None,
    received_at: datetime | None = None,
    match: bool = True,
) -> LoadResult:
    paths = paths or default_paths()
    landed = landing.land(Path(source), paths)

    owned_store = store is None
    store = store or open_store(paths)
    ledger = Ledger(store)
    try:
        existing = ledger.batch_by_sha(landed.sha256)
        if existing is not None:
            return LoadResult(
                batch_id=existing["batch_id"],
                status="skipped",
                source_sha256=landed.sha256,
                source_name=existing["source_name"],
                rows_read=int(existing["rows_read"]),
                facts_written=int(existing["facts_written"]),
                quarantined=int(existing["quarantined"]),
                business_min=str(existing["business_min"]),
                business_max=str(existing["business_max"]),
            )

        batch_id = f"batch-{uuid.uuid4().hex[:16]}"
        run_id = ledger.start_run("load", batch_id)
        recorded_at = _naive_utc(received_at or datetime.now(timezone.utc))

        try:
            rows = landing.read_rows(landed)
            ctx = TransformContext(recorded_at=recorded_at)
            frame, stats = run_pipeline(rows, ctx)
            facts = build_facts(frame, batch_id, landed.sha256)

            written = parquet.write_facts(facts, paths, batch_id)
            quarantined = parquet.write_quarantine(ctx.quarantine, paths, batch_id)

            match_stats: dict = {}
            if match:
                match_stats = _assert_links(paths, facts, batch_id, recorded_at)

            record = BatchRecord(
                batch_id=batch_id,
                dataset=DATASET_NAME,
                source_name=landed.name,
                source_sha256=landed.sha256,
                received_at=recorded_at.to_pydatetime(),
                business_min=facts["business_date"].min().date(),
                business_max=facts["business_date"].max().date(),
                rows_read=len(rows),
                facts_written=len(facts),
                quarantined=quarantined.rows,
                fact_schema_version=FACT_SCHEMA_VERSION,
            )
            ledger.record_batch(record)
            ledger.record_transform_stats(run_id, batch_id, stats)
            _upsert_customers(store, facts)
            ledger.finish_run(run_id, status="succeeded", rows_in=len(rows), rows_out=len(facts))

            return LoadResult(
                batch_id=batch_id,
                status="loaded",
                source_sha256=landed.sha256,
                source_name=landed.name,
                rows_read=len(rows),
                facts_written=len(facts),
                quarantined=quarantined.rows,
                business_min=str(facts["business_date"].min().date()),
                business_max=str(facts["business_date"].max().date()),
                stats=[s.as_dict() for s in stats],
                match_stats=match_stats,
                part_files=written.files,
            )
        except Exception as exc:  # noqa: BLE001 - the run ledger must record any failure
            ledger.finish_run(run_id, status="failed", error=f"{type(exc).__name__}: {exc}")
            raise
    finally:
        if owned_store:
            store.close()


def _assert_links(paths: Paths, facts: pd.DataFrame, batch_id: str, recorded_at: pd.Timestamp) -> dict:
    """Match every credit in the warehouse, not just the ones in this batch.

    A credit whose original arrives in a later file is not an error at load
    time. Re-deriving the whole set means the link appears as soon as the sale
    does, without touching the credit fact.
    """
    # Only lines a credit could possibly point at: product lines with a known
    # customer, restricted to the (customer, stock) pairs that were ever
    # returned. Reading the whole fact table here would cost more than the load.
    sql = """
        WITH returned AS (
            SELECT DISTINCT customer_key, stock_code
            FROM fact_current
            WHERE fact_kind = 'credit' AND is_product AND customer_key IS NOT NULL
        )
        SELECT f.*
        FROM fact_current f
        JOIN returned r ON r.customer_key = f.customer_key AND r.stock_code = f.stock_code
        WHERE f.is_product
    """
    con = duck.connect(paths)
    try:
        current = con.execute(sql).fetch_df()
    finally:
        con.close()
    result = match_credits(current, asserted_at=recorded_at, batch_id=batch_id)
    parquet.write_links(result.links, paths, batch_id)
    return result.stats


def _naive_utc(value) -> pd.Timestamp:
    """All clocks in the warehouse are naive UTC. One helper, used everywhere."""
    stamp = pd.Timestamp(value)
    return stamp.tz_localize(None) if stamp.tzinfo is None else stamp.tz_convert(None)


def _upsert_customers(store: Store, facts: pd.DataFrame) -> None:
    known = facts[facts["customer_key"].notna()]
    if known.empty:
        return
    dim = (
        known.groupby("customer_key")
        .agg(
            first_order_date=("business_date", "min"),
            last_order_date=("business_date", "max"),
            country=("country", "last"),
        )
        .reset_index()
    )
    dim["updated_at"] = _naive_utc(datetime.now(timezone.utc))
    store.insert_df(
        "dim_customer",
        dim,
        ["customer_key", "country", "first_order_date", "last_order_date", "updated_at"],
        on_conflict="(customer_key) DO UPDATE SET "
        "first_order_date = LEAST(dim_customer.first_order_date, EXCLUDED.first_order_date), "
        "last_order_date = GREATEST(dim_customer.last_order_date, EXCLUDED.last_order_date), "
        "country = EXCLUDED.country, updated_at = EXCLUDED.updated_at",
    )
