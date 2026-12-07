import type { CustomerFlag, IdentityStatus, TransactionLine } from '../contract';
import { COUNTRIES, FIRST_NAMES, LAST_NAMES, NON_PRODUCT, STOCK } from './catalog';
import {
  MONTH_COUNT,
  MONTH_KEYS,
  PARTIAL_MONTH_DAYS,
  REF_DATE,
  addDays,
  daysBetween,
  monthIndexFromKey,
} from './period';
import { buildPlan, SEGMENT_NAME } from './plan';
import { createRng, clamp } from './rng';
import { assignSegment, frequencyScore, monetaryScore, recencyScore } from './scoring';

export interface FixtureCustomer {
  id: string;
  index: number;
  displayName: string;
  sourceKeys: string[];
  identityStatus: IdentityStatus;
  country: string;
  secondCountry: string | null;
  segmentId: string;
  segmentName: string;
  recencyDays: number;
  frequency: number;
  monetary: number;
  avgOrderValue: number;
  r: number;
  f: number;
  m: number;
  pAlive: number;
  value90: { p10: number; p50: number; p90: number };
  firstOrderAt: string;
  lastOrderAt: string;
  /** Months in which this account placed at least one order. May repeat a month. */
  activeMonths: number[];
  cohortIndex: number;
  flags: CustomerFlag[];
  trend: 'rising' | 'flat' | 'falling';
  seed: number;
}

export const TOTAL_CUSTOMERS = buildPlan().reduce((sum, p) => sum + p.count, 0);

/**
 * Cohort acquisition weights. This window is the last 25 months of a business that is
 * still growing, so later cohorts are larger; the final month is a part-month and
 * therefore holds almost nobody. A cohort distribution that only ever falls is what a
 * dataset starting at the company's first day looks like, not what a live product sees.
 */
function cohortWeight(index: number): number {
  if (index === MONTH_COUNT - 1) return 0.55;
  return 1 + 1.9 * (index / (MONTH_COUNT - 2));
}

function uniqueNames(rng: ReturnType<typeof createRng>, count: number): string[] {
  const pairs: [string, string][] = [];
  for (const first of FIRST_NAMES) for (const last of LAST_NAMES) pairs.push([first, last]);
  const shuffled = rng.shuffle(pairs);
  const out: string[] = [];
  for (let i = 0; i < count; i += 1) {
    const pair = shuffled[i % shuffled.length];
    if (!pair) throw new Error('name pool exhausted');
    out.push(`${pair[0]} ${pair[1]}`);
  }
  return out;
}

function uniqueKeys(rng: ReturnType<typeof createRng>, count: number): string[] {
  const pool: string[] = [];
  for (let n = 12_346; n <= 18_287; n += 1) pool.push(String(n));
  return rng.shuffle(pool).slice(0, count);
}

function monthIndexOf(date: string): number {
  return monthIndexFromKey(date.slice(0, 7));
}

function pickDay(rng: ReturnType<typeof createRng>, monthIdx: number): string {
  const key = MONTH_KEYS[monthIdx];
  if (!key) return REF_DATE;
  const [yearStr, monthStr] = key.split('-');
  const year = Number(yearStr);
  const month = Number(monthStr);
  const lastDay = new Date(Date.UTC(year, month, 0)).getUTCDate();
  const isCurrent = monthIdx === MONTH_COUNT - 1;
  const day = isCurrent ? rng.int(1, PARTIAL_MONTH_DAYS) : rng.int(1, lastDay);
  return `${key}-${String(day).padStart(2, '0')}`;
}

/**
 * Pick the months an account is active in.
 *
 * `density` is the share of its tenure in which the account places an order. Averaged
 * across the base it is the pooled retention curve, so it is the one number that
 * decides whether the cohort screen tells the truth: 0.30 over a base where 27% of
 * accounts buy once gives the 21-23% month-one retention the extract actually has.
 *
 * The number of active months is also capped by the account's invoice count, because
 * an account with two invoices cannot have bought in eight different months.
 */
function buildActivity(
  rng: ReturnType<typeof createRng>,
  cohortIndex: number,
  lastMonthIndex: number,
  density: number,
  frequency: number,
): number[] {
  const span = lastMonthIndex - cohortIndex + 1;
  const target = clamp(Math.round(span * density), 1, Math.min(frequency, span));
  const months = new Set<number>([cohortIndex, lastMonthIndex]);
  let guard = 0;
  while (months.size < target && guard < 400) {
    guard += 1;
    months.add(cohortIndex + Math.floor(rng.next() * span));
  }
  const list = Array.from(months).sort((a, b) => a - b);
  while (list.length < frequency) list.push(lastMonthIndex);
  return list.sort((a, b) => a - b);
}

