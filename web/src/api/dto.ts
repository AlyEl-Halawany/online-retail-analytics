/**
 * The shapes the service actually returns, transcribed from `api/app/schemas.py`.
 *
 * These are deliberately separate from `contract.ts`. `contract.ts` is what the product
 * renders; this file is what the wire carries. Keeping them apart is what lets the
 * adapter absorb the differences in one place: nullable bases, decimal money as strings,
 * four identity states instead of three, and no 90-day value at all.
 *
 * Nothing here may be used by a component. If a screen needs a value, it comes from
 * `contract.ts`, and the adapter is responsible for having put it there.
 */

export type IsoDate = string;
export type Iso = string;
/** Decimals cross the wire as strings so no precision is lost in a float. */
export type Decimal = string;

export interface DatasetBasisDto {
  as_of: IsoDate | null;
  refreshed_at: Iso | null;
  run_id: string | null;
  model_version: string | null;
  feature_set_version: string | null;
  age_hours: number | null;
  sla_hours: number | null;
  status: 'fresh' | 'stale' | 'unknown';
}

export interface BasisDto {
  as_of: IsoDate | null;
  model_version: string | null;
  feature_set_version: string | null;
  run_id: string | null;
  computed_at: Iso | null;
  age_hours: number | null;
  sla_hours: number | null;
  stale: boolean;
  datasets: Record<string, DatasetBasisDto>;
  warnings: string[];
}

export interface IdentityRefDto {
  customer_id: string;
  source_system: string;
  source_customer_key: string;
  country: string | null;
  status: string;
  link_status: string | null;
}

export interface IdentityLinkDto {
  link_id: string;
  other_customer_id: string;
  method: string;
  confidence: number | null;
  status: 'proposed' | 'confirmed' | 'rejected';
  evidence: string;
  asserted_by: string | null;
  asserted_at: Iso | null;
  reviewed_by: string | null;
  reviewed_at: Iso | null;
}

export interface IdentityDto {
  customer_id: string;
  identity_status: 'single' | 'linked' | 'proposed_link' | 'unattributed';
  is_merged: boolean;
  identities: IdentityRefDto[];
  links: IdentityLinkDto[];
  note: string;
}

export interface ProfileDto {
  customer_id: string;
  as_of: IsoDate;
  country: string | null;
  first_order_date: IsoDate | null;
  last_order_date: IsoDate | null;
  recency_days: number | null;
  frequency_orders: number | null;
  monetary_net: Decimal | null;
  units: number | null;
  distinct_products: number | null;
  active_months: number | null;
  avg_order_value: Decimal | null;
  return_rate: number | null;
  feature_set_version: string;
  run_id: string | null;
  computed_at: Iso | null;
}

export interface ScoreDto {
  customer_id: string;
  metric: string;
  as_of: IsoDate;
  model_version: string;
  value: number | null;
  percentile: number | null;
  unit: string | null;
  source: 'model' | 'rule';
  feature_set_version: string;
  run_id: string | null;
  computed_at: Iso | null;
}

export interface SegmentMembershipDto {
  customer_id: string;
  segment: string;
  segment_version: string;
  as_of: IsoDate;
  entered_at: IsoDate | null;
  is_current: boolean;
  run_id: string | null;
}

export interface ActivityLineDto {
  customer_id: string | null;
  fact_id: string;
  seq: number;
  invoice_no: string | null;
  business_date: IsoDate | null;
  fact_kind: string | null;
  stock_code: string | null;
  description: string | null;
  quantity: number | null;
  line_revenue: Decimal | null;
}

export interface TransactionsBlockDto {
  items: ActivityLineDto[];
  limit: number;
  source: string;
  full_history_endpoint: string;
  note: string;
}

export interface ActionBasisDto {
  source: 'rule' | 'rule_fallback' | 'model';
  segment: string | null;
  as_of: IsoDate | null;
  model_version: string | null;
  feature_set_version: string | null;
  run_id: string | null;
  stale: boolean;
  metrics_used: string[];
}

