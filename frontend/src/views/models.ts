// The models side by side: where each one misses, and the ranking. Their forecasts against the real
// price are on the Forecast page.
import type { SeriesOption } from "../charts/echarts.ts";
import { categoryAxis, color, dayAxis, panel, type Panel, type Spec } from "../charts/panel.ts";
import { load, loadModel, type Errors, type ModelErrors, type ModelForecasts, type ModelsIndex, type Row } from "../data.ts";
import { h } from "../dom.ts";
import { number, price } from "../format.ts";
import {
  addDays,
  athensLabel,
  byMae,
  closerThanSimpleRule,
  dailyMiss,
  fileTimes,
  modelName,
  modelStyle,
  SIMPLE_RULE,
  whyEmpty,
  yearsFor,
  type Dates,
} from "../logic.ts";
import { dayLong, monthName } from "../time.ts";
import { datePicker } from "./dates.ts";
import { keys, lineStyle, mark, modelChips, shaded, styled, type Chosen } from "./compare.ts";
import { flag, intro, notShown } from "./parts.ts";

const DEFAULT = ["average_full", "lightgbm_full", "epf_naive"];

interface Miss extends Chosen {
  /** The mean miss of each delivery day. */
  days: Map<string, number>;
}

function missOf(files: readonly ModelForecasts[], [from, to]: Dates): Map<string, number> {
  return new Map(
    files
      .flatMap((file) => (file.actual ? [...dailyMiss(fileTimes(file), file.p50, file.actual)] : []))
      .filter(([day]) => day >= from && day <= to),
  );
}

function dailySpec(days: string[], misses: Miss[], index: ModelsIndex | undefined): Spec {
  // Before this day some of the chosen models may have seen the prices in training.
  const marked = misses.flatMap((m) => {
    const until = index?.models[m.model]?.unseen_from;
    return until && (days[0] ?? "") < until ? [{ name: m.name, until }] : [];
  });
  const until = marked.map((m) => m.until).sort().at(-1) ?? "";
  const to = days.findLastIndex((day) => day < until);
  const shade = to < 0 ? undefined : { from: 0, to, label: "may be known to the model" };
  return {
    title: "Average miss of each day",
    unit: "EUR/MWh",
    note:
      "The distance between forecast and real price, averaged over the day. Lower is better." +
      (shade
        ? ` Shaded, before ${dayLong(until)}: ${marked.map((m) => m.name).join(", ")} may have seen those ` +
          "prices in training, so a small miss there proves little."
        : ""),
    height: 300,
    slider: true,
    zoom: [0, days.length - 1],
    keys: keys(misses),
    axis: dayAxis(days, (i) => ({
      title: dayLong(days[i] ?? ""),
      rows: misses.map((m) => ({ name: m.name, value: price(m.days.get(days[i] ?? "")), color: m.color })),
    })),
    option: (alone) => ({
      series: misses.map((m, k) => ({
        type: "line",
        name: m.name,
        // One day alone is a dot per model.
        symbol: alone ? "circle" : "none",
        symbolSize: 9,
        itemStyle: { color: color(m.color) },
        data: days.map((day) => m.days.get(day) ?? null),
        lineStyle: lineStyle(m, 1.5),
        ...(k === 0 && shade ? { markArea: shaded(shade) } : {}),
      })),
    }),
  };
}

/** One value per model and category, as lines or bars. */
function errorSpec(
  errors: ModelErrors,
  models: Chosen[],
  field: keyof Errors,
  labels: string[],
  as: "line" | "bar",
  spec: Pick<Spec, "title" | "unit" | "note">,
): Spec {
  const found = models.flatMap((m) => {
    const values = errors.models[m.model]?.[field];
    return values ? [{ ...m, values }] : [];
  });
  return {
    ...spec,
    height: 300,
    keys: found.map((m) => ({
      name: m.name,
      color: m.color,
      mark: as === "bar" ? "area" : mark(m),
    })),
    axis: categoryAxis(
      labels,
      (i) => ({
        title: labels[i] ?? "",
        rows: found.map((m) => ({ name: m.name, value: price(m.values[i]), color: m.color })),
      }),
      as === "bar",
    ),
    option: () => ({
      // Coverage is read against 80%, so the axis need not start at zero.
      ...(field === "coverage_by_hour"
        ? { yAxis: { min: ({ min }: { min: number }) => Math.min(50, Math.floor(min / 10) * 10), max: 100 } }
        : {}),
      series: found.map(
        (m): SeriesOption =>
          as === "bar"
            ? {
                type: "bar",
                name: m.name,
                data: m.values,
                barMaxWidth: 28,
                // A variant with fewer inputs has the colour of its model, so it is fainter.
                itemStyle: {
                  color: color(m.color),
                  opacity: m.line === "dashed" && m.model !== SIMPLE_RULE ? 0.55 : 1,
                  borderRadius: [3, 3, 0, 0],
                },
              }
            : {
                type: "line",
                name: m.name,
                symbol: "none",
                data: m.values,
                lineStyle: lineStyle(m, 2),
                // The aim of the likely range.
                ...(field === "coverage_by_hour"
                  ? {
                      markLine: {
                        silent: true,
                        symbol: "none",
                        label: { formatter: "aim 80%", position: "insideEndTop", color: color("--ink-2") },
                        lineStyle: { color: color("--ink-2"), type: "dotted" },
                        data: [{ yAxis: 80 }],
                      },
                    }
                  : {}),
              },
      ),
    }),
  };
}

