import { describe, expect, it } from "vitest";

import { fixtures } from "../scripts/make-fixtures.ts";
import type { Day, Forecasts, Leaderboard, Score, Scores, Status } from "../src/data.ts";
import {
  accuracy,
  athensTime,
  cents,
  clock,
  closerThanSimpleRule,
  dayName,
  extremeWindows,
  hourTicks,
  isStale,
  latestFirst,
  modelName,
  price,
  QUARTER_MS,
  recentScores,
  relativeDay,
  SAME_PRICE,
  shownRows,
  staleLine,
  times,
} from "../src/logic.ts";

const forecasts = fixtures()["forecasts.json"] as Forecasts;
const clockChanges = fixtures()["forecasts-clock-changes.json"] as Forecasts;
const rows = (fixtures()["leaderboard.json"] as Leaderboard).rows;
const status = fixtures()["status.json"] as Status;
const scores = (fixtures()["scores.json"] as Scores).scores;
const allDays = [...clockChanges.days, ...forecasts.days];
const fixtureDay = (name: string): Day => allDays.find((d) => d.day === name) as Day;

describe("Athens times", () => {
  it.each(["2026-03-29", "2026-10-25", "2026-10-27"])("start the market day %s at 01:00", (day) => {
    expect(athensTime(times(fixtureDay(day))[0] ?? 0)).toBe("01:00");
  });

  it("skip 03:00 in spring", () => {
    expect(times(fixtureDay("2026-03-29")).map(athensTime)).not.toContain("03:00");
  });

  it("show the offset only for the hour that the clock shows twice", () => {
    const all = times(fixtureDay("2026-10-25"));
    const threes = all.filter((ms) => athensTime(ms) === "03:00");
    expect(threes.map((ms) => clock(all, ms))).toEqual(["03:00 GMT+3", "03:00 GMT+2"]);
    expect(clock(all, all[0] ?? 0)).toBe("01:00");
  });

  it("do not shift a calendar day", () => {
    expect(dayName("2026-10-27")).toBe("Tuesday 27 October");
  });

  it.each(["2026-03-29", "2026-10-25"])("give one axis label per hour on %s", (day) => {
    for (const every of [4, 6]) {
      const labels = hourTicks(times(fixtureDay(day)), every).map(athensTime);
      expect(new Set(labels).size).toBe(labels.length);
    }
  });
});

describe("the fixture forecasts", () => {
  it.each(allDays)("use data up to 10:00 Athens on the day before $day", (day) => {
    const before = new Date(Date.parse(`${day.day}T00:00:00Z`) - 86_400_000);
    expect(day.issued_at.slice(0, 10)).toBe(before.toISOString().slice(0, 10));
    expect(athensTime(day.issued_at)).toBe("10:00");
    expect(Date.parse(day.made_at)).toBeGreaterThanOrEqual(Date.parse(day.issued_at));
  });
});

describe("relative days", () => {
  const morning = Date.parse("2026-10-27T09:00:00Z");

  it.each([
    ["2026-10-26", "Yesterday"],
    ["2026-10-27", "Today"],
    ["2026-10-28", "Tomorrow"],
    ["2026-10-29", undefined],
  ])("call %s %s", (day, word) => {
    expect(relativeDay(day, morning)).toBe(word);
  });

  it("say nothing while Athens and Brussels are on different dates", () => {
    expect(relativeDay("2026-10-28", Date.parse("2026-10-27T22:30:00Z"))).toBeUndefined();
  });
});

describe("prices", () => {
  it("turn EUR/MWh into cents per kWh", () => {
    expect(cents(100)).toBe("10.0");
  });

  it("use a real minus sign and never minus zero", () => {
    expect(price(-12.34)).toBe("\u221212.3");
    expect(cents(-0.1)).toBe("0.0");
  });
});

