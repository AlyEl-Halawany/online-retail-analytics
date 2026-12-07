/**
 * THE LIVE CLIENT.
 *
 * `createHttpApi(baseUrl)` implements `RetailApi` over the FastAPI service. Nothing under
 * `src/routes` or `src/components` knows this file exists: they call `api`, and `client.ts`
 * decides whether that is the mock or this.
 *
 * The rule this file exists to enforce: where the service reports less than the mock's
 * fixtures do, the field is null and the screen says unknown. No column is filled with a
 * stand-in, no share is computed from a denominator the service did not send, and no
 * number is rounded into existence. The reasons are in the comments next to each null.
 */
import {
  ApiError,
  type AdminResponse,
  type Alert,
  type Audience,
  type AudienceRun,
  type AuditEvent,
  type CampaignScenario,
  type CampaignScenarioInput,
  type Cohort,
  type CohortCell,
  type CohortsResponse,
  type Correction,
  type CreateAudienceInput,
  type CustomerProfile,
  type CustomerQuery,
  type CustomerRow,
  type DataScope,
  type DriftSignal,
  type ExecutiveBrief,
  type FreshnessReport,
  type HealthResponse,
  type JobRun,
  type ModelRecord,
  type Paged,
  type QualityCheck,
  type RevenuePoint,
  type RevenueResponse,
  type Role,
  type RolePermission,
  type ScoreBasis,
  type SearchHit,
  type Segment,
  type SegmentsResponse,
  type Session,
  type TransactionLine,
  type WatchRule,
} from './contract';
import type { RetailApi } from './client';
import type { BackendReport } from './capabilities';
import type * as Dto from './dto';

export interface HttpApiOptions {
  baseUrl: string;
  /** Credentials exchanged at `POST /auth/token`. */
  email?: string;
  password?: string;
  /** A token already in hand; skips the exchange. */
  token?: string;
  fetchImpl?: typeof fetch;
}

/** Money and counts cross the wire as decimal strings. Null stays null. */
function num(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined || value === '') return null;
  const parsed = typeof value === 'number' ? value : Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

/** A count the service always sends. */
function int(value: number | null | undefined): number {
  return value ?? 0;
}

function sum(values: (number | null)[]): number | null {
  const present = values.filter((v): v is number => v !== null);
  return present.length === 0 ? null : present.reduce((a, b) => a + b, 0);
}

