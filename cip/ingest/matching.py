"""Matching a credit to the sale it reverses.

The source gives no pointer. A cancellation invoice draws from the same number
counter as a sale and points at numbers that mostly do not exist, so stripping
the ``C`` and joining on the invoice number resolves nothing. Matching has to be
done on content: same customer, same stock code, opposite quantity, same price,
against a purchase that happened before the credit.

That produces tiers, and the tiers are not equally strong:

``exact``
    Same customer, stock, price and absolute quantity. This is a reversal of a
    specific line and is safe to net against it.
``quantity``
    Same quantity, different price. Usually a re-priced return.
``price``
    Same price, different quantity. Usually a partial return of a larger line.
``none``
    No candidate. Either the original was never loaded, or the line is a
    journal correction with no original by construction.

Only ``exact`` is strong enough to net a credit against one sale line. The rest
are recorded with a lower confidence so a consumer can choose; folding
``price``-only into "matched" would overstate the match rate by a third.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

import pandas as pd

CONFIDENCE = {"exact": 1.0, "quantity": 0.8, "price": 0.5, "none": 0.0}

METHOD = "content:customer+stock+qty+price"


@dataclass
class MatchResult:
    links: pd.DataFrame
    stats: dict = field(default_factory=dict)


def _link_id(credit_fact_id: str, reverses_fact_id: str | None) -> str:
    payload = f"{credit_fact_id}\x1f{reverses_fact_id}".encode("utf-8")
    return hashlib.blake2b(payload, digest_size=20).hexdigest()


def match_credits(
    facts: pd.DataFrame,
    *,
    asserted_at: pd.Timestamp,
    batch_id: str,
    price_tolerance: float = 0.0,
) -> MatchResult:
    """Return one link assertion per credit line that found a candidate.

    ``facts`` must be the current fact view: every sale and every credit that
    has been loaded so far. Matching is re-derived from scratch on each load
    because a credit whose original has not arrived yet is not an error, it is
    an open question, and the answer changes as batches land.
    """
    product = facts[(facts["is_product"]) & (facts["customer_key"].notna())]
    credits = product[product["fact_kind"] == "credit"].sort_values(
        ["business_ts", "fact_id"]
    )
    sales = product[product["fact_kind"] == "sale"].sort_values(["business_ts", "fact_id"])

    # Index sales by (customer, stock). Each entry keeps its remaining
    # quantity so a line cannot be reversed twice.
    index: dict[tuple[str, str], list[dict]] = {}
    for row in sales.itertuples(index=False):
        index.setdefault((row.customer_key, row.stock_code), []).append(
            {
                "fact_id": row.fact_id,
                "business_ts": row.business_ts,
                "quantity": int(row.quantity),
                "price": row.unit_price,
                "remaining": int(row.quantity),
            }
        )

    rows: list[dict] = []
    tiers = {tier: 0 for tier in CONFIDENCE}
    matched_value = 0.0
    unmatched_value = 0.0

    for credit in credits.itertuples(index=False):
        wanted = abs(int(credit.quantity))
        price = credit.unit_price
        candidates = [
            sale
            for sale in index.get((credit.customer_key, credit.stock_code), ())
            if sale["remaining"] > 0 and sale["business_ts"] <= credit.business_ts
        ]
        choice, tier = _choose(candidates, wanted, price, price_tolerance)
        if choice is not None:
            choice["remaining"] -= wanted
            matched_value += float(credit.line_revenue)
        else:
            unmatched_value += float(credit.line_revenue)
        tiers[tier] += 1
        rows.append(
            {
                "link_id": _link_id(credit.fact_id, choice["fact_id"] if choice else None),
                "link_kind": "reverses",
                "credit_fact_id": credit.fact_id,
                "reverses_fact_id": choice["fact_id"] if choice else None,
                "tier": tier,
                "confidence": CONFIDENCE[tier],
                "method": METHOD,
                "asserted_at": asserted_at,
                "load_batch_id": batch_id,
                "business_month": credit.business_month,
            }
        )

    links = pd.DataFrame(
        rows,
        columns=[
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
        ],
    )
    total = len(links)
    stats = {
        "credit_lines": total,
        "tiers": tiers,
        "strict_match_rate": round(tiers["exact"] / total, 4) if total else None,
        "any_match_rate": round((total - tiers["none"]) / total, 4) if total else None,
        "matched_value": round(matched_value, 2),
        "unmatched_value": round(unmatched_value, 2),
    }
    return MatchResult(links=links, stats=stats)


def _choose(candidates: list[dict], wanted: int, price, tolerance: float):
    """Pick the strongest, most recent candidate. Tiers are tried in order."""
    if not candidates:
        return None, "none"

    def price_ok(sale) -> bool:
        return abs(float(sale["price"]) - float(price)) <= tolerance

    exact = [s for s in candidates if s["remaining"] == wanted and price_ok(s)]
    if exact:
        return max(exact, key=lambda s: s["business_ts"]), "exact"

    quantity = [s for s in candidates if s["remaining"] == wanted]
    if quantity:
        return max(quantity, key=lambda s: s["business_ts"]), "quantity"

    by_price = [s for s in candidates if price_ok(s)]
    if by_price:
        return max(by_price, key=lambda s: s["business_ts"]), "price"

    return None, "none"
