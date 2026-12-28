// The date picker of every view with a time axis: two of the browser's date fields, linked both ways
// with the zoom of a chart. A date is a delivery day written as YYYY-MM-DD; it never goes through
// the browser's own time zone.
import type { Panel } from "../charts/panel.ts";
import { h } from "../dom.ts";
import { clampDates, delivery, positions, type Dates, type Days } from "../logic.ts";

export interface DatePicker {
  element: HTMLElement;
  /** The first and last day that can be chosen. */
  bounds: (first: string, last: string) => void;
  /** Show a range that was chosen elsewhere. */
  show: (dates: Dates) => void;
}

/** `choose` gets a valid range and which of its two dates was set. */
export function datePicker(choose: (dates: Dates, edited: 0 | 1) => void): DatePicker {
  const inputs = ["From", "To"].map(() => h("input", { type: "date" })) as [HTMLInputElement, HTMLInputElement];
  let shown: Dates = ["", ""];
  let bounds: Dates = ["", ""];
  const show = (dates: Dates) => {
    shown = dates;
    for (const [i, input] of inputs.entries()) {
      const date = dates[i] ?? "";
      // Writing the value that is there would move the cursor out of the part being typed.
      if (input.value !== date) input.value = date;
    }
  };
  const asked = (): Dates => [inputs[0].value, inputs[1].value];
  const commit = (edited: 0 | 1) => {
    if (bounds[0] === "") return;
    const dates = clampDates(asked(), edited, shown, bounds);
    const changed = dates[0] !== shown[0] || dates[1] !== shown[1];
    show(dates);
    if (changed) choose(dates, edited);
  };
  for (const [i, input] of inputs.entries()) {
    const edited = i === 0 ? 0 : 1;
    // While a year is typed the field holds years such as 0002: only a valid range is taken at
    // once, and the rest is corrected when the field is left.
    input.addEventListener("change", () => {
      const [from, to] = asked();
      if (from >= bounds[0] && to <= bounds[1] && from !== "" && to !== "" && from <= to) commit(edited);
    });
    input.addEventListener("blur", () => {
      commit(edited);
    });
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") commit(edited);
    });
  }
  return {
    element: h(
      "div",
      { class: "dates", role: "group", "aria-label": "Dates shown" },
      h("label", {}, h("span", {}, "From"), inputs[0]),
      h("label", {}, h("span", {}, "To"), inputs[1]),
    ),
    bounds: (first, last) => {
      bounds = [first, last];
      for (const input of inputs) {
        input.min = first;
        input.max = last;
      }
    },
    show,
  };
}

/** The delivery day of each instant of a time axis. */
export function daysOf(at: readonly number[]): Days {
  const days = at.map((ms) => delivery(ms).day);
  return { starts: days, ends: days };
}

/** A picker for one chart and those linked to it. `days` says which days each position holds. */
export function linkedDates(days: () => Days): { element: HTMLElement; link: (chart: Panel) => void } {
  let chart: Panel | undefined;
  const picker = datePicker((dates) => {
    const [from, to] = positions(days(), dates);
    // The chart says afterwards what it shows, which can be more than was asked for.
    chart?.zoom(from, to);
  });
  return {
    element: picker.element,
    link: (next) => {
      chart = next;
      next.onRange((from, to) => {
        const { starts, ends } = days();
        const [first, last] = [starts[0], ends.at(-1)];
        const [start, end] = [starts[from], ends[to]];
        if (first === undefined || last === undefined || start === undefined || end === undefined) return;
        picker.bounds(first, last);
        picker.show([start, end]);
      });
    },
  };
}
