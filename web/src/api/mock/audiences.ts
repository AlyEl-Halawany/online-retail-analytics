import type {
  Audience,
  AudienceFilter,
  AudienceRun,
  CreateAudienceInput,
  ExportManifest,
  MembershipMode,
} from '../contract';
import type { FixtureCustomer } from './customers';
import { MONTH_COUNT, MONTH_KEYS, addDays } from './period';
import { createRng } from './rng';

interface AudienceSeed {
  id: string;
  name: string;
  segmentId: string;
  filters: AudienceFilter[];
  membershipMode: MembershipMode;
  pinnedDaysAgo: number;
  createdBy: string;
  definitionMoved: boolean;
  manifest: ExportManifest | null;
}

const SEEDS: AudienceSeed[] = [
  {
    id: 'aud_01',
    name: 'Champions — Q4 reactivation',
    segmentId: 'champions',
    filters: [{ field: 'recencyDays', op: 'gte', value: 21 }],
    membershipMode: 'pinned',
    pinnedDaysAgo: 22,
    createdBy: 'Priya Raman',
    definitionMoved: false,
    manifest: {
      id: 'man_4471',
      rows: 812,
      checksum: 'sha256:9f2c4a1e7b0d',
      asOf: addDays('2026-12-07', -22),
      audienceId: 'aud_01',
      definitionHash: 'd4f1a9c2',
      requestedBy: 'Priya Raman',
      requestedAt: `${addDays('2026-12-07', -21)}T09:12:00Z`,
      state: 'ready',
    },
  },
  {
    id: 'aud_02',
    name: 'At Risk High Value — win-back',
    segmentId: 'at-risk-high',
    filters: [{ field: 'monetary', op: 'gte', value: 2500 }],
    membershipMode: 'pinned',
    pinnedDaysAgo: 41,
    createdBy: 'Marcus Bell',
    definitionMoved: true,
    manifest: null,
  },
  {
    id: 'aud_03',
    name: 'Lapsed Champions, 90 days',
    segmentId: 'champions',
    filters: [{ field: 'recencyDays', op: 'gte', value: 90 }],
    membershipMode: 'live',
    pinnedDaysAgo: 6,
    createdBy: 'Priya Raman',
    definitionMoved: false,
    manifest: null,
  },
  {
    id: 'aud_04',
    name: 'One big order, then silence',
    segmentId: 'needs-attention',
    filters: [{ field: 'monetary', op: 'gte', value: 1500 }],
    membershipMode: 'pinned',
    pinnedDaysAgo: 13,
    createdBy: 'Dana Whitfield',
    definitionMoved: false,
    manifest: {
      id: 'man_4512',
      rows: 61,
      checksum: 'sha256:2b7e0cc41a93',
      asOf: addDays('2026-12-07', -13),
      audienceId: 'aud_04',
      definitionHash: '7ab31f08',
      requestedBy: 'Dana Whitfield',
      requestedAt: `${addDays('2026-12-07', -12)}T15:40:00Z`,
      state: 'ready',
    },
  },
  {
    id: 'aud_05',
    name: 'First order, follow-up sequence',
    segmentId: 'new-customers',
    filters: [],
    membershipMode: 'live',
    pinnedDaysAgo: 2,
    createdBy: 'Marcus Bell',
    definitionMoved: false,
    manifest: null,
  },
  {
    id: 'aud_06',
    name: 'UK lapsed high value',
    segmentId: 'at-risk-high',
    filters: [
      { field: 'country', op: 'eq', value: 'United Kingdom' },
      { field: 'pAlive', op: 'lte', value: 0.35 },
    ],
    membershipMode: 'pinned',
    pinnedDaysAgo: 58,
    createdBy: 'Dana Whitfield',
    definitionMoved: false,
    manifest: null,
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

export function buildAudiences(customers: FixtureCustomer[]): Audience[] {
  return SEEDS.map((seed, index) => {
    const live = membershipOf(customers, seed.segmentId, seed.filters);
    const rng = createRng(0x9e37 + index * 7919);
    const runs: AudienceRun[] = [];
    // Membership as it stood on each of the last eight nightly runs. The pinned
    // audience's size does not move; the live one does, which is the whole point.
    let size = seed.membershipMode === 'pinned' ? Math.round(live.length * 0.94) : live.length;
    for (let back = 8; back >= 1; back -= 1) {
      const entered = rng.int(2, Math.max(3, Math.round(size * 0.045)));
      const left = rng.int(1, Math.max(2, Math.round(size * 0.035)));
      const next = Math.max(1, size + entered - left);
      runs.push({
        at: `${addDays('2026-12-07', -back)}T04:20:00Z`,
        size: next,
        entered,
        left,
        net: entered - left,
        leftRevenue: Math.round(left * (rng.int(900, 4200) || 1000)),
        enteredRevenue: Math.round(entered * (rng.int(700, 3800) || 1000)),
      });
      size = next;
    }
    const pinnedSize = seed.membershipMode === 'pinned' ? Math.round(live.length * 0.94) : live.length;

    return {
      id: seed.id,
      name: seed.name,
      ruleText: describeRule(seed.segmentId, seed.filters),
      drift: null,
      definition: {
        segmentId: seed.segmentId,
        filters: seed.filters,
        rulesHash: hashDefinition(seed.segmentId, seed.filters),
        version: seed.definitionMoved ? 'v3' : 'v2',
      },
      pinnedAsOf: addDays('2026-12-07', -seed.pinnedDaysAgo),
      pinnedModelVersion: 'bgnbd-gg-2.3.0',
      membershipMode: seed.membershipMode,
      createdAt: `${addDays('2026-12-07', -seed.pinnedDaysAgo)}T10:04:00Z`,
      createdBy: seed.createdBy,
      size: pinnedSize,
      revenue: Math.round(
        live.slice(0, pinnedSize).reduce((sum, c) => sum + c.monetary, 0),
      ),
      lastEvaluatedAt: `${MONTH_KEYS[MONTH_COUNT - 1]}-07T04:20:00Z`,
      liveSize: live.length,
      runs,
      pinnedByCampaigns: seed.id === 'aud_01'
        ? [{ id: 'cmp_118', name: 'Q4 Champions reactivation', status: 'scheduled' }]
        : seed.id === 'aud_04'
          ? [{ id: 'cmp_121', name: 'One-order win-back', status: 'draft' }]
          : [],
      definitionMoved: seed.definitionMoved,
      exportManifest: seed.manifest,
    };
  });
}

export function makeAudience(
  input: CreateAudienceInput,
  customers: FixtureCustomer[],
  id: string,
): Audience {
  const live = membershipOf(customers, input.segmentId, input.filters);
  return {
    id,
    name: input.name,
    ruleText: describeRule(input.segmentId, input.filters),
    drift: null,
    definition: {
      segmentId: input.segmentId,
      filters: input.filters,
      rulesHash: hashDefinition(input.segmentId, input.filters),
      version: 'v1',
    },
    pinnedAsOf: '2026-12-07',
    pinnedModelVersion: 'bgnbd-gg-2.3.0',
    membershipMode: input.membershipMode,
    createdAt: '2026-12-07T04:31:00Z',
    createdBy: 'Priya Raman',
    size: live.length,
    revenue: Math.round(live.reduce((sum, c) => sum + c.monetary, 0)),
    lastEvaluatedAt: '2026-12-07T04:20:00Z',
    liveSize: live.length,
    runs: [],
    pinnedByCampaigns: [],
    definitionMoved: false,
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
