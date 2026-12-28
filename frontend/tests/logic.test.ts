import { describe, expect, it } from "vitest";

import { fixtures } from "../scripts/make-fixtures.ts";
import type { Day, Forecasts, Leaderboard, Score, Scores, Status, Values } from "../src/data.ts";
import { cents, price } from "../src/format.ts";
import {
  accuracy,
  across,
  athensLabel,
  bins,
  byDayHour,
  candles,
  closerThanSimpleRule,
  clampDates,
  combine,
  inPeriod,
  positions,
  dailyMiss,
  delivery,
  extremeWindows,
  fit,
  hourMeans,
  hourProfile,
  isStale,
  latest,
  modelName,
  oldestFirst,
  recentScores,
  SAME_PRICE,
  signed,
  staleLine,
  times,
  total,
  withGaps,
} from "../src/logic.ts";
import {
  athensStamp,
  athensTime,
  clock,
  dayName,
  dayTicks,
  QUARTER_MS,
  relativeDay,
  startOf,
  timeTick,
  timeTicks,
} from "../src/time.ts";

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
    expect(times(fixtureDay("2026-03-29")).map((ms) => athensTime(ms))).not.toContain("03:00");
  });

  it("show the offset only for the hour that the clock shows twice", () => {
    const all = times(fixtureDay("2026-10-25"));
    const threes = all.filter((ms) => athensTime(ms) === "03:00");
    expect(threes.map((ms) => clock(all, ms))).toEqual(["03:00 GMT+3", "03:00 GMT+2"]);
    expect(clock(all, all[0] ?? 0)).toBe("01:00");
    expect(athensStamp(threes[0] ?? 0)).toContain("GMT+3");
    expect(athensStamp(all[0] ?? 0)).not.toContain("GMT");
  });

  it("do not shift a calendar day", () => {
    expect(dayName("2026-10-27")).toBe("Tuesday 27 October");
  });

  it.each(["2026-03-29", "2026-10-25"])("give one axis label per hour on %s", (day) => {
    const all = times(fixtureDay(day));
    for (const room of [4, 30]) {
      const labels = timeTicks(all[0] ?? 0, all.at(-1) ?? 0, room).map((ms) => timeTick(ms));
      expect(labels.length).toBeLessThanOrEqual(room);
      expect(new Set(labels).size).toBe(labels.length);
    }
  });
});

describe("periods", () => {
  it("start weeks on Monday", () => {
    expect(startOf("2026-10-25", "week")).toBe("2026-10-19");
    expect(startOf("2026-10-25", "quarter")).toBe("2026-10-01");
  });

  it("label days with what fits", () => {
    const days = Array.from({ length: 90 }, (_, i) =>
      new Date(Date.UTC(2026, 0, 1 + i)).toISOString().slice(0, 10),
    );
    expect(dayTicks(days, 0, 89, 4).map((i) => days[i])).toEqual([
      "2026-01-01",
      "2026-02-01",
      "2026-03-01",
    ]);
  });

  it("bin days into months and summarise their prices", () => {
    const over = bins(["2026-01-30", "2026-01-31", "2026-02-01"], "month");
    expect(over).toEqual([
      { start: "2026-01-01", from: 0, to: 2 },
      { start: "2026-02-01", from: 2, to: 3 },
    ]);
    const price = {
      open: [1, 2, null],
      high: [9, 8, null],
      low: [-1, 0, null],
      close: [3, 4, null],
      mean: [2, 4, null],
      non_positive: [1, 1, null],
    };
    expect(candles(price, over)).toEqual([{ open: 1, close: 4, low: -1, high: 9, mean: 3 }, null]);
    const hours: Values[] = [[1], [3], [null]];
    expect(hourMeans(hours, over).map((day) => day[0])).toEqual([2, null]);
  });
});

