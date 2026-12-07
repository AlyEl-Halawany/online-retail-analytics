"""The check suite: what an on-call engineer reads at 3am.

Every check is a named assertion with an expected value taken from a full run
over the real extract. The expectations live in :data:`BASELINE` and are quoted
in the message, so a failure says what changed and by how much rather than
"assertion failed".

Two rules the suite follows:

* **Numbers, not adjectives.** A failing check prints the value, the expected
  value, the difference and the share of the difference.
* **A check that cannot run says so.** A missing ledger is a SKIP with the
  reason, never a PASS.

Exit status is 1 if any check fails.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

import pandas as pd

from ..config import Paths, paths as default_paths
from ..storage.store import Store, open_store
from ..warehouse import duck

PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"


@dataclass(frozen=True)
class Baseline:
    """Expected values from a full load of the UCI extract.

    Every number here was measured on the real file, and the comment beside it
    says what it counts. Changing one of these is a decision, not a fix.
    """

    source_rows: int = 1_067_371          # rows across both worksheets
    facts: int = 1_033_036                # distinct lines after content collapse
    invoices: int = 53_628                # distinct invoice numbers
    months: int = 25                      # business months, 2009-12 .. 2011-12
    customers: int = 5_942                # distinct customer ids
    collapsed_rows: int = 34_335          # source rows folded into another fact
    cross_sheet_facts: int = 22_202       # facts asserted by both worksheets
    gross_revenue: Decimal = Decimal("20465198.39")    # sales, all line types
    credit_revenue: Decimal = Decimal("-1462050.61")   # C invoices
    adjustment_revenue: Decimal = Decimal("-147614.08")  # A invoices, bad debt
    net_revenue: Decimal = Decimal("18855533.70")      # the three above
    anonymous_facts: int = 235_151
    anonymous_invoices: int = 8_752
    anonymous_product_revenue: Decimal = Decimal("2574124.18")
    product_sale_revenue: Decimal = Decimal("19642692.15")
    non_product_facts: int = 5_980
    non_product_positive_revenue: Decimal = Decimal("833941.87")
    unclassified_facts: int = 180
    unclassified_revenue: Decimal = Decimal("1132.89")
    zero_price_facts: int = 6_014
    negative_price_facts: int = 5
    negative_quantity_zero_price: int = 3_393
    negative_quantity_units: int = -569_314
    credit_lines: int = 17_586
    tier_exact: int = 6_116
    tier_quantity: int = 221
    tier_price: int = 9_061
    tier_none: int = 2_188
    credit_lag_p50: float = 12.0
    credit_lag_p90: float = 103.0
    credit_lag_p99: float = 362.0
    credit_lag_max: int = 707
    credit_lag_over_90_share: float = 11.24
    last_business_date: str = "2011-12-09"


BASELINE = Baseline()


@dataclass
class CheckResult:
    name: str
    status: str
    headline: str
    expected: str | None = None
    detail: list[str] = field(default_factory=list)


def _money(value) -> str:
    amount = Decimal(str(value))
    sign = "-" if amount < 0 else ""
    return f"{sign}GBP {abs(amount):,.2f}"


def _pct(part, whole) -> float:
    return float(part) / float(whole) * 100 if whole else 0.0


def _close(actual, expected, tolerance: float = 0.01) -> bool:
    return abs(float(actual) - float(expected)) <= tolerance


class Checker:
    def __init__(self, paths: Paths, store: Store | None = None):
        self.paths = paths
        self.con = duck.connect(paths)
        self.store = store
        self.results: list[CheckResult] = []

    # -- helpers -----------------------------------------------------------
    def scalar(self, sql: str):
        row = self.con.execute(sql).fetchone()
        return None if row is None else row[0]

    def frame(self, sql: str) -> pd.DataFrame:
        return self.con.execute(sql).fetchdf()

    def add(self, result: CheckResult) -> None:
        self.results.append(result)

    def compare(self, name, actual, expected, headline, *, tolerance=0.0, detail=()):
        ok = _close(actual, expected, tolerance) if tolerance else actual == expected
        status = PASS if ok else FAIL
        text = headline.format(actual=actual)
        if not ok:
            text += f"  (expected {expected}, difference {actual - expected:+})"
        self.add(CheckResult(name, status, text, str(expected), list(detail)))

    # -- the checks --------------------------------------------------------
    def run(self) -> list[CheckResult]:
        self.check_volume()
        self.check_identity()
        self.check_sheet_overlap()
        self.check_duplicates()
        self.check_revenue()
        self.check_credits()
        self.check_credit_lag()
        self.check_anonymous()
        self.check_no_mixed_invoices()
        self.check_non_product()
        self.check_price_anomalies()
        self.check_freshness()
        return self.results

    def check_volume(self) -> None:
        facts = self.scalar("SELECT count(*) FROM fact")
        self.compare(
            "fact_count",
            int(facts),
            BASELINE.facts,
            "{actual:,} facts",
            detail=[f"source rows {BASELINE.source_rows:,}, collapsed {BASELINE.collapsed_rows:,}"],
        )
        invoices = int(self.scalar("SELECT count(DISTINCT invoice_no) FROM fact"))
        self.compare("invoice_count", invoices, BASELINE.invoices, "{actual:,} invoices")
        months = int(self.scalar("SELECT count(DISTINCT business_month) FROM fact"))
        self.compare("month_coverage", months, BASELINE.months, "{actual} business months")
        customers = int(
            self.scalar("SELECT count(DISTINCT customer_key) FROM fact WHERE customer_key IS NOT NULL")
        )
        self.compare("customer_count", customers, BASELINE.customers, "{actual:,} customers")

    def check_identity(self) -> None:
        dup_ids = int(
            self.scalar("SELECT count(*) FROM (SELECT fact_id FROM fact_raw GROUP BY 1 HAVING count(*) > 1)")
        )
        self.compare("fact_id_unique", dup_ids, 0, "{actual} duplicated fact ids")
        dup_keys = int(
            self.scalar(
                "SELECT count(*) FROM (SELECT fact_key FROM fact_current GROUP BY 1 HAVING count(*) > 1)"
            )
        )
        self.compare("fact_key_current_unique", dup_keys, 0, "{actual} fact keys with two current rows")

    def check_sheet_overlap(self) -> None:
        """The two worksheets overlap. If that overlap is ingested twice, the
        fact count rises by 22,523 and revenue by GBP 377,488.45. The fact
        count check catches it; this one names it."""
        stats = self._transform_stat("collapse_duplicate_lines")
        if stats is None:
            self.add(CheckResult("sheet_overlap", SKIP, "no ledger: cannot read the collapse statistics"))
            return
        actual = int(stats.get("facts_asserted_by_both_sheets", -1))
        self.compare(
            "sheet_overlap",
            actual,
            BASELINE.cross_sheet_facts,
            "{actual:,} facts asserted by both worksheets",
            detail=["the overlap is collapsed once; ingesting it twice adds 22,523 rows"],
        )

    def check_duplicates(self) -> None:
        extra = int(self.scalar("SELECT coalesce(sum(occurrences - 1), 0) FROM fact"))
        value = self.scalar(
            "SELECT coalesce(sum((occurrences - 1) * line_revenue), 0) FROM fact"
        )
        self.compare(
            "duplicate_lines",
            extra,
            BASELINE.collapsed_rows,
            f"{{actual:,}} source rows collapsed, {_money(value)} at stake",
            detail=["the measure excludes them; the facts record how many times each was asserted"],
        )

    def check_revenue(self) -> None:
        gross = self.scalar("SELECT coalesce(sum(line_revenue), 0) FROM fact WHERE fact_kind = 'sale'")
        credits = self.scalar("SELECT coalesce(sum(line_revenue), 0) FROM fact WHERE fact_kind = 'credit'")
        adjustments = self.scalar(
            "SELECT coalesce(sum(line_revenue), 0) FROM fact WHERE fact_kind = 'adjustment'"
        )
        net = self.scalar("SELECT coalesce(sum(line_revenue), 0) FROM fact")
        ok = (
            _close(gross, BASELINE.gross_revenue)
            and _close(credits, BASELINE.credit_revenue)
            and _close(adjustments, BASELINE.adjustment_revenue)
            and _close(net, BASELINE.net_revenue)
        )
        reconciled = _close(Decimal(gross) + Decimal(credits) + Decimal(adjustments), Decimal(net))
        status = PASS if ok and reconciled else FAIL
        detail = [
            f"gross          {_money(gross):>18}  expected {_money(BASELINE.gross_revenue)}",
            f"cancellations  {_money(credits):>18}  expected {_money(BASELINE.credit_revenue)}",
            f"adjustments    {_money(adjustments):>18}  expected {_money(BASELINE.adjustment_revenue)}",
            f"net            {_money(net):>18}  expected {_money(BASELINE.net_revenue)}",
            f"gross + cancellations + adjustments == net: {reconciled}",
        ]
        self.add(
            CheckResult(
                "revenue_reconciliation",
                status,
                f"{_money(net)} net from {_money(gross)} gross",
                _money(BASELINE.net_revenue),
                detail,
            )
        )

    def check_credits(self) -> None:
        tiers = self.frame(
            """
            SELECT tier, count(*) AS n FROM fact_link_current
            WHERE link_kind = 'reverses' GROUP BY 1
            """
        )
        counts = {row.tier: int(row.n) for row in tiers.itertuples()}
        total = sum(counts.values())
        expected = {
            "exact": BASELINE.tier_exact,
            "quantity": BASELINE.tier_quantity,
            "price": BASELINE.tier_price,
            "none": BASELINE.tier_none,
        }
        ok = counts == expected
        strict = counts.get("exact", 0) / total * 100 if total else 0.0
        any_match = (total - counts.get("none", 0)) / total * 100 if total else 0.0
        detail = [
            f"exact (same quantity and price)   {counts.get('exact', 0):>6,}",
            f"quantity only                    {counts.get('quantity', 0):>6,}",
            f"price only (partial return)      {counts.get('price', 0):>6,}",
            f"no candidate                     {counts.get('none', 0):>6,}",
            f"strict rate {strict:.1f}%, any-match rate {any_match:.1f}%",
            "strict counts line-level reversals only; a price-only match is a partial return, not a failure",
        ]
        self.add(
            CheckResult(
                "credit_matching",
                PASS if ok else FAIL,
                f"{total:,} credit lines, {counts.get('none', 0):,} unmatched"
                + ("" if ok else f"  (expected tiers {expected})"),
                f"{BASELINE.tier_exact}/{BASELINE.tier_quantity}/{BASELINE.tier_price}/{BASELINE.tier_none}",
                detail,
            )
        )

    def check_credit_lag(self) -> None:
        """How long after the sale the credit arrives. This is the distribution
        that makes ``as_of`` load-bearing: there is no cutoff that closes the
        book, so a snapshot taken at 90 days differs from one taken at 400."""
        row = self.frame(
            """
            WITH link AS (
                SELECT credit_fact_id, reverses_fact_id FROM fact_link_current
                WHERE link_kind = 'reverses' AND reverses_fact_id IS NOT NULL
            ), lagged AS (
                SELECT date_diff('day', s.business_date, c.business_date) AS d
                FROM link l
                JOIN fact c ON c.fact_id = l.credit_fact_id
                JOIN fact s ON s.fact_id = l.reverses_fact_id
            )
            SELECT count(*) AS n,
                   quantile_cont(d, 0.5) AS p50,
                   quantile_cont(d, 0.9) AS p90,
                   quantile_cont(d, 0.99) AS p99,
                   max(d) AS mx,
                   sum(CASE WHEN d > 90 THEN 1 ELSE 0 END) AS over_90
            FROM lagged
            """
        ).iloc[0]
        over_share = _pct(row["over_90"], row["n"])
        ok = (
            abs(float(row["p50"]) - BASELINE.credit_lag_p50) <= 2
            and abs(float(row["p90"]) - BASELINE.credit_lag_p90) <= 5
            and abs(over_share - BASELINE.credit_lag_over_90_share) <= 1.0
        )
        self.add(
            CheckResult(
                "credit_lag",
                PASS if ok else FAIL,
                f"median {row['p50']:.0f}d, p90 {row['p90']:.0f}d, "
                f"p99 {row['p99']:.0f}d, max {row['mx']}d, {over_share:.1f}% arrive after 90 days",
                f"p50 {BASELINE.credit_lag_p50}, p90 {BASELINE.credit_lag_p90}, "
                f"p99 {BASELINE.credit_lag_p99}, max {BASELINE.credit_lag_max}",
                [f"{int(row['over_90']):,} of {int(row['n']):,} matched credits land more than 90 days after the sale"],
            )
        )

    def check_anonymous(self) -> None:
        facts = int(self.scalar("SELECT count(*) FROM fact WHERE customer_key IS NULL"))
        invoices = int(
            self.scalar("SELECT count(DISTINCT invoice_no) FROM fact WHERE customer_key IS NULL")
        )
        product_revenue = self.scalar(
            "SELECT coalesce(sum(line_revenue), 0) FROM fact "
            "WHERE customer_key IS NULL AND fact_kind = 'sale' AND is_product"
        )
        product_total = self.scalar(
            "SELECT coalesce(sum(line_revenue), 0) FROM fact WHERE fact_kind = 'sale' AND is_product"
        )
        share = _pct(product_revenue, product_total)
        ok = (
            facts == BASELINE.anonymous_facts
            and invoices == BASELINE.anonymous_invoices
            and _close(product_revenue, BASELINE.anonymous_product_revenue)
        )
        self.add(
            CheckResult(
                "anonymous_share",
                PASS if ok else FAIL,
                f"{facts:,} facts ({_pct(facts, BASELINE.facts):.2f}%) across {invoices:,} invoices, "
                f"{_money(product_revenue)} product revenue ({share:.2f}% of product gross)",
                f"{BASELINE.anonymous_facts:,} facts / {BASELINE.anonymous_invoices:,} invoices",
                [
                    "8,752 is the number of invoices with no CustomerID. A profile circulated on",
                    "2026-12-07 quoted 2,922; that figure counted only anonymous product-sale",
                    "invoices, not invoices, and understated the set by a factor of three.",
                ],
            )
        )

    def check_no_mixed_invoices(self) -> None:
        mixed = int(
            self.scalar(
                """
                SELECT count(*) FROM (
                    SELECT invoice_no FROM fact
                    GROUP BY 1
                    HAVING bool_or(customer_key IS NULL) AND bool_or(customer_key IS NOT NULL)
                )
                """
            )
        )
        self.add(
            CheckResult(
                "no_mixed_invoices",
                PASS if mixed == 0 else FAIL,
                f"{mixed} invoices mix anonymous and identified lines",
                "0",
                ["customer id is a property of the invoice in this extract, so dropping anonymous rows never splits one"],
            )
        )

    def check_non_product(self) -> None:
        facts = int(self.scalar("SELECT count(*) FROM fact WHERE NOT is_product"))
        positive = self.scalar(
            "SELECT coalesce(sum(line_revenue), 0) FROM fact WHERE NOT is_product AND line_revenue > 0"
        )
        unclassified = int(self.scalar("SELECT count(*) FROM fact WHERE line_type = 'unclassified'"))
        unclassified_revenue = self.scalar(
            "SELECT coalesce(sum(line_revenue), 0) FROM fact WHERE line_type = 'unclassified'"
        )
        gross = self.scalar("SELECT coalesce(sum(line_revenue), 0) FROM fact")
        share = _pct(abs(Decimal(unclassified_revenue)), abs(Decimal(gross)))
        ok = (
            facts == BASELINE.non_product_facts
            and _close(positive, BASELINE.non_product_positive_revenue)
            and unclassified <= BASELINE.unclassified_facts
            and share < 0.05
        )
        self.add(
            CheckResult(
                "non_product_lines",
                PASS if ok else FAIL,
                f"{facts:,} non-product lines, {_money(positive)} positive revenue, "
                f"{unclassified:,} unclassified ({share:.3f}% of gross)",
                f"{BASELINE.non_product_facts:,} lines / {_money(BASELINE.non_product_positive_revenue)}",
                [
                    "classified by a named table of codes plus a product-code pattern;",
                    "anything unmatched is 'unclassified' and excluded, never guessed into a product",
                ],
            )
        )

    def check_price_anomalies(self) -> None:
        zero = int(self.scalar("SELECT count(*) FROM fact WHERE unit_price = 0"))
        negative = int(self.scalar("SELECT count(*) FROM fact WHERE unit_price < 0"))
        neg_qty = int(self.scalar("SELECT count(*) FROM fact WHERE quantity < 0 AND unit_price = 0"))
        units = int(self.scalar("SELECT coalesce(sum(quantity), 0) FROM fact WHERE quantity < 0 AND unit_price = 0"))
        ok = (
            zero == BASELINE.zero_price_facts
            and negative == BASELINE.negative_price_facts
            and neg_qty == BASELINE.negative_quantity_zero_price
            and units == BASELINE.negative_quantity_units
        )
        self.add(
            CheckResult(
                "price_anomalies",
                PASS if ok else FAIL,
                f"{zero:,} zero-price, {negative} negative-price, "
                f"{neg_qty:,} negative-quantity at zero price ({units:,} units)",
                f"{BASELINE.zero_price_facts}/{BASELINE.negative_price_facts}/"
                f"{BASELINE.negative_quantity_zero_price}",
                ["kept as facts with is_price_valid = false, excluded from revenue, counted here"],
            )
        )

    def check_freshness(self) -> None:
        latest = str(self.scalar("SELECT max(business_date) FROM fact"))
        self.add(
            CheckResult(
                "freshness",
                PASS if latest == BASELINE.last_business_date else FAIL,
                f"latest business date {latest}",
                BASELINE.last_business_date,
                ["the extract ends mid-month; any month-over-month comparison must exclude it"],
            )
        )

    def _transform_stat(self, name: str) -> dict | None:
        if self.store is None:
            return None
        frame = self.store.query_df(
            "SELECT detail FROM transform_stat WHERE transform = "
            + self.store.placeholder
            + " ORDER BY seq DESC LIMIT 1",
            [name],
        )
        if frame.empty:
            return None
        import json

        return json.loads(frame.iloc[0]["detail"])


def run_checks(paths: Paths | None = None, store: Store | None = None) -> list[CheckResult]:
    paths = paths or default_paths()
    owned = store is None
    try:
        store = store or open_store(paths)
    except Exception:  # noqa: BLE001 - the ledger is optional for a read-only run
        store = None
    checker = Checker(paths, store)
    try:
        return checker.run()
    finally:
        checker.con.close()
        if owned and store is not None:
            store.close()


def render(results: list[CheckResult], header: str | None = None) -> str:
    width = max(len(r.name) for r in results) if results else 20
    lines: list[str] = []
    if header:
        lines.append(header)
        lines.append("")
    failed = [r for r in results if r.status == FAIL]
    for result in results:
        lines.append(f"  {result.status:<4}  {result.name:<{width}}  {result.headline}")
        for line in result.detail:
            lines.append(f"        {'':<{width}}  {line}")
    lines.append("")
    passed = len([r for r in results if r.status == PASS])
    skipped = len([r for r in results if r.status == SKIP])
    lines.append(
        f"  {passed} passed, {len(failed)} failed, {skipped} skipped"
        + ("" if not failed else f"  ->  {', '.join(r.name for r in failed)}")
    )
    return "\n".join(lines)
