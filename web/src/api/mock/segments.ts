import type { ScoreBasis, Segment, SegmentsResponse } from '../contract';
import { CUSTOMERS, SEGMENTS, money, segmentLabel } from './dataset';

/**
 * The segment table, straight out of `segment_daily`.
 *
 * Everything here is what the read model reports at the scoring run's as-of date. The three
 * things the old fixture used to make up are gone rather than faked:
 *
 * - `value90` (an expected 90-day value band per segment) needs a lifetime-value model the
 *   warehouse does not have, so it is null and the screen says the model does not exist.
 * - `changeVsPrevRun` needs a previous run. There has been one, so it is null.
 * - `confidence` (catch-all, small-sample) is not a field the rules emit. What the rules do
 *   publish is a segment version and a rules hash, and that is what the screen shows instead.
 */

function requireMoney(value: string | null | undefined, what: string): number {
  const parsed = money(value);
  if (parsed === null) {
    // A missing revenue figure in the dump is a broken dump, not a zero. Fail loudly here
    // rather than render a segment worth nothing.
    throw new Error(`segment dump is missing ${what}`);
  }
  return parsed;
}

export function buildSegments(basis: ScoreBasis): SegmentsResponse {
  const totalRevenue = requireMoney(SEGMENTS.total_revenue_net, 'total_revenue_net');
  const totalCustomers = SEGMENTS.total_customers;

  const segments: Segment[] = SEGMENTS.segments.map((row) => {
    const revenue = requireMoney(row.revenue_net, `revenue_net for ${row.segment}`);
    const nonProduct = money(SEGMENTS.derived_from_facts.by_segment[row.segment]?.non_product_sales);
    return {
      id: row.segment,
      name: segmentLabel(row.segment),
      rule: null,
      ruleIndex: null,
      customers: row.customers,
      customerShare: totalCustomers === 0 ? 0 : row.customers / totalCustomers,
      revenue,
      revenueShare: money(row.revenue_share) ?? (totalRevenue === 0 ? 0 : revenue / totalRevenue),
      avgRecencyDays: null,
      avgFrequency: null,
      // Revenue per customer, which is what the column means. The service's own average
      // order value is a different number and is shown on the segment's own row.
      avgMonetary: row.customers === 0 ? null : revenue / row.customers,
      value90: null,
      changeVsPrevRun: null,
      confidence: null,
      nonProductRevenueShare:
        nonProduct === null || revenue === 0 ? null : nonProduct / revenue,
    };
  });

  return {
    basis,
    segments,
    totalCustomers,
    totalRevenue,
    unassigned: null,
  };
}

/** Non-merchandise sales across the book, as the dump derives them from the facts. */
export function nonProductTotals(): { revenue: number; accounts: number | null } {
  let revenue = 0;
  for (const row of SEGMENTS.segments) {
    const value = money(SEGMENTS.derived_from_facts.by_segment[row.segment]?.non_product_sales);
    if (value !== null) revenue += value;
  }
  // The dump does not carry the count of accounts that bought only non-merchandise.
  return { revenue, accounts: null };
}

export function expectedTotalRevenue(): number | null {
  return money(SEGMENTS.total_revenue_net);
}

/** The customers the read model holds, for the screens that need the row count only. */
export const BOOK_SIZE = CUSTOMERS.count;
