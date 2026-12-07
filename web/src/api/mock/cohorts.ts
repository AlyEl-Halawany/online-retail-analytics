import type { Cohort, CohortCell, CohortsResponse, ScoreBasis } from '../contract';
import { COHORTS, CUSTOMERS, ratio } from './dataset';

/**
 * The retention triangle, cell by cell, out of `cip.queries.product.COHORT_SQL`.
 *
 * The counts are raw: a customer is retained in period p when they bought a product in the
 * p-th month after their first one. Nothing is scaled. The old fixture scaled the partial
 * month up to a full month before marking it censored, which quietly invented customers in
 * a month the extract only covers for nine days; the real cells carry the nine days' worth
 * of observation and the screen says so.
 *
 * A cell exists only where the month has been observed. Past the last diagonal there is no
 * row in the dump, so there is no cell: the triangle ends where the observation ends rather
 * than continuing as a row of zeroes.
 */

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

function label(month: string): string {
  const [year, index] = month.split('-');
  const name = MONTHS[Number(index) - 1] ?? '';
  return `${name} ${year}`;
}

export function buildCohorts(basis: ScoreBasis): CohortsResponse {
  const partial = COHORTS.partial_month;
  const cellsByCohort = new Map<string, CohortCell[]>();

  for (const cell of COHORTS.cells) {
    const list = cellsByCohort.get(cell.cohort_month) ?? [];
    const isPartial = cell.cohort_month === partial.month;
    const size = COHORTS.cohorts.find((c) => c.month === cell.cohort_month)?.size ?? 0;
    // The partial month is the one the load only covers for part of its days. A cell that
    // lands there is counted over the days observed, and says so.
    const target = monthAfter(cell.cohort_month, cell.period);
    const observed = target === partial.month;
    list.push({
      period: cell.period,
      retained: cell.customers,
      retention: size === 0 ? 0 : cell.customers / size,
      censored: observed,
      observedDays: observed ? partial.days_observed : daysInMonth(target),
      periodDays: observed ? partial.days_in_month : daysInMonth(target),
    });
    cellsByCohort.set(cell.cohort_month, list);
    void isPartial;
  }

  const cohorts: Cohort[] = COHORTS.cohorts.map((cohort) => ({
    month: cohort.month,
    label: label(cohort.month),
    size: cohort.size,
    cells: (cellsByCohort.get(cohort.month) ?? []).sort((a, b) => a.period - b.period),
  }));

  const pooled = COHORTS.pooled.map((row) => ({
    period: row.period,
    retention: ratio(row.retention) ?? (row.at_risk === 0 ? 0 : row.retained / row.at_risk),
    censored: monthAfter(COHORTS.cohorts[0]?.month ?? '', row.period) === partial.month,
  }));

  // The unweighted mean of each column, kept because the old build published it and the
  // difference between it and the pooled figure is the argument for pooling.
  const unweighted = pooled.map((row) => {
    const column = cohorts
      .map((cohort) => cohort.cells.find((cell) => cell.period === row.period))
      .filter((cell): cell is CohortCell => Boolean(cell))
      .map((cell) => cell.retention);
    return {
      period: row.period,
      retention: column.length === 0 ? 0 : column.reduce((a, b) => a + b, 0) / column.length,
    };
  });

  const singleInvoice = CUSTOMERS.customers.filter((c) => c.frequency_orders === 1).length;

  return {
    basis,
    cohorts,
    pooled,
    unweighted,
    censoringNote: `The load covers ${partial.month} for ${partial.days_observed} of ${partial.days_in_month} days. Cells that land in that month are counted over the days observed and marked as partial; there is no cell past the last observed month, because nothing has been observed there.`,
    singleInvoiceShare: CUSTOMERS.count === 0 ? null : singleInvoice / CUSTOMERS.count,
  };
}

function monthAfter(month: string, periods: number): string {
  const [year, index] = month.split('-').map(Number);
  if (!year || !index) return '';
  const zero = year * 12 + (index - 1) + periods;
  return `${Math.floor(zero / 12)}-${String((zero % 12) + 1).padStart(2, '0')}`;
}

function daysInMonth(month: string): number {
  const [year, index] = month.split('-').map(Number);
  if (!year || !index) return 30;
  return new Date(Date.UTC(year, index, 0)).getUTCDate();
}
