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

// For the tests only: the spring clock change, with negative prices. The autumn one is in DAYS.
const SPRING_DAY: DaySpec = { day: "2026-03-29", start: "2026-03-28T23:00:00Z", count: 92, level: -20 };

// The other models of the daily run have the latest days, a little above or below the average. A
// model falls back on its own, so none of these days is a fallback.
const latest = (count: number) => DAYS.slice(-count).map((day) => ({ ...day, fallback: false }));
const OTHERS = [
  { model: "chronos", shift: 8, days: latest(3) },
  { model: "tabpfn_full", shift: -6, days: latest(3) },
  { model: "epf_naive", shift: 15, days: latest(2) },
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

/** The stored forecasts of one model: one array per quantile from the first day to the last. */
function liveFile(model: string, specs: DaySpec[], shift = 0) {
  const found = specs.map(forecastDay);
  const start = Date.parse(specs[0]?.start ?? "");
  const last = specs.at(-1);
  const count = (Date.parse(last?.start ?? "") - start) / QUARTER_MS + (last?.count ?? 0);
  const blank = (): (number | null)[] => Array.from({ length: count }, () => null);
  const [p10, p50, p90, actual] = [blank(), blank(), blank(), blank()];
  for (const day of found) {
    for (const point of day.points) {
      const i = (Date.parse(point.ts) - start) / QUARTER_MS;
      [p10[i], p50[i], p90[i]] = [round(point.p10 + shift), round(point.p50 + shift), round(point.p90 + shift)];
      // Prices stand next to the forecasts made in advance only.
      if (day.live) actual[i] = point.actual ?? null;
    }
  }
  return {
    model,
    year: Number(specs[0]?.day.slice(0, 4)),
    start: utc(start),
    step_minutes: 15,
    days: found.map(({ day, issued_at, made_at, live, fallback }) => ({ day, issued_at, made_at, live, fallback })),
    p10,
    p50,
    p90,
    actual,
  };
}

/** Scores of one model on the given days, about `level` EUR/MWh. */
function scoresOf(model: string, days: string[], level: number) {
  return days.map((day, i) => {
    const fallback = model === MODEL && DAYS.some((d) => d.day === day && d.fallback === true);
    const mae = level + 5 * Math.sin(i * 1.7) + (fallback ? 9 : 0);
    return {
      day,
      model,
      mae: round(mae),
      rmae: fallback ? null : Math.round(mae * 4) / 100,
      pinball_loss: round(mae / 3),
      coverage: Math.round(80 + 8 * Math.sin(i * 2.3)),
      fallback,
    };
  });
}

export function fixtures(): Record<string, unknown> {
  const head = { schema_version: 1, generated_at: GENERATED_AT };
  const row = (model: string, mae: number, rmae: number, pinball_loss: number, coverage: number) => ({
    model,
    days: 365,
    mae,
    rmse: round(mae * 1.6),
    r2: model === "yesterday" ? null : Math.round((1 - (mae / 45) ** 2) * 100) / 100,
    rmae,
    pinball_loss,
    coverage,
  });
  const stored = [{ model: MODEL, shift: 0, days: DAYS }, ...OTHERS];
  const rows = [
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
  ];
  return {
    "market-months.json": { ...head, months: ["2025-10", "2026-06", "2026-10"] },
    "market-2025-10.json": { ...head, ...marketPast("2025-10-29T23:00:00Z") },
    "market-2026-06.json": { ...head, ...marketPast("2026-06-28T22:00:00Z") },
    "market-2026-10.json": { ...head, ...marketRecent() },
    "market-daily.json": { ...head, ...marketDaily() },
    "model-errors.json": { ...head, ...modelErrors(rows) },
    ...Object.fromEntries(
      rows.flatMap(({ model, mae }) =>
        yearsOf(model).map((year) => [`model-${model}-${year}.json`, { ...head, ...modelFile(model, mae, year) }]),
      ),
    ),
    "models-index.json": { ...head, ...modelsIndex(rows.map((r) => r.model)) },
    "plants.json": { ...head, ...plants() },
    ...Object.fromEntries(
      stored.map(({ model, shift, days }) => [`live-${model}-2026.json`, { ...head, ...liveFile(model, days, shift) }]),
    ),
    "live-spring.json": { ...head, ...liveFile(MODEL, [SPRING_DAY]) },
    "live-index.json": {
      ...head,
      models: Object.fromEntries(
        stored.map(({ model, days }) => [
          model,
          { first_day: days[0]?.day, last_day: days.at(-1)?.day, years: [2026] },
        ]),
      ),
    },
    "scores.json": {
      ...head,
      scores: [
        ...scoresOf(MODEL, SCORED_DAYS, 14),
        ...scoresOf("chronos", SCORED_DAYS.slice(-2), 12),
        ...scoresOf("tabpfn_full", SCORED_DAYS.slice(-2), 16),
        ...scoresOf("epf_naive", SCORED_DAYS.slice(-2), 24),
      ],
    },
    "leaderboard.json": {
      ...head,
      window: { start: "2026-01-01", end: "2026-07-01", scope: "invented example data" },
      rows,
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

const CITIES = ["athens", "thessaloniki", "patra", "pireas", "hraklio", "larissa"];
const WEATHER = [
  ["temperature_2m", "Temperature", "degC", 14, 6],
  ["wind_speed_10m", "Wind speed", "m/s", 3, 2],
  ["cloud_cover", "Cloud cover", "%", 50, 40],
  ["shortwave_radiation", "Solar radiation", "W/m2", 0, 500],
] as const;

/** Noise that is the same on every run. */
const seeded = (seed: number) => randomNormal.source(randomLcg(seed))();
/** 0 at night, 1 at noon UTC. */
const sun = (hour: number): number => Math.max(0, Math.sin(((hour - 5) / 12) * Math.PI));

const FUELS = [
  ["henex.volume.lignite", "Lignite", 400, 0],
  ["henex.volume.crete_conventional", "Crete conventional", 40, 0],
  ["henex.volume.natural_gas", "Natural gas", 2500, -1200],
  ["henex.volume.hydro", "Big hydro", 400, -200],
  ["henex.volume.res", "Renewables", 1500, 4500],
  ["henex.volume.storage", "Batteries", 150, -500],
  ["henex.volume.other", "Other", 0, 0],
] as const;
const BORDERS = [
  ["al", "Albania", 100],
  ["bg", "Bulgaria", -600],
  ["it", "Italy", -300],
  ["mk", "North Macedonia", -200],
  ["tr", "Turkey", 50],
] as const;

type Group = "price" | "load" | "mix" | "border" | "forecast" | "system" | "availability" | "weather";
const entry = (label: string, unit: string, group: Group, values: (number | null)[]) => ({
  label,
  unit,
  group,
  values,
});

/** The load, the fuels and the borders at the hours of the day (UTC) given, in MW. */
function volumes(hours: number[], seed: number) {
  const noise = seeded(seed);
  const vary = (base: number) => round(base + noise() * Math.abs(base) * 0.1);
  const layers: [string, ReturnType<typeof entry>][] = [
    [
      "henex.volume.load",
      entry("Day-ahead load", "MW", "load", hours.map((h) => vary(5500 + 1200 * sun(h - 3)))),
    ],
    ...FUELS.map(([id, label, base, bySun]): (typeof layers)[number] => [
      id,
      entry(label, "MW", "mix", hours.map((h) => vary(base + bySun * sun(h)))),
    ]),
    ...BORDERS.map(([code, label, base]): (typeof layers)[number] => [
      `henex.net_import.${code}`,
      entry(label, "MW", "border", hours.map(() => vary(base))),
    ]),
  ];
  return Object.fromEntries(layers);
}

/** One value per day in the market, repeated over its quarter-hours. */
function availability(length: number) {
  const of = (label: string, base: number) =>
    entry(label, "MW", "availability", Array.from({ length }, (_, i) => base + 50 * Math.floor(i / 96)));
  return {
    "admie.available_lignite": of("Lignite available", 1100),
    "admie.available_gas": of("Natural gas available", 5200),
    "admie.available_hydro": of("Hydro available", 2400),
  };
}

/** Two earlier delivery days with a few series, for the ranges that reach back. */
function marketPast(start: string) {
  const ts = Array.from({ length: 192 }, (_, i) => Date.parse(start) + i * QUARTER_MS);
  const day = (base: number, bySun: number) => ts.map((ms) => round(base + bySun * sun(new Date(ms).getUTCHours())));
  return {
    ts: ts.map(utc),
    series: {
      "henex.day_ahead_price": entry("Day-ahead price", "EUR/MWh", "price", day(140, -130)),
      "admie.load_forecast": entry("Load forecast", "MW", "load", day(5500, 900)),
      "admie.res_forecast": entry("RES forecast", "MW", "forecast", day(1500, 4500)),
    },
  };
}

/** Every 15 minutes of the delivery days 21 to 28 October 2026; the price of the 28th is not out. */
function marketRecent() {
  const from = Date.parse("2026-10-20T22:00:00Z");
  const to = Date.parse("2026-10-28T23:00:00Z");
  const published = Date.parse("2026-10-27T23:00:00Z");
  const ts = Array.from({ length: (to - from) / QUARTER_MS }, (_, i) => from + i * QUARTER_MS);
  const hours = ts.map((ms) => new Date(ms).getUTCHours() + new Date(ms).getUTCMinutes() / 60);
  const noise = seeded(0.5);
  const wave = (base: number, bySun: number, spread: number) =>
    hours.map((h) => round(base + bySun * sun(h) + noise() * spread));
  const system = (label: string, group: Group, base: number, bySun: number) =>
    entry(label, "MW", group, wave(base, bySun, Math.abs(base) * 0.05 + 10));
  return {
    ts: ts.map(utc),
    series: {
      "henex.day_ahead_price": entry(
        "Day-ahead price",
        "EUR/MWh",
        "price",
        wave(140, -130, 15).map((v, i) => ((ts[i] ?? 0) < published ? v : null)),
      ),
      ...volumes(hours, 0.25),
      "admie.load_forecast": system("Load forecast", "load", 5500, 900),
      "admie.res_forecast": system("RES forecast", "forecast", 1500, 4500),
      "admie.load_forecast_isp": system("ISP load forecast", "forecast", 5450, 900),
      "admie.res_forecast_isp": system("ISP RES forecast", "forecast", 1550, 4400),
      "admie.mandatory_hydro": system("Mandatory hydro", "system", 200, 0),
      "admie.commissioning": system("Units in commissioning", "system", 300, 0),
      "admie.reserve_up": system("Upward reserve", "system", 2000, 0),
      "admie.reserve_down": system("Downward reserve", "system", 400, 0),
      ...availability(ts.length),
      ...Object.fromEntries(
        CITIES.flatMap((city) =>
          WEATHER.map(([variable, label, unit, base, bySun]) => [
            `openmeteo.ecmwf_ifs.${city}.${variable}`,
            entry(`${label}, ${city}`, unit, "weather", wave(base, bySun, 1).map((v) => Math.max(0, v))),
          ]),
        ),
      ),
    },
  };
}

/** One row per day of 2026 up to 27 October, with cheap middays in spring. */
function marketDaily() {
  const days = Array.from({ length: 300 }, (_, i) =>
    new Date(Date.UTC(2026, 0, 1 + i)).toISOString().slice(0, 10),
  );
  const noise = seeded(0.75);
  const byHour = days.map((day) => {
    const spring = ["04", "05"].includes(day.slice(5, 7));
    const level = noise() * 8;
    return Array.from({ length: 24 }, (_, hour) =>
      round((spring ? 70 : 120) - (spring ? 90 : 60) * sun(hour) + level),
    );
  });
  const of = (pick: (day: number[]) => number) => byHour.map((day) => round(pick(day)));
  return {
    days,
    price: {
      open: of((d) => d[0] ?? 0),
      high: of((d) => Math.max(...d)),
      low: of((d) => Math.min(...d)),
      close: of((d) => d[23] ?? 0),
      mean: of((d) => d.reduce((a, b) => a + b) / d.length),
      non_positive: byHour.map((d) => d.filter((v) => v <= 0).length * 4),
    },
    series: volumes(days.map((_, i) => 6 + (i % 12)), 0.125),
    price_by_hour: byHour,
  };
}

const PRETRAINED = ["chronos", "tabpfn", "tabpfn_full", "average", "average_full"];
/** The variants with all inputs start later. */
const yearsOf = (model: string): number[] => (model.endsWith("_full") ? [2026] : [2025, 2026]);
const STARTS: Record<number, string> = { 2025: "2025-10-29T23:00:00Z", 2026: "2026-06-28T22:00:00Z" };

/** Two days of a model's forecast in a year, around the same invented price. */
function modelFile(model: string, miss: number, year: number) {
  const start = STARTS[year] ?? "";
  const base = Array.from(
    { length: 192 },
    (_, i) => 140 - 130 * sun(new Date(Date.parse(start) + i * QUARTER_MS).getUTCHours()),
  );
  const noise = seeded(miss / 100 + year / 10_000);
  const p50 = base.map((v) => round(v + noise() * miss));
  return {
    model,
    year,
    run: { name: "invented", data_cutoff: "2026-10-01T00:00:00Z" },
    start,
    step_minutes: 15,
    p10: p50.map((v) => round(v - 20)),
    p50,
    p90: p50.map((v) => round(v + 20)),
    actual: base.map(round),
  };
}

function modelsIndex(models: string[]) {
  return {
    models: Object.fromEntries(
      models.map((model) => {
        const years = yearsOf(model);
        return [
          model,
          {
            first_day: years[0] === 2025 ? "2025-10-30" : "2026-06-29",
            last_day: "2026-06-30",
            years,
            missing_days: [],
            unseen_from: PRETRAINED.includes(model) ? "2025-11-01" : null,
          },
        ];
      }),
    ),
  };
}

/** Invented plants over the hundred days up to 28 October 2026, with a stop and days without data. */
function plants() {
  const days = Array.from({ length: 100 }, (_, i) => new Date(Date.UTC(2026, 6, 21 + i)).toISOString().slice(0, 10));
  const plant = (label: string, fuel: "lignite" | "gas" | "hydro", max: number, seed: number) => {
    const noise = seeded(seed);
    const values = days.map((_, i) => {
      if (i >= 40 && i < 45) return seed > 0.5 ? null : 0;
      return Math.min(max, Math.max(0, Math.round(max * (0.85 + noise() * 0.2))));
    });
    return { label, fuel, max, values };
  };
  return {
    days,
    plants: {
      lignite_one: plant("INVENTED_LIGNITE1", "lignite", 300, 0.2),
      gas_one: plant("INVENTED_GAS1", "gas", 420, 0.4),
      gas_two: plant("INVENTED_GAS2", "gas", 800, 0.6),
      hydro_one: plant("INVENTED_HYDRO1", "hydro", 210, 0.8),
    },
  };
}

function modelErrors(rows: { model: string; mae: number; coverage: number }[]) {
  const months = ["2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06"];
  const each = (length: number, base: number, swing: number) =>
    Array.from({ length }, (_, i) => round(base + swing * Math.sin(i)));
  return {
    window: { start: "2026-01-01", end: "2026-07-01", days: 181 },
    hours: Array.from({ length: 24 }, (_, i) => i),
    months,
    regimes: ["negative or zero", "ordinary", "spike"],
    models: Object.fromEntries(
      rows.map(({ model, mae, coverage }) => [
        model,
        {
          mae_by_hour: each(24, mae, 4),
          coverage_by_hour: each(24, coverage, 5),
          mae_by_month: each(months.length, mae, 2),
          mae_by_regime: [round(mae * 0.6), mae, round(mae * 2.5)],
        },
      ]),
    ),
  };
}

export const serialize = (document: unknown): string => `${JSON.stringify(document)}\n`;

if (import.meta.main) {
  for (const [name, document] of Object.entries(fixtures())) {
    writeFileSync(join(import.meta.dirname, "..", "fixtures", name), serialize(document));
  }
}
