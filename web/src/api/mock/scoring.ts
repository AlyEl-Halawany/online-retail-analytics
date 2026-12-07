/**
 * Scoring, as the rebuild does it: fixed thresholds, not quintile ranks.
 *
 * The old build cut each dimension with `rank(method='first')`, which breaks ties by
 * row position. Re-scoring the same table in a different row order moved 11.4% of the
 * base, and two committed files disagreed on 872 of 5,878 customers. Fixed cuts are a
 * pure function of the facts, so the same facts always produce the same label. The
 * threshold table is printed on the segment screen so a user can check it.
 */

export interface Cut {
  score: number;
  label: string;
  /** Upper bound inclusive, or null for the top band. */
  max: number | null;
}

export const RECENCY_CUTS: Cut[] = [
  { score: 5, label: '0-30 days', max: 30 },
  { score: 4, label: '31-90 days', max: 90 },
  { score: 3, label: '91-180 days', max: 180 },
  { score: 2, label: '181-365 days', max: 365 },
  { score: 1, label: '366+ days', max: null },
];

export const FREQUENCY_CUTS: { score: number; label: string; min: number; max: number | null }[] = [
  { score: 1, label: '1 invoice', min: 1, max: 1 },
  { score: 2, label: '2 invoices', min: 2, max: 2 },
  { score: 3, label: '3-4 invoices', min: 3, max: 4 },
  { score: 4, label: '5-9 invoices', min: 5, max: 9 },
  { score: 5, label: '10+ invoices', min: 10, max: null },
];

export const MONETARY_CUTS: Cut[] = [
  { score: 5, label: 'GBP 4,000+', max: null },
  { score: 4, label: 'GBP 1,500-3,999', max: 3999 },
  { score: 3, label: 'GBP 600-1,499', max: 1499 },
  { score: 2, label: 'GBP 250-599', max: 599 },
  { score: 1, label: 'under GBP 250', max: 249 },
];

export function recencyScore(days: number): number {
  for (const cut of RECENCY_CUTS) {
    if (cut.max === null || days <= cut.max) return cut.score;
  }
  return 1;
}

export function frequencyScore(invoices: number): number {
  for (const cut of FREQUENCY_CUTS) {
    if (invoices >= cut.min && (cut.max === null || invoices <= cut.max)) return cut.score;
  }
  return 1;
}

export function monetaryScore(value: number): number {
  if (value >= 4000) return 5;
  if (value >= 1500) return 4;
  if (value >= 600) return 3;
  if (value >= 250) return 2;
  return 1;
}

export interface SegmentRule {
  id: string;
  name: string;
  /** Rendered verbatim on screen, so the label can be audited against the rule. */
  rule: string;
  ruleIndex: number | null;
  test: (s: { r: number; f: number; m: number }) => boolean;
}

/**
 * Ten ordered rules, first match wins, plus a catch-all. Rule 9 deliberately does not
 * cover "one invoice, high value, gone quiet" — that combination falls through to the
 * catch-all, which is the honest place for it and the bucket the old build hid.
 */
export const SEGMENT_RULES: SegmentRule[] = [
  { id: 'champions', name: 'Champions', rule: 'R = 5 and F >= 4 and M >= 4', ruleIndex: 1,
    test: (s) => s.r === 5 && s.f >= 4 && s.m >= 4 },
  { id: 'loyal', name: 'Loyal Customers', rule: 'R >= 4 and F >= 3 and M >= 3', ruleIndex: 2,
    test: (s) => s.r >= 4 && s.f >= 3 && s.m >= 3 },
  { id: 'potential-loyalists', name: 'Potential Loyalists', rule: 'R >= 4 and F >= 2 and M >= 2', ruleIndex: 3,
    test: (s) => s.r >= 4 && s.f >= 2 && s.m >= 2 },
  { id: 'new-customers', name: 'New Customers', rule: 'R >= 4 and F <= 1', ruleIndex: 4,
    test: (s) => s.r >= 4 && s.f <= 1 },
  { id: 'promising', name: 'Promising', rule: 'R >= 3 and F >= 2 and M <= 2', ruleIndex: 5,
    test: (s) => s.r >= 3 && s.f >= 2 && s.m <= 2 },
  { id: 'at-risk-high', name: 'At Risk - High Value', rule: 'R <= 2 and F >= 3 and M >= 3', ruleIndex: 6,
    test: (s) => s.r <= 2 && s.f >= 3 && s.m >= 3 },
  { id: 'at-risk-low', name: 'At Risk - Low Value', rule: 'R <= 2 and F >= 2 and M >= 2', ruleIndex: 7,
    test: (s) => s.r <= 2 && s.f >= 2 && s.m >= 2 },
  { id: 'lost', name: 'Lost', rule: 'R <= 1 and F <= 1', ruleIndex: 8,
    test: (s) => s.r <= 1 && s.f <= 1 },
  { id: 'hibernating', name: 'Hibernating', rule: 'R <= 3 and F <= 2 and M <= 2', ruleIndex: 9,
    test: (s) => s.r <= 3 && s.f <= 2 && s.m <= 2 },
  {
    id: 'needs-attention',
    name: 'Needs Attention',
    rule: 'Matches no ordered rule',
    ruleIndex: null,
    test: () => true,
  },
];

export function assignSegment(scores: { r: number; f: number; m: number }): SegmentRule {
  const found = SEGMENT_RULES.find((rule) => rule.test(scores));
  const fallback = SEGMENT_RULES[SEGMENT_RULES.length - 1];
  if (!found || !fallback) throw new Error('segment rules are empty');
  return found;
}

/** How the audit's old build labelled things, kept only for the corrections panel. */
export const PUBLISHED_SEGMENT_COUNT = 5;