describe("the cheap and the expensive hours", () => {
  const span = (day: Day, side: "low" | "high") => {
    const all = times(day);
    const { start, count } = extremeWindows(day)[side];
    const end = (all[start + count - 1] ?? 0) + QUARTER_MS;
    return `${clock(all, all[start] ?? 0)} to ${clock(all, end)}`;
  };

  const of = (p50: number[]): Day => ({
    day: "2026-01-01",
    issued_at: "",
    made_at: "",
    live: true,
    fallback: false,
    points: p50.map((value) => ({ ts: "", p10: value, p50: value, p90: value })),
  });

  it.each(allDays)("name stretches that hold the lowest and highest price on $day", (day) => {
    const p50 = day.points.map((p) => p.p50);
    const hours = p50.slice(3).map((_, i) => p50.slice(i, i + 4).reduce((a, b) => a + b) / 4);
    const { low, high, flat } = extremeWindows(day);
    expect(flat).toBe(false);
    for (const [window, best, extreme] of [
      [low, Math.min(...hours), Math.min(...p50)],
      [high, Math.max(...hours), Math.max(...p50)],
    ] as const) {
      const named = p50.slice(window.start, window.start + window.count);
      expect(named).toContain(extreme);
      expect(window.mean).toBeCloseTo(named.reduce((a, b) => a + b) / named.length);
      for (const hour of hours.slice(window.start, window.start + window.count - 3)) {
        expect(Math.abs(hour - best)).toBeLessThanOrEqual(SAME_PRICE);
      }
    }
  });

  it.each([
    ["2026-10-27", "10:45 to 16:15", "19:30 to 21:00"],
    ["2026-10-24", "10:45 to 16:15", "00:00 to 01:00"],
    ["2026-03-29", "11:45 to 17:00", "20:30 to 22:00"],
    ["2026-10-25", "09:45 to 15:00", "18:30 to 20:15"],
  ])("are on %s: cheapest %s, most expensive %s", (name, low, high) => {
    const day = name === "2026-10-25" ? clockChanges.days[1] : fixtureDay(name);
    expect(span(day as Day, "low")).toBe(low);
    expect(span(day as Day, "high")).toBe(high);
  });

  it("stay short on a V-shaped day of 3.2 c/kWh an hour", () => {
    const { low } = extremeWindows(of(Array.from({ length: 96 }, (_, i) => 8 * Math.abs(i - 48))));
    expect(low.count).toBeGreaterThanOrEqual(4);
    expect(low.count).toBeLessThanOrEqual(8);
  });

  it("call a day without a difference flat", () => {
    expect(extremeWindows(of(Array.from({ length: 96 }, () => 100))).flat).toBe(true);
  });

  it("take the longest of the cheap stretches", () => {
    const day = of([0, 0, 0, 0, 90, 90, 0, 0, 0, 0, 0, 0, 90, 90, 90, 90]);
    expect(extremeWindows(day).low).toEqual({ start: 6, count: 6, mean: 0 });
  });

  it("take the first of equally long stretches", () => {
    const day = of([90, 0, 0, 0, 0, 90, 90, 0, 0, 0, 0, 90, 90, 90, 90]);
    expect(extremeWindows(day).low).toEqual({ start: 1, count: 4, mean: 0 });
  });

  it("prefer the stretch that holds the lowest quarter-hour to a longer one", () => {
    const day = of([4, -4, 4, 4, 90, 90, 3, 3, 3, 3, 3, 3, 90, 90, 90, 90]);
    expect(extremeWindows(day).low).toEqual({ start: 0, count: 4, mean: 2 });
  });
});

describe("the leaderboard", () => {
  it("shows the best five, LEAR and the simple rule", () => {
    expect(shownRows(rows, "average_full").map((r) => r.model)).toEqual([
      "average_full",
      "tabpfn_full",
      "average",
      "chronos",
      "tabpfn",
      "lear",
      "epf_naive",
    ]);
  });

  it("always shows the model in use", () => {
    expect(shownRows(rows, "ridge_full").map((r) => r.model)).toContain("ridge_full");
  });

  it("gives readable names and keeps an unknown one", () => {
    expect(modelName("lear")).toBe("LEAR (benchmark)");
    expect(modelName("something_new")).toBe("something_new");
  });

  it("compares with the simple rule only where it can", () => {
    const row = (model: string) => rows.find((r) => r.model === model) as (typeof rows)[number];
    expect(closerThanSimpleRule(rows, row("average_full"))).toBe(43);
    expect(closerThanSimpleRule(rows, row("yesterday"))).toBeUndefined();
    expect(closerThanSimpleRule([row("lear")], row("lear"))).toBeUndefined();
  });
});

describe("ordering and accuracy", () => {
  it("puts the latest day first", () => {
    expect(latestFirst(forecasts.days)[0]?.day).toBe("2026-10-28");
  });

  it("keeps the scores of the 14 latest days", () => {
    const many = Array.from({ length: 20 }, (_, i) => ({
      day: `2026-01-${String(i + 1).padStart(2, "0")}`,
      model: "m",
    })) as Score[];
    const recent = recentScores(many);
    expect(recent).toHaveLength(14);
    expect(recent[0]?.day).toBe("2026-01-20");
    expect(recent.at(-1)?.day).toBe("2026-01-07");
  });

  it("averages the record of the model that made the forecast only", () => {
    const rows = [
      { day: "2026-01-01", model: "a", mae: 10, coverage: 70 },
      { day: "2026-01-02", model: "a", mae: 20, coverage: 90 },
      { day: "2026-01-02", model: "b", mae: 99, coverage: 0 },
    ] as Score[];
    expect(accuracy(rows, "a")).toMatchObject({ model: "a", mae: 15, coverage: 80 });
    expect(accuracy(rows, "gone")?.model).toBe("a");
    expect(accuracy([], "a")).toBeUndefined();
  });

  it("has two weeks of fixture scores", () => {
    expect(accuracy(scores)?.days).toHaveLength(14);
  });
});

describe("the stale line", () => {
  const now = Date.parse(status.generated_at);

  it("is absent while the data is fresh", () => {
    expect(staleLine(status, now)).toBeUndefined();
  });

  it("names the sources and the forecast that are late", () => {
    expect(staleLine(status, now + 48 * 3_600_000)).toContain(
      "HEnEx, ADMIE, Open-Meteo, the forecast",
    );
  });

  it("treats a missing time as stale", () => {
    expect(isStale(null, now)).toBe(true);
  });
});