export interface NextActionDto {
  action: string;
  segment: string | null;
  rationale: string[];
  priority: number;
  is_estimate: boolean;
  basis: ActionBasisDto;
}

export interface LinkedIdentityTotalsDto {
  customer_id: string;
  profile: ProfileDto | null;
  scores: ScoreDto[];
  segments: string[];
}

export interface LinkedTotalsDto {
  aggregation: 'explicit_sum_of_identities';
  identities: LinkedIdentityTotalsDto[];
  monetary_net: Decimal | null;
  caveat: string;
}

export interface Customer360Dto {
  customer_id: string;
  identity: IdentityDto;
  profile: ProfileDto | null;
  scores: ScoreDto[];
  segments: SegmentMembershipDto[];
  transactions: TransactionsBlockDto;
  recommended_next_action: NextActionDto | null;
  linked_totals: LinkedTotalsDto | null;
  basis: BasisDto;
}

export interface TransactionLineDto {
  fact_id: string;
  invoice_no: string | null;
  business_date: IsoDate | null;
  fact_kind: string | null;
  stock_code: string | null;
  description: string | null;
  quantity: number | null;
  line_revenue: Decimal | null;
  customer_key: string | null;
}

export interface TransactionPageDto {
  customer_id: string;
  items: TransactionLineDto[];
  limit: number;
  row_cap: number;
  truncated: boolean;
  duration_ms: number;
  include_linked: boolean;
  basis: BasisDto;
  note: string;
}

export interface SegmentSummaryRowDto {
  as_of: IsoDate;
  segment_version: string;
  segment: string;
  customers: number;
  revenue_net: Decimal;
  avg_order_value: Decimal | null;
  run_id: string | null;
  computed_at: Iso | null;
}

export interface SegmentSummaryDto {
  as_of: IsoDate | null;
  segment_version: string | null;
  rows: SegmentSummaryRowDto[];
  basis: BasisDto;
}

export interface SegmentDefinitionRowDto {
  segment_version: string;
  name: string;
  rules_hash: string;
  as_of: IsoDate | null;
  created_at: Iso | null;
}

export interface SegmentMemberRowDto {
  customer_id: string;
  segment: string;
  segment_version: string;
  as_of: IsoDate;
  entered_at: IsoDate | null;
  monetary_net: Decimal | null;
  recency_days: number | null;
  frequency_orders: number | null;
}

export interface SegmentMembersDto {
  segment: string;
  as_of: IsoDate | null;
  segment_version: string | null;
  items: SegmentMemberRowDto[];
  truncated: boolean;
  basis: BasisDto;
}

export interface CohortCellDto {
  cohort_month: string;
  period: number;
  customers: number;
}

export interface CohortMatrixDto {
  as_of: IsoDate | null;
  cells: CohortCellDto[];
  basis: BasisDto;
}

export interface AudienceExportRowDto {
  audience_id: string;
  segment: string;
  segment_version: string;
  definition_hash: string;
  as_of: IsoDate;
  row_count: number;
  checksum: string;
  path: string;
  created_by: string;
  run_id: string | null;
  created_at: Iso | null;
  status: string;
  verified_at: Iso | null;
  verify_result: string | null;
}

export interface AudienceListDto {
  exports: AudienceExportRowDto[];
  count: number;
}

export interface JobEventDto {
  seq: number;
  ts: Iso;
  status: string;
  message: string | null;
}

export interface LogLineDto {
  ts: Iso;
  level: string;
  message: string;
}

export interface JobDto {
  job_id: string;
  kind: string;
  status: string;
  priority: number;
  as_of: IsoDate | null;
  requested_by: string | null;
  enqueued_at: Iso | null;
  started_at: Iso | null;
  finished_at: Iso | null;
  attempt: number;
  max_attempts: number;
  duration_ms: number | null;
  rows_in: number | null;
  rows_out: number | null;
  error: string | null;
  error_class: string | null;
  payload: Record<string, unknown>;
}

export interface JobDetailDto extends JobDto {
  events: JobEventDto[];
  log_tail: LogLineDto[];
  rerun_command: string;
}

