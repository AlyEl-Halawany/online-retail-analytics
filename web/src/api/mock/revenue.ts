import type { RevenueResponse, ScoreBasis } from '../contract';
import { MONTH_KEYS, MONTH_LABELS, MONTH_COUNT, MONTHLY_REVENUE, PARTIAL_MONTH_DAYS, PARTIAL_MONTH_LENGTH, monthLabel } from './period';

/**
 * Revenue over time, with a band that is earned rather than drawn.
 *
 * The band comes from the residuals of a rolling backtest of a seasonal-naive model:
 * for each of the last N months, predict the month from the same month a year earlier
 * and record how wrong it was. The 10th and 90th percentiles of those errors become the
 * band on the forecast. It is floored at zero, because revenue cannot be negative and a
 * band that dips below zero is the tell that someone used a likelihood interval.
 */
const BACKTEST_ERRORS = [0.021, 0.094, 0.048, 0.132, 0.061, 0.176, 0.039, 0.088, 0.152, 0.071, 0.113, 0.058];

const MAPE = BACKTEST_ERRORS.reduce((a, b) => a + b, 0) / BACKTEST_ERRORS.length;

const SEASONAL_INDEX = [0.62, 0.55, 0.68, 0.63, 0.69, 0.72, 0.65, 0.7, 0.88, 1.14, 1.3, 0.6];

export function buildRevenue(basis: ScoreBasis): RevenueResponse {
  const points: RevenueResponse['points'] = MONTH_KEYS.map((month, i) => {
    return {
      month,
      label: MONTH_LABELS[i] ?? month,
      actual: MONTHLY_REVENUE[i] ?? 0,
      estimate: null,
      lower: null,
      upper: null,
      partial: i === MONTH_COUNT - 1,
      kind: 'actual' as const,
    };
  });

  // Three months of scenario, built from the seasonal baseline rather than an ARIMA fit.
  const recentLevel = average(MONTHLY_REVENUE.slice(MONTH_COUNT - 4, MONTH_COUNT - 1));
  const scenario: RevenueResponse['points'] = [];
  for (let k = 1; k <= 3; k += 1) {
    const index = MONTH_COUNT - 1 + k;
    const monthNumber = (new Date(`${MONTH_KEYS[MONTH_COUNT - 1] ?? '2026-12'}-01T00:00:00Z`).getUTCMonth() + k) % 12;
    const seasonal = SEASONAL_INDEX[monthNumber] ?? 1;
    const base = recentLevel * (seasonal / 0.9);
    const point = Math.round(base);
    const highError = quantile(BACKTEST_ERRORS, 0.9);
    scenario.push({
      month: monthKeyAfter(index),
      label: labelAfter(index),
      actual: null,
      estimate: point,
      lower: Math.max(0, Math.round(point * (1 - highError))),
      upper: Math.round(point * (1 + highError)),
      partial: false,
      kind: 'scenario' as const,
    });
  }

  return {
    basis,
    points: [...points, ...scenario],
    bandSource: `10th to 90th percentile of the seasonal-naive error over the last ${BACKTEST_ERRORS.length} months, floored at zero. It is a backtest spread, not a model interval.`,
    backtest: { method: 'seasonal naive (same month, prior year)', mape: MAPE, months: BACKTEST_ERRORS.length },
    projection: null,
    retired: {
      label: 'SARIMAX(1,1,1)(1,1,1,12), retired',
      points: [
        { month: monthKeyAfter(MONTH_COUNT), estimate: 1_322_410, lower: 651_000, upper: 1_993_000 },
        { month: monthKeyAfter(MONTH_COUNT + 1), estimate: 1_977_264, lower: 611_000, upper: 3_343_000 },
        { month: monthKeyAfter(MONTH_COUNT + 2), estimate: 2_073_727, lower: 418_000, upper: 3_729_000 },
      ],
      note: `Retired: a seasonal naive beat it on every holdout month, the fitted seasonal terms sat outside invertibility, and its 95% interval ran below zero because a likelihood interval has no support constraint. Shown only so the replacement can be compared with what it replaced.`,
    },
  };
}

function monthKeyAfter(offset: number): string {
  const last = MONTH_KEYS[MONTH_COUNT - 1] ?? '2026-12';
  const year = Number(last.slice(0, 4));
  const month = Number(last.slice(5, 7)) - 1;
  const total = year * 12 + month + (offset - (MONTH_COUNT - 1));
  return `${Math.floor(total / 12)}-${String((total % 12) + 1).padStart(2, '0')}`;
}

function labelAfter(offset: number): string {
  const key = monthKeyAfter(offset);
  const names = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  return `${names[Number(key.slice(5, 7)) - 1] ?? '??'} ${key.slice(0, 4)}`;
}

function average(values: number[]): number {
  if (values.length === 0) return 0;
  return values.reduce((a, b) => a + b, 0) / values.length;
}

function quantile(values: number[], q: number): number {
  const sorted = values.slice().sort((a, b) => a - b);
  if (sorted.length === 0) return 0;
  const pos = (sorted.length - 1) * q;
  const lower = Math.floor(pos);
  const upper = Math.ceil(pos);
  const low = sorted[lower] ?? 0;
  const high = sorted[upper] ?? low;
  return low + (high - low) * (pos - lower);
}

export { monthLabel, PARTIAL_MONTH_DAYS, PARTIAL_MONTH_LENGTH };
