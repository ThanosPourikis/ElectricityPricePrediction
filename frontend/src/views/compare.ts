// What the Forecast and Models views share: the model chips, the lines of the models and the chart of
// their forecasts against the real price.
import type { SeriesOption } from "../charts/echarts.ts";
import { color, timeAxis, type Key, type Spec } from "../charts/panel.ts";
import type { ModelForecasts, Values } from "../data.ts";
import { h } from "../dom.ts";
import { price } from "../format.ts";
import { modelStyle, withGaps, type Line } from "../logic.ts";
import { athensStamp } from "../time.ts";
import { band, points } from "./parts.ts";

export interface Chosen {
  model: string;
  name: string;
  color: string;
  line: Line;
}

export const styled = (model: string): Chosen => ({ model, ...modelStyle(model) });
export const mark = (m: Chosen): Key["mark"] => (m.line === "solid" ? "line" : m.line);
export const keys = (models: Chosen[]): Key[] =>
  models.map((m) => ({ name: m.name, color: m.color, mark: mark(m) }));
export const lineStyle = (m: Chosen, width = 1.75) => ({ color: color(m.color), width, type: m.line });

export interface Forecast extends Chosen {
  p10: Values;
  p50: Values;
  p90: Values;
}

export interface Timeline {
  at: number[];
  actual: Values | undefined;
  lines: Forecast[];
}

/** The models of a backtest on the times of the first of them. */
export function timeline(files: ModelForecasts[]): Timeline {
  const first = files[0]?.ts.map((ts) => Date.parse(ts)) ?? [];
  const { at } = withGaps(first);
  const read = files.map((file) => {
    const where = new Map(file.ts.map((ts, i) => [Date.parse(ts), i]));
    const on = (values: Values): Values => at.map((ms) => values[where.get(ms) ?? -1] ?? null);
    return { file, on };
  });
  const lines = read.map(({ file, on }) => ({
    ...styled(file.model),
    p10: on(file.p10),
    p50: on(file.p50),
    p90: on(file.p90),
  }));
  const withActual = read.find(({ file }) => file.actual);
  return { at, lines, actual: withActual?.on(withActual.file.actual ?? []) };
}

export type PriceChart = Timeline &
  Pick<Spec, "title" | "zoom" | "group"> & {
    note: string;
    /** Positions whose forecast is not drawn, as against one that is missing. */
    hidden?: boolean[];
    /** Instants where one delivery day ends and the next begins. */
    boundaries?: number[];
  };

/** The real price and one line per model, with the likely range when there is only one. */
export function priceSpec({ at, actual, lines, hidden, boundaries = [], ...chart }: PriceChart): Spec {
  const [only] = lines.length === 1 ? lines : [];
  const value = (i: number, v: number | null | undefined) => (hidden?.[i] ? "not shown" : price(v));
  const shared = { type: "line", symbol: "none", step: "end" } as const;
  return {
    title: chart.title,
    unit: "EUR/MWh, every 15 minutes",
    note:
      chart.note +
      (only
        ? " The shaded range is where the model expected the price 8 times out of 10."
        : " Choose a single model to see its likely range."),
    height: 430,
    slider: true,
    zoom: chart.zoom,
    ...(chart.group === undefined ? {} : { group: chart.group }),
    keys: [
      ...(actual ? [{ name: "Real price", color: "--actual", mark: "line" as const }] : []),
      ...keys(lines),
      ...(only ? [{ name: "Likely range", color: "--band", mark: "area" as const }] : []),
    ],
    axis: timeAxis(at, (i) => ({
      title: athensStamp(at[i] ?? 0),
      rows: [
        ...(actual ? [{ name: "Real price", value: price(actual[i]), color: "--actual" }] : []),
        ...lines.map((l) => ({ name: l.name, value: value(i, l.p50[i]), color: l.color })),
        ...(only
          ? [
              {
                name: "Likely range",
                value: hidden?.[i] ? "not shown" : `${price(only.p10[i])} to ${price(only.p90[i])}`,
                color: "--band",
              },
            ]
          : []),
      ],
    })),
    option: () => {
      // The real price first, so that the slider shows its shape.
      const series: SeriesOption[] = [
        ...(actual
          ? [
              {
                ...shared,
                name: "Real price",
                z: 5,
                data: points(at, actual),
                lineStyle: { color: color("--actual"), width: 2 },
              },
            ]
          : []),
        ...lines.map((l) => ({
          ...shared,
          name: l.name,
          z: 4,
          data: points(at, l.p50),
          lineStyle: lineStyle(l),
        })),
      ];
      const [head] = series;
      if (head?.type === "line" && boundaries.length > 0) {
        head.markLine = {
          silent: true,
          symbol: "none",
          label: { show: false },
          lineStyle: { color: color("--axis"), type: "solid", width: 1 },
          data: boundaries.map((ms) => ({ xAxis: ms })),
        };
      }
      return { series: [...series, ...(only ? band(at, only.p10, only.p90) : [])] };
    },
  };
}

/** One button per model; at least one stays chosen. `disable` takes a model out of use. */
export function modelChips(
  names: readonly string[],
  chosen: Set<string>,
  changed: () => void,
): { element: HTMLElement; disable: (model: string) => void } {
  const buttons = new Map<string, HTMLButtonElement>();
  for (const model of names) {
    const { name, color: paint, line } = styled(model);
    const swatch = h("i", { "aria-hidden": "true", class: line });
    swatch.style.borderColor = `var(${paint})`;
    const button = h("button", { type: "button", "aria-pressed": String(chosen.has(model)) }, swatch, name);
    button.addEventListener("click", () => {
      if (chosen.has(model) && chosen.size === 1) return;
      if (!chosen.delete(model)) chosen.add(model);
      button.setAttribute("aria-pressed", String(chosen.has(model)));
      changed();
    });
    buttons.set(model, button);
  }
  return {
    element: h(
      "div",
      { class: "chips", role: "group", "aria-label": "Models shown in the charts" },
      ...buttons.values(),
    ),
    disable: (model) => {
      const button = buttons.get(model);
      if (!button) return;
      button.disabled = true;
      button.setAttribute("aria-pressed", "false");
    },
  };
}
