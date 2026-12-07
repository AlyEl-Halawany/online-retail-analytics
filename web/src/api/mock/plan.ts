/**
 * The segment plan: how many accounts each segment holds, roughly what each account is
 * worth, and the band the value is drawn from.
 *
 * `mean` is the average lifetime revenue per account in the segment. The band is the
 * range the generator is allowed to place an account in, and it is chosen so that the
 * band's score range maps to exactly one rule outcome: a "Promising" account can never
 * be given a value that would score M3 and stop being Promising. `revenue` is derived
 * from `count x mean`, except for Champions, which absorbs whatever is left so the
 * total lands on the extract's GBP 17,374,804 exactly.
 */
export interface SegmentPlan {
  id: string;
  count: number;
  mean: number;
  recency: [number, number];
  freq: [number, number];
  monetary: [number, number];
  /** Share of months in the account's tenure in which it places an order. */
  density: number;
  /** Skew of the value distribution: higher means more small accounts, fewer large. */
  skew: number;
  /** Longest tenure in months. Keeps a "New Customer" out of a two-year-old cohort. */
  tenureMax: number;
}

export const TOTAL_REVENUE = 17_374_804;

const BASE: SegmentPlan[] = [
  { id: 'champions', count: 1297, mean: 8578, recency: [2, 28], freq: [6, 40], monetary: [1800, 45_000], density: 0.55, skew: 5.4, tenureMax: 25 },
  { id: 'loyal', count: 982, mean: 2454, recency: [34, 88], freq: [3, 9], monetary: [620, 9000], density: 0.55, skew: 3.6, tenureMax: 25 },
  { id: 'potential-loyalists', count: 604, mean: 1291, recency: [4, 88], freq: [2, 2], monetary: [260, 1400], density: 0.55, skew: 0.11, tenureMax: 20 },
  { id: 'new-customers', count: 356, mean: 800, recency: [1, 88], freq: [1, 1], monetary: [60, 1400], density: 0, skew: 0.81, tenureMax: 0 },
  { id: 'promising', count: 291, mean: 577, recency: [95, 175], freq: [2, 4], monetary: [260, 599], density: 0.55, skew: 0.07, tenureMax: 18 },
  { id: 'at-risk-high', count: 388, mean: 4200, recency: [185, 400], freq: [6, 12], monetary: [1800, 26_000], density: 0.55, skew: 9.1, tenureMax: 24 },
  { id: 'at-risk-low', count: 741, mean: 566, recency: [185, 420], freq: [2, 4], monetary: [300, 599], density: 0.55, skew: 0.12, tenureMax: 20 },
  { id: 'lost', count: 523, mean: 239, recency: [380, 730], freq: [1, 1], monetary: [60, 240], density: 0, skew: 0.01, tenureMax: 20 },
  { id: 'hibernating', count: 612, mean: 555, recency: [190, 360], freq: [1, 1], monetary: [250, 599], density: 0, skew: 0.14, tenureMax: 16 },
  { id: 'needs-attention', count: 84, mean: 1100, recency: [200, 360], freq: [1, 1], monetary: [650, 5200], density: 0, skew: 9.1, tenureMax: 12 },
];

export function buildPlan(): (SegmentPlan & { revenue: number })[] {
  const withRevenue = BASE.map((p) => ({ ...p, revenue: Math.round(p.count * p.mean) }));
  const others = withRevenue.filter((p) => p.id !== 'champions').reduce((s, p) => s + p.revenue, 0);
  const champions = withRevenue.find((p) => p.id === 'champions');
  if (!champions) throw new Error('champions missing from plan');
  champions.revenue = TOTAL_REVENUE - others;
  champions.mean = champions.revenue / champions.count;
  return withRevenue;
}

export const SEGMENT_NAME: Record<string, string> = {
  champions: 'Champions',
  loyal: 'Loyal Customers',
  'potential-loyalists': 'Potential Loyalists',
  'new-customers': 'New Customers',
  promising: 'Promising',
  'at-risk-high': 'At Risk - High Value',
  'at-risk-low': 'At Risk - Low Value',
  lost: 'Lost',
  hibernating: 'Hibernating',
  'needs-attention': 'Needs Attention',
};