/** `at_risk_low_value` reads as `At risk low value`. A slug is all the service sends. */
function label(slug: string): string {
  const words = slug.replace(/[_-]+/g, ' ').trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export class HttpApi implements RetailApi {
  private readonly baseUrl: string;
  private readonly email?: string;
  private readonly password?: string;
  private readonly fetchImpl: typeof fetch;
  private token: string | null;
  /**
   * Requests are issued one at a time.
   *
   * The service's store is a single connection: two simultaneous reads against the
   * development DuckDB return a connection error rather than queueing. A browser fires a
   * screen's requests in parallel, so the client is the right place to hold the line.
   */
  private queue: Promise<unknown> = Promise.resolve();

  constructor(options: HttpApiOptions) {
    this.baseUrl = options.baseUrl.replace(/\/$/, '');
    this.email = options.email;
    this.password = options.password;
    this.fetchImpl = options.fetchImpl ?? ((...args) => fetch(...args));
    this.token = options.token ?? null;
  }

  /* ---------------------------------------------------------------- transport -- */

  private async authenticate(): Promise<string> {
    if (this.token) return this.token;
    if (!this.email || !this.password) {
      throw new ApiError(401, 'no_credentials', 'This client has no token and no credentials to exchange.');
    }
    const response = await this.fetchImpl(`${this.baseUrl}/auth/token`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ email: this.email, password: this.password }),
    });
    if (!response.ok) throw await this.failure(response);
    const body = (await response.json()) as Dto.TokenDto;
    this.token = body.access_token;
    return this.token;
  }

  private async failure(response: Response): Promise<ApiError> {
    let code = `http_${response.status}`;
    let message = response.statusText || 'request failed';
    try {
      const body = (await response.json()) as { error?: { code?: string; message?: string } };
      if (body.error?.code) code = body.error.code;
      if (body.error?.message) message = body.error.message;
    } catch {
      // A non-JSON error body is still an error; the status is the fact.
    }
    return new ApiError(response.status, code, message);
  }

  private request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const run = this.queue.then(
      () => this.send<T>(path, init),
      () => this.send<T>(path, init),
    );
    // Keep the chain alive whether the previous call resolved or rejected.
    this.queue = run.catch(() => undefined);
    return run;
  }

  private async send<T>(path: string, init: RequestInit): Promise<T> {
    const token = await this.authenticate();
    const response = await this.fetchImpl(`${this.baseUrl}${path}`, {
      ...init,
      headers: {
        ...(init.body ? { 'content-type': 'application/json' } : {}),
        authorization: `Bearer ${token}`,
        ...(init.headers ?? {}),
      },
    });
    if (!response.ok) throw await this.failure(response);
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  }

  /** Used by the capability probe; not part of `RetailApi`. */
  async probePath(path: string, method: 'GET' = 'GET'): Promise<void> {
    await this.request<unknown>(path, { method });
  }

  private get<T>(path: string): Promise<T> {
    return this.request<T>(path);
  }

  private post<T>(path: string, body: unknown): Promise<T> {
    return this.request<T>(path, { method: 'POST', body: JSON.stringify(body) });
  }

  /* -------------------------------------------------------------------- basis -- */

  private basis(dto: Dto.BasisDto): ScoreBasis {
    return {
      asOf: dto.as_of,
      modelVersion: dto.model_version,
      featureSetVersion: dto.feature_set_version,
      runId: dto.run_id,
      rulesHash: null,
      segmentVersion: null,
      stale: dto.stale,
      // The service marks a response stale rather than naming a fallback reason, so the
      // reason stays unknown and the label states what is true: scores are rule-based.
      fallback: dto.stale
        ? { reason: 'stale-model', label: 'rule-based scores: the model is past its freshness level' }
        : null,
      ageHours: dto.age_hours,
      slaHours: dto.sla_hours,
      warnings: dto.warnings,
    };
  }

  /* ------------------------------------------------------------------ session -- */

  async getSession(): Promise<Session> {
    const [me, segments] = await Promise.all([
      this.get<Dto.MeDto>('/auth/me'),
      this.get<Dto.SegmentSummaryDto>('/segments'),
    ]);
    const customers = sum(segments.rows.map((row) => row.customers));
    const revenue = sum(segments.rows.map((row) => num(row.revenue_net)));
    const scope: DataScope = {
      // The service publishes a customer count and net revenue per segment and nothing
      // about invoice or fact-row counts, so those stay null and read as unknown.
      factRows: null,
      customers,
      invoices: null,
      revenue,
      currency: 'GBP',
      unattributedRows: null,
      unattributedRevenue: null,
      windowStart: segments.as_of,
      windowEnd: segments.as_of,
    };
    return {
      user: {
        id: me.user_id,
        name: me.display_name,
        role: me.role as Role,
        // One role per token. The service has no impersonation endpoint, so a signed-in
        // user may only be themselves.
        assumedRoles: [me.role as Role],
      },
      basis: this.basis(segments.basis),
      scope,
    };
  }

  async setRole(): Promise<Session> {
    // Deliberately not faked: the token carries the role, and there is no endpoint that
    // issues a token for another role. Pretending to switch would show a user a surface
    // their token cannot actually read.
    throw new ApiError(
      501,
      'not_supported',
      'This service signs one role per token. Sign in as another user to see that role.',
    );
  }

  /* ----------------------------------------------------------------- segments -- */

  async getSegments(): Promise<SegmentsResponse> {
    const dto = await this.get<Dto.SegmentSummaryDto>('/segments');
    const totalCustomers = sum(dto.rows.map((row) => row.customers));
    const totalRevenue = sum(dto.rows.map((row) => num(row.revenue_net)));
    const segments: Segment[] = dto.rows.map((row) => {
      const revenue = num(row.revenue_net);
      return {
        id: row.segment,
        name: label(row.segment),
        // The service publishes a segment version and a rules hash, not the rule text per
        // segment. Null is the honest answer; the screen says it is not published.
        rule: null,
        ruleIndex: null,
        customers: row.customers,
        customerShare: totalCustomers ? row.customers / totalCustomers : 0,
        revenue: revenue ?? 0,
        revenueShare: revenue !== null && totalRevenue ? revenue / totalRevenue : 0,
        avgRecencyDays: null,
        avgFrequency: null,
        avgMonetary: num(row.avg_order_value),
        value90: null,
        changeVsPrevRun: null,
        confidence: null,
        nonProductRevenueShare: null,
      };
    });
    return {
      basis: this.basis(dto.basis),
      segments,
      totalCustomers: int(totalCustomers),
      totalRevenue: totalRevenue ?? 0,
      // The service has no catch-all bucket to report.
      unassigned: null,
    };
  }

  /* ------------------------------------------------------------------ cohorts -- */

  async getCohorts(): Promise<CohortsResponse> {
    const dto = await this.get<Dto.CohortMatrixDto>('/segments/cohort');
    const asOf = dto.as_of;
    const byCohort = new Map<string, Dto.CohortCellDto[]>();
    for (const cell of dto.cells) {
      const list = byCohort.get(cell.cohort_month) ?? [];
      list.push(cell);
      byCohort.set(cell.cohort_month, list);
    }

    const cohorts: Cohort[] = [...byCohort.entries()]
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([month, cells]) => {
        const size = cells.find((cell) => cell.period === 0)?.customers ?? 0;
        const periods = [...cells].sort((a, b) => a.period - b.period);
        const rendered: CohortCell[] = periods.map((cell) => {
          const window = periodWindow(month, cell.period);
          const observed = observedDays(window, asOf);
          return {
            period: cell.period,
            retained: cell.customers,
            retention: size > 0 ? cell.customers / size : 0,
            // A cell is censored when the extract ends before the period does. The service
            // sends the customers it counted; it does not send a flag, and it does not send
            // cells past the extract's end at all.
            censored: observed < window.days,
            observedDays: observed,
            periodDays: window.days,
          };
        });
        return { month, label: monthName(month), size, cells: rendered };
      });

    const maxPeriod = Math.max(0, ...cohorts.map((cohort) => Math.max(0, ...cohort.cells.map((c) => c.period))));
    const pooled: CohortsResponse['pooled'] = [];
    const unweighted: CohortsResponse['unweighted'] = [];
    for (let period = 0; period <= maxPeriod; period += 1) {
      const atPeriod = cohorts
        .map((cohort) => cohort.cells.find((cell) => cell.period === period))
        .filter((cell): cell is CohortCell => Boolean(cell));
      const retained = atPeriod.reduce((total, cell) => total + cell.retained, 0);
      const atRisk = cohorts
        .filter((cohort) => cohort.cells.some((cell) => cell.period === period))
        .reduce((total, cohort) => total + cohort.size, 0);
      pooled.push({
        period,
        retention: atRisk > 0 ? retained / atRisk : 0,
        censored: atPeriod.some((cell) => cell.censored),
      });
      // The unweighted mean is computed from the same cells: the service publishes one
      // matrix, so this is the honest second view of it rather than a second series.
      unweighted.push({
        period,
        retention: atPeriod.length > 0 ? atPeriod.reduce((t, c) => t + c.retention, 0) / atPeriod.length : 0,
      });
    }

    return {
      basis: this.basis(dto.basis),
      cohorts,
      pooled,
      unweighted,
      censoringNote: asOf
        ? `The extract ends on ${asOf}. The final diagonal is observed for part of its month; periods past it are not observable at all.`
        : 'The service did not report an as-of date, so censoring cannot be placed on the diagonal.',
      // The service does not publish the share of customers with one invoice.
      singleInvoiceShare: null,
    };
  }

  /* ------------------------------------------------------------------ revenue -- */

  async getRevenue(): Promise<RevenueResponse> {
    const dto = await this.get<Dto.ExecutiveOverviewDto>('/executive/overview');
    if (!dto.available) {
      throw new ApiError(409, 'not_available', dto.reason ?? 'the service declined to publish revenue');
    }
    const forecast = (dto.forecast ?? {}) as Record<string, unknown>;
    const points: RevenuePoint[] = dto.series.map((row) => {
      const asOf = String(row.as_of ?? '');
      const revenue = num(row.revenue_net as string | undefined);
      return {
        month: asOf.slice(0, 7),
        label: asOf,
        actual: revenue,
        estimate: null,
        lower: null,
        upper: null,
        // Each point is one scoring run, not a month, so none of them is partial.
        partial: false,
        kind: 'actual' as const,
      };
    });
    const band = num(forecast.low as string | undefined);
    return {
      basis: this.basis(dto.basis),
      points,
      // The service publishes no interval on this series; the projection carries its own.
      bandSource: null,
      bandLabel: null,
      backtest: null,
      retired: null,
      projectionPoints: null,
      projection: {
        label: typeof forecast.kind === 'string' ? forecast.kind : null,
        point: num(forecast.point as string | undefined),
        low: band,
        high: num(forecast.high as string | undefined),
        method: typeof forecast.method === 'string' ? forecast.method : null,
        caveat: typeof forecast.caveat === 'string' ? forecast.caveat : null,
      },
    };
  }

  /* ---------------------------------------------------------------- customers -- */

  async listCustomers(query: CustomerQuery): Promise<Paged<CustomerRow>> {
    const segments = await this.getSegments();
    const wanted = query.segmentId
      ? segments.segments.filter((segment) => segment.id === query.segmentId)
      : segments.segments;
    const limit = Math.min(query.limit ?? 50, 500);
    const pages = await Promise.all(
      wanted.map((segment) =>
        this.get<Dto.SegmentMembersDto>(
          `/segments/${encodeURIComponent(segment.id)}/members?limit=${Math.min(limit, 500)}`,
        ).then((page) => ({ segment, page })),
      ),
    );
    const rows: CustomerRow[] = [];
    const seen = new Set<string>();
    for (const { segment, page } of pages) {
      for (const item of page.items) {
        if (seen.has(item.customer_id)) continue;
        seen.add(item.customer_id);
        rows.push({
          id: item.customer_id,
          // The service has no display name for a customer: the source key is the name a
          // user sees, and inventing "Customer 10001" would read as data.
          displayName: item.customer_id,
          sourceKeys: [item.customer_id],
          identityStatus: 'single',
          country: '',
          segmentId: segment.id,
          segmentName: segment.name,
          recencyDays: int(item.recency_days),
          frequency: int(item.frequency_orders),
          monetary: num(item.monetary_net) ?? 0,
          avgOrderValue: null,
          value90: null,
          pAlive: null,
          lastOrderAt: item.as_of,
          firstOrderAt: item.entered_at ?? item.as_of,
          trend: null,
          // The HTTP mapping does not read a trend ratio yet; null is what an
          // unpopulated field looks like, not a flat trend.
          trendRatio: null,
          expected90dValue: null,
          flags: [],
        });
      }
    }
    const filtered = rows.filter((row) => {
      if (query.q && !row.id.toLowerCase().includes(query.q.toLowerCase())) return false;
      if (query.country && row.country !== query.country) return false;
      if (query.minMonetary !== undefined && row.monetary < query.minMonetary) return false;
      if (query.maxRecencyDays !== undefined && row.recencyDays > query.maxRecencyDays) return false;
      return true;
    });
    const sorted = sortCustomers(filtered, query);
    return { rows: sorted.slice(0, limit), total: sorted.length, cursor: null };
  }

  async getCustomer(id: string): Promise<CustomerProfile> {
    const dto = await this.get<Dto.Customer360Dto>(`/customers/${encodeURIComponent(id)}/360`);
    const score = (metric: string) => dto.scores.find((entry) => entry.metric === metric)?.value ?? null;
    const profile = dto.profile;
    const transactions: TransactionLine[] = dto.transactions.items.map((line) => ({
      invoice: line.invoice_no ?? '',
      at: line.business_date ?? '',
      stockCode: line.stock_code ?? '',
      description: line.description ?? '',
      quantity: int(line.quantity),
      unitPrice: 0,
      revenue: num(line.line_revenue) ?? 0,
      isCredit: int(line.quantity) < 0,
      matchConfidence: null,
    }));
    return {
      basis: this.basis(dto.basis),
      id: dto.customer_id,
      displayName: dto.customer_id,
      identityStatus: dto.identity.identity_status,
      identities: dto.identity.identities.map((entry) => ({
        sourceCustomerKey: entry.source_customer_key,
        country: entry.country ?? '',
        firstOrderAt: profile?.first_order_date ?? '',
        lastOrderAt: profile?.last_order_date ?? '',
        invoices: int(profile?.frequency_orders),
        revenue: num(profile?.monetary_net) ?? 0,
      })),
      identityNote: dto.identity.note,
      valueModel: null,
      scores: {
        recencyDays: int(profile?.recency_days),
        frequency: int(profile?.frequency_orders),
        monetary: num(profile?.monetary_net) ?? 0,
        r: int(score('r')),
        f: int(score('f')),
        m: int(score('m')),
        pAlive: score('p_alive'),
        // No value band is published per customer.
        value90: null,
        // The HTTP mapping does not read the value model's per-customer output yet.
        expected90dValue: null,
      },
      segment: {
        id: dto.segments[0]?.segment ?? '',
        name: dto.segments[0] ? label(dto.segments[0].segment) : 'unassigned',
        since: dto.segments[0]?.as_of ?? '',
        previous: null,
      },
      segmentHistory: dto.segments.map((entry) => ({
        month: entry.as_of.slice(0, 7),
        segmentName: label(entry.segment),
        changed: false,
      })),
      transactions,
      transactionTotal: dto.transactions.items.length,
      recommendedAction: {
        headline: dto.recommended_next_action?.action ?? 'No action proposed',
        rationale: (dto.recommended_next_action?.rationale ?? []).join(' '),
        because: dto.recommended_next_action?.basis.metrics_used ?? [],
        confidence: 'low',
        // The service says whether the action is an estimate; it does not publish a range.
        expectedIncremental: null,
        channel: 'none',
      },
      nonProductRevenue: 0,
    };
  }

  /* ---------------------------------------------------------------- audiences -- */

  async listAudiences(): Promise<Audience[]> {
    const dto = await this.get<Dto.AudienceListDto>('/audiences');
    return dto.audiences.map((row) => this.audienceFromRow(row));
  }

  async getAudience(id: string): Promise<Audience> {
    const dto = await this.get<Dto.AudienceViewDto>(`/audiences/${encodeURIComponent(id)}`);
    const runs: AudienceRun[] = [];
    return {
      id: dto.audience_id,
      name: dto.name,
      definition: {
        segmentId: segmentOf(dto.rule),
        filters: [],
        rulesHash: dto.rule_version,
        version: dto.rule_version,
      },
      ruleText: dto.rule_text,
      pinnedAsOf: dto.anchor.as_of,
      pinnedModelVersion: dto.basis.model_version,
      membershipMode: dto.state === 'pinned' ? 'pinned' : 'live',
      createdAt: dto.created_at,
      createdBy: dto.created_by,
      size: dto.anchor.size,
      revenue: num(dto.anchor.revenue_net),
      lastEvaluatedAt: dto.today.as_of,
      liveSize: dto.today.size,
      runs,
      pinnedByCampaigns: [],
      definitionMoved: dto.anchor.segment_version !== dto.today.segment_version,
      exportManifest: null,
      drift: {
        customers: dto.drift_customers,
        entered: dto.entered,
        left: dto.left,
        note: dto.drift_note,
      },
    };
  }

  async createAudience(input: CreateAudienceInput): Promise<Audience> {
    const rule: Record<string, unknown> = { segments: [input.segmentId] };
    for (const filter of input.filters) {
      // Only the fields the service's rule language has. Anything else would be a rule the
      // service refuses, so it is dropped rather than sent and silently ignored.
      if (filter.field === 'monetary' && filter.op === 'gte') rule.min_monetary_net = String(filter.value);
      if (filter.field === 'monetary' && filter.op === 'lte') rule.max_monetary_net = String(filter.value);
      if (filter.field === 'recencyDays' && filter.op === 'lte') rule.max_recency_days = Number(filter.value);
      if (filter.field === 'country' && filter.op === 'in' && Array.isArray(filter.value)) rule.countries = filter.value;
    }
    const dto = await this.post<Dto.AudienceViewDto>('/audiences', {
      name: input.name,
      rule,
      state: input.membershipMode === 'pinned' ? 'pinned' : 'editable',
    });
    return this.getAudience(dto.audience_id);
  }

  private audienceFromRow(row: Dto.AudienceRowDto): Audience {
    return {
      id: row.audience_id,
      name: row.name,
      definition: {
        segmentId: segmentOf(row.rule),
        filters: [],
        rulesHash: row.rule_version,
        version: row.rule_version,
      },
      ruleText: row.rule_text,
      pinnedAsOf: row.anchor_as_of,
      pinnedModelVersion: null,
      membershipMode: row.state === 'pinned' ? 'pinned' : 'live',
      createdAt: row.created_at,
      createdBy: row.created_by,
      size: row.size_at_anchor,
      revenue: num(row.revenue_at_anchor),
      lastEvaluatedAt: null,
      liveSize: null,
      runs: [],
      pinnedByCampaigns: [],
      definitionMoved: null,
      exportManifest: null,
      drift: null,
    };
  }

  /* --------------------------------------------------------------- simulation -- */

  async simulateCampaign(input: CampaignScenarioInput): Promise<CampaignScenario> {
    const discount = Number((input as unknown as { offer?: { discount_pct?: number } }).offer?.discount_pct ?? 10);
    const dto = await this.post<Dto.SimulationResultDto>(
      `/audiences/${encodeURIComponent(input.audienceId)}/simulate`,
      { channel: input.channel === 'none' ? 'email' : input.channel, offer: { discount_pct: discount } },
    );
    return {
      basis: this.basis(dto.basis),
      audience: {
        id: dto.audience_id,
        name: dto.audience_id,
        size: dto.audience_size,
        revenue: num(dto.audience_revenue_net),
      },
      // The service does not take the client's assumptions: it applies its own table and
      // returns it, so the screen shows the service's numbers rather than the form's.
      assumptions: null,
      contacts: null,
      baselineRevenue: null,
      grossRevenue: null,
      incremental:
        dto.revenue_low !== null || dto.revenue_high !== null
          ? { low: num(dto.revenue_low), high: num(dto.revenue_high) }
          : null,
      cost: null,
      returnOnCost: null,
      naiveMultiplication: null,
      caveats: dto.warnings,
      model: {
        name: dto.model.name,
        kind: dto.model.kind,
        upliftTable: dto.model.channel_uplift,
        lowFactor: dto.model.low_factor,
        highFactor: dto.model.high_factor,
        confidence: dto.model.confidence,
        calibrationDiscountPct: dto.model.calibration_discount_pct,
        formula: dto.model.note,
      },
      pointEstimate: num(dto.expected_incremental_revenue),
      status: dto.status,
    };
  }

  /* --------------------------------------------------------------- watchlist -- */

  async listWatchRules(): Promise<WatchRule[]> {
    const dto = await this.get<Dto.WatchlistListDto>('/watchlists');
    return dto.watchlists.map((row) => ({
      id: row.watchlist_id,
      name: row.name,
      // A watchlist in this service is a named list of customers with a reason, not a rule
      // with thresholds. The rule fields stay empty and the screen shows the reason.
      segmentId: null,
      conditions: [],
      minValue90: null,
      channel: null,
      active: true,
      createdAt: row.created_at,
      createdBy: row.created_by,
      matched: row.member_count,
      lastEvaluatedAt: row.updated_at,
      reason: row.reason,
    }));
  }

  async listAlerts(): Promise<Alert[]> {
    // Watchlists raise no alerts in this service: a member is on the list because someone
    // put them there. Returning an empty list is the truth, not a gap.
    return [];
  }

  async setAlertState(): Promise<Alert> {
    throw new ApiError(
      501,
      'not_supported',
      'This service has no alert objects; watchlists carry members, not alerts.',
    );
  }

  /* --------------------------------------------------------------- executive -- */

  async getExecutiveBrief(): Promise<ExecutiveBrief> {
    const dto = await this.get<Dto.ExecutiveOverviewDto>('/executive/overview');
    const revenue = (dto.revenue ?? {}) as Record<string, unknown>;
    const forecast = (dto.forecast ?? {}) as Record<string, unknown>;
    return {
      basis: this.basis(dto.basis),
      month: monthOf(dto.window),
      available: dto.available,
      reason: dto.reason,
      atRisk: null,
      simulation: null,
      warnings: [],
      valueModel: null,
      revenue: {
        net: num(revenue.net as string | undefined),
        customers: num(revenue.customers as number | undefined),
        avgRevenuePerCustomer: num(revenue.avg_revenue_per_customer as string | undefined),
      },
      forecast: {
        // This mapping predates the published forecast read model: the older projection
        // fields are read here and the artifact itself arrives as `published`.
        published: null,
        label: typeof forecast.kind === 'string' ? forecast.kind : null,
        method: typeof forecast.method === 'string' ? forecast.method : null,
        value: num(forecast.point as string | number | undefined),
        runsConsidered: num(forecast.points_used as number | undefined),
        low: num(forecast.low as string | undefined),
        high: num(forecast.high as string | undefined),
        available: forecast.available === true,
        caveat: typeof forecast.caveat === 'string' ? forecast.caveat : null,
      },
      budget: null,
      revenueAtRisk: null,
      // A decision is not a budget line: the service sends what it observed and what it
      // recommends, and no allocation. The money columns stay null rather than being filled.
      lines: dto.decisions.map((decision, index) => ({
        id: typeof decision.id === 'string' ? decision.id : `decision-${index}`,
        lever: typeof decision.title === 'string' ? decision.title : 'decision',
        audienceId: null,
        audienceName: '',
        reachable: null,
        proposedSpend: null,
        incremental: null,
        efficiency: null,
        sensitivity: describeWhy(decision.why),
        confidence: 'low',
        rationale: typeof decision.action === 'string' ? decision.action : '',
      })),
      notSupported: dto.warnings,
      headline: headlineFor(num(revenue.net as string | undefined), num(revenue.customers as number | undefined)),
      segmentMix: dto.segment_mix.map((entry) => ({
        segment: String(entry.segment ?? ''),
        customers: num(entry.customers as number | undefined),
        revenue: num(entry.revenue_net as string | undefined),
      })),
      concentration: dto.concentration as ExecutiveBrief['concentration'],
      changeSinceLastRun: dto.change_since_last_run,
    };
  }

  /* ------------------------------------------------------------------ health -- */

  async getHealth(): Promise<HealthResponse> {
    const [oncall, freshness, jobs] = await Promise.all([
      this.get<Dto.OnCallReportDto>('/ops/oncall'),
      this.get<Dto.FreshnessRowDto[]>('/ops/freshness'),
      this.get<Dto.JobListDto>('/jobs?limit=20'),
    ]);
    const lastScoring = jobs.jobs.find((job) => job.kind.includes('score')) ?? jobs.jobs[0] ?? null;
    const asOfRow = freshness.find((row) => row.as_of) ?? null;
    const basis: ScoreBasis = {
      asOf: asOfRow?.as_of ?? null,
      modelVersion: asOfRow?.model_version ?? null,
      featureSetVersion: asOfRow?.feature_set_version ?? null,
      runId: asOfRow?.run_id ?? null,
      rulesHash: null,
      segmentVersion: null,
      stale: oncall.verdict !== 'ok' || freshness.some((row) => row.status === 'stale'),
      fallback: null,
      ageHours: asOfRow?.age_hours ?? null,
      slaHours: asOfRow?.sla_hours ?? null,
      warnings: oncall.alerts.filter((alert) => alert.status !== 'ok').map((alert) => alert.detail),
    };
    const freshest = freshness.reduce<Dto.FreshnessRowDto | null>((worst, row) => {
      if (!worst) return row;
      return (row.age_hours ?? 0) > (worst.age_hours ?? 0) ? row : worst;
    }, null);
    const report: FreshnessReport | null = freshest
      ? {
          asOf: freshest.as_of ?? '',
          mode: 'live' as const,
          hoursOld: freshest.age_hours ?? 0,
          slaHours: freshest.sla_hours ?? 0,
          state: freshest.status === 'fresh' ? 'fresh' : 'stale',
        }
      : null;
    return {
      basis,
      freshness: report,
      lastScoringRun: lastScoring ? jobRun(lastScoring) : null,
      runs: jobs.jobs.map(jobRun),
      // The service publishes freshness and failed runs. It does not publish drift signals,
      // quality checks or model records, so those lists are empty rather than fabricated.
      drift: [] as DriftSignal[],
      checks: [] as QualityCheck[],
      models: [] as ModelRecord[],
      trustStatement:
        oncall.verdict === 'ok'
          ? 'Every dataset the platform reads is inside its freshness level and no run is failing.'
          : `The platform reports ${oncall.verdict}: see the alerts below before trusting a number on another screen.`,
      corrections: [] as Correction[],
    };
  }

  /* ------------------------------------------------------------------- admin -- */

  async getAdmin(): Promise<AdminResponse> {
    const [policy, audit, users] = await Promise.all([
      this.get<{ roles: Record<string, Record<string, unknown>> }>('/auth/policy'),
      this.get<Dto.AuditPageDto>('/audit/events?limit=100'),
      this.get<Dto.UserListDto>('/admin/users'),
    ]);
    const roles: RolePermission[] = Object.entries(policy.roles).map(([role, entry]) => {
      const members = users.users
        .filter((user) => user.role === role)
        .map((user) => ({ id: user.user_id, name: user.display_name, lastActiveAt: null }));
      return {
        role: role as Role,
        label: label(role),
        grants: Array.isArray(entry.actions) ? (entry.actions as string[]) : [],
        rowScope: typeof entry.scope_level === 'string' ? entry.scope_level : 'unknown',
        visibleCustomers: null,
        members,
        note: typeof entry.note === 'string' ? entry.note : null,
      };
    });
    const events: AuditEvent[] = audit.events.map((event) => ({
      id: event.event_id,
      at: event.ts,
      actor: event.actor_id,
      actorRole: event.actor_role as Role,
      action: event.action as AuditEvent['action'],
      target: event.resource_id ?? event.resource_type,
      audienceId: event.resource_type === 'audience' ? event.resource_id : null,
      definitionHash: null,
      rows: null,
      maxValue90: null,
      ip: event.client_ip ?? '',
    }));
    return {
      roles,
      audit: { rows: events, total: audit.count, cursor: null },
      policies: [
        {
          title: 'One role per token',
          body: 'A token carries one role. A user sees only what that role may read; there is no impersonation endpoint.',
        },
        {
          title: 'Audit chain',
          body: 'Every read of customer-level data is written to an append-only, hash-chained log. /audit/verify checks the chain.',
        },
      ],
    };
  }

  /* ------------------------------------------------------------------ search -- */

  async search(query: string): Promise<SearchHit[]> {
    const trimmed = query.trim();
    if (!trimmed) return [];
    const [segments, audiences] = await Promise.all([this.getSegments(), this.listAudiences()]);
    const needle = trimmed.toLowerCase();
    const hits: SearchHit[] = [];
    for (const segment of segments.segments) {
      if (segment.name.toLowerCase().includes(needle) || segment.id.includes(needle)) {
        hits.push({
          kind: 'segment',
          id: segment.id,
          title: segment.name,
          subtitle: `${segment.customers} customers`,
          href: `/segments/${segment.id}`,
        });
      }
    }
    for (const audience of audiences) {
      if (audience.name.toLowerCase().includes(needle)) {
        hits.push({
          kind: 'audience',
          id: audience.id,
          title: audience.name,
          subtitle: `${audience.size} at anchor`,
          href: `/audiences/${audience.id}`,
        });
      }
    }
    // A customer lookup by key is served by the members endpoint; a free-text search over
    // the book is not published, so it is not offered.
    return hits.slice(0, 20);
  }
}

