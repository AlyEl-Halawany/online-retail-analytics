import type { ScoreBasis, Segment, SegmentsResponse } from '../contract';
import type { FixtureCustomer } from './customers';
import { TOTAL_REVENUE } from './plan';
import { SEGMENT_RULES } from './scoring';

/** Change in headcount against the previous scoring run. Small, real-looking movement. */
const DELTA: Record<string, number> = {
  champions: 54,
  loyal: -31,
  'potential-loyalists': 18,
  'new-customers': 96,
  promising: -12,
  'at-risk-high': 23,
  'at-risk-low': -47,
  lost: 41,
  hibernating: -62,
  'needs-attention': 3,
};

/**
 * Non-product revenue (postage, carriage, adjustments) that the old loader counted as
 * product spend. 892 accounts carry it and it is 1.76% of the total. It is allocated
 * here so a segment can show how much of its revenue is not product, rather than
 * folding it in silently.
 */
const NON_PRODUCT_TOTAL = 305_490;
const NON_PRODUCT_ACCOUNTS = 892;

export function buildSegments(customers: FixtureCustomer[], basis: ScoreBasis): SegmentsResponse {
  const totalRevenue = customers.reduce((sum, c) => sum + c.monetary, 0);
  const segments: Segment[] = [];

  for (const rule of SEGMENT_RULES) {
    const members = customers.filter((c) => c.segmentId === rule.id);
    if (members.length === 0) continue;
    const revenue = members.reduce((sum, c) => sum + c.monetary, 0);
    const value90 = members.reduce(
      (acc, c) => ({
        p10: acc.p10 + c.value90.p10,
        p50: acc.p50 + c.value90.p50,
        p90: acc.p90 + c.value90.p90,
      }),
      { p10: 0, p50: 0, p90: 0 },
    );
    const share = revenue / totalRevenue;
    segments.push({
      id: rule.id,
      name: rule.name,
      rule: rule.rule,
      ruleIndex: rule.ruleIndex,
      customers: members.length,
      customerShare: members.length / customers.length,
      revenue: Math.round(revenue),
      revenueShare: share,
      avgRecencyDays: Math.round(members.reduce((s, c) => s + c.recencyDays, 0) / members.length),
      avgFrequency: round2(members.reduce((s, c) => s + c.frequency, 0) / members.length),
      avgMonetary: Math.round(revenue / members.length),
      value90: {
        p10: Math.round(value90.p10),
        p50: Math.round(value90.p50),
        p90: Math.round(value90.p90),
      },
      changeVsPrevRun: DELTA[rule.id] ?? 0,
      confidence:
        rule.ruleIndex === null ? 'catch-all' : members.length < 120 ? 'small-sample' : 'ok',
      nonProductRevenueShare:
        revenue === 0 ? 0 : (NON_PRODUCT_TOTAL * share) / revenue,
    });
  }

  return {
    basis,
    segments,
    totalCustomers: customers.length,
    totalRevenue: Math.round(totalRevenue),
    unassigned: customers.filter((c) => c.segmentId === 'needs-attention').length,
  };
}

export function nonProductTotals(): { revenue: number; accounts: number } {
  return { revenue: NON_PRODUCT_TOTAL, accounts: NON_PRODUCT_ACCOUNTS };
}

export function expectedTotalRevenue(): number {
  return TOTAL_REVENUE;
}

function round2(n: number): number {
  return Math.round(n * 100) / 100;
}
