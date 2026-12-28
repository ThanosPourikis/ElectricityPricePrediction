// The exported JSON: its types (mirroring schemas/) and loading with validation.
import { Validator, type Schema } from "@cfworker/json-schema";

import leaderboardSchema from "../../schemas/leaderboard.schema.json";
import liveIndexSchema from "../../schemas/live-index.schema.json";
import liveSchema from "../../schemas/live.schema.json";
import marketDailySchema from "../../schemas/market-daily.schema.json";
import marketMonthsSchema from "../../schemas/market-months.schema.json";
import marketRecentSchema from "../../schemas/market-recent.schema.json";
import modelErrorsSchema from "../../schemas/model-errors.schema.json";
import modelSchema from "../../schemas/model.schema.json";
import modelsIndexSchema from "../../schemas/models-index.schema.json";
import plantsSchema from "../../schemas/plants.schema.json";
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
}

export interface LiveDay {
  day: string;
  /** The information cut-off. */
  issued_at: string;
  /** When the forecast was stored. */
  made_at: string;
  /** Stored before the prices of the day were published. */
  live: boolean;
  fallback: boolean;
}

/** A day of the stored forecasts with its quarter-hours, as `liveDays` reads it from the files. */
export interface Day extends LiveDay {
  points: Point[];
}

/** The stored forecasts of one model in one year: value i starts step_minutes times i after start. */
export interface LiveForecasts extends Document {
  model: string;
  year: number;
  start: string;
  step_minutes: 15;
  days: LiveDay[];
  p10: Values;
  p50: Values;
  p90: Values;
  /** Only on the days made in advance. */
  actual?: Values;
}

export interface LiveEntry {
  first_day: string;
  last_day: string;
  years: number[];
}

export interface LiveIndex extends Document {
  models: Partial<Record<string, LiveEntry>>;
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
  rmse: number;
  r2: number | null;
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

/** One value per time or day; null where there is none. */
export type Values = (number | null)[];

export interface Series {
  label: string;
  unit: string;
  group: "price" | "load" | "mix" | "border" | "forecast" | "system" | "availability" | "weather";
  values: Values;
}

export type SeriesMap = Partial<Record<string, Series>>;

export interface MarketRecent extends Document {
  ts: string[];
  series: SeriesMap;
}

export interface MarketDaily extends Document {
  /** Delivery days, which are Brussels days. */
  days: string[];
  price: Record<"open" | "high" | "low" | "close" | "mean" | "non_positive", Values>;
  series: SeriesMap;
  /** [day][hour of the Brussels clock, 0 to 23] */
  price_by_hour: Values[];
}

/** One model in the delivery days of one year: value i starts step_minutes times i after start. */
export interface ModelForecasts extends Document {
  model: string;
  year: number;
  run: { name: string; data_cutoff: string };
  start: string;
  step_minutes: 15;
  p10: Values;
  p50: Values;
  p90: Values;
  actual?: Values;
}

export interface MarketMonths extends Document {
  /** YYYY-MM, in order. */
  months: string[];
}

export interface ModelEntry {
  first_day: string;
  last_day: string;
  years: number[];
  missing_days: string[];
  /** Before this day a pretrained model may have seen the prices in training. */
  unseen_from: string | null;
}

export interface ModelsIndex extends Document {
  models: Partial<Record<string, ModelEntry>>;
}

export const PLANT_FUELS = ["lignite", "gas", "hydro"] as const;

export interface Plant {
  label: string;
  fuel: (typeof PLANT_FUELS)[number];
  max: number;
  /** Available MW of each day of the file. */
  values: Values;
}

export interface Plants extends Document {
  days: string[];
  plants: Partial<Record<string, Plant>>;
}

export interface Errors {
  mae_by_hour: Values;
  coverage_by_hour: Values;
  mae_by_month: Values;
  mae_by_regime: Values;
}

export interface ModelErrors extends Document {
  window: { start: string; end: string; days: number };
  /** Athens hours. */
  hours: number[];
  months: string[];
  regimes: string[];
  models: Partial<Record<string, Errors>>;
}

interface Files {
  live: LiveForecasts;
  "live-index": LiveIndex;
  scores: Scores;
  leaderboard: Leaderboard;
  status: Status;
  "market-recent": MarketRecent;
  "market-daily": MarketDaily;
  "model-errors": ModelErrors;
  model: ModelForecasts;
  "market-months": MarketMonths;
  "models-index": ModelsIndex;
  plants: Plants;
}

export const schemas: Record<keyof Files, unknown> = {
  live: liveSchema,
  "live-index": liveIndexSchema,
  scores: scoresSchema,
  leaderboard: leaderboardSchema,
  status: statusSchema,
  "market-recent": marketRecentSchema,
  "market-daily": marketDailySchema,
  "model-errors": modelErrorsSchema,
  model: modelSchema,
  "market-months": marketMonthsSchema,
  "models-index": modelsIndexSchema,
  plants: plantsSchema,
};

/** `absent` is true when the export does not have the file, which can be on purpose. */
export type Loaded<T> = { ok: true; data: T } | { ok: false; absent: boolean; message: string };

const failed = (message: string, absent = false) => ({ ok: false, absent, message }) as const;

export function check<K extends keyof Files>(
  name: K,
  document: unknown,
  file: string = name,
): Loaded<Files[K]> {
  // This validator interprets the schema, so it needs no eval, which the CSP forbids.
  const validator = new Validator(schemas[name] as Schema, "2020-12");
  if (!validator.validate(document).valid) {
    return failed(`The file ${file}.json is not in the expected format.`);
  }
  return { ok: true, data: document as Files[K] };
}

async function fetchFile<K extends keyof Files>(name: K, file: string): Promise<Loaded<Files[K]>> {
  try {
    const response = await fetch(`data/${file}.json`, { cache: "no-cache" });
    if (!response.ok) {
      return failed(`The file ${file}.json is not available.`, response.status === 404);
    }
    return check(name, await response.json(), file);
  } catch (error) {
    console.warn(`loading ${file}.json failed`, error);
    return failed(`The file ${file}.json could not be read.`);
  }
}

const loaded = new Map<string, Promise<Loaded<unknown>>>();

function once<K extends keyof Files>(name: K, file: string): Promise<Loaded<Files[K]>> {
  let promise = loaded.get(file) as Promise<Loaded<Files[K]>> | undefined;
  if (!promise) {
    promise = fetchFile(name, file);
    loaded.set(file, promise);
    // A failure is not kept, so that opening the view again tries again.
    void promise.then((result) => {
      if (!result.ok) loaded.delete(file);
    });
  }
  return promise;
}

/** Load a file once per visit and check it against its schema. */
export const load = <K extends Exclude<keyof Files, "model" | "live">>(name: K): Promise<Loaded<Files[K]>> =>
  once(name, name);

export const loadModel = (model: string, year: number): Promise<Loaded<ModelForecasts>> =>
  once("model", `model-${model}-${year}`);

export const loadLive = (model: string, year: number): Promise<Loaded<LiveForecasts>> =>
  once("live", `live-${model}-${year}`);

/** The market series of one month, in the format of market-recent. */
export const loadMonth = (month: string): Promise<Loaded<MarketRecent>> =>
  once("market-recent", `market-${month}`);
