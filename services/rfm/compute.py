"""RFM segmentation: deterministic quantile scores, stated once.

The defect being fixed
----------------------
The old scorer cut quintiles on ``rank(method="first")``, which breaks ties by
row position. Frequency is almost all ties - 1,623 customers have one invoice,
944 have two - so the cut landed wherever the row order put it. The audit
measured 1,270 of 5,878 customers changing F score and 673 (11.4%) changing
segment between two runs on identical data.

The rule here
-------------
For each dimension:

1. Sort the population's values.
2. Take the empirical quantiles at 0.2, 0.4, 0.6, 0.8 by **linear
   interpolation** over that sorted array. This is a function of the multiset of
   values and nothing else.
3. A customer's bucket is ``1 + the number of cut points strictly below their
   value``.

Step 3 is what makes ties safe: every customer with the same value gets the same
bucket, whichever row they arrived in. The cost is that buckets cannot all be
20% wide when values tie - and in this data they cannot, because a third of the
base has exactly one invoice. That trade is the right way round: unequal buckets
are visible in the output (``bucket_sizes``), an unstable label is not.

Recency is scored the same way and then inverted, because lower is better.

Segments
--------
The ten ordered rules are the foundation's (``cip.features.snapshots._segment``),
adopted unchanged so that a customer who moves segment here moves because the
scoring changed, not because two teams wrote two rule tables. Every combination
of (r, f, m) lands in a named segment; the last rule is a total, not a
catch-all with a condition attached.
"""

from __future__ import annotations

from typing import Mapping

import numpy as np
import pandas as pd

from ..common.lineage import num

MODEL_VERSION = "rfm-quantile-v1"

#: Cut points, as fractions of the population. Stated here, once, and carried in
#: the artifact so a reader does not have to trust a docstring.
CUTS = (0.2, 0.4, 0.6, 0.8)

DIMENSIONS = (
    # name, snapshot column, higher is better
    ("recency", "recency_days", False),
    ("frequency", "frequency_orders", True),
    ("monetary", "monetary_net", True),
)

#: The rule table, in evaluation order. First match wins; the last row matches
#: everything left, which is what makes coverage total.
SEGMENT_RULES: tuple[tuple[str, str], ...] = (
    ("champions", "r >= 4 and f >= 4 and m >= 4"),
    ("loyal", "r >= 4 and f >= 3"),
    ("potential_loyalist", "r >= 4 and f <= 2 and m >= 3"),
    ("new", "r >= 4 and f == 1"),
    ("promising", "r == 3 and f >= 3"),
    ("need_attention", "r == 3 and m >= 3"),
    ("cannot_lose", "r <= 2 and f >= 4 and m >= 4"),
    ("at_risk", "r <= 2 and f >= 3"),
    ("at_risk_low_value", "r <= 2 and m >= 3"),
    ("hibernating", "r <= 2"),
    ("need_attention", "otherwise"),
)

SEGMENTS = tuple(dict.fromkeys(name for name, _ in SEGMENT_RULES))


def cut_points(values: pd.Series) -> list[float]:
    """The four cut points of one dimension, from the sorted values.

    ``np.quantile`` with ``method="linear"`` is a pure function of the sorted
    array: no ordering information survives into it. Values are floats, and the
    array is sorted explicitly rather than trusted to arrive sorted.
    """
    array = np.sort(np.asarray(values, dtype="float64"))
    return [float(np.quantile(array, q, method="linear")) for q in CUTS]


def bucket(values: pd.Series, cuts: list[float]) -> pd.Series:
    """1 + the number of cut points strictly below each value."""
    array = np.asarray(values, dtype="float64")
    out = np.ones(len(array), dtype="int64")
    for cut in cuts:
        out += (array > cut).astype("int64")
    return pd.Series(out, index=values.index, dtype="int64")


def score(frame: pd.DataFrame) -> pd.DataFrame:
    """Add ``rfm_*_score`` and ``rfm_score`` to a snapshot frame.

    Pure: same frame in, same frame out, whatever the row order.
    """
    out = frame.copy()
    for name, column, higher_is_better in DIMENSIONS:
        values = pd.to_numeric(out[column], errors="coerce").astype("float64")
        cuts = cut_points(values)
        scored = bucket(values, cuts)
        out[f"rfm_{name}_score"] = scored if higher_is_better else 6 - scored
        out.attrs[f"cuts_{name}"] = cuts
    out["rfm_score"] = (
        out["rfm_recency_score"] * 100 + out["rfm_frequency_score"] * 10 + out["rfm_monetary_score"]
    )
    return out


