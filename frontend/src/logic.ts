// Pure logic of the site: the day's cheapest and most expensive hours, scores, periods of days,
// correlation, model names and staleness.
import { extent, greatest, least, max, mean, min, range } from "d3-array";
import { linearRegression, sampleCorrelation } from "simple-statistics";

import {
  SOURCES,
  type Day,
  type MarketDaily,
  type Row,
  type Score,
  type Status,
  type Values,
} from "./data.ts";
import { athensHour, athensOffset, HOUR_MS, QUARTER_MS, startOf } from "./time.ts";

// The jobs run daily, so data older than a day and a half means a run was missed.
export const STALE_AFTER_HOURS = 36;
export const RECENT_SCORE_DAYS = 14;
/** An hour in quarter-hours: the shortest stretch that "cheapest" and "most expensive" name. */
export const WINDOW_POINTS = 4;
/** Hours this close in mean price count as practically the same: 7.5 EUR/MWh is 0.75 c/kWh. */
export const SAME_PRICE = 7.5;

export const SOURCE_NAMES = { henex: "HEnEx", admie: "ADMIE", openmeteo: "Open-Meteo" } as const;

export const times = (day: Day): number[] => day.points.map((p) => Date.parse(p.ts));

export interface Window {
  /** Index of the first point. */
  start: number;
  /** Quarter-hours: one hour, or longer while the hours cost practically the same. */
  count: number;
  /** Mean P50 of the whole stretch, EUR/MWh. */
  mean: number;
}

export const dayMean = (day: Day): number => mean(day.points, (p) => p.p50) ?? 0;

/**
 * The longest unbroken stretch of the hours whose mean is practically `best`, the first if equal.
 * A stretch that holds the `extreme` quarter-hour wins over a longer one that does not.
 */
function stretch(
  p50: readonly number[],
  hours: readonly number[],
  best: number,
  extreme: number,
): Window {
  const runs: { start: number; count: number }[] = [];
  for (const [start, hour] of hours.entries()) {
    if (Math.abs(hour - best) > SAME_PRICE) continue;
    const run = runs.at(-1);
    // The hour that starts one quarter-hour after the last one of the run extends it.
    if (run && start === run.start + run.count - WINDOW_POINTS + 1) run.count += 1;
    else runs.push({ start, count: WINDOW_POINTS });
  }
  const points = ({ start, count }: { start: number; count: number }) =>
    p50.slice(start, start + count);
  const holding = runs.filter((run) => points(run).includes(extreme));
  // The best hour itself always qualifies, so there is a run.
  const found = greatest(holding.length > 0 ? holding : runs, (run) => run.count) as Window;
  return { start: found.start, count: found.count, mean: mean(points(found)) ?? 0 };
}

/**
 * The cheap and the expensive stretch of the forecast (the P50 values). A day is flat when no two
 * hours are far enough apart to tell the two stretches from each other.
 */
export function extremeWindows(day: { points: readonly { p50: number }[] }): { low: Window; high: Window; flat: boolean } {
  const p50 = day.points.map((p) => p.p50);
  const hours = range(p50.length - WINDOW_POINTS + 1).map(
    (start) => mean(p50.slice(start, start + WINDOW_POINTS)) ?? 0,
  );
  const [cheapest = 0, dearest = 0] = extent(hours);
  return {
    low: stretch(p50, hours, cheapest, min(p50) ?? 0),
    high: stretch(p50, hours, dearest, max(p50) ?? 0),
    flat: dearest - cheapest <= 2 * SAME_PRICE,
  };
}

export const oldestFirst = (days: readonly Day[]): Day[] =>
  [...days].sort((a, b) => a.day.localeCompare(b.day));

export function recentScores(scores: readonly Score[]): Score[] {
  const days = [...new Set(scores.map((score) => score.day))].sort().reverse();
  const recent = new Set(days.slice(0, RECENT_SCORE_DAYS));
  return scores
    .filter((score) => recent.has(score.day))
    .sort((a, b) => b.day.localeCompare(a.day) || a.model.localeCompare(b.model));
}

