/**
 * THE CONTRACT.
 *
 * This file is the only place a wire shape is allowed to exist. Components import
 * types from here; `client.ts` is the only module that talks to a transport. When the
 * FastAPI service from the audit's Section 3 lands, it replaces the mock behind
 * `client.ts` and nothing in `src/routes` or `src/components` changes.
 *
 * Two shapes here are load-bearing decisions rather than conveniences, and both come
 * straight out of the audit:
 *
 * 1. `ScoreBasis` is REQUIRED on every response that carries a score. The audit says
 *    "A score with no version and no date is not allowed on screen" and that a stale
 *    model must fall back to the rule-based segment *and say so*. Making the basis a
 *    non-optional field of the response type means a component cannot render a score
 *    without having the version, the as_of and the fallback state in hand. That is
 *    enforced by the type system rather than by review.
 *
 * 2. There is no `Customer` with a merged identity. There is a `CustomerProfile` that
 *    holds one or more `SourceIdentity` records and an explicit `identityStatus`. The
 *    audit is blunt that this file has no key to merge on, so the type refuses to
 *    offer one. `identityStatus` uses the four states the service reports:
 *    `single | linked | proposed_link | unattributed`. A `linked` customer is two records
 *    the service believes are one person; a `proposed_link` is a link nobody has confirmed.
 *    Neither is merged on screen, and the type offers no merged customer to render.
 */

export type Iso = string; // ISO 8601 instant, UTC, e.g. '2026-12-07T04:10:00Z'
export type IsoDate = string; // ISO calendar date, e.g. '2026-12-06'
export type Month = string; // 'YYYY-MM'

export type Role = 'analyst' | 'marketing' | 'executive' | 'admin';

export type SegmentId = string;

/* ------------------------------------------------------------------ basis ---- */

/** The provenance every score on screen must carry. Never optional. */
export interface ScoreBasis {
  /**
   * Business date the scores were computed as of, or null when the service does not know.
   *
   * Nullable on purpose. The service reports a basis per dataset and the oldest input
   * wins, so a partially refreshed platform can honestly have no as-of at all. A date
   * invented here would be the one number on the screen nobody could trace.
   */
  asOf: IsoDate | null;
  /** Model version that produced the scores, or null when the service did not say. */
  modelVersion: string | null;
  /** Feature set the model was trained against. */
  featureSetVersion: string | null;
  /** Scoring run identifier, so a number can be traced to a job_run row. */
  runId: string | null;
  /** Hash of the segment rules that produced the labels, null when not published. */
  rulesHash: string | null;
  /** Version of the segment definition, such as `rfm:fs1`, null when not published. */
  segmentVersion: string | null;
  /** True when `asOf` is past the freshness service level. */
  stale: boolean;
  /** Non-null when scores are rule-based because the model is stale or withheld. */
  fallback: ScoreFallback | null;
  /** Hours since the freshest input, when the service reports it. */
  ageHours?: number | null;
  /** The service level that age is measured against, in hours. */
  slaHours?: number | null;
  /** What the service wants a reader to know about this response's freshness. */
  warnings?: string[];
}

export interface ScoreFallback {
  reason: 'stale-model' | 'gate-failed' | 'no-model';
  /** What is on screen instead, in the words the product uses. */
  label: string;
}

export interface DataScope {
  /**
   * The counts behind the current view. Each is nullable because the service reports
   * some of them on one endpoint and not at all on another: a customer count comes from
   * the segment summary, while invoice and fact-row counts are not published. A zero here
   * would be a claim, so an unreported count is null and renders as unknown.
   */
  factRows: number | null;
  customers: number | null;
  invoices: number | null;
  revenue: number | null;
  currency: 'GBP';
  /** Facts with no customer key. Held as their own bucket, never allocated. */
  unattributedRows: number | null;
  unattributedRevenue: number | null;
  windowStart: IsoDate | null;
  windowEnd: IsoDate | null;
}

/* ---------------------------------------------------------------- session ---- */

export interface SessionUser {
  id: string;
  name: string;
  role: Role;
  /** Roles this user may switch into. An admin can inspect any role's surface. */
  assumedRoles: Role[];
}

