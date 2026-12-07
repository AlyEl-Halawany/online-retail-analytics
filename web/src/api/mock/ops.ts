import type {
  AdminResponse,
  Alert,
  AuditEvent,
  BudgetLine,
  ExecutiveBrief,
  HealthResponse,
  JobRun,
  RolePermission,
  ScoreBasis,
  SearchHit,
  WatchRule,
} from '../contract';
import type { FixtureCustomer } from './customers';
import { MONTH_KEYS, MONTH_COUNT, REF_DATE, addDays, monthLabel } from './period';
import { buildSegments } from './segments';

const RUN_TODAY = `${REF_DATE}T04:10:00Z`;

export function buildHealth(basis: ScoreBasis, customers: FixtureCustomer[]): HealthResponse {
  const runs: JobRun[] = [
    {
      id: 'run_98412',
      job: 'score.daily',
      startedAt: RUN_TODAY,
      finishedAt: `${REF_DATE}T04:12:38Z`,
      state: 'succeeded',
      rowsIn: 779_425,
      rowsOut: 5_878,
      attempt: 1,
      partition: null,
      rerunCommand: 'python -m pipeline.score --as-of 2026-12-07',
      error: null,
    },
    {
      id: 'run_98411',
      job: 'features.incremental',
      startedAt: `${REF_DATE}T03:58:00Z`,
      finishedAt: `${REF_DATE}T04:09:41Z`,
      state: 'succeeded',
      rowsIn: 1_812,
      rowsOut: 1_812,
      attempt: 1,
      partition: 'business_date=2026-12-06',
      rerunCommand: 'python -m pipeline.features --partition business_date=2026-12-06',
      error: null,
    },
    {
      id: 'run_98410',
      job: 'export.manifest',
      startedAt: `${REF_DATE}T04:14:00Z`,
      finishedAt: null,
      state: 'running',
      rowsIn: 812,
      rowsOut: 0,
      attempt: 1,
      partition: 'audience=aud_01',
      rerunCommand: 'python -m pipeline.export --audience aud_01',
      error: null,
    },
    {
      id: 'run_98409',
      job: 'load.online-retail-ii',
      startedAt: `${REF_DATE}T03:41:00Z`,
      finishedAt: `${REF_DATE}T03:41:52Z`,
      state: 'succeeded',
      rowsIn: 4_918,
      rowsOut: 4_918,
      attempt: 1,
      partition: 'business_date=2026-12-06',
      rerunCommand: 'python -m pipeline.load --partition business_date=2026-12-06',
      error: null,
    },
    {
      id: 'run_98408',
      job: 'cohort.rebuild',
      startedAt: `${REF_DATE}T03:52:00Z`,
      finishedAt: `${REF_DATE}T03:52:19Z`,
      state: 'succeeded',
      rowsIn: 779_425,
      rowsOut: 625,
      attempt: 1,
      partition: null,
      rerunCommand: 'python -m pipeline.cohort --full',
      error: null,
    },
    {
      id: 'run_98407',
      job: 'quality.checks',
      startedAt: `${REF_DATE}T03:53:00Z`,
      finishedAt: `${REF_DATE}T03:53:44Z`,
      state: 'succeeded',
      rowsIn: 8,
      rowsOut: 8,
      attempt: 1,
      partition: null,
      rerunCommand: 'python -m pipeline.quality',
      error: null,
    },
    {
      id: 'run_98406',
      job: 'features.full-rebuild',
      startedAt: `${addDays(REF_DATE, -1)}T02:00:00Z`,
      finishedAt: `${addDays(REF_DATE, -1)}T02:11:20Z`,
      state: 'failed',
      rowsIn: 779_425,
      rowsOut: 0,
      attempt: 2,
      partition: 'business_date=2026-11-18',
      rerunCommand: 'python -m pipeline.features --partition business_date=2026-11-18 --force',
      error: 'incremental equality check failed: 3 customers differ on monetary_total',
    },
    {
      id: 'run_98405',
      job: 'reconcile.export',
      startedAt: `${addDays(REF_DATE, -1)}T06:00:00Z`,
      finishedAt: `${addDays(REF_DATE, -1)}T06:00:09Z`,
      state: 'skipped',
      rowsIn: 0,
      rowsOut: 0,
      attempt: 1,
      partition: null,
      rerunCommand: null,
      error: 'upstream export.manifest did not produce a manifest',
    },
  ];

  return {
    basis,
    freshness: { asOf: REF_DATE, hoursOld: 3.6, slaHours: 26, state: 'fresh' },
    lastScoringRun: runs[0] as JobRun,
    runs,
    drift: [
      {
        feature: 'p_alive distribution',
        kind: 'leading',
        psi: 0.21,
        threshold: 0.2,
        state: 'warn',
        detail: 'The share of the base above 0.5 alive fell 4.1 points in two weeks. Accounts are ageing faster than the training window.',
        asOf: REF_DATE,
      },
      {
        feature: 'predicted value90',
        kind: 'leading',
        psi: 0.18,
        threshold: 0.2,
        state: 'pass',
        detail: 'Mean prediction down 6.2% against the training window, inside tolerance.',
        asOf: REF_DATE,
      },
      {
        feature: 'monetary_90d',
        kind: 'leading',
        psi: 0.14,
        threshold: 0.2,
        state: 'pass',
        detail: 'Stable. The top decile moved 1.1 points.',
        asOf: REF_DATE,
      },
      {
        feature: 'recency_30d',
        kind: 'leading',
        psi: 0.09,
        threshold: 0.2,
        state: 'pass',
        detail: 'Stable.',
        asOf: REF_DATE,
      },
      {
        feature: 'frequency_180d',
        kind: 'leading',
        psi: 0.03,
        threshold: 0.2,
        state: 'pass',
        detail: 'Stable.',
        asOf: REF_DATE,
      },
      {
        feature: 'realised vs predicted, cohort 2026-09',
        kind: 'lagging',
        psi: 0.07,
        threshold: 0.15,
        state: 'pass',
        detail: 'Predicted GBP 412,900 against GBP 398,240 realised, 3.6% high on 61 accounts that became observable this month.',
        asOf: REF_DATE,
      },
      {
        feature: 'realised vs predicted, cohort 2026-06',
        kind: 'lagging',
        psi: 0.19,
        threshold: 0.15,
        state: 'fail',
        detail: 'Predicted GBP 604,120 against GBP 511,880 realised, 18% high. The model is optimistic for accounts that were 90 days old in June.',
        asOf: REF_DATE,
      },
    ],
    checks: [
      {
        id: 'dq_01',
        name: 'Customer key present',
        what: 'Every fact row has a resolvable customer key, or lands in the unattributed bucket.',
        state: 'pass',
        observed: '243,007 unattributed (22.8%)',
        expected: 'held as its own bucket, never allocated',
        rowsAffected: 243_007,
        lastRunAt: `${REF_DATE}T03:53:44Z`,
      },
      {
        id: 'dq_02',
        name: 'Invoice line uniqueness',
        what: 'No two fact rows share a source line identity.',
        state: 'pass',
        observed: '0 duplicates',
        expected: '0',
        rowsAffected: 0,
        lastRunAt: `${REF_DATE}T03:53:44Z`,
      },
      {
        id: 'dq_03',
        name: 'Non-product lines flagged',
        what: 'Postage and carriage are marked non-product, not folded into product revenue.',
        state: 'warn',
        observed: '2,843 lines, GBP 305,490 (1.76%)',
        expected: 'flagged, reported separately',
        rowsAffected: 2_843,
        lastRunAt: `${REF_DATE}T03:53:44Z`,
      },
      {
        id: 'dq_04',
        name: 'Credits matched to invoices',
        what: 'Each credit carries the invoice it reverses, or a null with a confidence.',
        state: 'warn',
        observed: '71% matched above 0.8 confidence',
        expected: 'above 90%',
        rowsAffected: 5_412,
        lastRunAt: `${REF_DATE}T03:53:44Z`,
      },
      {
        id: 'dq_05',
        name: 'One invoice, one date',
        what: 'An invoice carries a single InvoiceDate.',
        state: 'fail',
        observed: '64 invoices carry more than one date',
        expected: '0',
        rowsAffected: 64,
        lastRunAt: `${REF_DATE}T03:53:44Z`,
      },
      {
        id: 'dq_06',
        name: 'One customer, one country',
        what: 'A source key appears under a single country.',
        state: 'warn',
        observed: '13 customers under two countries',
        expected: 'flagged, not resolved',
        rowsAffected: 13,
        lastRunAt: `${REF_DATE}T03:53:44Z`,
      },
      {
        id: 'dq_07',
        name: 'Product name stability',
        what: 'A stock code maps to one canonical description with effective dates.',
        state: 'warn',
        observed: '5,283 descriptions across 4,631 codes',
        expected: 'canonical name per code',
        rowsAffected: 652,
        lastRunAt: `${REF_DATE}T03:53:44Z`,
      },
      {
        id: 'dq_08',
        name: 'Incremental equals full rebuild',
        what: 'A 1% sample of the incremental path matches a full recompute.',
        state: 'fail',
        observed: '3 customers differ on monetary_total',
        expected: '0 differences',
        rowsAffected: 3,
        lastRunAt: `${addDays(REF_DATE, -1)}T02:11:20Z`,
      },
    ],
    models: [
      {
        version: 'bgnbd-gg-2.3.0',
        family: 'BG/NBD + Gamma-Gamma',
        trainedOn: { from: '2024-12-01', to: '2026-11-30' },
        gates: [
          { name: 'Beats incumbent on rolling 3-fold backtest', state: 'pass', value: '-8.4% MAE', target: 'negative' },
          { name: 'Beats seasonal-naive baseline', state: 'pass', value: '-11.2% MAE', target: 'negative' },
          { name: 'Predicted total within 10% of realised', state: 'pass', value: '+3.6%', target: 'within 10%' },
          { name: 'No feature carries a date after as_of', state: 'pass', value: '0 violations', target: '0' },
          { name: 'Artifact reproduces reported metrics', state: 'pass', value: 'exact', target: 'exact' },
        ],
        promotedAt: '2026-11-02T09:00:00Z',
        status: 'champion',
        lagging: { cohort: '2026-09', realised: 398_240, predicted: 412_900, state: 'pass' },
      },
      {
        version: 'regression-90d-1.9.2',
        family: 'Gradient boosted regression, 90-day spend',
        trainedOn: { from: '2025-03-01', to: '2026-09-30' },
        gates: [
          { name: 'Beats incumbent on rolling 3-fold backtest', state: 'fail', value: '+2.1% MAE', target: 'negative' },
          { name: 'Beats trailing-90-day-spend baseline', state: 'fail', value: '+0.8% MAE', target: 'negative' },
          { name: 'Predicted total within 10% of realised', state: 'pass', value: '+7.4%', target: 'within 10%' },
          { name: 'No feature carries a date after as_of', state: 'pass', value: '0 violations', target: '0' },
          { name: 'Artifact reproduces reported metrics', state: 'pass', value: 'exact', target: 'exact' },
        ],
        promotedAt: null,
        status: 'blocked',
        lagging: null,
      },
      {
        version: 'sarimax-1.1.1-1.1.1-12',
        family: 'SARIMAX seasonal',
        trainedOn: { from: '2024-12-01', to: '2026-09-30' },
        gates: [
          { name: 'Beats seasonal-naive baseline', state: 'fail', value: '+132% MAPE', target: 'negative' },
          { name: 'Fitted terms inside invertibility', state: 'fail', value: 'outside', target: 'inside' },
          { name: 'Interval support respects zero', state: 'fail', value: 'below zero', target: 'never' },
        ],
        promotedAt: null,
        status: 'retired',
        lagging: null,
      },
    ],
    trustStatement:
      'Scores are as of 07 Dec 2026 from bgnbd-gg-2.3.0. Two quality checks are failing and one drift signal is over threshold; neither blocks the current scores, and both are listed above rather than averaged away. The 2026-06 cohort is 18% over-predicted, which is why every value on this platform is shown as a range.',
    corrections: [
      {
        claim: 'Customers who never make a second purchase',
        published: '78.8%',
        corrected: `${(customers.filter((c) => c.frequency === 1).length / customers.length * 100).toFixed(1)}%`,
        why: 'The published figure was 100 minus month-one retention, which counts a customer who returns in month three as a non-returner.',
      },
      {
        claim: 'Revenue at risk',
        published: 'GBP 4,500,000',
        corrected: 'GBP 2,049,006',
        why: 'The published figure was ten times the At Risk segments it was sized from, and one of those segments was labelled in neither committed file.',
      },
      {
        claim: 'Customers whose segment label moves between runs',
        published: 'not reported',
        corrected: '872 of 5,878 (14.8%)',
        why: 'Scoring cut on rank(method="first"), which breaks ties by row position. Fixed thresholds make the label a function of the facts.',
      },
      {
        claim: 'Champion revenue, annualised',
        published: 'GBP 1,200,000',
        corrected: 'GBP 593,000',
        why: 'GBP 11.9M of two-year revenue was divided as if it were a 10% annual loss rather than a two-year total.',
      },
    ],
  };
}

