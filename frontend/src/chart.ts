// The forecast chart in cents per kWh: the P50 line, the P10-P90 band, the actual price, the
// cheapest and most expensive hour, and a crosshair with a tooltip. d3-scale and d3-shape do the
// scales, ticks and paths; they only produce numbers and path data, so the CSP holds. The chart is
// one slider for keyboard, mouse and touch. Positions set from script use element.style, which
// default-src 'self' allows; style attributes are never written.
import { extent, max, maxIndex, min, minIndex } from "d3-array";
import { scaleLinear } from "d3-scale";
import { area, line } from "d3-shape";

import type { Day, Point } from "./data.ts";
import { h, s } from "./dom.ts";
import {
  athensTime,
  cents,
  clock,
  dayName,
  extremeWindows,
  hourTicks,
  price,
  times,
  WINDOW_POINTS,
  type Window,
} from "./logic.ts";

const NARROW = 560;

export interface Chart {
  element: HTMLElement;
  /** Draw for the current width of the element. */
  draw: () => void;
}

/** One of the two ends of a quarter-hour: each price holds for the whole of it, hence steps. */
interface Edge {
  point: Point;
  at: number;
}

export function chart(day: Day): Chart {
  const { points } = day;
  const count = points.length;
  const at = times(day);
  const edges: Edge[] = points.flatMap((point, i) => [
    { point, at: i },
    { point, at: i + 1 },
  ]);
  const tip = h("div", { class: "tip", "aria-hidden": "true" });
  const element = h("div", {
    class: "chart",
    role: "slider",
    tabindex: 0,
    "aria-label": `Forecast price by time of day, ${dayName(day.day)}`,
    "aria-valuemin": 0,
    "aria-valuemax": count - 1,
  });
  let index = extremeWindows(day).low.start;
  let place = () => {};
  let indexAt: (position: number) => number = () => index;

  const move = (next: number) => {
    index = Math.min(count - 1, Math.max(0, next));
    const p = points[index] as Point;
    const time = clock(at, at[index] ?? 0);
    const value = `${cents(p.p50)} c/kWh`;
    const actual = p.actual === undefined ? "" : `, actual ${cents(p.actual)}`;
    const likely = `likely ${cents(p.p10)} to ${cents(p.p90)}${actual}`;
    element.setAttribute("aria-valuenow", String(index));
    element.setAttribute("aria-valuetext", `${time}: ${value}, ${likely}`);
    tip.replaceChildren(
      h("span", {}, time),
      h("strong", {}, value),
      h("span", {}, likely),
      h("span", {}, `${price(p.p50)} EUR/MWh`),
    );
    place();
  };

  const draw = () => {
    const width = element.clientWidth;
    if (width === 0) return;
    const narrow = width < NARROW;
    const height = narrow ? 270 : 420;
    const margin = { top: 44, right: 6, bottom: 26, left: narrow ? 30 : 38 };
    const bottom = height - margin.bottom;
    const x = scaleLinear([0, count], [margin.left, width - margin.right]);
    // The axis is in cents per kWh; zero is always on it.
    const values = points.flatMap((p) => [p.p10, p.p90, p.actual ?? p.p50, 0]);
    const tickCount = 5;
    const cent = scaleLinear(
      extent(values, (v) => v / 10) as [number, number],
      // Room under the lowest value for its label.
      [bottom - 20, margin.top],
    ).nice(tickCount);
    const y = (eurPerMwh: number) => cent(eurPerMwh / 10);
    const middle = (i: number) => x(i + 0.5);

    // A missing value breaks the line.
    const path = (value: (p: Point) => number | undefined) =>
      line<Edge>()
        .defined((d) => value(d.point) !== undefined)
        .x((d) => x(d.at))
        .y((d) => y(value(d.point) ?? 0))(edges) ?? "";
    const band =
      area<Edge>()
        .x((d) => x(d.at))
        .y0((d) => y(d.point.p10))
        .y1((d) => y(d.point.p90))(edges) ?? "";

    const windows = extremeWindows(day);
    const column = ({ start, count: length }: Window) =>
      s("rect", {
        class: "window",
        x: x(start),
        width: x(start + length) - x(start),
        y: margin.top,
        height: bottom - margin.top,
      });
    // The label sits above everything drawn near the high, and below it near the low.
    const extreme = (name: "Low" | "High") => {
      const window = name === "Low" ? windows.low : windows.high;
      const found = (name === "Low" ? minIndex : maxIndex)(points, (p) => p.p50);
      const value = (points[found] as Point).p50;
      // Where several points share the value, mark one inside the named hours.
      const inside = points.findIndex(
        (p, n) => n >= window.start && n < window.start + window.count && p.p50 === value,
      );
      const i = inside < 0 ? found : inside;
      const reach = Math.ceil((44 / (width - margin.left - margin.right)) * count);
      const near = points.slice(Math.max(0, i - reach), i + reach + 1);
      const labelY =
        name === "Low"
          ? y(min(near, (p) => Math.min(p.p10, p.actual ?? p.p10)) ?? value) + 18
          : y(max(near, (p) => Math.max(p.p90, p.actual ?? p.p90)) ?? value) - 8;
      return [
        s("circle", { class: "dot", cx: middle(i), cy: y(value), r: 5 }),
        s(
          "text",
          {
            class: "extreme",
            x: Math.min(width - 40, Math.max(margin.left + 34, middle(i))),
            y: Math.min(bottom - 5, Math.max(28, labelY)),
            "text-anchor": "middle",
          },
          `${name} ${cents(value)}`,
        ),
      ];
    };

    const cursor = s("line", { class: "cursor", y1: margin.top, y2: bottom });
    const cursorDot = s("circle", { class: "cursor-dot", r: 6 });
    const hours = hourTicks(at, narrow ? 6 : 4);
    const svg = s(
      "svg",
      { width, height, viewBox: `0 0 ${width} ${height}`, "aria-hidden": "true" },
      ...(windows.flat ? [] : [column(windows.low), column(windows.high)]),
      ...cent.ticks(tickCount).flatMap((tick) => [
        s("line", {
          class: tick === 0 ? "grid zero" : "grid",
          x1: margin.left,
          x2: width - margin.right,
          y1: cent(tick),
          y2: cent(tick),
        }),
        s(
          "text",
          { x: margin.left - 7, y: cent(tick) + 4, "text-anchor": "end" },
          cent.tickFormat(tickCount)(tick),
        ),
      ]),
      s("text", { x: 0, y: margin.top - 14 }, "c/kWh"),
      // No hour divisible by 4 or 6 repeats on a clock-change day, so labels never collide.
      ...hours.map((ms) =>
        s(
          "text",
          { x: x(at.indexOf(ms)), y: height - 6, "text-anchor": "middle" },
          athensTime(ms),
        ),
      ),
      s("path", { class: "band", d: band }),
      s("path", { class: "actual", d: path((p) => p.actual) }),
      s("path", { class: "forecast", d: path((p) => p.p50) }),
      ...extreme("Low"),
      ...extreme("High"),
      cursor,
      cursorDot,
    );
    element.replaceChildren(svg, tip);

    place = () => {
      const cx = middle(index);
      const cy = y((points[index] as Point).p50);
      cursor.setAttribute("x1", String(cx));
      cursor.setAttribute("x2", String(cx));
      cursorDot.setAttribute("cx", String(cx));
      cursorDot.setAttribute("cy", String(cy));
      // Beside the crosshair where there is room; on a narrow chart, above or below the point.
      const { offsetWidth: wide, offsetHeight: tall } = tip;
      const beside = cx + 14 + wide <= width ? cx + 14 : cx - 14 - wide;
      const left = beside >= 0 ? beside : Math.min(width - wide, Math.max(0, cx - wide / 2));
      const top = beside >= 0 || cy > height / 2 ? margin.top - 16 : bottom - tall;
      tip.style.left = `${left}px`;
      tip.style.top = `${top}px`;
    };
    indexAt = (position) => Math.floor(x.invert(position));
    move(index);
  };

  const point = (event: PointerEvent) => {
    element.classList.add("active");
    move(indexAt(event.clientX - element.getBoundingClientRect().left));
  };
  element.addEventListener("pointermove", point);
  element.addEventListener("pointerdown", point);
  element.addEventListener("pointerleave", (event) => {
    // A finger lifting also "leaves"; keep what it chose.
    if (event.pointerType === "mouse") element.classList.remove("active");
  });
  element.addEventListener("focus", () => {
    element.classList.add("active");
    place();
  });
  element.addEventListener("blur", () => {
    element.classList.remove("active");
  });
  element.addEventListener("keydown", (event) => {
    const steps: Record<string, number> = {
      ArrowRight: 1,
      ArrowUp: 1,
      ArrowLeft: -1,
      ArrowDown: -1,
      PageUp: WINDOW_POINTS,
      PageDown: -WINDOW_POINTS,
      Home: -count,
      End: count,
    };
    const step = steps[event.key];
    if (step === undefined) return;
    event.preventDefault();
    element.classList.add("active");
    move(index + step);
  });

  return { element, draw };
}
