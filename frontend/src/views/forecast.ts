// The forecast: the real price and the forecasts in one chart, over the latest days or over the
// backtest, and below it, for the latest days, key figures, the inputs that shape the day and the
// score of each past day.
//
// The holdout rule (DEC-021): a forecast made after the prices of its day were known is never drawn
// next to the real price.
import { max, mean, min } from "d3-array";

import { color, dayAxis, disposeAll, panel, timeAxis, type Panel, type Row, type Spec } from "../charts/panel.ts";
import {
  load,
  loadModel,
  type Day,
  type Forecasts,
  type MarketRecent,
  type Scores,
  type Values,
} from "../data.ts";
import { choices, h, press } from "../dom.ts";
import { cents, number, price } from "../format.ts";
import {
  accuracy,
  byMae,
  addDays,
  extremeWindows,
  inPeriod,
  latest,
  meanMiss,
  modelName,
  positions,
  SIMPLE_RULE,
  times,
  WINDOW_POINTS,
  type Dates,
  type Days,
  type Latest,
} from "../logic.ts";
import {
  athensMoment,
  athensStamp,
  athensTime,
  clock,
  dayLong,
  dayName,
  dayShort,
  dayWeekday,
  QUARTER_MS,
  relativeDay,
} from "../time.ts";
import { datePicker, daysOf } from "./dates.ts";
import { modelChips, priceSpec, styled, timeline } from "./compare.ts";
import { figures, flag, intro, notShown, points, type Figure } from "./parts.ts";

const GROUP = "forecast";
/** The model that makes the daily forecast, where the file of the forecasts is not there to say. */
const DEFAULT_MODEL = "average_full";
const BACKTEST_DAYS = 14;
const LATEST_DAYS = 7;
const ONLY_FORECASTS = " Only forecasts are drawn.";

const known = (values: Values): number[] => values.filter((v) => v !== null);

/** Figures of one delivery day, from its forecast or, where that is not shown, from the real price. */
function dayFigures(date: string, line: Latest): Figure[] {
  const [from, to] = positions(daysOf(line.at), [date, date]);
  const found = line.days.find((d) => d.day.day === date);
  const day = found?.priceOnly ? undefined : found?.day;
  const actual = line.actual.slice(from, to + 1);
  const shown = day ? day.points.map((p) => p.p50) : actual;
  const values = known(shown);
  if (values.length !== shown.length || values.length < WINDOW_POINTS) {
    return [{ label: "Real price", value: "Not complete" }];
  }
  const at = day ? times(day) : line.at.slice(from, to + 1);
  const { low, high, flat } = extremeWindows({ points: values.map((p50) => ({ p50 })) });
  const stretch = (label: string, w: typeof low): Figure => ({
    label,
    value: `${clock(at, at[w.start] ?? 0)} to ${clock(at, (at[w.start + w.count - 1] ?? 0) + QUARTER_MS)}`,
    detail: `${price(w.mean)} EUR/MWh, ${cents(w.mean)} c/kWh`,
  });
  const shape = [
    ...(flat
      ? [{ label: "Through the day", value: "About the same price" }]
      : [stretch("Cheapest", low), stretch("Most expensive", high)]),
    {
      label: "Day average",
      value: price(mean(values) ?? 0),
      detail: `EUR/MWh, from ${price(min(values) ?? 0)} to ${price(max(values) ?? 0)}`,
    },
  ];
  if (!day) return shape;
  const width = mean(day.points, (p) => p.p90 - p.p10) ?? 0;
  const missed = meanMiss(shown, actual);
  return [
    ...shape,
    { label: "Width of the likely range", value: price(width), detail: "EUR/MWh on average" },
    ...(missed === null
      ? []
      : [{ label: "Missed the real price by", value: price(missed), detail: "EUR/MWh on average" }]),
  ];
}

/** Figures of several days together: of the real price, or of the forecast without one. */
function rangeFigures(dates: Dates, line: Latest, hasPrice: boolean): Figure[] {
  const [from, to] = positions(daysOf(line.at), dates);
  const values = known((hasPrice ? line.actual : line.p50).slice(from, to + 1));
  const of = hasPrice ? "EUR/MWh, real price" : "EUR/MWh, forecast";
  return [
    { label: "Average of the days", value: price(mean(values) ?? 0), detail: of },
    { label: "Lowest", value: price(min(values) ?? 0), detail: of },
    { label: "Highest", value: price(max(values) ?? 0), detail: of },
  ];
}

