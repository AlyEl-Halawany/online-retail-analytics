import { describe, expect, it } from 'vitest';
import { createMockApi } from '../handlers';

/**
 * The fixtures are held to the shape of the real book, and these tests are the reason.
 * A demo that shows five customers where the product serves six thousand is a lie about
 * scale, and a segment table whose counts do not add up to the customer count is a lie
 * about arithmetic. Both are checked here rather than trusted.
 */

const api = createMockApi();

const REAL = { customers: 5_878, revenue: 17_374_804 };

describe('segments', () => {
  it('adds up to the whole book', async () => {
    const { segments, totalCustomers, totalRevenue } = await api.getSegments();
    expect(totalCustomers).toBe(REAL.customers);
    expect(segments.reduce((sum, s) => sum + s.customers, 0)).toBe(totalCustomers);
    expect(segments.reduce((sum, s) => sum + s.revenue, 0)).toBe(totalRevenue);
    expect(totalRevenue).toBe(REAL.revenue);
  });

  it('gives every segment a rule that can be read and audited', async () => {
    const { segments } = await api.getSegments();
    expect(segments.length).toBeGreaterThanOrEqual(8);
    for (const segment of segments) {
      expect(segment.rule?.length ?? 0, segment.id).toBeGreaterThan(10);
      expect(segment.customerShare).toBeCloseTo(segment.customers / REAL.customers, 6);
      expect(segment.revenueShare).toBeCloseTo(segment.revenue / REAL.revenue, 6);
      const band = segment.value90;
      expect(band, segment.id).not.toBeNull();
      expect(band?.p10 ?? 0).toBeLessThanOrEqual(band?.p50 ?? 0);
      expect(band?.p50 ?? 0).toBeLessThanOrEqual(band?.p90 ?? 0);
    }
  });

  it('has exactly one catch-all', async () => {
    const { segments } = await api.getSegments();
    const catchAlls = segments.filter((s) => s.confidence === 'catch-all');
    expect(catchAlls).toHaveLength(1);
    expect(catchAlls[0]?.ruleIndex).toBeNull();
  });

  it('does not present a tiny segment as a stable read', async () => {
    const { segments } = await api.getSegments();
    for (const segment of segments) {
      if (segment.confidence === 'ok') {
        expect(segment.customers, `${segment.name} claims a stable read`).toBeGreaterThanOrEqual(120);
      }
    }
  });

  it('carries a scoring basis with a run and a version', async () => {
    const { basis } = await api.getSegments();
    expect(basis.asOf).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(basis.modelVersion?.length ?? 0).toBeGreaterThan(3);
    expect(basis.runId?.length ?? 0).toBeGreaterThan(3);
    expect(basis.stale).toBe(false);
    expect(basis.fallback).toBeNull();
  });
});

describe('cohorts', () => {
  it('starts at full retention and decays', async () => {
    const { pooled } = await api.getCohorts();
    expect(pooled[0]?.retention).toBeCloseTo(1, 2);
    expect(pooled[1]?.retention ?? 0).toBeLessThan(0.5);
    expect(pooled[pooled.length - 1]?.retention ?? 1).toBeLessThan(pooled[1]?.retention ?? 0);
  });

  it('marks only unobservable periods as censored, and says why', async () => {
    const data = await api.getCohorts();
    const last = data.cohorts[data.cohorts.length - 1];
    expect(last).toBeDefined();
    const censored = last?.cells.filter((c) => c.censored) ?? [];
    expect(censored.length).toBeGreaterThan(0);
    for (const cell of censored) expect(cell.observedDays).toBeLessThan(cell.periodDays);
    const oldest = data.cohorts[0];
    for (const cell of oldest?.cells ?? []) {
      if (!cell.censored) expect(cell.observedDays).toBe(cell.periodDays);
    }
    expect(data.censoringNote.length).toBeGreaterThan(40);
  });

  it('keeps the pooled and unweighted series separate', async () => {
    const data = await api.getCohorts();
    expect(data.pooled.length).toBeGreaterThan(6);
    expect(data.unweighted.length).toBeGreaterThan(6);
    const gaps = data.pooled.map((point) =>
      Math.abs(point.retention - (data.unweighted.find((u) => u.period === point.period)?.retention ?? 0)),
    );
    // The two series must actually differ somewhere, or keeping both is theatre.
    expect(Math.max(...gaps)).toBeGreaterThan(0.005);
  });

  it('reports the single-invoice share the rebuild computed', async () => {
    const data = await api.getCohorts();
    expect(data.singleInvoiceShare).toBeGreaterThan(0.2);
    expect(data.singleInvoiceShare).toBeLessThan(0.35);
  });
});

describe('revenue', () => {
  it('draws a band only where the band is earned', async () => {
    const data = await api.getRevenue();
    const actual = data.points.filter((p) => p.kind === 'actual');
    const scenario = data.points.filter((p) => p.kind === 'scenario');
    expect(actual.length).toBeGreaterThanOrEqual(24);
    expect(scenario).toHaveLength(3);
    for (const point of actual) {
      expect(point.actual).not.toBeNull();
      expect(point.lower).toBeNull();
      expect(point.upper).toBeNull();
    }
    for (const point of scenario) {
      expect(point.actual).toBeNull();
      expect(point.lower).not.toBeNull();
      expect(point.lower ?? 0).toBeLessThanOrEqual(point.estimate ?? 0);
      expect(point.estimate ?? 0).toBeLessThanOrEqual(point.upper ?? 0);
      expect(point.lower ?? -1).toBeGreaterThanOrEqual(0);
    }
  });

  it('states where the band came from and how wrong the backtest was', async () => {
    const data = await api.getRevenue();
    expect(data.bandSource?.length ?? 0).toBeGreaterThan(40);
    expect(data.backtest?.mape ?? 0).toBeGreaterThan(0);
    expect(data.backtest?.months ?? 0).toBeGreaterThanOrEqual(12);
    expect(data.retired?.points.length ?? 0).toBeGreaterThan(0);
    expect(data.retired?.note.length ?? 0).toBeGreaterThan(20);
  });
});

