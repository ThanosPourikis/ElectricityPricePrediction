// One chart with everything around it: title, unit, legend buttons, how to read it, tooltip,
// keyboard, zoom and the same values as a table. A chart along an axis describes each position once
// (`read`), and the tooltip, the screen reader text and the table all come from that.
import { bisectCenter } from "d3-array";

import { h, table } from "../dom.ts";
import { dayTicks, dayShort, monthName, startOf, timeTick, timeTicks } from "../time.ts";
import { connect, disconnect, init, type Chart, type Option } from "./echarts.ts";

export interface Row {
  name: string;
  value: string;
  /** A custom property of the style sheet, such as `--gas`. */
  color?: string;
}

/** What the chart shows at one position. */
export interface Reading {
  title: string;
  rows: Row[];
}

/** The horizontal axis of a chart that is read from left to right. */
export interface Axis {
  type: "time" | "category";
  /** The position of each point: an instant in ms, or its index. */
  values: readonly number[];
  read: (index: number) => Reading;
  ticks: (from: number, to: number, room: number) => number[];
  label: (value: number) => string;
  /** Where the points stand on an axis of categories: between ticks (bars) or on them. */
  gap?: boolean;
}

export interface Key {
  name: string;
  color: string;
  mark: "line" | "dashed" | "dotted" | "area" | "dot" | "candle";
}

export interface Spec {
  title: string;
  /** Shown after the title. */
  unit?: string;
  /** How to read the chart, where that is not obvious. */
  note?: string;
  height?: number;
  /**
   * Everything but what the panel itself sets. Called again when the colours change. `alone` says
   * that an axis of days shows one position, where a line or an area has no width to be seen.
   */
  option: (alone: boolean) => Option;
  axis?: Axis;
  /** The first range shown, as two indexes. The whole axis if absent. */
  zoom?: readonly [number, number] | undefined;
  /** A slider under the chart. Without it the chart can still be dragged and zoomed. */
  slider?: boolean;
  /** Charts of one group share their zoom and crosshair. They need the same axis. */
  group?: string;
  /** Legend entries. Each is a button that hides and shows the series of that name. */
  keys?: Key[];
  /** The same values as text, for a chart without `axis`. */
  table?: () => { caption: string; header: string[]; rows: string[][] };
}

export interface Panel {
  element: HTMLElement;
  /** Show the points between two indexes. */
  zoom: (from: number, to: number) => void;
  /** Replace the data and everything else but the zoom. */
  update: (spec: Spec) => void;
  /** Call with the positions at both edges now, and after every change of the range shown. */
  onRange: (listen: (from: number, to: number) => void) => void;
}

/** Plots of one page line up on both sides. */
const LEFT = 52;
const RIGHT = 14;
const SLIDER = 30;
const TABLE_ROWS = 300;

const resolved = new Map<string, string>();
/** The value of a custom property, for drawing on the canvas. */
export function color(name: string): string {
  let value = resolved.get(name);
  if (value === undefined) {
    // A property holds light-dark(...) as written; only a real colour is resolved.
    const probe = document.body.appendChild(h("i", { hidden: "" }));
    probe.style.color = `var(${name})`;
    value = getComputedStyle(probe).color;
    probe.remove();
    resolved.set(name, value);
  }
  return value;
}
const font = (): string => getComputedStyle(document.documentElement).getPropertyValue("--font");

const live = new Set<{ redraw: () => void; dispose: () => void }>();
const groups = new Set<string>();

/** Remove every chart, before another view is shown. */
export function disposeAll(): void {
  for (const panel of live) panel.dispose();
  live.clear();
  for (const group of groups) disconnect(group);
  groups.clear();
}

/** Draw every chart again in the colours that hold now. */
export function redrawAll(): void {
  resolved.clear();
  for (const panel of live) panel.redraw();
}

export const timeAxis = (values: readonly number[], read: Axis["read"]): Axis => ({
  type: "time",
  values,
  read,
  ticks: timeTicks,
  label: timeTick,
});

/** An axis of ordered delivery days, or of the first days of weeks or months. */
export function dayAxis(days: readonly string[], read: Axis["read"]): Axis {
  let long = false;
  return {
    type: "category",
    values: days.map((_, i) => i),
    read,
    ticks: (from, to, room) => {
      const ticks = dayTicks(days, from, to, room);
      long = ticks.length > 1 && ticks.every((i) => {
        const day = days[i] ?? "";
        return i === 0 || startOf(day, "month") !== startOf(days[i - 1] ?? "", "month");
      });
      return ticks;
    },
    label: (i) => (long ? monthName(days[i] ?? "") : dayShort(days[i] ?? "")),
    gap: true,
  };
}

