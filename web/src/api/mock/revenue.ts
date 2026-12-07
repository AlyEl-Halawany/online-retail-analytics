import type { RevenuePoint, RevenueResponse, ScoreBasis } from '../contract';
import { REVENUE, money } from './dataset';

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

  return {
    basis,
    points,
    bandSource: null,
    backtest: null,
    retired: null,
    projection: null,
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