/* -------------------------------------------------------------------- admin -- */

export function buildAdmin(customers: FixtureCustomer[]): AdminResponse {
  const roles: RolePermission[] = [
    {
      role: 'analyst',
      label: 'Analyst',
      grants: [
        'segment:read',
        'customer:read',
        'customer:read-pii',
        'cohort:read',
        'health:read',
        'audience:create',
        'audience:edit',
        'export:request',
      ],
      rowScope: 'Every customer, including unattributed demand.',
      visibleCustomers: customers.length,
      note: 'Every customer, every segment; may commission analytical jobs.',
      members: [
        { id: 'usr_01', name: 'Dana Whitfield', lastActiveAt: `${REF_DATE}T03:52:00Z` },
        { id: 'usr_02', name: 'Tomas Ferreira', lastActiveAt: `${addDays(REF_DATE, -1)}T17:21:00Z` },
        { id: 'usr_03', name: 'Aiko Tanaka', lastActiveAt: `${addDays(REF_DATE, -2)}T11:04:00Z` },
      ],
    },
    {
      role: 'marketing',
      label: 'Marketing Manager',
      grants: [
        'segment:read',
        'customer:read',
        'audience:create',
        'audience:edit',
        'audience:pin',
        'campaign:simulate',
        'export:request',
        'watchlist:read',
        'watchlist:edit',
      ],
      rowScope: 'Every customer with a resolvable key. Unattributed demand is out of scope.',
      visibleCustomers: customers.length,
      note: 'Every customer; may export and write audiences.',
      members: [
        { id: 'usr_04', name: 'Priya Raman', lastActiveAt: `${REF_DATE}T04:31:00Z` },
        { id: 'usr_05', name: 'Marcus Bell', lastActiveAt: `${REF_DATE}T02:12:00Z` },
      ],
    },
    {
      role: 'executive',
      label: 'Executive',
      grants: ['budget:read', 'segment:read', 'customer:read', 'health:read'],
      rowScope: 'Segment aggregates and the customers named in a watchlist alert. No export.',
      visibleCustomers: 0,
      note: 'Aggregates only: segment sizes, revenue, cohorts, freshness.',
      members: [{ id: 'usr_06', name: 'Helen Okonkwo', lastActiveAt: `${addDays(REF_DATE, -1)}T08:40:00Z` }],
    },
    {
      role: 'admin',
      label: 'Admin',
      grants: [
        'role:read',
        'role:change',
        'audit:read',
        'export:read',
        'segment:read',
        'customer:read',
        'customer:read-pii',
        'health:read',
      ],
      rowScope: 'Every customer, plus the audit trail of everyone who touched one.',
      visibleCustomers: customers.length,
      note: 'Every customer, every segment; may commission analytical jobs.',
      members: [{ id: 'usr_07', name: 'Ivan Petrov', lastActiveAt: `${REF_DATE}T04:02:00Z` }],
    },
  ];

  const audit = buildAudit(customers);
  return {
    roles,
    audit,
    policies: [
      {
        title: 'Exports are attributable and reproducible',
        body: 'Every export carries the user who requested it, the audience it came from, and the hash of that audience definition. A row that cannot be traced to a definition is not an export.',
      },
      {
        title: 'Suppression happens before the file leaves',
        body: 'Do-not-contact and low-value suppression are applied inside the platform. The destination tool is never trusted to apply them.',
      },
      {
        title: 'Identity is never merged without a key',
        body: 'Thirteen accounts appear under two countries. They are flagged, not merged. A merge on country and postcode would invent a customer who never existed.',
      },
      {
        title: 'Single tenant, row-level scope',
        body: 'One retailer, four roles, no tenant column. If this became a product for several retailers, isolation tests become the acceptance criteria before anything else ships.',
      },
    ],
  };
}

