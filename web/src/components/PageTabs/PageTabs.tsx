import { NavLink } from 'react-router-dom';
import type { Role } from '@/api/contract';
import { navFor } from '@/app/nav';
import styles from './PageTabs.module.css';

/**
 * The pages of the report, along the bottom edge, one tab per screen this role can open.
 * The tab strip is the navigation: there is no second list of links in a rail, because
 * two navigations for eight pages is one too many.
 */
export function PageTabs({ role }: { role: Role }) {
  const pages = navFor(role);

  return (
    <nav className={styles.strip} aria-label="Report pages" data-testid="page-tabs">
      <ul className={styles.tabs}>
        {pages.map((page) => (
          <li key={page.href}>
            <NavLink
              to={page.href}
              className={({ isActive }) => [styles.tab, isActive ? styles.active : ''].join(' ').trim()}
              data-testid={`page-tab-${page.href.replace('/', '')}`}
            >
              {page.label}
            </NavLink>
          </li>
        ))}
      </ul>
      <span className={styles.count}>
        {pages.length} {pages.length === 1 ? 'page' : 'pages'}
      </span>
    </nav>
  );
}
