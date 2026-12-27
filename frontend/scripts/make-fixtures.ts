// Writes the fixture JSON of the site. Every value is INVENTED from a drawn price shape and seeded
// noise: none is a real market price, forecast or score. The model names are the real ones, so that
// the page looks as it will. Deterministic: `npm run fixtures` gives the same files.
import { writeFileSync } from "node:fs";
import { join } from "node:path";

import { randomLcg, randomNormal } from "d3-random";
import { scaleLinear } from "d3-scale";

const GENERATED_AT = "2026-10-27T08:05:00Z";
const MODEL = "average_full";
const QUARTER_MS = 15 * 60 * 1000;

interface DaySpec {
  day: string;
  start: string; // the start of the Brussels day in UTC
  count: number; // quarter-hours: 92, 96 or 100
  level: number; // added to every price
  fallback?: boolean;
  unpublished?: boolean; // no actual prices yet
  madeLater?: string; // when a forecast that was not made in advance was stored
  flatNoon?: boolean; // exactly zero from 12:00 to 14:30: several hours tie for cheapest
  lateSpike?: boolean; // the highest price is the last quarter-hour
}

const autumnDay: DaySpec = {
  day: "2026-10-25",
  start: "2026-10-24T22:00:00Z",
  count: 100,
  level: -6,
};

// The consecutive days that the page normally has.
const DAYS: DaySpec[] = [
  {
    day: "2026-10-21",
    start: "2026-10-20T22:00:00Z",
    count: 96,
    level: 4,
    madeLater: "2026-10-23T12:30:00Z",
  },
  { day: "2026-10-22", start: "2026-10-21T22:00:00Z", count: 96, level: 10 },
  { day: "2026-10-23", start: "2026-10-22T22:00:00Z", count: 96, level: 0, flatNoon: true },
  { day: "2026-10-24", start: "2026-10-23T22:00:00Z", count: 96, level: -4, lateSpike: true },
  autumnDay,
  { day: "2026-10-26", start: "2026-10-25T23:00:00Z", count: 96, level: 14, fallback: true },
  { day: "2026-10-27", start: "2026-10-26T23:00:00Z", count: 96, level: 0 },
  { day: "2026-10-28", start: "2026-10-27T23:00:00Z", count: 96, level: -2, unpublished: true },
];

// For the tests only: the days of both clock changes, the spring one with negative prices.
const CLOCK_CHANGE_DAYS: DaySpec[] = [
  { day: "2026-03-29", start: "2026-03-28T23:00:00Z", count: 92, level: -20 },
  autumnDay,
];

// The 14 days that end on the last day with actual prices.
const SCORED_DAYS = Array.from({ length: 14 }, (_, i) => `2026-10-${String(14 + i)}`);

// EUR/MWh by Athens hour: a night, a morning bump, a plateau near zero, a sharp evening ramp.
const shape = scaleLinear(
  [1, 4, 7, 8.5, 11, 15.5, 17.5, 19.5, 20.25, 21.5, 23, 25],
  [104, 92, 128, 112, 4, 3, 62, 205, 232, 168, 128, 108],
);

const round = (value: number): number => Math.round(value * 10) / 10;
const utc = (ms: number): string => new Date(ms).toISOString().replace(".000Z", "Z");

function points(spec: DaySpec) {
  const noise = randomNormal.source(randomLcg(Number(spec.day.replaceAll("-", "")) / 1e8))();
  return Array.from({ length: spec.count }, (_, i) => {
    const hour = 1 + i / 4;
    const base = shape(hour);
    let p50 = base + spec.level + noise() * (base < 20 ? 2.5 : 6);
    // Near zero the market repeats round values.
    if (base < 20) p50 = Math.round(p50 / 5) * 5;
    if (spec.flatNoon === true && hour >= 12 && hour < 14.5) p50 = 0;
    if (spec.lateSpike === true && i >= spec.count - 4) p50 = 215 + 20 * (i - spec.count + 4);
    const spread = 7 + 0.1 * Math.abs(p50);
    const actual = p50 + noise() * (base < 20 ? 4 : 11);
    return {
      ts: utc(Date.parse(spec.start) + i * QUARTER_MS),
      p10: round(p50 - spread),
      p50: round(p50),
      p90: round(p50 + spread),
      ...(spec.unpublished === true ? {} : { actual: round(actual) }),
    };
  });
}