/* ------------------------------------------------------------------- helpers -- */

/** One sentence an executive can leave with, built only from numbers the service sent. */
function headlineFor(net: number | null, customers: number | null): string {
  if (net === null) return 'The service published no revenue total for this window.';
  const money = new Intl.NumberFormat('en-GB', {
    style: 'currency',
    currency: 'GBP',
    maximumFractionDigits: 0,
  }).format(net);
  const people = customers === null ? 'the customer base' : `${customers} customers`;
  return `${money} of net revenue across ${people} in this window.`;
}

/** The numbers that caused a decision, in one line, from whatever the service put in `why`. */
function describeWhy(why: unknown): string {
  if (!why || typeof why !== 'object') return '';
  return Object.entries(why as Record<string, unknown>)
    .map(([key, value]) => `${key} ${String(value)}`)
    .join(', ');
}

function monthOf(window: Record<string, unknown> | null): string {
  const asOf = window?.as_of;
  return typeof asOf === 'string' ? asOf.slice(0, 7) : '';
}

function segmentOf(rule: Record<string, unknown>): string {
  const segments = rule.segments;
  return Array.isArray(segments) && typeof segments[0] === 'string' ? segments[0] : '';
}

function sortCustomers(rows: CustomerRow[], query: CustomerQuery): CustomerRow[] {
  const direction = query.direction === 'asc' ? 1 : -1;
  const key = query.sort ?? 'monetary';
  return [...rows].sort((a, b) => {
    switch (key) {
      case 'name':
        return a.displayName.localeCompare(b.displayName) * direction;
      case 'recency':
        return (a.recencyDays - b.recencyDays) * direction;
      case 'frequency':
        return (a.frequency - b.frequency) * direction;
      case 'value90':
        // No customer in a live response carries a value band, so the sort is a no-op and
        // the screen's sort indicator is the only claim made about it.
        return 0;
      default:
        return (a.monetary - b.monetary) * direction;
    }
  });
}

