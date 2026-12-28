// Pure logic of the site: the day's cheapest and most expensive hours, scores, periods of days,
// correlation, model names and staleness.
import { extent, greatest, max, mean, min, range } from "d3-array";
import { linearRegression, sampleCorrelation } from "simple-statistics";

import {
  SOURCES,
  type Day,
  type LiveEntry,
  type LiveForecasts,
  type MarketDaily,
  type MarketRecent,
  type ModelEntry,
  type ModelForecasts,
  type Point,
  type Row,
  type Score,
  type SeriesMap,
  type Status,
  type Values,
} from "./data.ts";
import { athensHour, athensOffset, DAY_MS, dayLong, HOUR_MS, QUARTER_MS, startOf } from "./time.ts";

// The jobs run daily, so data older than a day and a half means a run was missed.
export const STALE_AFTER_HOURS = 36;
/** From this day only live forecasts are drawn (the holdout rule, DEC-021). */
export const HOLDOUT = "2026-07-01";
/** The most days that a chart draws every 15 minutes (DEC-063). */
export const DETAIL_DAYS = 92;
/** The model that the daily run is for: the status is about it, and it is chosen at first. */
export const DAILY_MODEL = "average_full";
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

export interface LiveRow {
  model: string;
  mae: number;
  pinball_loss: number;
  coverage: number;
  /** How many of the days a simple rule forecast, because the model could not run. */
  fallbacks: number;
}

/**
 * The models on live days, the closest first, over the days on which every one of them was scored,
 * so that they are compared on the same days.
 */
