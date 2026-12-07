"""DuckDB over the Parquet facts.

Four views, each answering one question about identity:

``fact_raw``
    Everything on disk. Only used to debug a batch.
``fact``
    One row per ``fact_id``: re-running a batch cannot double count, even if
    the ledger was bypassed and the same file landed twice.
``fact_current``
    One row per ``fact_key``, latest ``recorded_at`` wins. This is the view that
    makes a correction a new fact rather than an update: the older row stays on
    disk and stops being current.
``fact_link`` / ``fact_link_current``
    Assertions about which fact reverses which. A link can be re-asserted as
    more facts arrive; the latest assertion per credit is the current one.

Money is ``DECIMAL(18,4)`` end to end, so a sum over a partition and a sum over
the whole table agree exactly. That is a precondition for the incremental-equals-
full test: floats would make the comparison approximate and the test useless.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pyarrow as pa

from ..config import Paths
from .parquet import FACT_ARROW_SCHEMA, LINK_ARROW_SCHEMA

FACT_VIEW_COLUMNS = (
    "fact_id, fact_key, fact_role, supersedes_fact_id, fact_kind, source_file_sha256, "
    "source_sheet, source_row_no, source_line_no, load_batch_id, recorded_at, "
    "business_ts, business_date, business_month, invoice_no, stock_code, description, "
    "quantity, unit_price, line_revenue, customer_key, country, line_type, "
    "is_product, is_price_valid, occurrences"
)

LINK_VIEW_COLUMNS = (
    "link_id, link_kind, credit_fact_id, reverses_fact_id, tier, confidence, method, "
    "asserted_at, load_batch_id, business_month"
)


def _empty_view(con: duckdb.DuckDBPyConnection, name: str, schema: pa.Schema) -> None:
    """Register an empty view with the real column types.

    A fresh checkout has no Parquet yet, and a query against a missing glob
    raises rather than returning nothing. Registering the empty table keeps
    every downstream query valid before the first load.
    """
    hive = schema.append(pa.field("business_month", pa.string()))
    con.register(f"_{name}_empty", pa.Table.from_pylist([], schema=hive))
    con.execute(f"CREATE VIEW {name} AS SELECT * FROM _{name}_empty")


def _glob(root: Path) -> str:
    return str(root / "*" / "*.parquet")


def _has_parquet(root: Path) -> bool:
    return root.exists() and any(root.glob("*/*.parquet"))


def connect(paths: Paths, *, database: str = ":memory:") -> duckdb.DuckDBPyConnection:
    """Open a connection with the fact views registered."""
    con = duckdb.connect(database)
    con.execute("SET TimeZone='UTC'")
    _register_facts(con, paths)
    _register_links(con, paths)
    return con


def _register_facts(con: duckdb.DuckDBPyConnection, paths: Paths) -> None:
    con.execute("DROP VIEW IF EXISTS fact_raw")
    con.execute("DROP VIEW IF EXISTS fact")
    con.execute("DROP VIEW IF EXISTS fact_current")
    if not _has_parquet(paths.facts):
        _empty_view(con, "fact_raw", FACT_ARROW_SCHEMA)
    else:
        con.execute(
            f"CREATE VIEW fact_raw AS SELECT * FROM read_parquet('{_glob(paths.facts)}', "
            "hive_partitioning=true)"
        )
    con.execute(
        f"""
        CREATE VIEW fact AS
        SELECT {FACT_VIEW_COLUMNS}
        FROM (
            SELECT *, row_number() OVER (PARTITION BY fact_id ORDER BY recorded_at DESC) AS _rn
            FROM fact_raw
        )
        WHERE _rn = 1
        """
    )
    con.execute(
        f"""
        CREATE VIEW fact_current AS
        SELECT {FACT_VIEW_COLUMNS}
        FROM (
            SELECT *, row_number() OVER (
                PARTITION BY fact_key ORDER BY recorded_at DESC, source_row_no DESC
            ) AS _rn
            FROM fact
        )
        WHERE _rn = 1
        """
    )


def _register_links(con: duckdb.DuckDBPyConnection, paths: Paths) -> None:
    con.execute("DROP VIEW IF EXISTS fact_link")
    con.execute("DROP VIEW IF EXISTS fact_link_current")
    if not _has_parquet(paths.fact_links):
        _empty_view(con, "fact_link", LINK_ARROW_SCHEMA)
    else:
        con.execute(
            f"CREATE VIEW fact_link AS SELECT {LINK_VIEW_COLUMNS} FROM read_parquet("
            f"'{_glob(paths.fact_links)}', hive_partitioning=true)"
        )
    con.execute(
        f"""
        CREATE VIEW fact_link_current AS
        SELECT {LINK_VIEW_COLUMNS}
        FROM (
            SELECT *, row_number() OVER (
                PARTITION BY credit_fact_id ORDER BY asserted_at DESC, tier ASC
            ) AS _rn
            FROM fact_link
        )
        WHERE _rn = 1
        """
    )


def query(paths: Paths, sql: str, params: list | None = None):
    """Run one statement against a fresh connection and return a DataFrame."""
    con = connect(paths)
    try:
        return con.execute(sql, params or []).fetch_df()
    finally:
        con.close()