export const categoryAxis = (labels: readonly string[], read: Axis["read"], gap = true): Axis => ({
  type: "category",
  values: labels.map((_, i) => i),
  read,
  ticks: (_from, _to, room) => {
    const step = Math.ceil(labels.length / Math.max(1, room));
    return labels.map((_, i) => i).filter((i) => i % step === 0);
  },
  label: (i) => labels[i] ?? "",
  gap,
});

/** The text of a tooltip. Built from nodes: names in the data never become HTML. */
export const tip = ({ title, rows }: Reading): HTMLElement =>
  h(
    "div",
    { class: "tip" },
    h("p", {}, title),
    h(
      "dl",
      {},
      ...rows.map((row) => {
        const mark = h("i", { "aria-hidden": "true" });
        if (row.color) mark.style.background = `var(${row.color})`;
        return h("div", {}, h("dt", {}, mark, row.name), h("dd", {}, row.value));
      }),
    ),
  );

export const spoken = ({ title, rows }: Reading): string =>
  `${title}: ${rows.map((row) => `${row.name} ${row.value}`).join(", ")}`;

/** `extras` go between the title and the plot: a colour key or a control of this chart. */
export function panel(first: Spec, ...extras: HTMLElement[]): Panel {
  let spec = first;
  let chart: Chart | undefined;
  const hidden = new Set<string>();

  const title = h("h2");
  const note = h("p", { class: "note" });
  const legend = h("div", { class: "legend", role: "group" });
  const canvas = h("div", { class: "canvas" });
  const values = h("div");
  const details = h("details", {}, h("summary", {}, "Show as a table"), values);
  const plot = h("div", { class: "plot" }, canvas);
  const element = h("section", { class: "panel" }, h("header", {}, title, legend), ...extras, plot, note, details);

  const visible = ({ rows, ...reading }: Reading): Reading => ({
    ...reading,
    rows: rows.filter((row) => !hidden.has(row.name)),
  });
  const plotWidth = () => Math.max(1, canvas.clientWidth - LEFT - RIGHT);
  const at = (pixel: number) => chart?.convertFromPixel({ xAxisIndex: 0 }, pixel) ?? 0;
  /** The positions at both edges of the plot. */
  const range = (axis: Axis): [number, number] => {
    const [from, to] = [at(LEFT), at(LEFT + plotWidth())];
    const last = axis.values.length - 1;
    return axis.type === "time" ? [from, to] : [Math.max(0, from), Math.min(last, to)];
  };
  const nearest = (axis: Axis, value: number) => bisectCenter(axis.values as number[], value);

  /** The positions at both ends of the zoom, exact where the pixels of the edges are not. */
  const zoomed = (axis: Axis): [number, number] => {
    const option = chart?.getOption() as { dataZoom?: { startValue?: number; endValue?: number }[] } | undefined;
    const [zoom] = option?.dataZoom ?? [];
    return [
      zoom?.startValue === undefined ? 0 : nearest(axis, zoom.startValue),
      zoom?.endValue === undefined ? axis.values.length - 1 : nearest(axis, zoom.endValue),
    ];
  };

  function ticks(axis: Axis) {
    // The pixels of the edges can reach the day beside the ones shown.
    const [from, to] = axis.type === "category" ? zoomed(axis) : range(axis);
    const customValues = axis.ticks(from, to, plotWidth() / 68);
    return { axisTick: { customValues }, axisLabel: { customValues } };
  }

  function drawTable(): void {
    if (!details.open) return;
    const { axis } = spec;
    if (!axis) {
      const given = spec.table?.();
      if (given) values.replaceChildren(table(given.caption, given.header, given.rows));
      return;
    }
    const [start, end] = zoomed(axis);
    const readings = axis.values
      .slice(start, Math.min(end + 1, start + TABLE_ROWS))
      .map((_, i) => axis.read(start + i));
    const names = [...new Set(readings.flatMap((r) => r.rows.map((row) => row.name)))];
    const caption = spec.unit ? `${spec.title}, ${spec.unit}` : spec.title;
    values.replaceChildren(
      ...(end - start + 1 > TABLE_ROWS
        ? [h("p", { class: "note" }, `The first ${TABLE_ROWS} rows of the range shown. Zoom in for the rest.`)]
        : []),
      table(
        caption,
        [axis.type === "time" ? "Athens time" : "", ...names],
        readings.map((reading) => [
          reading.title,
          ...names.map((name) => reading.rows.find((row) => row.name === name)?.value ?? "no data"),
        ]),
      ),
    );
  }

  let waiting = 0;
  let asked: readonly [number, number] | undefined;
  const listeners: ((from: number, to: number) => void)[] = [];
  /** After a change of the range shown: new axis labels, and the open table. */
  function ranged(): void {
    const { axis } = spec;
    if (!axis || !chart) return;
    if (axis.type === "category") {
      const [from, to] = zoomed(axis);
      // Draw again with marks that one position can show, or without them.
      if ((from === to) !== alone) {
        draw([from, to]);
        return;
      }
    }
    chart.setOption({ xAxis: ticks(axis) });
    if (listeners.length > 0) {
      const [from, to] = zoomed(axis);
      for (const listen of listeners) listen(from, to);
    }
    clearTimeout(waiting);
    waiting = window.setTimeout(drawTable, 150);
  }

  let alone = false;
  function options(): Option {
    const own = spec.option(alone);
    const { axis } = spec;
    const ink = color("--ink-2");
    const line = color("--line");
    const text = { color: ink, fontFamily: font(), fontSize: 12 };
    const yBase = {
      type: "value",
      axisLabel: { ...text, formatter: (v: number) => v.toLocaleString("en-GB").replace("-", "\u2212") },
      splitLine: { lineStyle: { color: line } },
      axisLine: { show: false },
      axisTick: { show: false },
    };
    const xBase = {
      axisLabel: { ...text, hideOverlap: true },
      axisLine: { lineStyle: { color: color("--axis") }, onZero: false },
      axisTick: { lineStyle: { color: color("--axis") }, length: 4 },
      splitLine: { show: false },
    };
    // A chart that sets one property of its labels keeps the colour and font of the rest.
    const merge = (base: object, given: unknown) => {
      const [from, own] = [base as { axisLabel?: object }, given as { axisLabel?: object } | undefined];
      return {
        ...from,
        ...own,
        ...(from.axisLabel ? { axisLabel: { ...from.axisLabel, ...own?.axisLabel } } : {}),
      };
    };
    const bottom = 26 + (spec.slider ? SLIDER + 10 : 0);
    const inside = {
      type: "inside",
      // The wheel and a finger scroll the page; ctrl (or a pinch) zooms.
      zoomOnMouseWheel: "ctrl",
      moveOnMouseMove: matchMedia("(pointer: fine)").matches,
      preventDefaultMouseMove: false,
      filterMode: "filter",
      // The labels of one time are at most an hour apart.
      // An axis of days can be zoomed to one day.
      ...(axis?.type === "time" ? { minValueSpan: 3_600_000 } : {}),
    };
    // Under the plot, also where a chart makes more room for the names on its left.
    const left = (own.grid as { left?: number } | undefined)?.left ?? LEFT;
    const slider = {
      type: "slider",
      height: SLIDER,
      bottom: 2,
      left,
      right: RIGHT,
      filterMode: "filter",
      brushSelect: false,
      ...(axis ? { minValueSpan: inside.minValueSpan, labelFormatter: axis.label } : {}),
      borderColor: "transparent",
      backgroundColor: color("--track"),
      fillerColor: color("--filler"),
      dataBackground: { lineStyle: { color: ink, opacity: 0.5 }, areaStyle: { color: ink, opacity: 0.12 } },
      selectedDataBackground: { lineStyle: { color: ink }, areaStyle: { color: ink, opacity: 0.25 } },
      handleStyle: { color: color("--surface"), borderColor: ink },
      moveHandleStyle: { color: ink, opacity: 0.35 },
      moveHandleSize: 5,
      emphasis: { handleStyle: { borderColor: color("--ink") }, moveHandleStyle: { color: ink } },
      textStyle: text,
    };
    // Linked charts find each other's zoom by its id, so all of a group have the same two, the
    // slider of the others unseen. "zoom" is the one that the page itself moves.
    const zooms =
      spec.slider || spec.group
        ? [{ ...slider, id: "zoom", show: spec.slider === true }, { ...inside, id: "drag" }]
        : [{ ...inside, id: "zoom" }];
    return {
      animation: false,
      textStyle: { fontFamily: font() },
      legend: { show: false },
      ...own,
      grid: merge({ left: LEFT, right: RIGHT, top: 12, bottom }, own.grid),
      tooltip: merge(
        {
          trigger: "axis",
          confine: true,
          transitionDuration: 0,
          borderWidth: 0,
          padding: 0,
          backgroundColor: "transparent",
          extraCssText: "box-shadow:none",
          axisPointer: {
            type: axis?.type === "category" && axis.gap ? "shadow" : "line",
            lineStyle: { color: ink, type: "solid" },
            shadowStyle: { color: color("--hover") },
          },
          ...(axis
            ? {
                formatter: (hovered: unknown) => {
                  const [point] = hovered as { axisValue: number | string }[];
                  return point ? tip(visible(axis.read(nearest(axis, Number(point.axisValue))))) : "";
                },
              }
            : {}),
        },
        own.tooltip,
      ),
      xAxis: merge(
        {
          ...xBase,
          type: axis?.type ?? "value",
          ...(axis
            ? {
                axisLabel: { ...xBase.axisLabel, formatter: (value: number | string) => axis.label(Number(value)) },
                ...(axis.type === "category"
                  ? { data: axis.values.map(String), boundaryGap: axis.gap ?? true }
                  : { min: axis.values[0], max: axis.values.at(-1) }),
              }
            : {}),
        },
        own.xAxis,
      ),
      yAxis: Array.isArray(own.yAxis) ? own.yAxis.map((y) => merge(yBase, y)) : merge(yBase, own.yAxis),
      ...(own.dataZoom || (axis && (axis.values.length > 31 || spec.slider)) ? { dataZoom: own.dataZoom ?? zooms } : {}),
    } as Option;
  }

  function drawFrame(): void {
    title.replaceChildren(spec.title, ...(spec.unit ? [" ", h("span", {}, spec.unit)] : []));
    note.textContent = spec.note ?? "";
    canvas.style.height = `${spec.height ?? 280}px`;
    const label = `${spec.title}${spec.unit ? `, ${spec.unit}` : ""}`;
    legend.setAttribute("aria-label", `Lines of: ${spec.title}`);
    if (spec.axis) {
      for (const [name, value] of Object.entries({
        role: "slider",
        tabindex: "0",
        "aria-label": `${label}. Arrow keys read the values, plus and minus zoom.`,
        "aria-valuemin": "0",
        "aria-valuemax": String(Math.max(0, spec.axis.values.length - 1)),
      })) {
        plot.setAttribute(name, value);
      }
      if (!plot.hasAttribute("aria-valuenow")) plot.setAttribute("aria-valuenow", "0");
    } else {
      plot.setAttribute("role", "img");
      plot.setAttribute("aria-label", `${label}. The values are in the table below it.`);
    }
    const names = new Set(spec.keys?.map((key) => key.name));
    for (const name of hidden) if (!names.has(name)) hidden.delete(name);
    legend.replaceChildren(
      ...(spec.keys ?? []).map((key) => {
        const mark = h("i", { class: key.mark, "aria-hidden": "true" });
        mark.style.color = `var(${key.color})`;
        const button = h(
          "button",
          { type: "button", "aria-pressed": String(!hidden.has(key.name)), "data-key": key.name },
          mark,
          key.name,
        );
        button.addEventListener("click", () => {
          chart?.dispatchAction({ type: "legendToggleSelect", name: key.name });
        });
        return button;
      }),
    );
  }

  const zoom = (from: number, to: number) => {
    const { axis } = spec;
    if (!axis) return;
    // Before the chart is drawn, the range waits for it.
    if (!chart) {
      asked = [from, to];
      return;
    }
    const [startValue, endValue] = [axis.values[from], axis.values[to]];
    chart.dispatchAction({ type: "dataZoom", dataZoomId: "zoom", startValue, endValue });
  };

  function draw(range?: readonly [number, number]): void {
    if (!chart) return;
    const { axis } = spec;
    alone = axis?.type === "category" && range !== undefined && range[0] === range[1];
    const option = options();
    const [zooms] = [option.dataZoom];
    if (axis && range && Array.isArray(zooms)) {
      for (const z of zooms) {
        const [startValue, endValue] = [axis.values[range[0]], axis.values[range[1]]];
        if (startValue !== undefined && endValue !== undefined) Object.assign(z, { startValue, endValue });
      }
    }
    chart.setOption(
      { ...option, legend: { show: false, selected: Object.fromEntries([...hidden].map((n) => [n, false])) } },
      { notMerge: true },
    );
    ranged();
  }

  let index = -1;
  function point(next: number, axis: Axis): void {
    if (!chart) return;
    index = Math.min(axis.values.length - 1, Math.max(0, next));
    const value = axis.values[index] ?? 0;
    const [from, to] = range(axis);
    if (value < from || value > to) {
      // Bring it into view, keeping the width of the range.
      const half = Math.round((nearest(axis, to) - nearest(axis, from)) / 2);
      const start = Math.min(Math.max(0, index - half), axis.values.length - 1 - 2 * half);
      zoom(Math.max(0, start), Math.min(axis.values.length - 1, start + 2 * half));
    }
    plot.setAttribute("aria-valuenow", String(index));
    plot.setAttribute("aria-valuetext", spoken(visible(axis.read(index))));
    const x = chart.convertToPixel({ xAxisIndex: 0 }, value);
    chart.dispatchAction({ type: "showTip", x, y: canvas.clientHeight / 3 });
  }

  plot.addEventListener("keydown", (event) => {
    const { axis } = spec;
    if (!axis || event.ctrlKey || event.metaKey || event.altKey) return;
    const [from, to] = zoomed(axis);
    const page = Math.max(4, Math.round((to - from) / 12));
    const here = index < from || index > to ? from - 1 : index;
    const moves: Record<string, number> = {
      ArrowRight: here + 1,
      ArrowUp: here + 1,
      ArrowLeft: here - 1,
      ArrowDown: here - 1,
      PageUp: here + page,
      PageDown: here - page,
      Home: from,
      End: to,
    };
    const next = moves[event.key];
    const scale = { "+": 0.25, "=": 0.25, "-": -0.5 }[event.key];
    if (next !== undefined) point(next, axis);
    else if (scale !== undefined) {
      // Zooming out moves at least one position, so that one day can be left again.
      const by = scale < 0 ? Math.min(-1, Math.round((to - from) * scale)) : Math.round((to - from) * scale);
      if (by < 0 || to - from - 2 * by >= (axis.type === "time" ? 4 : 0)) {
        zoom(Math.max(0, from + by), Math.min(axis.values.length - 1, to - by));
      }
    } else return;
    event.preventDefault();
  });
  plot.addEventListener("blur", () => {
    chart?.dispatchAction({ type: "hideTip" });
  });
  details.addEventListener("toggle", drawTable);

  let width = 0;
  const observer = new ResizeObserver(() => {
    if (canvas.clientWidth === width || canvas.clientWidth === 0) return;
    width = canvas.clientWidth;
    if (chart) {
      chart.resize();
      ranged();
      return;
    }
    chart = init(canvas);
    if (spec.group) {
      chart.group = spec.group;
      groups.add(spec.group);
      connect(spec.group);
    }
    chart.on("datazoom", ranged);
    chart.on("legendselectchanged", (event) => {
      const { selected } = event as { selected: Record<string, boolean> };
      for (const button of legend.querySelectorAll<HTMLElement>("button")) {
        const name = button.dataset.key ?? "";
        const shown = selected[name] ?? true;
        button.setAttribute("aria-pressed", String(shown));
        if (shown) hidden.delete(name);
        else hidden.add(name);
      }
    });
    draw(asked ?? spec.zoom);
  });
  drawFrame();
  observer.observe(canvas);

  const current = (): [number, number] | undefined => {
    const { axis } = spec;
    return axis && chart ? zoomed(axis) : undefined;
  };

  live.add({
    redraw: () => {
      draw(current());
    },
    dispose: () => {
      observer.disconnect();
      clearTimeout(waiting);
      chart?.dispose();
    },
  });

  return {
    element,
    zoom,
    onRange: (listen) => {
      listeners.push(listen);
      const { axis } = spec;
      if (!axis) return;
      const [from, to] = chart ? zoomed(axis) : (asked ?? spec.zoom ?? [0, axis.values.length - 1]);
      listen(from, to);
    },
    update: (next) => {
      const kept = next.zoom ?? current();
      spec = next;
      index = -1;
      drawFrame();
      canvas.style.opacity = "";
      chart?.resize();
      const last = (spec.axis?.values.length ?? 1) - 1;
      draw(kept && kept[1] <= last ? kept : undefined);
    },
  };
}
