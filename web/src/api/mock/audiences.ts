import type {
  Audience,
  AudienceFilter,
  AudienceRun,
  CreateAudienceInput,
  MembershipMode,
} from '../contract';
import { AS_OF, RUNS, money } from './dataset';
import type { FixtureCustomer } from './customers';

/**
 * Saved audiences.
 *
 * The warehouse has no audiences: the table is empty because nobody has built one on this
 * load yet. The demo still has to show what a saved audience looks like, so three are seeded
 * here, anchored to real segments and evaluated against the real customer rows. What they do
 * not carry is a history nobody observed: there is one scoring run, so an audience has one
 * run at the pin and no nightly series, no entry and exit counts, and no drift. Those are
 * null or empty, and the screen says the service has not re-evaluated it yet.
 */

interface AudienceSeed {
  id: string;
  name: string;
  segmentId: string;
  filters: AudienceFilter[];
  membershipMode: MembershipMode;
  createdBy: string;
  reason: string;
}

const SEEDS: AudienceSeed[] = [
  {
    id: 'aud_01',
    name: 'Champions worth a call',
    segmentId: 'champions',
    filters: [{ field: 'monetary', op: 'gte', value: 5000 }],
    membershipMode: 'pinned',
    createdBy: 'Priya Raman',
    reason: 'The top of the book by net revenue. Small enough to work by hand.',
  },
  {
    id: 'aud_02',
    name: 'At risk, over GBP 1,000',
    segmentId: 'at_risk',
    filters: [{ field: 'monetary', op: 'gte', value: 1000 }],
    membershipMode: 'pinned',
    createdBy: 'Marcus Bell',
    reason: 'Accounts that used to buy and have gone quiet, filtered to the ones worth the postage.',
  },
  {
    id: 'aud_03',
    name: 'Cannot lose, UK only',
    segmentId: 'cannot_lose',
    filters: [{ field: 'country', op: 'eq', value: 'United Kingdom' }],
    membershipMode: 'live',
    createdBy: 'Priya Raman',
    reason: 'The accounts the rules say must not be lost, narrowed to the home market.',
  },
];

export function hashDefinition(segmentId: string, filters: AudienceFilter[]): string {
  const payload = JSON.stringify({
    segmentId,
    filters: filters
      .map((f) => `${f.field}:${f.op}:${Array.isArray(f.value) ? f.value.join('|') : f.value}`)
      .sort(),
  });
  let hash = 0x811c9dc5;
  for (let i = 0; i < payload.length; i += 1) {
    hash ^= payload.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193);
  }
  return (hash >>> 0).toString(16).padStart(8, '0');
}

export function matchesFilters(customer: FixtureCustomer, filters: AudienceFilter[]): boolean {
  return filters.every((filter) => {
    const value =
      filter.field === 'monetary'
        ? customer.monetary
        : filter.field === 'recencyDays'
          ? customer.recencyDays
          : filter.field === 'frequency'
            ? customer.frequency
            : filter.field === 'pAlive'
              ? customer.pAlive
              : customer.country;
    switch (filter.op) {
      case 'gte':
        return typeof value === 'number' && typeof filter.value === 'number' && value >= filter.value;
      case 'lte':
        return typeof value === 'number' && typeof filter.value === 'number' && value <= filter.value;
      case 'eq':
        return value === filter.value;
      case 'in':
        return Array.isArray(filter.value) && filter.value.includes(String(value));
      default:
        return false;
    }
  });
}

function membershipOf(
  customers: FixtureCustomer[],
  segmentId: string,
  filters: AudienceFilter[],
): FixtureCustomer[] {
  return customers.filter((c) => c.segmentId === segmentId && matchesFilters(c, filters));
}

const RULES_HASH = RUNS.segment_definitions[0]?.rules_hash ?? '';
const MODEL_VERSION = RUNS.scoring_runs[0]?.model_version ?? null;

export function buildAudiences(customers: FixtureCustomer[]): Audience[] {
  return SEEDS.map((seed) => {
    const members = membershipOf(customers, seed.segmentId, seed.filters);
    const revenue = members.reduce((sum, c) => sum + c.monetary, 0);
    // One run: the one the audience was pinned to. No series, because nothing has
    // re-evaluated it since, and an audience that shows a nightly history it never had is
    // exactly the plausible number this rebuild exists to remove.
    const runs: AudienceRun[] = [
      {
        at: `${AS_OF}T00:00:00Z`,
        size: members.length,
        entered: members.length,
        left: 0,
        net: members.length,
        leftRevenue: 0,
        enteredRevenue: money(revenue.toFixed(4)) ?? 0,
      },
    ];

    return {
      id: seed.id,
      name: seed.name,
      ruleText: describeRule(seed.segmentId, seed.filters),
      drift: null,
      definition: {
        segmentId: seed.segmentId,
        filters: seed.filters,
        rulesHash: RULES_HASH,
        version: `rfm:fs1/${RULES_HASH.slice(0, 8)}`,
      },
      pinnedAsOf: AS_OF,
      pinnedModelVersion: MODEL_VERSION,
      membershipMode: seed.membershipMode,
      createdAt: `${AS_OF}T00:00:00Z`,
      createdBy: seed.createdBy,
      size: members.length,
      revenue: money(revenue.toFixed(4)),
      lastEvaluatedAt: AS_OF,
      liveSize: members.length,
      runs,
      pinnedByCampaigns: [],
      definitionMoved: null,
      exportManifest: null,
    };
  });
}

export function makeAudience(
  input: CreateAudienceInput,
  customers: FixtureCustomer[],
  id: string,
): Audience {
  const members = membershipOf(customers, input.segmentId, input.filters);
  const revenue = members.reduce((sum, c) => sum + c.monetary, 0);
  return {
    id,
    name: input.name,
    ruleText: describeRule(input.segmentId, input.filters),
    drift: null,
    definition: {
      segmentId: input.segmentId,
      filters: input.filters,
      rulesHash: RULES_HASH,
      version: `rfm:fs1/${RULES_HASH.slice(0, 8)}`,
    },
    pinnedAsOf: AS_OF,
    pinnedModelVersion: MODEL_VERSION,
    membershipMode: input.membershipMode,
    createdAt: `${AS_OF}T00:00:00Z`,
    createdBy: 'Priya Raman',
    size: members.length,
    revenue: money(revenue.toFixed(4)),
    lastEvaluatedAt: AS_OF,
    liveSize: members.length,
    runs: [
      {
        at: `${AS_OF}T00:00:00Z`,
        size: members.length,
        entered: members.length,
        left: 0,
        net: members.length,
        leftRevenue: 0,
        enteredRevenue: money(revenue.toFixed(4)) ?? 0,
      },
    ],
    pinnedByCampaigns: [],
    definitionMoved: null,
    exportManifest: null,
  };
}

/** The mock's own sentence for a rule, in the same shape the service generates. */
function describeRule(segmentId: string, filters: AudienceFilter[]): string {
  const parts = [`segment is ${segmentId}`];
  for (const filter of filters) {
    const value = Array.isArray(filter.value) ? filter.value.join(', ') : String(filter.value);
    parts.push(`${filter.field} ${filter.op} ${value}`);
  }
  return parts.join(' and ');
}