function errorCharts(errors: ModelErrors, models: Chosen[]): Spec[] {
  const hours = errors.hours.map((hour) => athensLabel((hour + 23) % 24));
  const miss = "Average miss, EUR/MWh. Lower is better.";
  return [
    errorSpec(errors, models, "mae_by_hour", hours, "line", {
      title: "Miss by hour of the day",
      unit: "EUR/MWh, Athens time",
      note: miss,
    }),
    errorSpec(errors, models, "mae_by_month", errors.months.map((m) => monthName(`${m}-01`)), "bar", {
      title: "Miss by month",
      unit: "EUR/MWh",
      note: miss,
    }),
    errorSpec(errors, models, "mae_by_regime", errors.regimes.map((r) => r.charAt(0).toUpperCase() + r.slice(1)), "bar", {
      title: "Miss by kind of price",
      unit: "EUR/MWh",
      note: "Quarter-hours at or below zero, ordinary ones, and spikes. Lower is better.",
    }),
    errorSpec(errors, models, "coverage_by_hour", hours, "line", {
      title: "How often the price fell in the likely range",
      unit: "% by hour, Athens time",
      note: "A good range catches the price 80% of the time: below that it is too narrow, above it too wide.",
    }),
  ];
}

/** Every model, the closest first, with a bar of its average miss. */
function ranking(rows: readonly Row[]): HTMLElement {
  const sorted = byMae(rows);
  const worst = sorted.at(-1)?.mae ?? 1;
  const header = [
    "Model",
    "Average miss, EUR/MWh",
    "RMSE, EUR/MWh",
    "R\u00b2",
    "Closer than the simple rule",
    "Pinball loss",
    "In the likely range",
  ];
  return h(
    "section",
    { class: "ranking" },
    h("h2", {}, "All models, the closest first"),
    h(
      "div",
      { class: "scroll", tabindex: 0, role: "region", "aria-label": "Table: all models" },
      h(
        "table",
        {},
        h("thead", {}, h("tr", {}, ...header.map((cell) => h("th", { scope: "col" }, cell)))),
        h(
          "tbody",
          {},
          ...sorted.map((row) => {
            const { name, color: paint } = modelStyle(row.model);
            const bar = h("span", { class: "bar", "aria-hidden": "true" });
            bar.style.width = `${(row.mae / worst) * 100}%`;
            bar.style.background = `var(${paint})`;
            const better = closerThanSimpleRule(rows, row);
            return h(
              "tr",
              {},
              h("th", { scope: "row" }, name),
              h("td", {}, price(row.mae), bar),
              h("td", {}, price(row.rmse)),
              h("td", {}, number(row.r2, 2)),
              h("td", {}, better === undefined ? "not closer" : `${better}%`),
              h("td", {}, number(row.pinball_loss, 2)),
              h("td", {}, `${number(row.coverage)}%`),
            );
          }),
        ),
      ),
    ),
    h(
      "p",
      { class: "note" },
      "The pinball loss also scores the likely range, lower is better. The simple rule repeats earlier prices.",
    ),
    h(
      "p",
      { class: "note" },
      "RMSE is like the average miss, but a large miss counts for more, so a model that fails badly on a " +
        "few hours stands out. Lower is better.",
    ),
    h(
      "p",
      { class: "note" },
      "R\u00b2 is the share of the ups and downs of the price that the forecast follows: 1 is all of them, " +
        "0 is no better than always saying the average price, and below 0 is worse than that.",
    ),
  );
}

