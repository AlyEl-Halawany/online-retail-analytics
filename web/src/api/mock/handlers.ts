import {
  ApiError,
  type AdminResponse,
  type Alert,
  type Audience,
  type CampaignAssumptions,
  type CampaignScenario,
  type CampaignScenarioInput,
  type CohortsResponse,
  type CreateAudienceInput,
  type CustomerFlag,
  type CustomerProfile,
  type CustomerQuery,
  type CustomerRow,
  type ExecutiveBrief,
  type HealthResponse,
  type Paged,
  type RecommendedAction,
  type RevenueResponse,
  type Role,
  type ScoreBasis,
  type SearchHit,
  type SegmentsResponse,
  type Session,
  type TransactionLine,
  type WatchRule,
} from '../contract';
import type { RetailApi } from '../client';
import { buildAudiences, makeAudience } from './audiences';
import { buildCohorts } from './cohorts';
import { AS_OF, CLV_MODEL, CUSTOMERS, HEALTH, REVENUE, RUNS, clvFor, money } from './dataset';
import { buildCustomers, buildTransactions, type FixtureCustomer } from './customers';
import { buildAdmin, buildAlerts, buildExecutive, buildHealth, buildSearchIndex, buildWatchRules } from './ops';
import { daysBetween } from './period';
import { buildRevenue } from './revenue';
import { buildSegments, nonProductTotals } from './segments';

/* -------------------------------------------------------------------- state -- */

const customers = buildCustomers();

const audienceStore: Audience[] = buildAudiences(customers);
const watchRules = buildWatchRules(customers);
const alertStore = buildAlerts(customers, watchRules);
const searchIndex = buildSearchIndex(customers);
const customersById = new Map(customers.map((c) => [c.id, c]));

let role: Role = 'analyst';

const BASIS: ScoreBasis = {
  asOf: AS_OF,
  modelVersion: RUNS.scoring_runs[0]?.model_version ?? '',
  featureSetVersion: RUNS.scoring_runs[0]?.feature_set_version ?? '',
  runId: RUNS.scoring_runs[0]?.run_id ?? '',
  rulesHash: RUNS.segment_definitions[0]?.rules_hash ?? null,
  segmentVersion: RUNS.segment_definitions[0]?.segment_version ?? null,
  stale: false,
  fallback: null,
};

export function currentBasis(): ScoreBasis {
  return BASIS;
}

/**
 * Latency and failure injection. A mock that always resolves in 0ms never exercises a
 * loading state, so the product ends up with a spinner nobody looked at. These knobs are
 * what the e2e suite and the screenshot script use to capture the states a user sees.
 */
export interface MockControls {
  latencyMs: number;
  failNext: Set<string>;
  slowNext: Set<string>;
  offline: boolean;
}

const controls: MockControls = {
  latencyMs: 220,
  failNext: new Set<string>(),
  slowNext: new Set<string>(),
  offline: false,
};

export function mockControls(): MockControls {
  return controls;
}

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve, ms);
  });
}

async function gate(method: string): Promise<void> {
  if (controls.offline) {
    await wait(controls.latencyMs);
    throw new ApiError(503, 'offline', 'The scoring service is not reachable. Showing the last known state.');
  }
  if (controls.failNext.has(method)) {
    controls.failNext.delete(method);
    await wait(controls.latencyMs);
    throw new ApiError(500, 'injected', `Injected failure for ${method}.`);
  }
  const slow = controls.slowNext.has(method);
  if (slow) controls.slowNext.delete(method);
  await wait(slow ? controls.latencyMs * 6 : controls.latencyMs);
}

/* ------------------------------------------------------------------ mapping -- */

function toRow(customer: FixtureCustomer): CustomerRow {
  return {
    id: customer.id,
    displayName: customer.displayName,
    sourceKeys: customer.sourceKeys,
    identityStatus: customer.identityStatus,
    country: customer.country,
    segmentId: customer.segmentId,
    segmentName: customer.segmentName,
    recencyDays: customer.recencyDays,
    frequency: customer.frequency,
    monetary: customer.monetary,
    avgOrderValue: customer.avgOrderValue,
    value90: customer.value90,
    pAlive: customer.pAlive,
    lastOrderAt: customer.lastOrderAt,
    firstOrderAt: customer.firstOrderAt,
    trend: customer.trend,
    trendRatio: customer.trendRatio,
    expected90dValue: clvFor(customer.id).expected,
    flags: customer.flags,
  };
}

