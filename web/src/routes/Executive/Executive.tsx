import { api } from '@/api/client';
import { useAsync } from '@/app/useAsync';
import { RouteFrame, RouteError, RouteLoading } from '@/components/RouteFrame/RouteFrame';
import { KeyValue, Note, Rule, Section, Signal } from '@/components/Primitives/Primitives';
import { Table, type Column } from '@/components/Table/Table';
import { RevenueChart } from '@/charts/RevenueChart';
import type { BudgetLine, ForecastCandidate, ForecastPoint } from '@/api/contract';
import { count, money, numberOrUnknown } from '@/design/format';
import styles from '../routes.module.css';

/**
 * Executive view.
 *
 * One question: where does retention money go this month. The numbers and the assumptions
 * that produced them are on the same screen, and so is what the numbers do not support,
 * because an executive who leaves with a number and no priors will repeat it in a meeting
 * where nobody can correct it.
 */
export function ExecutiveRoute() {
  const brief = useAsync(() => api.getExecutiveBrief(), []);
  const revenue = useAsync(() => api.getRevenue(), []);

  const columns: Column<BudgetLine>[] = [
    {
      key: 'lever',
      label: 'Lever',
      width: 'minmax(0, 1.4fr)',
      render: (line) => (
        <span className={styles.stackTight}>
          <span>{line.lever}</span>
          <span className={styles.rowMeta}>{line.audienceName}</span>
        </span>
      ),
    },
    {
      key: 'reach',
      label: 'Reachable',
      numeric: true,
      render: (line) => numberOrUnknown(line.reachable, count),
    },
    {
      key: 'spend',
      label: 'Proposed spend',
      numeric: true,
      render: (line) => numberOrUnknown(line.proposedSpend, money),
    },
    {
      key: 'incremental',
      label: 'Incremental',
      numeric: true,
      render: (line) =>
        line.incremental
          ? `${numberOrUnknown(line.incremental.low, money)} - ${numberOrUnknown(line.incremental.high, money)}`
          : 'not published',
    },
    {
      key: 'efficiency',
      label: 'Per £1 spent',
      numeric: true,
      render: (line) =>
        line.efficiency ? (
          <span>
            {numberOrUnknown(line.efficiency.low, money)} - {numberOrUnknown(line.efficiency.high, money)}
          </span>
        ) : (
          <span>not published</span>
        ),
    },
    {
      key: 'confidence',
      label: 'Confidence',
      render: (line) => (
        <Signal
          tone={line.confidence === 'high' ? 'good' : line.confidence === 'medium' ? 'warn' : 'bad'}
          compact
        >
          {line.confidence}
        </Signal>
      ),
    },
    {
      key: 'sensitivity',
      label: 'Most sensitive to',
      wrap: true,
      render: (line) => <span className={styles.muted}>{line.sensitivity}</span>,
    },
  ];

  const pointColumns: Column<ForecastPoint>[] = [
    { key: 'month', label: 'Month', render: (p) => forecastMonth(p.targetMonth) },
    { key: 'point', label: 'Projection', numeric: true, render: (p) => money(p.point) },
    {
      key: 'band',
      label: '80% band',
      numeric: true,
      render: (p) => `${money(p.low80)} to ${money(p.high80)}`,
    },
    { key: 'horizon', label: 'Horizon', numeric: true, render: (p) => `h${p.horizon}` },
  ];

  const candidateColumns: Column<ForecastCandidate>[] = [
    {
      key: 'model',
      label: 'Candidate',
      width: 'minmax(0, 1fr)',
      render: (c) => (
        <span className={styles.stackTight}>
          <span>{c.model.replace(/_/g, ' ')}</span>
          <span className={styles.rowMeta}>{c.specification}</span>
          <span className={styles.rowMeta}>{c.verdict}</span>
        </span>
      ),
    },
    {
      key: 'mae',
      label: 'MAE',
      numeric: true,
      width: '110px',
      render: (c) =>
        c.mae === null ? (
          <span title="Scored on one origin, not the rolling-origin backtest, so it has no MAE in that table">
            not comparable
          </span>
        ) : (
          money(c.mae)
        ),
    },
    {
      key: 'mape',
      label: 'MAPE',
      numeric: true,
      width: '90px',
      render: (c) => (c.mape === null ? 'n/a' : `${c.mape.toFixed(1)}%`),
    },
  ];

  return (
    <RouteFrame
      kicker="EXECUTIVE"
      title="Where the retention budget goes"
      description={
        brief.data ? (
          <>{brief.data.headline}</>
        ) : (
          <>A monthly recommendation with its priors attached.</>
        )
      }
      meta={
        brief.data && (
          <KeyValue
            dense
            items={[
              { label: 'Month', value: brief.data.month },
              { label: 'Scored as of', value: brief.data.basis.asOf },
              { label: 'Model', value: brief.data.basis.modelVersion },
            ]}
          />
        )
      }
    >
      {brief.status === 'loading' && (
        <RouteLoading kicker="EXECUTIVE" title="Budget brief" shape="brief" />
      )}
      {brief.status === 'error' && brief.error && (
        <RouteError kicker="EXECUTIVE" title="Budget brief" error={brief.error} onRetry={brief.reload} />
      )}
      {brief.data && (
        <div className={styles.stack}>
          {brief.data.warnings.length > 0 && (
            <Note title="What this response cannot compare" tone="info" testId="brief-warnings">
              {brief.data.warnings.join(' ')}
            </Note>
          )}

          <div className="pbi-kpi-row">
            <div className="pbi-kpi">
              <span className="pbi-kpi-label">At Risk segment, net revenue</span>
              <span className="pbi-kpi-value">
                {numberOrUnknown(brief.data.atRisk?.net ?? null, money)}
              </span>
              <span className="pbi-kpi-hint">
                {brief.data.atRisk
                  ? `${count(brief.data.atRisk.customers)} customers, whole window`
                  : 'no segment revenue published'}{' '}
                · the segment's own revenue, not a computed risk figure
              </span>
            </div>
            <div className="pbi-kpi">
              <span className="pbi-kpi-label">Incremental, planning range</span>
              <span className="pbi-kpi-value" data-size="sm">
                {numberOrUnknown(brief.data.simulation?.low ?? null, money)} -{' '}
                {numberOrUnknown(brief.data.simulation?.high ?? null, money)}
              </span>
              <span className="pbi-kpi-hint">
                from{' '}
                {brief.data.simulation?.assumptionVersion ?? 'an assumption table it does not name'}{' '}
                · expected{' '}
                {numberOrUnknown(brief.data.simulation?.expected ?? null, money)} · confidence{' '}
                {brief.data.simulation?.confidence ?? 'not published'}
              </span>
            </div>
          </div>

          {brief.data.simulation?.warnings.map((warning) => (
            <Note key={warning} title="About the incremental range" tone="warn" testId="simulation-warning">
              {warning}
            </Note>
          ))}

          {brief.data.valueModel && (
            <p className={styles.proseSm} data-testid="value-model">
              {brief.data.valueModel.model} {brief.data.valueModel.modelVersion} scores expected
              90-day value per customer. {brief.data.valueModel.caveat}
            </p>
          )}

          <p className={styles.proseSm} data-testid="no-budget">
            No budget is set for this month and nothing on this page proposes spend. The service
            publishes neither, so the two tiles that used to stand here are gone rather than
            filled from the planning projection beside them.
          </p>

          <Section
            label="THE PROJECTION"
            title={
              brief.data.forecast.published?.available
                ? `Next three months, ${brief.data.forecast.published.model.replace(/_/g, ' ')}`
                : 'Forecast'
            }
            testId="projection"
          >
            {brief.data.forecast.published?.available ? (
              <div className={styles.stackTight} data-testid="projection-published">
                <span className="pbi-kpi-value">
                  {numberOrUnknown(brief.data.forecast.value, money)}
                </span>
                <span className="pbi-kpi-hint">
                  {forecastMonth(brief.data.forecast.published.points[0]?.targetMonth ?? '')} · 80%
                  empirical band {numberOrUnknown(brief.data.forecast.low, money)} to{' '}
                  {numberOrUnknown(brief.data.forecast.high, money)}
                </span>
                <p className={styles.proseSm} data-testid="forecast-meta">
                  {brief.data.forecast.published.model} {brief.data.forecast.published.modelVersion}{' '}
                  · trained on {count(brief.data.forecast.published.trainingWindow.completeMonths)}{' '}
                  complete months (
                  {brief.data.forecast.published.trainingWindow.start.slice(0, 7)} to{' '}
                  {brief.data.forecast.published.trainingWindow.end.slice(0, 7)}) ·{' '}
                  {numberOrUnknown(brief.data.forecast.published.backtest?.origins ?? null, count)} origin-horizon
                  pairs · MAE {numberOrUnknown(brief.data.forecast.published.backtest?.mae ?? null, money)} · MAPE{' '}
                  {brief.data.forecast.published.backtest
                    ? `${brief.data.forecast.published.backtest.mape.toFixed(1)}%`
                    : 'not published'}
                </p>
                <p className={styles.proseSm}>{brief.data.forecast.published.intervalMethod}</p>
              </div>
            ) : (
              <Note title="No projection" tone="warn">
                {brief.data.forecast.caveat ??
                  'The service published no forecast for this date, and it says so rather than printing a number.'}
              </Note>
            )}
          </Section>

          {brief.data.forecast.published?.available && (
            <>
              <Table
                columns={pointColumns}
                rows={brief.data.forecast.published.points}
                getRowId={(p) => `h${p.horizon}`}
                rowTestId={(p) => `forecast-row-h${p.horizon}`}
                caption="Point projection and 80% empirical band, by horizon"
                ariaLabel="Forecast points"
                testId="forecast-table"
              />

              <Note title="What this projection is not" tone="warn" testId="forecast-caveat">
                {brief.data.forecast.published.caveat}
              </Note>

              <Section
                label="THE CANDIDATES"
                title="The model that won, and the ones that lost"
                testId="forecast-candidates"
              >
                <p className={styles.proseSm}>
                  {brief.data.forecast.published.backtest?.method ??
                    'The backtest method is not published.'}
                </p>
                <Table
                  columns={candidateColumns}
                  rows={brief.data.forecast.published.rejected}
                  getRowId={(c) => c.model}
                  rowTestId={(c) => `candidate-row-${c.model}`}
                  caption="Rejected forecast candidates with their own backtest errors"
                  ariaLabel="Forecast candidates"
                  testId="candidate-table"
                />
              </Section>
            </>
          )}

          {brief.data.lines.length > 0 && (
            <Table
              columns={columns}
              rows={brief.data.lines}
              getRowId={(line) => line.id}
              rowTestId={(line) => `budget-row-${line.id}`}
              caption="Proposed budget lines with incremental ranges and sensitivity"
              ariaLabel="Budget allocation"
              testId="budget-table"
            />
          )}

          <div className={styles.split}>
            <div className={styles.stack}>
              <Section label="REVENUE" title="The history this month sits on">
                {revenue.status === 'loading' && (
                  <RouteLoading kicker="EXECUTIVE" title="Revenue" shape="chart" />
                )}
                {revenue.status === 'error' && revenue.error && (
                  <RouteError kicker="EXECUTIVE" title="Revenue" error={revenue.error} onRetry={revenue.reload} />
                )}
                {revenue.data && <RevenueChart data={revenue.data} />}
              </Section>
            </div>

            <div className={styles.aside}>
              <div className={styles.asideBlock}>
                <span className={styles.asideTitle}>What these numbers do not support</span>
                <ul className={styles.bullets} data-testid="not-supported">
                  {brief.data.notSupported.map((limit) => (
                    <li key={limit}>{limit}</li>
                  ))}
                </ul>
              </div>

              <div className={styles.asideBlock}>
                <span className={styles.asideTitle}>Why each line is here</span>
                <ul className={styles.rows}>
                  {brief.data.lines.map((line) => (
                    <li
                      key={line.id}
                      className={styles.row}
                      style={{ gridTemplateColumns: '1fr', padding: 'var(--p-space-3) 0' }}
                    >
                      <span className={styles.rowMain}>
                        <span className={styles.rowTitle}>{line.lever}</span>
                        <span className={styles.rowMeta}>{line.rationale}</span>
                      </span>
                    </li>
                  ))}
                </ul>
              </div>

              {brief.data.lines.length > 0 && (
                <>
                  <Rule />
                  <div className={styles.asideBlock}>
                    <span className={styles.asideTitle}>Reading the efficiency column</span>
                    <p className={styles.proseSm}>
                      Per-pound return is incremental revenue divided by proposed spend, at the
                      same priors the simulator uses. Two lines are not additive: mailing both
                      audiences reaches some of the same people, and the ranges above are per-line,
                      not for the portfolio.
                    </p>
                  </div>
                </>
              )}
            </div>
          </div>

          {brief.data.basis.stale && (
            <Note title="These figures are from a stale scoring run" tone="warn">
              {brief.data.basis.fallback?.label ??
                'The model is past its freshness window, so segments fell back to rules.'}{' '}
              The allocation below is still directionally useful and should not be quoted as a
              forecast until the next run lands.
            </Note>
          )}
        </div>
      )}
    </RouteFrame>
  );
}

/** Month label for a forecast row, from the month key the read model publishes. */
function forecastMonth(month: string): string {
  const NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const [year, index] = month.split('-');
  if (!year || !index) return month;
  return `${NAMES[Number(index) - 1] ?? ''} ${year}`;
}
