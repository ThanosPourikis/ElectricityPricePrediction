import { describe, expect, it } from "vitest";

import { fixtures } from "../scripts/make-fixtures.ts";
import type { Forecasts, Score, Status } from "../src/data.ts";
import {
  athensTime,
  athensZonedTime,
  dayName,
  hourTicks,
  isStale,
  latestFirst,
  niceTicks,
  notices,
  recentScores,
} from "../src/logic.ts";

const forecasts = fixtures()["forecasts.json"] as Forecasts;
const status = fixtures()["status.json"] as Status;
const times = (day: string): number[] =>
  forecasts.days.find((d) => d.day === day)?.points.map((p) => Date.parse(p.ts)) ?? [];

describe("Athens times", () => {
  it.each(["2026-03-29", "2026-10-25", "2026-10-27"])("start the market day %s at 01:00", (day) => {
    expect(athensTime(times(day)[0] ?? 0)).toBe("01:00");
  });

  it("skip 03:00 in spring", () => {
    expect(times("2026-03-29").map(athensTime)).not.toContain("03:00");
  });

  it("tell the two 03:00 of autumn apart", () => {
    const threes = times("2026-10-25").filter((ms) => athensTime(ms) === "03:00");
    expect(threes.map(athensZonedTime)).toEqual(["03:00 GMT+3", "03:00 GMT+2"]);
  });

  it("do not shift a calendar day", () => {
    expect(dayName("2026-10-27")).toBe("Tuesday, 27 October 2026");
  });

  it.each(["2026-03-29", "2026-10-25"])("give one axis label per hour on %s", (day) => {
    for (const every of [4, 6]) {
      const labels = hourTicks(times(day), every).map(athensTime);
      expect(new Set(labels).size).toBe(labels.length);
    }
  });
});

describe("ordering", () => {
  it("puts the latest day first", () => {
    expect(latestFirst(forecasts.days)[0]?.day).toBe("2026-10-28");
  });

  it("keeps the scores of the 14 latest days", () => {
    const scores = Array.from({ length: 20 }, (_, i) => ({
      day: `2026-01-${String(i + 1).padStart(2, "0")}`,
      model: "m",
    })) as Score[];
    const recent = recentScores(scores);
    expect(recent).toHaveLength(14);
    expect(recent[0]?.day).toBe("2026-01-20");
    expect(recent.at(-1)?.day).toBe("2026-01-07");
  });
});

describe("notices", () => {
  const now = Date.parse(status.generated_at);

  it("name only the fallback days when the data is fresh", () => {
    expect(notices(status, now)).toEqual([expect.stringContaining("26 October 2026")]);
  });

  it("are empty when nothing is wrong", () => {
    expect(notices({ ...status, fallback_days: [] }, now)).toEqual([]);
  });

  it("say when the sources and the forecast are stale", () => {
    const [sources, forecast] = notices(status, now + 48 * 3_600_000);
    expect(sources).toContain("HEnEx, ADMIE, Open-Meteo");
    expect(forecast).toContain("forecast may be out of date");
  });

  it("treat a missing time as stale", () => {
    expect(isStale(null, now)).toBe(true);
  });
});

describe("niceTicks", () => {
  it("covers the range, negative values included", () => {
    expect(niceTicks(-33, 187)).toEqual([-50, 0, 50, 100, 150, 200]);
  });

  it("gives at least two ticks for a flat series", () => {
    expect(niceTicks(5, 5).length).toBeGreaterThan(1);
  });
});
