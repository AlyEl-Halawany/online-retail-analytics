import type { RevenuePoint, RevenueResponse, ScoreBasis } from '../contract';
import { REVENUE, money } from './dataset';
import { buildForecast } from './forecast';

/**
 * The monthly series, out of the facts.
 *
 * `net` is product revenue with returns already taken out, which is the book's headline
 * figure. `sales` is every sale line including non-merchandise, and it is a wider scope; the
 * screen shows net and says what it is.
 *
 * There is no forecast here, and that is a fact about the product rather than an omission:
 * the warehouse stores no model output, so there is no band, no scenario points and no
 * retired SARIMAX series to draw. A chart that wants a band has to say there is none.
 */
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

export function monthLabel(month: string): string {
  const [year, index] = month.split('-');
  return `${MONTHS[Number(index) - 1] ?? ''} ${String(year).slice(2)}`;
}

export function buildRevenue(basis: ScoreBasis): RevenueResponse {
  const forecast = buildForecast();
  const points: RevenuePoint[] = REVENUE.months.map((month) => ({
    month: month.month,
    label: monthLabel(month.month),
    actual: money(month.net),
    estimate: null,
    lower: null,
    upper: null,
    partial: month.partial,
    kind: 'actual' as const,
  }));

  // The projection is drawn past the last observed month. Its first horizon lands on the
  // partial December, so that month carries both its observed value and its projected band.
  // Nothing is scaled: the partial month stays partial and says so.
  if (forecast.available) {
    for (const p of forecast.points) {
      const existing = points.find((row) => row.month === p.targetMonth);
      if (existing) {
        existing.estimate = p.point;
        existing.lower = p.low80;
        existing.upper = p.high80;
      } else {
        points.push({
          month: p.targetMonth,
          label: monthLabel(p.targetMonth),
          actual: null,
          estimate: p.point,
          lower: p.low80,
          upper: p.high80,
          partial: false,
          kind: 'scenario' as const,
        });
      }
    }
  }

  const first = forecast.points[0] ?? null;
  const bandLabel = "80% empirical band, from the winner's own backtest errors";

  return {
    basis,
    points,
    bandSource: forecast.available ? forecast.intervalMethod : null,
    bandLabel: forecast.available ? bandLabel : null,
    backtest:
      forecast.available && forecast.backtest
        ? {
            method: forecast.backtest.method,
            mape: forecast.backtest.mape,
            months: forecast.trainingWindow.completeMonths,
          }
        : null,
    retired: null,
    projectionPoints: forecast.available
      ? forecast.points.map((p) => ({
          month: p.targetMonth,
          point: p.point,
          low: p.low80,
          high: p.high80,
        }))
      : null,
    projection: forecast.available
      ? {
          label: `${forecast.model} ${forecast.modelVersion}`,
          point: first?.point ?? null,
          low: first?.low80 ?? null,
          high: first?.high80 ?? null,
          method: forecast.intervalMethod,
          caveat: forecast.caveat,
        }
      : null,
  };
}

/** The month the load only partly covers, or null when the window ends on a full month. */
export const PARTIAL_MONTH: string | null =
  REVENUE.months.find((month) => month.partial)?.month ?? null;

/** The whole-window figures, for the screens that quote a total rather than a series. */
export const REVENUE_TOTALS = {
  sales: money(REVENUE.totals.sales),
  productSales: money(REVENUE.totals.product_sales),
  returns: money(REVENUE.totals.returns_product),
  net: money(REVENUE.totals.net),
};