export interface Accuracy {
  model: string;
  /** Newest first. */
  days: Score[];
  mae: number;
  coverage: number;
}

/** The recent record of `preferred`, or of the first model if it has no scores. */
export function accuracy(scores: readonly Score[], preferred?: string): Accuracy | undefined {
  const recent = recentScores(scores);
  const model = recent.some((s) => s.model === preferred) ? preferred : recent[0]?.model;
  if (model === undefined) return undefined;
  const days = recent.filter((s) => s.model === model);
  return {
    model,
    days,
    mae: mean(days, (s) => s.mae) ?? 0,
    coverage: mean(days, (s) => s.coverage) ?? 0,
  };
}

export const byMae = (rows: readonly Row[]): Row[] => [...rows].sort((a, b) => a.mae - b.mae);

export type Line = "solid" | "dashed" | "dotted";

/**
 * Readable names of the models, and their colour and line on every chart. A variant of a model
 * with fewer inputs has its colour and a dashed line. The rules that repeat earlier prices are
 * grey, told apart by lightness and line. A model that is not here keeps its own name.
 */
const MODELS: Partial<Record<string, { name: string; color: string; line?: Line }>> = {
  average_full: { name: "Average of Chronos-2 and TabPFN-2", color: "--c1" },
  average: { name: "Same average, fewer inputs", color: "--c1", line: "dashed" },
  tabpfn_full: { name: "TabPFN-2", color: "--c2" },
  tabpfn: { name: "TabPFN-2, prices and calendar", color: "--c2", line: "dashed" },
  chronos: { name: "Chronos-2", color: "--c3" },
  ddnn: { name: "Neural network (DDNN)", color: "--c3", line: "dashed" },
  lightgbm_full: { name: "LightGBM, all inputs", color: "--c7" },
  lightgbm_henex: { name: "LightGBM with market volumes", color: "--c7", line: "dashed" },
  lightgbm: { name: "LightGBM", color: "--c7", line: "dashed" },
  xgboost_full: { name: "XGBoost, all inputs", color: "--c5" },
  xgboost_henex: { name: "XGBoost with market volumes", color: "--c5", line: "dashed" },
  xgboost: { name: "XGBoost", color: "--c5", line: "dashed" },
  ridge_full: { name: "Ridge regression, all inputs", color: "--c6" },
  ridge: { name: "Ridge regression", color: "--c6", line: "dashed" },
  lear: { name: "LEAR (benchmark)", color: "--c4" },
  epf_naive: { name: "Simple rule (EPF naive)", color: "--rule", line: "dashed" },
  yesterday: { name: "Yesterday's prices", color: "--yesterday", line: "dotted" },
  last_week: { name: "Last week's prices", color: "--last-week" },
};
export const modelStyle = (model: string): { name: string; color: string; line: Line } => ({
  name: model,
  color: "--other",
  line: "solid",
  ...MODELS[model],
});
export const modelName = (model: string): string => modelStyle(model).name;

/** Models that repeat an earlier price; the forecast is only worth something if it beats them. */
export const SIMPLE_RULE = "epf_naive";

/** By how many percent the average miss of `row` is below the simple rule's, if it is. */
export function closerThanSimpleRule(rows: readonly Row[], row: Row): number | undefined {
  const rule = rows.find((r) => r.model === SIMPLE_RULE);
  if (!rule || rule.mae === 0) return undefined;
  const percent = Math.round((1 - row.mae / rule.mae) * 100);
  return percent > 0 ? percent : undefined;
}

export const isStale = (iso: string | null, now: number): boolean =>
  iso === null || now - Date.parse(iso) > STALE_AFTER_HOURS * 3_600_000;

