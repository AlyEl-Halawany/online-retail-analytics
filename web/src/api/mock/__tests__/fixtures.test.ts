import { describe, expect, it } from 'vitest';
import { createMockApi } from '../handlers';

/**
 * The demo is served by the real read models, and these tests are what keeps it that way.
 *
 * Every number asserted here is a number the warehouse holds: 5,876 identified customers,
 * GBP 16,358,614.54 of net product revenue over 25 months, ten segments under the platform's
 * own taxonomy, one scoring run, sixteen quality checks. The old fixture asserted 5,878
 * customers and GBP 17,374,804 because it had been built from the previous analysis; both of
 * those were wrong for this product, and the assertions that pinned them are gone rather than
 * loosened.
 *
 * The second job of this file is to keep the absences honest. The read models publish no
 * 90-day value band, no survival probability, no per-segment change against a previous run,
 * no drift signal and no forecast. Those are asserted to be null or empty, so a future change
 * cannot quietly fill one in.
 */

const api = createMockApi();

/** The book, as the warehouse reports it. */
const REAL = { customers: 5_876, netRevenue: 16_358_614.54, segments: 10, months: 25 };

describe('segments', () => {
  it('adds up to the whole book', async () => {
    const { segments, totalCustomers, totalRevenue } = await api.getSegments();
    expect(totalCustomers).toBe(REAL.customers);
    expect(segments).toHaveLength(REAL.segments);
    expect(segments.reduce((sum, s) => sum + s.customers, 0)).toBe(totalCustomers);
    expect(Math.round(totalRevenue * 100) / 100).toBe(REAL.netRevenue);
    const summed = segments.reduce((sum, s) => sum + s.revenue, 0);
    expect(Math.round(summed * 100) / 100).toBe(REAL.netRevenue);
  });

  it('uses the platform taxonomy and nothing else', async () => {
    const { segments } = await api.getSegments();
    expect(segments.map((s) => s.id).sort()).toEqual(
      [
        'at_risk',
        'at_risk_low_value',
        'cannot_lose',
        'champions',
        'hibernating',
        'loyal',
        'need_attention',
        'new',
        'potential_loyalist',
        'promising',
      ].sort(),
    );
    // The six ids the old fixture invented are not in the product's vocabulary.
    for (const gone of ['lost', 'at-risk-high', 'at-risk-low', 'needs-attention', 'new-customers', 'potential-loyalists']) {
      expect(segments.some((s) => s.id === gone), gone).toBe(false);
    }
  });

  it('leaves the fields the read models do not publish empty', async () => {
    const { segments } = await api.getSegments();
    for (const segment of segments) {
      expect(segment.value90, segment.id).toBeNull();
      expect(segment.changeVsPrevRun, segment.id).toBeNull();
      expect(segment.confidence, segment.id).toBeNull();
      expect(segment.rule, segment.id).toBeNull();
      expect(segment.revenueShare).toBeCloseTo(segment.revenue / REAL.netRevenue, 5);
    }
  });

  it('carries a scoring basis with a run and a version', async () => {
    const { basis } = await api.getSegments();
    expect(basis.runId).toMatch(/^run-/);
    expect((basis.modelVersion ?? '').length).toBeGreaterThan(3);
    expect(basis.asOf).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });
});

