import { useMemo } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { api } from '@/api/client';
import type { CustomerFlag, CustomerQuery, CustomerRow } from '@/api/contract';
import { useAsync } from '@/app/useAsync';
import { RouteFrame, RouteError, RouteLoading } from '@/components/RouteFrame/RouteFrame';
import { Table, type Column } from '@/components/Table/Table';
import { Flag, KeyValue, Note, Section, Signal, Tag } from '@/components/Primitives/Primitives';
import { count, date, dateOrUnknown, money, numberOrUnknown, percent } from '@/design/format';
import styles from '../routes.module.css';

const FLAGS: { id: CustomerFlag; label: string }[] = [
  { id: 'high-value', label: 'high value' },
  { id: 'multi-country', label: 'two countries' },
  { id: 'single-invoice', label: 'one invoice' },
  { id: 'non-product-only', label: 'postage only' },
  { id: 'credit-matched', label: 'credit matched' },
  { id: 'watchlist', label: 'watchlist' },
];

const SORTS: { id: NonNullable<CustomerQuery['sort']>; label: string }[] = [
  { id: 'monetary', label: 'lifetime revenue' },
  { id: 'recency', label: 'recency' },
  { id: 'frequency', label: 'orders' },
  { id: 'name', label: 'name' },
];

/**
 * Customer list.
 *
 * Filters live in the URL, not in component state, so a filtered list survives a
 * refresh and can be pasted into a ticket. That is the whole point of the requirement:
 * a user who loses their filters has to rebuild the question they already asked.
 */
