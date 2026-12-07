import { NavLink } from 'react-router-dom';
import type { Role } from '@/api/contract';
import { navFor } from '@/app/nav';
import styles from './Rail.module.css';

const GROUPS = ['Analyse', 'Decide', 'Operate'] as const;

/**
 * A text rail. No icons, because eight identical pictograms are a menu a user has to
 * learn twice: once to read and once to remember. Words are already the thing.
 *
 * The active item is marked three ways at once — a 2px rule on the left edge, a weight
 * change, and a leading mark — so it never depends on a single colour difference.
 */
export function Rail({ role }: { role: Role }) {
  const items = navFor(role);
  return (
    <nav className={styles.rail} aria-label="Primary" data-testid="rail">
      <ul className={styles.list}>
        {GROUPS.map((group) => {
          const groupItems = items.filter((item) => item.group === group);
          if (groupItems.length === 0) return null;
          return (
            <li className={styles.group} key={group}>
              <span className={styles.groupLabel} aria-hidden="true">
                {group}
              </span>
              <ul className={styles.groupList} aria-label={group}>
                {groupItems.map((item) => (
                  <li key={item.href}>
                    <NavLink
                      to={item.href}
                      className={({ isActive }) =>
                        [styles.link, isActive ? styles.linkActive : ''].join(' ').trim()
                      }
                      data-testid={`nav-${item.label.toLowerCase()}`}
                    >
                      <span className={styles.mark} aria-hidden="true">
                        {'\u25b8'}
                      </span>
                      <span className={styles.label}>{item.label}</span>
                    </NavLink>
                  </li>
                ))}
              </ul>
            </li>
          );
        })}
      </ul>
      <div className={styles.foot}>
        <span className={styles.footLine}>Single tenant</span>
        <span className={styles.footLine}>4 roles, row scoped</span>
      </div>
    </nav>
  );
}
