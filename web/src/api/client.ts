/**
 * THE CLIENT.
 *
 * One module, one interface, one place to swap. `RetailApi` is what a component is allowed
 * to call. With no `VITE_API_BASE` the mock serves it; with one, `createHttpApi` talks to
 * the FastAPI service and the mock is never constructed.
 *
 * Every method is async and every response carries a `ScoreBasis`. There is no synchronous
 * read, no module-level cache and no component that imports a fixture, which is what makes
 * the swap this one file.
 */
import type {
  AdminResponse,
  Alert,
  Audience,
  CampaignScenario,
  CampaignScenarioInput,
  CohortsResponse,
  CreateAudienceInput,
  CustomerProfile,
  CustomerQuery,
  ExecutiveBrief,
  HealthResponse,
  Paged,
  CustomerRow,
  RevenueResponse,
  Role,
  SearchHit,
  SegmentsResponse,
  Session,
  WatchRule,
} from './contract';
import { createMockApi } from './mock/handlers';
import { createHttpApi, probeBackend } from './http';
import { resolveSurfaces, type BackendReport, type SurfaceState } from './capabilities';

export interface RetailApi {
  getSession(): Promise<Session>;
  setRole(role: Role): Promise<Session>;

  getSegments(): Promise<SegmentsResponse>;
  getCohorts(): Promise<CohortsResponse>;
  getRevenue(): Promise<RevenueResponse>;

  listCustomers(query: CustomerQuery): Promise<Paged<CustomerRow>>;
  getCustomer(id: string): Promise<CustomerProfile>;

  listAudiences(): Promise<Audience[]>;
  getAudience(id: string): Promise<Audience>;
  createAudience(input: CreateAudienceInput): Promise<Audience>;

  simulateCampaign(input: CampaignScenarioInput): Promise<CampaignScenario>;

  listWatchRules(): Promise<WatchRule[]>;
  listAlerts(): Promise<Alert[]>;
  setAlertState(id: string, state: Alert['state']): Promise<Alert>;

  getExecutiveBrief(): Promise<ExecutiveBrief>;
  getHealth(): Promise<HealthResponse>;
  getAdmin(): Promise<AdminResponse>;
  search(query: string): Promise<SearchHit[]>;
}

const env = import.meta.env as unknown as Record<string, string | undefined>;

const baseUrl = (env.VITE_API_BASE ?? '').trim();
const email = env.VITE_API_EMAIL ?? 'analyst@example.com';
const password = env.VITE_API_PASSWORD ?? '';

/** True when this build was pointed at a service. */
export const isLive = baseUrl.length > 0;

const live = isLive ? createHttpApi({ baseUrl, email, password }) : null;

export const api: RetailApi = live ?? createMockApi();

/**
 * What the configured backend answered.
 *
 * The probe is one request per endpoint the registry needs, so a screen that cannot be
 * served says so in the product's own words instead of showing fixtures beside live
 * numbers. With no base URL the mock serves everything and every surface is available.
 */
export const backendReport: Promise<BackendReport> = live
  ? probeBackend(live, baseUrl)
  : Promise.resolve({
      baseUrl: null,
      mode: 'mock' as const,
      answered: [],
      missing: [],
      errored: [],
    });

export const surfaceStates: Promise<SurfaceState[]> = backendReport.then(resolveSurfaces);

export type { Role };
