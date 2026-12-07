"""The fact schema, as a contract.

One row per source line, collapsed by content (see ``ingest.identity``). Facts
are append-only: a correction is a new row with the same ``fact_key`` and a
later ``recorded_at``, never an update. ``v_fact_current`` in DuckDB resolves
which row of a ``fact_key`` is current.

The canonical store is Parquet, partitioned by ``business_month``. This module
holds the column contract that both the writer and the readers agree on; it is
deliberately engine-neutral so the same columns can be materialised into
Postgres for the storage benchmark without a second definition.
"""

from __future__ import annotations

#: Column order of a fact row. The Parquet writer enforces this order and the
#: readers select by name, so the order is documentation rather than logic.
FACT_COLUMNS: tuple[str, ...] = (
    "fact_id",
    "fact_key",
    "fact_role",
    "supersedes_fact_id",
    "fact_kind",
    "source_file_sha256",
    "source_sheet",
    "source_row_no",
    "source_line_no",
    "load_batch_id",
    "recorded_at",
    "business_ts",
    "business_date",
    "business_month",
    "invoice_no",
    "stock_code",
    "description",
    "quantity",
    "unit_price",
    "line_revenue",
    "customer_key",
    "country",
    "line_type",
    "is_product",
    "is_price_valid",
    "occurrences",
)

#: ``fact_kind`` values. A sale adds revenue, a credit removes it, an
#: adjustment is a bookkeeping entry that is neither (bad-debt write-offs).
FACT_KINDS = ("sale", "credit", "adjustment")

#: ``line_type`` values, in the order the classifier tries them.
LINE_TYPES = (
    "postage",
    "manual_adjustment",
    "fee",
    "bad_debt",
    "discount",
    "sample",
    "gift_voucher",
    "test",
    "product",
    "unclassified",
)

#: The only line type that counts as merchandise. Everything else is reported
#: separately and excluded from customer metrics, because a customer charged
#: carriage is not a customer who bought something.
PRODUCT_LINE = "product"

#: ``fact_role`` values. ``original`` is a line as first recorded;
#: ``correction`` restates an earlier fact and points at it.
FACT_ROLES = ("original", "correction")

#: Link kinds asserted between facts. A credit reverses a sale; the assertion
#: is a fact in its own right because it can arrive long after both.
LINK_KINDS = ("reverses",)

#: Match tiers, strongest first. The tier travels with the link so a consumer
#: can decide how much to trust it: only ``exact`` is strong enough to net a
#: credit against a specific sale line for reporting.
MATCH_TIERS = ("exact", "quantity", "price", "none")

LINK_COLUMNS: tuple[str, ...] = (
    "link_id",
    "link_kind",
    "credit_fact_id",
    "reverses_fact_id",
    "tier",
    "confidence",
    "method",
    "asserted_at",
    "load_batch_id",
    "business_month",
)