/** One line that says what is out of date, or nothing. */
export function staleLine(status: Status, now: number): string | undefined {
  const late: string[] = SOURCES.filter((s) => isStale(status.sources[s].last_ingest_at, now)).map(
    (s) => SOURCE_NAMES[s],
  );
  if (isStale(status.last_forecast_at, now)) late.push("the forecast");
  if (late.length === 0) return undefined;
  return `May be out of date: no update in ${STALE_AFTER_HOURS} hours from ${late.join(", ")}.`;
}

export type Period = "day" | "week" | "month";

/** Consecutive days `[from, to)` of one week (from Monday) or month. */
export interface Bin {
  start: string;
  from: number;
  to: number;
}

export function bins(days: readonly string[], period: Period): Bin[] {
  const found: Bin[] = [];
  for (const [i, day] of days.entries()) {
    const start = startOf(day, period);
    const last = found.at(-1);
    if (last?.start === start) last.to = i + 1;
    else found.push({ start, from: i, to: i + 1 });
  }
  return found;
}

const known = (values: Values): number[] => values.filter((v) => v !== null);
export const average = (values: Values): number | null => mean(values, (v) => v ?? NaN) ?? null;
export const averages = (values: Values, over: readonly Bin[]): Values =>
  over.map(({ from, to }) => average(values.slice(from, to)));

export interface Candle {
  open: number;
  close: number;
  low: number;
  high: number;
  mean: number;
}

/** The first and last price, the extremes and the mean of each bin; null without prices. */
export function candles(price: MarketDaily["price"], over: readonly Bin[]): (Candle | null)[] {
  return over.map(({ from, to }) => {
    const part = (values: Values) => known(values.slice(from, to));
    const open = part(price.open)[0];
    const close = part(price.close).at(-1);
    const [low, high, middle] = [min(part(price.low)), max(part(price.high)), mean(part(price.mean))];
    if (
      open === undefined ||
      close === undefined ||
      low === undefined ||
      high === undefined ||
      middle === undefined
    ) {
      return null;
    }
    return { open, close, low, high, mean: middle };
  });
}

/** The mean of each hour over the bin's days: [bin][hour]. */
export const hourMeans = (byHour: readonly Values[], over: readonly Bin[]): Values[] =>
  over.map(({ from, to }) =>
    range(24).map((hour) => average(byHour.slice(from, to).map((day) => day[hour] ?? null))),
  );

/** Athens is always one hour ahead of Brussels, so Brussels hour 23 is midnight in Athens. */
export const athensLabel = (brusselsHour: number): string =>
  `${String((brusselsHour + 1) % 24).padStart(2, "0")}:00`;

export interface Fit {
  /** Pearson's correlation, -1 to 1. */
  r: number;
  slope: number;
  intercept: number;
  n: number;
}

/** The straight line through the pairs where both values are known. */
export function fit(x: Values, y: Values): Fit | undefined {
  const pairs: [number, number][] = [];
  for (const [i, a] of x.entries()) {
    const b = y[i];
    if (a !== null && b !== null && b !== undefined) pairs.push([a, b]);
  }
  const xs = pairs.map(([a]) => a);
  const ys = pairs.map(([, b]) => b);
  const varies = (values: number[]) => values.some((v) => v !== values[0]);
  // A constant has no correlation with anything.
  if (pairs.length < 3 || !varies(xs) || !varies(ys)) return undefined;
  const { m, b } = linearRegression(pairs);
  return { r: sampleCorrelation(xs, ys), slope: m, intercept: b, n: pairs.length };
}

/** Add or subtract columns of equal length; null where any of them is null. */
export const combine = (a: Values, b: Values, by: (a: number, b: number) => number): Values =>
  a.map((v, i) => {
    const w = b[i];
    return v === null || w === null || w === undefined ? null : by(v, w);
  });

/** The mean across several columns, over those that have a value. */
export const across = (columns: readonly Values[]): Values =>
  (columns[0] ?? []).map((_, i) => average(columns.map((column) => column[i] ?? null)));

