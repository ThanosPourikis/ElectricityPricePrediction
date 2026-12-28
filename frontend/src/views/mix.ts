// The power mix: what generates the electricity, what crosses the borders, and when each source runs.
import { range } from "d3-array";

import type { SeriesOption } from "../charts/echarts.ts";
import { categoryAxis, color, dayAxis, panel, timeAxis, type Axis, type Panel, type Row, type Spec } from "../charts/panel.ts";
import { load, type MarketDaily, type SeriesMap, type Values } from "../data.ts";
import { choices, h, select } from "../dom.ts";
import { number } from "../format.ts";
import {
  athensLabel,
  averages,
  bins,
  byDayHour,
  dayCount,
  DETAIL_DAYS,
  hourProfile,
  lastDays,
  positions,
  signed,
  total,
  type Bin,
  type Dates,
  type Days,
  type Period,
} from "../logic.ts";
import { athensStamp, dayLong, dayShort, monthName } from "../time.ts";
import { datePicker, daysOf } from "./dates.ts";
import { heatmapSpec, levelKey, type Level } from "./heatmap.ts";
import { flag, intro, narrow, notShown, points } from "./parts.ts";
import { clip, market, monthsOf, type Market, type Stretch } from "./stretch.ts";

/** The days of the 15-minute charts, and of the average day and the heatmap, before any is chosen. */
const QUARTER_DAYS = 7;
const PROFILE_DAYS = 60;

/** Bottom of the stack first. */
const FUELS = [
  { id: "henex.volume.lignite", color: "--lignite" },
  { id: "henex.volume.crete_conventional", color: "--crete" },
  { id: "henex.volume.natural_gas", color: "--gas" },
  { id: "henex.volume.hydro", color: "--hydro" },
  { id: "henex.volume.res", color: "--renewables" },
  { id: "henex.volume.storage", color: "--batteries" },
  { id: "henex.volume.other", color: "--other" },
] as const;
const BORDERS = ["bg", "it", "mk", "al", "tr"] as const;
const LOAD = "henex.volume.load";

interface Layer {
  name: string;
  color: string;
  values: Values;
}

/** The sources of one data set, without those that are zero all along. */
function fuels(series: SeriesMap): Layer[] {
  return FUELS.flatMap(({ id, color }) => {
    const found = series[id];
    if (!found?.values.some((v) => v !== null && Math.abs(v) >= 1)) return [];
    return [{ name: found.label, color, values: found.values }];
  });
}

const borders = (series: SeriesMap): Layer[] =>
  BORDERS.flatMap((code) => {
    const found = series[`henex.net_import.${code}`];
    return found ? [{ name: found.label, color: `--${code}`, values: found.values }] : [];
  });

/** Data along one axis: every 15 minutes, or one value per day, week or month. */
interface Data {
  axis: (read: Axis["read"]) => Axis;
  /** Positions on a time axis; absent on an axis of categories. */
  at?: number[];
  title: (i: number) => string;
  /** The delivery days of each position. */
  days: Days;
  fuels: Layer[];
  borders: Layer[];
  load: Values;
  zoom: [number, number];
}

function quarterData({ at, series }: Stretch): Data {
  return {
    axis: (read) => timeAxis(at, read),
    at,
    title: (i) => athensStamp(at[i] ?? 0),
    days: daysOf(at),
    fuels: fuels(series),
    borders: borders(series),
    load: series[LOAD]?.values ?? [],
    zoom: [0, Math.max(0, at.length - 1)],
  };
}

function longData(daily: MarketDaily, period: Period): Data {
  const over: Bin[] = bins(daily.days, period);
  const starts = over.map((b) => b.start);
  const binned = (layers: Layer[]) => layers.map((l) => ({ ...l, values: averages(l.values, over) }));
  const title = (i: number) => {
    const start = starts[i] ?? "";
    if (period === "day") return dayLong(start);
    return period === "week" ? `Week from ${dayLong(start)}` : monthName(start);
  };
  return {
    axis: (read) => dayAxis(starts, read),
    title,
    days: {
      starts: over.map((b) => daily.days[b.from] ?? b.start),
      ends: over.map((b) => daily.days[b.to - 1] ?? b.start),
    },
    fuels: binned(fuels(daily.series)),
    borders: binned(borders(daily.series)),
    load: averages(daily.series[LOAD]?.values ?? [], over),
    zoom: [period === "day" ? Math.max(0, over.length - (narrow() ? 92 : 365)) : 0, over.length - 1],
  };
}