/** The name of the chosen day or days, and what is special about them. */
function heading([from, to]: Dates, line: Latest, now: number): HTMLElement {
  const name = (date: string) => `${dayWeekday(date)} ${dayShort(date)}`;
  const found = from === to ? line.days.find((d) => d.day.day === from) : undefined;
  const notes = from === to ? [relativeDay(from, now)] : [];
  if (found) {
    const { day, priceOnly } = found;
    if (priceOnly) notes.push("real price only");
    else notes.push(day.live ? undefined : "made later", day.fallback ? "fallback" : undefined);
  }
  const about = notes.filter((n) => n !== undefined).join(", ");
  return h(
    "h2",
    { class: "chosen" },
    from === to ? name(from) : `${dayShort(from)} to ${dayShort(to)}`,
    ...(about ? [" ", h("span", {}, about)] : []),
  );
}

function shape(line: Latest, market: MarketRecent, zoom: [number, number]): Spec | undefined {
  const at = new Map(market.ts.map((ts, i) => [Date.parse(ts), i]));
  const over = (id: string): Values => {
    const values = market.series[id]?.values ?? [];
    return line.at.map((ms) => values[at.get(ms) ?? -1] ?? null);
  };
  const demand = over("admie.load_forecast");
  const renewables = over("admie.res_forecast");
  if (![...demand, ...renewables].some((v) => v !== null)) return undefined;
  const read = (i: number): Row[] => {
    const [d, r] = [demand[i] ?? null, renewables[i] ?? null];
    return [
      { name: "Load forecast", value: number(d), color: "--ink" },
      { name: "Renewables forecast", value: number(r), color: "--renewables" },
      { name: "Left for other plants", value: d === null || r === null ? "no data" : number(d - r) },
    ];
  };
  return {
    title: "What shapes it: load and renewables",
    unit: "MW, ADMIE day-ahead forecasts",
    note: "The gap between the two is the load left for other plants and imports.",
    height: 230,
    group: GROUP,
    zoom,
    keys: [
      { name: "Load forecast", color: "--ink", mark: "line" },
      { name: "Renewables forecast", color: "--renewables", mark: "area" },
    ],
    axis: timeAxis(line.at, (i) => ({ title: athensStamp(line.at[i] ?? 0), rows: read(i) })),
    option: () => ({
      series: [
        {
          type: "line",
          name: "Load forecast",
          symbol: "none",
          data: points(line.at, demand),
          lineStyle: { color: color("--ink"), width: 2 },
        },
        {
          type: "line",
          name: "Renewables forecast",
          symbol: "none",
          data: points(line.at, renewables),
          lineStyle: { color: color("--renewables"), width: 1.5 },
          areaStyle: { color: color("--renewables"), opacity: 0.35 },
        },
      ],
    }),
  };
}

function scoreSpec(scores: Scores, model: string): Spec | undefined {
  const record = accuracy(scores.scores, model);
  if (!record) return undefined;
  const days = [...record.days].reverse();
  return {
    title: "Average miss of each past day",
    unit: "EUR/MWh",
    note:
      `Forecasts made in advance by ${modelName(record.model)}, ${price(record.mae)} on average. The real price fell ` +
      `in the likely range ${number(record.coverage)}% of the time; the aim is 80%.`,
    height: 200,
    axis: dayAxis(
      days.map((d) => d.day),
      (i) => {
        const score = days[i];
        return {
          title: score ? dayName(score.day) : "",
          rows: [
            { name: "Average miss", value: price(score?.mae), color: "--forecast" },
            { name: "Inside the range", value: `${number(score?.coverage)}%` },
            ...(score?.fallback ? [{ name: "Made by", value: "fallback rule" }] : []),
          ],
        };
      },
    ),
    option: () => ({
      series: [
        {
          type: "bar",
          name: "Average miss",
          barMaxWidth: 24,
          data: days.map((d) => ({
            value: d.mae,
            itemStyle: { color: color(d.fallback ? "--other" : "--forecast"), borderRadius: [3, 3, 0, 0] },
          })),
        },
      ],
    }),
  };
}

const madeBy = (day: Day, model: string): string =>
  (day.live
    ? `Made ${athensMoment(day.made_at)}, before the prices of the day were known, `
    : `Made afterwards, on ${athensMoment(day.made_at)}, with the data known at ${athensMoment(day.issued_at)}, `) +
  (day.fallback ? "by a simple rule, because the model could not run." : `by ${modelName(model)}.`);

