// The forecast: the real price and the forecasts of the chosen models in one chart, over any range
// of days, and below it the inputs that shape them and the scores of the models on live days.
//
// The holdout rule (DEC-021): from 2026-07-01 only live forecasts are drawn, and a forecast made
// after the prices of its day were known is never drawn next to the real price.
import { max, mean, min } from "d3-array";

import { color, dayAxis, panel, timeAxis, type Panel, type Row, type Spec } from "../charts/panel.ts";
import {
  load,
  loadLive,
  loadModel,
  type Day,
  type LiveForecasts,
  type LiveIndex,
  type Loaded,
  type MarketDaily,
  type ModelsIndex,
  type Scores,
  type Values,
} from "../data.ts";
import { h, table } from "../dom.ts";
import { cents, number, price } from "../format.ts";
import {
  addDays,
  byMae,
  clampDates,
  DAILY_MODEL,
  dayCount,
  dayForecasts,
  daysBetween,
  delivery,
  DETAIL_DAYS,
  extremeWindows,
  fileTimes,
  HOLDOUT,
  history,
  liveDays,
  liveRanking,
  meanMiss,
  modelName,
  modelStyle,
  positions,
  whyEmpty,
  WINDOW_POINTS,
  yearsFor,
  type Dates,
  type Days,
  type History,
  type ModelLine,
} from "../logic.ts";
import {
  athensMoment,
  athensStamp,
  clock,
  dayLong,
  dayShort,
  dayWeekday,
  QUARTER_MS,
  relativeDay,
} from "../time.ts";
import { datePicker, daysOf } from "./dates.ts";
import { keys, lineStyle, modelChips, priceSpec, shaded, styled, type Forecast, type Shade } from "./compare.ts";
import { figures, flag, intro, notShown, points, type Figure } from "./parts.ts";
import { market, monthsOf, type Market, type Stretch } from "./stretch.ts";

const GROUP = "forecast";
const LATEST_DAYS = 7;
/** The days that the slider of the chart can reach without loading more. */
const AROUND_DAYS = 60;
const PRICE = "henex.day_ahead_price";
const ONLY_FORECASTS = " Only forecasts are drawn.";

const known = (values: Values): number[] => values.filter((v) => v !== null);
const and = (names: string[]): string => names.join(", ").replace(/, ([^,]*)$/, " and $1");

/** What a chart of 15 minutes holds. */
interface Quarters {
  detail: true;
  history: History;
  hasPrice: boolean;
}

/** The same, one value per day, for a range that is too long for 15 minutes. */
interface Daily {
  detail: false;
  days: string[];
  actual: Values | undefined;
  lines: { model: string; values: Values }[];
}

/** Figures of one delivery day, from a forecast of it or, where there is none, from the real price. */
function dayFigures(date: string, data: History, main: ModelLine | undefined): Figure[] {
  const [from, to] = positions(daysOf(data.at), [date, date]);
  const actual = data.actual.slice(from, to + 1);
  const shown = main ? main.p50.slice(from, to + 1) : actual;
  const values = known(shown);
  if (values.length !== shown.length || values.length < WINDOW_POINTS) {
    return [{ label: "Real price", value: "Not complete" }];
  }
  const at = data.at.slice(from, to + 1);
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
  if (!main) return shape;
  const width = mean(shown, (_, i) => (main.p90[from + i] ?? NaN) - (main.p10[from + i] ?? NaN));
  const missed = meanMiss(shown, actual);
  return [
    ...shape,
    ...(width === undefined
      ? []
      : [{ label: "Width of the likely range", value: price(width), detail: "EUR/MWh on average" }]),
    ...(missed === null
      ? []
      : [{ label: "Missed the real price by", value: price(missed), detail: "EUR/MWh on average" }]),
  ];
}

/** Figures of several days together: of the real price, or of a forecast without one. */
function rangeFigures(actual: Values, forecast: Values, daily: boolean): Figure[] {
  const real = known(actual);
  const values = real.length > 0 ? real : known(forecast);
  if (values.length === 0) return [];
  const of = `EUR/MWh, ${real.length > 0 ? "real price" : "forecast"}`;
  const each = daily ? " day average" : "";
  return [
    { label: "Average of the days", value: price(mean(values) ?? 0), detail: of },
    { label: `Lowest${each}`, value: price(min(values) ?? 0), detail: of },
    { label: `Highest${each}`, value: price(max(values) ?? 0), detail: of },
  ];
}

