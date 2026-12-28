// Hours of the delivery day from bottom to top against time, coloured by level.
import { range } from "d3-array";

import { color, dayAxis, type Spec } from "../charts/panel.ts";
import type { Values } from "../data.ts";
import { h } from "../dom.ts";
import { athensLabel } from "../logic.ts";
import { scale } from "./parts.ts";

export const HOURS = range(24).map(athensLabel);

export interface Level {
  /** The upper bound of the level; the last one has none. */
  upTo?: number;
  name: string;
  /** A custom property, and how much of it in percent against the surface. */
  color: string;
  strength?: number;
}

/** The colour of each level on the canvas, for a visual map. */
export const pieces = (levels: readonly Level[]) =>
  levels.map((level, i) => {
    const below = levels[i - 1]?.upTo;
    return {
      ...(below === undefined ? {} : { gt: below }),
      ...(level.upTo === undefined ? {} : { lte: level.upTo }),
      color: painted(level),
    };
  });

/** `rgb(r, g, b)` of a colour mixed into the surface, for the canvas. */
function painted({ color: name, strength = 100 }: Level): string {
  const parts = (value: string) => value.match(/[\d.]+/g)?.slice(0, 3).map(Number) ?? [0, 0, 0];
  const [from, to] = [parts(color("--surface")), parts(color(name))];
  const mixed = to.map((v, i) => Math.round((from[i] ?? 0) + ((v - (from[i] ?? 0)) * strength) / 100));
  return `rgb(${mixed.join(", ")})`;
}

export const levelKey = (label: string, levels: readonly Level[]): HTMLElement =>
  scale(
    label,
    levels.map((level) => ({
      name: level.name,
      color: `color-mix(in srgb, var(${level.color}) ${level.strength ?? 100}%, var(--surface))`,
    })),
  );

export interface Heatmap {
  title: string;
  unit: string;
  note: string;
  /** One column per day, week or month: 24 values by Brussels hour. */
  cells: Values[];
  starts: string[];
  name: (column: number) => string;
  levels: readonly Level[];
  value: (value: number | null | undefined) => string;
  group?: string;
  zoom?: [number, number];
}

export function heatmapSpec({ cells, starts, name, levels, value, ...map }: Heatmap): Spec {
  return {
    title: map.title,
    unit: map.unit,
    note: map.note,
    height: 360,
    ...(map.group === undefined ? {} : { group: map.group }),
    zoom: map.zoom,
    axis: dayAxis(starts, (i) => ({
      title: name(i),
      rows: HOURS.map((hour, k) => ({ name: hour, value: value(cells[i]?.[k]) })),
    })),
    option: () => ({
      tooltip: {
        trigger: "item",
        formatter: (hovered: unknown) => {
          const [i, hour, v] = (hovered as { value: [number, number, number] }).value;
          return h(
            "div",
            { class: "tip" },
            h("p", {}, name(i)),
            h(
              "dl",
              {},
              h("div", {}, h("dt", {}, `${HOURS[hour] ?? ""} to ${HOURS[(hour + 1) % 24] ?? ""}`), h("dd", {}, value(v))),
            ),
          );
        },
      },
      yAxis: {
        type: "category",
        data: HOURS,
        axisLabel: { interval: (i: number) => (i + 1) % 6 === 0 },
        splitLine: { show: false },
      },
      visualMap: {
        type: "piecewise",
        show: false,
        dimension: 2,
        pieces: pieces(levels),
      },
      series: [
        {
          type: "heatmap",
          progressive: 0,
          data: cells.flatMap((column, i) =>
            column.flatMap((v, hour) => (v === null ? [] : [[i, hour, v]])),
          ),
        },
      ],
    }),
  };
}