describe('cohorts', () => {
  it('starts at full retention and decays', async () => {
    const { cohorts } = await api.getCohorts();
    expect(cohorts).toHaveLength(REAL.months);
    for (const cohort of cohorts) {
      const first = cohort.cells[0];
      expect(first?.period).toBe(0);
      expect(first?.retained).toBe(cohort.size);
    }
  });

  it('has no cell past the last observed month', async () => {
    const { cohorts } = await api.getCohorts();
    for (const cohort of cohorts) {
      const last = cohort.cells[cohort.cells.length - 1];
      expect(last).toBeDefined();
      const [year, month] = cohort.month.split('-').map(Number);
      const zero = (year ?? 0) * 12 + ((month ?? 1) - 1) + (last?.period ?? 0);
      // 2011-12 is the last month in the load; nothing is observed after it.
      expect(`${Math.floor(zero / 12)}-${String((zero % 12) + 1).padStart(2, '0')}` <= '2011-12').toBe(true);
    }
  });

  it('marks the partial month as censored and says why', async () => {
    const { cohorts, censoringNote } = await api.getCohorts();
    const censored = cohorts.flatMap((c) => c.cells).filter((cell) => cell.censored);
    expect(censored.length).toBeGreaterThan(0);
    for (const cell of censored) {
      expect(cell.observedDays).toBeLessThan(cell.periodDays);
    }
    expect(censoringNote).toMatch(/9 of 31 days/);
  });

  it('keeps the pooled and unweighted series separate', async () => {
    const { pooled, unweighted } = await api.getCohorts();
    expect(pooled.length).toBeGreaterThan(1);
    expect(unweighted.length).toBe(pooled.length);
    const differ = pooled.some((row, i) => Math.abs(row.retention - (unweighted[i]?.retention ?? 0)) > 1e-9);
    expect(differ).toBe(true);
  });

  it('reports the single-invoice share from the rows', async () => {
    const { singleInvoiceShare } = await api.getCohorts();
    const customers = await api.listCustomers({ limit: 1 });
    expect(customers.total).toBe(REAL.customers);
    expect(singleInvoiceShare ?? 0).toBeGreaterThan(0);
    expect(singleInvoiceShare ?? 1).toBeLessThan(1);
  });
});

describe('revenue', () => {
  it('draws the published projection and its empirical 80% band', async () => {
    const { points, bandSource, bandLabel, backtest, retired, projection, projectionPoints } =
      await api.getRevenue();

    // Twenty-five observed months plus the two months the projection reaches past them.
    expect(points).toHaveLength(REAL.months + 2);
    expect(projectionPoints).toHaveLength(3);

    const byMonth = new Map(points.map((p) => [p.month, p]));
    const december = byMonth.get('2011-12');
    // The partial December carries its observed value and its projected band at once.
    expect(december?.actual).not.toBeNull();
    expect(december?.estimate).toBeCloseTo(758_024.37, 2);
    expect(december?.lower).toBeCloseTo(639_719.44, 2);
    expect(december?.upper).toBeCloseTo(826_193.06, 2);

    const january = byMonth.get('2012-01');
    expect(january?.actual).toBeNull();
    expect(january?.estimate).toBeCloseTo(578_836.94, 2);
    expect(january?.lower).toBeCloseTo(454_152.21, 2);
    expect(january?.upper).toBeCloseTo(651_694.52, 2);

    const february = byMonth.get('2012-02');
    expect(february?.estimate).toBeCloseTo(499_447.9, 2);
    expect(february?.lower).toBeCloseTo(370_252.13, 2);
    expect(february?.upper).toBeCloseTo(580_436.64, 2);

    // The band is the winner's own backtest error, not a confidence interval.
    expect(bandSource).toMatch(/empirical 80% band/i);
    expect(bandLabel).toMatch(/80% empirical band/i);
    expect(backtest?.mape).toBeCloseTo(10.06, 2);
    expect(backtest?.months).toBe(24);
    expect(retired).toBeNull();
    expect(projection?.caveat).toMatch(/do not support a model that claims to know the next December/i);
  });

  it('keeps the partial month partial and does not scale it', async () => {
    const { points } = await api.getRevenue();
    const partial = points.filter((p) => p.partial);
    expect(partial).toHaveLength(1);
    expect(partial[0]?.month).toBe('2011-12');
    const total = points.reduce((sum, p) => sum + (p.actual ?? 0), 0);
    expect(Math.round(total * 100) / 100).toBe(REAL.netRevenue);
  });
});

describe('customers', () => {
  it('is a book, not a sample', async () => {
    const page = await api.listCustomers({ limit: 1 });
    expect(page.total).toBe(REAL.customers);
  });

  it('holds one source identity per account, because the source has one', async () => {
    const page = await api.listCustomers({ limit: 25 });
    for (const row of page.rows) {
      expect(row.identityStatus).toBe('single');
      expect(row.sourceKeys).toHaveLength(1);
      expect(row.value90).toBeNull();
      expect(row.pAlive).toBeNull();
    }
  });

  it('sums to the book total', async () => {
    const page = await api.listCustomers({ limit: 5_876 });
    const total = page.rows.reduce((sum, row) => sum + row.monetary, 0);
    expect(Math.round(total * 100) / 100).toBe(REAL.netRevenue);
  });

  it('recommends nothing it cannot back with a model', async () => {
    const page = await api.listCustomers({ limit: 3 });
    for (const row of page.rows) {
      const profile = await api.getCustomer(row.id);
      expect(profile.recommendedAction.expectedIncremental).toBeNull();
      expect(profile.recommendedAction.headline).toMatch(/no recommendation model/i);
      expect(profile.recommendedAction.because.length).toBeGreaterThan(0);
      // The dump carries no transaction lines, so the profile holds none and says so.
      expect(profile.transactions).toHaveLength(0);
      expect(profile.transactionTotal).toBe(0);
      expect(profile.identities).toHaveLength(1);
      // The value model is served, so these two are real numbers, and the recommendation is
      // still the honest "no recommendation model" one: a ranking signal is not a lift model.
      expect(profile.scores.value90).toBeNull();
      expect(profile.scores.pAlive).not.toBeNull();
      expect(profile.scores.expected90dValue).not.toBeNull();
      expect(profile.valueModel?.modelVersion).toBe('clv-bgnbd-gg-v1');
    }
  });
});

