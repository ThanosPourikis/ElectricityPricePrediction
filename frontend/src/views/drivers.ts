// What moves the price: one input against the price, quarter-hour by quarter-hour.
import { extent } from "d3-array";

import { color, panel, type Spec } from "../charts/panel.ts";
import { load, type MarketRecent, type Values } from "../data.ts";
import { choices, h, press, select } from "../dom.ts";
import { number, price, unitName } from "../format.ts";
import { across, combine, fit, positions, type Dates } from "../logic.ts";
import { athensHour, athensStamp } from "../time.ts";
import { datePicker, daysOf } from "./dates.ts";
import { CITIES, VARIABLES, weatherId } from "./inputs.ts";
import { flag, intro, notShown } from "./parts.ts";

interface Input {
  id: string;
  name: string;
  unit: string;
  group: string;
  values: Values;
}

/** The first and last position of the quarter-hours shown. */
type Range = [number, number];

const PARTS = [
  { name: "Night, 00 to 06", color: "--p1" },
  { name: "Morning, 06 to 12", color: "--p2" },
  { name: "Afternoon, 12 to 18", color: "--p3" },
  { name: "Evening, 18 to 24", color: "--p4" },
];

/** The inputs that have values, with the two that matter most first. */
function inputsOf(market: MarketRecent): Input[] {
  const of = (id: string) => market.series[id]?.values ?? [];
  const system = (id: string, name: string): Input => ({
    id,
    name,
    unit: "MW",
    group: "Grid operator",
    values: of(id),
  });
  const all: Input[] = [
    {
      ...system("residual", "Load left after renewables"),
      values: combine(of("admie.load_forecast"), of("admie.res_forecast"), (a, b) => a - b),
    },
    system("admie.load_forecast", "Load forecast"),
    system("admie.res_forecast", "Renewables forecast"),
    system("admie.mandatory_hydro", "Mandatory hydro"),
    system("admie.commissioning", "Units in commissioning"),
    system("admie.reserve_up", "Upward reserve"),
    system("admie.reserve_down", "Downward reserve"),
    system("admie.load_forecast_isp", "Load forecast, later (ISP)"),
    system("admie.res_forecast_isp", "Renewables forecast, later (ISP)"),
    ...VARIABLES.map((v): Input => ({
      id: v.id,
      name: `${v.name}, all cities`,
      unit: unitName(v.unit),
      group: "Weather, mean of six cities",
      values: across(CITIES.map((c) => of(weatherId(c.id, v.id)))),
    })),
    ...VARIABLES.flatMap((v) =>
      CITIES.map((c): Input => ({
        id: weatherId(c.id, v.id),
        name: `${v.name}, ${c.name}`,
        unit: unitName(v.unit),
        group: `${v.name} by city`,
        values: of(weatherId(c.id, v.id)),
      })),
    ),
  ];
  return all.filter((input) => input.values.some((v) => v !== null));
}

interface Data {
  at: number[];
  price: Values;
  /** "price", or "our forecast price" where market prices are not shown. */
  what: string;
  inputs: Input[];
}

/** The positions of the last `days` days up to the last price. */
function recent(data: Data, days: number): Range {
  const last = data.price.findLastIndex((v) => v !== null);
  return [Math.max(0, last - days * 96 + 1), last];
}

const within = ([from, to]: Range): number[] => Array.from({ length: to - from + 1 }, (_, i) => from + i);

const STEPS: Partial<Record<string, number>> = { MW: 100, "W/m\u00b2": 100, "%": 10 };