export interface Session {
  user: SessionUser;
  basis: ScoreBasis;
  scope: DataScope;
}

/* --------------------------------------------------------------- segments ---- */

export type SegmentConfidence = 'ok' | 'small-sample' | 'catch-all';

export interface Segment {
  id: SegmentId;
  name: string;
  /**
   * The ordered rule that assigns this label, or null when the service did not send one.
   *
   * The service publishes a segment version and a rules hash but not the rule text per
   * segment, so on live data this is null and the screen says the rule is not published
   * rather than inventing a sentence a user might audit against.
   */
  rule: string | null;
  /** 1-based position in the ordered rules, or null when the service did not say. */
  ruleIndex: number | null;
  customers: number;
  /** Share of the book, computed from the service's own totals. */
  customerShare: number;
  revenue: number;
  revenueShare: number;
  /** Null when the service does not report the average for this segment. */
  avgRecencyDays: number | null;
  avgFrequency: number | null;
  avgMonetary: number | null;
  /**
   * Expected 90-day value, 10th/50th/90th percentile. Never a bare point estimate, and
   * null when no model produced one: the service's segment summary carries no value band.
   */
  value90: { p10: number; p50: number; p90: number } | null;
  /** Change in customer count against the previous scoring run, null when not reported. */
  changeVsPrevRun: number | null;
  /** Null when the service does not label the segment's sample size. */
  confidence: SegmentConfidence | null;
  /** Share of the segment's revenue that is non-product, null when not reported. */
  nonProductRevenueShare: number | null;
}

export interface SegmentsResponse {
  basis: ScoreBasis;
  segments: Segment[];
  totalCustomers: number;
  totalRevenue: number;
  /** Customers matching no ordered rule, null when the service does not report a catch-all. */
  unassigned: number | null;
}

/* ---------------------------------------------------------------- cohorts ---- */

export interface CohortCell {
  /** Months since the cohort's first invoice. 0 is the acquisition month. */
  period: number;
  /** Distinct customers who ordered in that period. */
  retained: number;
  /** retained / cohortSize, unrounded. */
  retention: number;
  /**
   * True when the observation window for this cell is incomplete. The extract ends
   * mid-month, so the last diagonal is partially observed and everything past it is
   * not observable at all. A censored cell's `retention` is an estimate over the
   * observed days only, and the UI must not draw it as if it were complete.
   */
  censored: boolean;
  /** Days of the period actually observed. Equals the period length when complete. */
  observedDays: number;
  periodDays: number;
}

export interface Cohort {
  month: Month;
  /** Label as the product shows it, e.g. 'Mar 2011'. */
  label: string;
  size: number;
  cells: CohortCell[];
}

export interface CohortsResponse {
  basis: ScoreBasis;
  cohorts: Cohort[];
  /** Pooled retention by period: total retained / total customers at risk. */
  pooled: { period: number; retention: number; censored: boolean }[];
  /** Unweighted mean, kept because the old build published it and it must be comparable. */
  unweighted: { period: number; retention: number }[];
  /** Why the last diagonal is short. Rendered next to the legend, not in a footnote. */
  censoringNote: string;
  /** Share of customers with exactly one invoice, null when the service does not publish it. */
  singleInvoiceShare: number | null;
}

/* --------------------------------------------------------------- revenue ---- */

export interface RevenuePoint {
  month: Month;
  label: string;
  /** Realised revenue. Null on months that have not happened. */
  actual: number | null;
  /** Scenario point estimate. Null on months that have happened. */
  estimate: number | null;
  /** Interval bounds. Null where the band is not defined. */
  lower: number | null;
  upper: number | null;
  /**
   * True on the final month of the window, which the extract observes for part of its
   * days. A partial month is not comparable to a full one, and a chart that plots it as
   * a full point invents a cliff at the right edge of the series.
   */
  partial: boolean;
  kind: 'actual' | 'scenario';
}

/* ---------------------------------------------------------------- forecast ---- */

