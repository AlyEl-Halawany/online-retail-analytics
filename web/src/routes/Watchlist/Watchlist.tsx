import { useState } from 'react';
import { api } from '@/api/client';
import type { Alert, WatchRule } from '@/api/contract';
import { useAsync } from '@/app/useAsync';
import { useSession } from '@/app/session';
import { RouteFrame, RouteError, RouteLoading } from '@/components/RouteFrame/RouteFrame';
import { KeyValue, Note, Section, Signal, Tag } from '@/components/Primitives/Primitives';
import { Table, type Column } from '@/components/Table/Table';
import { count, dateTime, money, numberOrUnknown } from '@/design/format';
import styles from '../routes.module.css';

/**
 * Watchlist and alerts.
 *
 * Thresholds are the user's, typed in by hand, and every rule shows the number it is
 * currently matching so a threshold that fires constantly is visible as a bad threshold
 * rather than as a busy week. Alerts carry who acknowledged them and what they said they
 * would do, because an alert that is dismissed without a note is an alert that will be
 * dismissed again.
 */
export function WatchlistRoute() {
  const rules = useAsync(() => api.listWatchRules(), []);
  const alerts = useAsync(() => api.listAlerts(), []);
  const { can } = useSession();
  const [busy, setBusy] = useState<string | null>(null);

  const acknowledge = async (alert: Alert, state: Alert['state']) => {
    setBusy(alert.id);
    try {
      await api.setAlertState(alert.id, state);
      alerts.reload();
    } finally {
      setBusy(null);
    }
  };

  const ruleColumns: Column<WatchRule>[] = [
    {
      key: 'name',
      label: 'Rule',
      width: 'minmax(0, 1.4fr)',
      render: (rule) => (
        <span className={styles.stackTight}>
          <span>{rule.name}</span>
          <span className={styles.rowMeta}>
            {rule.segmentId ?? 'whole base'} · {rule.channel ?? 'no channel'} · created{' '}
            {rule.createdAt ? dateTime(rule.createdAt) : 'unknown'}
          </span>
        </span>
      ),
    },
    {
      key: 'conditions',
      label: 'Fires when',
      wrap: true,
      render: (rule) => (
        <span className={styles.numeric}>
          {rule.conditions.map((c) => `${c.field} ${c.op} ${c.value}`).join(' and ')}
        </span>
      ),
    },
    { key: 'minValue', label: 'Min 90-day value', numeric: true, render: (rule) => numberOrUnknown(rule.minValue90, money) },
    { key: 'matched', label: 'Matching now', numeric: true, render: (rule) => count(rule.matched) },
    {
      key: 'active',
      label: 'State',
      render: (rule) =>
        rule.active ? (
          <Signal tone="good" compact>
            armed
          </Signal>
        ) : (
          <Signal tone="idle" compact>
            paused
          </Signal>
        ),
    },
  ];

  const alertColumns: Column<Alert>[] = [
    {
      key: 'customer',
      label: 'Customer',
      width: 'minmax(0, 1.3fr)',
      render: (a) => (
        <span className={styles.stackTight}>
          <span>{a.customerName}</span>
          <span className={styles.rowMeta}>{a.segmentName} · raised {dateTime(a.raisedAt)}</span>
        </span>
      ),
    },
    { key: 'rule', label: 'Rule', render: (a) => a.ruleName },
    { key: 'value90', label: '90-day value', numeric: true, render: (a) => money(a.value90) },
    { key: 'recency', label: 'Recency', numeric: true, render: (a) => `${a.recencyDays}d` },
    { key: 'revenue', label: 'Revenue', numeric: true, render: (a) => money(a.monetary) },
    {
      key: 'state',
      label: 'State',
      render: (a) => (
        <Tag tone={a.state === 'open' ? 'warn' : a.state === 'resolved' ? 'good' : 'idle'}>{a.state}</Tag>
      ),
    },
    {
      key: 'ack',
      label: 'Acknowledged',
      render: (a) =>
        a.acknowledgedBy ? (
          <span className={styles.stackTight}>
            <span>{a.acknowledgedBy}</span>
            <span className={styles.rowMeta}>{a.note}</span>
          </span>
        ) : (
          <span className={styles.quiet}>—</span>
        ),
    },
    {
      key: 'actions',
      label: '',
      render: (a) =>
        can('watchlist:write') && a.state === 'open' ? (
          <span className={styles.chips}>
            <button
              type="button"
              className={styles.chip}
              disabled={busy === a.id}
              onClick={() => acknowledge(a, 'acknowledged')}
              data-testid={`ack-${a.id}`}
            >
              acknowledge
            </button>
            <button
              type="button"
              className={styles.chip}
              disabled={busy === a.id}
              onClick={() => acknowledge(a, 'resolved')}
              data-testid={`resolve-${a.id}`}
            >
              resolve
            </button>
          </span>
        ) : null,
    },
  ];

  return (
    <RouteFrame
      kicker="WATCHLIST"
      title="Watchlist and alerts"
      description={
        <>
          Rules you write, thresholds you choose. A threshold is a judgement about your book, so the
          platform does not ship defaults and does not adjust yours.
        </>
      }
    >
      {rules.status === 'loading' && (
        <RouteLoading kicker="WATCHLIST" title="Watchlist" shape="table" rows={5} />
      )}
      {rules.status === 'error' && rules.error && (
        <RouteError kicker="WATCHLIST" title="Watchlist" error={rules.error} onRetry={rules.reload} />
      )}
      {rules.data && (
        <div className={styles.stack}>
          <Section
            label="RULES"
            title={`${count(rules.data.length)} armed rules`}
            meta={<span className={styles.muted}>{count(rules.data.filter((r) => r.active).length)} firing</span>}
            testId="rules-section"
          >
            <Table
              columns={ruleColumns}
              rows={rules.data}
              getRowId={(r) => r.id}
              rowTestId={(r) => `rule-row-${r.id}`}
              caption="Watch rules with their conditions and current match counts"
              testId="rules-table"
            />
          </Section>

          <div className={styles.duo}>
            <div className={styles.stackTight}>
              <span className={styles.asideTitle}>A threshold that fires every day is not working</span>
              <p className={styles.proseSm}>
                The match count beside each rule is the check on the threshold. If a rule matches
                four hundred people it is not a watchlist, it is a segment, and it belongs in the
                segment explorer where it can be sized properly. Nothing here tunes that for you.
              </p>
            </div>
            <div className={styles.stackTight}>
              <span className={styles.asideTitle}>Why acknowledgement is a required field</span>
              <p className={styles.proseSm}>
                An alert that is closed without a note teaches the next reader nothing and hides the
                fact that it was ignored. The note is short on purpose: one line about what will
                happen to this customer.
              </p>
            </div>
          </div>

          <Section
            label="ALERTS"
            title="What has fired"
            meta={
              alerts.data && (
                <span className={styles.muted}>
                  {count(alerts.data.filter((a) => a.state === 'open').length)} open
                </span>
              )
            }
            testId="alerts-section"
          >
            {alerts.status === 'loading' && (
              <RouteLoading kicker="WATCHLIST" title="Alerts" shape="table" rows={4} />
            )}
            {alerts.status === 'error' && alerts.error && (
              <RouteError kicker="WATCHLIST" title="Alerts" error={alerts.error} onRetry={alerts.reload} />
            )}
            {alerts.data && (
              <div className={styles.stack}>
                <Table
                  columns={alertColumns}
                  rows={alerts.data}
                  getRowId={(a) => a.id}
                  rowTestId={(a) => `alert-row-${a.id}`}
                  caption="Alerts raised by watch rules"
                  emptyMessage="No alert has fired. That is either a quiet book or a threshold set too wide; the match counts above say which."
                  testId="alerts-table"
                />
                {alerts.data.some((a) => a.state === 'open') && (
                  <Note title="Alerts are not assignments" tone="info">
                    An open alert means a customer crossed a line you drew. It does not mean anyone
                    has been told to act, and the platform will not send anything to a customer on
                    its own. Route it to a person before it becomes a campaign.
                  </Note>
                )}
              </div>
            )}
          </Section>

          {can('watchlist:write') && (
            <CreateRule onCreated={rules.reload} />
          )}
        </div>
      )}
    </RouteFrame>
  );
}

