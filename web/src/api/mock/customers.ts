import type { CustomerFlag, IdentityStatus, TransactionLine } from '../contract';
import { CUSTOMERS, money, segmentLabel, type CustomerRecord } from './dataset';

/**
 * The customer book, one row per customer, out of the read model.
 *
 * The old version of this file generated 5,878 accounts from a hand-built plan: names from a
 * list, countries by weight, monetary values drawn from a band and then nudged so the segment
 * totals landed on the old analysis's figures. All of that is gone. These rows are the
 * warehouse's rows, and the fields the warehouse does not have are null rather than invented:
 *
 * - `pAlive` and `value90` need models that do not exist here.
 * - `trend` is the 90-day ratio, and it is null when a customer has no prior 90-day window.
 * - There is no name column. The business identifies customers by their key, so the display
 *   name is the key.
 * - There are no transaction lines in the dump (recent activity was left out of it for size),
 *   so a customer's activity list is empty and the screen says the service holds none.
 */
export interface FixtureCustomer {
  id: string;
  index: number;
  displayName: string;
  sourceKeys: string[];
  identityStatus: IdentityStatus;
  country: string;
  secondCountry: string | null;
  segmentId: string;
  segmentName: string;
  recencyDays: number;
  frequency: number;
  /** Net revenue: product sales with returns taken out. The book's headline measure. */
  monetary: number;
  /** Sales before returns, same scope as `monetary`. */
  monetarySales: number | null;
  monetaryGross: number | null;
  creditValue: number | null;
  creditLines: number;
  units: number;
  distinctProducts: number;
  avgOrderValue: number | null;
  returnRate: number | null;
  tenureDays: number | null;
  revenueLast90d: number | null;
  revenuePrior90d: number | null;
  trendRatio: number | null;
  r: number;
  f: number;
  m: number;
  rfmScore: number | null;
  percentile: number | null;
  /** No model publishes a survival probability, so this is null on every row today. */
  pAlive: number | null;
  /** No model publishes a 90-day value band, so this is null on every row today. */
  value90: { p10: number; p50: number; p90: number } | null;
  firstOrderAt: string;
  lastOrderAt: string;
  enteredAt: string;
  isCurrent: boolean;
  activeMonths: number[];
  cohortIndex: number;
  flags: CustomerFlag[];
  trend: 'rising' | 'flat' | 'falling' | null;
  seed: number;
}

function flagsFor(row: CustomerRecord): CustomerFlag[] {
  const flags: CustomerFlag[] = [];
  if (row.monetary_percentile >= 0.9) flags.push('high-value');
  if (row.frequency_orders === 1) flags.push('single-invoice');
  if (row.credit_lines > 0) flags.push('credit-matched');
  return flags;
}

function trendOf(ratio: number | null): 'rising' | 'flat' | 'falling' | null {
  if (ratio === null) return null;
  if (ratio > 1.05) return 'rising';
  if (ratio < 0.95) return 'falling';
  return 'flat';
}

function monthIndex(month: string): number {
  const [year = 0, index = 1] = month.split('-').map(Number);
  return year * 12 + (index - 1);
}

const WINDOW_START = CUSTOMERS.customers.reduce(
  (earliest, row) =>
    row.first_order_date && (!earliest || row.first_order_date < earliest)
      ? row.first_order_date
      : earliest,
  '',
);

export function buildCustomers(): FixtureCustomer[] {
  return CUSTOMERS.customers.map((row, index) => {
    const firstMonth = (row.first_order_date ?? '').slice(0, 7);
    return {
      id: row.customer_id,
      index,
      displayName: row.customer_id.replace(/^cid_/, ''),
      sourceKeys: [row.customer_id.replace(/^cid_/, '')],
      identityStatus: 'single',
      country: row.country,
      secondCountry: null,
      segmentId: row.segment,
      segmentName: segmentLabel(row.segment),
      recencyDays: row.recency_days,
      frequency: row.frequency_orders,
      monetary: money(row.monetary_net) ?? 0,
      monetarySales: money(row.monetary_sales),
      monetaryGross: money(row.monetary_gross),
      creditValue: money(row.credit_value),
      creditLines: row.credit_lines,
      units: row.units,
      distinctProducts: row.distinct_products,
      avgOrderValue: money(row.avg_order_value),
      returnRate: money(row.return_rate),
      tenureDays: row.tenure_days,
      revenueLast90d: money(row.revenue_last_90d),
      revenuePrior90d: money(row.revenue_prior_90d),
      trendRatio: money(row.trend_ratio),
      r: row.rfm_recency_score,
      f: row.rfm_frequency_score,
      m: row.rfm_monetary_score,
      rfmScore: money(row.rfm_score),
      percentile: row.monetary_percentile,
      pAlive: null,
      value90: null,
      firstOrderAt: row.first_order_date,
      lastOrderAt: row.last_order_date,
      enteredAt: row.entered_at,
      isCurrent: row.is_current,
      activeMonths: [],
      cohortIndex: monthIndex(firstMonth) - monthIndex(WINDOW_START.slice(0, 7)),
      flags: flagsFor(row),
      trend: trendOf(money(row.trend_ratio)),
      seed: hashString(row.customer_id),
    };
  });
}

export const TOTAL_CUSTOMERS = CUSTOMERS.count;

export function hashString(input: string): number {
  let hash = 2166136261;
  for (let i = 0; i < input.length; i += 1) {
    hash ^= input.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

/**
 * The dump carries no transaction lines: `customer_recent_activity` was left out of it for
 * size. Returning an empty list keeps the screen honest, which then says it holds no lines
 * for this account rather than drawing a plausible purchase history.
 */
export function buildTransactions(_customer: FixtureCustomer): TransactionLine[] {
  return [];
}

export function tenureDays(customer: FixtureCustomer): number {
  return customer.tenureDays ?? 0;
}

export { SEGMENT_LABEL as assignSegmentName } from './dataset';
