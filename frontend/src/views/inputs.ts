// The inputs of the models, one chart each, on one shared stretch of time.
import type { SeriesOption } from "../charts/echarts.ts";
import { color, panel, timeAxis, type Panel, type Spec } from "../charts/panel.ts";
import type { Values } from "../data.ts";
import { choices, h, press } from "../dom.ts";
import { number, price, unitName } from "../format.ts";
import { dayCount, DETAIL_DAYS, lastDays, positions, type Dates } from "../logic.ts";
import { athensStamp } from "../time.ts";
import { datePicker, daysOf } from "./dates.ts";
import { flag, intro, notShown, points } from "./parts.ts";
import { market, monthsOf, type Stretch } from "./stretch.ts";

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
    heading: "What the plants can give",
    charts: [
      {
        title: "Availability by fuel",
        unit: "MW",
        note: "The capacity that the plants of each fuel declare available. One value per day.",
        digits: 0,
        lines: [
          { id: "admie.available_lignite", name: "Lignite", color: "--lignite" },
          { id: "admie.available_gas", name: "Natural gas", color: "--gas" },
          { id: "admie.available_hydro", name: "Hydro", color: "--hydro" },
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

function spec(chart: Chart, market: Stretch, zoom: [number, number], first: boolean): Spec {
  const { at } = market;
  const lines = chart.lines.flatMap((line) => {
    const values: Values | undefined = market.series[line.id]?.values;
    return values?.some((v) => v !== null) ? [{ ...line, values }] : [];
  });
  return {
    title: chart.title,
    unit: chart.unit,
    note: lines.length === 0 ? "No data in these dates." : (chart.note ?? ""),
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

/** The ranges of the buttons, in days up to the last day of the range shown. */
const SPANS = [
  { value: 2, label: "2 days" },
  { value: 7, label: "1 week" },
  { value: 30, label: "1 month" },
  { value: 60, label: "60 days" },
];
const DEFAULT_DAYS = 7;
/** The days that the slider can reach without loading more. */
const AROUND_DAYS = 60;

export async function inputs(root: HTMLElement): Promise<void> {
  const text = "What the models are told about a day before they forecast its price. Athens time.";
  const prices = await market();
  if (!prices.ok) {
    root.replaceChildren(intro("Inputs", text), flag(prices.message));
    return;
  }
  const source = prices.data;
  const bounds = source.days;
  const around = monthsOf(lastDays(bounds, AROUND_DAYS), bounds);
  let loaded = around;
  let stretch = await source.read(loaded);
  let range = lastDays(bounds, DEFAULT_DAYS);
  let shown: Dates = range;
  let asked = 0;
  const hasPrice = stretch.series["henex.day_ahead_price"] !== undefined;
  const note = h("p", { class: "note why" });
  const messages = h("div", {}, ...stretch.messages.map(flag));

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
  const zoomOf = () => positions(daysOf(stretch.at), range);
  const panels: { chart: Chart; panel: Panel }[] = [];
  const sections = groups.flatMap(({ heading, charts }) => {
    const elements = charts.map((chart) => {
      const made = panel(spec(chart, stretch, zoomOf(), panels.length === 0));
      panels.push({ chart, panel: made });
      return made.element;
    });
    return [...(heading ? [h("h2", { class: "section" }, heading)] : []), ...elements];
  });
  const first = panels[0]?.panel;

  /** Show a range, loading its months where the charts do not hold them. */
  async function choose(dates: Dates): Promise<void> {
    const turn = ++asked;
    const wanted = lastDays(dates, DETAIL_DAYS);
    const covered = wanted[0] >= loaded[0] && wanted[1] <= loaded[1];
    const next = covered ? undefined : monthsOf(wanted, bounds);
    const read = next && (await source.read(next));
    if (turn !== asked) return;
    range = wanted;
    note.textContent =
      dayCount(dates) > DETAIL_DAYS
        ? `These charts draw at most ${DETAIL_DAYS} days every 15 minutes, so only the last ${DETAIL_DAYS} of the range are shown.`
        : "";
    picker.show(range);
    if (next && read) {
      [loaded, stretch] = [next, read];
      messages.replaceChildren(...read.messages.map(flag));
      for (const [i, made] of panels.entries()) made.panel.update(spec(made.chart, stretch, zoomOf(), i === 0));
    } else first?.zoom(...zoomOf());
  }
  const picker = datePicker((dates) => void choose(dates));
  picker.bounds(...bounds);
  const span = (days: number): Dates => lastDays([bounds[0], shown[1]], days);
  const ranges = choices("Range", SPANS, DEFAULT_DAYS, (days) => void choose(span(days)));
  first?.onRange((from, to) => {
    const { starts } = daysOf(stretch.at);
    const [start, end] = [starts[from], starts[to]];
    if (start === undefined || end === undefined) return;
    shown = [start, end];
    picker.show(shown);
    press(ranges, SPANS.findIndex((s) => span(s.value).join() === shown.join()));
  });

  root.replaceChildren(
    intro(
      "Inputs",
      `${text} All charts move together: drag or zoom any of them.`,
      ranges,
      picker.element,
    ),
    ...(hasPrice ? [] : [flag(notShown("Market prices and volumes are"))]),
    note,
    messages,
    ...sections,
  );
}