describe('customers', () => {
  it('is a book, not a sample', async () => {
    const page = await api.listCustomers({ limit: 25 });
    expect(page.total).toBe(REAL.customers);
    expect(page.rows).toHaveLength(25);
    expect(page.cursor).toBeTruthy();
  });

  it('filters by segment without leaking other segments', async () => {
    const { segments } = await api.getSegments();
    const target = segments[0];
    expect(target).toBeDefined();
    if (!target) return;
    const page = await api.listCustomers({ segmentId: target.id, limit: 50 });
    expect(page.total).toBe(target.customers);
    for (const row of page.rows) expect(row.segmentId).toBe(target.id);
  });

  it('shows the dual-identity case rather than merging it', async () => {
    const page = await api.listCustomers({ flags: ['multi-country'], limit: 50 });
    expect(page.total).toBeGreaterThan(0);
    const first = page.rows[0];
    expect(first).toBeDefined();
    if (!first) return;
    const profile = await api.getCustomer(first.id);
    expect(profile.identityStatus).toBe('linked');
    expect(profile.identities.length).toBe(2);
    expect(profile.identities[0]?.sourceCustomerKey).not.toBe(profile.identities[1]?.sourceCustomerKey);
    expect(profile.identityNote.length).toBeGreaterThan(30);
    const summed = profile.identities.reduce((sum, identity) => sum + identity.invoices, 0);
    expect(profile.scores.frequency).toBe(summed);
  });

  it('gives every recommendation a range and a reason', async () => {
    const page = await api.listCustomers({ limit: 5 });
    for (const row of page.rows) {
      const profile = await api.getCustomer(row.id);
      const range = profile.recommendedAction.expectedIncremental;
      expect(range, row.id).not.toBeNull();
      expect(range?.low ?? 0).toBeLessThanOrEqual(range?.high ?? 0);
      expect(profile.recommendedAction.because.length).toBeGreaterThan(0);
      expect(profile.transactions.length).toBeGreaterThan(0);
    }
  });
});

describe('audiences', () => {
  it('anchors every audience to a run and a rule version', async () => {
    const audiences = await api.listAudiences();
    expect(audiences.length).toBeGreaterThanOrEqual(5);
    for (const audience of audiences) {
      expect(audience.pinnedAsOf).toMatch(/^\d{4}-\d{2}-\d{2}$/);
      expect(audience.pinnedModelVersion?.length ?? 0).toBeGreaterThan(3);
      expect(audience.definition.rulesHash.length).toBeGreaterThanOrEqual(8);
      expect(audience.runs.length).toBeGreaterThan(1);
    }
  });

  it('includes an audience whose rule moved after the pin', async () => {
    const audiences = await api.listAudiences();
    expect(audiences.some((a) => a.definitionMoved)).toBe(true);
    expect(audiences.some((a) => a.pinnedByCampaigns.length > 0)).toBe(true);
    expect(audiences.some((a) => a.liveSize !== a.size)).toBe(true);
  });
});

describe('simulation', () => {
  it('never presents the naive multiplication as the answer', async () => {
    const audiences = await api.listAudiences();
    const audience = audiences[0];
    expect(audience).toBeDefined();
    if (!audience) return;
    const scenario = await api.simulateCampaign({
      audienceId: audience.id,
      channel: 'email',
      assumptions: {
        reachRate: 0.6,
        baselineRate: 0.1,
        upliftLow: 0.03,
        upliftHigh: 0.08,
        upliftSource: 'test',
        avgOrderValue: 400,
        costPerContact: 0.3,
      },
    });
    expect(scenario.naiveMultiplication?.result ?? 0).toBeGreaterThan(scenario.incremental?.high ?? 0);
    expect(scenario.incremental?.low ?? 0).toBeLessThanOrEqual(scenario.incremental?.high ?? 0);
    expect(scenario.baselineRevenue).toBeGreaterThan(0);
    expect(scenario.caveats.length).toBeGreaterThan(1);
    expect(scenario.contacts).toBeLessThanOrEqual(scenario.audience.size);
  });
});

describe('health and admin', () => {
  it('reports the last successful run and its age', async () => {
    const health = await api.getHealth();
    expect(health.lastScoringRun?.state).toBe('succeeded');
    expect(health.lastScoringRun?.finishedAt).toBeTruthy();
    expect(health.freshness?.slaHours ?? 0).toBeGreaterThan(0);
    expect(health.checks.length).toBeGreaterThan(3);
    expect(health.drift.length).toBeGreaterThan(2);
    expect(health.trustStatement.length).toBeGreaterThan(30);
  });

  it('keeps a corrections table of what was published before', async () => {
    const health = await api.getHealth();
    expect(health.corrections.length).toBeGreaterThanOrEqual(3);
    for (const correction of health.corrections) {
      expect(correction.published).not.toBe(correction.corrected);
      expect(correction.why.length).toBeGreaterThan(20);
    }
  });

  it('logs exports of high-value data with the value at risk', async () => {
    const admin = await api.getAdmin();
    expect(admin.roles).toHaveLength(4);
    expect(admin.audit.total).toBeGreaterThan(0);
    const exports = admin.audit.rows.filter((event) => event.action === 'export');
    expect(exports.length).toBeGreaterThan(0);
    for (const event of exports) {
      expect(event.rows).not.toBeNull();
      expect(event.definitionHash).toBeTruthy();
    }
  });
});