function buildAudit(customers: FixtureCustomer[]): AdminResponse['audit'] {
  const actions: AuditEvent['action'][] = ['view', 'export', 'edit-audience', 'ack-alert', 'simulate', 'view'];
  const actors = [
    { name: 'Priya Raman', role: 'marketing' as const },
    { name: 'Dana Whitfield', role: 'analyst' as const },
    { name: 'Marcus Bell', role: 'marketing' as const },
    { name: 'Ivan Petrov', role: 'admin' as const },
    { name: 'Helen Okonkwo', role: 'executive' as const },
  ];
  const rows: AuditEvent[] = [];
  for (let i = 0; i < 48; i += 1) {
    const actor = actors[i % actors.length] ?? actors[0];
    if (!actor) continue;
    const action = actions[i % actions.length] ?? 'view';
    const customer = customers[(i * 977) % customers.length];
    const highValue = (customer?.value90.p50 ?? 0) > 3000;
    rows.push({
      id: `aud_${String(9000 + i)}`,
      at: `${addDays(REF_DATE, -Math.floor(i / 6))}T${String(6 + (i % 12)).padStart(2, '0')}:${String((i * 7) % 60).padStart(2, '0')}:00Z`,
      actor: actor.name,
      actorRole: actor.role,
      action,
      target:
        action === 'export'
          ? 'audience export'
          : action === 'edit-audience'
            ? 'audience definition'
            : action === 'ack-alert'
              ? 'watchlist alert'
              : action === 'simulate'
                ? 'campaign scenario'
                : customer
                  ? `${customer.displayName} · ${customer.sourceKeys[0] ?? ''}`
                  : 'customer',
      audienceId: action === 'export' ? ['aud_01', 'aud_04', 'aud_06'][i % 3] ?? null : null,
      definitionHash: action === 'export' ? ['d4f1a9c2', '7ab31f08', '1c8e5b40'][i % 3] ?? null : null,
      rows: action === 'export' ? [812, 61, 128][i % 3] ?? 0 : null,
      maxValue90: highValue ? Math.round(customer?.value90.p90 ?? 0) : null,
      ip: `10.24.${(i % 6) + 1}.${(i * 13) % 250}`,
    });
  }
  return { rows: rows.slice(0, 24), total: rows.length, cursor: '2' };
}