export function buildCustomers(): FixtureCustomer[] {
  const rng = createRng(20_261_207);
  const plan = buildPlan();
  const names = uniqueNames(rng, TOTAL_CUSTOMERS);
  const keys = uniqueKeys(rng, TOTAL_CUSTOMERS + 13);
  const out: FixtureCustomer[] = [];
  let cursor = 0;

  for (const segment of plan) {
    const segmentRng = createRng(hashString(segment.id));
    const local: FixtureCustomer[] = [];
    const rawMonetary: number[] = [];

    for (let i = 0; i < segment.count; i += 1) {
      const recencyDays = Math.round(
        lerp(segment.recency[0], segment.recency[1], Math.pow(segmentRng.next(), 1.35)),
      );
      const frequency = segmentRng.int(segment.freq[0], segment.freq[1]);
      const monetary = lerp(
        segment.monetary[0],
        segment.monetary[1],
        Math.pow(segmentRng.next(), segment.skew),
      );

      const lastOrderAt = addDays(REF_DATE, -recencyDays);
      const lastMonthIndex = clamp(monthIndexOf(lastOrderAt), 0, MONTH_COUNT - 1);
      const cohortIndex = Math.max(
        pickCohort(segmentRng, lastMonthIndex),
        lastMonthIndex - segment.tenureMax,
      );
      const activeMonths = buildActivity(
        segmentRng,
        cohortIndex,
        lastMonthIndex,
        segment.density,
        frequency,
      );

      const firstDayCandidate = pickDay(segmentRng, cohortIndex);
      const firstOrderAt = firstDayCandidate > lastOrderAt ? lastOrderAt : firstDayCandidate;

      const index = cursor + i;
      const key = keys[index] ?? String(12_346 + index);
      const r = recencyScore(recencyDays);
      const f = frequencyScore(frequency);
      const m = monetaryScore(monetary);
      const spanMonths = Math.max(1, lastMonthIndex - cohortIndex + 1);
      const pAlive = clamp(
        Math.exp(-Math.pow(recencyDays / 240, 1.1) / (1 + 0.25 * (frequency - 1))),
        0.02,
        0.985,
      );
      const avgOrderValue = monetary / frequency;
      const expectedOrders90 = (frequency / spanMonths) * 3 * pAlive;
      const p50 = Math.max(0, avgOrderValue * expectedOrders90);
      const value90 = { p10: round2(p50 * 0.42), p50: round2(p50), p90: round2(p50 * 2.15) };

      const customer: FixtureCustomer = {
        id: `cus_${String(index + 1).padStart(5, '0')}`,
        index,
        displayName: names[index] ?? `Customer ${index}`,
        sourceKeys: [key],
        identityStatus: 'single',
        country: segmentRng.weighted(COUNTRIES),
        secondCountry: null,
        segmentId: segment.id,
        segmentName: SEGMENT_NAME[segment.id] ?? segment.id,
        recencyDays,
        frequency,
        monetary: round2(monetary),
        avgOrderValue: round2(avgOrderValue),
        r,
        f,
        m,
        pAlive: Math.round(pAlive * 1000) / 1000,
        value90,
        firstOrderAt,
        lastOrderAt,
        activeMonths,
        cohortIndex,
        flags: [],
        trend: 'flat',
        seed: hashString(`${segment.id}:${i}`),
      };
      local.push(customer);
      rawMonetary.push(monetary);
    }

    reconcileWithinBands(local, rawMonetary, segment.revenue, segment.monetary[0], segment.monetary[1]);

    for (const customer of local) {
      customer.avgOrderValue = round2(customer.monetary / customer.frequency);
      customer.m = monetaryScore(customer.monetary);
      customer.trend = trendOf(customer, segmentRng);
      customer.flags = flagsOf(customer, segmentRng);
    }

    out.push(...local);
    cursor += segment.count;
  }

  assignDuplicateIdentities(out, keys.slice(TOTAL_CUSTOMERS));
  return out;
}

function pickCohort(rng: ReturnType<typeof createRng>, lastMonthIndex: number): number {
  const weights = Array.from({ length: lastMonthIndex + 1 }, (_, i) => cohortWeight(i));
  const total = weights.reduce((a, b) => a + b, 0);
  let roll = rng.next() * total;
  for (let i = 0; i < weights.length; i += 1) {
    roll -= weights[i] ?? 0;
    if (roll <= 0) return i;
  }
  return lastMonthIndex;
}