export interface JobListDto {
  jobs: JobDto[];
  count: number;
}

export interface FreshnessRowDto {
  dataset: string;
  as_of: IsoDate | null;
  refreshed_at: Iso | null;
  run_id: string | null;
  model_version: string | null;
  feature_set_version: string | null;
  sla_hours: number | null;
  row_count: number | null;
  status: 'fresh' | 'stale' | 'unknown';
  age_hours: number | null;
}

export interface OpsAlertDto {
  id: string;
  status: 'ok' | 'firing' | 'skipped' | 'not_implemented';
  severity: string | null;
  detail: string;
}

export interface FailedRunDto {
  job_id: string;
  kind: string;
  status: string;
  attempt: number;
  max_attempts: number;
  error: string | null;
  error_class: string | null;
  finished_at: Iso | null;
  as_of: IsoDate | null;
  input_hash: string | null;
  log_tail: LogLineDto[];
  rerun_command: string;
}

export interface OnCallReportDto {
  generated_at: Iso;
  verdict: 'ok' | 'degraded' | 'failing';
  question: string;
  answer: Record<string, unknown>;
  freshness: FreshnessRowDto[];
  alerts: OpsAlertDto[];
  failed_runs: FailedRunDto[];
  queue: Record<string, number>;
}

export interface AuditEventDto {
  seq: number;
  event_id: string;
  ts: Iso;
  actor_id: string;
  actor_role: string;
  action: string;
  resource_type: string;
  resource_id: string | null;
  as_of: IsoDate | null;
  outcome: string;
  reason: string | null;
  request_id: string | null;
  client_ip: string | null;
  detail: string | null;
  prev_hash: string;
  row_hash: string;
}

export interface AuditPageDto {
  events: AuditEventDto[];
  count: number;
  filters: Record<string, unknown>;
}

export interface AuditChainDto {
  ok: boolean;
  checked: number;
  head: string | null;
  first_bad_seq: number | null;
  reason: string | null;
}

export interface MeDto {
  user_id: string;
  email: string;
  display_name: string;
  role: string;
  scope: Record<string, unknown>;
  limits: Record<string, unknown>;
  policy: Record<string, unknown>;
}

export interface TokenDto {
  access_token: string;
  token_type: string;
  expires_in: number;
  expires_at: Iso;
}

export interface HealthDto {
  status: string;
  engine: string;
  version: string;
  analytical_lane: Record<string, unknown>;
}

/* ---------------------------------------------------------------------------
 * Saved audiences, simulation, watchlists, executive overview, role admin.
 *
 * Added with the app tier that serves them. Read off `api/app/schemas.py` and the
 * request models in `api/app/routes/{audiences,watchlists,admin}.py`.
 * ------------------------------------------------------------------------- */

export interface AudienceAnchorDto {
  run_id: string;
  as_of: IsoDate;
  segment_version: string | null;
  size: number;
  revenue_net: Decimal | null;
}

export interface AudienceTodayDto {
  as_of: IsoDate | null;
  segment_version: string | null;
  size: number;
  revenue_net: Decimal;
}

export interface AudienceRowDto {
  audience_id: string;
  name: string;
  rule: Record<string, unknown>;
  rule_text: string;
  rule_version: string;
  anchor_run_id: string;
  anchor_as_of: IsoDate;
  anchor_segment_version: string | null;
  size_at_anchor: number;
  revenue_at_anchor: Decimal | null;
  state: 'pinned' | 'editable';
  created_by: string;
  created_at: Iso | null;
  updated_at: Iso | null;
}

export interface AudienceListDto {
  audiences: AudienceRowDto[];
  count: number;
}

export interface AudienceViewDto {
  audience_id: string;
  name: string;
  rule: Record<string, unknown>;
  rule_text: string;
  rule_version: string;
  state: 'pinned' | 'editable';
  anchor: AudienceAnchorDto;
  today: AudienceTodayDto;
  drift_customers: number;
  entered: number;
  left: number;
  drift_note: string;
  created_by: string;
  created_at: Iso | null;
  basis: BasisDto;
  warnings: string[];
  feature_set_version: string | null;
}

