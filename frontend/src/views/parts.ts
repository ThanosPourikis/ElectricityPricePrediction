// Small pieces that several views share.
import type { SeriesOption } from "../charts/echarts.ts";
import { color, type Panel } from "../charts/panel.ts";
import type { Values } from "../data.ts";
import { h } from "../dom.ts";

/** The heading of a view, its one line of explanation, and its controls. */
export const intro = (title: string, text: string, ...controls: HTMLElement[]): HTMLElement =>
  h(
    "div",
    { class: "intro" },
    h("div", {}, h("h1", {}, title), h("p", {}, text)),
    ...(controls.length > 0 ? [h("div", { class: "controls" }, ...controls)] : []),
  );

export const flag = (text: string): HTMLElement => h("p", { class: "flag" }, text);

/** Why market data is not on the page, when the export leaves it out. */
export const notShown = (what: string): string =>
  `${what} not shown here: the data belongs to the Greek power exchange (HEnEx), whose terms do not allow republishing it.`;

export const pair = (...panels: Panel[]): HTMLElement =>
  h("div", { class: "pair" }, ...panels.map((p) => p.element));

export interface Figure {
  label: string;
  value: string;
  detail?: string;
}

export const figures = (list: Figure[]): HTMLElement =>
  h(
    "dl",
    { class: "figures" },
    ...list.map(({ label, value, detail }) =>
      h(
        "div",
        {},
        h("dt", {}, label),
        h("dd", {}, value),
        ...(detail === undefined ? [] : [h("dd", {}, detail)]),
      ),
    ),
  );

export const points = (at: readonly number[], values: Values): [number, number | null][] =>
  at.map((ms, i) => [ms, values[i] ?? null]);

/** The P10 to P90 range as two stacked areas, of which only the upper one is painted. */
export function band(at: readonly number[], low: Values, high: Values): SeriesOption[] {
  const shared = {
    type: "line",
    name: "Likely range",
    stack: "band",
    // Prices can be negative, and the default stacks both signs apart.
    stackStrategy: "all",
    step: "end",
    symbol: "none",
    silent: true,
    lineStyle: { width: 0 },
  } as const;
  const width = high.map((v, i) => {
    const l = low[i];
    return v === null || l === null || l === undefined ? null : v - l;
  });
  return [
    { ...shared, data: points(at, low) },
    { ...shared, data: points(at, width), areaStyle: { color: color("--band") } },
  ];
}

/** A colour key of a heatmap. `color` is a CSS colour. */
export const scale = (label: string, steps: { color: string; name: string }[]): HTMLElement =>
  h(
    "ul",
    { class: "scale", "aria-label": label },
    ...steps.map((step) => {
      const swatch = h("i", { "aria-hidden": "true" });
      swatch.style.background = step.color;
      return h("li", {}, swatch, step.name);
    }),
  );

/** A phone's width, where a chart starts with a shorter stretch of time. */
export const narrow = (): boolean => matchMedia("(max-width: 40rem)").matches;
