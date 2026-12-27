// Pure logic of the site: Athens times, prices, the day's cheapest and most expensive hour,
// accuracy figures and staleness.
import { extent, greatest, max, mean, min, range } from "d3-array";

import { SOURCES, type Day, type Row, type Score, type Status } from "./data.ts";

export const QUARTER_MS = 15 * 60 * 1000;
// The jobs run daily, so data older than a day and a half means a run was missed.
export const STALE_AFTER_HOURS = 36;
export const RECENT_SCORE_DAYS = 14;
/** An hour in quarter-hours: the shortest stretch that "cheapest" and "most expensive" name. */
export const WINDOW_POINTS = 4;
/** Hours this close in mean price count as practically the same: 7.5 EUR/MWh is 0.75 c/kWh. */
export const SAME_PRICE = 7.5;

export const SOURCE_NAMES = { henex: "HEnEx", admie: "ADMIE", openmeteo: "Open-Meteo" } as const;

const athens = (options: Intl.DateTimeFormatOptions) =>
  new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/Athens", hourCycle: "h23", ...options });
const calendar = (options: Intl.DateTimeFormatOptions) =>
  new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", ...options });

const timeFormat = athens({ hour: "2-digit", minute: "2-digit" });
// The offset tells the two 03:00 hours of the autumn clock change apart.
const zonedTimeFormat = athens({ hour: "2-digit", minute: "2-digit", timeZoneName: "shortOffset" });
const momentFormat = athens({ day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const fullDay = calendar({ weekday: "long", day: "numeric", month: "long" });
const shortDay = calendar({ day: "numeric", month: "short" });
const weekday = calendar({ weekday: "short" });

export const athensTime = (at: number | string): string => timeFormat.format(new Date(at));
export const athensZonedTime = (ms: number): string => zonedTimeFormat.format(ms);
export const athensMoment = (iso: string): string => momentFormat.format(Date.parse(iso));

/** A calendar day (YYYY-MM-DD) as a UTC instant, so that no time zone shifts it. */
const atUtc = (day: string): number => Date.parse(`${day}T00:00:00Z`);
export const dayName = (day: string): string => fullDay.format(atUtc(day));
export const dayShort = (day: string): string => shortDay.format(atUtc(day));
export const dayWeekday = (day: string): string => weekday.format(atUtc(day));

const dateIn = (timeZone: string, now: number): string =>
  new Intl.DateTimeFormat("en-CA", { timeZone }).format(now);

/**
 * "Today", "Tomorrow" or "Yesterday", only while the reader's Athens date and the market's
 * Brussels date agree; in the hour where they differ, no relative word is safe.
 */
export function relativeDay(day: string, now: number): string | undefined {
  const today = dateIn("Europe/Athens", now);
  if (today !== dateIn("Europe/Brussels", now)) return undefined;
  const offset = Math.round((atUtc(day) - atUtc(today)) / 86_400_000);
  return ["Yesterday", "Today", "Tomorrow"][offset + 1];
}

const signed = (value: number, digits: number): string => {
  const text = value.toFixed(digits);
  // A real minus sign, and never "-0.0".
  return Number(text) === 0 ? (0).toFixed(digits) : text.replace("-", "\u2212");
};
/** EUR/MWh, as published. */
export const price = (value: number): string => signed(value, 1);
/** Cents per kWh: 100 EUR/MWh is 10 cents per kWh. */
export const cents = (eurPerMwh: number): string => signed(eurPerMwh / 10, 1);

export const times = (day: Day): number[] => day.points.map((p) => Date.parse(p.ts));

/** A time of the day's clock, with the offset where the clock shows it twice. */
export function clock(all: readonly number[], ms: number): string {
  const label = athensTime(ms);
  const twice = all.filter((other) => athensTime(other) === label).length > 1;
  return twice ? athensZonedTime(ms) : label;
}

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
export function extremeWindows(day: Day): { low: Window; high: Window; flat: boolean } {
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

export const latestFirst = (days: readonly Day[]): Day[] =>
  [...days].sort((a, b) => b.day.localeCompare(a.day));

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

// Readable names of the models; a model that is not here keeps its own name.
const MODEL_NAMES: Partial<Record<string, string>> = {
  average_full: "Average of Chronos-2 and TabPFN-2",
  average: "Same average, fewer inputs",
  tabpfn_full: "TabPFN-2",
  tabpfn: "TabPFN-2, prices and calendar",
  chronos: "Chronos-2",
  lightgbm_full: "LightGBM, all inputs",
  lightgbm_henex: "LightGBM with market volumes",
  xgboost_full: "XGBoost, all inputs",
  xgboost_henex: "XGBoost with market volumes",
  ridge_full: "Ridge regression, all inputs",
  ddnn: "Neural network (DDNN)",
  lear: "LEAR (benchmark)",
  epf_naive: "Simple rule (EPF naive)",
  yesterday: "Yesterday's prices",
};
export const modelName = (model: string): string => MODEL_NAMES[model] ?? model;

const BEST_SHOWN = 5;
const BENCHMARK = "lear";
const SIMPLE_RULE = "epf_naive";

/** The bars of the leaderboard: the best few, LEAR, the simple rule and the model in use. */
export function shownRows(rows: readonly Row[], used?: string): Row[] {
  const always = [BENCHMARK, SIMPLE_RULE, used];
  return byMae(rows).filter((row, i) => i < BEST_SHOWN || always.includes(row.model));
}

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

/** The instants that are a whole Athens hour divisible by `every`. */
export function hourTicks(all: readonly number[], every: number): number[] {
  return all.filter((ms) => {
    const [hour = 0, minute] = athensTime(ms).split(":").map(Number);
    return minute === 0 && hour % every === 0;
  });
}
