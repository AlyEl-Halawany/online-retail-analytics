import { useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { api } from '@/api/client';
import type { Audience, AudienceFilter, MembershipMode } from '@/api/contract';
import { useAsync } from '@/app/useAsync';
import { useSession } from '@/app/session';
import { RouteFrame, RouteError, RouteLoading } from '@/components/RouteFrame/RouteFrame';
import { Flag, KeyValue, Note, Rule, Section, Signal, Tag } from '@/components/Primitives/Primitives';
import { Table, type Column } from '@/components/Table/Table';
import { Sparkline } from '@/charts/Sparkline';
import { count, date, dateTime, money, numberOrUnknown, percent, signed } from '@/design/format';
import styles from '../routes.module.css';

/**
 * Audiences.
 *
 * The hard problem the audit names is not "save a filter". It is that a saved filter over
 * a nightly-recomputed score is a moving target, and a campaign that used it last week
 * cannot be explained this week. So every audience carries what it is anchored to (the
 * scoring run and model it was computed against), what it would be today, and the
 * difference. An audience pinned by a live campaign is marked as frozen and cannot be
 * edited, because editing it would silently change what was sent.
 */
export function AudiencesRoute() {
  const audiences = useAsync(() => api.listAudiences(), []);
  const { can } = useSession();
  const [params] = useSearchParams();
  const showCreate = params.get('new') === '1';

  const columns: Column<Audience>[] = [
    {
      key: 'name',
      label: 'Audience',
      width: 'minmax(0, 1.4fr)',
      render: (a) => (
        <span className={styles.stackTight}>
          <span>
            <Link to={`/audiences/${a.id}`} className={styles.linkish}>
              {a.name}
            </Link>
          </span>
          <span className={styles.rowMeta}>
            {a.membershipMode} · v{a.definition.version} · rules {a.definition.rulesHash.slice(0, 8)}
          </span>
        </span>
      ),
    },
    {
      key: 'pinned',
      label: 'Anchored to',
      render: (a) => (
        <span className={styles.stackTight}>
          <span className={styles.numeric}>{date(a.pinnedAsOf)}</span>
          <span className={styles.rowMeta}>{a.pinnedModelVersion}</span>
        </span>
      ),
    },
    { key: 'size', label: 'Size then', numeric: true, render: (a) => count(a.size) },
    {
      key: 'live',
      label: 'Size today',
      numeric: true,
      render: (a) => (
        <span className={a.liveSize === a.size ? styles.muted : styles.deltaDown}>
          {numberOrUnknown(a.liveSize, count)}
        </span>
      ),
    },
    {
      key: 'drift',
      label: 'Drift',
      numeric: true,
      render: (a) => {
        // Drift needs a size today. A list row carries only the anchor, so the drift column
        // says unknown rather than reading zero.
        if (a.liveSize === null) return <span className={styles.muted}>unknown</span>;
        const drift = a.liveSize - a.size;
        return (
          <span className={drift === 0 ? styles.deltaFlat : drift > 0 ? styles.deltaUp : styles.deltaDown}>
            {signed(drift)} ({percent(a.size === 0 ? 0 : Math.abs(drift) / a.size)})
          </span>
        );
      },
    },
    {
      key: 'revenue',
      label: 'Revenue in scope',
      numeric: true,
      render: (a) => numberOrUnknown(a.revenue, money),
    },
    {
      key: 'state',
      label: 'State',
      render: (a) => (
        <span className={styles.tagRow}>
          {a.pinnedByCampaigns.length > 0 ? (
            <Signal tone="warn" compact>
              pinned by {a.pinnedByCampaigns.length}
            </Signal>
          ) : (
            <Signal tone="good" compact>
              editable
            </Signal>
          )}
          {a.definitionMoved && <Flag title="The segment rule changed after this audience was saved">rule moved</Flag>}
        </span>
      ),
    },
  ];

  return (
    <RouteFrame
      kicker="AUDIENCES"
      title="Saved audiences"
      description={
        <>
          An audience is a rule plus the scoring run it was evaluated against. Both are shown,
          because either one alone drifts: a rule without a run is a filter over tomorrow's numbers,
          and a run without a rule cannot be reproduced.
        </>
      }
      actions={
        can('audience:write') ? (
          <Link to="/audiences?new=1" className={styles.button} data-testid="new-audience">
            New audience
          </Link>
        ) : null
      }
    >
      {audiences.status === 'loading' && (
        <RouteLoading kicker="AUDIENCES" title="Saved audiences" shape="table" rows={6} />
      )}
      {audiences.status === 'error' && audiences.error && (
        <RouteError
          kicker="AUDIENCES"
          title="Saved audiences"
          error={audiences.error}
          onRetry={audiences.reload}
        />
      )}
      {audiences.data && (
        <div className={styles.stack}>
          {showCreate && can('audience:write') && (
            <CreateAudienceForm onCreated={audiences.reload} />
          )}

          <Table
            columns={columns}
            rows={audiences.data}
            getRowId={(a) => a.id}
            rowTestId={(a) => `audience-row-${a.id}`}
            caption="Saved audiences with their anchor, their drift and their lock state"
            ariaLabel="Saved audiences"
            testId="audience-table"
          />

          <div className={styles.duo}>
            <div className={styles.stackTight}>
              <span className={styles.asideTitle}>What "anchored" means here</span>
              <p className={styles.proseSm}>
                A pinned audience is evaluated once and frozen. A live audience re-runs nightly, so
                its size moves. Campaigns pin, because a sent campaign must be explainable after the
                fact: "we mailed these 412 people because the model said so on the 14th" is a
                sentence a marketer can defend. "We mailed whoever matched this morning" is not.
              </p>
            </div>
            <div className={styles.stackTight}>
              <span className={styles.asideTitle}>What the drift column is not</span>
              <p className={styles.proseSm}>
                Drift is not decay and it is not churn. It is the difference between two evaluations
                of the same rule, and most of it comes from the model's recency term crossing a
                threshold. Reading it as lost revenue would be a category error, which is why it is
                shown as customers and not as money.
              </p>
            </div>
          </div>
        </div>
      )}
    </RouteFrame>
  );
}

function CreateAudienceForm({ onCreated }: { onCreated: () => void }) {
  const segments = useAsync(() => api.getSegments(), []);
  const [name, setName] = useState('');
  const [segmentId, setSegmentId] = useState('');
  const [mode, setMode] = useState<MembershipMode>('pinned');
  const [minMonetary, setMinMonetary] = useState('');
  const [state, setState] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');
  const [message, setMessage] = useState<string | null>(null);

  const filters: AudienceFilter[] = minMonetary
    ? [{ field: 'monetary', op: 'gte', value: Number(minMonetary) }]
    : [];

  const submit = async () => {
    if (!name.trim() || !segmentId) {
      setState('error');
      setMessage('A name and a segment are both required. The segment is what makes the rule reproducible.');
      return;
    }
    setState('saving');
    try {
      await api.createAudience({ name: name.trim(), segmentId, filters, membershipMode: mode });
      setState('saved');
      setMessage(null);
      onCreated();
    } catch (cause) {
      setState('error');
      setMessage(cause instanceof Error ? cause.message : String(cause));
    }
  };

  return (
    <div className={styles.stack} data-testid="create-audience">
      <Section label="NEW AUDIENCE" title="Define, then anchor">
        <div className={styles.stack}>
          <div className={styles.fields}>
            <div className={styles.field}>
              <label className={styles.fieldLabel} htmlFor="audience-name">
                Name
              </label>
              <input
                id="audience-name"
                className={styles.input}
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Q1 lapsed high value"
                data-testid="audience-name"
              />
            </div>
            <div className={styles.field}>
              <label className={styles.fieldLabel} htmlFor="audience-segment">
                Base segment
              </label>
              <select
                id="audience-segment"
                className={styles.select}
                value={segmentId}
                onChange={(e) => setSegmentId(e.target.value)}
                data-testid="audience-segment"
              >
                <option value="">Choose a segment</option>
                {(segments.data?.segments ?? []).map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name} ({count(s.customers)})
                  </option>
                ))}
              </select>
            </div>
            <div className={styles.field}>
              <label className={styles.fieldLabel} htmlFor="audience-min">
                Lifetime revenue at least
              </label>
              <input
                id="audience-min"
                className={styles.input}
                inputMode="numeric"
                value={minMonetary}
                onChange={(e) => setMinMonetary(e.target.value)}
                placeholder="no minimum"
                data-testid="audience-min"
              />
            </div>
            <div className={styles.field}>
              <label className={styles.fieldLabel} htmlFor="audience-mode">
                Membership
              </label>
              <select
                id="audience-mode"
                className={styles.select}
                value={mode}
                onChange={(e) => setMode(e.target.value as MembershipMode)}
                data-testid="audience-mode"
              >
                <option value="pinned">Pinned (frozen at creation)</option>
                <option value="live">Live (re-evaluated nightly)</option>
              </select>
            </div>
          </div>

          <div className={styles.toolbar}>
            <span className={styles.toolbarLabel}>
              {filters.length} extra filter{filters.length === 1 ? '' : 's'} · rules hash computed on save
            </span>
            <span className={styles.spacer} />
            <button
              type="button"
              className={styles.button}
              data-variant="primary"
              onClick={submit}
              disabled={state === 'saving'}
              data-testid="audience-submit"
            >
              {state === 'saving' ? 'Saving…' : 'Save audience'}
            </button>
          </div>

          {state === 'saved' && (
            <Note title="Saved" tone="good" testId="audience-saved">
              The audience is stored with the current scoring run as its anchor. Its definition hash
              is fixed, so a later change to the segment rule shows up as a new version rather than
              quietly redefining what was sent.
            </Note>
          )}
          {state === 'error' && message && (
            <Note title="Not saved" tone="bad" testId="audience-error">
              {message}
            </Note>
          )}
        </div>
      </Section>
    </div>
  );
}

