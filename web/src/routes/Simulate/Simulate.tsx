import { useEffect, useMemo, useState } from 'react';
import { api } from '@/api/client';
import type { CampaignAssumptions, CampaignScenario, RecommendedAction } from '@/api/contract';
import { useAsync } from '@/app/useAsync';
import { RouteFrame, RouteError, RouteLoading } from '@/components/RouteFrame/RouteFrame';
import { KeyValue, Note, Rule, Section, Signal } from '@/components/Primitives/Primitives';
import { count, dateOrUnknown, money, numberOrUnknown, percent } from '@/design/format';
import styles from '../routes.module.css';

const DEFAULTS: CampaignAssumptions = {
  reachRate: 0.62,
  baselineRate: 0.11,
  upliftLow: 0.04,
  upliftHigh: 0.09,
  upliftSource: 'Last four reactivation tests on comparable segments, 90-day window.',
  avgOrderValue: 412,
  costPerContact: 0.34,
};

/**
 * Campaign simulation.
 *
 * The audit's central criticism of the previous build was that it presented a
 * multiplication as a forecast. So this screen does four things a dashboard usually will
 * not:
 *
 * 1. Every assumption is on screen and editable, with the source of the uplift range
 *    stated. An assumption you cannot see is a hidden opinion.
 * 2. The naive multiplication is computed and shown next to the honest number, so the
 *    gap between "audience × conversion × order value" and "incremental revenue" is
 *    visible rather than argued about.
 * 3. The output is a range, and the range comes from the uplift range, not from a
 *    rounding choice.
 * 4. The caveats are part of the response, not a tooltip, and they sit above the number
 *    they qualify.
 */
type RichScenario = CampaignScenario & {
  assumptions: CampaignAssumptions;
  contacts: number;
  baselineRevenue: number;
  grossRevenue: number;
  incremental: { low: number; high: number };
  cost: number;
  returnOnCost: { low: number; high: number };
  naiveMultiplication: { size: number; rate: number; aov: number; result: number };
};

/**
 * The mock returns the whole breakdown; the service returns its own provenance instead.
 * This is the line between the two, and it is a fact about the response, not a preference.
 */
function isRichScenario(scenario: CampaignScenario): scenario is RichScenario {
  return (
    scenario.assumptions !== null &&
    scenario.incremental !== null &&
    scenario.incremental.low !== null &&
    scenario.incremental.high !== null &&
    scenario.returnOnCost !== null &&
    scenario.naiveMultiplication !== null &&
    scenario.contacts !== null &&
    scenario.baselineRevenue !== null &&
    scenario.grossRevenue !== null &&
    scenario.cost !== null
  );
}