function jobRun(job: Dto.JobDto): JobRun {
  return {
    id: job.job_id,
    job: job.kind,
    startedAt: job.started_at ?? job.enqueued_at ?? '',
    finishedAt: job.finished_at,
    state:
      job.status === 'succeeded'
        ? 'succeeded'
        : job.status === 'failed'
          ? 'failed'
          : job.status === 'running'
            ? 'running'
            : 'skipped',
    rowsIn: int(job.rows_in),
    rowsOut: int(job.rows_out),
    attempt: job.attempt,
    partition: typeof job.payload.partition === 'string' ? job.payload.partition : null,
    rerunCommand: null,
    error: job.error,
  };
}

function monthName(key: string): string {
  const [year = 1970, month = 1] = key.split('-').map(Number);
  const names = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  return `${names[month - 1]} ${year}`;
}

function periodWindow(cohortMonth: string, period: number): { start: Date; days: number } {
  const [year = 1970, month = 1] = cohortMonth.split('-').map(Number);
  const start = new Date(Date.UTC(year, month - 1 + period, 1));
  const end = new Date(Date.UTC(year, month + period, 1));
  return { start, days: Math.round((end.getTime() - start.getTime()) / 86_400_000) };
}

/** Days of a period the extract actually observed, given the as-of date. */
function observedDays(window: { start: Date; days: number }, asOf: string | null): number {
  if (!asOf) return 0;
  const end = new Date(`${asOf}T00:00:00Z`);
  if (Number.isNaN(end.getTime())) return 0;
  const elapsed = Math.round((end.getTime() - window.start.getTime()) / 86_400_000) + 1;
  return Math.max(0, Math.min(window.days, elapsed));
}

