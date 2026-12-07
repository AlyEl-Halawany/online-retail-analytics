/**
 * THE CAPABILITY REGISTRY.
 *
 * One entry per surface. A surface is available when the configured backend answers the
 * endpoints it needs; it is unavailable when it does not, and then the route says so in
 * the product's own words instead of showing fixtures beside live numbers.
 *
 * The registry is the whole gate. Turning a surface on when its endpoint lands is one
 * line here plus its adapter in `http.ts`, not a rewrite: the screens are already written
 * against `RetailApi`, and they render from whatever satisfies it.
 *
 * The gate applies to live mode only. With no `VITE_API_BASE` the mock serves every
 * surface, so a reviewer without Postgres sees the whole product.
 */
import type { RetailApi } from './client';

export type SurfaceId =
  | 'segments'
  | 'customers'
  | 'audiences'
  | 'simulate'
  | 'watchlist'
  | 'executive'
  | 'health'
  | 'admin';

export interface Surface {
  id: SurfaceId;
  /** The route that renders it. */
  path: string;
  /** How the product names it. */
  label: string;
  /** Methods on `RetailApi` the surface calls. */
  methods: (keyof RetailApi)[];
  /** Backend endpoints that must answer for the surface to be honest. */
  endpoints: string[];
  /** What a reader loses while it is unavailable, in one sentence. */
  interim: string;
}

export const SURFACES: Surface[] = [
  {
    id: 'segments',
    path: '/segments',
    label: 'Segments',
    methods: ['getSegments', 'getCohorts'],
    endpoints: ['GET /segments', 'GET /segments/cohort'],
    interim: 'Segment sizes and the cohort matrix come from the scoring service.',
  },
  {
    id: 'customers',
    path: '/customers',
    label: 'Customers',
    methods: ['listCustomers', 'getCustomer'],
    endpoints: ['GET /segments/{segment}/members', 'GET /customers/{id}/360'],
    interim: 'The customer book is read from the member lists and the 360 endpoint.',
  },
  {
    id: 'audiences',
    path: '/audiences',
    label: 'Audiences',
    methods: ['listAudiences', 'getAudience', 'createAudience'],
    endpoints: ['GET /audiences', 'POST /audiences', 'GET /audiences/{id}'],
    interim: 'Saved audiences are served by the audience endpoints.',
  },
  {
    id: 'simulate',
    path: '/simulate',
    label: 'Simulation',
    methods: ['simulateCampaign'],
    endpoints: ['POST /audiences/{id}/simulate'],
    interim: 'Simulation runs server-side so the priors are the same for everyone.',
  },
  {
    id: 'watchlist',
    path: '/watchlist',
    label: 'Watchlist',
    methods: ['listWatchRules', 'listAlerts', 'setAlertState'],
    endpoints: ['GET /watchlists', 'GET /watchlists/{id}/members'],
    interim: 'Watchlists and their members are served by the watchlist endpoints.',
  },
  {
    id: 'executive',
    path: '/executive',
    label: 'Budget',
    methods: ['getExecutiveBrief'],
    endpoints: ['GET /executive/overview'],
    interim: 'The budget brief is an allocation over scored segments, so it is served, not computed here.',
  },
  {
    id: 'health',
    path: '/health',
    label: 'Health',
    methods: ['getHealth'],
    endpoints: ['GET /ops/oncall', 'GET /ops/freshness'],
    interim: 'Freshness, drift and failed runs come from the operations report.',
  },
  {
    id: 'admin',
    path: '/admin',
    label: 'Admin',
    methods: ['getAdmin'],
    endpoints: ['GET /auth/policy', 'GET /audit/events', 'GET /admin/users'],
    interim: 'Roles and the audit trail come from the policy, audit and user endpoints.',
  },
];

/** What the client learned about the configured backend. */
export interface BackendReport {
  /** Base URL the client is pointed at, or null when the mock is serving. */
  baseUrl: string | null;
  mode: 'live' | 'mock';
  /** Paths the backend answered during the probe, as `METHOD /path`. */
  answered: string[];
  /** Paths that came back 404 or 405: the endpoint does not exist yet. */
  missing: string[];
  /** Paths that failed for another reason (auth, 5xx), which is not the same as absent. */
  errored: { endpoint: string; status: number; detail: string }[];
}

export interface SurfaceState {
  surface: Surface;
  state: 'available' | 'unavailable' | 'degraded';
  /** Endpoints the backend did not answer, when the surface is not available. */
  missing: string[];
  /** Set when the surface answered but something behind it failed. */
  problems: { endpoint: string; status: number; detail: string }[];
}

/**
 * Resolve the registry against a probe report.
 *
 * `degraded` exists because "the endpoint is missing" and "the endpoint answered 500" are
 * different facts and a user deserves to know which one they are looking at. A surface
 * with any errored endpoint is degraded; a surface missing an endpoint is unavailable.
 */
export function resolveSurfaces(report: BackendReport): SurfaceState[] {
  if (report.mode === 'mock') {
    return SURFACES.map((surface) => ({ surface, state: 'available', missing: [], problems: [] }));
  }
  return SURFACES.map((surface) => {
    const missing = surface.endpoints.filter((endpoint) => report.missing.includes(endpoint));
    const problems = report.errored.filter((entry) => surface.endpoints.includes(entry.endpoint));
    const state: SurfaceState['state'] =
      missing.length > 0 ? 'unavailable' : problems.length > 0 ? 'degraded' : 'available';
    return { surface, state, missing, problems };
  });
}

export function surfaceState(states: SurfaceState[], id: SurfaceId): SurfaceState {
  const found = states.find((entry) => entry.surface.id === id);
  if (!found) throw new Error(`unknown surface ${id}`);
  return found;
}
