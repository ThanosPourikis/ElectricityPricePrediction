// Writes the fixture JSON of the site. Every value is INVENTED from sine waves: none is a real
// market price, forecast or score. Deterministic: `npm run fixtures` gives the same files.
import { writeFileSync } from "node:fs";
import { join } from "node:path";

const GENERATED_AT = "2026-10-27T08:05:00Z";
const MODEL = "invented-example-model";
const QUARTER_MS = 15 * 60 * 1000;

interface DaySpec {
  day: string;
  start: string; // the start of the Brussels day in UTC
  count: number; // quarter-hours: 92, 96 or 100
  issued_at: string; // 10:00 Athens on the day before
  fallback: boolean;
  actual: boolean;
  level: number;
}

const spec = (
  day: string,
  start: string,
  count: number,
  issued_at: string,
  level: number,
  { fallback = false, actual = true } = {},
): DaySpec => ({ day, start, count, issued_at, level, fallback, actual });

const DAYS = [
  spec("2026-03-29", "2026-03-28T23:00:00Z", 92, "2026-03-28T08:00:00Z", 40),
  spec("2026-10-25", "2026-10-24T22:00:00Z", 100, "2026-10-24T07:00:00Z", 90),
  spec("2026-10-26", "2026-10-25T23:00:00Z", 96, "2026-10-25T08:00:00Z", 110, { fallback: true }),
  spec("2026-10-27", "2026-10-26T23:00:00Z", 96, "2026-10-26T08:00:00Z", 100),
  spec("2026-10-28", "2026-10-27T23:00:00Z", 96, "2026-10-27T08:00:00Z", 95, { actual: false }),
];

const round = (value: number): number => Math.round(value * 10) / 10;
const utc = (ms: number): string => new Date(ms).toISOString().replace(".000Z", "Z");

function points({ start, count, level, actual }: DaySpec) {
  return Array.from({ length: count }, (_, i) => {
    const x = i / count;
    // A dip around midday (below zero on the first day) and an evening peak.
    const midday = -55 * Math.exp(-(((x - 0.5) / 0.1) ** 2));
    const evening = 70 * Math.exp(-(((x - 0.8) / 0.07) ** 2));
    const p50 = level + midday + evening + 8 * Math.sin(x * 4 * Math.PI);
    const spread = 12 + 6 * Math.sin(x * 2 * Math.PI) ** 2;
    return {
      ts: utc(Date.parse(start) + i * QUARTER_MS),
      p10: round(p50 - spread),
      p50: round(p50),
      p90: round(p50 + spread),
      ...(actual ? { actual: round(p50 + 11 * Math.sin(i / 5) + 4 * Math.sin(i / 2)) } : {}),
    };
  });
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
  return {
    "forecasts.json": {
      ...head,
      model: MODEL,
      days: DAYS.map((day) => ({
        day: day.day,
        issued_at: day.issued_at,
        fallback: day.fallback,
        points: points(day),
      })),
    },
    "scores.json": {
      ...head,
      scores: DAYS.filter((day) => day.actual).map((day, i) => ({
        day: day.day,
        model: MODEL,
        mae: round(9 + 2 * i),
        rmae: day.fallback ? null : 0.7 + i / 20,
        pinball_loss: round(3 + i / 2),
        coverage: 82 - 3 * i,
        fallback: day.fallback,
      })),
    },
    "leaderboard.json": {
      ...head,
      window: { start: "2025-01-01", end: "2026-01-01", scope: "invented example, all days" },
      rows: [
        row("invented-naive", 20, 1, 7.5, 76),
        row(MODEL, 14, 0.7, 5.1, 79.5),
        row("invented-average", 13.2, 0.66, 4.8, 80.4),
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