/** The name of the chosen day or days, and what is special about them. */
function heading([from, to]: Dates, notes: (string | undefined)[]): HTMLElement {
  const name = (date: string) => `${dayWeekday(date)} ${dayShort(date)} ${date.slice(0, 4)}`;
  const said = notes.filter((n) => n !== undefined).join(", ");
  return h(
    "h2",
    { class: "chosen" },
    from === to ? name(from) : `${dayLong(from)} to ${dayLong(to)}`,
    ...(said ? [" ", h("span", {}, said)] : []),
  );
}

/** How one stored forecast of a day was made. */
function madeText({ made_at, issued_at, live, fallback }: Day, model: string): string {
  const when = live
    ? `Made ${athensMoment(made_at)}, before the prices of the day were known, `
    : `Made afterwards, on ${athensMoment(made_at)}, with the data known at ${athensMoment(issued_at)}, `;
  return when + (fallback ? `by a simple rule, because ${modelName(model)} could not run.` : `by ${modelName(model)}.`);
}

/** What is said about the chosen day or days, and their figures. */
function chosenDays(
  [from, to]: Dates,
  data: Quarters,
  now: number,
): { side: HTMLElement[]; text: string[] } {
  const line = data.history;
  const [start, end] = positions(daysOf(line.at), [from, to]);
  const complete = line.lines.find((l) => known(l.p50.slice(start, end + 1)).length === end - start + 1);
  if (from !== to) {
    const first = line.lines.find((l) => known(l.p50.slice(start, end + 1)).length > 0);
    const list = rangeFigures(line.actual.slice(start, end + 1), first?.p50.slice(start, end + 1) ?? [], false);
    return {
      side: [heading([from, to], []), figures(list)],
      text: ["Choose one day to see its cheapest and most expensive hours."],
    };
  }
  const stored = line.lines.flatMap((l) => {
    const day = l.days.find((d) => d.day.day === from);
    return day ? [{ line: l, ...day }] : [];
  });
  const drawn = stored.filter((s) => !s.priceOnly);
  // The figures speak for the model of the daily run, or the first with a forecast of the day.
  const own = drawn.find((s) => s.line.model === DAILY_MODEL) ?? drawn[0];
  const main = own?.line ?? complete;
  const notes = [relativeDay(from, now)];
  const [left] = stored;
  let text: string[];
  if (own) {
    notes.push(own.day.live ? "live forecast" : "made later", own.day.fallback ? "fallback" : undefined);
    const published = known(line.actual.slice(start, end + 1)).length > 0;
    text = drawn.map((s) => madeText(s.day, s.line.model));
    if (drawn.length > 1) text.push(`The figures of the day are of ${modelName(own.line.model)}.`);
    if (data.hasPrice && !published) text.push("The real price is not published yet.");
  } else if (main && from < HOLDOUT) {
    notes.push("backtest, not a live forecast");
    text = [
      `The figures are of the backtest forecast by ${modelName(main.model)}: computed afterwards on past data ` +
        "to compare the models, not a forecast that was made at the time.",
    ];
  } else if (left) {
    notes.push("real price only");
    text = [
      `Real price only. The forecast of this day was made afterwards, on ${athensMoment(left.day.made_at)}, ` +
        "when its prices were already known, so it is not drawn.",
    ];
  } else {
    notes.push("real price only");
    text = ["No forecast of this day is drawn here. Real price only."];
  }
  return { side: [heading([from, to], notes), figures(dayFigures(from, line, main))], text };
}

/** The days of an axis on which a line may be of prices that its model saw in training. */
function unseen(
  index: ModelsIndex | undefined,
  lines: readonly { model: string; values: Values }[],
  [from]: Dates,
  days: readonly string[],
): { shade: Shade; text: string } | undefined {
  const marked = lines.flatMap(({ model, values }) => {
    const until = index?.models[model]?.unseen_from;
    if (!until) return [];
    const start = values.findIndex((v, i) => v !== null && (days[i] ?? "") >= from && (days[i] ?? "") < until);
    return start < 0 ? [] : [{ model, until, start }];
  });
  const until = marked.map((m) => m.until).sort().at(-1);
  if (until === undefined) return undefined;
  const to = days.findLastIndex((day) => day < until);
  if (to < 0) return undefined;
  return {
    // From the first forecast on, not over the years before the models start.
    shade: { from: Math.min(...marked.map((m) => m.start)), to, label: "may be known to the model" },
    text:
      `Shaded, before ${dayLong(until)}: ${and(marked.map((m) => modelName(m.model)))} ` +
      "may have seen those prices in training, so a close forecast there proves little.",
  };
}

