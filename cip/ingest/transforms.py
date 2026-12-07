"""Named, ordered, accounted-for transforms.

Every rule that touches a row is a transform with a name, a policy and a count.
The policy says what the rule is allowed to do to a row:

``mutate``
    Add or rewrite columns. No row leaves the frame.
``flag``
    Mark rows so a downstream measure can exclude them. No row leaves the frame.
``reclassify``
    Change what a row *is* (a postage line is not merchandise). No row leaves.
``collapse``
    Fold byte-identical rows into one fact that remembers how many times it was
    asserted.
``drop``
    Remove a row that cannot be represented as a fact, and write it to
    quarantine with the reason.

Only two rules are allowed to drop: a row whose date or number cannot be parsed,
and a row with no invoice number, stock code or quantity. Everything else the
audit called dirty, cancellations, negative quantities, zero prices, duplicates
and anonymous customers, is kept and classified, because dropping it is how the
current pipeline lost the ability to compute a return rate at all.

The order matters and is fixed by :data:`PIPELINE`.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any, Callable

import pandas as pd

from .schema import DATE_FORMAT

# ---------------------------------------------------------------------------
# Non-product taxonomy
# ---------------------------------------------------------------------------

#: Named stock codes that are not merchandise. Every entry here was read out of
#: the file: they are the codes whose description is a charge, a correction or a
#: voucher rather than a product.
NON_PRODUCT_CODES: dict[str, str] = {
    "POST": "postage",
    "DOT": "postage",
    "C2": "postage",
    "C3": "postage",
    "M": "manual_adjustment",
    "m": "manual_adjustment",
    "ADJUST": "manual_adjustment",
    "ADJUST2": "manual_adjustment",
    "ADJUST3": "manual_adjustment",
    "AMAZONFEE": "fee",
    "BANK CHARGES": "fee",
    "CRUK": "fee",
    "B": "bad_debt",
    "D": "discount",
    "S": "sample",
    "TEST001": "test",
    "TEST002": "test",
}

#: Prefixes that identify a voucher rather than a product.
NON_PRODUCT_PREFIXES: tuple[tuple[str, str], ...] = (("gift_0001_", "gift_voucher"),)

#: What a merchandise stock code looks like: five digits, optionally followed by
#: up to three letters (``85099B``, ``84879B``). Anything else that is not a
#: named code above is ``unclassified``: kept, excluded from product revenue,
#: and reported by code so a human can promote it into the table.
PRODUCT_CODE_PATTERN = re.compile(r"^\d{5}[A-Za-z]{0,3}$")


def classify_stock_code(code: str) -> str:
    """Return the ``line_type`` for one stock code."""
    if code in NON_PRODUCT_CODES:
        return NON_PRODUCT_CODES[code]
    for prefix, line_type in NON_PRODUCT_PREFIXES:
        if code.startswith(prefix):
            return line_type
    if PRODUCT_CODE_PATTERN.match(code):
        return "product"
    return "unclassified"


# ---------------------------------------------------------------------------
# Plumbing
# ---------------------------------------------------------------------------


@dataclass
class TransformContext:
    """Everything a transform needs that is not in the frame."""

    recorded_at: pd.Timestamp
    quarantine: list[tuple[str, pd.DataFrame]] = field(default_factory=list)

    def quarantine_rows(self, reason: str, rows: pd.DataFrame) -> None:
        if len(rows):
            self.quarantine.append((reason, rows.copy()))


@dataclass
class TransformStat:
    name: str
    policy: str
    rows_in: int
    rows_out: int
    dropped: int
    flagged: int
    detail: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "transform": self.name,
            "policy": self.policy,
            "rows_in": self.rows_in,
            "rows_out": self.rows_out,
            "dropped": self.dropped,
            "flagged": self.flagged,
            "detail": self.detail,
        }


TransformFn = Callable[[pd.DataFrame, TransformContext], tuple[pd.DataFrame, TransformStat]]


@dataclass(frozen=True)
class Transform:
    name: str
    policy: str
    fn: TransformFn

    def __call__(self, frame: pd.DataFrame, ctx: TransformContext):
        rows_in = len(frame)
        out, stat = self.fn(frame, ctx)
        if stat.rows_in != rows_in:
            raise AssertionError(f"{self.name}: reported rows_in {stat.rows_in} != {rows_in}")
        if stat.rows_out != len(out):
            raise AssertionError(f"{self.name}: reported rows_out {stat.rows_out} != {len(out)}")
        if stat.rows_out != stat.rows_in - stat.dropped:
            raise AssertionError(f"{self.name}: rows_in - dropped != rows_out")
        return out, stat


# ---------------------------------------------------------------------------
# The transforms
# ---------------------------------------------------------------------------


def _normalise_text(frame: pd.DataFrame, ctx: TransformContext):
    out = frame.copy()
    blanks = pd.Series(False, index=out.index)
    for column in ("invoice_no", "stock_code", "description", "customer_id", "country"):
        values = out[column].astype("string").str.strip()
        blanks |= values.fillna("").eq("") & out[column].notna()
        out[column] = values.mask(values.eq(""), pd.NA)
    stat = TransformStat(
        name="normalise_text",
        policy="mutate",
        rows_in=len(frame),
        rows_out=len(out),
        dropped=0,
        flagged=int(blanks.sum()),
        detail={"blanked_to_null": int(blanks.sum())},
    )
    return out, stat


def _coerce_types(frame: pd.DataFrame, ctx: TransformContext):
    out = frame.copy()
    parsed_ts = pd.to_datetime(out["invoice_ts"], format=DATE_FORMAT, errors="coerce")
    quantity = pd.to_numeric(out["quantity"], errors="coerce")
    price = pd.to_numeric(out["unit_price"], errors="coerce")

    bad = parsed_ts.isna() | quantity.isna() | price.isna()
    if bad.any():
        ctx.quarantine_rows("unparseable_value", out[bad])
    out = out[~bad].copy()
    out["invoice_ts"] = parsed_ts[~bad]
    out["quantity"] = quantity[~bad].astype("int64")
    out["unit_price"] = price[~bad].astype("float64")

    stat = TransformStat(
        name="coerce_types",
        policy="drop",
        rows_in=len(frame),
        rows_out=len(out),
        dropped=int(bad.sum()),
        flagged=0,
        detail={"unparseable_date": int(parsed_ts.isna().sum()),
                "unparseable_quantity": int(quantity.isna().sum()),
                "unparseable_price": int(price.isna().sum())},
    )
    return out, stat


def _require_identity(frame: pd.DataFrame, ctx: TransformContext):
    missing = (
        frame["invoice_no"].isna()
        | frame["stock_code"].isna()
        | frame["quantity"].isna()
    )
    if missing.any():
        ctx.quarantine_rows("missing_identity", frame[missing])
    out = frame[~missing].copy()
    stat = TransformStat(
        name="require_identity",
        policy="drop",
        rows_in=len(frame),
        rows_out=len(out),
        dropped=int(missing.sum()),
        flagged=0,
        detail={"missing_invoice_no": int(frame["invoice_no"].isna().sum()),
                "missing_stock_code": int(frame["stock_code"].isna().sum())},
    )
    return out, stat


def _classify_invoice(frame: pd.DataFrame, ctx: TransformContext):
    """A C invoice is a credit. An A invoice is a bookkeeping adjustment."""
    out = frame.copy()
    prefix = out["invoice_no"].str.slice(0, 1)
    out["fact_kind"] = "sale"
    out.loc[prefix.eq("C"), "fact_kind"] = "credit"
    out.loc[prefix.eq("A"), "fact_kind"] = "adjustment"
    counts = out["fact_kind"].value_counts().to_dict()
    stat = TransformStat(
        name="classify_invoice",
        policy="mutate",
        rows_in=len(frame),
        rows_out=len(out),
        dropped=0,
        flagged=0,
        detail={"kinds": {k: int(v) for k, v in counts.items()}},
    )
    return out, stat


def _classify_line(frame: pd.DataFrame, ctx: TransformContext):
    out = frame.copy()
    codes = out["stock_code"].unique()
    mapping = {code: classify_stock_code(code) for code in codes}
    out["line_type"] = out["stock_code"].map(mapping)
    out["is_product"] = out["line_type"].eq("product")
    by_type = out["line_type"].value_counts().to_dict()
    revenue = out.assign(_rev=out["quantity"] * out["unit_price"]).groupby("line_type")["_rev"].sum()
    stat = TransformStat(
        name="classify_line",
        policy="reclassify",
        rows_in=len(frame),
        rows_out=len(out),
        dropped=0,
        flagged=int((~out["is_product"]).sum()),
        detail={
            "rows_by_line_type": {k: int(v) for k, v in by_type.items()},
            "revenue_by_line_type": {k: round(float(v), 2) for k, v in revenue.items()},
        },
    )
    return out, stat


def _validate_price(frame: pd.DataFrame, ctx: TransformContext):
    """Price must be strictly positive to carry revenue.

    Zero and negative prices are kept: they are real rows, they carry units and
    they are how stock write-offs appear. They are excluded from revenue by a
    flag rather than by deletion, so the units still reconcile.
    """
    out = frame.copy()
    out["is_price_valid"] = out["unit_price"] > 0
    invalid = ~out["is_price_valid"]
    stat = TransformStat(
        name="validate_price",
        policy="flag",
        rows_in=len(frame),
        rows_out=len(out),
        dropped=0,
        flagged=int(invalid.sum()),
        detail={
            "zero_price_rows": int((out["unit_price"] == 0).sum()),
            "negative_price_rows": int((out["unit_price"] < 0).sum()),
            "units_on_invalid_price": int(out.loc[invalid, "quantity"].sum()),
        },
    )
    return out, stat


def _resolve_customer(frame: pd.DataFrame, ctx: TransformContext):
    """Normalise the customer id, and keep anonymous demand as its own fact.

    The id arrives as a float-ish string (``17850`` or ``17850.0``). It is
    canonicalised to ``C17850`` so it sorts, joins and never renders as
    ``14156.0`` the way the dashboard does today. A row with no id is not
    dropped: unattributed demand is 22.8% of the file and dropping it is what
    makes revenue fail to reconcile.
    """
    out = frame.copy()
    digits = out["customer_id"].astype("string").str.replace(r"\.0+$", "", regex=True)
    digits = digits.str.replace(r"[^0-9]", "", regex=True)
    anonymous = digits.isna() | digits.eq("")
    out["customer_key"] = ("C" + digits.str.zfill(5)).mask(anonymous, pd.NA)
    out["is_anonymous"] = anonymous

    multi_country = (
        out.loc[~anonymous]
        .groupby("customer_key")["country"]
        .nunique()
        .loc[lambda s: s > 1]
    )
    stat = TransformStat(
        name="resolve_customer",
        policy="mutate",
        rows_in=len(frame),
        rows_out=len(out),
        dropped=0,
        flagged=int(anonymous.sum()),
        detail={
            "anonymous_rows": int(anonymous.sum()),
            "customers": int(out["customer_key"].nunique()),
            "customers_with_multiple_countries": int(len(multi_country)),
            "multi_country_keys": sorted(multi_country.index.tolist())[:20],
        },
    )
    return out, stat


def _derive_dates(frame: pd.DataFrame, ctx: TransformContext):
    out = frame.copy()
    out["business_ts"] = out["invoice_ts"]
    out["business_date"] = out["invoice_ts"].dt.normalize()
    out["business_month"] = out["invoice_ts"].dt.strftime("%Y-%m")
    out["recorded_at"] = ctx.recorded_at
    stat = TransformStat(
        name="derive_dates",
        policy="mutate",
        rows_in=len(frame),
        rows_out=len(out),
        dropped=0,
        flagged=0,
        detail={
            "business_min": str(out["business_date"].min().date()),
            "business_max": str(out["business_date"].max().date()),
            "months": int(out["business_month"].nunique()),
        },
    )
    return out, stat


#: Columns whose byte equality defines "the same line". The two worksheets
#: overlap by 22,523 rows, so this cannot be scoped to a file.
CONTENT_KEY: tuple[str, ...] = (
    "invoice_no",
    "stock_code",
    "description",
    "quantity",
    "invoice_ts",
    "unit_price",
    "customer_id",
    "country",
)


def _collapse_duplicate_lines(frame: pd.DataFrame, ctx: TransformContext):
    """Fold byte-identical rows into one fact that remembers the count.

    The extract has no line number, so two identical lines on one invoice are
    indistinguishable from a double entry. Collapsing is the only safe reading
    at the identity layer: the fact keeps ``occurrences`` so a report that
    believes they are two real lines can multiply by it, and the quality suite
    reports the value at stake.
    """
    keys = list(CONTENT_KEY)
    grouped = (
        frame.groupby(keys, sort=False, dropna=False)
        .agg(
            occurrences=("source_row_no", "size"),
            sheet_count=("source_sheet", "nunique"),
        )
        .reset_index()
    )
    # One representative row per distinct content: the first in source order.
    representative = frame.drop_duplicates(keys, keep="first")
    out = representative.merge(grouped, on=keys, how="left", sort=False)
    out["occurrences"] = out["occurrences"].astype("int64")

    removed = len(frame) - len(out)
    cross_sheet = int(grouped["sheet_count"].gt(1).sum())
    value_removed = float(
        ((out["occurrences"] - 1) * out["quantity"] * out["unit_price"]).sum()
    )
    stat = TransformStat(
        name="collapse_duplicate_lines",
        policy="collapse",
        rows_in=len(frame),
        rows_out=len(out),
        dropped=removed,
        flagged=int((out["occurrences"] > 1).sum()),
        detail={
            "source_rows_collapsed": removed,
            "facts_with_multiple_assertions": int((out["occurrences"] > 1).sum()),
            "facts_asserted_by_both_sheets": cross_sheet,
            "value_at_stake": round(value_removed, 2),
        },
    )
    return out, stat


def _assign_line_numbers(frame: pd.DataFrame, ctx: TransformContext):
    """Invent a stable line number inside each invoice.

    The source has none. Ordering by stock code, quantity, price and description
    makes the number a function of content rather than of file order, so the
    same line gets the same number however the file is sorted.
    """
    out = frame.copy()
    order = out.sort_values(
        ["invoice_no", "stock_code", "quantity", "unit_price", "description"],
        kind="mergesort",
        na_position="last",
    )
    out.loc[order.index, "source_line_no"] = (
        order.groupby("invoice_no").cumcount() + 1
    )
    out["source_line_no"] = out["source_line_no"].astype("int64")
    stat = TransformStat(
        name="assign_line_numbers",
        policy="mutate",
        rows_in=len(frame),
        rows_out=len(out),
        dropped=0,
        flagged=0,
        detail={"invoices": int(out["invoice_no"].nunique())},
    )
    return out, stat


def _content_hash(frame: pd.DataFrame) -> pd.Series:
    joined = frame[CONTENT_KEY[0]].astype("string").fillna("\x00")
    for column in CONTENT_KEY[1:]:
        joined = joined.str.cat(frame[column].astype("string").fillna("\x00"), sep="\x1f")
    return joined.map(lambda s: hashlib.blake2b(s.encode("utf-8"), digest_size=16).hexdigest())


#: The pipeline. Order is the contract: the published row counts depend on it,
#: which is exactly the failure the audit found in the old loader.
PIPELINE: tuple[Transform, ...] = (
    Transform("normalise_text", "mutate", _normalise_text),
    Transform("coerce_types", "drop", _coerce_types),
    Transform("require_identity", "drop", _require_identity),
    Transform("classify_invoice", "mutate", _classify_invoice),
    Transform("classify_line", "reclassify", _classify_line),
    Transform("validate_price", "flag", _validate_price),
    Transform("resolve_customer", "mutate", _resolve_customer),
    Transform("derive_dates", "mutate", _derive_dates),
    Transform("collapse_duplicate_lines", "collapse", _collapse_duplicate_lines),
    Transform("assign_line_numbers", "mutate", _assign_line_numbers),
)


def run_pipeline(frame: pd.DataFrame, ctx: TransformContext):
    """Apply :data:`PIPELINE` in order and return the frame plus every stat."""
    stats: list[TransformStat] = []
    current = frame
    for transform in PIPELINE:
        current, stat = transform(current, ctx)
        stats.append(stat)
    return current, stats