/** Areas stacked upwards from zero, and downwards for what is negative. */
function stacked(layers: Layer[], at: number[] | undefined, alone = false): SeriesOption[] {
  // One day alone is a column: an area has no width.
  if (alone) {
    return layers.map((layer) => ({
      type: "bar",
      name: layer.name,
      stack: "all",
      barMaxWidth: 96,
      data: layer.values,
      itemStyle: { color: color(layer.color) },
    }));
  }
  return layers.flatMap((layer) => {
    const { above, below } = signed(layer.values);
    const part = (values: Values, stack: string): SeriesOption => ({
      type: "line",
      name: layer.name,
      stack,
      symbol: "none",
      data: at ? points(at, values) : values,
      lineStyle: { width: 0 },
      areaStyle: { color: color(layer.color), opacity: 0.9 },
      itemStyle: { color: color(layer.color) },
    });
    return below.some((v) => v !== null && v < 0)
      ? [part(above, "above"), part(below, "below")]
      : [part(above, "above")];
  });
}

const line = (name: string, values: Values, at: number[] | undefined, alone = false): SeriesOption => ({
  type: "line",
  name,
  // One day alone is a mark across its column.
  ...(alone ? { symbol: "rect", symbolSize: [96, 3], itemStyle: { color: color("--ink") } } : { symbol: "none" }),
  z: 5,
  data: at ? points(at, values) : values,
  lineStyle: { color: color("--ink"), width: 1.75 },
});

const rows = (layers: Layer[], i: number): Row[] =>
  [...layers].reverse().map((l) => ({ name: l.name, value: number(l.values[i]), color: l.color }));

const imports = (data: Data): Layer => ({
  name: "Net imports",
  color: "--imports",
  values: total(data.borders.map((b) => b.values)),
});

function mixSpec(data: Data): Spec {
  const layers = [...data.fuels, imports(data)];
  return {
    title: "Where the electricity comes from",
    unit: "MW sold in the day-ahead market, average",
    note:
      "The sources are stacked, with net imports on top. The line is the load. Below zero are " +
      "batteries charging and net exports. Press a name to hide it.",
    height: 400,
    slider: true,
    group: "mix",
    zoom: data.zoom,
    keys: [
      ...layers.map((l) => ({ name: l.name, color: l.color, mark: "area" as const })),
      { name: "Load", color: "--ink", mark: "line" },
    ],
    axis: data.axis((i) => ({
      title: data.title(i),
      rows: [{ name: "Load", value: number(data.load[i]), color: "--ink" }, ...rows(layers, i)],
    })),
    option: (alone) => ({
      series: [...stacked(layers, data.at, alone), line("Load", data.load, data.at, alone)],
    }),
  };
}

function borderSpec(data: Data): Spec {
  const net = imports(data).values;
  const name = "All borders together";
  return {
    title: "Trade with the neighbours",
    unit: "MW, average",
    note: "Above zero Greece imports from that country, below zero it exports to it.",
    height: 320,
    group: "mix",
    zoom: data.zoom,
    keys: [
      ...data.borders.map((l) => ({ name: l.name, color: l.color, mark: "area" as const })),
      { name, color: "--ink", mark: "line" },
    ],
    axis: data.axis((i) => ({
      title: data.title(i),
      rows: [{ name, value: number(net[i]), color: "--ink" }, ...rows(data.borders, i)],
    })),
    option: (alone) => ({
      series: [...stacked(data.borders, data.at, alone), line(name, net, data.at, alone)],
    }),
  };
}

const stretchOf = ([from, to]: Dates): string => `${dayLong(from)} to ${dayLong(to)}`;
const onlyLast = (asked: Dates): string =>
  dayCount(asked) > DETAIL_DAYS ? ` Only the last ${DETAIL_DAYS} days of the range are used.` : "";

function profileSpec(data: Data, dates: Dates, more: string): Spec {
  const at = data.at ?? [];
  const hours = range(24).map((h) => athensLabel((h + 23) % 24));
  const layers = [...data.fuels, imports(data)].map((l) => ({ ...l, values: hourProfile(at, l.values) }));
  const demand = hourProfile(at, data.load);
  return {
    title: `The average day, ${stretchOf(dates)}`,
    unit: "MW by hour, Athens time",
    note:
      "Each hour is its mean over those days, stacked as in the first chart: net imports on top, the line " +
      `is the load. Below zero are batteries charging and net exports.${more}`,
    height: 320,
    keys: [
      ...layers.map((l) => ({ name: l.name, color: l.color, mark: "area" as const })),
      { name: "Load", color: "--ink", mark: "line" },
    ],
    axis: categoryAxis(
      hours,
      (i) => ({
        title: `${hours[i] ?? ""} to ${hours[(i + 1) % 24] ?? ""}`,
        rows: [{ name: "Load", value: number(demand[i]), color: "--ink" }, ...rows(layers, i)],
      }),
      false,
    ),
    option: () => ({ series: [...stacked(layers, undefined), line("Load", demand, undefined)] }),
  };
}