export function SimulateRoute() {
  const audiences = useAsync(() => api.listAudiences(), []);
  const [audienceId, setAudienceId] = useState('');
  const [channel, setChannel] = useState<RecommendedAction['channel']>('email');
  const [assumptions, setAssumptions] = useState<CampaignAssumptions>(DEFAULTS);
  const [scenario, setScenario] = useState<CampaignScenario | null>(null);
  const [state, setState] = useState<'idle' | 'running' | 'error'>('idle');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const first = audiences.data?.[0];
    if (first && !audienceId) {
      setAudienceId(first.id);
      // A list row carries the size at the anchor. Revenue is only known on the detail view,
      // so the form's order value is left as it is rather than computed from a null.
      const revenue = first.revenue;
      if (revenue !== null) {
        setAssumptions((prev) => ({
          ...prev,
          avgOrderValue: Math.round(revenue / Math.max(1, first.size)),
        }));
      }
    }
  }, [audiences.data, audienceId]);

  const run = async () => {
    if (!audienceId) return;
    setState('running');
    setError(null);
    try {
      const result = await api.simulateCampaign({ audienceId, channel, assumptions });
      setScenario(result);
      setState('idle');
    } catch (cause) {
      setState('error');
      setError(cause instanceof Error ? cause.message : String(cause));
    }
  };

  // Two shapes come back from this call. The mock runs the form's assumptions and returns
  // the whole breakdown; the service runs its own uplift table and returns that instead. The
  // screen renders whichever it got and never fills the other's numbers.
  const rich: RichScenario | null = scenario !== null && isRichScenario(scenario) ? scenario : null;
  const live = scenario !== null && scenario.assumptions === null ? scenario : null;

  const gap = useMemo(() => {
    if (!rich) return null;
    const honestMid = (rich.incremental.low + rich.incremental.high) / 2;
    const naive = rich.naiveMultiplication.result;
    return { naive, honestMid, overstatement: naive - honestMid, factor: naive / Math.max(1, honestMid) };
  }, [rich]);

  const num = (key: keyof CampaignAssumptions, value: string) =>
    setAssumptions((prev) => ({ ...prev, [key]: Number(value) }));

  return (
    <RouteFrame
      kicker="SIMULATION"
      title="Campaign simulation"
      description={
        <>
          A model of what a campaign might return, with every input exposed. Nothing here is a
          promise, and the screen is built so that a reader cannot mistake it for one.
        </>
      }
      actions={
        <button
          type="button"
          className={styles.button}
          data-variant="primary"
          onClick={run}
          disabled={!audienceId || state === 'running'}
          data-testid="run-simulation"
        >
          {state === 'running' ? 'Running…' : 'Run simulation'}
        </button>
      }
    >
      {audiences.status === 'loading' && (
        <RouteLoading kicker="SIMULATION" title="Campaign simulation" shape="split" />
      )}
      {audiences.status === 'error' && audiences.error && (
        <RouteError
          kicker="SIMULATION"
          title="Campaign simulation"
          error={audiences.error}
          onRetry={audiences.reload}
        />
      )}
      {audiences.data && (
        <div className={styles.splitWide}>
          <div className={styles.stack}>
            <Section label="ASSUMPTIONS" title="The inputs, all of them">
              <div className={styles.stack}>
                <div className={styles.fields}>
                  <div className={styles.field}>
                    <label className={styles.fieldLabel} htmlFor="sim-audience">
                      Audience
                    </label>
                    <select
                      id="sim-audience"
                      className={styles.select}
                      value={audienceId}
                      onChange={(e) => setAudienceId(e.target.value)}
                      data-testid="sim-audience"
                    >
                      {audiences.data?.map((a) => (
                        <option key={a.id} value={a.id}>
                          {a.name} ({count(a.size)})
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className={styles.field}>
                    <label className={styles.fieldLabel} htmlFor="sim-channel">
                      Channel
                    </label>
                    <select
                      id="sim-channel"
                      className={styles.select}
                      value={channel}
                      onChange={(e) => setChannel(e.target.value as RecommendedAction['channel'])}
                      data-testid="sim-channel"
                    >
                      <option value="email">email</option>
                      <option value="paid-social">paid social</option>
                      <option value="direct-mail">direct mail</option>
                      <option value="none">no contact</option>
                    </select>
                  </div>
                  <div className={styles.field}>
                    <label className={styles.fieldLabel} htmlFor="sim-reach">
                      Reach rate
                    </label>
                    <input
                      id="sim-reach"
                      className={styles.input}
                      value={assumptions.reachRate}
                      onChange={(e) => num('reachRate', e.target.value)}
                      data-testid="sim-reach"
                    />
                  </div>
                  <div className={styles.field}>
                    <label className={styles.fieldLabel} htmlFor="sim-baseline">
                      Baseline reactivation
                    </label>
                    <input
                      id="sim-baseline"
                      className={styles.input}
                      value={assumptions.baselineRate}
                      onChange={(e) => num('baselineRate', e.target.value)}
                      data-testid="sim-baseline"
                    />
                  </div>
                  <div className={styles.field}>
                    <label className={styles.fieldLabel} htmlFor="sim-uplift-low">
                      Uplift low
                    </label>
                    <input
                      id="sim-uplift-low"
                      className={styles.input}
                      value={assumptions.upliftLow}
                      onChange={(e) => num('upliftLow', e.target.value)}
                      data-testid="sim-uplift-low"
                    />
                  </div>
                  <div className={styles.field}>
                    <label className={styles.fieldLabel} htmlFor="sim-uplift-high">
                      Uplift high
                    </label>
                    <input
                      id="sim-uplift-high"
                      className={styles.input}
                      value={assumptions.upliftHigh}
                      onChange={(e) => num('upliftHigh', e.target.value)}
                      data-testid="sim-uplift-high"
                    />
                  </div>
                  <div className={styles.field}>
                    <label className={styles.fieldLabel} htmlFor="sim-aov">
                      Average order value
                    </label>
                    <input
                      id="sim-aov"
                      className={styles.input}
                      value={assumptions.avgOrderValue}
                      onChange={(e) => num('avgOrderValue', e.target.value)}
                      data-testid="sim-aov"
                    />
                  </div>
                  <div className={styles.field}>
                    <label className={styles.fieldLabel} htmlFor="sim-cost">
                      Cost per contact
                    </label>
                    <input
                      id="sim-cost"
                      className={styles.input}
                      value={assumptions.costPerContact}
                      onChange={(e) => num('costPerContact', e.target.value)}
                      data-testid="sim-cost"
                    />
                  </div>
                </div>

                <div className={styles.field}>
                  <label className={styles.fieldLabel} htmlFor="sim-source">
                    Where the uplift range comes from
                  </label>
                  <input
                    id="sim-source"
                    className={styles.input}
                    value={assumptions.upliftSource}
                    onChange={(e) =>
                      setAssumptions((prev) => ({ ...prev, upliftSource: e.target.value }))
                    }
                    data-testid="sim-source"
                  />
                </div>

                <p className={styles.proseSm}>
                  Editing any of these changes the result, which is the point: an assumption that
                  cannot be challenged is a number pretending to be a fact. The source field is
                  required and is carried into the output, so a reader can see whether the uplift
                  came from a test or from someone's memory.
                </p>
              </div>
            </Section>

            {state === 'error' && error && (
              <Note title="The simulation did not run" tone="bad">
                {error}
              </Note>
            )}

            {live && (
              <>
                <Note title="This is an assumption, not a fitted model" tone="warn" testId="not-a-promise">
                  The service ran this scenario on a stated uplift table, not a trained response
                  model. The table, the factors and the formula are below, so the number can be
                  argued with rather than taken on trust.
                </Note>

                <div className={styles.figures}>
                  <div className={styles.figureItem}>
                    <span className={styles.figureLabel}>Audience</span>
                    <span className={styles.figureValue}>{count(live.audience.size)}</span>
                    <span className={styles.figureHint}>customers at the anchor</span>
                  </div>
                  <div className={styles.figureItem}>
                    <span className={styles.figureLabel}>Expected incremental</span>
                    <span className={styles.figureValue}>
                      {numberOrUnknown(live.pointEstimate, money)}
                    </span>
                    <span className={styles.figureHint}>
                      {live.incremental
                        ? `range ${numberOrUnknown(live.incremental.low, money)} - ${numberOrUnknown(live.incremental.high, money)}`
                        : 'no range published'}
                    </span>
                  </div>
                  <div className={styles.figureItem}>
                    <span className={styles.figureLabel}>Status</span>
                    <span className={styles.figureValue} data-size="sm">
                      {live.status}
                    </span>
                    <span className={styles.figureHint}>
                      {live.status === 'refused' ? 'the service declined to put a number on it' : 'a number was returned'}
                    </span>
                  </div>
                </div>

                {live.model && (
                  <Section label="THE MODEL" title={`Provenance: ${live.model.name}`} testId="model-provenance">
                    <div className={styles.stack}>
                      <KeyValue
                        dense
                        items={[
                          { label: 'Kind', value: live.model.kind },
                          { label: 'Confidence', value: live.model.confidence === null ? 'unknown' : String(live.model.confidence) },
                          {
                            label: 'Low factor',
                            value: live.model.lowFactor === null ? 'unknown' : String(live.model.lowFactor),
                          },
                          {
                            label: 'High factor',
                            value: live.model.highFactor === null ? 'unknown' : String(live.model.highFactor),
                          },
                          {
                            label: 'Calibration discount',
                            value:
                              live.model.calibrationDiscountPct === null
                                ? 'none'
                                : `${live.model.calibrationDiscountPct}%`,
                          },
                        ]}
                      />
                      {Object.keys(live.model.upliftTable).length > 0 && (
                        <div className={styles.stackTight}>
                          <span className={styles.figureLabel}>Uplift by channel</span>
                          {Object.entries(live.model.upliftTable).map(([name, value]) => (
                            <span key={name} className={styles.numeric}>
                              {name} {percent(value)}
                            </span>
                          ))}
                        </div>
                      )}
                      {live.model.formula && <p className={styles.prose}>{live.model.formula}</p>}
                    </div>
                  </Section>
                )}
              </>
            )}

            {rich && (
              <>
                <Note title="Model output, not a forecast" tone="warn" testId="not-a-promise">
                  This is a scenario under the assumptions above. It has no backtest behind it at
                  this audience size, and it should not be entered into a plan as a committed
                  number. The range is the honest part; the midpoint is arithmetic.
                </Note>

                <div className={styles.figures}>
                  <div className={styles.figureItem}>
                    <span className={styles.figureLabel}>Contacts</span>
                    <span className={styles.figureValue}>{count(rich.contacts)}</span>
                    <span className={styles.figureHint}>
                      of {count(rich.audience.size)} at {percent(assumptions.reachRate)} reach
                    </span>
                  </div>
                  <div className={styles.figureItem}>
                    <span className={styles.figureLabel}>Incremental revenue</span>
                    <span className={styles.figureValue}>
                      {money(rich.incremental.low)} – {money(rich.incremental.high)}
                    </span>
                    <span className={styles.figureHint}>the decision number</span>
                  </div>
                  <div className={styles.figureItem}>
                    <span className={styles.figureLabel}>Cost</span>
                    <span className={styles.figureValue}>{money(rich.cost)}</span>
                    <span className={styles.figureHint}>
                      return {money(rich.returnOnCost.low)} – {money(rich.returnOnCost.high)}
                    </span>
                  </div>
                  <div className={styles.figureItem}>
                    <span className={styles.figureLabel}>Baseline, no contact</span>
                    <span className={styles.figureValue}>{money(rich.baselineRevenue)}</span>
                    <span className={styles.figureHint}>what they would spend anyway</span>
                  </div>
                </div>

                <Section
                  label="THE NUMBER TO DISTRUST"
                  title="Naive multiplication, beside the honest one"
                  testId="naive-vs-honest"
                >
                  <div className={styles.stack}>
                    <table className={styles.numeric} style={{ width: '100%', borderCollapse: 'collapse', fontSize: 'var(--p-text-2xs)' }}>
                      <caption className={styles.srOnly}>Naive multiplication against incremental revenue</caption>
                      <thead>
                        <tr>
                          <th scope="col" style={{ textAlign: 'left', borderBottom: 'var(--p-rule-hair) solid var(--s-rule-strong)', padding: 'var(--p-space-2) 0', color: 'var(--s-ink-quaternary)', textTransform: 'uppercase', letterSpacing: 'var(--p-track-wide)', fontWeight: 'var(--p-regular, 400)' }}>
                            Method
                          </th>
                          <th scope="col" style={{ textAlign: 'right', borderBottom: 'var(--p-rule-hair) solid var(--s-rule-strong)', padding: 'var(--p-space-2) 0', color: 'var(--s-ink-quaternary)', textTransform: 'uppercase', letterSpacing: 'var(--p-track-wide)', fontWeight: 'var(--p-regular, 400)' }}>
                            Result
                          </th>
                          <th scope="col" style={{ textAlign: 'left', borderBottom: 'var(--p-rule-hair) solid var(--s-rule-strong)', padding: 'var(--p-space-2) 0 var(--p-space-2) var(--p-space-5)', color: 'var(--s-ink-quaternary)', textTransform: 'uppercase', letterSpacing: 'var(--p-track-wide)', fontWeight: 'var(--p-regular, 400)' }}>
                            What it is
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr>
                          <th scope="row" style={{ textAlign: 'left', padding: 'var(--p-space-3) 0', fontWeight: 'var(--p-regular, 400)' }}>
                            {count(rich.naiveMultiplication.size)} × {percent(rich.naiveMultiplication.rate)} ×{' '}
                            {money(rich.naiveMultiplication.aov)}
                          </th>
                          <td style={{ textAlign: 'right', color: 'var(--s-bad)' }}>
                            {money(rich.naiveMultiplication.result)}
                          </td>
                          <td style={{ padding: 'var(--p-space-3) 0 var(--p-space-3) var(--p-space-5)', color: 'var(--s-ink-tertiary)' }}>
                            Every conversion credited as new, nobody already buying
                          </td>
                        </tr>
                        <tr>
                          <th scope="row" style={{ textAlign: 'left', padding: 'var(--p-space-3) 0', fontWeight: 'var(--p-regular, 400)' }}>
                            Incremental, low to high
                          </th>
                          <td style={{ textAlign: 'right', color: 'var(--s-ink)' }}>
                            {money(rich.incremental.low)} – {money(rich.incremental.high)}
                          </td>
                          <td style={{ padding: 'var(--p-space-3) 0 var(--p-space-3) var(--p-space-5)', color: 'var(--s-ink-tertiary)' }}>
                            Lift over baseline, at the stated priors
                          </td>
                        </tr>
                      </tbody>
                    </table>
                    {gap && (
                      <p className={styles.prose}>
                        The multiplication overstates incremental revenue by {money(gap.overstatement)},
                        about {gap.factor.toFixed(1)}×. It is on this screen for the same reason a
                        receipt is: so nobody has to take the difference on trust.
                      </p>
                    )}
                  </div>
                </Section>
              </>
            )}
          </div>

          <div className={styles.aside}>
            <div className={styles.asideBlock}>
              <span className={styles.asideTitle}>Caveats carried by the response</span>
              {scenario ? (
                <ul className={styles.bullets} data-testid="caveats">
                  {scenario.caveats.map((caveat) => (
                    <li key={caveat}>{caveat}</li>
                  ))}
                </ul>
              ) : (
                <p className={styles.proseSm}>
                  Run a simulation to see the caveats the model attaches to its own output. They are
                  generated with the numbers, not written here in advance, so they say something
                  about this scenario rather than about simulations in general.
                </p>
              )}
            </div>

            {scenario && (
              <>
                <div className={styles.asideBlock}>
                  <span className={styles.asideTitle}>Provenance</span>
                  <KeyValue
                    dense
                    items={[
                      { label: 'Scored as of', value: dateOrUnknown(scenario.basis.asOf) },
                      { label: 'Model', value: scenario.basis.modelVersion },
                      { label: 'Features', value: scenario.basis.featureSetVersion },
                      { label: 'Run', value: scenario.basis.runId },
                    ]}
                  />
                  {scenario.basis.stale && (
                    <Signal tone="warn" compact>
                      scores past freshness window
                    </Signal>
                  )}
                </div>

                <div className={styles.asideBlock}>
                  <span className={styles.asideTitle}>Gross against incremental</span>
                  <KeyValue
                    dense
                    items={[
                      {
                        label: 'Gross if all convert',
                        value: scenario.grossRevenue === null ? 'not published' : money(scenario.grossRevenue),
                      },
                      {
                        label: 'Already buying',
                        value:
                          scenario.baselineRevenue === null ? 'not published' : money(scenario.baselineRevenue),
                      },
                      {
                        label: 'Incremental',
                        value: scenario.incremental
                          ? `${numberOrUnknown(scenario.incremental.low, money)} - ${numberOrUnknown(
                              scenario.incremental.high,
                              money,
                            )}`
                          : 'not published',
                      },
                    ]}
                  />
                  <p className={styles.proseSm}>
                    Gross revenue is not wrong, it is just not the decision. A campaign that is
                    credited with revenue the audience would have produced without it is a campaign
                    that cannot be evaluated.
                  </p>
                </div>
              </>
            )}

            <Rule />
            <div className={styles.asideBlock}>
              <span className={styles.asideTitle}>How to argue with this screen</span>
              <p className={styles.proseSm}>
                Change the uplift range to zero and the incremental revenue collapses to the
                baseline: that is the null hypothesis, and it should look unimpressive. If a plan
                only works at the top of the range, the plan is a bet on the range.
              </p>
            </div>
          </div>
        </div>
      )}
    </RouteFrame>
  );
}