/** What the line under the chart says about the chosen days. */
function about([from, to]: Dates, line: Latest, model: string, days: Day[], hasPrice: boolean): string {
  if (from !== to) {
    return (
      `Forecasts by ${modelName(model)}, each day from the data known at ` +
      `${athensTime(days[0]?.issued_at ?? 0)} the day before.`
    );
  }
  const found = line.days.find((d) => d.day.day === from);
  if (!found) return "No forecast was made for this day. Real price only.";
  const { day, priceOnly } = found;
  if (priceOnly) {
    return (
      `Real price only. The forecast of this day was made afterwards, on ${athensMoment(day.made_at)}, ` +
      "when its prices were already known, so it is not drawn."
    );
  }
  const unpublished = hasPrice && known(line.actual.slice(found.from, found.to + 1)).length === 0;
  return madeBy(day, model) + (unpublished ? " The real price is not published yet." : "");
}

/** What the controls above the chart work on: the period that is drawn. */
interface Drawn {
  days: () => Days;
  chart: () => Panel | undefined;
  /** Say which days were chosen. */
  chose: (dates: Dates) => void;
}

/** The latest days: the price of the last two months and the forecasts of the export. */
function drawLatest(
  root: HTMLElement,
  { model, days }: Forecasts,
  market: MarketRecent | undefined,
  compare: boolean,
): Drawn {
  const found = priceOf(market);
  const line = latest(
    days,
    found && market ? { at: market.ts.map((ts) => Date.parse(ts)), values: found.values } : undefined,
  );
  const hasPrice = found !== undefined;
  const newest = line.days.at(-1);
  const zoom: [number, number] = [Math.max(0, (newest?.to ?? 0) - LATEST_DAYS * 96 + 1), newest?.to ?? 0];

  // Only the model of the daily forecast has forecasts for these days.
  const chips = modelChips([model], new Set([model]), () => undefined);

  const chart = panel(
    priceSpec({
      at: line.at,
      actual: hasPrice ? line.actual : undefined,
      lines: [{ ...styled(model), p10: line.p10, p50: line.p50, p90: line.p90 }],
      hidden: line.hidden,
      boundaries: line.days.slice(1).map(({ from }) => line.at[from] ?? 0),
      title: hasPrice ? "Forecast and real price" : "Forecast price",
      note:
        (hasPrice
          ? "The strong line is the real price. A forecast made after the prices were known is not drawn. "
          : "") +
        "Drag the slider or the chart to move through the days. 100 EUR/MWh is 10 cents per kWh, " +
        "before network charges, taxes and the supplier's margin.",
      zoom,
      group: GROUP,
    }),
  );
  const side = h("div");
  const made = h("p", { class: "note", id: "made" });
  const chose = (dates: Dates) => {
    const [from, to] = dates;
    side.replaceChildren(
      heading(dates, line, Date.now()),
      figures(from === to ? dayFigures(from, line) : rangeFigures(dates, line, hasPrice)),
    );
    made.textContent = about(dates, line, model, days, hasPrice);
  };
  if (newest) chose([newest.day.day, newest.day.day]);
  root.append(
    chips.element,
    ...(compare
      ? [
          h(
            "p",
            { class: "note why" },
            "Compare other models in ",
            h("a", { href: HASH.backtest }, "January to June 2026"),
            ".",
          ),
        ]
      : []),
    h("div", { class: "beside" }, h("div", {}, chart.element, made), side),
  );

  // Beneath the forecast.
  const below = h("div");
  const record = h("div");
  root.append(below, record);
  const inputs = market ? shape(line, market, zoom) : undefined;
  if (inputs) below.append(panel(inputs).element);
  void load("scores").then((scores) => {
    if (!record.isConnected) return;
    if (!scores.ok) {
      record.append(flag(scores.message));
      return;
    }
    const spec = scoreSpec(scores.data, model);
    record.append(
      spec
        ? panel(spec).element
        : h(
            "p",
            { class: "note" },
            "Live scores start after the first scored day. The Models page shows how the models did on past days.",
          ),
    );
  });
  const axis = daysOf(line.at);
  return { days: () => axis, chart: () => chart, chose };
}