/* ---------------------------------------------------------------- watchlist -- */

export function buildWatchRules(customers: FixtureCustomer[]): WatchRule[] {
  const rules: Omit<WatchRule, 'matched'>[] = [
    {
      id: 'wl_01',
      name: 'High value gone quiet',
      reason: 'Champions who stopped ordering while their value band was still high.',
      segmentId: null,
      conditions: [
        { field: 'recencyDays', op: 'gte', value: 60 },
        { field: 'pAlive', op: 'lte', value: 0.55 },
      ],
      minValue90: 2500,
      channel: 'slack',
      active: true,
      createdAt: '2026-10-02T09:00:00Z',
      createdBy: 'Priya Raman',
      lastEvaluatedAt: RUN_TODAY,
    },
    {
      id: 'wl_02',
      name: 'Champion with a falling trend',
      reason: 'Champions whose last three months are below the three before them.',
      segmentId: 'champions',
      conditions: [{ field: 'recencyDays', op: 'gte', value: 21 }],
      minValue90: 4000,
      channel: 'email',
      active: true,
      createdAt: '2026-09-14T13:20:00Z',
      createdBy: 'Marcus Bell',
      lastEvaluatedAt: RUN_TODAY,
    },
    {
      id: 'wl_03',
      name: 'One big order, now silent',
      reason: 'Accounts that spent once, well, and have not been back in four months.',
      segmentId: 'needs-attention',
      conditions: [{ field: 'recencyDays', op: 'gte', value: 120 }],
      minValue90: 900,
      channel: 'digest',
      active: false,
      createdAt: '2026-11-19T10:00:00Z',
      createdBy: 'Dana Whitfield',
      lastEvaluatedAt: `${addDays(REF_DATE, -4)}T04:20:00Z`,
    },
  ];
  return rules.map((rule) => ({
    ...rule,
    matched: customers.filter((c) => matchesRule(c, rule)).length,
  }));
}