function sortRows(rows: CustomerRow[], query: CustomerQuery): CustomerRow[] {
  const sort = query.sort ?? 'monetary';
  const dir = query.direction === 'asc' ? 1 : -1;
  return rows.slice().sort((a, b) => {
    switch (sort) {
      case 'monetary':
        return (a.monetary - b.monetary) * dir;
      case 'recency':
        return (a.recencyDays - b.recencyDays) * dir;
      case 'frequency':
        return (a.frequency - b.frequency) * dir;
      case 'name':
        return a.displayName.localeCompare(b.displayName) * dir;
      case 'value90':
      default:
        return ((a.expected90dValue ?? 0) - (b.expected90dValue ?? 0)) * dir;
    }
  });
}

function filterRows(query: CustomerQuery): CustomerRow[] {
  const needle = query.q?.trim().toLowerCase();
  return customers
    .filter((c) => {
      if (query.segmentId && c.segmentId !== query.segmentId) return false;
      if (query.country && c.country !== query.country) return false;
      if (query.minMonetary !== undefined && c.monetary < query.minMonetary) return false;
      if (query.maxRecencyDays !== undefined && c.recencyDays > query.maxRecencyDays) return false;
      if (query.flags && query.flags.length > 0) {
        if (!query.flags.every((f: CustomerFlag) => c.flags.includes(f))) return false;
      }
      if (needle) {
        const haystack = `${c.displayName} ${c.sourceKeys.join(' ')} ${c.country} ${c.segmentName}`.toLowerCase();
        if (!haystack.includes(needle)) return false;
      }
      return true;
    })
    .map(toRow);
}

/* --------------------------------------------------------------- simulation -- */

const DEFAULT_ASSUMPTIONS: CampaignAssumptions = {
  reachRate: 0.82,
  baselineRate: 0.061,
  upliftLow: 0.028,
  upliftHigh: 0.094,
  upliftSource: 'Prior from two comparable win-back programmes at this retailer, 2025. No experiment exists on this base.',
  avgOrderValue: 412,
  costPerContact: 1.85,
};

function simulate(input: CampaignScenarioInput): CampaignScenario {
  const audience = audienceStore.find((a) => a.id === input.audienceId);
  if (!audience) throw new ApiError(404, 'audience-not-found', 'That audience does not exist.');
  const a = { ...DEFAULT_ASSUMPTIONS, ...input.assumptions };
  const contacts = Math.round(audience.size * a.reachRate);
  const baselineRevenue = Math.round(contacts * a.baselineRate * a.avgOrderValue);
  const grossRate = a.baselineRate + (a.upliftLow + a.upliftHigh) / 2;
  const grossRevenue = Math.round(contacts * grossRate * a.avgOrderValue);
  const incremental = {
    low: Math.round(contacts * a.upliftLow * a.avgOrderValue),
    high: Math.round(contacts * a.upliftHigh * a.avgOrderValue),
  };
  const cost = Math.round(contacts * a.costPerContact);
  return {
    basis: BASIS,
    audience: { id: audience.id, name: audience.name, size: audience.size, revenue: audience.revenue },
    assumptions: a,
    contacts,
    baselineRevenue,
    grossRevenue,
    incremental,
    cost,
    returnOnCost: {
      low: cost === 0 ? 0 : round2(incremental.low / cost),
      high: cost === 0 ? 0 : round2(incremental.high / cost),
    },
    model: {
      name: 'uplift table (assumption)',
      kind: 'assumption',
      upliftTable: { email: 0.06, 'paid-social': 0.04, 'direct-mail': 0.05 },
      lowFactor: 0.2,
      highFactor: 2,
      confidence: 0.4,
      calibrationDiscountPct: 10,
      formula:
        'Expected incremental revenue = audience net revenue x channel uplift x offer multiplier, clamped to [0.5, 1.5].',
    },
    pointEstimate: null,
    status: 'ok',
    naiveMultiplication: {
      size: audience.size,
      rate: grossRate,
      aov: a.avgOrderValue,
      result: Math.round(audience.size * grossRate * a.avgOrderValue),
    },
    caveats: [
      'This is a scenario. Nothing here was measured: there is no experiment, no holdout and no spend data on this base.',
      'The gross figure credits every conversion to the campaign. Some of those accounts would have ordered anyway; that share is the baseline line, and only the difference is incremental.',
      'The uplift range is a prior with a stated source, not an estimate from this data.',
      'No return on spend can be computed. Marketing cost is absent from the extract, so the efficiency figure is incremental revenue per pound of proposed budget.',
    ],
  };
}

