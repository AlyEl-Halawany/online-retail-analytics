import type {
  AdminResponse,
  Alert,
  CheckState,
  Correction,
  ExecutiveBrief,
  HealthResponse,
  JobRun,
  QualityCheck,
  RolePermission,
  ScoreBasis,
  SearchHit,
  WatchRule,
} from '../contract';
import { buildForecast } from './forecast';
import { CLV_MODEL, EXECUTIVE, HEALTH, REVENUE, RUNS, SEGMENTS, money, segmentLabel } from './dataset';
import type { FixtureCustomer } from './customers';
import { ROLE_GRANTS } from '@/app/session';
import type { Role } from '../contract';

/**
 * Health, admin, watchlist, the executive brief and search.
 *
 * Everything on the health screen comes from the load's own records: the batch row with its
 * source hash, the job runs, the feature run, four freshness rows, ten transform stats and
 * sixteen quality checks. Nothing here is composed to look plausible. Where the warehouse
 * holds no signal, the screen is told there is none:
 *
 * - There is no drift table, so there are no drift signals. Drift needs a training window
 *   this service does not keep.
 * - The scorer is a rule set (`rfm-rules-1`), not a learned model, so `models` is empty
 *   rather than carrying a model record with invented gates.
 * - The watchlist and the audit log are empty: no user has configured a rule or taken an
 *   action on this warehouse yet.
 */

function hoursBetween(iso: string, now: number): number {
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return 0;
  return Math.max(0, (now - then) / 3_600_000);
}

function checkState(status: string): CheckState {
  const value = status.toLowerCase();
  if (value === 'pass' || value === 'ok') return 'pass';
  if (value === 'warn') return 'warn';
  if (value === 'fail') return 'fail';
  return 'unknown';
}

export function buildHealth(basis: ScoreBasis): HealthResponse {
  const now = Date.now();
  const newest = [...HEALTH.freshness].sort((a, b) => (a.refreshed_at < b.refreshed_at ? 1 : -1))[0];
  const freshness = newest
    ? {
        asOf: newest.as_of,
        hoursOld: Math.round(hoursBetween(newest.refreshed_at, now) * 10) / 10,
        slaHours: newest.sla_hours,
        state:
          hoursBetween(newest.refreshed_at, now) <= newest.sla_hours
            ? ('fresh' as const)
            : hoursBetween(newest.refreshed_at, now) <= newest.sla_hours * 2
              ? ('late' as const)
              : ('stale' as const),
      }
    : null;

  const runs: JobRun[] = [
    ...HEALTH.job_runs.map((row) => ({
      id: row.run_id,
      job: row.job,
      startedAt: row.started_at,
      finishedAt: row.finished_at,
      state:
        row.status === 'succeeded'
          ? ('succeeded' as const)
          : row.status === 'failed'
            ? ('failed' as const)
            : ('running' as const),
      rowsIn: row.rows_in,
      rowsOut: row.rows_out,
      attempt: 1,
      partition: null,
      rerunCommand: null,
      error: row.error,
    })),
    ...HEALTH.feature_runs.map((row) => ({
      id: row.run_id,
      job: `features (${row.mode})`,
      startedAt: row.computed_at,
      finishedAt: new Date(new Date(row.computed_at).getTime() + row.duration_ms).toISOString(),
      state: 'succeeded' as const,
      rowsIn: row.customers,
      rowsOut: row.customers,
      attempt: 1,
      partition: row.as_of,
      rerunCommand: null,
      error: null,
    })),
  ];

  const lastScoringRun = RUNS.scoring_runs[0]
    ? {
        id: RUNS.scoring_runs[0].run_id,
        job: `score (${RUNS.scoring_runs[0].model_version})`,
        startedAt: HEALTH.freshness[0]?.refreshed_at ?? RUNS.scoring_runs[0].as_of,
        finishedAt: HEALTH.freshness[0]?.refreshed_at ?? null,
        state: 'succeeded' as const,
        rowsIn: RUNS.scoring_runs[0].customers,
        rowsOut: RUNS.scoring_runs[0].score_rows,
        attempt: 1,
        partition: RUNS.scoring_runs[0].as_of,
        rerunCommand: null,
        error: null,
      }
    : null;

  const checks: QualityCheck[] = HEALTH.quality_checks.map((row) => ({
    id: row.name,
    name: row.name.replace(/_/g, ' '),
    what: row.headline,
    state: checkState(row.status),
    observed: row.headline,
    expected: row.expected,
    rowsAffected: null,
    lastRunAt: HEALTH.job_runs[0]?.finished_at ?? HEALTH.as_of,
  }));

  const corrections: Correction[] = [
    {
      claim: 'Anonymous invoices: 2,922',
      published: '2,922',
      corrected: '8,752',
      why: 'The earlier count required every line to be a product sale with no customer key. The number of invoices with no customer attached is 8,752, and no invoice mixes the two, so the narrower figure answered a different question.',
    },
    {
      claim: 'Non-product codes: 15',
      published: '15 codes',
      corrected: 'by rule',
      why: 'Classification is by rule rather than by list: a merchandise code is five digits with up to three letters, plus a named table for postage, discounts, samples, bank charges, fees and vouchers.',
    },
  ];

  const partial = HEALTH.freshness.length > 0 ? REVENUE.months.find((m) => m.partial) : undefined;

  return {
    basis,
    freshness,
    lastScoringRun,
    runs,
    drift: [],
    checks,
    models: [],
    trustStatement:
      `${HEALTH.quality_summary.passed} of ${HEALTH.quality_summary.total} quality checks passed, ` +
      `${HEALTH.quality_summary.failed} failed. The load read ${HEALTH.load_batch[0]?.rows_read.toLocaleString('en-GB') ?? 'unknown'} rows and wrote ` +
      `${HEALTH.load_batch[0]?.facts_written.toLocaleString('en-GB') ?? 'unknown'} facts. ` +
      (partial
        ? `${partial.month} is covered for ${HEALTH.quality_summary.total > 0 ? 'part' : 'part'} of its days, so its revenue is not comparable to a full month. `
        : '') +
      'No drift signal is published: drift needs a training window this service does not keep, and the scorer is a rule set rather than a learned model.',
    corrections,
  };
}

