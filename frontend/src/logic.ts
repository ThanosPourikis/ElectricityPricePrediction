// Pure logic of the site: Athens times, staleness, ordering and the chart's axes.
import { SOURCES, type Day, type Row, type Score, type Status } from "./data.ts";

export const QUARTER_MS = 15 * 60 * 1000;
// The jobs run daily, so data older than a day and a half means a run was missed.
export const STALE_AFTER_HOURS = 36;
export const RECENT_SCORE_DAYS = 14;

export const SOURCE_NAMES = { henex: "HEnEx", admie: "ADMIE", openmeteo: "Open-Meteo" } as const;

const athens = (options: Intl.DateTimeFormatOptions) =>
  new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/Athens", hourCycle: "h23", ...options });

const timeFormat = athens({ hour: "2-digit", minute: "2-digit" });
// The offset tells the two 03:00 hours of the autumn clock change apart.
const zonedTimeFormat = athens({ hour: "2-digit", minute: "2-digit", timeZoneName: "shortOffset" });
const momentFormat = athens({ dateStyle: "medium", timeStyle: "short" });
const dayFormat = new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", dateStyle: "full" });

export const athensTime = (ms: number): string => timeFormat.format(ms);
export const athensZonedTime = (ms: number): string => zonedTimeFormat.format(ms);
export const athensMoment = (iso: string): string => momentFormat.format(Date.parse(iso));
/** A calendar day (YYYY-MM-DD) in words; no time zone shifts it. */
export const dayName = (day: string): string => dayFormat.format(Date.parse(`${day}T00:00:00Z`));

export const price = (value: number): string => value.toFixed(1);

export const latestFirst = (days: readonly Day[]): Day[] =>
  [...days].sort((a, b) => b.day.localeCompare(a.day));

export function recentScores(scores: readonly Score[]): Score[] {
  const days = [...new Set(scores.map((score) => score.day))].sort().reverse();
  const recent = new Set(days.slice(0, RECENT_SCORE_DAYS));
  return scores
    .filter((score) => recent.has(score.day))
    .sort((a, b) => b.day.localeCompare(a.day) || a.model.localeCompare(b.model));
}

export const byMae = (rows: readonly Row[]): Row[] => [...rows].sort((a, b) => a.mae - b.mae);

export const isStale = (iso: string | null, now: number): boolean =>
  iso === null || now - Date.parse(iso) > STALE_AFTER_HOURS * 3_600_000;

/** What the visitor must know about the state of the data. */
export function notices(status: Status, now: number): string[] {
  const out: string[] = [];
  const stale = SOURCES.filter((s) => isStale(status.sources[s].last_ingest_at, now));
  if (stale.length > 0) {
    const names = stale.map((s) => SOURCE_NAMES[s]).join(", ");
    out.push(`Data may be out of date: no update from ${names} in ${STALE_AFTER_HOURS} hours.`);
  }
  if (isStale(status.last_forecast_at, now)) {
    out.push(`The forecast may be out of date: none was made in ${STALE_AFTER_HOURS} hours.`);
  }
  if (status.fallback_days.length > 0) {
    const days = [...status.fallback_days].sort().map(dayName).join("; ");
    out.push(`The model could not run, so a simple fallback forecast was used, for: ${days}.`);
  }
  return out;
}

/** Round axis values that cover [low, high] in about `count` steps. */
export function niceTicks(low: number, high: number, count = 5): number[] {
  const raw = (high - low || 1) / count;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = power * ([1, 2, 5].find((m) => m * power >= raw) ?? 10);
  const first = Math.floor(low / step);
  const last = Math.max(Math.ceil(high / step), first + 1);
  return Array.from({ length: last - first + 1 }, (_, i) =>
    Number(((first + i) * step).toFixed(10)),
  );
}

/** The instants that are a whole Athens hour divisible by `every`. */
export function hourTicks(times: readonly number[], every: number): number[] {
  return times.filter((ms) => {
    const [hour = 0, minute] = athensTime(ms).split(":").map(Number);
    return minute === 0 && hour % every === 0;
  });
}
