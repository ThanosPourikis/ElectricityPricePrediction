// A hand-written SVG step chart: the P50 line, the P10-P90 band and the actual price. It uses
// only SVG attributes and classes, no style attributes, so it works under default-src 'self'.
import type { Day, Point } from "./data.ts";
import { s } from "./dom.ts";
import { athensTime, hourTicks, niceTicks, QUARTER_MS } from "./logic.ts";

const MARGIN = { top: 12, right: 16, bottom: 28, left: 44 };
const NARROW = 500;

export interface Chart {
  svg: SVGSVGElement;
  /** Move the cursor to the point with this index. */
  mark: (index: number) => void;
  /** The index of the point under this x position, in SVG units. */
  indexAt: (x: number) => number;
}

export function drawChart(day: Day, width: number, label: string): Chart {
  const { points } = day;
  const height = width < NARROW ? 260 : 340;
  const times = points.map((p) => Date.parse(p.ts));
  const start = times[0] ?? 0;
  const end = (times.at(-1) ?? 0) + QUARTER_MS;
  const values = points.flatMap((p) => [p.p10, p.p50, p.p90, p.actual ?? p.p50]);
  const ticks = niceTicks(Math.min(...values), Math.max(...values));
  const low = ticks[0] ?? 0;
  const high = ticks.at(-1) ?? 1;
  const plotWidth = width - MARGIN.left - MARGIN.right;

  const x = (ms: number) => MARGIN.left + ((ms - start) / (end - start)) * plotWidth;
  const y = (value: number) =>
    height - MARGIN.bottom - ((value - low) / (high - low)) * (height - MARGIN.top - MARGIN.bottom);

  // Each price holds for its whole quarter-hour, hence steps. A missing value breaks the line.
  const steps = (value: (p: Point) => number | undefined): string => {
    let path = "";
    let open = false;
    points.forEach((p, i) => {
      const v = value(p);
      const from = times[i] ?? 0;
      if (v !== undefined) path += `${open ? "L" : "M"}${x(from)},${y(v)}H${x(from + QUARTER_MS)}`;
      open = v !== undefined;
    });
    return path;
  };
  // The lower edge of the band, walked back from the end of the day.
  const lower = points
    .map((p, i) => `L${x((times[i] ?? 0) + QUARTER_MS)},${y(p.p10)}H${x(times[i] ?? 0)}`)
    .reverse()
    .join("");

  const cursor = s("line", { class: "cursor", y1: MARGIN.top, y2: height - MARGIN.bottom });
  const svg = s(
    "svg",
    { width, height, viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": label },
    ...ticks.flatMap((tick) => [
      s("line", {
        class: tick === 0 ? "grid zero" : "grid",
        x1: MARGIN.left,
        x2: width - MARGIN.right,
        y1: y(tick),
        y2: y(tick),
      }),
      s("text", { x: MARGIN.left - 6, y: y(tick) + 4, "text-anchor": "end" }, String(tick)),
    ]),
    // No hour divisible by 4 or 6 repeats on a clock-change day, so labels never collide.
    ...hourTicks(times, width < NARROW ? 6 : 4).map((ms) =>
      s("text", { x: x(ms), y: height - 8, "text-anchor": "middle" }, athensTime(ms)),
    ),
    s("path", { class: "band", d: `${steps((p) => p.p90)}${lower}Z` }),
    s("path", { class: "forecast", d: steps((p) => p.p50) }),
    s("path", { class: "actual", d: steps((p) => p.actual) }),
    cursor,
  );

  return {
    svg,
    mark: (index) => {
      const at = String(x((times[index] ?? start) + QUARTER_MS / 2));
      cursor.setAttribute("x1", at);
      cursor.setAttribute("x2", at);
    },
    indexAt: (position) => {
      const share = (position - MARGIN.left) / plotWidth;
      return Math.min(points.length - 1, Math.max(0, Math.floor(share * points.length)));
    },
  };
}