function matchesRule(
  customer: FixtureCustomer,
  rule: { segmentId: string | null; conditions: WatchRule['conditions']; minValue90: number | null },
): boolean {
  if (rule.minValue90 !== null && customer.value90.p50 < rule.minValue90) return false;
  if (rule.segmentId && customer.segmentId !== rule.segmentId) return false;
  return rule.conditions.every((condition) => {
    const value =
      condition.field === 'recencyDays'
        ? customer.recencyDays
        : condition.field === 'monetary'
          ? customer.monetary
          : condition.field === 'pAlive'
            ? customer.pAlive
            : customer.frequency;
    return condition.op === 'gte' ? value >= condition.value : value <= condition.value;
  });
}

export function buildAlerts(customers: FixtureCustomer[], rules: WatchRule[]): Alert[] {
  const rule = rules[0];
  if (!rule) return [];
  const matching = customers
    .filter((c) => matchesRule(c, rule))
    .sort((a, b) => b.value90.p50 - a.value90.p50)
    .slice(0, 18);
  const states: Alert['state'][] = ['open', 'open', 'open', 'acknowledged', 'open', 'snoozed', 'resolved'];
  return matching.map((customer, i) => ({
    id: `alr_${String(3100 + i)}`,
    ruleId: rule.id,
    ruleName: rule.name,
    customerId: customer.id,
    customerName: customer.displayName,
    segmentName: customer.segmentName,
    value90: Math.round(customer.value90.p50),
    recencyDays: customer.recencyDays,
    monetary: Math.round(customer.monetary),
    raisedAt: `${addDays(REF_DATE, -(i % 5))}T04:20:00Z`,
    state: states[i % states.length] ?? 'open',
    acknowledgedBy: i % 7 === 3 ? 'Priya Raman' : null,
    note: i % 7 === 3 ? 'Calling Thursday, she asked to be contacted after the stocktake.' : null,
  }));
}