export function liveRanking(scores: readonly Score[]): { days: string[]; rows: LiveRow[] } {
  const models = new Map<string, Map<string, Score>>();
  for (const score of scores) {
    let days = models.get(score.model);
    if (!days) models.set(score.model, (days = new Map<string, Score>()));
    days.set(score.day, score);
  }
  const days = [...new Set(scores.map((score) => score.day))]
    .sort()
    .filter((day) => [...models.values()].every((scored) => scored.has(day)));
  if (days.length === 0) return { days, rows: [] };
  const rows = [...models].map(([model, scored]): LiveRow => {
    const common = days.flatMap((day) => scored.get(day) ?? []);
    return {
      model,
      mae: mean(common, (s) => s.mae) ?? 0,
      pinball_loss: mean(common, (s) => s.pinball_loss) ?? 0,
      coverage: mean(common, (s) => s.coverage) ?? 0,
      fallbacks: common.filter((s) => s.fallback).length,
    };
  });
  return { days, rows: rows.sort((a, b) => a.mae - b.mae) };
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
  ddnn_long: { name: "Neural network, trained on longer history", color: "--c3", line: "dotted" },
  lightgbm_full: { name: "LightGBM, all inputs", color: "--c7" },
  lightgbm_henex: { name: "LightGBM with market volumes", color: "--c7", line: "dashed" },
  lightgbm: { name: "LightGBM", color: "--c7", line: "dashed" },
  xgboost_full: { name: "XGBoost, all inputs", color: "--c5" },
  xgboost_henex: { name: "XGBoost with market volumes", color: "--c5", line: "dashed" },
  xgboost: { name: "XGBoost", color: "--c5", line: "dashed" },
  ridge_full: { name: "Ridge regression, all inputs", color: "--c6" },
  ridge: { name: "Ridge regression", color: "--c6", line: "dashed" },
  ridge_henex: { name: "Ridge regression with market volumes", color: "--c6", line: "dotted" },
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

/** A stored forecast day of a model on an axis of times. */
export interface LineDay {
  day: Day;
  /** First and last position of the day. */
  from: number;
  to: number;
  /** Its forecast is not drawn: it was made after the prices were known. */
  priceOnly: boolean;
}

/** The line of one model on an axis of times. */
export interface ModelLine {
  model: string;
  p10: Values;
  p50: Values;
  p90: Values;
  /** Positions of the days whose forecast is not drawn. */
  hidden: boolean[];
  /** The days of the stored forecasts, the backtest aside. */
  days: LineDay[];
}

/** The real price, the backtest and the stored forecasts on one axis of times. */
export interface History {
  at: number[];
  actual: Values;
  lines: ModelLine[];
  /** Where the days of the stored forecasts begin, in order. */
  starts: number[];
}

type Stepped = Pick<ModelForecasts, "start" | "step_minutes" | "p50">;

/** The instants of the values of a model file. */
export const fileTimes = ({ start, step_minutes, p50 }: Stepped): number[] => {
  const first = Date.parse(start);
  return p50.map((_, i) => first + i * step_minutes * 60_000);
};

/** The days of a model's live files in a range, each with the values of its quarter-hours. */
export function liveDays(files: readonly LiveForecasts[], [from, to]: Dates): Day[] {
  return files.flatMap((file) => {
    const points = new Map<string, Point[]>();
    for (const [i, ms] of fileTimes(file).entries()) {
      const [p10, p50, p90] = [file.p10[i] ?? null, file.p50[i] ?? null, file.p90[i] ?? null];
      if (p10 === null || p50 === null || p90 === null) continue;
      const { day } = delivery(ms);
      let found = points.get(day);
      if (!found) points.set(day, (found = []));
      found.push({ ts: new Date(ms).toISOString(), p10, p50, p90 });
    }
    return file.days
      .filter(({ day }) => day >= from && day <= to)
      .map((day) => ({ ...day, points: points.get(day.day) ?? [] }));
  });
}

/** The values of yearly model files at the given instants; null where no file has one. */
function onTimes(at: readonly number[], files: readonly ModelForecasts[], key: "p10" | "p50" | "p90"): Values {
  const read = files.map((file) => ({
    start: Date.parse(file.start),
    step: file.step_minutes * 60_000,
    values: file[key],
  }));
  return at.map((ms) => {
    for (const { start, step, values } of read) {
      const value = values[(ms - start) / step];
      if (value !== null && value !== undefined) return value;
    }
    return null;
  });
}

/**
 * One line per model on the times of the market and of the stored forecasts. Backtest forecasts stop
 * before the holdout. Where there is a real price, a stored forecast that was not made in advance is
 * left out (the holdout rule, DEC-021); without one every stored forecast is there.
 */
export function history(
  times_: readonly number[],
  actual: Values | undefined,
  models: readonly { model: string; files: readonly ModelForecasts[]; live: readonly Day[] }[],
): History {
  const real = new Map(times_.map((ms, i) => [ms, actual?.[i] ?? null]));
  const stamps = new Set([...times_, ...models.flatMap((m) => m.live.flatMap(times))]);
  const { at } = withGaps([...stamps].sort((a, b) => a - b));
  const where = new Map(at.map((ms, i) => [ms, i]));
  const held = at.map((ms) => delivery(ms).day >= HOLDOUT);
  const lines = models.map(({ model, files, live }): ModelLine => {
    const backtest = (key: "p10" | "p50" | "p90") => onTimes(at, files, key).map((v, i) => (held[i] ? null : v));
    const line = {
      model,
      p10: backtest("p10"),
      p50: backtest("p50"),
      p90: backtest("p90"),
      hidden: at.map(() => false),
    };
    const days = oldestFirst(live).map((day): LineDay => {
      const priceOnly = actual !== undefined && !day.live;
      const positions = times(day).map((ms) => where.get(ms) ?? 0);
      for (const [i, k] of positions.entries()) {
        const point = day.points[i];
        if (!point) continue;
        if (priceOnly) line.hidden[k] = line.p50[k] === null;
        else [line.p10[k], line.p50[k], line.p90[k]] = [point.p10, point.p50, point.p90];
      }
      return { day, from: positions[0] ?? 0, to: positions.at(-1) ?? 0, priceOnly };
    });
    return { ...line, days };
  });
  const starts = [...new Set(lines.flatMap((line) => line.days.map((day) => day.from)))]
    .sort((a, b) => a - b)
    .map((i) => at[i] ?? 0);
  return { at, actual: at.map((ms) => real.get(ms) ?? null), lines, starts };
}

/** The mean forecast of each delivery day of a model, from its backtest files and the daily forecasts. */
export function dayForecasts(
  files: readonly ModelForecasts[],
  live: readonly Day[],
  withPrice: boolean,
): Map<string, number> {
  const found = new Map<string, number[]>();
  for (const file of files) {
    for (const [i, ms] of fileTimes(file).entries()) {
      const value = file.p50[i] ?? null;
      if (value === null) continue;
      const { day } = delivery(ms);
      if (day >= HOLDOUT) continue;
      let values = found.get(day);
      if (!values) found.set(day, (values = []));
      values.push(value);
    }
  }
  const means = new Map([...found].map(([day, values]) => [day, mean(values) ?? 0]));
  for (const day of live) {
    if (day.live || !withPrice) means.set(day.day, dayMean(day));
  }
  return means;
}

/**
 * Why a chosen model has no line between two days, in words that follow its name. `entry` is its
 * backtest and `live` its stored forecasts, where published.
 */
export function whyEmpty(
  [from, to]: Dates,
  entry: Pick<ModelEntry, "first_day" | "last_day"> | undefined,
  live: Pick<LiveEntry, "first_day"> | undefined,
): string {
  const first = entry?.first_day ?? live?.first_day;
  if (first === undefined) return "no forecasts of it are published here.";
  if (to < first) return `its forecasts start on ${dayLong(first)}.`;
  if (from >= HOLDOUT) {
    return live
      ? "from 1 July 2026 only live forecasts are drawn, and none of these days has one."
      : "the backtest ends on 30 June 2026. After that only live forecasts are drawn, and none of it is published here.";
  }
  if (!live && entry && from > entry.last_day) return `its forecasts end on ${dayLong(entry.last_day)}.`;
  return "it has no forecast of these days.";
}

/** The years of a model whose files hold days of a range. */
export const yearsFor = (
  entry: Pick<ModelEntry, "first_day" | "last_day" | "years"> | undefined,
  [from, to]: Dates,
): number[] =>
  !entry || to < entry.first_day || from > entry.last_day
    ? []
    : entry.years.filter((year) => year >= Number(from.slice(0, 4)) && year <= Number(to.slice(0, 4)));

/** The series of several month files on one axis of times, with a break where times are missing. */
export function joined(parts: readonly Pick<MarketRecent, "ts" | "series">[]): { at: number[]; series: SeriesMap } {
  const stamps = parts.flatMap((part) => part.ts.map((ts) => Date.parse(ts)));
  const { at, index } = withGaps(stamps);
  const series: SeriesMap = {};
  const ids = new Set(parts.flatMap((part) => Object.keys(part.series)));
  for (const id of ids) {
    const found = parts.map((part) => part.series[id]).find((s) => s !== undefined);
    if (!found) continue;
    const all = parts.flatMap((part) => part.series[id]?.values ?? part.ts.map(() => null));
    series[id] = { ...found, values: index.map((i) => (i === undefined ? null : (all[i] ?? null))) };
  }
  return { at, series };
}

/** The number of days from the first to the last, both included. */
export const dayCount = ([from, to]: Dates): number => Math.round((Date.parse(to) - Date.parse(from)) / DAY_MS) + 1;

/** The last `count` days of a range, or all of a shorter one. */
export const lastDays = ([from, to]: Dates, count: number): Dates => {
  const start = addDays(to, 1 - count);
  return [start > from ? start : from, to];
};

export const daysBetween = ([from, to]: Dates): string[] =>
  range(Math.max(0, dayCount([from, to]))).map((i) => addDays(from, i));

/** The months, of those that exist, that hold days of a range. */
export const monthsBetween = (months: readonly string[], [from, to]: Dates): string[] =>
  months.filter((month) => month >= from.slice(0, 7) && month <= to.slice(0, 7));

/** The whole months of a range, so that the days next to it are there too. */
export const wholeMonths = ([from, to]: Dates): Dates => [
  startOf(from, "month"),
  addDays(startOf(addDays(startOf(to, "month"), 32), "month"), -1),
];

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

/** The day `by` days after `day`. */
export const addDays = (day: string, by: number): string =>
  new Date(Date.parse(day) + by * 86_400_000).toISOString().slice(0, 10);