/**
 * Hit the segment's revenue total exactly while keeping every value inside its band.
 * A value that leaves its band changes the account's M score, and therefore its
 * segment, so the reconciliation is not allowed to do that.
 */
function reconcileWithinBands(
  customers: FixtureCustomer[],
  raw: number[],
  target: number,
  lo: number,
  hi: number,
): void {
  const total = raw.reduce((a, b) => a + b, 0);
  const factor = target / total;
  let running = 0;
  for (let i = 0; i < customers.length; i += 1) {
    const customer = customers[i];
    const value = raw[i];
    if (!customer || value === undefined) continue;
    customer.monetary = round2(clamp(value * factor, lo, hi));
    running += customer.monetary;
  }
  for (let pass = 0; pass < 6; pass += 1) {
    const residual = round2(target - running);
    if (Math.abs(residual) < 0.01) return;
    const eligible = customers.filter((c) => (residual > 0 ? c.monetary < hi : c.monetary > lo));
    if (eligible.length === 0) return;
    const room = eligible.reduce(
      (sum, c) => sum + (residual > 0 ? hi - c.monetary : c.monetary - lo),
      0,
    );
    if (room < 0.01) return;
    const share = Math.min(1, Math.abs(residual) / room);
    let moved = 0;
    for (const customer of eligible) {
      const available = residual > 0 ? hi - customer.monetary : customer.monetary - lo;
      const delta = round2(available * share);
      if (delta === 0) continue;
      customer.monetary = round2(customer.monetary + (residual > 0 ? delta : -delta));
      moved += delta;
    }
    running += residual > 0 ? moved : -moved;
  }
  // Rounding to pennies can leave a few pence on the table. Put it on the largest
  // account, which is far inside the top band, so the total is exact to the penny.
  const exact = customers.slice().sort((a, b) => b.monetary - a.monetary)[0];
  if (exact) {
    const sum = customers.reduce((acc, c) => acc + c.monetary, 0);
    const penny = round2(target - sum);
    if (Math.abs(penny) >= 0.01) exact.monetary = round2(exact.monetary + penny);
  }
}

function trendOf(
  customer: FixtureCustomer,
  rng: ReturnType<typeof createRng>,
): 'rising' | 'flat' | 'falling' {
  const recent = customer.activeMonths.filter((m) => m >= MONTH_COUNT - 3).length;
  const prior = customer.activeMonths.filter((m) => m >= MONTH_COUNT - 6 && m < MONTH_COUNT - 3).length;
  if (customer.recencyDays > 200) return 'falling';
  if (recent > prior) return 'rising';
  if (recent < prior) return 'falling';
  return rng.bool(0.5) ? 'flat' : 'rising';
}

function flagsOf(customer: FixtureCustomer, rng: ReturnType<typeof createRng>): CustomerFlag[] {
  const flags: CustomerFlag[] = [];
  if (customer.value90.p50 >= 3000) flags.push('high-value');
  if (customer.frequency === 1) flags.push('single-invoice');
  if (customer.value90.p50 >= 2500 && customer.recencyDays >= 60) flags.push('watchlist');
  if (rng.bool(0.012) && customer.segmentId !== 'lost') flags.push('credit-matched');
  return flags;
}

/**
 * Thirteen accounts in the real extract appear under two countries. That is not a
 * merge: it is two source keys that might be one person, and the product refuses to
 * pretend otherwise. These get a second source key and are flagged, never combined.
 */
function assignDuplicateIdentities(customers: FixtureCustomer[], spareKeys: string[]): void {
  const candidates = customers.filter(
    (c) =>
      c.monetary > 2500 &&
      (c.segmentId === 'champions' || c.segmentId === 'loyal' || c.segmentId === 'at-risk-high'),
  );
  const step = Math.max(1, Math.floor(candidates.length / 13));
  for (let n = 0; n < 13; n += 1) {
    const customer = candidates[n * step];
    const key = spareKeys[n];
    if (!customer || !key) continue;
    const alt = COUNTRIES.find((c) => c.value !== customer.country)?.value ?? 'Germany';
    customer.sourceKeys = [customer.sourceKeys[0] ?? key, key];
    customer.identityStatus = 'linked';
    customer.secondCountry = alt;
    customer.flags = [...customer.flags, 'multi-country'];
  }
}

function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}

function round2(n: number): number {
  return Math.round(n * 100) / 100;
}