describe("delivery days", () => {
  it("are Brussels days, an hour behind Athens", () => {
    expect(delivery(Date.parse("2026-10-26T23:00:00Z"))).toEqual({ day: "2026-10-27", hour: 0 });
    expect(delivery(Date.parse("2026-10-26T22:45:00Z"))).toEqual({ day: "2026-10-26", hour: 23 });
    expect(athensLabel(23)).toBe("00:00");
  });

  it.each([
    ["2026-03-29", 23],
    ["2026-10-25", 24],
  ])("give a heatmap column of %s with %i hours of values", (name, filled) => {
    const day = fixtureDay(name);
    const { days, cells } = byDayHour(times(day), day.points.map((p) => p.p50));
    expect(days).toEqual([name]);
    expect(cells[0]?.filter((v) => v !== null)).toHaveLength(filled);
  });

  it("average the same Athens hour of several days", () => {
    const at = ["2026-10-26T23:00:00Z", "2026-10-27T23:00:00Z"].map((ts) => Date.parse(ts));
    expect(hourProfile(at, [10, 30])[1]).toBe(20);
  });

  it("average the miss of each day", () => {
    const at = ["2026-10-26T23:00:00Z", "2026-10-26T23:15:00Z"].map((ts) => Date.parse(ts));
    expect(dailyMiss(at, [10, 30], [20, 25])).toEqual(new Map([["2026-10-27", 7.5]]));
    expect(dailyMiss(at, [10, null], [null, 25]).size).toBe(0);
  });
});

describe("columns", () => {
  it("keep a value unknown where it is", () => {
    expect(combine([5, null], [2, 2], (a, b) => a - b)).toEqual([3, null]);
    expect(
      across([
        [1, null],
        [3, null],
      ]),
    ).toEqual([2, null]);
    expect(
      total([
        [1, null],
        [3, null],
      ]),
    ).toEqual([4, null]);
  });

  it("split into what is above and below zero", () => {
    expect(signed([-2, 3, null])).toEqual({ above: [0, 3, null], below: [-2, 0, null] });
  });

  it("leave an empty position where times are missing", () => {
    expect(withGaps([0, QUARTER_MS, 5 * QUARTER_MS])).toEqual({
      at: [0, QUARTER_MS, 2 * QUARTER_MS, 5 * QUARTER_MS],
      index: [0, 1, undefined, 2],
    });
  });
});