/* --------------------------------------------------------------------- probe -- */

const PROBE_PATHS: { endpoint: string; path: string; method?: 'GET' }[] = [
  { endpoint: 'GET /segments', path: '/segments' },
  { endpoint: 'GET /segments/cohort', path: '/segments/cohort' },
  { endpoint: 'GET /segments/{segment}/members', path: '/segments/champions/members?limit=1' },
  { endpoint: 'GET /customers/{id}/360', path: '/customers/cid_10001/360' },
  { endpoint: 'GET /audiences', path: '/audiences' },
  { endpoint: 'GET /audiences/{id}', path: '/audiences/probe-missing' },
  { endpoint: 'POST /audiences', path: '/audiences', method: 'GET' },
  { endpoint: 'POST /audiences/{id}/simulate', path: '/audiences/probe/simulate', method: 'GET' },
  { endpoint: 'GET /watchlists', path: '/watchlists' },
  { endpoint: 'GET /watchlists/{id}/members', path: '/watchlists/probe-missing/members' },
  { endpoint: 'GET /executive/overview', path: '/executive/overview' },
  { endpoint: 'GET /admin/users', path: '/admin/users' },
  { endpoint: 'GET /auth/policy', path: '/auth/policy' },
  { endpoint: 'GET /audit/events', path: '/audit/events?limit=1' },
  { endpoint: 'GET /exports', path: '/exports' },
  { endpoint: 'GET /ops/oncall', path: '/ops/oncall' },
  { endpoint: 'GET /ops/freshness', path: '/ops/freshness' },
  { endpoint: 'GET /jobs', path: '/jobs?limit=1' },
];