export interface ForecastPoint {
  horizon: number;
  targetMonth: Month;
  point: number;
  low80: number;
  high80: number;
}

export interface ForecastCandidate {
  model: string;
  specification: string;
  /** How the candidate was scored. Not the same method for every candidate, so it is per row. */
  design: string;
  verdict: string;
  /** Mean absolute error over the candidate's own scoring design, null when it reports none. */
  mae: number | null;
  /** Mean absolute percentage error, as a percentage. */
  mape: number | null;
  /** Origin-horizon pairs scored, null when the candidate was not scored on a rolling backtest. */
  origins: number | null;
}

export interface ForecastReadModel {
  available: boolean;
  reason: string | null;
  asOf: IsoDate;
  model: string;
  modelVersion: string;
  featureSetVersion: string;
  trainingWindow: { start: IsoDate; end: IsoDate; completeMonths: number };
  /** What the band is, in the service's own words. Never described as a confidence interval. */
  intervalMethod: string;
  backtest: { method: string; origins: number; mae: number; mape: number; bias: number } | null;
  points: ForecastPoint[];
  /** The candidates that lost the backtest, with their own numbers. */
  rejected: ForecastCandidate[];
  caveat: string;
  runId: string;
  computedAt: Iso;
}

export interface RetiredForecast {
  label: string;
  /** Kept so the reason it was retired is visible on the same screen as its successor. */
  points: { month: Month; estimate: number; lower: number; upper: number }[];
  note: string;
}

export interface RevenueResponse {
  basis: ScoreBasis;
  points: RevenuePoint[];
  /** Where the band comes from, in plain words, or null when the service publishes no band. */
  bandSource: string | null;
  /** Backtest error the band is built from, null when no backtest stands behind the band. */
  backtest: { method: string; mape: number; months: number } | null;
  /** The retired forecast, kept for comparison, null when there is nothing retired to show. */
  retired: RetiredForecast | null;
  /**
   * The service's own projection, when it sends one. Kept separate from the points because a
   * projection is not a point in the series and must not be drawn as one.
   */
  /** The published projection months, when the service serves a forecast. */
  projectionPoints: { month: Month; point: number; low: number; high: number }[] | null;
  /** What the band is, in the service's own words. */
  bandLabel: string | null;
  projection: {
    label: string | null;
    point: number | null;
    low: number | null;
    high: number | null;
    method: string | null;
    caveat: string | null;
  } | null;
}

/* -------------------------------------------------------------- customers ---- */

export interface SourceIdentity {
  /** The key the source system uses. This is what the business actually has. */
  sourceCustomerKey: string;
  country: string;
  firstOrderAt: IsoDate;
  lastOrderAt: IsoDate;
  invoices: number;
  revenue: number;
}

export type IdentityStatus = 'single' | 'linked' | 'proposed_link' | 'unattributed';

export interface CustomerRow {
  id: string;
  displayName: string;
  /** Keys in the source system. Two here means the same person may hold two IDs. */
  sourceKeys: string[];
  identityStatus: IdentityStatus;
  country: string;
  segmentId: SegmentId;
  segmentName: string;
  recencyDays: number;
  frequency: number;
  monetary: number;
  /** Null when the service does not publish an order value for this customer. */
  avgOrderValue: number | null;
  /** Null when no model produced a value band. The service publishes none per customer. */
  value90: { p10: number; p50: number; p90: number } | null;
  /**
   * Expected 90-day value from the served value model, null when the model did not score this
   * customer. A ranking signal, not a forecast of what they will spend: the model under-states
   * level, which is why the caveat travels with it.
   */
  expected90dValue: number | null;
  /** Probability the customer is still alive, or null when no model published one. */
  pAlive: number | null;
  lastOrderAt: IsoDate;
  firstOrderAt: IsoDate;
  /** Direction of the last three months against the previous three, null when not published. */
  trend: 'rising' | 'flat' | 'falling' | null;
  /**
   * Net revenue in the last 90 days divided by the 90 days before it, straight from the
   * read model's `trend_ratio`. Null when the customer has no prior 90-day window, so there
   * is nothing to divide by.
   */
  trendRatio: number | null;
  flags: CustomerFlag[];
}