export function CustomerListRoute() {
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();

  const query: CustomerQuery = useMemo(
    () => ({
      q: params.get('q') ?? undefined,
      segmentId: params.get('segment') ?? undefined,
      country: params.get('country') ?? undefined,
      minMonetary: params.get('min') ? Number(params.get('min')) : undefined,
      maxRecencyDays: params.get('recency') ? Number(params.get('recency')) : undefined,
      flags: params.getAll('flag') as CustomerFlag[],
      sort: (params.get('sort') as CustomerQuery['sort']) ?? 'monetary',
      direction: (params.get('dir') as 'asc' | 'desc') ?? 'desc',
      cursor: params.get('cursor') ?? undefined,
      limit: 25,
    }),
    [params],
  );

  const customers = useAsync(() => api.listCustomers(query), [params.toString()]);
  const segments = useAsync(() => api.getSegments(), []);

  // The value band and the survival probability are only worth a column when a model has
  // published them for at least one row. Until then the column is absent and the sort is not
  // offered, because a table whose default sort is an empty field reads as broken rather than
  // as honest. The day the payload carries them, both appear with no further change here.
  const rows = customers.data?.rows ?? [];
  const hasValue90 = rows.some((row) => row.expected90dValue !== null);
  const sorts = hasValue90
    ? [{ id: 'value90' as const, label: '90-day value' }, ...SORTS]
    : SORTS;

  const update = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(patch)) {
      if (value === null || value === '') next.delete(key);
      else next.set(key, value);
    }
    next.delete('cursor');
    setParams(next);
  };

  const toggleFlag = (flag: CustomerFlag) => {
    const next = new URLSearchParams(params);
    const existing = next.getAll('flag');
    next.delete('flag');
    const kept = existing.includes(flag) ? existing.filter((f) => f !== flag) : [...existing, flag];
    for (const f of kept) next.append('flag', f);
    next.delete('cursor');
    setParams(next);
  };

  const columns: Column<CustomerRow>[] = [
    {
      key: 'name',
      label: 'Customer',
      sortKey: 'name',
      width: 'minmax(0, 1.6fr)',
      render: (row) =>
        row.sourceKeys.length > 1 ? (
          <span className={styles.stackTight}>
            <span>{row.displayName}</span>
            <span className={styles.rowMeta}>
              {row.sourceKeys.join(' · ')}
              {row.identityStatus === 'linked' && (
                <>
                  {' '}
                  <Flag title="Two source keys look like the same person. Not merged.">
                    duplicate?
                  </Flag>
                </>
              )}
            </span>
          </span>
        ) : (
          <span>{row.displayName}</span>
        ),
    },
    { key: 'segment', label: 'Segment', render: (row) => row.segmentName },
    { key: 'country', label: 'Country', render: (row) => row.country },
    {
      key: 'recency',
      label: 'Recency',
      numeric: true,
      sortKey: 'recency',
      render: (row) => `${row.recencyDays}d`,
    },
    {
      key: 'frequency',
      label: 'Orders',
      numeric: true,
      sortKey: 'frequency',
      render: (row) => count(row.frequency),
    },
    {
      key: 'monetary',
      label: 'Revenue',
      numeric: true,
      sortKey: 'monetary',
      render: (row) => money(row.monetary),
    },
    ...(hasValue90
      ? ([
          {
            key: 'value90',
            label: '90-day value',
            numeric: true,
            sortKey: 'value90',
            render: (row) =>
              row.expected90dValue === null ? (
                <span title="The value model did not score this customer">not scored</span>
              ) : (
                <span title="Expected 90-day value from the served value model. It ranks customers; it under-states level, so it is not a budget.">
                  {money(row.expected90dValue)}
                </span>
              ),
          },
        ] satisfies Column<CustomerRow>[])
      : []),
    {
      key: 'trendRatio',
      label: 'Last 90d / prior 90d',
      numeric: true,
      render: (row) =>
        row.trendRatio === null ? (
          <span title="trend_ratio is null: this customer has no prior 90-day window to divide by">
            one window only
          </span>
        ) : (
          <span
            className={
              row.trendRatio > 1.05
                ? styles.deltaUp
                : row.trendRatio < 0.95
                  ? styles.deltaDown
                  : styles.deltaFlat
            }
            title={`Net revenue in the last 90 days divided by the 90 days before it (read model field trend_ratio): ${row.trendRatio.toFixed(2)}`}
          >
            {row.trendRatio.toFixed(2)}x
          </span>
        ),
    },
  ];

  return (
    <RouteFrame
      kicker="CUSTOMERS"
      title="Customer book"
      description={
        <>
          {count(customers.data?.total ?? 0)} customers match the current filters. Two source keys
          on one row means the source system holds two records for what is probably one person, and
          the platform will not silently merge them.
        </>
      }
      meta={
        customers.data && (
          <KeyValue
            dense
            items={[{ label: 'Showing', value: count(customers.data.rows.length) }]}
          />
        )
      }
    >
      {customers.status === 'loading' && (
        <RouteLoading kicker="CUSTOMERS" title="Customer book" shape="table" rows={10} />
      )}
      {customers.status === 'error' && customers.error && (
        <RouteError
          kicker="CUSTOMERS"
          title="Customer book"
          error={customers.error}
          onRetry={customers.reload}
        />
      )}
      {customers.data && (
        <div className={styles.stack}>
          <div className={styles.toolbar}>
            <div className={styles.field} style={{ minWidth: 220 }}>
              <label className={styles.fieldLabel} htmlFor="customer-search">
                Search name or key
              </label>
              <input
                id="customer-search"
                className={styles.input}
                value={params.get('q') ?? ''}
                onChange={(e) => update({ q: e.target.value })}
                placeholder="e.g. 17850"
                data-testid="customer-search"
              />
            </div>

            <div className={styles.field}>
              <label className={styles.fieldLabel} htmlFor="customer-segment">
                Segment
              </label>
              <select
                id="customer-segment"
                className={styles.select}
                value={params.get('segment') ?? ''}
                onChange={(e) => update({ segment: e.target.value || null })}
                data-testid="customer-segment"
              >
                <option value="">All segments</option>
                {(segments.data?.segments ?? []).map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name} ({count(s.customers)})
                  </option>
                ))}
              </select>
            </div>

            <div className={styles.field}>
              <label className={styles.fieldLabel} htmlFor="customer-min">
                Min revenue
              </label>
              <input
                id="customer-min"
                className={styles.input}
                inputMode="numeric"
                value={params.get('min') ?? ''}
                onChange={(e) => update({ min: e.target.value })}
                placeholder="0"
                data-testid="customer-min"
              />
            </div>

            <div className={styles.field}>
              <label className={styles.fieldLabel} htmlFor="customer-recency">
                Max recency, days
              </label>
              <input
                id="customer-recency"
                className={styles.input}
                inputMode="numeric"
                value={params.get('recency') ?? ''}
                onChange={(e) => update({ recency: e.target.value })}
                placeholder="any"
                data-testid="customer-recency"
              />
            </div>

            <div className={styles.field}>
              <label className={styles.fieldLabel} htmlFor="customer-sort">
                Sort
              </label>
              <select
                id="customer-sort"
                className={styles.select}
                value={`${query.sort}:${query.direction}`}
                onChange={(e) => {
                  const [sort, dir] = e.target.value.split(':');
                  update({ sort: sort ?? 'monetary', dir: dir ?? 'desc' });
                }}
                data-testid="customer-sort"
              >
                {sorts.map((s) => (
                  <option key={s.id} value={`${s.id}:desc`}>
                    {s.label} ↓
                  </option>
                ))}
                {SORTS.map((s) => (
                  <option key={`${s.id}-asc`} value={`${s.id}:asc`}>
                    {s.label} ↑
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className={styles.toolbar}>
            <span className={styles.toolbarLabel}>Flags</span>
            <div className={styles.chips}>
              {FLAGS.map((flag) => (
                <button
                  key={flag.id}
                  type="button"
                  className={styles.chip}
                  data-active={query.flags?.includes(flag.id) ?? false}
                  onClick={() => toggleFlag(flag.id)}
                  data-testid={`flag-${flag.id}`}
                >
                  {flag.label}
                </button>
              ))}
            </div>
            <span className={styles.spacer} />
            <button
              type="button"
              className={styles.button}
              onClick={() => setParams(new URLSearchParams())}
              data-testid="reset-filters"
            >
              Reset
            </button>
          </div>

          <div className={styles.tableWrap}>
            <Table
              columns={columns}
              rows={customers.data.rows}
              getRowId={(row) => row.id}
              rowTestId={(row) => `customer-row-${row.id}`}
              caption="Customers matching the current filters"
              ariaLabel="Customers"
              onActivate={(row) => navigate(`/customers/${row.id}`)}
              emptyMessage="No customers match these filters. That is a real answer, not an error: widen a bound or clear a flag."
              testId="customer-table"
            />
          </div>

          <div className={styles.pager}>
            <span>
              {count(customers.data.rows.length)} of {count(customers.data.total)}
            </span>
            <span className={styles.spacer} />
            {params.get('cursor') && (
              <button
                type="button"
                className={styles.button}
                onClick={() => {
                  const next = new URLSearchParams(params);
                  next.delete('cursor');
                  setParams(next);
                }}
                data-testid="page-prev"
              >
                ← First
              </button>
            )}
            <button
              type="button"
              className={styles.button}
              disabled={!customers.data.cursor}
              onClick={() => {
                const next = new URLSearchParams(params);
                if (customers.data?.cursor) next.set('cursor', customers.data.cursor);
                setParams(next);
              }}
              data-testid="page-next"
            >
              Next 25 →
            </button>
          </div>

          <Note title="Why the row count is not the customer count" tone="info">
            The book holds {count(5_878)} customers, but {percent(0.228)} of the fact rows carry no
            customer key and are held as their own bucket. Those rows are revenue and they are not
            nobody's: they are simply not attributable, and allocating them across customers would
            inflate every average on this page.
          </Note>
        </div>
      )}
    </RouteFrame>
  );
}

