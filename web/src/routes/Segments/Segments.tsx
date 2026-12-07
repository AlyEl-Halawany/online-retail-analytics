import { useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { api } from '@/api/client';
import type { Segment } from '@/api/contract';
import { useAsync } from '@/app/useAsync';
import { useSession } from '@/app/session';
import { RouteFrame, RouteError, RouteLoading } from '@/components/RouteFrame/RouteFrame';
import { Table, type Column } from '@/components/Table/Table';
import { KeyValue, Note, Rule, Section } from '@/components/Primitives/Primitives';
import { CohortHeatmap } from '@/charts/CohortHeatmap';
import { SegmentDistribution } from '@/charts/SegmentDistribution';
import { count, dateOrUnknown, money, numberOrUnknown, percent } from '@/design/format';
import styles from '../routes.module.css';

/**
 * Segment explorer.
 *
 * The screen exists to answer one question honestly: which parts of this book are worth
 * money, and how sure are we? So the ten rules that assign the labels are on the page
 * next to the labels, the value of a segment is an interval rather than a number, and
 * the two segments the previous build over-reported are marked as catch-alls instead of
 * being presented as findings.
 *
 * The selected segment lives in the URL, because a link to "the At Risk segment" is a
 * link somebody will paste into Slack and it has to land on the same thing.
 */
export function SegmentsRoute() {
  const segments = useAsync(() => api.getSegments(), []);
  const cohorts = useAsync(() => api.getCohorts(), []);
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const { can } = useSession();
  const [sort, setSort] = useState<{ key: string; direction: 'asc' | 'desc' }>({
    key: 'revenue',
    direction: 'desc',
  });

  const selectedId = params.get('segment');
  const rows = segments.data?.segments ?? [];

  const ordered = useMemo(() => {
    const factor = sort.direction === 'asc' ? 1 : -1;
    return [...rows].sort((a, b) => {
      switch (sort.key) {
        case 'name':
          return a.name.localeCompare(b.name) * factor;
        case 'customers':
          return (a.customers - b.customers) * factor;
        // A field the service did not report sorts below the ones it did, so an unknown
        // never reads as a low value.
        case 'perCustomer':
          return ((a.avgMonetary ?? Infinity) - (b.avgMonetary ?? Infinity)) * factor;
        default:
          return (a.revenue - b.revenue) * factor;
      }
    });
  }, [rows, sort]);

  const selected = rows.find((s) => s.id === selectedId) ?? null;

  const columns: Column<Segment>[] = [
    {
      key: 'name',
      label: 'Segment',
      sortKey: 'name',
      width: 'minmax(0, 1.5fr)',
      render: (s) => <span>{s.name}</span>,
    },
    {
      key: 'customers',
      label: 'Customers',
      numeric: true,
      sortKey: 'customers',
      render: (s) => count(s.customers),
    },
    {
      key: 'customerShare',
      label: 'Share',
      numeric: true,
      render: (s) => percent(s.customerShare),
    },
    {
      key: 'revenue',
      label: 'Revenue',
      numeric: true,
      sortKey: 'revenue',
      render: (s) => money(s.revenue),
    },
    {
      key: 'revenueShare',
      label: 'Share',
      numeric: true,
      render: (s) => percent(s.revenueShare),
    },
    {
      key: 'perCustomer',
      label: 'Net per customer',
      numeric: true,
      render: (s) => numberOrUnknown(s.avgMonetary, money),
    },
  ];

  const header = (
    <RouteFrame
      kicker="SEGMENTS"
      title="Segment explorer"
      description={
        <>
          Ten rules assign every customer exactly one label. The read model publishes the
          definition's version and its rules hash, not the rule text, so the definition is named
          once under the table instead of being asserted here.
        </>
      }
      meta={
        segments.data && (
          <KeyValue
            dense
            items={[
              { label: 'Scored as of', value: dateOrUnknown(segments.data.basis.asOf) },
              { label: 'Model', value: segments.data.basis.modelVersion },
              { label: 'Run', value: segments.data.basis.runId },
            ]}
          />
        )
      }
    >
      {segments.status === 'loading' && (
        <RouteLoading kicker="SEGMENTS" title="Segment explorer" shape="table" rows={8} />
      )}
      {segments.status === 'error' && segments.error && (
        <RouteError
          kicker="SEGMENTS"
          title="Segment explorer"
          error={segments.error}
          onRetry={segments.reload}
        />
      )}
      {segments.data && (
        <div className={styles.stack}>
          {segments.data.basis.stale && (
            <Note title="Scores are past their freshness window" tone="warn" testId="stale-banner">
              {segments.data.basis.fallback?.label ??
                'The scoring run is older than the service level.'}{' '}
              Segments are rule-based until the next run lands.
            </Note>
          )}

          <div className="pbi-kpi-row">
            <div className="pbi-kpi">
              <span className="pbi-kpi-label">Customers</span>
              <span className="pbi-kpi-value">{count(segments.data.totalCustomers)}</span>
              <span className="pbi-kpi-hint">
                {segments.data.unassigned === null
                  ? `labelled by ${segments.data.basis.modelVersion ?? 'an unpublished model'}`
                  : `${count(segments.data.unassigned)} in the catch-all`}
              </span>
            </div>
            <div className="pbi-kpi">
              <span className="pbi-kpi-label">Revenue, whole window</span>
              <span className="pbi-kpi-value">{money(segments.data.totalRevenue)}</span>
              <span className="pbi-kpi-hint">GBP, cleaned, unattributed held apart</span>
            </div>
            <div className="pbi-kpi">
              <span className="pbi-kpi-label">Largest by revenue</span>
              <span className="pbi-kpi-value" data-size="sm">
                {[...rows].sort((a, b) => b.revenue - a.revenue)[0]?.name ?? '—'}
              </span>
              <span className="pbi-kpi-hint">
                {percent([...rows].sort((a, b) => b.revenue - a.revenue)[0]?.revenueShare ?? 0)} of
                revenue
              </span>
            </div>
            <div className="pbi-kpi">
              <span className="pbi-kpi-label">Smallest by customers</span>
              <span className="pbi-kpi-value" data-size="sm">
                {[...rows].sort((a, b) => a.customers - b.customers)[0]?.name ?? '—'}
              </span>
              <span className="pbi-kpi-hint">
                {count([...rows].sort((a, b) => a.customers - b.customers)[0]?.customers ?? 0)}{' '}
                customers
              </span>
            </div>
          </div>

          <div className={styles.toolbar}>
            <span className={styles.toolbarLabel}>Sort</span>
            <div className={styles.chips}>
              {(
                [
                  ['revenue', 'revenue'],
                  ['customers', 'customers'],
                  ['perCustomer', 'net per customer'],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  className={styles.chip}
                  data-active={sort.key === key}
                  onClick={() => setSort({ key, direction: sort.key === key && sort.direction === 'desc' ? 'asc' : 'desc' })}
                  data-testid={`sort-${key}`}
                >
                  {label}
                  {sort.key === key ? (sort.direction === 'desc' ? ' ↓' : ' ↑') : ''}
                </button>
              ))}
            </div>
            <span className={styles.spacer} />
            {selected && (
              <button
                type="button"
                className={styles.button}
                onClick={() => setParams({})}
                data-testid="clear-selection"
              >
                Clear selection
              </button>
            )}
            <span className={styles.toolbarLabel}>
              {count(ordered.length)} segments · every customer has exactly one label
            </span>
          </div>

          <Table
            columns={columns}
            rows={ordered}
            getRowId={(s) => s.id}
            rowTestId={(s) => `segment-row-${s.id}`}
            caption="Segments with customer counts, revenue, intervals and movement"
            ariaLabel="Segments"
            onActivate={(s) => {
              setParams({ segment: s.id });
              if (can('customer:read')) navigate(`/customers?segment=${s.id}`);
            }}
            sort={sort}
            onSortChange={(key) =>
              setSort((prev) => ({
                key,
                direction: prev.key === key && prev.direction === 'desc' ? 'asc' : 'desc',
              }))
            }
            testId="segment-table"
          />

          <Note title="Where the labels come from">
            The service publishes the segment definition, not the rule text: these labels come
            from {segments.data.basis.segmentVersion ?? 'a definition it does not name'}, rules
            hash{' '}
            <span className={styles.numeric}>
              {segments.data.basis.rulesHash
                ? `${segments.data.basis.rulesHash.slice(0, 8)}...${segments.data.basis.rulesHash.slice(-8)}`
                : 'not published'}
            </span>
            , scored by {segments.data.basis.modelVersion ?? 'an unpublished model'} on feature
            set {segments.data.basis.featureSetVersion ?? 'not published'}. The hash is what makes
            the labels reproducible; the rule behind them is not in the read model, so it is not
            shown per row.
          </Note>

          <div className={styles.split}>
            <SegmentDistribution
              segments={rows}
              totalCustomers={segments.data.totalCustomers}
              totalRevenue={segments.data.totalRevenue}
            />

            <div className={styles.aside}>
              <div className={styles.asideBlock}>
                <span className={styles.asideTitle}>
                  {selected ? selected.name : 'The rule behind the label'}
                </span>
                {selected ? (
                  <>
                    <p className={styles.prose}>
                      Assigned by{' '}
                      {selected.ruleIndex === null ? 'a rule the service does not publish' : `rule ${selected.ruleIndex}`}:{' '}
                      <span className={styles.numeric}>
                        {selected.rule ?? 'the rule text is not published by this service'}
                      </span>
                    </p>
                    <KeyValue
                      dense
                      items={[
                        { label: 'Customers', value: count(selected.customers) },
                        { label: 'Revenue', value: money(selected.revenue) },
                        {
                          label: 'Non-product revenue',
                          value: numberOrUnknown(selected.nonProductRevenueShare, (n) => percent(n, 2)),
                        },
                        {
                          label: 'Average orders',
                          value: numberOrUnknown(selected.avgFrequency, (n) => n.toFixed(1)),
                        },
                      ]}
                    />
                    {selected.confidence !== 'ok' && (
                      <p className={styles.proseSm}>
                        {selected.confidence === 'small-sample'
                          ? 'Small sample: the averages for this segment carry more noise than the interval above admits. Treat the ranking as directional.'
                          : 'Catch-all: this bucket is defined by exclusion. It is a diagnostic, not an audience, and it should not be briefed as a finding.'}
                      </p>
                    )}
                    <button
                      type="button"
                      className={styles.button}
                      onClick={() => navigate(`/customers?segment=${selected.id}`)}
                      data-testid="drill-segment"
                    >
                      Open these customers →
                    </button>
                  </>
                ) : (
                  <p className={styles.proseSm}>
                    Select a row to read the rule that produced it, the interval around its value,
                    and the way out to the customers inside it.
                  </p>
                )}
              </div>

              <div className={styles.asideBlock}>
                <span className={styles.asideTitle}>Reading the two shares</span>
                <p className={styles.proseSm}>
                  Customer share and revenue share are drawn on the same linear axis. Where the
                  revenue bar runs past the customer bar, the segment is worth more per head than
                  the book average; where it runs short, it is a large population that spends
                  little. Neither is a problem to fix, and the chart does not imply one.
                </p>
              </div>
            </div>
          </div>

          <Section
            label="COHORTS"
            title="Retention, and what the extract cannot tell you"
            meta={<span className={styles.muted}>{numberOrUnknown(cohorts.data?.singleInvoiceShare ?? null, (n) => percent(n))} of customers ordered once</span>}
            testId="cohort-section"
          >
            {cohorts.status === 'loading' && (
              <RouteLoading kicker="SEGMENTS" title="Cohorts" shape="chart" />
            )}
            {cohorts.status === 'error' && cohorts.error && (
              <RouteError
                kicker="SEGMENTS"
                title="Cohorts"
                error={cohorts.error}
                onRetry={cohorts.reload}
              />
            )}
            {cohorts.data && (
              <div className={styles.stack}>
                <CohortHeatmap data={cohorts.data} />
                <Rule />
                <div className={styles.duo}>
                  <div className={styles.stackTight}>
                    <span className={styles.asideTitle}>Pooled against unweighted</span>
                    <p className={styles.proseSm}>
                      Pooled retention divides by every customer at risk, so a 40-person cohort
                      cannot outvote a 600-person one. The unweighted mean is kept beside it
                      because the previous build published that number and someone will compare.
                    </p>
                    <table className={styles.numeric} style={{ fontSize: 'var(--p-text-3xs)' }}>
                      <caption className={styles.srOnly}>Pooled and unweighted retention by period</caption>
                      <thead>
                        <tr>
                          <th scope="col">Month</th>
                          <th scope="col">Pooled</th>
                          <th scope="col">Unweighted</th>
                        </tr>
                      </thead>
                      <tbody>
                        {cohorts.data.pooled.slice(0, 7).map((p) => {
                          const unweighted = cohorts.data?.unweighted.find((u) => u.period === p.period);
                          return (
                            <tr key={p.period}>
                              <th scope="row">{p.period}</th>
                              <td>{percent(p.retention)}</td>
                              <td>{percent(unweighted?.retention ?? 0)}</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                  <div className={styles.stackTight}>
                    <span className={styles.asideTitle}>Why the triangle is ragged</span>
                    <p className={styles.proseSm}>{cohorts.data.censoringNote}</p>
                    <p className={styles.proseSm}>
                      The first diagonal is short because the extract stops seven days into the
                      current month. A cell that has been observed for seven of thirty-one days
                      is drawn hatched and its percentage is computed over those seven days only.
                      It is not comparable to a full cell and the chart says so rather than
                      averaging the difference away.
                    </p>
                  </div>
                </div>
              </div>
            )}
          </Section>
        </div>
      )}
    </RouteFrame>
  );

  return header;
}
