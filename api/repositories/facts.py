"""The one analytical read allowed on the request path.

A customer's full transaction history cannot be precomputed for every customer
and every window, so it is read from the fact table on demand, under the guard:
one bounded query, one deadline, one row cap, admitted by a slot that is
separate from the job lane. Everything else about a customer comes from a
precomputed table.

The query is deliberately narrow: product lines for one customer key, newest
first, limited. It never aggregates over the whole table, which is the shape
that made the old dashboard slow.
"""

from __future__ import annotations

from typing import Any

from cip.config import Paths

from ..guard.executor import Result, run_duckdb

TRANSACTION_COLUMNS = (
    "fact_id, invoice_no, business_date, fact_kind, stock_code, description, "
    "quantity, line_revenue, customer_key"
)


def transactions(
    paths: Paths,
    *,
    customer_keys: list[str],
    limit: int,
    timeout_seconds: float,
    row_cap: int,
    include_credits: bool = True,
) -> Result:
    """One customer's lines, newest first, bounded three ways.

    ``limit`` is what the caller asked for, ``row_cap`` is what the role is
    allowed, and ``timeout_seconds`` is how long the lane will let it run. The
    smaller of the first two wins.
    """
    if not customer_keys:
        return Result(columns=[], rows=[], truncated=False, row_cap=row_cap, duration_ms=0)
    effective = max(1, min(int(limit), int(row_cap)))
    placeholders = ", ".join(["?"] * len(customer_keys))
    kind_clause = "" if include_credits else " AND fact_kind = 'sale'"
    sql = (
        f"SELECT {TRANSACTION_COLUMNS} FROM fact_current "
        f"WHERE customer_key IN ({placeholders}) AND is_product{kind_clause} "
        "ORDER BY business_date DESC, invoice_no DESC, source_line_no DESC "
        f"LIMIT {effective + 1}"
    )
    result = run_duckdb(
        paths,
        sql,
        list(customer_keys),
        timeout_seconds=timeout_seconds,
        row_cap=effective,
    )
    return result