function shapeSpec(at: number[], market: Stretch, zoom: [number, number]): Spec | undefined {
  const where = new Map(market.at.map((ms, i) => [ms, i]));
  const over = (id: string): Values => {
    const values = market.series[id]?.values ?? [];
    return at.map((ms) => values[where.get(ms) ?? -1] ?? null);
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
    axis: timeAxis(at, (i) => ({ title: athensStamp(at[i] ?? 0), rows: read(i) })),
    option: () => ({
      series: [
        {
          type: "line",
          name: "Load forecast",
          symbol: "none",
          data: points(at, demand),
          lineStyle: { color: color("--ink"), width: 2 },
        },
        {
          type: "line",
          name: "Renewables forecast",
          symbol: "none",
          data: points(at, renewables),
          lineStyle: { color: color("--renewables"), width: 1.5 },
          areaStyle: { color: color("--renewables"), opacity: 0.35 },
        },
      ],
    }),
  };
}

/** One value per day, for a long range. */
function dailySpec({ days, actual, lines }: Daily, shade: Shade | undefined): Spec {
  const named = lines.map((l) => ({ ...styled(l.model), values: l.values }));
  return {
    title: actual ? "Forecasts against the real price, day by day" : "Forecasts, day by day",
    unit: "EUR/MWh, average of each day",
    note:
      `${number(days.length)} days are more than the ${DETAIL_DAYS} that this chart draws every 15 minutes, ` +
      "so each point is the average of one day. Choose a shorter range for every 15 minutes. " +
      "Up to 30 June 2026 the model lines are backtest forecasts, not live ones.",
    height: 430,
    slider: true,
    group: GROUP,
    zoom: [0, days.length - 1],
    keys: [...(actual ? [{ name: "Real price", color: "--actual", mark: "line" as const }] : []), ...keys(named)],
    axis: dayAxis(days, (i) => ({
      title: dayLong(days[i] ?? ""),
      rows: [
        ...(actual ? [{ name: "Real price", value: price(actual[i]), color: "--actual" }] : []),
        ...named.map((l) => ({ name: l.name, value: price(l.values[i]), color: l.color })),
      ],
    })),
    option: () => ({
      series: [
        ...(actual
          ? [
              {
                type: "line" as const,
                name: "Real price",
                symbol: "none",
                z: 5,
                data: actual,
                lineStyle: { color: color("--actual"), width: 1.5 },
                ...(shade ? { markArea: shaded(shade) } : {}),
              },
            ]
          : []),
        ...named.map((l, i) => ({
          type: "line" as const,
          name: l.name,
          symbol: "none",
          z: 4,
          data: l.values,
          lineStyle: lineStyle(l, 1.25),
          ...(!actual && i === 0 && shade ? { markArea: shaded(shade) } : {}),
        })),
      ],
    }),
  };
}

/** The average miss of the chosen models on each day that was scored. */
function missSpec(scores: Scores, models: string[]): Spec | undefined {
  const scored = models
    .map((model) => ({ ...styled(model), days: new Map(scores.scores.filter((s) => s.model === model).map((s) => [s.day, s])) }))
    .filter((m) => m.days.size > 0);
  const days = [...new Set(scored.flatMap((m) => [...m.days.keys()]))].sort();
  if (days.length === 0) return undefined;
  return {
    title: "Live scores: average miss of each day",
    unit: "EUR/MWh",
    note:
      "Only forecasts made before the prices of their day were known, scored once the prices were published. " +
      "Lower is better.",
    height: 260,
    slider: days.length > 60,
    zoom: [0, days.length - 1],
    keys: keys(scored),
    axis: dayAxis(days, (i) => ({
      title: dayLong(days[i] ?? ""),
      rows: scored.map((m) => {
        const score = m.days.get(days[i] ?? "");
        const name = score?.fallback ? `${m.name} (fallback rule)` : m.name;
        return { name, value: price(score?.mae), color: m.color };
      }),
    })),
    option: () => ({
      series: scored.map((m) => ({
        type: "line" as const,
        name: m.name,
        // A dot per day while there are few, so that one day alone is there.
        symbol: days.length > 31 ? "none" : "circle",
        symbolSize: 9,
        itemStyle: { color: color(m.color) },
        data: days.map((day) => m.days.get(day)?.mae ?? null),
        lineStyle: lineStyle(m, 1.5),
      })),
    }),
  };
}