describe("the trend", () => {
  it("fits a line through the known pairs", () => {
    const line = fit([1, 2, 3, null], [3, 5, 7, 100]);
    expect(line?.slope).toBeCloseTo(2);
    expect(line?.intercept).toBeCloseTo(1);
    expect(line?.r).toBeCloseTo(1);
    expect(line?.n).toBe(3);
  });

  it("is absent for a constant or for too few pairs", () => {
    expect(fit([1, 1, 1], [1, 2, 3])).toBeUndefined();
    expect(fit([1, 2], [1, 2])).toBeUndefined();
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

describe("numbers", () => {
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

describe("the models", () => {
  it("have readable names and keep an unknown one", () => {
    expect(modelName("lear")).toBe("LEAR (benchmark)");
    expect(modelName("something_new")).toBe("something_new");
  });

  it("compare with the simple rule only where they can", () => {
    const row = (model: string) => rows.find((r) => r.model === model) as (typeof rows)[number];
    expect(closerThanSimpleRule(rows, row("average_full"))).toBe(43);
    expect(closerThanSimpleRule(rows, row("yesterday"))).toBeUndefined();
    expect(closerThanSimpleRule([row("lear")], row("lear"))).toBeUndefined();
  });
});

describe("ordering and accuracy", () => {
  it("puts the oldest day first", () => {
    expect(oldestFirst([...forecasts.days].reverse())[0]?.day).toBe("2026-10-21");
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

describe("the latest days", () => {
  const start = Date.parse("2026-10-20T22:00:00Z");
  const day = (name: string, offset: number, live: boolean): Day => ({
    day: name,
    issued_at: "2026-10-19T07:00:00Z",
    made_at: "2026-10-19T07:02:00Z",
    live,
    fallback: false,
    points: Array.from({ length: 4 }, (_, i) => ({
      ts: new Date(start + (offset + i) * QUARTER_MS).toISOString(),
      p10: 1,
      p50: 2,
      p90: 3,
    })),
  });
  const days = [day("2026-10-22", 4, true), day("2026-10-21", 0, false)];
  const price = {
    at: Array.from({ length: 6 }, (_, i) => start + i * QUARTER_MS),
    values: [10, 11, 12, 13, 14, null],
  };

  it("never have the forecast of a day that was not forecast in advance beside a price", () => {
    const line = latest(days, price);
    expect(line.days.map((d) => d.priceOnly)).toEqual([true, false]);
    for (const values of [line.p10, line.p50, line.p90]) {
      expect(values.slice(0, 4)).toEqual([null, null, null, null]);
    }
    expect(line.p50.slice(4)).toEqual([2, 2, 2, 2]);
    expect(line.hidden).toEqual([true, true, true, true, false, false, false, false]);
    expect(line.actual).toEqual([10, 11, 12, 13, 14, null, null, null]);
  });

  it("have every forecast where there is no price", () => {
    const line = latest(days);
    expect(line.p50).toEqual(Array(8).fill(2));
    expect(line.hidden).not.toContain(true);
    expect(line.days.map((d) => [d.from, d.to, d.priceOnly])).toEqual([
      [0, 3, false],
      [4, 7, false],
    ]);
  });
});

describe("the date fields", () => {
  const bounds: [string, string] = ["2026-01-01", "2026-03-31"];
  const before: [string, string] = ["2026-02-01", "2026-02-07"];

  it.each([
    ["a valid range", ["2026-02-02", "2026-02-03"], 0, ["2026-02-02", "2026-02-03"]],
    ["days outside the data", ["2025-01-01", "2027-01-01"], 0, ["2026-01-01", "2026-03-31"]],
    ["an empty field", ["", "2026-02-03"], 0, ["2026-02-01", "2026-02-03"]],
    ["From set after To", ["2026-03-01", "2026-02-07"], 0, ["2026-03-01", "2026-03-01"]],
    ["To set before From", ["2026-02-01", "2026-01-15"], 1, ["2026-01-15", "2026-01-15"]],
  ] as const)("correct %s", (_, asked, edited, expected) => {
    expect(clampDates([...asked], edited, before, bounds)).toEqual(expected);
  });

  const days = {
    starts: ["2026-01-01", "2026-01-01", "2026-01-02", "2026-01-09"],
    ends: ["2026-01-01", "2026-01-01", "2026-01-02", "2026-01-09"],
  };

  it("find the positions of a range, and the nearest day where it has none", () => {
    expect(positions(days, ["2026-01-01", "2026-01-02"])).toEqual([0, 2]);
    expect(positions(days, ["2026-01-03", "2026-01-04"])).toEqual([2, 2]);
    expect(positions(days, ["2026-01-07", "2026-01-08"])).toEqual([3, 3]);
  });

  const periods: [string, string][] = [
    ["2026-01-01", "2026-06-30"],
    ["2026-10-31", "2026-12-29"],
  ];

  it("choose the period of the date that was set", () => {
    expect(inPeriod(["2026-03-15", "2026-12-29"], 0, periods)).toEqual({
      period: 0,
      dates: ["2026-03-15", "2026-06-30"],
    });
    expect(inPeriod(["2026-03-15", "2026-11-02"], 1, periods)).toEqual({
      period: 1,
      dates: ["2026-10-31", "2026-11-02"],
    });
  });

  it("go to the nearest day with data, and say which date has none", () => {
    expect(inPeriod(["2026-07-05", "2026-07-05"], 1, periods)).toEqual({
      period: 0,
      dates: ["2026-06-30", "2026-06-30"],
      missed: "2026-07-05",
    });
    expect(inPeriod(["2026-10-20", "2026-10-20"], 0, periods).dates).toEqual(["2026-10-31", "2026-10-31"]);
  });
});
