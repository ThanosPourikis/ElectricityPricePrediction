// The models side by side: where each one misses, and the ranking. Their forecasts against the real
// price are on the Forecast page.
import type { SeriesOption } from "../charts/echarts.ts";
import { categoryAxis, color, dayAxis, panel, type Panel, type Spec } from "../charts/panel.ts";
import { load, loadModel, type Errors, type ModelErrors, type Row } from "../data.ts";
import { h } from "../dom.ts";
import { number, price } from "../format.ts";
import { athensLabel, byMae, closerThanSimpleRule, dailyMiss, modelStyle, SIMPLE_RULE } from "../logic.ts";
import { dayLong, monthName } from "../time.ts";
import { linkedDates } from "./dates.ts";
import { keys, lineStyle, mark, modelChips, styled, timeline, type Chosen, type Timeline } from "./compare.ts";
import { flag, intro, notShown } from "./parts.ts";

const DEFAULT = ["average_full", "lightgbm_full", "epf_naive"];

function dailySpec({ at, actual, lines }: Timeline): Spec | undefined {
  if (!actual) return undefined;
  const misses = lines.map((l) => ({ ...l, days: dailyMiss(at, l.p50, actual) }));
  const days = [...(misses[0]?.days.keys() ?? [])];
  return {
    title: "Average miss of each day",
    unit: "EUR/MWh",
    note: "The distance between forecast and real price, averaged over the day. Lower is better.",
    height: 300,
    slider: true,
    keys: keys(lines),
    axis: dayAxis(days, (i) => ({
      title: dayLong(days[i] ?? ""),
      rows: misses.map((m) => ({ name: m.name, value: price(m.days.get(days[i] ?? "")), color: m.color })),
    })),
    option: (alone) => ({
      series: misses.map((m) => ({
        type: "line",
        name: m.name,
        // One day alone is a dot per model.
        symbol: alone ? "circle" : "none",
        symbolSize: 9,
        itemStyle: { color: color(m.color) },
        data: days.map((day) => m.days.get(day) ?? null),
        lineStyle: lineStyle(m, 1.5),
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
  const header = ["Model", "Average miss, EUR/MWh", "Closer than the simple rule", "Pinball loss", "In the likely range"];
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
  );
}

export async function models(root: HTMLElement): Promise<void> {
  const title = "Models";
  const task = "forecasting each day the morning before.";
  const [board, errors] = await Promise.all([load("leaderboard"), load("model-errors")]);
  if (!board.ok) {
    root.replaceChildren(intro(title, `How each model did, ${task}`), flag(board.message));
    return;
  }
  // The window ends before its last day.
  const { start, end } = board.data.window;
  const last = new Date(Date.parse(end) - 86_400_000).toISOString().slice(0, 10);
  const text = `How each model did from ${monthName(start)} to ${monthName(last)}, ${task}`;
  const names = byMae(board.data.rows).map((row) => row.model);
  const chosen = new Set(DEFAULT.filter((m) => names.includes(m)));
  if (chosen.size === 0) chosen.add(names[0] ?? "");

  const charts = h("div");
  const notes = h("div");
  let drawn: { daily?: Panel; errors: Panel[] } | undefined;
  let asked = 0;
  let shownDays: string[] = [];
  const dates = linkedDates(() => ({ starts: shownDays, ends: shownDays }));

  async function draw(): Promise<void> {
    const turn = ++asked;
    const picked = names.filter((m) => chosen.has(m));
    const loaded = await Promise.all(picked.map((m) => loadModel(m)));
    // A newer choice was made in the meantime.
    if (turn !== asked) return;
    const files = loaded.flatMap((l) => (l.ok ? [l.data] : []));
    const failed = loaded.flatMap((l) => (l.ok ? [] : [flag(l.message)]));
    const line = files.length > 0 ? timeline(files) : undefined;
    const models = picked.map(styled);
    notes.replaceChildren(
      ...failed,
      ...(line && !line.actual ? [flag(notShown("The real prices are"))] : []),
    );
    if (line?.actual) shownDays = [...dailyMiss(line.at, line.lines[0]?.p50 ?? [], line.actual).keys()];
    const specs = {
      daily: line && dailySpec(line),
      errors: errors.ok ? errorCharts(errors.data, models) : [],
    };
    if (drawn) {
      if (specs.daily) drawn.daily?.update(specs.daily);
      specs.errors.forEach((spec, i) => drawn?.errors[i]?.update(spec));
      return;
    }
    drawn = {
      ...(specs.daily ? { daily: panel(specs.daily) } : {}),
      errors: specs.errors.map((spec) => panel(spec)),
    };
    if (drawn.daily) dates.link(drawn.daily);
    // Without the real prices there is no chart of days for the dates to move.
    dates.element.hidden = !drawn.daily;
    charts.replaceChildren(
      ...[drawn.daily, ...drawn.errors].flatMap((p) => (p ? [p.element] : [])),
      ...(errors.ok ? [] : [flag(errors.message)]),
    );
  }

  const chips = modelChips(names, chosen, () => void draw());
  const elsewhere = h(
    "p",
    { class: "note why" },
    h("a", { href: "#/forecast/2026" }, "See each model's forecast against the real price"),
    ".",
  );
  root.replaceChildren(intro(title, `${text} Choose the models to compare.`, dates.element), chips.element, elsewhere, notes, charts, ranking(board.data.rows));
  await draw();
}
