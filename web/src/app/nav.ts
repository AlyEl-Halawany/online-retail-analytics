import type { Role } from '@/api/contract';
import { ROLE_GRANTS, type Capability } from './session';

export interface NavItem {
  href: string;
  label: string;
  /** One line for the command palette. Never shown in the rail, which stays words only. */
  description: string;
  capability: Capability;
  group: 'Analyse' | 'Decide' | 'Operate';
}

/**
 * Navigation is shaped by role, not filtered down from one list. An analyst and an
 * executive do not see the same eight links with some hidden; they see different
 * products. The executive surface has three destinations because an executive has three
 * questions, and a fourth would be a lie about how they use this.
 */
export const NAV: NavItem[] = [
  {
    href: '/segments',
    label: 'Segments',
    description: 'RFM segments, cohorts and the rule behind every label',
    capability: 'segment:read',
    group: 'Analyse',
  },
  {
    href: '/customers',
    label: 'Customers',
    description: 'Every account, with its scores and its identity status',
    capability: 'customer:read',
    group: 'Analyse',
  },
  {
    href: '/audiences',
    label: 'Audiences',
    description: 'Saved audiences, what they are anchored to, and what moved',
    capability: 'audience:write',
    group: 'Decide',
  },
  {
    href: '/simulate',
    label: 'Simulation',
    description: 'Expected value of a campaign, with the assumptions editable',
    capability: 'campaign:simulate',
    group: 'Decide',
  },
  {
    href: '/watchlist',
    label: 'Watchlist',
    description: 'High-value accounts going quiet, and the thresholds that flag them',
    capability: 'watchlist:write',
    group: 'Decide',
  },
  {
    href: '/executive',
    label: 'Budget',
    description: 'Where the retention budget goes this month, and on what assumption',
    capability: 'budget:read',
    group: 'Operate',
  },
  {
    href: '/health',
    label: 'Health',
    description: 'Scoring runs, freshness, drift and data quality checks',
    capability: 'health:read',
    group: 'Operate',
  },
  {
    href: '/admin',
    label: 'Admin',
    description: 'Roles, and who viewed or exported high-value accounts',
    capability: 'admin:read',
    group: 'Operate',
  },
];

const ROLE_ORDER: Record<Role, string[]> = {
  analyst: ['/segments', '/customers', '/audiences', '/health'],
  marketing: ['/audiences', '/segments', '/simulate', '/watchlist', '/customers'],
  executive: ['/executive', '/segments', '/health'],
  admin: ['/health', '/admin', '/segments', '/customers', '/audiences', '/watchlist'],
};

export function navFor(role: Role): NavItem[] {
  const grants = ROLE_GRANTS[role];
  const allowed = NAV.filter((item) => grants.includes(item.capability));
  const ordered = ROLE_ORDER[role]
    .map((href) => allowed.find((item) => item.href === href))
    .filter((item): item is NavItem => Boolean(item));
  const rest = allowed.filter((item) => !ordered.includes(item));
  return [...ordered, ...rest];
}

export function homeFor(role: Role): string {
  return navFor(role)[0]?.href ?? '/segments';
}