function scatterSpec(data: Data, input: Input, range: Range): Spec {
  const shown = within(range).filter((i) => (input.values[i] ?? null) !== null && (data.price[i] ?? null) !== null);
  const x = shown.map((i) => input.values[i] ?? null);
  const y = shown.map((i) => data.price[i] ?? null);
  const line = fit(x, y);
  const [low = 0, high = 0] = extent(x.filter((v) => v !== null));
  // A step of the input that is large enough to read and small enough to happen.
  const step = STEPS[input.unit] ?? 1;
  const say = line
    ? `Correlation ${number(line.r, 2)} over ${number(line.n)} quarter-hours. The line rises by ${number(line.slope * step, 1)} EUR/MWh for every ${number(step)} ${input.unit}.`
    : "Too little varies here to draw a trend.";
  return {
    title: `${input.name} against the ${data.what}`,
    unit: "EUR/MWh",
    note: `${say} Each dot is one quarter-hour. A correlation near 1 or \u22121 means they move together; near 0, not.`,
    height: 440,
    keys: [
      ...PARTS.map((p) => ({ ...p, mark: "dot" as const })),
      ...(line ? [{ name: "Trend", color: "--ink", mark: "line" as const }] : []),
    ],
    table: () => ({
      caption: `${input.name} against the ${data.what}`,
      header: ["Athens time", `${input.name}, ${input.unit}`, "EUR/MWh"],
      rows: shown
        .slice(-300)
        .map((i) => [athensStamp(data.at[i] ?? 0), number(input.values[i], 1), price(data.price[i])]),
    }),
    option: () => ({
      grid: { bottom: 44 },
      xAxis: {
        type: "value",
        scale: true,
        axisLabel: { formatter: (v: number) => number(v) },
        name: `${input.name}, ${input.unit}`,
        nameLocation: "middle",
        nameGap: 28,
        nameTextStyle: { color: color("--ink-2") },
      },
      yAxis: { scale: true },
      tooltip: {
        trigger: "item",
        formatter: (hovered: unknown) => {
          const [a, b, i] = (hovered as { value: [number, number, number] }).value;
          return h(
            "div",
            { class: "tip" },
            h("p", {}, athensStamp(data.at[i] ?? 0)),
            h(
              "dl",
              {},
              h("div", {}, h("dt", {}, input.name), h("dd", {}, `${number(a, 1)} ${input.unit}`)),
              h("div", {}, h("dt", {}, "EUR/MWh"), h("dd", {}, price(b))),
            ),
          );
        },
      },
      series: [
        ...PARTS.map((part, k) => ({
          type: "scatter" as const,
          name: part.name,
          symbolSize: 5,
          itemStyle: { color: color(part.color), opacity: 0.7 },
          data: shown.flatMap((i) =>
            Math.floor(athensHour(data.at[i] ?? 0) / 6) === k
              ? [[input.values[i] ?? 0, data.price[i] ?? 0, i]]
              : [],
          ),
        })),
        ...(line
          ? [
              {
                type: "line" as const,
                name: "Trend",
                symbol: "none",
                silent: true,
                lineStyle: { color: color("--ink"), width: 2 },
                data: [low, high].map((v) => [v, line.intercept + line.slope * v]),
              },
            ]
          : []),
      ],
    }),
  };
}

/** Which inputs move with the price most, at a glance. */
function ranking(data: Data, range: Range): Spec {
  const shown = within(range);
  const pick = (values: Values) => shown.map((i) => values[i] ?? null);
  const found = data.inputs
    // The single cities repeat their mean.
    .filter((input) => !input.id.startsWith("openmeteo."))
    .flatMap((input) => {
      const line = fit(pick(input.values), pick(data.price));
      return line ? [{ name: input.name, r: line.r }] : [];
    })
    // The strongest at the top of the chart, which is drawn from the bottom.
    .sort((a, b) => Math.abs(a.r) - Math.abs(b.r));
  return {
    title: `How closely each input moves with the ${data.what}`,
    unit: "correlation",
    note: "To the right, the price is high when the input is high. To the left, the price is low when the input is high.",
    height: 30 * found.length + 50,
    keys: [],
    table: () => ({
      caption: "Correlation with the price",
      header: ["Input", "Correlation"],
      rows: [...found].reverse().map((f) => [f.name, number(f.r, 2)]),
    }),
    option: () => ({
      grid: { left: 150, bottom: 26 },
      xAxis: { type: "value", min: -1, max: 1, axisLabel: { formatter: (v: number) => (Number.isInteger(v) ? number(v) : number(v, 1)) } },
      yAxis: {
        type: "category",
        data: found.map((f) => f.name),
        axisLabel: { width: 140, overflow: "break", interval: 0 },
        splitLine: { show: false },
      },
      tooltip: {
        trigger: "item",
        formatter: (hovered: unknown) => {
          const { name, value } = hovered as { name: string; value: number };
          return h(
            "div",
            { class: "tip" },
            h("dl", {}, h("div", {}, h("dt", {}, name), h("dd", {}, number(value, 2)))),
          );
        },
      },
      series: [
        {
          type: "bar",
          barMaxWidth: 16,
          data: found.map((f) => ({
            value: f.r,
            itemStyle: { color: color(f.r < 0 ? "--c2" : "--c1") },
          })),
        },
      ],
    }),
  };
}