/** The mean absolute difference, over the pairs that both have a value. */
export const meanMiss = (a: Values, b: Values): number | null =>
  average(combine(a, b, (v, w) => Math.abs(v - w)));

/** The delivery (Brussels) day and hour of an instant: Brussels is one hour behind Athens. */
export function delivery(ms: number): { day: string; hour: number } {
  const wall = new Date(ms + athensOffset(ms) - HOUR_MS);
  return { day: wall.toISOString().slice(0, 10), hour: wall.getUTCHours() };
}

/** The mean of each hour of each delivery day: the columns of a heatmap. */
export function byDayHour(at: readonly number[], values: Values): { days: string[]; cells: Values[] } {
  const found = new Map<string, number[][]>();
  for (const [i, ms] of at.entries()) {
    const value = values[i] ?? null;
    if (value === null) continue;
    const { day, hour } = delivery(ms);
    let hours = found.get(day);
    if (!hours) found.set(day, (hours = range(24).map(() => [])));
    hours[hour]?.push(value);
  }
  return {
    days: [...found.keys()],
    cells: [...found.values()].map((hours) => hours.map((h) => mean(h) ?? null)),
  };
}

/** The mean of each Athens hour of the day. */
export function hourProfile(at: readonly number[], values: Values): Values {
  const hours = range(24).map((): number[] => []);
  for (const [i, ms] of at.entries()) {
    const value = values[i] ?? null;
    if (value !== null) hours[athensHour(ms)]?.push(value);
  }
  return hours.map((h) => mean(h) ?? null);
}

/** The values at or above zero, and those below: stacked areas must not change sign. */
export const signed = (values: Values): { above: Values; below: Values } => ({
  above: values.map((v) => (v === null ? null : Math.max(0, v))),
  below: values.map((v) => (v === null ? null : Math.min(0, v))),
});

/** The sum across columns; null where none of them has a value. */
export const total = (columns: readonly Values[]): Values =>
  (columns[0] ?? []).map((_, i) => {
    const here = columns.map((column) => column[i] ?? null).filter((v) => v !== null);
    return here.length === 0 ? null : here.reduce((a, b) => a + b, 0);
  });

/**
 * Instants in order, with one empty position wherever some are missing, and where each of them
 * stands, so that a line does not run across the gap.
 */
export function withGaps(at: readonly number[]): { at: number[]; index: (number | undefined)[] } {
  const all: number[] = [];
  const index: (number | undefined)[] = [];
  for (const [i, ms] of at.entries()) {
    const before = at[i - 1];
    if (before !== undefined && ms - before > QUARTER_MS) {
      all.push(before + QUARTER_MS);
      index.push(undefined);
    }
    all.push(ms);
    index.push(i);
  }
  return { at: all, index };
}

/** The mean miss of each delivery day. */
export function dailyMiss(at: readonly number[], forecast: Values, actual: Values): Map<string, number> {
  const days = new Map<string, number[]>();
  for (const [i, ms] of at.entries()) {
    const [f, a] = [forecast[i] ?? null, actual[i] ?? null];
    if (f === null || a === null) continue;
    const { day } = delivery(ms);
    let misses = days.get(day);
    if (!misses) days.set(day, (misses = []));
    misses.push(Math.abs(f - a));
  }
  return new Map([...days].map(([day, misses]) => [day, mean(misses) ?? 0]));
}

export interface LatestDay {
  day: Day;
  /** First and last position of the day. */
  from: number;
  to: number;
  /** Its forecast is not drawn: it was made after the prices were known. */
  priceOnly: boolean;
}

/** The real price and the daily forecasts on one axis of times. */
export interface Latest {
  at: number[];
  actual: Values;
  p10: Values;
  p50: Values;
  p90: Values;
  /** Positions of the days whose forecast is not drawn. */
  hidden: boolean[];
  days: LatestDay[];
}

/**
 * Where there is a real price, a forecast that was not made in advance is left out (the holdout
 * rule, DEC-021). Without one every forecast is there.
 */
