// The capacity that each power plant declares available, day by day: one heatmap per fuel.
import { dayAxis, panel, type Panel, type Spec } from "../charts/panel.ts";
import { load, PLANT_FUELS, type Plant, type Plants, type Values } from "../data.ts";
import { h } from "../dom.ts";
import { number } from "../format.ts";
import { daysBetween } from "../logic.ts";
import { dayLong } from "../time.ts";
import { linkedDates } from "./dates.ts";
import { levelKey, pieces, type Level } from "./heatmap.ts";
import { flag, intro, narrow } from "./parts.ts";

const FUEL_NAMES: Record<Plant["fuel"], string> = { lignite: "Lignite", gas: "Natural gas", hydro: "Hydro" };
/** A day without a value, as a share that no plant can have. */
const NO_DATA = -1;

/** Shares of a plant's highest value in percent. A missing day is grey, unlike a day at zero. */
const LEVELS: Level[] = [
  { upTo: -0.5, name: "no data", color: "--ink", strength: 45 },
  { upTo: 0.5, name: "nothing available", color: "--c1", strength: 8 },
  { upTo: 25, name: "up to 25%", color: "--c1", strength: 28 },
  { upTo: 50, name: "up to 50%", color: "--c1", strength: 46 },
  { upTo: 75, name: "up to 75%", color: "--c1", strength: 64 },
  { upTo: 99.5, name: "below 100%", color: "--c1", strength: 82 },
  { name: "all of it", color: "--c1" },
];

const share = (value: number | null, max: number): number =>
  value === null ? NO_DATA : max > 0 ? (value / max) * 100 : 0;

interface Row {
  label: string;
  max: number;
  values: Values;
}

const said = (value: number | null | undefined, max: number): string =>
  value === null || value === undefined
    ? "no data"
    : `${number(value)} of ${number(max)} MW (${number(share(value, max))}%)`;

function fuelSpec(fuel: Plant["fuel"], rows: Row[], days: string[], zoom: [number, number], first: boolean): Spec {
  return {
    title: `${FUEL_NAMES[fuel]} plants`,
    unit: "available share of each plant's highest value",
    note: "One row per plant and one column per delivery day.",
    height: 22 * rows.length + (first ? 90 : 50),
    slider: first,
    group: "plants",
    zoom,
    axis: dayAxis(days, (i) => ({
      title: dayLong(days[i] ?? ""),
      rows: rows.map((row) => ({ name: row.label, value: said(row.values[i], row.max) })),
    })),
    option: () => ({
      grid: { left: 150 },
      tooltip: {
        trigger: "item",
        formatter: (hovered: unknown) => {
          const [i, k] = (hovered as { value: [number, number, number] }).value;
          const row = rows[k];
          return h(
            "div",
            { class: "tip" },
            h("p", {}, dayLong(days[i] ?? "")),
            h("dl", {}, h("div", {}, h("dt", {}, row?.label ?? ""), h("dd", {}, said(row?.values[i], row?.max ?? 0)))),
          );
        },
      },
      yAxis: {
        type: "category",
        data: rows.map((row) => row.label),
        inverse: true,
        axisLabel: { interval: 0, width: 140, overflow: "truncate" },
        splitLine: { show: false },
      },
      visualMap: { type: "piecewise", show: false, dimension: 2, pieces: pieces(LEVELS) },
      series: [
        {
          type: "heatmap",
          progressive: 0,
          data: rows.flatMap((row, k) => row.values.map((v, i) => [i, k, share(v, row.max)])),
        },
      ],
    }),
  };
}

/** The plants of each fuel on every day from the first of the file to the last. */
function byFuel({ days, plants }: Plants): { days: string[]; fuels: { fuel: Plant["fuel"]; rows: Row[] }[] } {
  const first = days[0];
  const last = days.at(-1);
  const all = first === undefined || last === undefined ? [] : daysBetween([first, last]);
  const where = new Map(days.map((day, i) => [day, i]));
  // The file has the plants in the order in which they are shown.
  const found = Object.values(plants).flatMap((plant) => (plant ? [plant] : []));
  return {
    days: all,
    fuels: PLANT_FUELS.flatMap((fuel) => {
      const rows = found
        .filter((plant) => plant.fuel === fuel)
        .map(({ label, max, values }) => ({
          label,
          max,
          values: all.map((day) => values[where.get(day) ?? -1] ?? null),
        }));
      return rows.length > 0 ? [{ fuel, rows }] : [];
    }),
  };
}

export async function plants(root: HTMLElement): Promise<void> {
  const text = "The capacity that each power plant declared available for each day, as the grid operator ADMIE publishes it.";
  const loaded = await load("plants");
  if (!loaded.ok) {
    root.replaceChildren(intro("Plants", text), flag(loaded.message));
    return;
  }
  const { days, fuels } = byFuel(loaded.data);
  if (days.length === 0 || fuels.length === 0) {
    root.replaceChildren(intro("Plants", text), flag("No plant availability has been published yet."));
    return;
  }
  const zoom: [number, number] = [Math.max(0, days.length - (narrow() ? 31 : 92)), days.length - 1];
  const dates = linkedDates(() => ({ starts: days, ends: days }));
  const panels: Panel[] = fuels.map(({ fuel, rows }, i) => panel(fuelSpec(fuel, rows, days, zoom, i === 0)));
  if (panels[0]) dates.link(panels[0]);
  root.replaceChildren(
    intro("Plants", `${text} From ${dayLong(days[0] ?? "")} to ${dayLong(days.at(-1) ?? "")}.`, dates.element),
    levelKey("Colours of the availability", LEVELS),
    ...panels.map((p) => p.element),
  );
}
