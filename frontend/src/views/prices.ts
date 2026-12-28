// Prices since November 2020: daily candles, a heatmap of hours, the average day and the days
// with a price at or below zero.
import { greatestIndex, leastIndex, range } from "d3-array";

import { categoryAxis, color, dayAxis, panel, type Panel, type Spec } from "../charts/panel.ts";
import { load, type MarketDaily, type Values } from "../data.ts";
import { choices, h, press, select } from "../dom.ts";
import { number, price } from "../format.ts";
import {
  average,
  bins,
  candles,
  hourMeans,
  times,
  oldestFirst,
  type Bin,
  type Period,
} from "../logic.ts";
import { athensHour, dayLong, dayShort, monthName } from "../time.ts";
import { linkedDates } from "./dates.ts";
import { heatmapSpec, HOURS, levelKey, type Level } from "./heatmap.ts";
import { flag, intro, narrow, notShown, pair } from "./parts.ts";

const GROUP = "prices";

/** The ranges of the buttons, in days. */
const SPANS = [
  { value: 31, label: "1 month" },
  { value: 92, label: "3 months" },
  { value: 366, label: "1 year" },
  { value: 1e6, label: "All" },
];

/** Upper bounds of the price levels; the first holds every price at or below zero. */
const BOUNDS = [0, 40, 80, 120, 160, 220, 320] as const;
const LEVELS: Level[] = [...BOUNDS, undefined].map((upTo, i) => {
  const below = BOUNDS[i - 1];
  const name = below === undefined ? "0 or below" : upTo === undefined ? `above ${below}` : `up to ${upTo}`;
  return { ...(upTo === undefined ? {} : { upTo }), name, color: `--h${i}` };
});
const KEY = "Colours of the prices, EUR/MWh";

const HEAT_NOTE =
  "Each column is read upwards: the delivery day starts at 01:00 Athens time and ends at 01:00 the next day. " +
  "Blue is a price at or below zero.";

const priceMap = (
  title: string,
  cells: Values[],
  starts: string[],
  name: (i: number) => string,
  zoom?: [number, number],
): Spec =>
  heatmapSpec({
    title,
    unit: "EUR/MWh",
    note: HEAT_NOTE,
    cells,
    starts,
    name,
    levels: LEVELS,
    value: price,
    group: GROUP,
    ...(zoom ? { zoom } : {}),
  });

const periodName = (bin: Bin, period: Period): string => {
  if (period === "day") return dayLong(bin.start);
  return period === "week" ? `Week from ${dayLong(bin.start)}` : monthName(bin.start);
};

function candleSpec(data: MarketDaily, over: Bin[], period: Period, zoom?: [number, number]): Spec {
  const all = candles(data.price, over);
  const one = { day: "day", week: "week", month: "month" }[period];
  return {
    title: `Price range of each ${one}`,
    unit: "EUR/MWh",
    note:
      `The thin line runs from the lowest to the highest price of the ${one}. The box runs from its first ` +
      "to its last price: filled when the last is higher, hollow when it is lower. The line across is the mean.",
    height: 360,
    slider: true,
    group: GROUP,
    zoom,
    keys: [
      { name: "Price range", color: "--forecast", mark: "candle" },
      { name: "Mean", color: "--ink", mark: "line" },
    ],
    axis: dayAxis(
      over.map((b) => b.start),
      (i) => {
        const [bin, candle] = [over[i], all[i]];
        return {
          title: bin ? periodName(bin, period) : "",
          rows: [
            { name: "Mean", value: price(candle?.mean), color: "--ink" },
            { name: "Highest", value: price(candle?.high) },
            { name: "Lowest", value: price(candle?.low) },
            { name: "First", value: price(candle?.open) },
            { name: "Last", value: price(candle?.close) },
          ],
        };
      },
    ),
    option: (alone) => ({
      series: [
        {
          type: "candlestick",
          name: "Price range",
          data: all.map((c) => (c ? [c.open, c.close, c.low, c.high] : [NaN, NaN, NaN, NaN])),
          barMaxWidth: 18,
          itemStyle: {
            color: color("--forecast"),
            color0: color("--surface"),
            borderColor: color("--forecast"),
            borderColor0: color("--forecast"),
          },
        },
        {
          type: "line",
          name: "Mean",
          symbol: alone ? "circle" : "none",
          symbolSize: 9,
          itemStyle: { color: color("--ink") },
          data: all.map((c) => c?.mean ?? null),
          lineStyle: { color: color("--ink"), width: 1.5 },
        },
      ],
    }),
  };
}