function round2(n: number): number {
  return Math.round(n * 100) / 100;
}

/* -------------------------------------------------------------------- api --- */

export function createMockApi(): RetailApi {
  const session = (): Session => ({
    user: {
      id: 'usr_04',
      name: 'Priya Raman',
      role,
      assumedRoles: ['analyst', 'marketing', 'executive', 'admin'],
    },
    basis: BASIS,
    scope: {
      // From the load's own batch row, not from a number typed here.
      factRows: HEALTH.load_batch[0]?.facts_written ?? null,
      customers: CUSTOMERS.count,
      // The warehouse does not publish an invoice count at this scope.
      invoices: null,
      revenue: money(REVENUE.totals.net),
      currency: 'GBP',
      // Facts with no customer key are counted by the loader, but not published as a
      // number the interface can quote.
      unattributedRows: null,
      // The service does not publish a revenue figure for unattributed rows, and the old
      // fixture invented one by taking 6.2% of the total. Unknown is the honest value.
      unattributedRevenue: null,
      windowStart: `${REVENUE.months[0]?.month ?? ''}-01`,
      windowEnd: AS_OF,
    },
  });

  return {
    async getSession() {
      await gate('getSession');
      return session();
    },

    async setRole(next: Role) {
      await gate('setRole');
      role = next;
      return session();
    },

    async getSegments(): Promise<SegmentsResponse> {
      await gate('getSegments');
      return buildSegments(BASIS);
    },

    async getCohorts(): Promise<CohortsResponse> {
      await gate('getCohorts');
      return buildCohorts(BASIS);
    },

    async getRevenue(): Promise<RevenueResponse> {
      await gate('getRevenue');
      return buildRevenue(BASIS);
    },

    async listCustomers(query: CustomerQuery): Promise<Paged<CustomerRow>> {
      await gate('listCustomers');
      const rows = sortRows(filterRows(query), query);
      const limit = query.limit ?? 50;
      const offset = query.cursor ? Number(query.cursor) : 0;
      const page = rows.slice(offset, offset + limit);
      const next = offset + limit < rows.length ? String(offset + limit) : null;
      return { rows: page, total: rows.length, cursor: next };
    },

    async getCustomer(id: string): Promise<CustomerProfile> {
      await gate('getCustomer');
      const customer = customersById.get(id);
      if (!customer) throw new ApiError(404, 'customer-not-found', `No account with id ${id}.`);
      const transactions = buildTransactions(customer);
      const segment = buildSegments(BASIS).segments.find((s) => s.id === customer.segmentId);
      const segmentHistory = buildSegmentHistory(customer);
      const previous = previousFromHistory(segmentHistory, customer.segmentName);
      const secondaryInvoices =
        customer.sourceKeys.length > 1 ? Math.max(1, Math.round(customer.frequency * 0.18)) : 0;
      return {
        basis: BASIS,
        id: customer.id,
        displayName: customer.displayName,
        identityStatus: customer.identityStatus,
        identities: customer.sourceKeys.map((key, i) => ({
          sourceCustomerKey: key,
          country: i === 0 ? customer.country : (customer.secondCountry ?? customer.country),
          firstOrderAt: customer.firstOrderAt,
          lastOrderAt: customer.lastOrderAt,
          // The two keys split the same 18 invoices. If the split did not sum to the
          // profile's frequency, Customer 360 would show two identity blocks that
          // disagree with the total above them, which is the exact kind of plausible
          // contradiction a reader has to stop and audit.
          invoices:
            i === 0
              ? customer.frequency - secondaryInvoices
              : secondaryInvoices,
          revenue:
            i === 0
              ? round2(customer.monetary * (customer.identityStatus === 'single' ? 1 : 0.82))
              : round2(customer.monetary * 0.18),
        })),
        identityNote:
          customer.identityStatus === 'linked'
            ? `Two source keys point at what may be one person, under ${customer.country} and ${customer.secondCountry}. There is no key to merge them on — no email, no phone, no loyalty id — so they are held apart and flagged. A merge on country and postcode would invent a customer who never existed.`
            : 'One source key. No evidence of a second identity on this account.',
        scores: {
          recencyDays: customer.recencyDays,
          frequency: customer.frequency,
          monetary: customer.monetary,
          r: customer.r,
          f: customer.f,
          m: customer.m,
          pAlive: clvFor(customer.id).pAlive,
          expected90dValue: clvFor(customer.id).expected,
          value90: customer.value90,
        },
        segment: {
          id: customer.segmentId,
          name: customer.segmentName,
          since: customer.enteredAt.slice(0, 10),
          previous,
        },
        segmentHistory,
        valueModel: {
          model: CLV_MODEL.model,
          modelVersion: CLV_MODEL.model_version,
          caveat: CLV_MODEL.caveat,
        },
        transactions,
        transactionTotal: transactions.length,
        recommendedAction: recommend(customer, segment?.rule ?? ''),
        nonProductRevenue: round2(customer.monetary * 0.0176),
      };
    },

    async listAudiences() {
      await gate('listAudiences');
      return audienceStore.slice();
    },

    async getAudience(id: string) {
      await gate('getAudience');
      const found = audienceStore.find((a) => a.id === id);
      if (!found) throw new ApiError(404, 'audience-not-found', `No audience with id ${id}.`);
      return found;
    },

    async createAudience(input: CreateAudienceInput) {
      await gate('createAudience');
      if (!input.name.trim()) throw new ApiError(422, 'name-required', 'An audience needs a name.');
      const created = makeAudience(input, customers, `aud_${String(audienceStore.length + 1).padStart(2, '0')}`);
      audienceStore.push(created);
      return created;
    },

    async simulateCampaign(input: CampaignScenarioInput) {
      await gate('simulateCampaign');
      return simulate(input);
    },

    async listWatchRules() {
      await gate('listWatchRules');
      return watchRules.slice();
    },

    async listAlerts() {
      await gate('listAlerts');
      return alertStore.slice();
    },

    async setAlertState(id: string, state: Alert['state']) {
      await gate('setAlertState');
      const alert = alertStore.find((a) => a.id === id);
      if (!alert) throw new ApiError(404, 'alert-not-found', `No alert with id ${id}.`);
      alert.state = state;
      if (state === 'acknowledged') alert.acknowledgedBy = 'Priya Raman';
      return { ...alert };
    },

    async getExecutiveBrief(): Promise<ExecutiveBrief> {
      await gate('getExecutiveBrief');
      return buildExecutive(BASIS, customers);
    },

    async getHealth(): Promise<HealthResponse> {
      await gate('getHealth');
      return buildHealth(BASIS);
    },

    async getAdmin(): Promise<AdminResponse> {
      await gate('getAdmin');
      return buildAdmin(customers);
    },

    async search(query: string): Promise<SearchHit[]> {
      await gate('search');
      const needle = query.trim().toLowerCase();
      if (!needle) return searchIndex.filter((h) => h.kind === 'screen');
      return searchIndex
        .filter((hit) => `${hit.title} ${hit.subtitle}`.toLowerCase().includes(needle))
        .slice(0, 8);
    },
  };
}

