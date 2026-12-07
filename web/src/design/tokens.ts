/**
 * Token names the app reads from CSS at runtime. Charts need actual colour values for
 * SVG attributes, and a chart that hard-codes a hex is a chart that breaks in the other
 * theme. So the CSS stays the single source of truth and this module is only a list of
 * names plus a resolver.
 */
export const CHART_TOKENS = [
  'series-1',
  'series-2',
  'series-3',
  'series-4',
  'series-5',
  'series-6',
  'chart-grid',
  'chart-axis',
  'chart-band',
  'chart-band-edge',
  'chart-ref',
  'ink',
  'ink-secondary',
  'ink-tertiary',
  'ink-quaternary',
  'rule',
  'rule-strong',
  'ground',
  'ground-sunken',
  'ground-raised',
  'accent',
  'focus',
  'good',
  'warn',
  'bad',
  'info',
  'idle',
  'heat-0',
  'heat-1',
  'heat-2',
  'heat-3',
  'heat-4',
  'heat-5',
  'heat-ink-0',
  'heat-ink-1',
  'heat-ink-2',
  'heat-ink-3',
  'heat-ink-4',
  'heat-ink-5',
  'heat-censored',
  'heat-censored-line',
] as const;

export type ChartToken = (typeof CHART_TOKENS)[number];
export type TokenMap = Record<ChartToken, string>;

export function readTokens(root: HTMLElement): TokenMap {
  const style = getComputedStyle(root);
  const out = {} as TokenMap;
  for (const name of CHART_TOKENS) {
    out[name] = style.getPropertyValue(`--s-${name}`).trim();
  }
  return out;
}

export const FALLBACK_TOKENS: TokenMap = Object.fromEntries(
  CHART_TOKENS.map((name) => [name, '#767f87']),
) as TokenMap;