/** January to June 2026: any of the models of the backtest against the real price. */
function drawBacktest(
  root: HTMLElement,
  names: readonly string[],
  chosen: Set<string>,
  drew: (chart: Panel) => void,
): Drawn {
  const notes = h("div");
  const below = h("div");
  const absent = new Set<string>();
  let drawn: Panel | undefined;
  let axis: Days = { starts: [], ends: [] };
  let asked = 0;

  async function draw(): Promise<void> {
    const turn = ++asked;
    const picked = names.filter((m) => chosen.has(m));
    const loaded = await Promise.all(picked.map(async (model) => ({ model, file: await loadModel(model) })));
    // A newer choice was made in the meantime.
    if (turn !== asked || !below.isConnected) return;
    const files = loaded.flatMap(({ file }) => (file.ok ? [file.data] : []));
    const failed = loaded.flatMap(({ model, file }) => {
      if (file.ok) return [];
      // An export may leave a model out on purpose.
      if (!file.absent) return [flag(file.message)];
      absent.add(model);
      chosen.delete(model);
      chips.disable(model);
      return [];
    });
    const line = timeline(files);
    notes.replaceChildren(
      ...failed,
      ...(absent.size > 0
        ? [h("p", { class: "note why" }, `Not published here: ${[...absent].map(modelName).join(", ")}.`)]
        : []),
      ...(files.length > 0 && !line.actual ? [flag(notShown("The real prices are") + ONLY_FORECASTS)] : []),
    );
    if (files.length === 0) return;
    axis = daysOf(line.at);
    const spec = priceSpec({
      ...line,
      title: line.actual ? "Forecasts against the real price" : "Forecasts",
      note: `Drag the slider to move from ${dayLong(axis.starts[0] ?? "")} to ${dayLong(axis.ends.at(-1) ?? "")}.`,
      zoom: drawn ? undefined : [Math.max(0, line.at.length - BACKTEST_DAYS * 96), line.at.length - 1],
    });
    if (drawn) drawn.update(spec);
    else {
      drawn = panel(spec);
      below.append(drawn.element);
      drew(drawn);
    }
  }

  const chips = modelChips(names, chosen, () => void draw());
  root.append(chips.element, notes, below);
  void draw();
  return { days: () => axis, chart: () => drawn, chose: () => undefined };
}

const priceOf = (market: MarketRecent | undefined) =>
  Object.values(market?.series ?? {}).find((s) => s?.group === "price");

type Period = "latest" | "backtest";

const HASH: Record<Period, string> = { latest: "#/forecast", backtest: "#/forecast/2026" };
const PERIODS: Period[] = ["latest", "backtest"];
/** The period of an address of this view. */
const periodOf = (hash: string): Period => (hash.startsWith(HASH.backtest) ? "backtest" : "latest");