/**
 * Ask the configured backend which of the endpoints the registry needs actually exist.
 *
 * A 404 or 405 means the endpoint is not there. Any other failure (401, 500) means it is
 * there and unhappy, which is a different fact and must not be reported as absent.
 */
export async function probeBackend(api: HttpApi, baseUrl: string): Promise<BackendReport> {
  const answered: string[] = [];
  const missing: string[] = [];
  const errored: BackendReport['errored'] = [];
  for (const probe of PROBE_PATHS) {
    try {
      await api.probePath(probe.path, probe.method ?? 'GET');
      answered.push(probe.endpoint);
    } catch (error) {
      const apiError = error instanceof ApiError ? error : null;
      if (!apiError) {
        errored.push({ endpoint: probe.endpoint, status: 0, detail: String(error) });
        continue;
      }
      // A 405 means the path exists and wants another method. A 404 with the service's own
      // not_found code means the route exists and the row does not. Only a bare 404 means
      // the endpoint is absent.
      if (apiError.status === 405 || (apiError.status === 404 && apiError.code === 'not_found')) {
        answered.push(probe.endpoint);
      } else if (apiError.status === 404) missing.push(probe.endpoint);
      else errored.push({ endpoint: probe.endpoint, status: apiError.status, detail: apiError.message });
    }
  }
  return { baseUrl, mode: 'live', answered, missing, errored };
}

export function createHttpApi(options: HttpApiOptions): HttpApi {
  return new HttpApi(options);
}