/* ------------------------------------------------------------------ detail -- */

export function CustomerDetailRoute() {
  const { id } = useParams<{ id: string }>();
  const customer = useAsync(() => api.getCustomer(id ?? ''), [id]);

  return (
    <RouteFrame
      kicker="CUSTOMER 360"
      title={customer.data?.displayName ?? 'Customer'}
      description={
        customer.data ? (
          <>
            Scored {dateOrUnknown(customer.data.basis.asOf)} against {customer.data.basis.modelVersion ?? 'an unnamed model'}.{' '}
            {customer.data.identityStatus === 'single'
              ? 'One source identity.'
              : 'Two source identities, deliberately not merged.'}
          </>
        ) : undefined
      }
      meta={
        customer.data && (
          <KeyValue
            dense
            items={[
              { label: 'Segment', value: customer.data.segment.name },
              { label: 'In segment since', value: date(customer.data.segment.since) },
              {
                label: 'p(alive)',
                value: numberOrUnknown(customer.data.scores.pAlive, (n) => percent(n)),
              },
            ]}
          />
        )
      }
      actions={
        <Link to="/customers" className={styles.linkish}>
          ← All customers
        </Link>
      }
    >
      {customer.status === 'loading' && (
        <RouteLoading kicker="CUSTOMER 360" title="Customer" shape="split" />
      )}
      {customer.status === 'error' && customer.error && (
        <RouteError
          kicker="CUSTOMER 360"
          title="Customer"
          error={customer.error}
          onRetry={customer.reload}
        />
      )}
      {customer.data && (
        <div className={styles.stack}>
          <div className="pbi-kpi-row">
            <div className="pbi-kpi">
              <span className="pbi-kpi-label">Revenue, lifetime</span>
              <span className="pbi-kpi-value">{money(customer.data.scores.monetary)}</span>
              <span className="pbi-kpi-hint">
                {money(customer.data.nonProductRevenue)} of it non-product
              </span>
            </div>
            <div className="pbi-kpi">
              <span className="pbi-kpi-label">Orders</span>
              <span className="pbi-kpi-value">{count(customer.data.scores.frequency)}</span>
              <span className="pbi-kpi-hint">
                avg {money(customer.data.scores.monetary / Math.max(1, customer.data.scores.frequency))}
              </span>
            </div>
            <div className="pbi-kpi">
              <span className="pbi-kpi-label">Recency</span>
              <span className="pbi-kpi-value">{customer.data.scores.recencyDays}d</span>
              <span className="pbi-kpi-hint">since last invoice</span>
            </div>
            <div className="pbi-kpi">
              <span className="pbi-kpi-label">Expected 90-day value</span>
              <span className="pbi-kpi-value" data-size="sm">
                {numberOrUnknown(customer.data.scores.expected90dValue, money)}
              </span>
              <span className="pbi-kpi-hint" data-testid="value-model-hint">
                {customer.data.valueModel
                  ? `${customer.data.valueModel.modelVersion}, ranked not sized`
                  : 'no value model published'}
              </span>
            </div>
            <div className="pbi-kpi">
              <span className="pbi-kpi-label">RFM</span>
              <span className="pbi-kpi-value" data-size="sm">
                {customer.data.scores.r}·{customer.data.scores.f}·{customer.data.scores.m}
              </span>
              <span className="pbi-kpi-hint">fixed thresholds, not quintiles</span>
            </div>
          </div>

          {customer.data.valueModel && (
            <Note title="About the value model" tone="info" testId="value-model-caveat">
              {customer.data.valueModel.model} {customer.data.valueModel.modelVersion}:{' '}
              {customer.data.valueModel.caveat}
            </Note>
          )}

          <div className={styles.splitWide}>
            <div className={styles.stack}>
              <Section
                label="IDENTITY"
                title="What the source system actually holds"
                testId="identity-section"
              >
                <div className={styles.stack}>
                  <Note
                    title={
                      customer.data.identityStatus === 'linked'
                        ? 'Probably the same person. Not merged.'
                        : customer.data.identityStatus === 'single'
                          ? 'One source key'
                          : 'Identity unresolved'
                    }
                    tone={customer.data.identityStatus === 'single' ? 'info' : 'warn'}
                    testId="identity-note"
                  >
                    {customer.data.identityNote}
                  </Note>
                  <div className={styles.duo}>
                    {customer.data.identities.map((identity) => (
                      <div key={identity.sourceCustomerKey} className={styles.stackTight}>
                        <span className={styles.asideTitle}>{identity.sourceCustomerKey}</span>
                        <KeyValue
                          dense
                          items={[
                            { label: 'Country', value: identity.country },
                            { label: 'First order', value: date(identity.firstOrderAt) },
                            { label: 'Last order', value: date(identity.lastOrderAt) },
                            { label: 'Invoices', value: count(identity.invoices) },
                            { label: 'Revenue', value: money(identity.revenue) },
                          ]}
                        />
                      </div>
                    ))}
                  </div>
                </div>
              </Section>

              <Section
                label="TRANSACTIONS"
                title={`${count(customer.data.transactionTotal)} lines, most recent first`}
                testId="transactions-section"
              >
                <div className={styles.tableWrap}>
                  <table className={styles.numeric} style={{ width: '100%', borderCollapse: 'collapse', fontSize: 'var(--p-text-3xs)' }}>
                    <caption className={styles.srOnly}>Transaction lines for this customer</caption>
                    <thead>
                      <tr>
                        {['Invoice', 'Date', 'Stock code', 'Description', 'Qty', 'Unit', 'Revenue', ''].map(
                          (h) => (
                            <th
                              key={h}
                              scope="col"
                              style={{
                                textAlign: h === 'Description' ? 'left' : 'right',
                                padding: 'var(--p-space-2) var(--p-space-3)',
                                borderBottom: 'var(--p-rule-hair) solid var(--s-rule-strong)',
                                color: 'var(--s-ink-quaternary)',
                                textTransform: 'uppercase',
                                letterSpacing: 'var(--p-track-wide)',
                                fontWeight: 'var(--p-weight-regular)',
                              }}
                            >
                              {h}
                            </th>
                          ),
                        )}
                      </tr>
                    </thead>
                    <tbody>
                      {customer.data.transactions.slice(0, 30).map((line, i) => (
                        <tr key={`${line.invoice}-${line.stockCode}-${i}`}>
                          <th scope="row" style={{ textAlign: 'left', fontWeight: 'var(--p-weight-regular)' }}>
                            {line.invoice}
                          </th>
                          <td style={{ textAlign: 'right' }}>{date(line.at.slice(0, 10))}</td>
                          <td style={{ textAlign: 'right' }}>{line.stockCode}</td>
                          <td style={{ textAlign: 'left' }}>{line.description}</td>
                          <td style={{ textAlign: 'right' }}>{count(line.quantity)}</td>
                          <td style={{ textAlign: 'right' }}>{money(line.unitPrice)}</td>
                          <td
                            style={{
                              textAlign: 'right',
                              color: line.isCredit ? 'var(--s-bad)' : 'var(--s-ink)',
                            }}
                          >
                            {money(line.revenue)}
                          </td>
                          <td style={{ textAlign: 'right' }}>
                            {line.isCredit && (
                              <Tag tone={line.matchConfidence && line.matchConfidence > 0.8 ? 'warn' : 'bad'}>
                                credit
                              </Tag>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <p className={styles.proseSm}>
                  Credits appear as negative lines rather than being netted into a total, because a
                  reversal and a small order are different events and only one of them means the
                  customer changed their mind.
                </p>
              </Section>
            </div>

            <div className={styles.aside}>
              <div className={styles.asideBlock}>
                <span className={styles.asideTitle}>Recommended next action</span>
                <p className={styles.prose}>{customer.data.recommendedAction.headline}</p>
                <KeyValue
                  dense
                  items={[
                    {
                      label: 'Expected 90-day incremental',
                      value: customer.data.recommendedAction.expectedIncremental
                        ? `${money(customer.data.recommendedAction.expectedIncremental.low)} - ${money(
                            customer.data.recommendedAction.expectedIncremental.high,
                          )}`
                        : 'not published',
                    },
                    { label: 'Channel', value: customer.data.recommendedAction.channel },
                    { label: 'Confidence', value: customer.data.recommendedAction.confidence },
                  ]}
                />
                <p className={styles.proseSm}>{customer.data.recommendedAction.rationale}</p>
                <ul className={styles.bullets}>
                  {customer.data.recommendedAction.because.map((reason) => (
                    <li key={reason}>{reason}</li>
                  ))}
                </ul>
                {customer.data.recommendedAction.expectedIncremental !== null && (
                  <p className={styles.proseSm}>
                    The range is the model's 10th to 90th percentile, not a promise. If the action is
                    taken and the number lands outside it, that is a finding about the model and the
                    health screen is where it should be reported.
                  </p>
                )}
              </div>

              <div className={styles.asideBlock}>
                <span className={styles.asideTitle}>Segment history</span>
                <ul className={styles.rows}>
                  {customer.data.segmentHistory.slice(0, 8).map((entry) => (
                    <li
                      key={entry.month}
                      className={styles.row}
                      style={{ gridTemplateColumns: '64px 1fr auto', padding: 'var(--p-space-2) 0' }}
                    >
                      <span className={styles.rowMeta}>{entry.month}</span>
                      <span>{entry.segmentName}</span>
                      {entry.changed ? (
                        <Signal tone="warn" compact>
                          moved
                        </Signal>
                      ) : (
                        <span className={styles.quiet}>—</span>
                      )}
                    </li>
                  ))}
                </ul>
                {customer.data.segment.previous && (
                  <p className={styles.proseSm}>
                    Previous label: {customer.data.segment.previous}. Movement between segments is a
                    scoring event, not a customer event, unless the transactions above say otherwise.
                  </p>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </RouteFrame>
  );
}