/** Every model with a live score, over the days that all of them have. */
function liveTable(scores: Scores): HTMLElement {
  const { days, rows } = liveRanking(scores.scores);
  const first = days[0] ?? "";
  const last = days.at(-1) ?? "";
  const over =
    days.length === 0
      ? "No day has a score of every model yet, so there is no ranking."
      : `Over the ${days.length === 1 ? "1 day" : `${number(days.length)} days`} on which all ${rows.length} models ` +
        `were scored (${first === last ? dayLong(first) : `${dayLong(first)} to ${dayLong(last)}`}).` +
        (days.length === 1 ? " One day proves nothing: the next one can turn this order round." : "");
  return h(
    "section",
    { class: "ranking live-ranking" },
    h("h2", {}, "Live scores, the closest first"),
    h("p", { class: "note" }, over),
    ...(rows.length > 0
      ? [
          table(
            "Table: models on live days",
            ["Model", "Average miss, EUR/MWh", "Pinball loss", "In the likely range", "Days by the fallback rule"],
            rows.map((row) => [
              modelStyle(row.model).name,
              price(row.mae),
              number(row.pinball_loss, 2),
              `${number(row.coverage)}%`,
              number(row.fallbacks),
            ]),
          ),
        ]
      : []),
    h(
      "p",
      { class: "note" },
      "This is not the backtest ranking of the ",
      h("a", { href: "#/models" }, "Models page"),
      ": these are the forecasts made in advance, on far fewer days.",
    ),
  );
}

/** The range and the chosen day of the address, `#/forecast/<from>/<to>`, that other views link to. */
function addressed(bounds: Dates): Dates | undefined {
  const [, , from = "", to = ""] = location.hash.split("/");
  const date = /^\d{4}-\d{2}-\d{2}$/;
  return date.test(from) && date.test(to) ? clampDates([from, to], 1, bounds, bounds) : undefined;
}

export async function forecast(root: HTMLElement): Promise<void> {
  const head = intro(
    "Forecast",
    "The day-ahead price of electricity in Greece, forecast the morning before. Athens time.",
  );
  const [liveIndex, prices, daily, board, index] = await Promise.all([
    load("live-index"),
    market(),
    load("market-daily"),
    load("leaderboard"),
    load("models-index"),
  ]);
  const live = liveIndex.ok ? liveIndex.data.models : {};
  const liveEntries = Object.values(live).flatMap((e) => (e ? [e] : []));
  const models = index.ok ? index.data : undefined;
  const entries = Object.values(models?.models ?? {}).flatMap((e) => (e ? [e] : []));

  const all = [...entries, ...liveEntries];
  const firsts = [...(prices.ok ? [prices.data.days[0]] : []), ...all.map((e) => e.first_day)];
  const lasts = [...(prices.ok ? [prices.data.days[1]] : []), ...all.map((e) => e.last_day)];
  const [first, last] = [firsts.sort()[0], lasts.sort().at(-1)];
  // A file that is left out on purpose is not an error.
  const problems = [liveIndex, prices, board, index, daily].flatMap((l: Loaded<unknown>) =>
    l.ok || l.absent ? [] : [flag(l.message)],
  );
  if (first === undefined || last === undefined) {
    root.replaceChildren(head, ...problems, flag("No forecast has been published yet."));
    return;
  }
  draw(root, head, problems, {
    live,
    newest: live[DAILY_MODEL]?.last_day ?? liveEntries.map((e) => e.last_day).sort().at(-1),
    models,
    board: board.ok ? byMae(board.data.rows).map((r) => r.model) : [],
    prices: prices.ok ? prices.data : undefined,
    daily: daily.ok ? daily.data : undefined,
    bounds: [first, last],
  });
}