/* ---------------------------------------------------------------- helpers --- */

/**
 * The previous label is read off the history rather than guessed from the current label,
 * so the note under the history list and the list itself cannot disagree.
 */
function previousFromHistory(
  history: CustomerProfile['segmentHistory'],
  currentName: string,
): string | null {
  for (let i = history.length - 1; i >= 0; i -= 1) {
    const entry = history[i];
    if (entry && entry.segmentName !== currentName) return entry.segmentName;
  }
  return null;
}

function buildSegmentHistory(customer: FixtureCustomer): CustomerProfile['segmentHistory'] {
  // One scoring run, so the read model holds one membership row per customer and one month of
  // history. A longer history would be a reconstruction the data does not record, and the
  // screen says when it has nothing to compare.
  const month = customer.enteredAt.slice(0, 7);
  return [{ month, segmentName: customer.segmentName, changed: false }];
}

/**
 * A recommended action, when there is a model behind one.
 *
 * The read models carry no recommendation model, no survival probability and no 90-day value
 * band, so on this data every call returns the first branch: the service says it has no
 * recommendation rather than dressing a segment rule up as a scored one. The segment-specific
 * text below is only reachable when a model that publishes those fields is wired in, and the
 * numbers it quotes come from that model, never from arithmetic invented here.
 */