export type CustomerFlag =
  | 'high-value'
  | 'multi-country'
  | 'single-invoice'
  | 'non-product-only'
  | 'credit-matched'
  | 'watchlist';

export interface TransactionLine {
  invoice: string;
  at: Iso;
  stockCode: string;
  description: string;
  quantity: number;
  unitPrice: number;
  revenue: number;
  /** True for a credit that reverses an earlier invoice. */
  isCredit: boolean;
  /** Confidence that a credit was matched to the invoice it reverses. */
  matchConfidence: number | null;
}

export interface CustomerProfile {
  basis: ScoreBasis;
  id: string;
  displayName: string;
  identityStatus: IdentityStatus;
  /** One entry per source key. Never merged, never collapsed. */
  identities: SourceIdentity[];
  /** Why the identities are not merged, in the product's own words. */
  identityNote: string;
  scores: {
    recencyDays: number;
    frequency: number;
    monetary: number;
    r: number;
    f: number;
    m: number;
    pAlive: number | null;
    value90: { p10: number; p50: number; p90: number } | null;
    /** Expected 90-day value from the served value model, null when it did not score them. */
    expected90dValue: number | null;
  };
  /** The value model behind those two numbers, with the caveat in the service's words. */
  valueModel: { model: string; modelVersion: string; caveat: string } | null;
  segment: { id: SegmentId; name: string; since: IsoDate; previous: string | null };
  segmentHistory: { month: Month; segmentName: string; changed: boolean }[];
  transactions: TransactionLine[];
  transactionTotal: number;
  recommendedAction: RecommendedAction;
  /** Revenue on this account that is not product revenue. Shown, not hidden. */
  nonProductRevenue: number;
}

export interface RecommendedAction {
  headline: string;
  rationale: string;
  /** What the recommendation is conditioned on, so it can be argued with. */
  because: string[];
  confidence: 'high' | 'medium' | 'low';
  /**
   * Estimated 90-day incremental revenue if the action is taken. A range, not a number, and
   * null when the service does not publish one: a range with no model behind it is a guess
   * wearing a confidence interval.
   */
  expectedIncremental: { low: number; high: number } | null;
  channel: 'email' | 'paid-social' | 'direct-mail' | 'none';
}

export interface CustomerQuery {
  q?: string;
  segmentId?: SegmentId;
  country?: string;
  minMonetary?: number;
  maxRecencyDays?: number;
  flags?: CustomerFlag[];
  sort?: 'monetary' | 'recency' | 'frequency' | 'value90' | 'name';
  direction?: 'asc' | 'desc';
  cursor?: string;
  limit?: number;
}

export interface Paged<T> {
  rows: T[];
  total: number;
  cursor: string | null;
}

/* -------------------------------------------------------------- audiences ---- */

export type MembershipMode = 'pinned' | 'live';

export interface AudienceDefinition {
  /** What the audience is anchored to. Both are required, because either alone drifts. */
  segmentId: SegmentId;
  /** Extra row-level filters, serialised so their hash is stable. */
  filters: AudienceFilter[];
  /** The service's rule version: a hash of the rule set. Any change is a new version. */
  rulesHash: string;
  version: string;
}

export interface AudienceFilter {
  field: 'monetary' | 'recencyDays' | 'frequency' | 'country' | 'pAlive';
  op: 'gte' | 'lte' | 'eq' | 'in';
  value: string | number | string[];
}

export interface AudienceRun {
  at: Iso;
  size: number;
  entered: number;
  left: number;
  net: number;
  /** Revenue that walked out of the audience since the previous run. */
  leftRevenue: number;
  /** Revenue that arrived. */
  enteredRevenue: number;
}