/* --------------------------------------------------------------- executive -- */

export function buildExecutive(
  basis: ScoreBasis,
  customers: FixtureCustomer[],
): ExecutiveBrief {
  const segments = buildSegments(customers, basis);
  const atRisk = segments.segments.filter((s) => s.id === 'at-risk-high' || s.id === 'at-risk-low');
  const champions = segments.segments.find((s) => s.id === 'champions');
  const atRiskRevenue = atRisk.reduce((sum, s) => sum + s.revenue, 0);
  const budget = 250_000;

  const lines: BudgetLine[] = [
    {
      id: 'bl_01',
      lever: 'Win back high-value accounts',
      audienceId: 'aud_02',
      audienceName: 'At Risk High Value — win-back',
      reachable: 388,
      proposedSpend: 120_000,
      incremental: { low: 96_000, high: 268_000 },
      efficiency: { low: 0.8, high: 2.23 },
      sensitivity: 'Assumes a 4-9% reactivation lift. There is no experiment on this base; the range is a prior, not a measurement.',
      confidence: 'medium',
      rationale: `These ${atRisk.length > 0 ? 388 : 0} accounts hold GBP ${Math.round(atRiskRevenue).toLocaleString('en-GB')} of historical revenue and have not ordered in six months. It is the only line where the audience is defined by the decision, not by the data.`,
    },
    {
      id: 'bl_02',
      lever: 'Protect Champions from lapsing',
      audienceId: 'aud_01',
      audienceName: 'Champions — Q4 reactivation',
      reachable: 812,
      proposedSpend: 64_000,
      incremental: { low: 41_000, high: 139_000 },
      efficiency: { low: 0.64, high: 2.17 },
      sensitivity: 'Champions already convert at a high base rate, so most of the gross revenue would have happened anyway. Only the incremental share counts here.',
      confidence: 'medium',
      rationale: `Champions are ${((champions?.customerShare ?? 0) * 100).toFixed(0)}% of accounts and ${((champions?.revenueShare ?? 0) * 100).toFixed(0)}% of revenue. A single lapse in this segment costs more than the whole programme.`,
    },
    {
      id: 'bl_03',
      lever: 'First-purchase follow-up',
      audienceId: 'aud_05',
      audienceName: 'First order, follow-up sequence',
      reachable: 356,
      proposedSpend: 26_000,
      incremental: { low: 14_000, high: 52_000 },
      efficiency: { low: 0.54, high: 2.0 },
      sensitivity: '27% of accounts never order twice. The old build claimed 79%; the corrected figure halves the size of this prize.',
      confidence: 'low',
      rationale: 'Cheapest contact cost per account, and the segment is small enough that a bad assumption cannot cost much.',
    },
    {
      id: 'bl_04',
      lever: 'Hold in reserve',
      audienceId: null,
      audienceName: 'Unallocated',
      reachable: 0,
      proposedSpend: 40_000,
      incremental: { low: 0, high: 0 },
      efficiency: { low: 0, high: 0 },
      sensitivity: 'Nothing. This is the part of the budget that has not been committed to an assumption.',
      confidence: 'high',
      rationale: 'Every number above is a prior with a range. Keeping 16% unallocated is what lets the first real result change the plan instead of being argued with.',
    },
  ];

  const netRevenue = Math.round(customers.reduce((total, c) => total + c.monetary, 0));
  const monthly = Math.round(netRevenue / Math.max(1, MONTH_COUNT));
  return {
    basis,
    month: MONTH_KEYS[MONTH_COUNT - 1] ?? '2026-12',
    available: true,
    reason: null,
    revenue: {
      net: netRevenue,
      customers: customers.length,
      avgRevenuePerCustomer: Math.round(netRevenue / Math.max(1, customers.length)),
    },
    forecast: {
      label: 'naive projection',
      method: 'trailing three-run mean',
      value: monthly,
      runsConsidered: 8,
      low: Math.round(monthly * 0.9),
      high: Math.round(monthly * 1.1),
      available: true,
      caveat: null,
    },
    segmentMix: [],
    concentration: {},
    changeSinceLastRun: {},
    budget,
    revenueAtRisk: Math.round(atRiskRevenue),
    lines,
    notSupported: [
      'Campaign lift. There is no experiment, no holdout and no spend data on this base. Every incremental figure above is a scenario built on a stated prior.',
      'Return on spend. Marketing cost is not in the extract, so efficiency here is incremental revenue per pound of proposed budget, not a return.',
      'Incremental versus gross. The gross figure is what the audience would spend if every conversion were credited to the campaign. It is on the simulator, labelled, and it is not the number to budget from.',
      'Lifetime value. Values are 90-day expected revenue with a range. Nothing on this platform is labelled lifetime value, because the horizon cannot be tested.',
      `Scale. One retailer, ${monthLabel(0)} to ${monthLabel(MONTH_COUNT - 1)}, ${customers.length.toLocaleString('en-GB')} accounts. Any volume claim is an extrapolation.`,
    ],
    headline: `GBP ${Math.round(atRiskRevenue).toLocaleString('en-GB')} of revenue is held by accounts that have stopped ordering. Put the month's budget against that, and keep a sixth of it back until a result comes in.`,
  };
}

