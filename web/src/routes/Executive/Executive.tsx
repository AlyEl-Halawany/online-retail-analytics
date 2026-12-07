import { api } from '@/api/client';
import { useAsync } from '@/app/useAsync';
import { RouteFrame, RouteError, RouteLoading } from '@/components/RouteFrame/RouteFrame';
import { KeyValue, Note, Rule, Section, Signal } from '@/components/Primitives/Primitives';
import { Table, type Column } from '@/components/Table/Table';
import { RevenueChart } from '@/charts/RevenueChart';
import type { BudgetLine } from '@/api/contract';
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
          <div className={styles.figures}>
            <div className={styles.figureItem}>
              <span className={styles.figureLabel}>Budget under discussion</span>
              <span className={styles.figureValue}>{numberOrUnknown(brief.data.budget, money)}</span>
              <span className={styles.figureHint}>this month, retention only</span>
            </div>
            <div className={styles.figureItem}>
              <span className={styles.figureLabel}>Revenue at risk, 90 days</span>
              <span className={styles.figureValue}>{numberOrUnknown(brief.data.revenueAtRisk, money)}</span>
              <span className={styles.figureHint}>if nothing is done</span>
            </div>
            <div className={styles.figureItem}>
              <span className={styles.figureLabel}>Proposed spend</span>
              <span className={styles.figureValue}>
                {numberOrUnknown(
                  brief.data.lines.reduce<number | null>(
                    (sum, line) => (sum === null || line.proposedSpend === null ? sum : sum + line.proposedSpend),
                    brief.data.lines.length === 0 ? 0 : null,
                  ),
                  money,
                )}
              </span>
              <span className={styles.figureHint}>across {brief.data.lines.length} levers</span>
            </div>
            <div className={styles.figureItem}>
              <span className={styles.figureLabel}>Incremental, total range</span>
              <span className={styles.figureValue} data-size="sm">
                {numberOrUnknown(
                  brief.data.lines.reduce<number | null>(
                    (sum, line) =>
                      sum === null || line.incremental === null || line.incremental.low === null
                        ? sum
                        : sum + line.incremental.low,
                    brief.data.lines.length === 0 ? 0 : null,
                  ),
                  money,
                )}{' '}
                -{' '}
                {numberOrUnknown(
                  brief.data.lines.reduce<number | null>(
                    (sum, line) =>
                      sum === null || line.incremental === null || line.incremental.high === null
                        ? sum
                        : sum + line.incremental.high,
                    brief.data.lines.length === 0 ? 0 : null,
                  ),
                  money,
                )}
              </span>
              <span className={styles.figureHint}>not a sum of independent bets</span>
            </div>
          </div>

          <Section
            label="THE PROJECTION"
            title={brief.data.forecast.label ? `Forecast: ${brief.data.forecast.label}` : 'Forecast'}
            testId="projection"
          >
            {brief.data.forecast.available ? (
              <div className={styles.stackTight}>
                <span className={styles.figureValue}>
                  {numberOrUnknown(brief.data.forecast.value, money)}
                </span>
                <span className={styles.figureHint}>
                  range {numberOrUnknown(brief.data.forecast.low, money)} to{' '}
                  {numberOrUnknown(brief.data.forecast.high, money)} across{' '}
                  {numberOrUnknown(brief.data.forecast.runsConsidered, count)} runs
                </span>
                {brief.data.forecast.method && (
                  <p className={styles.proseSm}>{brief.data.forecast.method}</p>
                )}
                {brief.data.forecast.caveat && (
                  <Note title="What this projection is not" tone="warn">
                    {brief.data.forecast.caveat}
                  </Note>
                )}
              </div>
            ) : (
              <Note title="No projection" tone="warn">
                {brief.data.forecast.caveat ??
                  'The service did not project from this many runs, and it says so rather than printing a number.'}
              </Note>
            )}
          </Section>

          <Table
            columns={columns}
            rows={brief.data.lines}
            getRowId={(line) => line.id}
            rowTestId={(line) => `budget-row-${line.id}`}
            caption="Proposed budget lines with incremental ranges and sensitivity"
            ariaLabel="Budget allocation"
            testId="budget-table"
          />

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

              <Rule />
              <div className={styles.asideBlock}>
                <span className={styles.asideTitle}>Reading the efficiency column</span>
                <p className={styles.proseSm}>
                  Per-pound return is incremental revenue divided by proposed spend, at the same
                  priors the simulator uses. Two lines are not additive: mailing both audiences
                  reaches some of the same people, and the ranges above are per-line, not for the
                  portfolio.
                </p>
              </div>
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