export interface Audience {
  id: string;
  name: string;
  definition: AudienceDefinition;
  /** The scoring run and model the membership was computed against. */
  pinnedAsOf: IsoDate;
  pinnedModelVersion: string | null;
  membershipMode: MembershipMode;
  createdAt: Iso | null;
  createdBy: string;
  size: number;
  revenue: number | null;
  lastEvaluatedAt: IsoDate | null;
  /** Size against the pinned run versus size if re-evaluated today. Null on a list row. */
  liveSize: number | null;
  runs: AudienceRun[];
  /** Campaigns that have this audience pinned. A pinned audience cannot be edited. */
  pinnedByCampaigns: { id: string; name: string; status: 'draft' | 'scheduled' | 'sent' }[];
  /** True when the segment definition has been revised since the pin, null when unknown. */
  definitionMoved: boolean | null;
  exportManifest: ExportManifest | null;
  /** The rule as the service generated it, so the words cannot disagree with the rule. */
  ruleText: string;
  /** What changed since the anchor, when the service reports it on the detail view. */
  drift: AudienceDrift | null;
}

export interface AudienceDrift {
  customers: number;
  entered: number;
  left: number;
  note: string;
}

export interface ExportManifest {
  id: string;
  rows: number;
  checksum: string;
  asOf: IsoDate;
  audienceId: string;
  definitionHash: string;
  requestedBy: string;
  requestedAt: Iso;
  state: 'ready' | 'building' | 'failed';
}

export interface CreateAudienceInput {
  name: string;
  segmentId: SegmentId;
  filters: AudienceFilter[];
  membershipMode: MembershipMode;
}

/* --------------------------------------------------------------- campaigns ---- */

export interface CampaignAssumptions {
  /** Share of the audience that can actually be reached on the chosen channel. */
  reachRate: number;
  /** Baseline reactivation without any contact, as a rate. */
  baselineRate: number;
  /** Incremental lift the contact is assumed to add, as a range. */
  upliftLow: number;
  upliftHigh: number;
  /** Where the uplift range comes from. Required: a prior with no source is a guess. */
  upliftSource: string;
  avgOrderValue: number;
  /** Cost per contact, for the payback line. */
  costPerContact: number;
}

export interface CampaignScenarioInput {
  audienceId: string;
  channel: RecommendedAction['channel'];
  assumptions: CampaignAssumptions;
}

export interface CampaignScenario {
  basis: ScoreBasis;
  audience: { id: string; name: string; size: number; revenue: number | null };
  /**
   * The assumptions the scenario actually ran on. Null when the service supplied them
   * rather than accepting the client's, which is the case live: the service returns its own
   * uplift table and the screen shows that instead of the form.
   */
  assumptions: CampaignAssumptions | null;
  contacts: number | null;
  baselineRevenue: number | null;
  grossRevenue: number | null;
  /** Incremental revenue. This is the decision number, and null when not published. */
  incremental: { low: number | null; high: number | null } | null;
  cost: number | null;
  returnOnCost: { low: number | null; high: number | null } | null;
  naiveMultiplication: { size: number; rate: number; aov: number; result: number } | null;
  caveats: string[];
  /**
   * Where the number came from. Required on screen: a simulation with no model named is a
   * multiplication pretending to be a forecast.
   */
  model: SimulationProvenance | null;
  /** The service's single expected value, when it sends one. Shown beside the range. */
  pointEstimate: number | null;
  status: 'ok' | 'refused';
}

export interface SimulationProvenance {
  name: string;
  kind: 'assumption' | 'model';
  upliftTable: Record<string, number>;
  lowFactor: number | null;
  highFactor: number | null;
  confidence: number | null;
  calibrationDiscountPct: number | null;
  /** The formula in words. The reason the number can be argued with. */
  formula: string | null;
}

/* --------------------------------------------------------------- watchlist ---- */

export interface WatchRule {
  id: string;
  name: string;
  /** Segment scope, or null for the whole base. */
  segmentId: SegmentId | null;
  conditions: { field: 'recencyDays' | 'monetary' | 'pAlive' | 'frequency'; op: 'gte' | 'lte'; value: number }[];
  /** Minimum expected 90-day value a customer must carry, null when the list has no threshold. */
  minValue90: number | null;
  /** Delivery channel, null when the service's watchlist has none. */
  channel: 'email' | 'slack' | 'digest' | null;
  active: boolean;
  createdAt: Iso | null;
  createdBy: string;
  /** How many customers are on the list. */
  matched: number;
  lastEvaluatedAt: Iso | null;
  /** Why the list exists, in the words of whoever made it. */
  reason: string;
}

