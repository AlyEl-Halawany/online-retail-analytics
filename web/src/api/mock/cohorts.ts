import type { Cohort, CohortCell, CohortsResponse, ScoreBasis } from '../contract';
import type { FixtureCustomer } from './customers';
import {
  MONTH_COUNT,
  MONTH_KEYS,
  MONTH_LABELS,
  PARTIAL_MONTH_DAYS,
  PARTIAL_MONTH_LENGTH,
  monthLabel,
} from './period';

const FULL_MONTH_DAYS = 30.4;

/**
 * The cohort matrix.
 *
 * Two things make it honest, and both are visible on screen rather than in a footnote:
 *
 * 1. The last anti-diagonal lands in the month that is still being loaded, so it is
 *    observed for PARTIAL_MONTH_DAYS of PARTIAL_MONTH_LENGTH days. The observed count
 *    is scaled to the days actually seen, and the cell is marked `censored`. Cells past
 *    it are not observable at all and carry no retention value.
 * 2. The headline is the pooled average (retained / at risk), not the mean of the
 *    column. The old build published an unweighted mean, where a cohort of 28 counted
 *    as much as a cohort of 955; both are returned so the difference is visible.
 */
export function buildCohorts(customers: FixtureCustomer[], basis: ScoreBasis): CohortsResponse {
  const byCohort = new Map<number, FixtureCustomer[]>();
  for (const customer of customers) {
    const list = byCohort.get(customer.cohortIndex) ?? [];
    list.push(customer);
    byCohort.set(customer.cohortIndex, list);
  }

  const cohorts: Cohort[] = [];
  for (let c = 0; c < MONTH_COUNT; c += 1) {
    const members = byCohort.get(c) ?? [];
    const cells: CohortCell[] = [];
    for (let p = 0; c + p < MONTH_COUNT; p += 1) {
      const target = c + p;
      const active = members.filter((m) => m.activeMonths.includes(target)).length;
      const censored = target === MONTH_COUNT - 1;
      const observedDays = censored ? PARTIAL_MONTH_DAYS : FULL_MONTH_DAYS;
      const periodDays = censored ? PARTIAL_MONTH_LENGTH : FULL_MONTH_DAYS;
      const observed = censored
        ? Math.round((active * PARTIAL_MONTH_DAYS) / PARTIAL_MONTH_LENGTH)
        : active;
      cells.push({
        period: p,
        retained: observed,
        retention: members.length === 0 ? 0 : observed / members.length,
        censored,
        observedDays: Math.round(observedDays),
        periodDays: Math.round(periodDays),
      });
    }
    cohorts.push({
      month: MONTH_KEYS[c] ?? '',
      label: MONTH_LABELS[c] ?? monthLabel(c),
      size: members.length,
      cells,
    });
  }

  const pooled: { period: number; retention: number; censored: boolean }[] = [];
  const unweighted: { period: number; retention: number }[] = [];
  for (let p = 0; p < MONTH_COUNT; p += 1) {
    let atRisk = 0;
    let retained = 0;
    const column: number[] = [];
    let censored = false;
    for (const cohort of cohorts) {
      const cell = cohort.cells[p];
      if (!cell) continue;
      atRisk += cohort.size;
      retained += cell.retained;
      column.push(cell.retention);
      if (cell.censored) censored = true;
    }
    if (atRisk === 0) continue;
    pooled.push({ period: p, retention: retained / atRisk, censored });
    unweighted.push({
      period: p,
      retention: column.length === 0 ? 0 : column.reduce((a, b) => a + b, 0) / column.length,
    });
  }

  const singleInvoice = customers.filter((c) => c.frequency === 1).length;

  return {
    basis,
    cohorts,
    pooled,
    unweighted,
    censoringNote: `The load for ${monthLabel(MONTH_COUNT - 1)} covers ${PARTIAL_MONTH_DAYS} of ${PARTIAL_MONTH_LENGTH} days. Every cell on that diagonal is counted over the days observed and is marked as partial; cells past it are not observable and are left blank rather than estimated.`,
    singleInvoiceShare: singleInvoice / customers.length,
  };
}
