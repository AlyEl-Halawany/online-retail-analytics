import { useState } from 'react';
import { Link } from 'react-router-dom';
import type { Role } from '@/api/contract';
import styles from './FieldPane.module.css';

/**
 * The field list a report author works from: every table this product reads, the fields
 * inside it, and the page that shows it. Nothing here is a control that changes a query.
 * It is the model, named, so a reader can see what the numbers on the page are made of
 * before they trust them.
 */
interface Field {
  name: string;
  glyph: string;
  href: string;
}

interface Table {
  name: string;
  fields: Field[];
}

const MODEL: Table[] = [
  {
    name: 'Customers',
    fields: [
      { name: 'customer_id', glyph: '#', href: '/customers' },
      { name: 'segment', glyph: 'A', href: '/segments' },
      { name: 'recency_days', glyph: '#', href: '/customers' },
      { name: 'frequency', glyph: '#', href: '/customers' },
      { name: 'monetary_gbp', glyph: '\u03a3', href: '/customers' },
      { name: 'rfm_score', glyph: '#', href: '/customers' },
      { name: 'monetary_percentile', glyph: '%', href: '/customers' },
      { name: 'last_order_at', glyph: '\u25f7', href: '/customers' },
    ],
  },
  {
    name: 'Scoring runs',
    fields: [
      { name: 'run_id', glyph: '#', href: '/health' },
      { name: 'scored_at', glyph: '\u25f7', href: '/health' },
      { name: 'model_version', glyph: 'A', href: '/health' },
      { name: 'feature_set_version', glyph: 'A', href: '/health' },
      { name: 'rules_hash', glyph: '#', href: '/health' },
    ],
  },
  {
    name: 'Segments',
    fields: [
      { name: 'segment', glyph: 'A', href: '/segments' },
      { name: 'customers', glyph: '\u03a3', href: '/segments' },
      { name: 'revenue_gbp', glyph: '\u03a3', href: '/segments' },
      { name: 'rfm_rule', glyph: 'A', href: '/segments' },
    ],
  },
  {
    name: 'Audiences',
    fields: [
      { name: 'audience_id', glyph: '#', href: '/audiences' },
      { name: 'name', glyph: 'A', href: '/audiences' },
      { name: 'anchored_run', glyph: 'A', href: '/audiences' },
      { name: 'members', glyph: '\u03a3', href: '/audiences' },
      { name: 'delta_since_save', glyph: '#', href: '/audiences' },
    ],
  },
  {
    name: 'Watchlist',
    fields: [
      { name: 'threshold_gbp', glyph: '\u03a3', href: '/watchlist' },
      { name: 'reason', glyph: 'A', href: '/watchlist' },
      { name: 'acknowledged_at', glyph: '\u25f7', href: '/watchlist' },
    ],
  },
];

export function FieldPane({ role }: { role: Role }) {
  const [open, setOpen] = useState<Record<string, boolean>>({ Customers: true, 'Scoring runs': true });

  return (
    <aside className={styles.pane} aria-label="Model fields" data-testid="field-pane">
      <div className={styles.head}>
        <span className={styles.headTitle}>Fields</span>
        <span className={styles.headMeta} data-testid="field-pane-role">
          {role}
        </span>
      </div>

      <div className={styles.tables}>
        {MODEL.map((table) => {
          const expanded = Boolean(open[table.name]);
          return (
            <div key={table.name} className={styles.table}>
              <button
                type="button"
                className={styles.tableRow}
                aria-expanded={expanded}
                onClick={() => setOpen((prev) => ({ ...prev, [table.name]: !prev[table.name] }))}
              >
                <span className={styles.chevron} aria-hidden="true">
                  {expanded ? '\u25be' : '\u25b8'}
                </span>
                <span className={styles.tableName}>{table.name}</span>
                <span className={styles.tableCount}>{table.fields.length}</span>
              </button>
              {expanded && (
                <ul className={styles.fields}>
                  {table.fields.map((field) => (
                    <li key={`${table.name}.${field.name}`}>
                      <Link className={styles.field} to={field.href}>
                        <span className={styles.glyph} aria-hidden="true">
                          {field.glyph}
                        </span>
                        {field.name}
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          );
        })}
      </div>

      <p className={styles.foot}>
        Fields this product reads, from the scoring export and the service. A field the service does not
        return renders as unknown, never as zero.
      </p>
    </aside>
  );
}