/** The price, or without it our own forecasts at the same times. */
async function dataOf(market: MarketRecent): Promise<Data | undefined> {
  const at = market.ts.map((ts) => Date.parse(ts));
  const inputs = inputsOf(market);
  const real = market.series["henex.day_ahead_price"]?.values;
  if (real) return { at, price: real, what: "price", inputs };
  const loaded = await load("forecasts");
  if (!loaded.ok) return undefined;
  const p50 = new Map(loaded.data.days.flatMap((d) => d.points.map((p) => [Date.parse(p.ts), p.p50])));
  const values = at.map((ms) => p50.get(ms) ?? null);
  return values.some((v) => v !== null) ? { at, price: values, what: "forecast price", inputs } : undefined;
}

export async function drivers(root: HTMLElement): Promise<void> {
  const title = "What moves the price";
  const text = "One input of the models against the price at the same time.";
  const loaded = await load("market-recent");
  if (!loaded.ok) {
    root.replaceChildren(intro(title, text), flag(loaded.message));
    return;
  }
  const data = await dataOf(loaded.data);
  const missing = loaded.data.series["henex.day_ahead_price"]
    ? []
    : [flag(`${notShown("Market prices are")}${data ? " The charts use our forecast price instead." : ""}`)];
  let input = data?.inputs[0];
  if (!data || !input) {
    root.replaceChildren(intro(title, text), ...missing);
    return;
  }
  let range = recent(data, 30);
  const scatter = panel(scatterSpec(data, input, range));
  const bars = panel(ranking(data, range));
  const groups = [...new Set(data.inputs.map((i) => i.group))].map((name) => ({
    name,
    options: data.inputs.filter((i) => i.group === name).map((i) => ({ value: i.id, label: i.name })),
  }));
  // The days with a price: the rest has nothing to set against an input.
  const days = daysOf(data.at.slice(0, data.price.findLastIndex((v) => v !== null) + 1));
  const update = () => {
    if (input) scatter.update(scatterSpec(data, input, range));
    bars.update(ranking(data, range));
  };
  const picked = () => {
    picker.show([days.starts[range[0]] ?? "", days.ends[range[1]] ?? ""]);
  };
  const spans = [
    { value: 7, label: "1 week" },
    { value: 30, label: "1 month" },
    { value: 60, label: "All 60 days" },
  ];
  const periods = choices(
    "Period",
    spans,
    30,
    (value) => {
      range = recent(data, value);
      picked();
      update();
    },
  );
  const picker = datePicker((dates: Dates) => {
    range = positions(days, dates);
    // A button is highlighted only while its range is the one shown.
    press(periods, spans.findIndex((s) => recent(data, s.value).join() === range.join()));
    update();
  });
  picker.bounds(days.starts[0] ?? "", days.ends.at(-1) ?? "");
  picked();
  root.replaceChildren(
    intro(
      title,
      text,
      select("Input", groups, input.id, (id) => {
        input = data.inputs.find((i) => i.id === id) ?? input;
        if (input) scatter.update(scatterSpec(data, input, range));
      }),
      periods,
      picker.element,
    ),
    ...missing,
    scatter.element,
    bars.element,
  );
}