export interface AudienceMemberDto {
  customer_id: string;
  segment: string | null;
  monetary_net: Decimal | null;
  added_at: Iso;
}

export interface AudienceMembersDto {
  audience_id: string;
  anchor_as_of: IsoDate;
  items: AudienceMemberDto[];
  count: number;
  truncated: boolean;
  source: string;
  basis: BasisDto;
}

export interface SimulationModelDto {
  name: string;
  kind: 'assumption' | 'model';
  channel_uplift: Record<string, number>;
  low_factor: number | null;
  high_factor: number | null;
  confidence: number | null;
  calibration_discount_pct: number | null;
  note: string | null;
}

export interface SimulationResultDto {
  simulation_id: string | null;
  audience_id: string;
  channel: string;
  offer: Record<string, unknown>;
  status: 'ok' | 'refused';
  expected_incremental_revenue: Decimal | null;
  revenue_low: Decimal | null;
  revenue_high: Decimal | null;
  confidence: number | null;
  audience_size: number;
  audience_revenue_net: Decimal | null;
  model: SimulationModelDto;
  basis: BasisDto;
  warnings: string[];
  created_at: Iso | null;
}

export interface SimulationHistoryDto {
  simulations: Record<string, unknown>[];
  count: number;
}

export interface WatchlistRowDto {
  watchlist_id: string;
  name: string;
  reason: string;
  created_by: string;
  created_at: Iso | null;
  updated_at: Iso | null;
  member_count: number;
}

export interface WatchlistListDto {
  watchlists: WatchlistRowDto[];
  count: number;
}

export interface WatchlistMemberRowDto {
  customer_id: string;
  note: string | null;
  added_by: string;
  added_at: Iso;
  segments: string[];
}

export interface WatchlistMembersDto {
  watchlist_id: string;
  name: string;
  reason: string;
  items: WatchlistMemberRow[];
  count: number;
  withheld_out_of_scope: number;
  truncated: boolean;
  basis: BasisDto;
}

export interface WatchlistMemberRow {
  customer_id: string;
  note: string | null;
  added_by: string;
  added_at: Iso;
  segments: string[];
}

export interface WatchlistMemberAckDto {
  watchlist_id: string;
  customer_id: string;
  removed: boolean;
  added_at: Iso | null;
}

/**
 * The executive overview is deliberately loose on the wire: the repository builds the
 * blocks as dictionaries and the service does not pin their keys. Typing them narrowly
 * here would be a guess, so the blocks stay `Record<string, unknown>` and the adapter
 * reads the keys it renders, leaving anything else untouched.
 */
export interface ExecutiveOverviewDto {
  available: boolean;
  reason: string | null;
  window: Record<string, unknown> | null;
  revenue: Record<string, unknown> | null;
  segment_mix: Record<string, unknown>[];
  concentration: Record<string, unknown>;
  forecast: Record<string, unknown>;
  series: Record<string, unknown>[];
  change_since_last_run: Record<string, unknown>;
  decisions: Record<string, unknown>[];
  basis: BasisDto;
  warnings: string[];
}

export interface UserRowDto {
  user_id: string;
  email: string;
  display_name: string;
  role: string;
  allowed_segments: string[] | null;
  is_active: boolean;
}

export interface UserListDto {
  users: UserRowDto[];
  count: number;
}

/* ------------------------------------------------------------------ requests ---- */

export interface AudienceCreateBody {
  name: string;
  rule: Record<string, unknown>;
  state: 'pinned' | 'editable';
}

export interface SimulationRequestBody {
  channel: string;
  offer: Record<string, unknown>;
}

export interface WatchlistCreateBody {
  name: string;
  reason: string;
}

export interface WatchlistMemberAddBody {
  customer_id: string;
  note?: string | null;
}

export interface UserUpdateBody {
  role?: string | null;
  allowed_segments?: string[] | null;
  is_active?: boolean | null;
}

export interface ExportListDto {
  exports: AudienceExportRowDto[];
  count: number;
}