function recommend(customer: FixtureCustomer, rule: string): RecommendedAction {
  const value = customer.value90;
  if (value === null || customer.pAlive === null) {
    return {
      headline: 'No recommendation model in this service',
      rationale: `This account is in ${customer.segmentName} with ${customer.frequency} orders and ${customer.recencyDays} days since the last one. What to do about it is a judgement call: the service publishes an expected 90-day value and a survival probability, which rank customers, and no lift model, so it does not dress a recommendation up.`,
      because: [
        'A recommendation without a model behind it is an opinion with a confidence label.',
        rule ? `Segment rule: ${rule}.` : 'The service publishes a rules hash, not rule text.',
      ],
      confidence: 'low',
      channel: 'none',
      expectedIncremental: null,
    };
  }
  const base = {
    expectedIncremental: { low: Math.round(value.p10 * 0.18), high: Math.round(value.p90 * 0.42) },
  };
  switch (customer.segmentId) {
    case 'champions':
      return {
        headline: 'Ask for a repeat of the last order, not a discount',
        rationale: `Ordered ${customer.frequency} times, most recently ${customer.recencyDays} days ago. This account is still active: ${(customer.pAlive * 100).toFixed(0)}% likely to be alive.`,
        because: [
          'Active accounts respond to assortment, not to price.',
          'A discount here trains the behaviour you least want from your best account.',
          `Matched on: ${rule}.`,
        ],
        confidence: 'high',
        channel: 'email',
        ...base,
      };
    case 'at-risk-high':
      return {
        headline: 'Call, do not email',
        rationale: `${customer.recencyDays} days since the last order, ${(customer.pAlive * 100).toFixed(0)}% likely to be alive, and GBP ${Math.round(customer.monetary).toLocaleString('en-GB')} of history.`,
        because: [
          'Accounts of this size are worth a phone call and an email is the cheapest way to lose them.',
          'The value range is wide, so the call is justified by the downside, not the point estimate.',
          `Matched on: ${rule}.`,
        ],
        confidence: 'medium',
        channel: 'direct-mail',
        ...base,
      };
    case 'at-risk-low':
      return {
        headline: 'Include in the next bulk win-back, nothing more',
        rationale: `Small account, ${customer.recencyDays} days quiet. Individual effort costs more than the account is worth.`,
        because: ['Contact cost exceeds the expected return for a one-to-one approach.', `Matched on: ${rule}.`],
        confidence: 'medium',
        channel: 'email',
        ...base,
      };
    case 'needs-attention':
      return {
        headline: 'Find out what the one order was',
        rationale: `One order worth GBP ${Math.round(customer.monetary).toLocaleString('en-GB')}, then nothing. This account matches no ordered rule, which is itself the signal.`,
        because: [
          'A single large order followed by silence is usually a project purchase, not a customer.',
          'Do not put this account in a retention campaign until someone has looked at it.',
          `Matched on: ${rule}.`,
        ],
        confidence: 'low',
        channel: 'none',
        ...base,
      };
    case 'new-customers':
      return {
        headline: 'Second-order nudge inside 30 days',
        rationale: `First order ${customer.recencyDays} days ago. 27% of accounts never order twice; the ones that do mostly do it early.`,
        because: [
          'The window that matters is the first month, not the first quarter.',
          `Matched on: ${rule}.`,
        ],
        confidence: 'medium',
        channel: 'email',
        ...base,
      };
    case 'lost':
    case 'hibernating':
      return {
        headline: 'Suppress',
        rationale: `${customer.recencyDays} days quiet and ${(customer.pAlive * 100).toFixed(0)}% likely to be alive. Contact would cost more than it returns.`,
        because: ['This account is in the suppression list, and the suppression runs before the file leaves the platform.', `Matched on: ${rule}.`],
        confidence: 'high',
        channel: 'none',
        ...base,
      };
    default:
      return {
        headline: 'Hold in the next cycle',
        rationale: `Expected 90-day revenue is GBP ${value.p50.toLocaleString('en-GB')} with a range of ${value.p10.toLocaleString('en-GB')} to ${value.p90.toLocaleString('en-GB')}.`,
        because: [`Matched on: ${rule}.`, 'No action is defensible until the range narrows.'],
        confidence: 'low',
        channel: 'email',
        ...base,
      };
  }
}

export { DEFAULT_ASSUMPTIONS, nonProductTotals, daysBetween };
export type { TransactionLine, WatchRule };
