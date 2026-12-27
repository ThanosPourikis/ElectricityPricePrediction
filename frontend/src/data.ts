// The exported JSON: its types (mirroring schemas/) and loading with validation.
import { Validator, type Schema } from "@cfworker/json-schema";

import forecastsSchema from "../../schemas/forecasts.schema.json";
import leaderboardSchema from "../../schemas/leaderboard.schema.json";
import scoresSchema from "../../schemas/scores.schema.json";
import statusSchema from "../../schemas/status.schema.json";

interface Document {
  schema_version: 1;
  generated_at: string;
}

export interface Point {
  ts: string;
  p10: number;
  p50: number;
  p90: number;
  actual?: number;
}

export interface Day {
  day: string;
  /** The information cut-off. */
  issued_at: string;
  /** When the forecast was stored. */
  made_at: string;
  /** Stored before the prices of the day were published. */
  live: boolean;
  fallback: boolean;
  points: Point[];
}

export interface Forecasts extends Document {
  model: string;
  days: Day[];
}

export interface Score {
  day: string;
  model: string;
  mae: number;
  rmae: number | null;
  pinball_loss: number;
  coverage: number;
  fallback: boolean;
}

export interface Scores extends Document {
  scores: Score[];
}

export interface Row {
  model: string;
  days: number;
  mae: number;
  rmae: number;
  pinball_loss: number;
  coverage: number;
}

export interface Leaderboard extends Document {
  window: { start: string; end: string; scope: string };
  rows: Row[];
}

export const SOURCES = ["henex", "admie", "openmeteo"] as const;

export interface Status extends Document {
  sources: Record<(typeof SOURCES)[number], { last_ingest_at: string | null }>;
  last_forecast_at: string | null;
  fallback_days: string[];
}

interface Files {
  forecasts: Forecasts;
  scores: Scores;
  leaderboard: Leaderboard;
  status: Status;
}

const schemas: Record<keyof Files, unknown> = {
  forecasts: forecastsSchema,
  scores: scoresSchema,
  leaderboard: leaderboardSchema,
  status: statusSchema,
};

export type Loaded<T> = { ok: true; data: T } | { ok: false; message: string };

export function check<K extends keyof Files>(name: K, document: unknown): Loaded<Files[K]> {
  // This validator interprets the schema, so it needs no eval, which the CSP forbids.
  const validator = new Validator(schemas[name] as Schema, "2020-12");
  if (!validator.validate(document).valid) {
    return { ok: false, message: `The file ${name}.json is not in the expected format.` };
  }
  return { ok: true, data: document as Files[K] };
}

export async function load<K extends keyof Files>(name: K): Promise<Loaded<Files[K]>> {
  try {
    const response = await fetch(`data/${name}.json`, { cache: "no-cache" });
    if (!response.ok) {
      return { ok: false, message: `The file ${name}.json is not available.` };
    }
    return check(name, await response.json());
  } catch (error) {
    console.warn(`loading ${name}.json failed`, error);
    return { ok: false, message: `The file ${name}.json could not be read.` };
  }
}