export type AlertState = 'open' | 'acknowledged' | 'snoozed' | 'resolved';

export interface Alert {
  id: string;
  ruleId: string;
  ruleName: string;
  customerId: string;
  customerName: string;
  segmentName: string;
  value90: number;
  recencyDays: number;
  monetary: number;
  raisedAt: Iso;
  state: AlertState;
  /** Who acknowledged it, when, and what they said they would do. */
  acknowledgedBy: string | null;
  note: string | null;
}

/* -------------------------------------------------------------- executive ---- */

export interface BudgetLine {
  id: string;
  lever: string;
  audienceId: string | null;
  audienceName: string;
  /** Customers in scope, null when the service does not report it per line. */
  reachable: number | null;
  /** Money this lever is proposed to receive, null when the service does not allocate it. */
  proposedSpend: number | null;
  /** Incremental revenue range, at the same priors the simulator uses. */
  incremental: { low: number; high: number } | null;
  /** Incremental revenue per pound of spend. */
  efficiency: { low: number; high: number } | null;
  /** The assumption this line is most sensitive to. */
  sensitivity: string;
  confidence: 'high' | 'medium' | 'low';
  /** Why this line and not another, in one sentence. */
  rationale: string;
}

export interface ExecutiveBrief {
  basis: ScoreBasis;
  month: Month;
  /** False when the service declined to answer, with the reason beside it. */
  available: boolean;
  reason: string | null;
  /** Total retention budget under discussion, null when the service does not set one. */
  budget: number | null;
  /**
   * Revenue at risk in the next 90 days, null when the service does not publish it. It stays
   * null here: no churn probability is served to this page yet, so it publishes no risk
   * figure. What it does publish is the at-risk segment's own revenue, which is `atRisk` and
   * is not the same thing.
   */
  revenueAtRisk: number | null;
  /** The at-risk segment's own net revenue over the window, straight from segment_daily. */
  atRisk: { segment: string; customers: number; net: number } | null;
  /** The planning projection the service publishes from a named assumption table. */
  simulation: {
    available: boolean;
    audienceName: string | null;
    channel: string | null;
    expected: number | null;
    low: number | null;
    high: number | null;
    confidence: number | null;
    assumptionVersion: string | null;
    /** True when the numbers come from an assumption table rather than a measured response. */
    assumptionNotMeasured: boolean;
    note: string | null;
    warnings: string[];
  } | null;
  /** What the service wants a reader to know about this response. */
  warnings: string[];
  /** The value model, named, with its caveat. Never summed: ranking is the supported use. */
  valueModel: { model: string; modelVersion: string; caveat: string } | null;
  lines: BudgetLine[];
  /** What the numbers do not support. Rendered on the same screen as the numbers. */
  notSupported: string[];
  /** The single sentence an executive is meant to leave with. */
  headline: string;
  /** Revenue in the window, as the service reports it. */
  revenue: { net: number | null; customers: number | null; avgRevenuePerCustomer: number | null };
  /** The projection, with its label and the reason it may be null. */
  forecast: {
    /** The published forecast read model, null when the service serves none. */
    published: ForecastReadModel | null;
    label: string | null;
    method: string | null;
    value: number | null;
    runsConsidered: number | null;
    low: number | null;
    high: number | null;
    /** False when the service refused to project, with the caveat saying why. */
    available: boolean;
    caveat: string | null;
  };
  segmentMix: { segment: string; customers: number | null; revenue: number | null }[];
  concentration: Record<string, unknown>;
  changeSinceLastRun: Record<string, unknown>;
}

/* ------------------------------------------------------------------ health ---- */

export type CheckState = 'pass' | 'warn' | 'fail' | 'unknown';