export async function forecast(root: HTMLElement): Promise<void> {
  const body = h("div");
  const status = h("p", { class: "note", role: "status" });
  let period = periodOf(location.hash);
  const chosen = new Set([DEFAULT_MODEL, SIMPLE_RULE]);
  let asked = 0;
  let drawn: Drawn | undefined;
  // The days that can be chosen, the backtest first, as far as the files are there.
  const periods: { period: Period; days: Dates }[] = [];
  /** The range shown, the day or days that were chosen, and a choice that waits for its period. */
  let shown: Dates = ["", ""];
  let day: Dates = ["", ""];
  let waiting: Dates | undefined;

  const bounds = (): Dates | undefined => periods.find((p) => p.period === period)?.days;
  const say = (dates: Dates) => {
    day = dates;
    drawn?.chose(dates);
    const [first = "", last = ""] = bounds() ?? [];
    previous.disabled = dates[1] <= first;
    next.disabled = dates[1] >= last;
  };
  const apply = (dates: Dates) => {
    const chart = drawn?.chart();
    if (!drawn || !chart) return;
    picker.show(dates);
    say(dates);
    chart.zoom(...positions(drawn.days(), dates));
  };
  const choose = (dates: Dates, edited: 0 | 1) => {
    // The period that is shown is kept where it has the date.
    const ordered = [...periods].sort((a, b) => Number(b.period === period) - Number(a.period === period));
    const found = inPeriod(dates, edited, ordered.map((p) => p.days));
    const target = ordered[found.period]?.period ?? period;
    status.textContent = found.missed
      ? `No data for ${dayLong(found.missed)}. Showing ${dayLong(found.dates[edited])}.`
      : "";
    if (target === period) apply(found.dates);
    else {
      waiting = found.dates;
      location.hash = HASH[target];
    }
  };
  const picker = datePicker(choose);
  const link = (chart: Panel) => {
    chart.onRange((from, to) => {
      const { starts, ends } = drawn?.days() ?? { starts: [], ends: [] };
      const [start, end] = [starts[from], ends[to]];
      if (start === undefined || end === undefined) return;
      shown = [start, end];
      picker.show(shown);
    });
  };
  const step = (label: string, by: number) => {
    const button = h("button", { type: "button" }, label);
    button.addEventListener("click", () => {
      const to = addDays(day[1] || shown[1], by);
      choose([to, to], 1);
    });
    return button;
  };
  const previous = step("Previous day", -1);
  const next = step("Next day", 1);
  const whole = h("button", { type: "button" }, "All days");
  whole.addEventListener("click", () => {
    const all = bounds();
    if (all) choose(all, 1);
  });

  async function show(): Promise<void> {
    const turn = ++asked;
    const current = () => turn === asked && root.isConnected;
    disposeAll();
    drawn = undefined;
    body.replaceChildren(h("p", {}, "Loading"));
    const [loaded, market, board] = await Promise.all([
      load("forecasts"),
      load("market-recent"),
      load("leaderboard"),
    ]);
    if (!current()) return;
    body.replaceChildren();
    const names = board.ok ? byMae(board.data.rows).map((r) => r.model) : [];
    const recent = market.ok ? market.data : undefined;
    periods.length = 0;
    if (board.ok) {
      // The window of the backtest ends before its last day.
      const { start, end } = board.data.window;
      periods.push({ period: "backtest", days: [start, addDays(end, -1)] });
    }
    if (loaded.ok && loaded.data.days.length > 0) {
      const { days } = loaded.data;
      const found = priceOf(recent);
      const at = found && recent ? recent.ts.map((ts) => Date.parse(ts)) : [];
      const all = [...days.map((d) => d.day), ...daysOf(at).starts].sort();
      periods.push({ period: "latest", days: [all[0] ?? "", all.at(-1) ?? ""] });
    }
    const [first, last] = [periods[0]?.days[0], periods.at(-1)?.days[1]];
    if (first !== undefined && last !== undefined) picker.bounds(first, last);

    if (period === "backtest") {
      if (!board.ok) body.append(flag(board.message));
      else {
        drawn = drawBacktest(body, names, chosen, (chart) => {
          link(chart);
          day = shown;
          if (waiting) apply(waiting);
          else say(shown);
          waiting = undefined;
        });
      }
    } else if (!loaded.ok) body.append(flag(loaded.message));
    else if (loaded.data.days.length === 0) body.append(flag("No forecast has been published yet."));
    else {
      if (!market.ok && !market.absent) body.append(flag(market.message));
      else if (!priceOf(recent)) body.append(flag(notShown("The real prices are") + ONLY_FORECASTS));
      drawn = drawLatest(body, loaded.data, recent, names.length > 1);
      const chart = drawn.chart();
      if (chart) link(chart);
      const newest = loaded.data.days.map((d) => d.day).sort().at(-1) ?? "";
      if (waiting) apply(waiting);
      else say([newest, newest]);
      waiting = undefined;
    }
  }

  const control = choices<Period>(
    "Period",
    [
      { value: "latest", label: "Latest" },
      { value: "backtest", label: "January to June 2026" },
    ],
    period,
    (value) => {
      location.hash = HASH[value];
    },
  );
  /** Draw the period of a new address: a link, the control, a date or the back button. */
  function moved(): void {
    // Another view has taken the page.
    if (!root.isConnected) {
      removeEventListener("hashchange", moved);
      return;
    }
    // The skip link points to the main element.
    if (location.hash === "#main" || periodOf(location.hash) === period) return;
    period = periodOf(location.hash);
    press(control, PERIODS.indexOf(period));
    // A line about a date stays only with the choice that it is about.
    if (!waiting) status.textContent = "";
    void show();
  }
  addEventListener("hashchange", moved);
  root.replaceChildren(
    intro(
      "Forecast",
      "The day-ahead price of electricity in Greece, forecast the morning before. Athens time.",
      control,
    ),
    h("div", { class: "toolbar" }, h("div", { class: "controls" }, picker.element, previous, next, whole), status),
    body,
  );
  await show();
}
