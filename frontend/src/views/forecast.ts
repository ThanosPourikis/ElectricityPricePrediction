// The forecast: the real price and the forecasts of the chosen models in one chart, over any range
// of days, and below it, for the latest days, the inputs that shape them and the score of each day.
//
// The holdout rule (DEC-021): from 2026-07-01 only live forecasts are drawn, and a forecast made
// after the prices of its day were known is never drawn next to the real price.
import { max, mean, min } from "d3-array";

import { color, dayAxis, panel, timeAxis, type Panel, type Row, type Spec } from "../charts/panel.ts";
import {
  load,
  loadModel,
  type Forecasts,
  type Loaded,
  type MarketDaily,
  type ModelForecasts,
  type ModelsIndex,
  type Scores,
  type Values,
} from "../data.ts";
import { h } from "../dom.ts";
import { cents, number, price } from "../format.ts";
import {
  accuracy,
  addDays,
  byMae,
  clampDates,
  dayCount,
  dayForecasts,
  daysBetween,
  delivery,
  DETAIL_DAYS,
  extremeWindows,
  fileTimes,
  HOLDOUT,
  history,
  meanMiss,
  modelName,
  positions,
  SIMPLE_RULE,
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
  dayName,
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
/** The model that makes the daily forecast, where the file of the forecasts is not there to say. */
const DEFAULT_MODEL = "average_full";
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
  files: Map<string, ModelForecasts[]>;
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

/** What is said about the chosen day or days, and their figures. */
function chosenDays(
  [from, to]: Dates,
  data: Quarters,
  live: Forecasts | undefined,
  now: number,
): { side: HTMLElement[]; text: string } {
  const line = data.history;
  const [start, end] = positions(daysOf(line.at), [from, to]);
  const complete = line.lines.find((l) => known(l.p50.slice(start, end + 1)).length === end - start + 1);
  if (from !== to) {
    const first = line.lines.find((l) => known(l.p50.slice(start, end + 1)).length > 0);
    const list = rangeFigures(line.actual.slice(start, end + 1), first?.p50.slice(start, end + 1) ?? [], false);
    return {
      side: [heading([from, to], []), figures(list)],
      text: "Choose one day to see its cheapest and most expensive hours.",
    };
  }
  const found = line.days.find((d) => d.day.day === from);
  // A day of the daily forecasts speaks for the model that makes them, the others for the first line.
  const liveLine = found && !found.priceOnly ? line.lines.find((l) => l.model === live?.model) : undefined;
  const main = liveLine ?? complete;
  const notes = [relativeDay(from, now)];
  let text: string;
  if (found && !found.priceOnly && liveLine) {
    const { day } = found;
    notes.push(day.live ? "live forecast" : "made later", day.fallback ? "fallback" : undefined);
    const published = known(line.actual.slice(start, end + 1)).length > 0;
    text =
      (day.live
        ? `Made ${athensMoment(day.made_at)}, before the prices of the day were known, `
        : `Made afterwards, on ${athensMoment(day.made_at)}, with the data known at ${athensMoment(day.issued_at)}, `) +
      (day.fallback ? "by a simple rule, because the model could not run." : `by ${modelName(liveLine.model)}.`) +
      (data.hasPrice && !published ? " The real price is not published yet." : "");
  } else if (main && from < HOLDOUT) {
    notes.push("backtest, not a live forecast");
    text =
      `The figures are of the backtest forecast by ${modelName(main.model)}: computed afterwards on past data ` +
      "to compare the models, not a forecast that was made at the time.";
  } else if (found?.priceOnly) {
    notes.push("real price only");
    text =
      `Real price only. The forecast of this day was made afterwards, on ${athensMoment(found.day.made_at)}, ` +
      "when its prices were already known, so it is not drawn.";
  } else {
    notes.push("real price only");
    text = "No forecast of this day is drawn here. Real price only.";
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
  const [forecasts, prices, daily, board, index] = await Promise.all([
    load("forecasts"),
    market(),
    load("market-daily"),
    load("leaderboard"),
    load("models-index"),
  ]);
  const live = forecasts.ok && forecasts.data.days.length > 0 ? forecasts.data : undefined;
  const models = index.ok ? index.data : undefined;
  const liveModel = live?.model ?? DEFAULT_MODEL;
  const liveDays = (live?.days ?? []).map((d) => d.day).sort();
  const entries = Object.values(models?.models ?? {}).flatMap((e) => (e ? [e] : []));

  const firsts = [...(prices.ok ? [prices.data.days[0]] : []), ...entries.map((e) => e.first_day), ...liveDays];
  const lasts = [...(prices.ok ? [prices.data.days[1]] : []), ...entries.map((e) => e.last_day), ...liveDays];
  const [first, last] = [firsts.sort()[0], lasts.sort().at(-1)];
  // A file that is left out on purpose is not an error.
  const problems = [forecasts, prices, board, index, daily].flatMap((l: Loaded<unknown>) =>
    l.ok || l.absent ? [] : [flag(l.message)],
  );
  if (first === undefined || last === undefined) {
    root.replaceChildren(head, ...problems, flag("No forecast has been published yet."));
    return;
  }
  draw(root, head, problems, {
    live,
    liveModel,
    liveDays,
    models,
    board: board.ok ? byMae(board.data.rows).map((r) => r.model) : [],
    prices: prices.ok ? prices.data : undefined,
    daily: daily.ok ? daily.data : undefined,
    bounds: [first, last],
  });
}

interface Sources {
  live: Forecasts | undefined;
  liveModel: string;
  liveDays: string[];
  models: ModelsIndex | undefined;
  /** The models of the leaderboard, the closest first. */
  board: string[];
  prices: Market | undefined;
  daily: MarketDaily | undefined;
  bounds: Dates;
}

function draw(root: HTMLElement, head: HTMLElement, problems: HTMLElement[], sources: Sources): void {
  const { live, liveModel, liveDays, models, prices, bounds } = sources;
  const [first, last] = bounds;
  const newest = liveDays.at(-1) ?? last;
  const fit = ([from, to]: Dates): Dates => [from < first ? first : from, to > last ? last : to];
  const latestDays = fit([addDays(newest, 1 - LATEST_DAYS), newest]);

  const names = [...new Set([...(live ? [liveModel] : []), ...sources.board, ...Object.keys(models?.models ?? {})])];
  const published = names.filter((m) => models?.models[m] !== undefined || (live && m === liveModel));
  const chosen = new Set([published.includes(liveModel) ? liveModel : (published[0] ?? liveModel)]);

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
  const made = h("p", { class: "note", id: "made" });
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

  /** The files of the chosen models for the years of a stretch of days. */
  async function filesOf([from, to]: Dates, picked: string[]) {
    const messages: string[] = [];
    const found = await Promise.all(
      picked.map(async (model) => {
        const years = yearsFor(models?.models[model], [from, to]);
        const loaded = await Promise.all(years.map((year) => loadModel(model, year)));
        messages.push(...loaded.flatMap((l) => (l.ok ? [] : [l.message])));
        return [model, loaded.flatMap((l) => (l.ok ? [l.data] : []))] as const;
      }),
    );
    return { files: new Map(found), messages };
  }

  async function quarters(window: Dates, picked: string[]) {
    const [{ files, messages }, stretch] = await Promise.all([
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
        : [...new Set([...files.values()].flat().flatMap(fileTimes))].sort((a, b) => a - b).filter(inside);
    const real = stretch.series[PRICE]?.values;
    const days = (live?.days ?? []).filter((d) => d.day >= window[0] && d.day <= window[1]);
    const data = history(
      at,
      real,
      { model: liveModel, days },
      picked.map((model) => ({ model, files: files.get(model) ?? [] })),
    );
    const drawnQuarters: Quarters = { detail: true, history: data, hasPrice: real !== undefined, files };
    return { data: drawnQuarters, stretch, messages: [...messages, ...stretch.messages] };
  }

  async function days(dates: Dates, picked: string[]) {
    const { files, messages } = await filesOf(dates, picked);
    const list = daysBetween(dates);
    const price = sources.daily;
    const real = new Map(price?.days.map((day, i) => [day, price.price.mean[i] ?? null]));
    const lines = picked.map((model) => {
      const own = model === liveModel ? (live?.days ?? []) : [];
      const found = dayForecasts(files.get(model) ?? [], own, price !== undefined);
      return { model, values: list.map((day) => found.get(day) ?? null) };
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
              `${modelName(model)}: ${whyEmpty(range, models?.models[model], live !== undefined && model === liveModel, liveModel)}`,
            ),
          ];
    });
    return { present: lines.filter(has), why };
  }

  const figuresOfDays = () => {
    if (!drawn) return;
    if (drawn.detail && drawn.history.at.length === 0) {
      side.replaceChildren();
      made.textContent = "";
    } else if (drawn.detail) {
      const { side: list, text } = chosenDays(focus, drawn, live, Date.now());
      side.replaceChildren(...list);
      made.textContent = text;
    } else {
      const forecast = drawn.lines.find((l) => known(l.values).length > 0)?.values ?? [];
      side.replaceChildren(heading(range, []), figures(rangeFigures(drawn.actual ?? [], forecast, true)));
      made.textContent = "Choose one day to see its cheapest and most expensive hours.";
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
        const own = data.days.find((d) => d.day.day === day);
        if (!own || own.priceOnly) return undefined;
        return own.day.live ? "live forecast" : "made later";
      };
      spec = data.at.length === 0 ? undefined : priceSpec({
        at: data.at,
        actual: loaded.data.hasPrice ? data.actual : undefined,
        lines,
        tag,
        boundaries: dayCount(window) > 62 ? [] : data.days.slice(1).map(({ from }) => data.at[from] ?? 0),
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
  }

  const chips = modelChips(names, chosen, () => void update());
  const unpublished = names.filter((m) => !published.includes(m));
  for (const model of unpublished) chips.disable(model);
  const record = h("div");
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

  if (live) {
    void load("scores").then((scores) => {
      if (!record.isConnected) return;
      if (!scores.ok) {
        record.append(flag(scores.message));
        return;
      }
      const spec = scoreSpec(scores.data, liveModel);
      record.append(
        spec
          ? panel(spec).element
          : h(
              "p",
              { class: "note" },
              `Live scores start after the first scored day. The Models page shows how the models, ${modelName(SIMPLE_RULE)} among them, did on past days.`,
            ),
      );
    });
  }
}