export interface JobRun {
  id: string;
  job: string;
  startedAt: Iso;
  finishedAt: Iso | null;
  state: 'succeeded' | 'failed' | 'running' | 'skipped';
  rowsIn: number;
  rowsOut: number;
  attempt: number;
  partition: string | null;
  /** The command that reruns exactly this partition. */
  rerunCommand: string | null;
  error: string | null;
}

export interface FreshnessReport {
  asOf: IsoDate;
  /**
   * How the report was produced. A live deployment measures the age of the freshest input
   * against the wall clock; a published snapshot cannot, because its clock stopped on the day
   * it was taken, and an age that grows in a static demo reads as a dead service.
   */
  mode: 'live' | 'snapshot';
  /** Hours since the freshest input, null in a snapshot where no clock is running. */
  hoursOld: number | null;
  /** The service level the age is measured against, null when no age is measured. */
  slaHours: number | null;
  state: 'fresh' | 'late' | 'stale' | 'not-published';
}

export interface DriftSignal {
  feature: string;
  kind: 'leading' | 'lagging';
  /** Population stability index against the training window. */
  psi: number;
  threshold: number;
  state: CheckState;
  /** Plain description of what moved. */
  detail: string;
  asOf: IsoDate;
}

export interface QualityCheck {
  id: string;
  name: string;
  what: string;
  state: CheckState;
  observed: string;
  expected: string;
  /** Rows the check touched, null when the check does not report a count. */
  rowsAffected: number | null;
  lastRunAt: Iso;
}

export interface ModelRecord {
  version: string;
  family: string;
  trainedOn: { from: IsoDate; to: IsoDate };
  gates: { name: string; state: CheckState; value: string; target: string }[];
  promotedAt: Iso | null;
  status: 'champion' | 'challenger' | 'retired' | 'blocked';
  /** Realised against predicted on the cohort that became observable. */
  lagging: { cohort: Month; realised: number; predicted: number; state: CheckState } | null;
}

export interface HealthResponse {
  basis: ScoreBasis;
  /** Null when the service reports no dataset at all, which is itself worth seeing. */
  freshness: FreshnessReport | null;
  /** Null when no scoring run has ever been recorded. */
  lastScoringRun: JobRun | null;
  runs: JobRun[];
  drift: DriftSignal[];
  checks: QualityCheck[];
  models: ModelRecord[];
  /** Anything a user should know before trusting the numbers above. */
  trustStatement: string;
  /**
   * Numbers the previous build published, beside what the rebuild computes. Kept on
   * this screen because it is the screen whose job is to tell a user whether to trust
   * the rest of the platform.
   */
  corrections: Correction[];
}

export interface Correction {
  claim: string;
  published: string;
  corrected: string;
  why: string;
}

/* ------------------------------------------------------------------- admin ---- */

export interface RolePermission {
  role: Role;
  label: string;
  /** Every capability the role holds, as verbs on resources. */
  grants: string[];
  /** Rows the role may see. */
  rowScope: string;
  /** Customers in the base this role can reach, null when the service does not count them. */
  visibleCustomers: number | null;
  members: { id: string; name: string; lastActiveAt: Iso | null }[];
  /** The service's own note on what the role is for. */
  note: string | null;
}

export interface AuditEvent {
  id: string;
  at: Iso;
  actor: string;
  actorRole: Role;
  action: 'view' | 'export' | 'edit-audience' | 'change-role' | 'ack-alert' | 'simulate';
  /** What was touched. */
  target: string;
  /** For an export: the audience and its definition hash. */
  audienceId: string | null;
  definitionHash: string | null;
  rows: number | null;
  /** Highest value90 in the exported set. */
  maxValue90: number | null;
  ip: string;
}

export interface AdminResponse {
  roles: RolePermission[];
  audit: Paged<AuditEvent>;
  /** Policy statements the admin screen states rather than implies. */
  policies: { title: string; body: string }[];
}

/* ----------------------------------------------------------------- search ---- */

export interface SearchHit {
  kind: 'customer' | 'segment' | 'audience' | 'screen';
  id: string;
  title: string;
  subtitle: string;
  href: string;
}

/* ------------------------------------------------------------------ errors ---- */

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}