/* ------------------------------------------------------------------ search -- */

export function buildSearchIndex(customers: FixtureCustomer[]): SearchHit[] {
  const screens: SearchHit[] = [
    { kind: 'screen', id: 'segments', title: 'Segments', subtitle: 'RFM segments and cohorts', href: '/segments' },
    { kind: 'screen', id: 'customers', title: 'Customers', subtitle: 'Every account, filterable', href: '/customers' },
    { kind: 'screen', id: 'audiences', title: 'Audiences', subtitle: 'Saved, versioned and pinned', href: '/audiences' },
    { kind: 'screen', id: 'simulate', title: 'Campaign simulation', subtitle: 'Expected value with the assumptions showing', href: '/simulate' },
    { kind: 'screen', id: 'watchlist', title: 'Watchlist', subtitle: 'High-value accounts going quiet', href: '/watchlist' },
    { kind: 'screen', id: 'executive', title: 'Retention budget', subtitle: 'Where the money goes this month', href: '/executive' },
    { kind: 'screen', id: 'health', title: 'Data and model health', subtitle: 'Whether to trust anything else here', href: '/health' },
    { kind: 'screen', id: 'admin', title: 'Admin', subtitle: 'Roles and the audit trail', href: '/admin' },
  ];
  const customerHits: SearchHit[] = customers.slice(0, 400).map((c) => ({
    kind: 'customer',
    id: c.id,
    title: c.displayName,
    subtitle: `${c.sourceKeys[0] ?? ''} · ${c.segmentName} · ${c.country}`,
    href: `/customers/${c.id}`,
  }));
  return [...screens, ...customerHits];
}
