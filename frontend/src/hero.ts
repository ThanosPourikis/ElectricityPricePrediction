// The first screen: day buttons, the headline answer, three figures and the chart.
import { chart } from "./chart.ts";
import type { Day, Forecasts } from "./data.ts";
import { h, table } from "./dom.ts";
import {
  athensMoment,
  athensTime,
  cents,
  clock,
  dayMean,
  dayName,
  dayShort,
  dayWeekday,
  extremeWindows,
  latestFirst,
  modelName,
  price,
  QUARTER_MS,
  relativeDay,
  SAME_PRICE,
  times,
  WINDOW_POINTS,
  type Window,
} from "./logic.ts";

export function hero({ model, days }: Forecasts, now: number): Node[] {
  const ordered = latestFirst(days).reverse();
  const latest = ordered.at(-1);
  if (!latest) return [h("p", { class: "lead" }, "No forecast has been published yet.")];

  const view = h("div");
  let redraw = () => {};
  const buttons = ordered.map((day) => {
    const button = h(
      "button",
      {
        type: "button",
        "data-day": day.day,
        "aria-pressed": "false",
        ...(day.live ? {} : { class: "later" }),
      },
      h("span", {}, relativeDay(day.day, now) ?? dayWeekday(day.day)),
      h("strong", {}, dayShort(day.day)),
      ...(day.fallback ? [h("em", {}, "fallback")] : []),
      ...(day.live ? [] : [h("em", {}, "made later")]),
    );
    button.addEventListener("click", () => {
      show(day);
    });
    return button;
  });
  const bar = h("div", { class: "days", role: "group", "aria-label": "Delivery day" }, ...buttons);
  const show = (day: Day) => {
    for (const button of buttons) {
      button.setAttribute("aria-pressed", String(button.dataset.day === day.day));
    }
    redraw = dayView(view, model, day, now);
  };
  // The chart is drawn at the real width, and again when that changes.
  let width = 0;
  new ResizeObserver(() => {
    if (view.clientWidth === width) return;
    width = view.clientWidth;
    redraw();
  }).observe(view);
  queueMicrotask(() => {
    show(latest);
    // On a narrow screen with many days, start at the newest.
    bar.scrollLeft = bar.scrollWidth;
  });
  return [bar, view];
}

function headline(day: Day): { low: Window; high: Window; flat: boolean; title: HTMLElement } {
  const at = times(day);
  const { low, high, flat } = extremeWindows(day);
  const range = (w: Window) => {
    const from = clock(at, at[w.start] ?? 0);
    return `${from} to ${clock(at, (at[w.start + w.count - 1] ?? 0) + QUARTER_MS)}`;
  };
  const title =
    flat
      ? h("h2", {}, "About the same price all day")
      : h(
          "h2",
          {},
          h("span", {}, "Cheapest ", h("b", {}, range(low)), ","),
          " ",
          h("span", {}, "most expensive ", h("b", {}, range(high))),
        );
  return { low, high, flat, title };
}

function figure(label: string, value: number, note: string): HTMLElement {
  return h(
    "div",
    {},
    h("dt", {}, label),
    h("dd", {}, h("strong", {}, cents(value)), h("span", {}, " c/kWh")),
    h("dd", { class: "note" }, note),
  );
}

/** Show one delivery day in `view` and return a function that redraws its chart. */
function dayView(view: HTMLElement, model: string, day: Day, now: number): () => void {
  const at = times(day);
  const hasActual = day.points.some((p) => p.actual !== undefined);
  const { low, high, flat, title } = headline(day);
  const hours = (w: Window) => (w.count > WINDOW_POINTS ? "hours" : "hour");
  const marked = low.count > WINDOW_POINTS || high.count > WINDOW_POINTS ? "hours" : "hour";
  const relative = relativeDay(day.day, now);
  const when = relative ? `${relative.toLowerCase()}, ${dayName(day.day)}` : dayName(day.day);
  const graph = chart(day);
  const eur = (value: number) => `${price(value)} EUR/MWh`;
  const header = ["Time (Athens)", "P10", "Forecast (P50)", "P90"];

  view.replaceChildren(
    h(
      "div",
      { class: "top" },
      h(
        "div",
        {},
        h("p", { class: "when" }, `Forecast for ${when}`),
        title,
        ...(day.live
          ? []
          : [
              h(
                "p",
                { class: "afterwards" },
                `Made afterwards, with the data known at ${athensTime(day.issued_at)} the day before.`,
              ),
            ]),
        ...(day.fallback
          ? [
              h(
                "p",
                { class: "flag" },
                "Fallback forecast: the model could not run for this day, so a simple rule made it.",
              ),
            ]
          : []),
      ),
      h(
        "dl",
        { class: "figures" },
        // A flat day has no hours to single out.
        ...(flat
          ? []
          : [
              figure(`Cheapest ${hours(low)}`, low.mean, low.mean < 0 ? "below zero" : eur(low.mean)),
              figure(`Most expensive ${hours(high)}`, high.mean, eur(high.mean)),
            ]),
        figure("Day average", dayMean(day), eur(dayMean(day))),
      ),
    ),
    graph.element,
    h(
      "ul",
      { class: "legend" },
      h("li", { class: "key-forecast" }, "Forecast"),
      h("li", { class: "key-band" }, "Likely range (P10-P90)"),
      ...(hasActual ? [h("li", { class: "key-actual" }, "Actual price")] : []),
      ...(flat ? [] : [h("li", { class: "key-window" }, `Cheapest and most expensive ${marked}`)]),
    ),
    h(
      "p",
      { class: "small" },
      "Wholesale price: 100 EUR/MWh is 10 cents per kWh, before network charges, taxes and the " +
        "supplier's margin. " +
        `The cheapest hours are the unbroken stretch of hours within ${SAME_PRICE / 10} c/kWh ` +
        "of the cheapest one, and the most expensive hours likewise. The likely range aims to hold the real price 8 times in 10. Times are " +
        "Athens time, and the market day starts at 01:00. " +
        `Made ${athensMoment(day.made_at)}${day.fallback ? "" : ` by ${modelName(model)}`}, from ` +
        `data known at ${day.live ? athensTime(day.issued_at) : athensMoment(day.issued_at)}.` +
        (hasActual ? "" : " No actual prices are shown for this day."),
    ),
    h(
      "details",
      {},
      h("summary", {}, `All ${day.points.length} quarter-hours as a table`),
      table(
        `Values for ${dayName(day.day)}, EUR/MWh`,
        hasActual ? [...header, "Actual"] : header,
        day.points.map((p, i) => [
          clock(at, at[i] ?? 0),
          price(p.p10),
          price(p.p50),
          price(p.p90),
          ...(hasActual ? [p.actual === undefined ? "none" : price(p.actual)] : []),
        ]),
      ),
    ),
  );
  graph.draw();
  return graph.draw;
}
