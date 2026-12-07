/** The data window. 25 months, ending in the month that is still being loaded. */
export const REF_DATE = '2026-12-07';
export const DATA_START_MONTH = '2024-12';
export const MONTH_COUNT = 25;
/** Days of the current month that the latest load covers. Drives every censored cell. */
export const PARTIAL_MONTH_DAYS = 7;
export const PARTIAL_MONTH_LENGTH = 31;

const MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

export function monthKey(index: number): string {
  const startYear = Number(DATA_START_MONTH.slice(0, 4));
  const startMonth = Number(DATA_START_MONTH.slice(5, 7)) - 1;
  const total = startYear * 12 + startMonth + index;
  const year = Math.floor(total / 12);
  const month = total % 12;
  return `${year}-${String(month + 1).padStart(2, '0')}`;
}

export function monthLabel(index: number): string {
  const key = monthKey(index);
  const year = key.slice(0, 4);
  const month = Number(key.slice(5, 7)) - 1;
  return `${MONTH_NAMES[month] ?? '??'} ${year}`;
}

export function monthIndexFromKey(key: string): number {
  const startYear = Number(DATA_START_MONTH.slice(0, 4));
  const startMonth = Number(DATA_START_MONTH.slice(5, 7)) - 1;
  const year = Number(key.slice(0, 4));
  const month = Number(key.slice(5, 7)) - 1;
  return year * 12 + month - (startYear * 12 + startMonth);
}

export const MONTH_KEYS: string[] = Array.from({ length: MONTH_COUNT }, (_, i) => monthKey(i));
export const MONTH_LABELS: string[] = Array.from({ length: MONTH_COUNT }, (_, i) => monthLabel(i));

export function addDays(isoDate: string, days: number): string {
  const d = new Date(`${isoDate}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

export function daysBetween(from: string, to: string): number {
  const a = Date.parse(`${from}T00:00:00Z`);
  const b = Date.parse(`${to}T00:00:00Z`);
  return Math.round((b - a) / 86_400_000);
}

/** Revenue by month, in pounds. Sums to GBP 17,374,804 over the window. */
export const MONTHLY_REVENUE = [
  748957, 559412, 447930, 573187, 494205,
  558311, 582845, 541290, 597108, 709360,
  938412, 1081204, 570423, 610115, 497842,
  645330, 600204, 682175, 698441, 651960,
  693512, 944268, 1143641, 1287464, 517208,
];
