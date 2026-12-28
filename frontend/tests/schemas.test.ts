import { readFileSync } from "node:fs";
import { join } from "node:path";

import { Ajv2020 } from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import { describe, expect, it } from "vitest";

import { fixtures, serialize } from "../scripts/make-fixtures.ts";
import { check, type LiveForecasts } from "../src/data.ts";

const root = join(import.meta.dirname, "..");
const names = [
  "live",
  "live-index",
  "scores",
  "leaderboard",
  "status",
  "market-recent",
  "market-months",
  "market-daily",
  "model-errors",
  "model",
  "models-index",
  "plants",
] as const;
const read = (path: string): string => readFileSync(join(root, path), "utf8");
// Where the fixture of a schema has another name: the files of the models and the months share one.
const FIXTURES: Record<string, string> = { model: "model-average_full-2026", live: "live-average_full-2026", "market-recent": "market-2026-10" };
const fixture = (name: string): object => JSON.parse(read(`fixtures/${FIXTURES[name] ?? name}.json`)) as object;

// Strict mode also checks the schema files themselves, which the Python export will use too.
const ajv = new Ajv2020({ strict: true, allowUnionTypes: true });
addFormats(ajv);

describe.each(names)("%s.json", (name) => {
  const validate = ajv.compile(JSON.parse(read(`../schemas/${name}.schema.json`)) as object);

  it("has a fixture that matches the schema", () => {
    expect(validate(fixture(name)), JSON.stringify(validate.errors)).toBe(true);
    expect(check(name, fixture(name)).ok).toBe(true);
  });

  it.each([
    ["an unknown key", { extra: 1 }],
    ["another schema version", { schema_version: 2 }],
    ["a time that is not UTC", { generated_at: "2026-10-27T10:05:00+02:00" }],
  ])("is rejected with %s", (_, change) => {
    const document = { ...fixture(name), ...change };
    expect(validate(document)).toBe(false);
    expect(check(name, document).ok).toBe(false);
  });
});

describe("the fixtures", () => {
  const live = fixture("live") as LiveForecasts;

  it("are what the script generates", () => {
    for (const [name, document] of Object.entries(fixtures())) {
      expect(read(`fixtures/${name}`)).toBe(serialize(document));
    }
  });

  const spring = JSON.parse(read("fixtures/live-spring.json")) as LiveForecasts;

  it("have a clock-change fixture that matches the schema", () => {
    expect(check("live", spring).ok).toBe(true);
    expect(spring.p50).toHaveLength(92);
  });

  it("cover fallback days, days made later, unpublished days and negative prices", () => {
    expect(live.days.some((d) => d.fallback)).toBe(true);
    expect(live.days.some((d) => !d.live)).toBe(true);
    expect(live.actual?.slice(-96).every((v) => v === null)).toBe(true);
    expect(spring.p50.some((v) => (v ?? 0) < 0)).toBe(true);
  });

  it.each(["issued_at", "made_at", "live"])("are rejected without %s on a day", (key) => {
    const days = live.days.map((d) => ({ ...d, [key]: undefined }));
    const document = JSON.parse(JSON.stringify({ ...live, days })) as object;
    expect(check("live", document).ok).toBe(false);
  });
});