export function latest(days: readonly Day[], price?: { at: readonly number[]; values: Values }): Latest {
  const ordered = oldestFirst(days);
  const real = new Map(price?.at.map((ms, i) => [ms, price.values[i] ?? null]));
  const stamps = new Set([...real.keys(), ...ordered.flatMap(times)]);
  const { at } = withGaps([...stamps].sort((a, b) => a - b));
  const where = new Map(at.map((ms, i) => [ms, i]));
  const empty = (): Values => at.map(() => null);
  const line: Latest = {
    at,
    actual: at.map((ms) => real.get(ms) ?? null),
    p10: empty(),
    p50: empty(),
    p90: empty(),
    hidden: at.map(() => false),
    days: [],
  };
  for (const day of ordered) {
    const priceOnly = price !== undefined && !day.live;
    const positions = times(day).map((ms) => where.get(ms) ?? 0);
    for (const [i, k] of positions.entries()) {
      const point = day.points[i];
      if (priceOnly) line.hidden[k] = true;
      else if (point) [line.p10[k], line.p50[k], line.p90[k]] = [point.p10, point.p50, point.p90];
    }
    line.days.push({ day, from: positions[0] ?? 0, to: positions.at(-1) ?? 0, priceOnly });
  }
  return line;
}

export type Dates = [from: string, to: string];

/** The first and last delivery day of each position of an axis, in order. */
export interface Days {
  starts: readonly string[];
  ends: readonly string[];
}

/**
 * The nearest valid range to what the two date fields hold: inside `bounds`, with From not after To.
 * An empty field keeps what it showed before, and the field that was set wins over the other.
 */
export function clampDates(asked: Dates, edited: 0 | 1, before: Dates, [first, last]: Dates): Dates {
  const inside = (date: string, i: 0 | 1): string => {
    const given = date || before[i] || (i === 0 ? first : last);
    if (given < first) return first;
    return given > last ? last : given;
  };
  const [from, to] = [inside(asked[0], 0), inside(asked[1], 1)];
  if (from <= to) return [from, to];
  return edited === 0 ? [from, from] : [to, to];
}

const apart = (a: string, b: string): number => Math.abs(Date.parse(a) - Date.parse(b));

/** The positions of a range of days. A range without data gives the day nearest to it. */
export function positions({ starts, ends }: Days, [from, to]: Dates): [number, number] {
  let first = ends.findIndex((day) => day >= from);
  let last = starts.findLastIndex((day) => day <= to);
  if (first < 0) first = starts.length - 1;
  if (last < 0) last = 0;
  if (first <= last) return [first, last];
  // Nothing in between: `last` is the data before the range and `first` the data after it.
  const day = apart(ends[last] ?? from, from) <= apart(starts[first] ?? to, to) ? ends[last] : starts[first];
  return [starts.indexOf(day ?? ""), ends.lastIndexOf(day ?? "")];
}

export interface InPeriod {
  period: number;
  dates: Dates;
  /** The date that was asked for and has no data. */
  missed?: string;
}

/**
 * Which period, as `[first, last]` days, holds a range: the one with the date that was set, or the
 * nearest one. The range is cut to it.
 */
export function inPeriod(dates: Dates, edited: 0 | 1, periods: readonly Dates[]): InPeriod {
  const date = dates[edited];
  const distance = ([first, last]: Dates): number => {
    if (date < first) return apart(date, first);
    return date > last ? apart(date, last) : 0;
  };
  const period = periods.indexOf(least(periods, (a, b) => distance(a) - distance(b)) ?? ["", ""]);
  const bounds = periods[period] ?? dates;
  const cut = clampDates(dates, edited, dates, bounds);
  return { period, dates: cut, ...(distance(bounds) > 0 ? { missed: date } : {}) };
}

/** The day `by` days after `day`. */
export const addDays = (day: string, by: number): string =>
  new Date(Date.parse(day) + by * 86_400_000).toISOString().slice(0, 10);
