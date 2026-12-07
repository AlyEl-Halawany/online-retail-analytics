/**
 * The demo's data, loaded from the read-model dumps in `data/`.
 *
 * These files are the single source of truth for every number the demo shows. They were
 * dumped from the warehouse after a real load of the extract, under the platform's own
 * rules and its own segment taxonomy, so the demo shows what the product computes rather
 * than what a fixture imagined. Money arrives as exact decimal strings; it is parsed once,
 * here, and never re-rounded on the way to a screen.
 *
 * A field the read models do not carry is absent from these types. That is deliberate: it
 * makes "the product has no such number" a compile error at the point of use, rather than
 * a plausible zero that reaches a chart.
 */
import clvFile from './data/clv.json';
import clvModelFile from './data/clv-model.json';
import cohortsFile from './data/cohorts.json';
import executiveFile from './data/executive.json';
import forecastFile from './data/forecast.json';
import customersFile from './data/customers.json';
import healthFile from './data/health.json';
import manifestFile from './data/manifest.json';
import revenueFile from './data/revenue.json';
import runsFile from './data/runs.json';
import segmentsFile from './data/segments.json';

/* ------------------------------------------------------------------ money ---- */

/** Parse a decimal string from the warehouse. Absent or unparseable stays null, never 0. */
export function money(value: string | null | undefined): number | null {
  if (value === null || value === undefined || value === '') return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

/** Parse a ratio the warehouse holds as a decimal string. */
export function ratio(value: string | null | undefined): number | null {
  return money(value);
}

/* --------------------------------------------------------------- segments ---- */

export interface SegmentRow {
  as_of: string;
  segment_version: string;
  segment: string;
  customers: number;
  revenue_net: string;
  avg_order_value: string;
  run_id: string;
  computed_at: string;
  revenue_share: string;
}

export interface SegmentsFile {
  source: string;
  as_of: string;
  segment_version: string;
  run_id: string;
  total_customers: number;
  total_revenue_net: string;
  segments: SegmentRow[];
  derived_from_facts: {
    note: string;
    by_segment: Record<string, { non_product_sales: string }>;
  };
}

export const SEGMENTS = segmentsFile as unknown as SegmentsFile;

/* --------------------------------------------------------------- customers ---- */

export interface CustomerRecord {
  customer_id: string;
  as_of: string;
  country: string;
  first_order_date: string;
  last_order_date: string;
  recency_days: number;
  frequency_orders: number;
  monetary_net: string;
  monetary_sales: string;
  monetary_gross: string;
  credit_value: string;
  credit_lines: number;
  units: number;
  distinct_products: number;
  active_months: number;
  avg_order_value: string;
  return_rate: string;
  tenure_days: number;
  revenue_last_90d: string;
  revenue_prior_90d: string;
  trend_ratio: string | null;
  rfm_recency_score: number;
  rfm_frequency_score: number;
  rfm_monetary_score: number;
  rfm_score: string;
  monetary_percentile: number;
  segment: string;
  segment_version: string;
  entered_at: string;
  is_current: boolean;
  feature_set_version: string;
  run_id: string;
}

export interface CustomersFile {
  source: string;
  as_of: string;
  count: number;
  totals: { monetary_net: string; monetary_sales: string };
  customers: CustomerRecord[];
}

export const CUSTOMERS = customersFile as unknown as CustomersFile;

/* ----------------------------------------------------------------- cohorts ---- */

export interface CohortCellRow {
  cohort_month: string;
  period: number;
  customers: number;
}

export interface CohortsFile {
  source: string;
  as_of: string;
  definition: string;
  partial_month: { month: string; days_observed: number; days_in_month: number };
  cohorts: { month: string; size: number }[];
  cells: CohortCellRow[];
  pooled: { period: number; at_risk: number; retained: number; retention: string }[];
}

export const COHORTS = cohortsFile as unknown as CohortsFile;

/* ----------------------------------------------------------------- revenue ---- */

export interface RevenueMonth {
  month: string;
  sales: string;
  product_sales: string;
  returns_product: string;
  net: string;
  non_product_sales: string;
  customers: number;
  invoices: number;
  facts: number;
  partial: boolean;
}

export interface RevenueFile {
  source: string;
  as_of: string;
  definition: string;
  totals: { sales: string; product_sales: string; returns_product: string; net: string };
  months: RevenueMonth[];
}

export const REVENUE = revenueFile as unknown as RevenueFile;

/* ------------------------------------------------------------------ health ---- */

export interface HealthFile {
  as_of: string;
  load_batch: {
    batch_id: string;
    dataset: string;
    source_name: string;
    source_sha256: string;
    received_at: string;
    business_min: string;
    business_max: string;
    rows_read: number;
    facts_written: number;
    quarantined: number;
    fact_schema_version: string;
  }[];
  job_runs: {
    run_id: string;
    job: string;
    batch_id: string;
    started_at: string;
    finished_at: string;
    status: string;
    rows_in: number;
    rows_out: number;
    error: string | null;
  }[];
  feature_runs: {
    run_id: string;
    as_of: string;
    feature_set_version: string;
    mode: string;
    customers: number;
    window_from: string | null;
    duration_ms: number;
    computed_at: string;
  }[];
  freshness: {
    dataset: string;
    as_of: string;
    refreshed_at: string;
    run_id: string;
    model_version: string;
    feature_set_version: string;
    sla_hours: number;
    row_count: number;
    updated_at: string;
  }[];
  transform_stats: {
    run_id: string;
    batch_id: string;
    seq: number;
    transform: string;
    policy: string;
    rows_in: number;
    rows_out: number;
    dropped: number;
    flagged: number;
    detail: string;
  }[];
  quality_checks: {
    name: string;
    status: string;
    headline: string;
    expected: string;
    detail: string[];
  }[];
  quality_summary: { total: number; passed: number; failed: number; skipped: number };
}

export const HEALTH = healthFile as unknown as HealthFile;

/* -------------------------------------------------------------------- runs ---- */

export interface RunsFile {
  as_of: string;
  segment_definitions: {
    segment_version: string;
    name: string;
    rules_hash: string;
    as_of: string;
    created_at: string;
  }[];
  scoring_runs: {
    run_id: string;
    as_of: string;
    model_version: string;
    feature_set_version: string;
    source: string;
    score_rows: number;
    customers: number;
  }[];
  metrics: { metric: string; unit: string; source: string; model_version: string }[];
}

export const RUNS = runsFile as unknown as RunsFile;

/* ---------------------------------------------------------------- manifest ---- */

export interface ManifestFile {
  generated_at: string;
  as_of: string;
  source: string;
  customers: number;
  files: { file: string; bytes: number; rows: number; shape: string }[];
}

export const MANIFEST = manifestFile as unknown as ManifestFile;

/* ------------------------------------------------------------- segment names ---- */

/**
 * The labels the interface shows for the platform's segment ids. The ids are the service's;
 * the words are the product's. Anything not in this map is shown with its id, because a
 * prettier name invented here would be a label the rules never emit.
 */
export const SEGMENT_LABEL: Record<string, string> = {
  champions: 'Champions',
  loyal: 'Loyal',
  potential_loyalist: 'Potential Loyalist',
  new: 'New',
  promising: 'Promising',
  need_attention: 'Need Attention',
  cannot_lose: 'Cannot Lose',
  at_risk: 'At Risk',
  at_risk_low_value: 'At Risk - Low Value',
  hibernating: 'Hibernating',
};

export function segmentLabel(id: string): string {
  return SEGMENT_LABEL[id] ?? id;
}

/** The window the load covers, taken from the revenue series rather than hard-coded. */
export const WINDOW_START = REVENUE.months[0]?.month ?? '';
export const WINDOW_END = REVENUE.months[REVENUE.months.length - 1]?.month ?? '';
export const AS_OF = CUSTOMERS.as_of;

/* ---------------------------------------------------------------- forecast ---- */

/**
 * The published forecast, one artifact per as-of date, read back through the API's own
 * repository. It carries the model that won a rolling-origin backtest, the losing
 * candidates with their own numbers, and the caveat in the service's words.
 */
export interface ForecastFile {
  available: boolean;
  kind: string;
  as_of: string;
  target_month: string;
  model: string;
  model_version: string;
  feature_set_version: string;
  training_window: { start: string; end: string; complete_months: number };
  interval_method: string;
  backtest: { method: string; origins: number; mae: string; mape: number; bias: string } | null;
  points: { horizon: number; target_month: string; point: string; low_80: string; high_80: string }[];
  rejected: {
    model: string;
    specification: string;
    design: string;
    verdict: string;
    mae?: number;
    mape?: number;
    origins?: number;
    by_horizon?: Record<string, { mae: number; mape: number; bias?: number; origins?: number }>;
  }[];
  caveat: string;
  run_id: string;
  computed_at: string;
}

export const FORECAST = forecastFile as unknown as ForecastFile;

/* --------------------------------------------------------------- executive ---- */

/** The executive overview exactly as the service returned it, simulation block included. */
export interface ExecutiveFile {
  available: boolean;
  reason: string | null;
  window: { as_of: string; runs_considered: number; segment_version: string; run_id: string };
  revenue: { net: string; customers: number; avg_revenue_per_customer: string };
  segment_mix: { segment: string; customers: number; revenue_net: string; revenue_share: number }[];
  concentration: { available: boolean; top_customers: number; customers: number; share: number };
  forecast: ForecastFile;
  simulation: {
    available: boolean;
    audience_name: string | null;
    channel: string | null;
    expected_incremental_revenue: string | null;
    revenue_low: string | null;
    revenue_high: string | null;
    confidence: number | null;
    assumption_version: string | null;
    assumption_not_measured: boolean;
    note: string | null;
    warnings: string[];
  } | null;
  warnings: string[];
}

export const EXECUTIVE = executiveFile as unknown as ExecutiveFile;

/* --------------------------------------------------------------------- clv ---- */

/** Per-customer expected 90-day value and survival probability, keyed by customer id. */
export const CLV = clvFile as unknown as Record<
  string,
  { expected_90d_value: string; p_alive: number }
>;

/** The value model behind those numbers: what it is, and what it cannot do. */
export interface ClvModelFile {
  available: boolean;
  kind: string;
  as_of: string;
  model: string;
  model_version: string;
  feature_set_version: string;
  training_window: {
    features_at: string;
    horizon_days: number;
    customers_scored: number;
    customers_excluded_no_tenure: number;
  };
  holdout: { window: string; customers: number; method: string };
  backtest: {
    mae: string;
    rmse: string;
    spearman: number;
    top_decile_capture: number;
    bias_share: number;
    baseline_model: string;
    baseline_mae: string;
  };
  candidates: Record<string, unknown>;
  caveat: string;
  run_id: string;
  computed_at: string;
}

export const CLV_MODEL = clvModelFile as unknown as ClvModelFile;

/** A customer's value row, or null when the model did not score that customer. */
export function clvFor(customerId: string): { expected: number | null; pAlive: number | null } {
  const row = CLV[customerId];
  if (!row) return { expected: null, pAlive: null };
  return { expected: money(row.expected_90d_value), pAlive: row.p_alive };
}