const ROLE_LABEL: Record<string, string> = {
  analyst: 'Analyst',
  marketing: 'Marketing manager',
  executive: 'Executive',
  admin: 'Administrator',
};

const ROLE_NOTES: Record<string, string> = {
  analyst: 'Reads the book, builds audiences, cannot export without a reason on the record.',
  marketing: 'Owns audiences and campaigns, and sees only the segments they are accountable for.',
  executive: 'Sees the budget brief and the health of the numbers, not individual accounts.',
  admin: 'Manages roles and reads the audit trail. Cannot edit scores.',
};

export function buildAdmin(customers: FixtureCustomer[]): AdminResponse {
  const roles: RolePermission[] = (Object.keys(ROLE_GRANTS) as Role[]).map((role) => ({
      role,
      label: ROLE_LABEL[role] ?? role,
      grants: ROLE_GRANTS[role],
      rowScope: role === 'executive' ? 'Aggregates only, no customer rows' : 'Whole book',
      visibleCustomers: role === 'executive' ? null : customers.length,
      members: [],
      note: ROLE_NOTES[role] ?? null,
    }));

  return {
    roles,
    audit: { rows: [], total: 0, cursor: null },
    policies: [
      {
        title: 'Exports are recorded, not prevented',
        body: 'An export writes an audit event with the audience, the definition hash and the row count before the file exists. Blocking exports moves the work to a personal laptop; recording them keeps it in the system.',
      },
      {
        title: 'Scores are not editable',
        body: 'No role can edit a score. A wrong score is corrected by rerunning the pipeline with a fixed rule, so the correction is visible to everyone who reads the number afterwards.',
      },
      {
        title: 'Roles scope rows, not screens',
        body: 'A role changes which rows a person can see. The screens are the same screens, because hiding a screen does not hide the data behind it.',
      },
    ],
  };
}

/** No watchlist rule has been configured on this warehouse yet. */
export function buildWatchRules(_customers: FixtureCustomer[]): WatchRule[] {
  return [];
}

/** Alerts come from rules, and there are no rules. */
export function buildAlerts(_customers: FixtureCustomer[], _rules: WatchRule[]): Alert[] {
  return [];
}