export async function models(root: HTMLElement): Promise<void> {
  const title = "Models";
  const task = "forecasting each day the morning before.";
  const [board, errors, index] = await Promise.all([load("leaderboard"), load("model-errors"), load("models-index")]);
  if (!board.ok) {
    root.replaceChildren(intro(title, `How each model did, ${task}`), flag(board.message));
    return;
  }
  // The window ends before its last day.
  const { start, end } = board.data.window;
  const window: Dates = [start, addDays(end, -1)];
  const entries = index.ok ? index.data : undefined;
  const all = Object.values(entries?.models ?? {}).flatMap((e) => (e ? [e] : []));
  const bounds: Dates = [
    all.map((e) => e.first_day).sort()[0] ?? window[0],
    all.map((e) => e.last_day).sort().at(-1) ?? window[1],
  ];
  const text = `How each model did, ${task}`;
  const names = byMae(board.data.rows).map((row) => row.model);
  const chosen = new Set(DEFAULT.filter((m) => names.includes(m)));
  if (chosen.size === 0) chosen.add(names[0] ?? "");

  let range = window;
  const daily = h("div");
  const charts = h("div");
  const notes = h("div");
  const link = h("a", {}, "See each model's forecast against the real price");
  let dailyChart: Panel | undefined;
  let errorPanels: Panel[] | undefined;
  let days: string[] = [];
  let asked = 0;
  const picker = datePicker((dates) => {
    range = dates;
    void draw();
  });
  picker.bounds(...bounds);

  async function draw(): Promise<void> {
    const turn = ++asked;
    const picked = names.filter((m) => chosen.has(m));
    picker.show(range);
    link.setAttribute("href", `#/forecast/${range[0]}/${range[1]}`);
    const loaded = await Promise.all(
      picked.map(async (model) => ({
        model,
        files: await Promise.all(yearsFor(entries?.models[model], range).map((year) => loadModel(model, year))),
      })),
    );
    // A newer choice was made in the meantime.
    if (turn !== asked) return;
    const found = loaded.map(({ model, files }) => ({
      model,
      files: files.flatMap((f) => (f.ok ? [f.data] : [])),
    }));
    const failed = loaded.flatMap(({ files }) => files.flatMap((f) => (f.ok ? [] : [flag(f.message)])));
    const files = found.flatMap((f) => f.files);
    const withoutPrice = files.length > 0 && !files.some((f) => f.actual);
    const misses = found.map(({ model, files }): Miss => ({ ...styled(model), days: missOf(files, range) }));
    days = [...new Set(misses.flatMap((m) => [...m.days.keys()]))].sort();
    notes.replaceChildren(
      ...failed,
      ...(withoutPrice ? [flag(notShown("The real prices are"))] : []),
      ...(withoutPrice
        ? []
        : misses
            .filter((m) => m.days.size === 0)
            .map((m) =>
              h(
                "p",
                { class: "note why" },
                `${modelName(m.model)}: ${whyEmpty(range, entries?.models[m.model], undefined)}`,
              ),
            )),
    );
    daily.hidden = days.length === 0;
    if (days.length > 0) {
      const spec = dailySpec(days, misses.filter((m) => m.days.size > 0), entries);
      if (dailyChart) dailyChart.update(spec);
      else {
        dailyChart = panel(spec);
        daily.append(dailyChart.element);
        dailyChart.onRange((from, to) => {
          const [first, last] = [days[from], days[to]];
          if (first !== undefined && last !== undefined) picker.show([first, last]);
        });
      }
    }
    // Without the real prices there is no chart of days for the dates to move.
    picker.element.hidden = withoutPrice;
    const specs = errors.ok ? errorCharts(errors.data, picked.map(styled)) : [];
    if (errorPanels) specs.forEach((spec, i) => errorPanels?.[i]?.update(spec));
    else {
      errorPanels = specs.map((spec) => panel(spec));
      charts.replaceChildren(
        ...errorPanels.map((p) => p.element),
        ...(errors.ok ? [] : [flag(errors.message)]),
      );
    }
  }

  const chips = modelChips(names, chosen, () => void draw());
  const elsewhere = h(
    "p",
    { class: "note why" },
    link,
    ". This page is the backtest; the scores of the forecasts made in advance are below that chart.",
  );
  const covered =
    `The chart of each day covers ${monthName(bounds[0])} to ${monthName(bounds[1])}. ` +
    `The charts below it and the table are of ${dayLong(window[0])} to ${dayLong(window[1])}.`;
  root.replaceChildren(
    intro(title, `${text} Choose the models to compare.`, picker.element),
    h("p", { class: "note why" }, covered),
    chips.element,
    elsewhere,
    notes,
    daily,
    charts,
    ranking(board.data.rows),
  );
  await draw();
}