const MONTHS = range(12).map((m) => monthName(`2020-${String(m + 1).padStart(2, "0")}-01`).slice(0, 3));

function profileSpec(data: MarketDaily, month: string): Spec {
  const years = [...new Set(data.days.map((day) => day.slice(0, 4)))];
  const lines = years.map((year, i) => {
    const days = data.price_by_hour.filter((_, d) => {
      const day = data.days[d] ?? "";
      return day.startsWith(year) && (month === "" || day.slice(5, 7) === month);
    });
    // The years are ordered, so they share one ramp; the newest one stands out.
    const newest = i === years.length - 1;
    return {
      name: year,
      values: range(24).map((hour) => average(days.map((day) => day[hour] ?? null))),
      color: newest ? "--forecast" : `--y${years.length - 1 - i}`,
      newest,
    };
  });
  const shown = lines.filter((line) => line.values.some((v) => v !== null));
  const latest = shown.at(-1);
  const extreme = (find: typeof leastIndex): string => {
    const hour = find(latest?.values ?? [], (v) => v ?? NaN) ?? 0;
    return `from ${HOURS[hour] ?? ""} (${price(latest?.values[hour])} EUR/MWh)`;
  };
  const when = month && latest ? monthName(`${latest.name}-${month}-01`) : (latest?.name ?? "");
  return {
    title: "The average day of each year",
    unit: "EUR/MWh by hour of the day",
    note: latest
      ? `Each line is the average day of one year. In ${when} it was cheapest ${extreme(leastIndex)} and ` +
        `most expensive ${extreme(greatestIndex)}.`
      : "No prices for this month yet.",
    height: 300,
    keys: shown.map((line) => ({ name: line.name, color: line.color, mark: "line" })),
    axis: categoryAxis(
      HOURS,
      (i) => ({
        title: `${HOURS[i] ?? ""} to ${HOURS[(i + 1) % 24] ?? ""}`,
        rows: shown.map((line) => ({ name: line.name, value: price(line.values[i]), color: line.color })),
      }),
      false,
    ),
    option: () => ({
      series: shown.map((line) => ({
        type: "line",
        name: line.name,
        symbol: "none",
        z: line.newest ? 4 : 2,
        data: line.values,
        lineStyle: { color: color(line.color), width: line.newest ? 3 : 1.75 },
      })),
    }),
  };
}

function zeroSpec(data: MarketDaily): Spec {
  const months = bins(data.days, "month");
  const rows = months.map((bin) => {
    const counts = data.price.non_positive.slice(bin.from, bin.to);
    return {
      days: counts.filter((n) => n !== null && n > 0).length,
      hours: counts.reduce<number>((sum, n) => sum + (n ?? 0), 0) / 4,
    };
  });
  const starts = months.map((m) => m.start);
  const most = greatestIndex(rows, (row) => row.days) ?? 0;
  return {
    title: "Days with a price at or below zero",
    unit: "days in the month",
    note: `The most in one month: ${number(rows[most]?.days)} days, in ${monthName(starts[most] ?? "")}.`,
    height: 300,
    axis: dayAxis(starts, (i) => ({
      title: monthName(starts[i] ?? ""),
      rows: [
        { name: "Days", value: number(rows[i]?.days), color: "--h0" },
        { name: "Hours in total", value: number(rows[i]?.hours, 1) },
      ],
    })),
    option: () => ({
      dataZoom: [],
      series: [
        {
          type: "bar",
          name: "Days",
          data: rows.map((r) => r.days),
          barMaxWidth: 24,
          barCategoryGap: "20%",
          itemStyle: { color: color("--h0"), borderRadius: [2, 2, 0, 0] },
        },
      ],
    }),
  };
}