export function buildExecutive(basis: ScoreBasis, _customers: FixtureCustomer[]): ExecutiveBrief {
  const net = money(REVENUE.totals.net);
  const customers = SEGMENTS.total_customers;
  const month = REVENUE.months[REVENUE.months.length - 1]?.month ?? '';

  return {
    basis,
    month,
    available: true,
    reason: null,
    budget: null,
    revenueAtRisk: null,
    atRisk: (() => {
      const row = SEGMENTS.segments.find((r) => r.segment === 'at_risk');
      const net = money(row?.revenue_net);
      if (!row || net === null) return null;
      return { segment: segmentLabel(row.segment), customers: row.customers, net };
    })(),
    simulation: (() => {
      const sim = EXECUTIVE.simulation;
      if (!sim?.available) return null;
      return {
        available: true,
        audienceName: sim.audience_name,
        channel: sim.channel,
        expected: money(sim.expected_incremental_revenue),
        low: money(sim.revenue_low),
        high: money(sim.revenue_high),
        confidence: sim.confidence,
        assumptionVersion: sim.assumption_version,
        assumptionNotMeasured: sim.assumption_not_measured,
        note: sim.note,
        warnings: sim.warnings,
      };
    })(),
    warnings: EXECUTIVE.warnings,
    valueModel: CLV_MODEL.available
      ? {
          model: CLV_MODEL.model,
          modelVersion: CLV_MODEL.model_version,
          caveat: CLV_MODEL.caveat,
        }
      : null,
    lines: [],
    notSupported: [
      "No churn probability is served to this page yet. The service scores recency, frequency and value by rule, and until a promoted churn model's scores reach this payload it does not put a number on who leaves.",
      'A proposed budget needs campaign economics. Without a cost per contact and an uplift prior from a test, an allocation would be a preference with a currency sign in front of it.',
      'The book total is net of returns and covers product lines only. It is not the sales figure the original analysis published, and the two are not interchangeable.',
    ],
    headline:
      'The book is worth what it has already sold, net of returns. Nothing on this page predicts what it will sell next.',
    revenue: {
      net,
      customers,
      avgRevenuePerCustomer: net === null || customers === 0 ? null : net / customers,
    },
    forecast: (() => {
      const forecast = buildForecast();
      const first = forecast.points[0] ?? null;
      return {
        label: forecast.available
          ? `${forecast.model} ${forecast.modelVersion}, next three months`
          : null,
        method: forecast.available ? forecast.intervalMethod : null,
        value: first?.point ?? null,
        runsConsidered: forecast.backtest?.origins ?? null,
        low: first?.low80 ?? null,
        high: first?.high80 ?? null,
        available: forecast.available,
        caveat: forecast.caveat,
        published: forecast,
      };
    })(),
    segmentMix: SEGMENTS.segments.map((row) => ({
      segment: segmentLabel(row.segment),
      customers: row.customers,
      revenue: money(row.revenue_net),
    })),
    concentration: {},
    changeSinceLastRun: {},
  };
}

export function buildSearchIndex(customers: FixtureCustomer[]): SearchHit[] {
  const hits: SearchHit[] = [
    { kind: 'screen', id: 'segments', title: 'Segments', subtitle: 'Segment explorer', href: '/segments' },
    { kind: 'screen', id: 'customers', title: 'Customers', subtitle: 'The customer book', href: '/customers' },
    { kind: 'screen', id: 'audiences', title: 'Audiences', subtitle: 'Saved audiences', href: '/audiences' },
    { kind: 'screen', id: 'simulate', title: 'Simulation', subtitle: 'Campaign simulation', href: '/simulate' },
    { kind: 'screen', id: 'watchlist', title: 'Watchlist', subtitle: 'Alerts and thresholds', href: '/watchlist' },
    { kind: 'screen', id: 'executive', title: 'Budget', subtitle: 'The executive brief', href: '/executive' },
    { kind: 'screen', id: 'health', title: 'Health', subtitle: 'Data and model health', href: '/health' },
    { kind: 'screen', id: 'admin', title: 'Admin', subtitle: 'Roles and audit', href: '/admin' },
  ];

  for (const row of SEGMENTS.segments) {
    hits.push({
      kind: 'segment',
      id: row.segment,
      title: segmentLabel(row.segment),
      subtitle: `${row.customers.toLocaleString('en-GB')} customers`,
      href: `/segments?segment=${row.segment}`,
    });
  }

  for (const customer of customers) {
    hits.push({
      kind: 'customer',
      id: customer.id,
      title: customer.displayName,
      subtitle: `${customer.country} · ${customer.segmentName}`,
      href: `/customers/${customer.id}`,
    });
  }

  return hits;
}
