// The inputs of the models, one chart each, on one shared stretch of time.
import type { SeriesOption } from "../charts/echarts.ts";
import { color, panel, timeAxis, type Panel, type Spec } from "../charts/panel.ts";
import { load, type MarketRecent, type Values } from "../data.ts";
import { choices, h, press } from "../dom.ts";
import { number, price, unitName } from "../format.ts";
import { athensStamp } from "../time.ts";
import { daysOf, linkedDates } from "./dates.ts";
import { flag, intro, notShown, points } from "./parts.ts";

interface Line {
  id: string;
  name: string;
  color: string;
  dashed?: boolean;
}

interface Chart {
  title: string;
  unit: string;
  note?: string;
  digits: 0 | 1;
  lines: Line[];
}

export const CITIES = [
  { id: "athens", name: "Athens", color: "--c1" },
  { id: "thessaloniki", name: "Thessaloniki", color: "--c2" },
  { id: "patra", name: "Patra", color: "--c3" },
  { id: "pireas", name: "Piraeus", color: "--c4" },
  { id: "hraklio", name: "Heraklion", color: "--c5" },
  { id: "larissa", name: "Larissa", color: "--c7" },
];

export const VARIABLES = [
  { id: "temperature_2m", name: "Temperature", unit: "degC", digits: 1 },
  { id: "wind_speed_10m", name: "Wind speed", unit: "m/s", digits: 1 },
  { id: "cloud_cover", name: "Cloud cover", unit: "%", digits: 0 },
  { id: "shortwave_radiation", name: "Sunshine", unit: "W/m2", digits: 0 },
] as const;

export const weatherId = (city: string, variable: string): string =>
  `openmeteo.ecmwf_ifs.${city}.${variable}`;

const forecastAndSold = (kind: "load" | "res", what: string): Line[] => [
  { id: `admie.${kind}_forecast`, name: "Day-ahead forecast", color: "--c2" },
  { id: `admie.${kind}_forecast_isp`, name: "Later (ISP) forecast", color: "--c1", dashed: true },
  { id: `henex.volume.${kind}`, name: what, color: "--ink" },
];

const CHARTS: { heading: string; charts: Chart[] }[] = [
  {
    heading: "Demand and renewables",
    charts: [
      {
        title: "Load forecast",
        unit: "MW",
        note: "The later (ISP) forecast is drawn only where it is stored.",
        digits: 0,
        lines: forecastAndSold("load", "Sold in the market"),
      },
      { title: "Renewables forecast", unit: "MW", digits: 0, lines: forecastAndSold("res", "Sold in the market") },
    ],
  },
  {
    heading: "What the grid operator requires",
    charts: [
      {
        title: "Mandatory hydro",
        unit: "MW",
        note: "Water that has to be released, so it generates whatever the price.",
        digits: 0,
        lines: [{ id: "admie.mandatory_hydro", name: "Mandatory hydro", color: "--hydro" }],
      },
      {
        title: "Units in commissioning",
        unit: "MW",
        digits: 0,
        lines: [{ id: "admie.commissioning", name: "Units in commissioning", color: "--gas" }],
      },
      {
        title: "Reserves",
        unit: "MW",
        note: "Power kept ready to raise or lower output when demand or renewables miss their forecast.",
        digits: 0,
        lines: [
          { id: "admie.reserve_up", name: "Upward", color: "--c1" },
          { id: "admie.reserve_down", name: "Downward", color: "--c2" },
        ],
      },
    ],
  },
  {
    heading: "Weather forecasts for six cities",
    charts: VARIABLES.map((variable) => ({
      title: variable.name,
      note: "Press a city's name to hide it.",
      unit: unitName(variable.unit),
      digits: variable.digits,
      lines: CITIES.map((city) => ({
        id: weatherId(city.id, variable.id),
        name: city.name,
        color: city.color,
      })),
    })),
  },
];

function spec(chart: Chart, market: MarketRecent, at: number[], zoom: [number, number], first: boolean): Spec {
  const lines = chart.lines.flatMap((line) => {
    const values: Values | undefined = market.series[line.id]?.values;
    return values?.some((v) => v !== null) ? [{ ...line, values }] : [];
  });
  return {
    title: chart.title,
    unit: chart.unit,
    ...(chart.note === undefined ? {} : { note: chart.note }),
    height: first ? 280 : 230,
    slider: first,
    group: "inputs",
    zoom,
    keys:
      lines.length > 1
        ? lines.map((l) => ({ name: l.name, color: l.color, mark: l.dashed ? "dashed" : "line" }))
        : [],
    axis: timeAxis(at, (i) => ({
      title: athensStamp(at[i] ?? 0),
      rows: lines.map((l) => ({
        name: l.name,
        value: chart.digits === 1 ? price(l.values[i]) : number(l.values[i]),
        color: l.color,
      })),
    })),
    option: () => ({
      series: lines.map(
        (l): SeriesOption => ({
          type: "line",
          name: l.name,
          symbol: "none",
          data: points(at, l.values),
          lineStyle: { color: color(l.color), width: 1.75, type: l.dashed ? "dashed" : "solid" },
          itemStyle: { color: color(l.color) },
        }),
      ),
    }),
  };
}

/** The ranges of the buttons, in days. */
const SPANS = [
  { value: 2, label: "2 days" },
  { value: 7, label: "1 week" },
  { value: 30, label: "1 month" },
  { value: 60, label: "All 60 days" },
];

export async function inputs(root: HTMLElement): Promise<void> {
  const text = "What the models are told about a day before they forecast its price. Athens time.";
  const loaded = await load("market-recent");
  if (!loaded.ok) {
    root.replaceChildren(intro("Inputs", text), flag(loaded.message));
    return;
  }
  const market = loaded.data;
  const at = market.ts.map((ts) => Date.parse(ts));
  const last = at.length - 1;
  const span = (days: number): [number, number] => [Math.max(0, last - days * 96 + 1), last];
  const zoom = span(7);
  const hasPrice = market.series["henex.day_ahead_price"] !== undefined;

  // The first chart carries the slider; the price comes first where it may be shown.
  const groups = hasPrice
    ? [
        {
          heading: "",
          charts: [
            {
              title: "Price, for comparison",
              unit: "EUR/MWh",
              digits: 1 as const,
              lines: [{ id: "henex.day_ahead_price", name: "Price", color: "--forecast" }],
            },
          ],
        },
        ...CHARTS,
      ]
    : CHARTS;
  let first: Panel | undefined;
  const sections = groups.flatMap(({ heading, charts }) => {
    const panels = charts.map((chart) => {
      const made = panel(spec(chart, market, at, zoom, first === undefined));
      first ??= made;
      return made.element;
    });
    return [...(heading ? [h("h2", { class: "section" }, heading)] : []), ...panels];
  });

  const dates = linkedDates(() => daysOf(at));
  if (first) dates.link(first);
  const ranges = choices(
    "Range",
    SPANS,
    7,
    (days) => first?.zoom(...span(days)),
  );
  first?.onRange((from, to) => {
    press(ranges, SPANS.findIndex((s) => span(s.value).join() === [from, to].join()));
  });

  root.replaceChildren(
    intro(
      "Inputs",
      `${text} All charts move together: drag or zoom any of them.`,
      ranges,
      dates.element,
    ),
    ...(hasPrice ? [] : [flag(notShown("Market prices and volumes are"))]),
    ...sections,
  );
}