/** Without market prices: the hours of our own forecasts, which are ours to show. */
async function own(root: HTMLElement): Promise<void> {
  const loaded = await load("forecasts");
  if (!loaded.ok || loaded.data.days.length === 0) return;
  const days = oldestFirst(loaded.data.days);
  const cells = days.map((day) => {
    const at = times(day);
    return range(24).map((k) =>
      average(day.points.map((p, i) => (athensHour(at[i] ?? 0) === (k + 1) % 24 ? p.p50 : null))),
    );
  });
  const starts = days.map((d) => d.day);
  const spec = priceMap("Our forecast by hour and day", cells, starts, (i) => dayLong(starts[i] ?? ""));
  root.append(panel(spec, levelKey(KEY, LEVELS)).element);
}

export async function prices(root: HTMLElement): Promise<void> {
  const loaded = await load("market-daily");
  const text = "The day-ahead market price of mainland Greece since November 2020.";
  if (!loaded.ok) {
    root.replaceChildren(
      intro("Prices", text),
      flag(loaded.absent ? notShown("Market prices are") : loaded.message),
    );
    await own(root);
    return;
  }
  const { data } = loaded;
  if (data.days.length === 0) {
    root.replaceChildren(intro("Prices", text), flag("No prices have been published yet."));
    return;
  }
  let period: Period = "day";
  let span = narrow() ? 31 : 92;

  /** The first and last column of a range of `days`. */
  const columns = (days: number): [number, number] => {
    const over = bins(data.days, period).length;
    const count = Math.min(over, Math.ceil(days / { day: 1, week: 7, month: 30 }[period]));
    return [over - count, over - 1];
  };
  const specs = () => {
    const over = bins(data.days, period);
    // A range is kept in days, so that it survives a change of the period.
    const zoom = columns(span);
    const heat = priceMap(
      "Price by hour",
      hourMeans(data.price_by_hour, over),
      over.map((b) => b.start),
      (i) => (over[i] ? periodName(over[i], period) : ""),
      zoom,
    );
    return { candle: candleSpec(data, over, period, zoom), heat };
  };
  const dates = linkedDates(() => {
    const over = bins(data.days, period);
    // A week or a month can start before the data does.
    return {
      starts: over.map((b) => data.days[b.from] ?? b.start),
      ends: over.map((b) => data.days[b.to - 1] ?? b.start),
    };
  });
  const update = () => {
    const { candle, heat } = specs();
    charts.candle.update(candle);
    charts.heat.update(heat);
  };
  const month = select(
    "Average day of",
    [
      {
        options: [
          { value: "", label: "the whole year" },
          ...MONTHS.map((label, m) => ({ value: String(m + 1).padStart(2, "0"), label })),
        ],
      },
    ],
    "",
    (value) => {
      profile.update(profileSpec(data, value));
    },
  );
  const profile: Panel = panel(profileSpec(data, ""), h("div", { class: "controls" }, month));
  const first = specs();
  const charts = { candle: panel(first.candle), heat: panel(first.heat, levelKey(KEY, LEVELS)) };
  const last = data.days.at(-1) ?? "";
  dates.link(charts.candle);
  const ranges = choices("Range", SPANS, span, (value) => {
    span = value;
    update();
  });
  charts.candle.onRange((from, to) => {
    const shows = (days: number) => columns(days).join() === [from, to].join();
    // Where two buttons give the same columns, the one that was pressed stays.
    press(ranges, SPANS.findIndex((s) => shows(s.value) && (s.value === span || !shows(span))));
  });
  root.replaceChildren(
    intro(
      "Prices",
      `${text} Up to ${dayShort(last)} ${last.slice(0, 4)}.`,
      choices<Period>(
        "One column per",
        [
          { value: "day", label: "Days" },
          { value: "week", label: "Weeks" },
          { value: "month", label: "Months" },
        ],
        period,
        (value) => {
          period = value;
          // Wide enough to show at least a year of weeks and everything by month.
          span = { day: 92, week: 730, month: 1e6 }[value];
          update();
        },
      ),
      ranges,
      dates.element,
    ),
    charts.candle.element,
    charts.heat.element,
    pair(profile, panel(zeroSpec(data))),
  );
}