/* ------------------------------------------------------------------ detail -- */

export function AudienceDetailRoute() {
  const { id } = useParams<{ id: string }>();
  const audience = useAsync(() => api.getAudience(id ?? ''), [id]);

  return (
    <RouteFrame
      kicker="AUDIENCE"
      title={audience.data?.name ?? 'Audience'}
      description={
        audience.data ? (
          <>
            {audience.data.membershipMode} membership, version {audience.data.definition.version}.
            Anchored to the {audience.data.pinnedModelVersion} scoring run as of{' '}
            {date(audience.data.pinnedAsOf)}.
          </>
        ) : undefined
      }
      actions={
        <Link to="/audiences" className={styles.linkish}>
          ← All audiences
        </Link>
      }
    >
      {audience.status === 'loading' && (
        <RouteLoading kicker="AUDIENCE" title="Audience" shape="list" rows={6} />
      )}
      {audience.status === 'error' && audience.error && (
        <RouteError kicker="AUDIENCE" title="Audience" error={audience.error} onRetry={audience.reload} />
      )}
      {audience.data && (
        <div className={styles.stack}>
          {audience.data.definitionMoved && (
            <Note title="The rule behind this audience has been revised" tone="warn" testId="definition-moved">
              The segment this audience was built on has changed since the pin. Membership on screen
              is the pinned evaluation, not today's rule. Re-saving creates version{' '}
              {audience.data.definition.version + 1} and leaves the old membership intact for
              anything already sent.
            </Note>
          )}

          <div className={styles.figures}>
            <div className={styles.figureItem}>
              <span className={styles.figureLabel}>Size at pin</span>
              <span className={styles.figureValue}>{count(audience.data.size)}</span>
              <span className={styles.figureHint}>{date(audience.data.pinnedAsOf)}</span>
            </div>
            <div className={styles.figureItem}>
              <span className={styles.figureLabel}>Size if evaluated today</span>
              <span className={styles.figureValue}>{numberOrUnknown(audience.data.liveSize, count)}</span>
              <span className={styles.figureHint}>
                {audience.data.liveSize === null
                  ? audience.data.drift?.note ?? 'not evaluated since the anchor'
                  : `${signed(audience.data.liveSize - audience.data.size)} customers`}
              </span>
            </div>
            <div className={styles.figureItem}>
              <span className={styles.figureLabel}>Revenue in scope</span>
              <span className={styles.figureValue}>{numberOrUnknown(audience.data.revenue, money)}</span>
              <span className={styles.figureHint}>lifetime, not 90-day</span>
            </div>
            <div className={styles.figureItem}>
              <span className={styles.figureLabel}>Last evaluated</span>
              <span className={styles.figureValue} data-size="sm">
                {audience.data.lastEvaluatedAt ? dateTime(audience.data.lastEvaluatedAt) : 'not evaluated'}
              </span>
              <span className={styles.figureHint}>{audience.data.runs.length} runs retained</span>
            </div>
          </div>

          <div className={styles.splitWide}>
            <Section label="RUNS" title="What changed, run by run" testId="runs-section">
              <div className={styles.stack}>
                <Table
                  columns={[
                    { key: 'at', label: 'Run', render: (r: Audience['runs'][number]) => dateTime(r.at) },
                    { key: 'size', label: 'Size', numeric: true, render: (r) => count(r.size) },
                    { key: 'entered', label: 'In', numeric: true, render: (r) => count(r.entered) },
                    { key: 'left', label: 'Out', numeric: true, render: (r) => count(r.left) },
                    { key: 'net', label: 'Net', numeric: true, render: (r) => signed(r.net) },
                    {
                      key: 'leftRevenue',
                      label: 'Revenue out',
                      numeric: true,
                      render: (r) => <span className={styles.deltaDown}>{money(r.leftRevenue)}</span>,
                    },
                    {
                      key: 'enteredRevenue',
                      label: 'Revenue in',
                      numeric: true,
                      render: (r) => <span className={styles.deltaUp}>{money(r.enteredRevenue)}</span>,
                    },
                  ]}
                  rows={audience.data.runs}
                  getRowId={(r) => r.at}
                  caption="Evaluation history for this audience"
                  dense
                  testId="runs-table"
                />
                <p className={styles.proseSm}>
                  Revenue out is revenue that walked out of the audience, not revenue that was lost.
                  Some of it moved to another segment, and the customer 360 for any of those people
                  is one click away from the customer list.
                </p>
              </div>
            </Section>

            <div className={styles.aside}>
              <div className={styles.asideBlock}>
                <span className={styles.asideTitle}>Definition</span>
                <KeyValue
                  dense
                  items={[
                    { label: 'Segment', value: audience.data.definition.segmentId },
                    { label: 'Rules hash', value: audience.data.definition.rulesHash },
                    { label: 'Version', value: String(audience.data.definition.version) },
                    {
                      label: 'Extra filters',
                      value:
                        audience.data.definition.filters.length === 0
                          ? 'none'
                          : audience.data.definition.filters
                              .map((f) => `${f.field} ${f.op} ${String(f.value)}`)
                              .join(', '),
                    },
                    { label: 'Created by', value: audience.data.createdBy },
                  ]}
                />
              </div>

              <div className={styles.asideBlock}>
                <span className={styles.asideTitle}>Locked by campaigns</span>
                {audience.data.pinnedByCampaigns.length === 0 ? (
                  <p className={styles.proseSm}>
                    No campaign is using this audience, so it can be edited. Editing after a send
                    would change the record of who received what.
                  </p>
                ) : (
                  <ul className={styles.rows}>
                    {audience.data.pinnedByCampaigns.map((campaign) => (
                      <li
                        key={campaign.id}
                        className={styles.row}
                        style={{ gridTemplateColumns: '1fr auto', padding: 'var(--p-space-2) 0' }}
                      >
                        <span>{campaign.name}</span>
                        <Tag tone={campaign.status === 'sent' ? 'good' : 'warn'}>{campaign.status}</Tag>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div className={styles.asideBlock}>
                <span className={styles.asideTitle}>Export manifest</span>
                {audience.data.exportManifest ? (
                  <KeyValue
                    dense
                    items={[
                      { label: 'Rows', value: count(audience.data.exportManifest.rows) },
                      { label: 'Checksum', value: audience.data.exportManifest.checksum },
                      { label: 'State', value: audience.data.exportManifest.state },
                      { label: 'As of', value: date(audience.data.exportManifest.asOf) },
                      { label: 'Requested by', value: audience.data.exportManifest.requestedBy },
                    ]}
                  />
                ) : (
                  <p className={styles.proseSm}>
                    No export has been taken. When one is, the manifest records the rows, the
                    checksum and the definition hash, so a file on someone's laptop can be tied back
                    to the definition that produced it.
                  </p>
                )}
              </div>
            </div>
          </div>

          <Rule />
          <div className={styles.duo}>
            <div className={styles.stackTight}>
              <span className={styles.asideTitle}>Drift, as a shape</span>
              <Sparkline values={audience.data.runs.map((r) => r.size)} width={220} height={34} />
              <p className={styles.proseSm}>
                Size across {audience.data.runs.length} retained evaluations. The line is decoration
                on top of the numbers in the table above, not a substitute for them.
              </p>
            </div>
            <div className={styles.stackTight}>
              <span className={styles.asideTitle}>What this screen will not do</span>
              <p className={styles.proseSm}>
                It will not show a single "audience size" number. A saved audience has at least two
                sizes, the one it was sent at and the one it would have today, and collapsing them
                into one figure is how a report ends up disagreeing with an inbox.
              </p>
            </div>
          </div>
        </div>
      )}
    </RouteFrame>
  );
}