// The cut-off is 10:00 Athens on the day before, 15 hours before the market day starts; a forecast
// made in advance is stored two minutes later.
function forecastDay(spec: DaySpec) {
  const issued = Date.parse(spec.start) - 15 * 3_600_000;
  return {
    day: spec.day,
    issued_at: utc(issued),
    made_at: spec.madeLater ?? utc(issued + 2 * 60_000),
    live: spec.madeLater === undefined,
    fallback: spec.fallback === true,
    points: points(spec),
  };
}

export function fixtures(): Record<string, unknown> {
  const head = { schema_version: 1, generated_at: GENERATED_AT };
  const row = (model: string, mae: number, rmae: number, pinball_loss: number, coverage: number) => ({
    model,
    days: 365,
    mae,
    rmae,
    pinball_loss,
    coverage,
  });
  const forecasts = (days: DaySpec[]) => ({ ...head, model: MODEL, days: days.map(forecastDay) });
  return {
    "forecasts.json": forecasts(DAYS),
    "forecasts-clock-changes.json": forecasts(CLOCK_CHANGE_DAYS),
    "scores.json": {
      ...head,
      scores: SCORED_DAYS.map((day, i) => {
        const fallback = DAYS.some((d) => d.day === day && d.fallback === true);
        const mae = 14 + 5 * Math.sin(i * 1.7) + (fallback ? 9 : 0);
        return {
          day,
          model: MODEL,
          mae: round(mae),
          rmae: fallback ? null : Math.round(mae * 4) / 100,
          pinball_loss: round(mae / 3),
          coverage: Math.round(80 + 8 * Math.sin(i * 2.3)),
          fallback,
        };
      }),
    },
    "leaderboard.json": {
      ...head,
      window: { start: "2025-01-01", end: "2026-01-01", scope: "invented example data" },
      rows: [
        row("yesterday", 27.9, 1.13, 10.4, 71),
        row("epf_naive", 24.6, 1, 9.2, 73),
        row("lear", 18.4, 0.75, 6.8, 76.5),
        row("ddnn", 17.9, 0.73, 6.4, 78.1),
        row("ridge_full", 19.1, 0.78, 7, 75.9),
        row("xgboost_henex", 17.2, 0.7, 6.2, 77.4),
        row("lightgbm_full", 16.6, 0.67, 6, 78),
        row("lightgbm_henex", 16.9, 0.69, 6.1, 77.6),
        row("chronos", 16.1, 0.65, 5.8, 79),
        row("tabpfn", 16.4, 0.67, 5.9, 78.8),
        row("tabpfn_full", 14.8, 0.6, 5.3, 79.6),
        row("average", 15.3, 0.62, 5.4, 80.9),
        row("average_full", 14.1, 0.57, 5, 80.3),
      ],
    },
    "status.json": {
      ...head,
      sources: {
        henex: { last_ingest_at: "2026-10-27T07:30:00Z" },
        admie: { last_ingest_at: "2026-10-27T07:40:00Z" },
        openmeteo: { last_ingest_at: "2026-10-27T07:45:00Z" },
      },
      last_forecast_at: "2026-10-27T08:00:00Z",
      fallback_days: ["2026-10-26"],
    },
  };
}

export const serialize = (document: unknown): string => `${JSON.stringify(document)}\n`;

if (import.meta.main) {
  for (const [name, document] of Object.entries(fixtures())) {
    writeFileSync(join(import.meta.dirname, "..", "fixtures", name), serialize(document));
  }
}