export function hashString(input: string): number {
  let hash = 2166136261;
  for (let i = 0; i < input.length; i += 1) {
    hash ^= input.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

/* -------------------------------------------------------------- transactions -- */

/**
 * A page of invoice lines for one account. The lines are generated to sum to the
 * account's monetary total, because a 360 whose history does not add up to its own
 * headline is the fastest way to lose a user's trust.
 */
export function buildTransactions(customer: FixtureCustomer): TransactionLine[] {
  const rng = createRng(customer.seed ^ 0x5f3a);
  const lines: TransactionLine[] = [];
  const invoiceBase = 536_365 + customer.index * 3;
  const creditCount = customer.flags.includes('credit-matched') ? rng.int(1, 2) : 0;
  let invoiceCounter = 0;

  const monthsWithInvoices = customer.activeMonths.reduce<number[]>((acc, month) => {
    if (!acc.includes(month)) acc.push(month);
    return acc;
  }, []);

  for (const month of monthsWithInvoices) {
    const count = customer.activeMonths.filter((m) => m === month).length;
    for (let inv = 0; inv < count; inv += 1) {
      invoiceCounter += 1;
      const at = `${pickDay(rng, month)}T${String(rng.int(9, 16)).padStart(2, '0')}:${String(
        rng.int(0, 59),
      ).padStart(2, '0')}:00Z`;
      const lineCount = rng.int(1, 6);
      for (let l = 0; l < lineCount; l += 1) {
        const item = rng.pick(STOCK);
        const quantity = rng.weighted([
          { value: rng.int(1, 4), weight: 40 },
          { value: rng.int(5, 12), weight: 32 },
          { value: rng.int(13, 48), weight: 22 },
          { value: rng.int(49, 220), weight: 6 },
        ]);
        const price = round2(item[2] * (1 + rng.normal(0, 0.06)));
        lines.push({
          invoice: String(invoiceBase + invoiceCounter),
          at,
          stockCode: item[0],
          description: item[1],
          quantity,
          unitPrice: price,
          revenue: round2(quantity * price),
          isCredit: false,
          matchConfidence: null,
        });
      }
    }
  }

  if (lines.length === 0) {
    const item = rng.pick(STOCK);
    lines.push({
      invoice: String(invoiceBase),
      at: `${customer.lastOrderAt}T12:00:00Z`,
      stockCode: item[0],
      description: item[1],
      quantity: 1,
      unitPrice: customer.monetary,
      revenue: customer.monetary,
      isCredit: false,
      matchConfidence: null,
    });
  }

  for (let c = 0; c < creditCount; c += 1) {
    const target = lines[Math.max(0, lines.length - 1 - c)];
    const item = rng.pick(NON_PRODUCT);
    const value = round2(-Math.min(customer.monetary * 0.04, 210));
    lines.push({
      invoice: `C${invoiceBase + invoiceCounter + 1 + c}`,
      at: target ? `${addDays(target.at.slice(0, 10), 3)}T10:22:00Z` : `${REF_DATE}T10:22:00Z`,
      stockCode: item[0],
      description: item[1],
      quantity: 1,
      unitPrice: value,
      revenue: value,
      isCredit: true,
      matchConfidence: Math.round(rng.next() * 60 + 38) / 100,
    });
  }

  reconcileTo(lines, customer.monetary);
  return lines.sort((a, b) => (a.at < b.at ? 1 : a.at > b.at ? -1 : 0));
}

function reconcileTo(lines: TransactionLine[], target: number): void {
  const product = lines.filter((l) => !l.isCredit);
  const credits = lines.filter((l) => l.isCredit);
  const creditTotal = credits.reduce((sum, l) => sum + l.revenue, 0);
  let diff = round2(target - creditTotal - product.reduce((sum, l) => sum + l.revenue, 0));
  const ordered = product.slice().sort((a, b) => b.revenue - a.revenue);
  for (const line of ordered) {
    if (Math.abs(diff) < 0.01) break;
    if (line.unitPrice <= 0) continue;
    const extra = Math.trunc(diff / line.unitPrice);
    if (extra !== 0) {
      line.quantity = Math.max(1, line.quantity + extra);
      line.revenue = round2(line.quantity * line.unitPrice);
      diff = round2(diff - extra * line.unitPrice);
    }
  }
  if (Math.abs(diff) >= 0.01) {
    const largest = ordered[0];
    if (largest) {
      largest.revenue = round2(largest.revenue + diff);
      largest.unitPrice = round2(largest.revenue / largest.quantity);
    }
  }
}

export function tenureDays(customer: FixtureCustomer): number {
  return Math.max(1, daysBetween(customer.firstOrderAt, customer.lastOrderAt));
}

export { assignSegment };