/** Six strengths of one colour up to the highest value; below zero in blue. */
function levels(colour: string, values: Values): Level[] {
  const known = values.filter((v) => v !== null);
  const [low, high] = [Math.min(0, ...known), Math.max(1, ...known)];
  const step = Math.ceil(high / 6 / 100) * 100;
  const deep = Math.min(-100, Math.round(low / 200) * 100);
  const below: Level[] =
    low < -1
      ? [
          { upTo: deep, name: `below ${number(deep)}`, color: "--h0" },
          { upTo: -1, name: `${number(deep)} to 0`, color: "--h0", strength: 55 },
        ]
      : [];
  return [
    ...below,
    ...range(6).map((i): Level => ({
      ...(i === 5 ? {} : { upTo: step * (i + 1) }),
      name: i === 5 ? `above ${number(step * 5)}` : `up to ${number(step * (i + 1))}`,
      color: colour,
      strength: 15 + i * 17,
    })),
  ];
}

/** When each source runs: a heatmap of the one chosen. */
function hours(first: Data): { element: HTMLElement; show: (data: Data) => void } {
  let data = first;
  const sources = () => [...data.fuels, imports(data), { name: "Load", color: "--c2", values: data.load }];
  const names = sources().map((s) => s.name);
  let chosen = sources().find((s) => s.color === "--renewables")?.name ?? names[0] ?? "";
  const key = h("div");
  const spec = (): Spec => {
    const source = sources().find((s) => s.name === chosen) ?? sources()[0];
    const { days, cells } = byDayHour(data.at ?? [], source?.values ?? []);
    const scale = levels(source?.color ?? "--c2", cells.flat());
    key.replaceChildren(levelKey("Colours of the power, MW", scale));
    return heatmapSpec({
      title: `When it runs: ${source?.name ?? ""}`,
      unit: "MW by hour and day",
      note:
        "Each column is one delivery day, read upwards from 01:00 Athens time. " +
        "The stronger the colour, the more power.",
      cells,
      starts: days,
      name: (i) => dayLong(days[i] ?? ""),
      levels: scale,
      value: number,
    });
  };
  const picker = select("Source", [{ options: names.map((n) => ({ value: n, label: n })) }], chosen, (name) => {
    chosen = name;
    map.update(spec());
  });
  const map = panel(spec(), h("div", { class: "controls" }, picker), key);
  return {
    element: map.element,
    show: (next) => {
      data = next;
      map.update(spec());
    },
  };
}

/** Without market volumes: the load and renewables that the grid operator forecasts. */
async function forecasts(prices: Market): Promise<HTMLElement[]> {
  const [first, last] = prices.days;
  const note = h("p", { class: "note why" });
  let chart: Panel | undefined;
  let at: number[] = [];
  let asked = 0;
  const holder = h("div");
  const picker = datePicker((dates) => void show(dates));
  picker.bounds(first, last);

  async function show(dates: Dates): Promise<void> {
    const turn = ++asked;
    const range = lastDays(dates, DETAIL_DAYS);
    const stretch = await prices.read(monthsOf(range, prices.days));
    if (turn !== asked) return;
    at = stretch.at;
    picker.show(range);
    note.textContent = [onlyLast(dates).trim(), ...stretch.messages].join(" ").trim();
    const demand = stretch.series["admie.load_forecast"]?.values ?? [];
    const renewables = stretch.series["admie.res_forecast"]?.values ?? [];
    const spec: Spec = {
      title: "Forecast load and renewables",
      unit: "MW, ADMIE day-ahead forecasts",
      note: "The gap between the two is the load left for other plants and imports.",
      height: 360,
      slider: true,
      zoom: positions(daysOf(at), range),
      keys: [
        { name: "Load forecast", color: "--ink", mark: "line" },
        { name: "Renewables forecast", color: "--renewables", mark: "area" },
      ],
      axis: timeAxis(at, (i) => ({
        title: athensStamp(at[i] ?? 0),
        rows: [
          { name: "Load forecast", value: number(demand[i]), color: "--ink" },
          { name: "Renewables forecast", value: number(renewables[i]), color: "--renewables" },
        ],
      })),
      option: () => ({
        series: [
          ...stacked([{ name: "Renewables forecast", color: "--renewables", values: renewables }], stretch.at),
          line("Load forecast", demand, stretch.at),
        ],
      }),
    };
    if (chart) chart.update(spec);
    else {
      chart = panel(spec);
      holder.append(chart.element);
      chart.onRange((from, to) => {
        const { starts } = daysOf(at);
        const [start, end] = [starts[from], starts[to]];
        if (start !== undefined && end !== undefined) picker.show([start, end]);
      });
    }
  }

  await show(lastDays([first, last], QUARTER_DAYS));
  return [h("div", { class: "controls" }, picker.element), note, holder];
}

