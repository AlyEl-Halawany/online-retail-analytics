const GBP = new Intl.NumberFormat('en-GB', {
  style: 'currency',
  currency: 'GBP',
  maximumFractionDigits: 0,
});

const GBP_EXACT = new Intl.NumberFormat('en-GB', {
  style: 'currency',
  currency: 'GBP',
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

const INT = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 0 });
const DEC1 = new Intl.NumberFormat('en-GB', { minimumFractionDigits: 1, maximumFractionDigits: 1 });

export function money(value: number): string {
  return GBP.format(value);
}

export function moneyExact(value: number): string {
  return GBP_EXACT.format(value);
}

/** Compact money for axis ticks and dense cells: GBP 11.1M, GBP 812k. */
export function moneyCompact(value: number): string {
  const abs = Math.abs(value);
  if (abs >= 1_000_000) return `GBP ${DEC1.format(value / 1_000_000)}M`;
  if (abs >= 1_000) return `GBP ${Math.round(value / 1_000)}k`;
  return `GBP ${Math.round(value)}`;
}

export function count(value: number): string {
  return INT.format(value);
}

export function percent(value: number, digits = 1): string {
  return `${(value * 100).toFixed(digits)}%`;
}

export function signed(value: number, formatter: (n: number) => string = count): string {
  if (value === 0) return formatter(0);
  return `${value > 0 ? '+' : '−'}${formatter(Math.abs(value))}`;
}

export function ratio(value: number): string {
  return `${value.toFixed(2)}×`;
}

const DATE = new Intl.DateTimeFormat('en-GB', { day: '2-digit', month: 'short', year: 'numeric' });
const DATE_SHORT = new Intl.DateTimeFormat('en-GB', { day: '2-digit', month: 'short' });
const MONTH = new Intl.DateTimeFormat('en-GB', { month: 'short', year: 'numeric' });
const TIME = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', hour12: false });

export function date(iso: string): string {
  const parsed = Date.parse(iso.length === 10 ? `${iso}T00:00:00Z` : iso);
  return Number.isNaN(parsed) ? iso : DATE.format(parsed);
}

export function dateShort(iso: string): string {
  const parsed = Date.parse(iso.length === 10 ? `${iso}T00:00:00Z` : iso);
  return Number.isNaN(parsed) ? iso : DATE_SHORT.format(parsed);
}

/** A date the service may not have. Never substitutes today. */
export function dateOrUnknown(iso: string | null | undefined): string {
  return iso ? date(iso) : 'unknown';
}

export function dateTime(iso: string): string {
  const parsed = Date.parse(iso);
  return Number.isNaN(parsed) ? iso : `${DATE.format(parsed)} ${TIME.format(parsed)}`;
}

export function monthLabel(key: string): string {
  const parsed = Date.parse(`${key}-01T00:00:00Z`);
  return Number.isNaN(parsed) ? key : MONTH.format(parsed);
}

export function hoursAgo(hours: number): string {
  if (hours < 1) return 'under an hour ago';
  if (hours < 24) return `${hours.toFixed(1)} hours ago`;
  return `${Math.round(hours / 24)} days ago`;
}

/** Days as a human duration: 41 days, or 3 months 4 days when it is long enough to matter. */
export function duration(days: number): string {
  if (days < 60) return `${days} days`;
  const months = Math.floor(days / 30.4);
  const rest = Math.round(days - months * 30.4);
  if (rest === 0) return `${months} months`;
  return `${months} months ${rest} days`;
}

export function initials(name: string): string {
  const parts = name.split(/\s+/).filter(Boolean);
  const first = parts[0]?.[0] ?? '';
  const last = parts[parts.length - 1]?.[0] ?? '';
  return `${first}${last}`.toUpperCase();
}

/**
 * A number the service may not have reported.
 *
 * Live responses leave a field out rather than send a zero, so a renderer has to be able
 * to say "unknown" without the caller inventing a stand-in value. Anything that reads a
 * nullable number goes through here.
 */
export function numberOrUnknown(
  value: number | null | undefined,
  fmt: (n: number) => string = String,
): string {
  return value === null || value === undefined ? 'unknown' : fmt(value);
}