def segment(r: int, f: int, m: int) -> str:
    if r >= 4 and f >= 4 and m >= 4:
        return "champions"
    if r >= 4 and f >= 3:
        return "loyal"
    if r >= 4 and f <= 2 and m >= 3:
        return "potential_loyalist"
    if r >= 4 and f == 1:
        return "new"
    if r == 3 and f >= 3:
        return "promising"
    if r == 3 and m >= 3:
        return "need_attention"
    if r <= 2 and f >= 4 and m >= 4:
        return "cannot_lose"
    if r <= 2 and f >= 3:
        return "at_risk"
    if r <= 2 and m >= 3:
        return "at_risk_low_value"
    return "hibernating" if r <= 2 else "need_attention"


def assign(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    out["segment"] = [
        segment(int(r), int(f), int(m))
        for r, f, m in zip(
            out["rfm_recency_score"], out["rfm_frequency_score"], out["rfm_monetary_score"]
        )
    ]
    return out


# ---------------------------------------------------------------------------
# The old scorer, kept only as a measuring instrument
# ---------------------------------------------------------------------------


def legacy_rank_first(frame: pd.DataFrame) -> pd.DataFrame:
    """The scorer this replaces, reproduced so the defect can be measured.

    ``rank(method="first")`` is positional: it numbers ties in the order the rows
    arrive. Running this on a frame and on a shuffled copy of the same frame is
    how the artifact puts a number on the defect instead of quoting a number from
    a document.
    """
    out = frame.copy()
    for name, column, higher_is_better in DIMENSIONS:
        values = pd.to_numeric(out[column], errors="coerce").astype("float64")
        values = values.fillna(values.max() if values.notna().any() else 0.0)
        ranks = values.rank(method="first", pct=True)
        buckets = np.ceil(ranks * 5).clip(1, 5).astype("int64")
        out[f"rfm_{name}_score"] = buckets if higher_is_better else 6 - buckets
    out["rfm_score"] = (
        out["rfm_recency_score"] * 100 + out["rfm_frequency_score"] * 10 + out["rfm_monetary_score"]
    )
    return assign(out)


# ---------------------------------------------------------------------------
# Computation
# ---------------------------------------------------------------------------


def compute(snapshot: pd.DataFrame, as_of) -> tuple[dict, pd.DataFrame]:
    """The whole analysis, as a pure function of the snapshot frame."""
    if snapshot.empty:
        raise ValueError("rfm: the snapshot is empty; nothing to segment")

    everything = snapshot.sort_values("customer_key", kind="mergesort").reset_index(drop=True)
    # A customer with no sale invoice is a customer of the credit ledger, not of
    # the segmentation: there is no recency to score. They are excluded, and
    # counted, rather than scored as if they were maximally lapsed.
    base = everything[pd.to_numeric(everything["frequency_orders"], errors="coerce").fillna(0) >= 1]
    base = base.reset_index(drop=True)
    scored = assign(score(base))

    payload: dict = {
        "population": {
            "customers": int(len(scored)),
            "as_of": str(as_of),
            "revenue_net": num(scored["monetary_net"].sum(), 2),
            "excluded_no_sale": int(len(everything) - len(scored)),
            "excluded_note": (
                "customers in the snapshot whose only facts are credits or adjustments: "
                "no sale invoice, so no recency and no frequency to score"
            ),
        },
        "definition": {
            "cuts": list(CUTS),
            "cut_method": "empirical quantile, linear interpolation over the sorted values",
            "bucket_rule": "score = 1 + count(cut point < value); recency inverted",
            "score_range": "1..5 per dimension, rfm_score = 100*r + 10*f + m",
            "segment_rules": [{"segment": name, "when": rule} for name, rule in SEGMENT_RULES],
        },
        "cut_points": {},
        "bucket_sizes": {},
    }

    for name, column, _ in DIMENSIONS:
        payload["cut_points"][name] = [num(c) for c in scored.attrs[f"cuts_{name}"]]
        counts = scored[f"rfm_{name}_score"].value_counts().sort_index()
        payload["bucket_sizes"][name] = {
            str(int(score_value)): int(count)
            for score_value, count in counts.items()
        }

    # --- segment summary -------------------------------------------------
    summary = (
        scored.groupby("segment", observed=True)
        .agg(
            customers=("customer_key", "size"),
            revenue_net=("monetary_net", "sum"),
            avg_monetary=("monetary_net", "mean"),
            median_recency_days=("recency_days", "median"),
            median_frequency=("frequency_orders", "median"),
        )
        .reset_index()
        .sort_values("revenue_net", ascending=False)
    )
    total_revenue = float(scored["monetary_net"].sum())
    payload["segments"] = [
        {
            "segment": row.segment,
            "customers": int(row.customers),
            "customer_share": num(row.customers / len(scored)),
            "revenue_net": num(row.revenue_net, 2),
            # Postgres hands numeric columns back as Decimal, DuckDB as float;
            # dividing a Decimal by a float raises, so coerce the money side.
            "revenue_share": num(float(row.revenue_net) / total_revenue) if total_revenue else None,
            "avg_monetary": num(row.avg_monetary, 2),
            "median_recency_days": num(row.median_recency_days, 1),
            "median_frequency": num(row.median_frequency, 1),
        }
        for row in summary.itertuples(index=False)
    ]

    # --- coverage: every customer has a segment, and every segment is named --
    unassigned = int(scored["segment"].isna().sum())
    unknown = sorted(set(scored["segment"]) - set(SEGMENTS))
    payload["coverage"] = {
        "customers": int(len(scored)),
        "unassigned": unassigned,
        "unknown_labels": unknown,
        "segments_used": int(scored["segment"].nunique()),
        "segments_defined": len(SEGMENTS),
    }

    # --- stability: the defect, measured on this data ---------------------
    reference = scored.sort_values("customer_key", kind="mergesort").reset_index(drop=True)
    shuffled = scored.sample(frac=1.0, random_state=7)
    stable = assign(score(shuffled)).sort_values("customer_key", kind="mergesort").reset_index(drop=True)
    scores = ["rfm_recency_score", "rfm_frequency_score", "rfm_monetary_score"]
    moved_score = int((stable[scores].to_numpy() != reference[scores].to_numpy()).any(axis=1).sum())
    moved_segment = int((stable["segment"] != reference["segment"]).sum())

    legacy = legacy_rank_first(base).sort_values("customer_key", kind="mergesort").reset_index(drop=True)
    legacy_shuffled = (
        legacy_rank_first(base.sample(frac=1.0, random_state=7))
        .sort_values("customer_key", kind="mergesort")
        .reset_index(drop=True)
    )
    legacy_f = int((legacy["rfm_frequency_score"] != legacy_shuffled["rfm_frequency_score"]).sum())
    legacy_segment = int((legacy["segment"] != legacy_shuffled["segment"]).sum())

    payload["stability"] = {
        "this_rule": {
            "shuffle_seed": 7,
            "customers_moved_any_score": moved_score,
            "customers_moved_segment": moved_segment,
        },
        "legacy_rank_first": {
            "shuffle_seed": 7,
            "customers_moved_f_score": legacy_f,
            "customers_moved_f_score_share": num(legacy_f / len(base)),
            "customers_moved_segment": legacy_segment,
            "customers_moved_segment_share": num(legacy_segment / len(base)),
        },
        "definition_change_vs_snapshot": {
            "customers_moved_segment": int(
                (scored["segment"].to_numpy() != base["segment"].to_numpy()).sum()
            ),
            "note": (
                "fs1 snapshot scores with average ranks; this service cuts on value quantiles. "
                "Both are order-independent; they are different definitions, so the version moved."
            ),
        },
    }

    membership = scored[
        [
            "customer_key",
            "recency_days",
            "frequency_orders",
            "monetary_net",
            "rfm_recency_score",
            "rfm_frequency_score",
            "rfm_monetary_score",
            "rfm_score",
            "segment",
        ]
    ].sort_values(["segment", "monetary_net", "customer_key"], ascending=[True, False, True])

    return payload, membership.reset_index(drop=True)