export async function mix(root: HTMLElement): Promise<void> {
  const text = "Which plants and which neighbours supply mainland Greece, and when.";
  const [prices, daily] = await Promise.all([market(), load("market-daily")]);
  if (!prices.ok) {
    root.replaceChildren(intro("Power mix", text), flag(prices.message));
    return;
  }
  const [first, last] = daily.ok ? [daily.data.days[0], daily.data.days.at(-1)] : [];
  if (!daily.ok || first === undefined || last === undefined) {
    const absent = daily.ok || daily.absent;
    root.replaceChildren(
      intro("Power mix", text),
      flag(absent ? notShown("The generation by source and the trade with the neighbours are") : daily.message),
      ...(await forecasts(prices.data)),
    );
    return;
  }
  const bounds: Dates = [first, last];
  type Step = Period | "quarter";
  let step: Step = "day";
  let picked: Dates | undefined;
  let data = longData(daily.data, "day");
  let asked = 0;
  const note = h("p", { class: "note why" });
  const messages = h("div");

  /** The 15-minute data of the days of a range, and nothing outside it. */
  const read = async (dates: Dates) => {
    const stretch = await prices.data.read(monthsOf(dates, bounds));
    messages.replaceChildren(...stretch.messages.map(flag));
    return stretch;
  };

  /** The data of the two charts along time, for the step and the chosen days. */
  async function along(): Promise<Data> {
    if (step !== "quarter") {
      const long = longData(daily.ok ? daily.data : ({} as MarketDaily), step);
      note.textContent = "";
      return picked ? { ...long, zoom: positions(long.days, picked) } : long;
    }
    const dates = picked ?? lastDays(bounds, QUARTER_DAYS);
    if (dayCount(dates) > DETAIL_DAYS) {
      const long = longData(daily.ok ? daily.data : ({} as MarketDaily), "day");
      note.textContent =
        `${number(dayCount(dates))} days are more than the ${DETAIL_DAYS} that these charts draw every ` +
        "15 minutes, so each point is one day. Choose a shorter range for every 15 minutes.";
      return { ...long, zoom: positions(long.days, dates) };
    }
    note.textContent = "";
    const around = lastDays([bounds[0], dates[1]], PROFILE_DAYS)[0];
    const quarters = quarterData(await read([around < dates[0] ? around : dates[0], dates[1]]));
    return { ...quarters, zoom: positions(quarters.days, dates) };
  }

  /** The days of the average day and the heatmap, and their data. */
  async function chosenDays(): Promise<{ data: Data; dates: Dates; asked: Dates }> {
    const wanted = picked ?? lastDays(bounds, PROFILE_DAYS);
    const dates = lastDays(wanted, DETAIL_DAYS);
    return { data: quarterData(clip(await read(dates), dates)), dates, asked: wanted };
  }

  const initial = await chosenDays();
  const chart = panel(mixSpec(data));
  const trade = panel(borderSpec(data));
  const profile = panel(profileSpec(initial.data, initial.dates, onlyLast(initial.asked)));
  const map = hours(initial.data);

  const picker = datePicker((dates) => {
    picked = dates;
    void update(true);
  });
  picker.bounds(first, last);

  async function update(days: boolean): Promise<void> {
    const turn = ++asked;
    const [next, chosen] = await Promise.all([along(), days ? chosenDays() : undefined]);
    if (turn !== asked) return;
    data = next;
    chart.update(mixSpec(data));
    trade.update(borderSpec(data));
    if (chosen) {
      profile.update(profileSpec(chosen.data, chosen.dates, onlyLast(chosen.asked)));
      map.show(chosen.data);
    }
  }

  chart.onRange((from, to) => {
    const [start, end] = [data.days.starts[from], data.days.ends[to]];
    if (start !== undefined && end !== undefined) picker.show([start, end]);
  });
  root.replaceChildren(
    intro(
      "Power mix",
      `${text} Up to ${dayShort(last)} ${last.slice(0, 4)}.`,
      choices<Step>(
        "One point per",
        [
          { value: "quarter", label: "15 minutes" },
          { value: "day", label: "Day" },
          { value: "week", label: "Week" },
          { value: "month", label: "Month" },
        ],
        step,
        (value) => {
          step = value;
          void update(false);
        },
      ),
      picker.element,
    ),
    note,
    messages,
    chart.element,
    trade.element,
    profile.element,
    map.element,
  );
}
