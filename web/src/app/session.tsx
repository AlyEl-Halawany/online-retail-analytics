import { createContext, useContext, useMemo, type ReactNode } from 'react';
import type { Role, Session } from '@/api/contract';

export type Capability =
  | 'segment:read'
  | 'customer:read'
  | 'audience:write'
  | 'campaign:simulate'
  | 'watchlist:write'
  | 'budget:read'
  | 'health:read'
  | 'admin:read'
  | 'export:request';

interface SessionContextValue {
  session: Session;
  role: Role;
  can: (capability: Capability) => boolean;
}

const SessionContext = createContext<SessionContextValue | null>(null);

export const ROLE_GRANTS: Record<Role, Capability[]> = {
  analyst: ['segment:read', 'customer:read', 'audience:write', 'health:read', 'export:request'],
  marketing: [
    'segment:read',
    'customer:read',
    'audience:write',
    'campaign:simulate',
    'watchlist:write',
    'export:request',
  ],
  executive: ['segment:read', 'customer:read', 'budget:read', 'health:read'],
  admin: [
    'segment:read',
    'customer:read',
    'audience:write',
    'campaign:simulate',
    'watchlist:write',
    'budget:read',
    'health:read',
    'admin:read',
    'export:request',
  ],
};

export function SessionProvider({
  session,
  role,
  children,
}: {
  session: Session;
  role: Role;
  children: ReactNode;
}) {
  const value = useMemo<SessionContextValue>(() => {
    const grants = ROLE_GRANTS[role];
    return { session, role, can: (capability) => grants.includes(capability) };
  }, [session, role]);
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionContextValue {
  const context = useContext(SessionContext);
  if (!context) throw new Error('useSession must be used inside SessionProvider');
  return context;
}

export const ROLE_LABEL: Record<Role, string> = {
  analyst: 'Analyst',
  marketing: 'Marketing Manager',
  executive: 'Executive',
  admin: 'Admin',
};
