import { api } from '@/api/client';
import { useAsync } from '@/app/useAsync';
import { RouteFrame, RouteError, RouteLoading } from '@/components/RouteFrame/RouteFrame';
import { KeyValue, Note, Rule, Section, Signal } from '@/components/Primitives/Primitives';
import { Table, type Column } from '@/components/Table/Table';
import type { CheckState, Correction, DriftSignal, JobRun, QualityCheck } from '@/api/contract';
import { count, date, dateOrUnknown, dateTime, hoursAgo, money, numberOrUnknown, percent } from '@/design/format';
import styles from '../routes.module.css';

const TONE: Record<CheckState, 'good' | 'warn' | 'bad' | 'idle'> = {
  pass: 'good',
  warn: 'warn',
  fail: 'bad',
  unknown: 'idle',
};

/**
 * Data and model health.
 *
 * This is the screen whose job is to tell a user whether to trust everything else. So it
 * leads with the last successful scoring run and its age, not with an uptime percentage,
 * and it keeps a corrections table of numbers the previous build published beside what
 * the rebuild computes. A platform that cannot show its own corrections will make the
 * same mistake twice.
 */
export function HealthRoute() {
  const health = useAsync(() => api.getHealth(), []);

  const runColumns: Column<JobRun>[] = [
    { key: 'job', label: 'Job', render: (r) => r.job },
    { key: 'partition', label: 'Partition', render: (r) => r.partition ?? '—' },
    { key: 'state', label: 'State', render: (r) => <Signal tone={r.state === 'succeeded' ? 'good' : r.state === 'failed' ? 'bad' : 'idle'} compact>{r.state}</Signal> },
    { key: 'started', label: 'Started', render: (r) => dateTime(r.startedAt) },
    { key: 'finished', label: 'Finished', render: (r) => (r.finishedAt ? dateTime(r.finishedAt) : '—') },
    { key: 'rowsIn', label: 'In', numeric: true, render: (r) => count(r.rowsIn) },
    { key: 'rowsOut', label: 'Out', numeric: true, render: (r) => count(r.rowsOut) },
    { key: 'attempt', label: 'Attempt', numeric: true, render: (r) => String(r.attempt) },
    {
      key: 'rerun',
      label: 'Rerun',
      render: (r) => <span className={styles.numeric}>{r.rerunCommand ?? '—'}</span>,
    },
  ];

  const driftColumns: Column<DriftSignal>[] = [
    { key: 'feature', label: 'Feature', render: (d) => d.feature },
    { key: 'kind', label: 'Kind', render: (d) => d.kind },
    { key: 'psi', label: 'PSI', numeric: true, render: (d) => d.psi.toFixed(3) },
    { key: 'threshold', label: 'Threshold', numeric: true, render: (d) => d.threshold.toFixed(2) },
    { key: 'state', label: 'State', render: (d) => <Signal tone={TONE[d.state]} compact>{d.state}</Signal> },
    { key: 'detail', label: 'What moved', wrap: true, render: (d) => <span className={styles.muted}>{d.detail}</span> },
  ];

  const checkColumns: Column<QualityCheck>[] = [
    { key: 'name', label: 'Check', width: 'minmax(0, 1.3fr)', render: (c) => c.name },
    { key: 'what', label: 'What it asserts', wrap: true, render: (c) => <span className={styles.muted}>{c.what}</span> },
    { key: 'observed', label: 'Observed', numeric: true, render: (c) => c.observed },
    { key: 'expected', label: 'Expected', numeric: true, render: (c) => c.expected },
    { key: 'rows', label: 'Rows affected', numeric: true, render: (c) => numberOrUnknown(c.rowsAffected, count) },
    { key: 'state', label: 'State', render: (c) => <Signal tone={TONE[c.state]} compact>{c.state}</Signal> },
    { key: 'lastRun', label: 'Last run', render: (c) => dateTime(c.lastRunAt) },
  ];

  const correctionColumns: Column<Correction>[] = [
    { key: 'claim', label: 'Claim', width: 'minmax(0, 1.2fr)', render: (c) => c.claim },
    { key: 'published', label: 'Published before', numeric: true, render: (c) => <span className={styles.deltaDown}>{c.published}</span> },
    { key: 'corrected', label: 'Corrected', numeric: true, render: (c) => <span className={styles.deltaUp}>{c.corrected}</span> },
    { key: 'why', label: 'Why it was wrong', wrap: true, render: (c) => <span className={styles.muted}>{c.why}</span> },
  ];

  return (
    <RouteFrame
      kicker="HEALTH"
      title="Data and model health"
      description={
        <>
          Whether the numbers elsewhere in this product can be trusted, stated in the order a
          reader needs it: when scoring last succeeded, how old the scores are, what moved, and
          what is broken.
        </>
      }
      meta={
        health.data && (
          <KeyValue
            dense
            items={[
              { label: 'Scores as of', value: dateOrUnknown(health.data.basis.asOf) },
              { label: 'Model', value: health.data.basis.modelVersion },
              { label: 'Run', value: health.data.basis.runId },
            ]}
          />
        )
      }
    >
      {health.status === 'loading' && (
        <RouteLoading kicker="HEALTH" title="Data and model health" shape="list" rows={8} />
      )}
      {health.status === 'error' && health.error && (
        <RouteError kicker="HEALTH" title="Data and model health" error={health.error} onRetry={health.reload} />
      )}
      {health.data && (
        <div className={styles.stack}>
          <div className="pbi-kpi-row">
            <div className="pbi-kpi">
              <span className="pbi-kpi-label">Score freshness</span>
              {health.data.freshness?.mode === 'snapshot' ? (
                <>
                  <span className="pbi-kpi-value" data-size="sm">
                    {date(health.data.freshness.asOf)}
                  </span>
                  <span className="pbi-kpi-hint" data-testid="freshness-snapshot">
                    fixed snapshot, one load · no live age published
                  </span>
                </>
              ) : (
                <>
                  <span className="pbi-kpi-value">
                    {health.data.freshness?.hoursOld != null
                      ? hoursAgo(health.data.freshness.hoursOld)
                      : 'unknown'}
                  </span>
                  <span className="pbi-kpi-hint">
                    {health.data.freshness ? (
                      <>
                        service level {health.data.freshness.slaHours ?? 0}h ·{' '}
                        <Signal
                          tone={
                            health.data.freshness.state === 'fresh'
                              ? 'good'
                              : health.data.freshness.state === 'late'
                                ? 'warn'
                                : 'bad'
                          }
                          compact
                        >
                          {health.data.freshness.state}
                        </Signal>
                      </>
                    ) : (
                      'the service reported no dataset'
                    )}
                  </span>
                </>
              )}
            </div>
            <div className="pbi-kpi">
              <span className="pbi-kpi-label">Last successful scoring run</span>
              <span className="pbi-kpi-value" data-size="sm">
                {health.data.lastScoringRun
                  ? dateTime(
                      health.data.lastScoringRun.finishedAt ?? health.data.lastScoringRun.startedAt,
                    )
                  : 'never'}
              </span>
              <span className="pbi-kpi-hint">
                {health.data.lastScoringRun
                  ? `${count(health.data.lastScoringRun.rowsOut)} customers scored`
                  : 'no scoring run recorded'}
              </span>
            </div>
            <div className="pbi-kpi">
              <span className="pbi-kpi-label">Quality checks failing</span>
              <span className="pbi-kpi-value">
                {count(health.data.checks.filter((c) => c.state === 'fail').length)}
              </span>
              <span className="pbi-kpi-hint">
                {count(health.data.checks.filter((c) => c.state === 'warn').length)} warning
              </span>
            </div>
            <div className="pbi-kpi">
              <span className="pbi-kpi-label">Drift signals</span>
              {health.data.drift.length === 0 ? (
                <>
                  <span className="pbi-kpi-value" data-size="sm">
                    not published
                  </span>
                  <span className="pbi-kpi-hint" data-testid="drift-not-published">
                    not computed in this snapshot · absent, not zero
                  </span>
                </>
              ) : (
                <>
                  <span className="pbi-kpi-value">
                    {count(health.data.drift.filter((d) => d.state !== 'pass').length)}
                  </span>
                  <span className="pbi-kpi-hint">features past PSI threshold</span>
                </>
              )}
            </div>
          </div>

          <Note
            title="What this screen is telling you"
            tone={health.data.basis.stale ? 'warn' : 'good'}
            testId="trust-statement"
          >
            {health.data.trustStatement}
          </Note>

          <div className={styles.split}>
            <Section label="RUNS" title="Scoring and load history" testId="runs-section">
              <div className={styles.stack}>
                <Table
                  columns={runColumns}
                  rows={health.data.runs}
                  getRowId={(r) => r.id}
                  rowTestId={(r) => `run-row-${r.id}`}
                  caption="Job runs with rows in, rows out and the command to rerun the partition"
                  dense
                  testId="runs-table"
                />
                <p className={styles.proseSm}>
                  The rerun command is on the row because "which command fixes this partition" is the
                  question an on-call engineer asks first, and a runbook link that is three clicks
                  away at 3am is not a runbook.
                </p>
              </div>
            </Section>

            <div className={styles.aside}>
              <div className={styles.asideBlock}>
                <span className={styles.asideTitle}>Models</span>
                <ul className={styles.rows}>
                  {health.data.models.map((model) => (
                    <li
                      key={model.version}
                      className={styles.row}
                      style={{ gridTemplateColumns: '1fr auto', padding: 'var(--p-space-3) 0' }}
                    >
                      <span className={styles.rowMain}>
                        <span className={styles.rowTitle}>{model.version}</span>
                        <span className={styles.rowMeta}>
                          {model.family} · trained {date(model.trainedOn.from)} to {date(model.trainedOn.to)}
                        </span>
                        <span className={styles.rowMeta}>
                          {model.lagging
                            ? `lagging: realised ${money(model.lagging.realised)} vs predicted ${money(model.lagging.predicted)}`
                            : 'no observable cohort yet'}
                        </span>
                      </span>
                      <Signal tone={model.status === 'champion' ? 'good' : model.status === 'blocked' ? 'bad' : 'idle'} compact>
                        {model.status}
                      </Signal>
                    </li>
                  ))}
                </ul>
              </div>
              <Rule />
              <div className={styles.asideBlock}>
                <span className={styles.asideTitle}>Why a gate failure is not a warning</span>
                <p className={styles.proseSm}>
                  A challenger that fails a gate is blocked, not annotated. The alternative is a model
                  in production that everyone knows is worse, which is how the previous build ended up
                  publishing a 95% interval that was never validated.
                </p>
              </div>
            </div>
          </div>

          <Section label="DRIFT" title="What moved against the training window" testId="drift-section">
            <Table
              columns={driftColumns}
              rows={health.data.drift}
              getRowId={(d) => d.feature}
              caption="Feature drift with population stability index against threshold"
              dense
              testId="drift-table"
            />
          </Section>

          <Section label="QUALITY" title="Checks that run before a score is published" testId="checks-section">
            <Table
              columns={checkColumns}
              rows={health.data.checks}
              getRowId={(c) => c.id}
              caption="Data quality checks with observed and expected values"
              dense
              testId="checks-table"
            />
          </Section>

          <Section
            label="CORRECTIONS"
            title="What the previous build published, and what it actually was"
            meta={<span className={styles.muted}>{count(health.data.corrections.length)} claims corrected</span>}
            testId="corrections-section"
          >
            <div className={styles.stack}>
              <Table
                columns={correctionColumns}
                rows={health.data.corrections}
                getRowId={(c) => c.claim}
                caption="Published figures beside their corrected values"
                testId="corrections-table"
              />
              <p className={styles.proseSm}>
                These stay on the health screen rather than in a changelog. A user who quoted{' '}
                {percent(0.788)} repeat purchase in a board deck needs to find the correction where
                they look for trust, not in a release note they never open.
              </p>
            </div>
          </Section>
          <Section
            label="ABOUT THE DATA"
            title="Where this dataset comes from, and what was done to it"
            testId="data-credit"
          >
            <div className={styles.stack}>
              <p className={styles.proseSm}>
                The transactions behind every number here are the{' '}
                <a
                  href="https://archive.ics.uci.edu/dataset/502/online+retail+ii"
                  target="_blank"
                  rel="noreferrer"
                >
                  Online Retail II
                </a>{' '}
                dataset from the UCI Machine Learning Repository (dataset 502), by Daqing Chen,
                licensed{' '}
                <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer">
                  CC BY 4.0
                </a>
                , DOI{' '}
                <a href="https://doi.org/10.24432/C5CG6D" target="_blank" rel="noreferrer">
                  10.24432/C5CG6D
                </a>
                .
              </p>
              <p className={styles.proseSm}>
                The data has been transformed into the read models this demo serves: cleaned,
                typed, deduplicated and aggregated into segment, cohort, revenue, retention and
                value tables, then scored by this platform's own rules and models. Those changes
                are the platform's, not the authors', and the authors do not endorse this use.
              </p>
            </div>
          </Section>

        </div>
      )}
    </RouteFrame>
  );
}
