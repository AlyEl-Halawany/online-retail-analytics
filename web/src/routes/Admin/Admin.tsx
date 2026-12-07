import { api } from '@/api/client';
import { useAsync } from '@/app/useAsync';
import { RouteFrame, RouteError, RouteLoading } from '@/components/RouteFrame/RouteFrame';
import { KeyValue, Note, Section, Tag } from '@/components/Primitives/Primitives';
import { Table, type Column } from '@/components/Table/Table';
import type { AuditEvent, RolePermission } from '@/api/contract';
import { ROLE_LABEL } from '@/app/session';
import { count, dateTime, money, numberOrUnknown } from '@/design/format';
import styles from '../routes.module.css';

/**
 * Admin.
 *
 * Roles, and the record of who looked at what. The audit table is the reason this screen
 * exists: a customer with a high 90-day value is a person, and someone on the staff can
 * export their history. The log says who, when, how many rows, and what the most valuable
 * record in that export was worth. It is not filtered to the last seven days by default,
 * because the interesting question is usually "did this happen before".
 */
export function AdminRoute() {
  const admin = useAsync(() => api.getAdmin(), []);

  const roleColumns: Column<RolePermission>[] = [
    {
      key: 'role',
      label: 'Role',
      width: 'minmax(0, 1fr)',
      render: (r) => (
        <span className={styles.stackTight}>
          <span>{r.label || ROLE_LABEL[r.role]}</span>
          <span className={styles.rowMeta}>{count(r.members.length)} members</span>
        </span>
      ),
    },
    {
      key: 'grants',
      label: 'Grants',
      render: (r) => (
        <span className={styles.tagRow}>
          {r.grants.map((grant) => (
            <Tag key={grant} tone="idle">
              {grant}
            </Tag>
          ))}
        </span>
      ),
    },
    { key: 'scope', label: 'Row scope', render: (r) => <span className={styles.muted}>{r.rowScope}</span> },
    { key: 'visible', label: 'Customers reachable', numeric: true, render: (r) => numberOrUnknown(r.visibleCustomers, count) },
    {
      key: 'members',
      label: 'Members',
      render: (r) => (
        <span className={styles.rowMeta}>
          {r.members
            .map((m) => `${m.name} (${m.lastActiveAt ? dateTime(m.lastActiveAt) : 'never signed in'})`)
            .join(' · ')}
        </span>
      ),
    },
  ];

  const auditColumns: Column<AuditEvent>[] = [
    { key: 'at', label: 'When', render: (e) => dateTime(e.at) },
    { key: 'actor', label: 'Who', render: (e) => `${e.actor} · ${e.actorRole}` },
    {
      key: 'action',
      label: 'Action',
      render: (e) => <Tag tone={e.action === 'export' ? 'warn' : 'idle'}>{e.action}</Tag>,
    },
    { key: 'target', label: 'Target', render: (e) => e.target },
    {
      key: 'definition',
      label: 'Definition hash',
      render: (e) => <span className={styles.numeric}>{e.definitionHash ?? '—'}</span>,
    },
    { key: 'rows', label: 'Rows', numeric: true, render: (e) => (e.rows === null ? '—' : count(e.rows)) },
    {
      key: 'maxValue',
      label: 'Highest value in set',
      numeric: true,
      render: (e) => (e.maxValue90 === null ? '—' : money(e.maxValue90)),
    },
    { key: 'ip', label: 'Source', render: (e) => <span className={styles.numeric}>{e.ip}</span> },
  ];

  return (
    <RouteFrame
      kicker="ADMIN"
      title="Roles and audit"
      description={
        <>
          Who can see what, and the record of what they did with it. An export of high-value
          customers is a disclosure event and is logged as one.
        </>
      }
    >
      {admin.status === 'loading' && (
        <RouteLoading kicker="ADMIN" title="Roles and audit" shape="table" rows={6} />
      )}
      {admin.status === 'error' && admin.error && (
        <RouteError kicker="ADMIN" title="Roles and audit" error={admin.error} onRetry={admin.reload} />
      )}
      {admin.data && (
        <div className={styles.stack}>
          <Section label="ROLES" title="Four roles, four surfaces" testId="roles-section">
            <Table
              columns={roleColumns}
              rows={admin.data.roles}
              getRowId={(r) => r.role}
              caption="Roles with their grants, row scope and members"
              testId="roles-table"
            />
          </Section>

          <div className={styles.duo}>
            {admin.data.policies.map((policy) => (
              <div key={policy.title} className={styles.stackTight}>
                <span className={styles.asideTitle}>{policy.title}</span>
                <p className={styles.proseSm}>{policy.body}</p>
              </div>
            ))}
          </div>

          <Section
            label="AUDIT"
            title="Every view and export of high-value data"
            meta={<span className={styles.muted}>{count(admin.data.audit.total)} events retained</span>}
            testId="audit-section"
          >
            <div className={styles.stack}>
              <Table
                columns={auditColumns}
                rows={admin.data.audit.rows}
                getRowId={(e) => e.id}
                rowTestId={(e) => `audit-row-${e.id}`}
                caption="Audit trail of views, exports and permission changes"
                dense
                testId="audit-table"
              />
              <div className={styles.pager}>
                <span>
                  {count(admin.data.audit.rows.length)} of {count(admin.data.audit.total)}
                </span>
                <span className={styles.spacer} />
                <span>Newest first · immutable · append only</span>
              </div>
              <Note title="What is deliberately not in this table" tone="info">
                Ordinary page views of aggregate screens are not logged. Logging everything makes
                the log unreadable and turns a privacy control into a haystack. What is logged is
                anything that identifies a person or moves their data out of the platform.
              </Note>
            </div>
          </Section>

          <KeyValue
            dense
            items={[
              { label: 'Retention', value: '24 months, then aggregated' },
              { label: 'Export format', value: 'CSV with manifest and checksum' },
              { label: 'Deletion requests', value: 'handled manually, logged here' },
            ]}
          />
        </div>
      )}
    </RouteFrame>
  );
}