describe('value model', () => {
  it('scores customers and names the model, and is never summed into a headline', async () => {
    const page = await api.listCustomers({ limit: 25 });
    expect(page.rows.some((row) => row.expected90dValue !== null)).toBe(true);

    const first = page.rows[0];
    const profile = await api.getCustomer(first?.id ?? '');
    expect(profile.valueModel?.modelVersion).toBe('clv-bgnbd-gg-v1');
    expect(profile.scores.pAlive).not.toBeNull();

    const brief = await api.getExecutiveBrief();
    // The executive page names the model and its caveat. It carries no total expected value:
    // the model under-states level by 35.9%, so a sum would be a wrong number with a currency
    // sign in front of it.
    expect(brief.valueModel?.caveat).toMatch(/order customers, not to size a budget/i);
    expect(brief.revenueAtRisk).toBeNull();
  });
});

describe('audiences', () => {
  it('anchors every audience to a run and a rule version', async () => {
    const audiences = await api.listAudiences();
    expect(audiences.length).toBeGreaterThanOrEqual(2);
    for (const audience of audiences) {
      expect(audience.pinnedAsOf).toMatch(/^\d{4}-\d{2}-\d{2}$/);
      expect(audience.pinnedModelVersion?.length ?? 0).toBeGreaterThan(3);
      expect(audience.definition.rulesHash.length).toBeGreaterThanOrEqual(8);
    }
  });

  it('claims no drift it did not observe', async () => {
    const audiences = await api.listAudiences();
    for (const audience of audiences) {
      expect(audience.drift, audience.id).toBeNull();
      expect(audience.definitionMoved, audience.id).toBeNull();
    }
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
  it('reports the load it actually ran', async () => {
    const health = await api.getHealth();
    expect(health.lastScoringRun?.state).toBe('succeeded');
    expect(health.lastScoringRun?.finishedAt).toBeTruthy();
    // A published snapshot has no running clock: it reports the date it was taken and says no
    // age is measured, rather than printing an age that grows with the reader's calendar.
    expect(health.freshness?.mode).toBe('snapshot');
    expect(health.freshness?.hoursOld).toBeNull();
    expect(health.freshness?.state).toBe('not-published');
    expect(health.freshness?.asOf).toBe('2011-12-09');
    expect(health.checks).toHaveLength(16);
    expect(health.checks.every((c) => c.state === 'pass')).toBe(true);
    expect(health.runs.length).toBeGreaterThanOrEqual(2);
    expect(health.trustStatement.length).toBeGreaterThan(30);
  });

  it('publishes no drift and no learned model, and says so', async () => {
    const health = await api.getHealth();
    expect(health.drift).toHaveLength(0);
    expect(health.models).toHaveLength(0);
    expect(health.trustStatement).toMatch(/drift/i);
  });

  it('keeps a corrections table of what was published before', async () => {
    const health = await api.getHealth();
    expect(health.corrections.length).toBeGreaterThanOrEqual(2);
    for (const correction of health.corrections) {
      expect(correction.published).not.toBe(correction.corrected);
      expect(correction.why.length).toBeGreaterThan(20);
    }
  });

  it('logs nothing, because nobody has acted yet', async () => {
    const admin = await api.getAdmin();
    expect(admin.roles).toHaveLength(4);
    expect(admin.audit.total).toBe(0);
    expect(admin.audit.rows).toHaveLength(0);
    expect(admin.policies.length).toBeGreaterThan(1);
  });
});