interface Sources {
  live: LiveIndex["models"];
  /** The last day of the daily forecast. */
  newest: string | undefined;
  models: ModelsIndex | undefined;
  /** The models of the leaderboard, the closest first. */
  board: string[];
  prices: Market | undefined;
  daily: MarketDaily | undefined;
  bounds: Dates;
}

function draw(root: HTMLElement, head: HTMLElement, problems: HTMLElement[], sources: Sources): void {
  const { live, models, prices, bounds } = sources;
  const [first, last] = bounds;
  const newest = sources.newest ?? last;
  const fit = ([from, to]: Dates): Dates => [from < first ? first : from, to > last ? last : to];
  const latestDays = fit([addDays(newest, 1 - LATEST_DAYS), newest]);

  const names = [
    ...new Set([
      ...(live[DAILY_MODEL] ? [DAILY_MODEL] : []),
      ...sources.board,
      ...Object.keys(models?.models ?? {}),
      ...Object.keys(live),
    ]),
  ];
  const published = names.filter((m) => models?.models[m] !== undefined || live[m] !== undefined);
  const chosen = new Set([published.includes(DAILY_MODEL) ? DAILY_MODEL : (published[0] ?? DAILY_MODEL)]);

  const given = addressed(bounds);
  /** The days asked for, and those that the figures beside the chart are about. */
  let range: Dates = given ?? latestDays;
  let focus: Dates = given ?? [newest, newest];
  let axis: Days = { starts: [], ends: [] };
  let drawn: (Quarters | Daily) | undefined;
  let chart: Panel | undefined;
  let shape: Panel | undefined;
  let asked = 0;

  const side = h("div");
  const made = h("div", { id: "made" });
  const holder = h("div");
  const below = h("div");
  const notes = h("div");
  const problemsOfRange = h("div");

  const picker = datePicker((dates) => {
    choose(dates);
  });
  picker.bounds(first, last);
  picker.show(range);
  const button = (label: string, choice: () => void) => {
    const element = h("button", { type: "button" }, label);
    element.addEventListener("click", choice);
    return element;
  };
  const step = (by: number) => () => {
    const [day] = clampDates(
      [addDays(focus[1], by), addDays(focus[1], by)],
      1,
      focus,
      bounds,
    );
    choose([day, day]);
  };
  const previous = button("Previous day", step(-1));
  const next = button("Next day", step(1));
  const whole = button("All days", () => {
    choose(bounds);
  });
  const latestButton = button("Latest", () => {
    choose(latestDays, [newest, newest]);
  });
  function choose(dates: Dates, day: Dates = dates): void {
    range = dates;
    focus = day;
    picker.show(range);
    void update();
  }

  /** The backtest and live files of the chosen models for the years of a stretch of days. */
  async function filesOf(dates: Dates, picked: string[]) {
    const messages: string[] = [];
    const read = <T,>(loaded: Loaded<T>[]): T[] => {
      messages.push(...loaded.flatMap((l) => (l.ok ? [] : [l.message])));
      return loaded.flatMap((l) => (l.ok ? [l.data] : []));
    };
    const found = await Promise.all(
      picked.map(async (model) => {
        const [backtest, stored] = await Promise.all([
          Promise.all(yearsFor(models?.models[model], dates).map((year) => loadModel(model, year))),
          Promise.all(yearsFor(live[model], dates).map((year) => loadLive(model, year))),
        ]);
        return { model, files: read(backtest), live: liveDays(read<LiveForecasts>(stored), dates) };
      }),
    );
    return { models: found, messages };
  }

  async function quarters(window: Dates, picked: string[]) {
    const [{ models: found, messages }, stretch] = await Promise.all([
      filesOf(window, picked),
      prices ? prices.read(window) : Promise.resolve({ at: [], series: {}, messages: [] } as Stretch),
    ]);
    const inside = (ms: number) => {
      const { day } = delivery(ms);
      return day >= window[0] && day <= window[1];
    };
    const at =
      stretch.at.length > 0
        ? stretch.at
        : [...new Set(found.flatMap((m) => m.files).flatMap(fileTimes))].sort((a, b) => a - b).filter(inside);
    const real = stretch.series[PRICE]?.values;
    const data = history(at, real, found);
    const drawnQuarters: Quarters = { detail: true, history: data, hasPrice: real !== undefined };
    return { data: drawnQuarters, stretch, messages: [...messages, ...stretch.messages] };
  }

  async function days(dates: Dates, picked: string[]) {
    const { models: found, messages } = await filesOf(dates, picked);
    const list = daysBetween(dates);
    const price = sources.daily;
    const real = new Map(price?.days.map((day, i) => [day, price.price.mean[i] ?? null]));
    const lines = found.map(({ model, files, live: stored }) => {
      const means = dayForecasts(files, stored, price !== undefined);
      return { model, values: list.map((day) => means.get(day) ?? null) };
    });
    const data: Daily = { detail: false, days: list, actual: price && list.map((d) => real.get(d) ?? null), lines };
    return { data, messages };
  }

  /** The chosen lines with a value in the range, and words for the models without one. */
  function split(lines: { model: string; values: Values; hidden?: boolean[] }[], days: readonly string[]) {
    const inside = days.map((day) => day >= range[0] && day <= range[1]);
    const has = ({ values }: { values: Values }) => values.some((v, i) => v !== null && inside[i]);
    const why = lines.flatMap((line) => {
      const { model, hidden } = line;
      return has(line) || hidden?.some((isHidden, i) => isHidden && inside[i])
        ? []
        : [
            h(
              "p",
              { class: "note why" },
              `${modelName(model)}: ${whyEmpty(range, models?.models[model], live[model])}`,
            ),
          ];
    });
    return { present: lines.filter(has), why };
  }

  const figuresOfDays = () => {
    if (!drawn) return;
    if (drawn.detail && drawn.history.at.length === 0) {
      side.replaceChildren();
      made.replaceChildren();
    } else if (drawn.detail) {
      const { side: list, text } = chosenDays(focus, drawn, Date.now());
      side.replaceChildren(...list);
      made.replaceChildren(...text.map((line) => h("p", { class: "note" }, line)));
    } else {
      const forecast = drawn.lines.find((l) => known(l.values).length > 0)?.values ?? [];
      side.replaceChildren(heading(range, []), figures(rangeFigures(drawn.actual ?? [], forecast, true)));
      made.replaceChildren(h("p", { class: "note" }, "Choose one day to see its cheapest and most expensive hours."));
    }
    previous.disabled = focus[1] <= first;
    next.disabled = focus[1] >= last;
  };

  /** Draw the chosen range, loading what it needs. */
  async function update(): Promise<void> {
    const turn = ++asked;
    const picked = published.filter((m) => chosen.has(m));
    const detail = dayCount(range) <= DETAIL_DAYS;
    const [from, to] = range;
    const around = addDays(to, 1 - AROUND_DAYS);
    const window = monthsOf([around < from ? around : from, to], bounds);
    const loaded = detail ? await quarters(window, picked) : await days(range, picked);
    // A newer choice was made in the meantime.
    if (turn !== asked || !holder.isConnected) return;
    drawn = loaded.data;
    problemsOfRange.replaceChildren(...loaded.messages.map(flag));

    let spec: Spec | undefined;
    let inputs: Spec | undefined;
    let why: HTMLElement[];
    let marked: { shade: Shade; text: string } | undefined;
    if (loaded.data.detail) {
      const data = loaded.data.history;
      axis = daysOf(data.at);
      const zoom = positions(axis, range);
      const found = split(
        data.lines.map((l) => ({ model: l.model, values: l.p50, hidden: l.hidden })),
        axis.starts,
      );
      why = found.why;
      marked = unseen(models, found.present, range, axis.starts);
      // A model without a value in these months has no line.
      const lines: Forecast[] = data.lines
        .filter((l) => known(l.p50).length > 0 || l.hidden.some(Boolean))
        .map((l) => ({ ...l, ...styled(l.model) }));
      const tag = (i: number): string | undefined => {
        const { day } = delivery(data.at[i] ?? 0);
        if (day < HOLDOUT) return lines.some((l) => (l.p50[i] ?? null) !== null) ? "backtest" : undefined;
        const drawnDays = data.lines.flatMap((l) => l.days.filter((d) => d.day.day === day && !d.priceOnly));
        if (drawnDays.length === 0) return undefined;
        return drawnDays.some((d) => d.day.live) ? "live forecast" : "made later";
      };
      spec = data.at.length === 0 ? undefined : priceSpec({
        at: data.at,
        actual: loaded.data.hasPrice ? data.actual : undefined,
        lines,
        tag,
        boundaries: dayCount(window) > 62 ? [] : data.starts.slice(1),
        shade: marked && {
          ...marked.shade,
          from: data.at[marked.shade.from] ?? 0,
          to: data.at[marked.shade.to] ?? 0,
        },
        title: loaded.data.hasPrice ? "Forecast and real price" : "Forecast price",
        note:
          (loaded.data.hasPrice
            ? "The strong line is the real price. A forecast made after the prices were known is not drawn. "
            : "") +
          "Up to 30 June 2026 the model lines are backtest forecasts: computed afterwards on past data to " +
          "compare the models, not live ones. From 1 July 2026 only live forecasts, made the day before, are drawn. " +
          "Drag the slider or the chart to move through the days. 100 EUR/MWh is 10 cents per kWh, " +
          "before network charges, taxes and the supplier's margin.",
        zoom,
        group: GROUP,
      });
      inputs = shapeSpec(data.at, (loaded as Awaited<ReturnType<typeof quarters>>).stretch, zoom);
    } else {
      const data = loaded.data;
      axis = { starts: data.days, ends: data.days };
      const found = split(data.lines, data.days);
      why = found.why;
      marked = unseen(models, found.present, range, data.days);
      spec = dailySpec({ ...data, lines: data.lines.filter((l) => known(l.values).length > 0) }, marked?.shade);
    }
    notes.replaceChildren(...why, ...(marked ? [h("p", { class: "note why" }, marked.text)] : []));

    if (!spec) {
      holder.hidden = true;
      problemsOfRange.append(flag("There is nothing to draw for these days."));
    } else {
      holder.hidden = false;
      if (chart) chart.update(spec);
      else {
        chart = panel(spec);
        holder.append(chart.element);
        chart.onRange((a, b) => {
          const [start, end] = [axis.starts[a], axis.ends[b]];
          if (start === undefined || end === undefined) return;
          picker.show([start, end]);
        });
      }
    }
    below.hidden = !inputs;
    if (inputs) {
      if (shape) shape.update(inputs);
      else {
        shape = panel(inputs);
        below.append(shape.element);
      }
    }
    figuresOfDays();
    showScores();
  }

  let scores: Scores | undefined;
  let missChart: Panel | undefined;
  const missHolder = h("div");
  const ranked = h("div");
  /** The live scores: the chart follows the chips, the ranking is of every model. */
  function showScores(): void {
    if (!scores) return;
    if (scores.scores.length === 0) {
      ranked.replaceChildren(
        h("p", { class: "note" }, "Live scores start after the first scored day. The Models page shows how the models did on past days."),
      );
      return;
    }
    const spec = missSpec(scores, published.filter((m) => chosen.has(m)));
    missHolder.hidden = !spec;
    if (spec) {
      if (missChart) missChart.update(spec);
      else {
        missChart = panel(spec);
        missHolder.append(missChart.element);
      }
    }
    ranked.replaceChildren(
      ...(spec ? [] : [h("p", { class: "note" }, "None of the chosen models has a live score yet.")]),
      liveTable(scores),
    );
  }

  const chips = modelChips(names, chosen, () => void update());
  const unpublished = names.filter((m) => !published.includes(m));
  for (const model of unpublished) chips.disable(model);
  const record = h("div", {}, missHolder, ranked);
  root.replaceChildren(
    head,
    h("div", { class: "toolbar" }, h("div", { class: "controls" }, picker.element, previous, next, whole, latestButton)),
    ...problems,
    ...(prices && sources.daily === undefined ? [flag(notShown("The real prices are") + ONLY_FORECASTS)] : []),
    chips.element,
    ...(unpublished.length > 0
      ? [h("p", { class: "note why" }, `Not published here: ${unpublished.map(modelName).join(", ")}.`)]
      : []),
    notes,
    problemsOfRange,
    h("div", { class: "beside" }, h("div", {}, holder, made), side),
    below,
    record,
  );
  void update();

  void load("scores").then((loaded) => {
    if (!record.isConnected) return;
    if (!loaded.ok) {
      ranked.replaceChildren(flag(loaded.message));
      return;
    }
    scores = loaded.data;
    showScores();
  });
}