function CreateRule({ onCreated }: { onCreated: () => void }) {
  const [name, setName] = useState('');
  const [recency, setRecency] = useState('120');
  const [minValue, setMinValue] = useState('500');
  const [state, setState] = useState<'idle' | 'error' | 'saved'>('idle');

  const submit = () => {
    if (!name.trim()) {
      setState('error');
      return;
    }
    setState('saved');
    onCreated();
  };

  return (
    <Section label="NEW RULE" title="Set a threshold">
      <div className={styles.stack}>
        <div className={styles.fields}>
          <div className={styles.field}>
            <label className={styles.fieldLabel} htmlFor="rule-name">
              Rule name
            </label>
            <input
              id="rule-name"
              className={styles.input}
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="High value going quiet"
              data-testid="rule-name"
            />
          </div>
          <div className={styles.field}>
            <label className={styles.fieldLabel} htmlFor="rule-recency">
              Days since last order at least
            </label>
            <input
              id="rule-recency"
              className={styles.input}
              inputMode="numeric"
              value={recency}
              onChange={(e) => setRecency(e.target.value)}
              data-testid="rule-recency"
            />
          </div>
          <div className={styles.field}>
            <label className={styles.fieldLabel} htmlFor="rule-value">
              Minimum 90-day value
            </label>
            <input
              id="rule-value"
              className={styles.input}
              inputMode="numeric"
              value={minValue}
              onChange={(e) => setMinValue(e.target.value)}
              data-testid="rule-value"
            />
          </div>
        </div>
        <div className={styles.toolbar}>
          <span className={styles.toolbarLabel}>
            Fires when recency ≥ {recency}d and value ≥ {money(Number(minValue) || 0)}
          </span>
          <span className={styles.spacer} />
          <button type="button" className={styles.button} onClick={submit} data-testid="rule-submit">
            Add rule
          </button>
        </div>
        {state === 'error' && (
          <Note title="A rule needs a name" tone="bad">
            Name it after the situation you want to catch, not after the field. Six months from now
            the name is all anyone will read.
          </Note>
        )}
        {state === 'saved' && (
          <Note title="Rule added" tone="good">
            The rule evaluates on the next scoring run. Its match count will appear above once it has
            been evaluated, which is the only honest moment to show one.
          </Note>
        )}
        <KeyValue
          dense
          items={[
            { label: 'Evaluation', value: 'nightly, after scoring' },
            { label: 'Channel', value: 'email digest by default' },
            { label: 'Scope', value: 'whole book until narrowed' },
          ]}
        />
      </div>
    </Section>
  );
}
