import { drawChart, type Chart } from "./chart.ts";
import {
  load,
  SOURCES,
  type Day,
  type Forecasts,
  type Leaderboard,
  type Loaded,
  type Scores,
  type Status,
} from "./data.ts";
import { h, table } from "./dom.ts";
import {
  athensMoment,
  athensTime,
  athensZonedTime,
  byMae,
  dayName,
  latestFirst,
  notices,
  price,
  QUARTER_MS,
  recentScores,
  SOURCE_NAMES,
} from "./logic.ts";
import "./style.css";

function byId(id: string): HTMLElement {
  const element = document.getElementById(id);
  if (!element) throw new Error(`no element #${id}`);
  return element;
}

/** Fill one section, or say in it why there is nothing to show. */
function section<T>(id: string, loaded: Loaded<T>, render: (data: T) => Node[]): void {
  const content = loaded.ok ? render(loaded.data) : [h("p", { class: "notice" }, loaded.message)];
  byId(id).replaceChildren(...content);
}

const empty = (message: string): Node[] => [h("p", {}, message)];

function forecast({ model, days }: Forecasts): Node[] {
  const ordered = latestFirst(days);
  const latest = ordered[0];
  if (!latest) return empty("No forecast has been published yet.");

  const select = h(
    "select",
    { id: "day" },
    ...ordered.map((d) => h("option", { value: d.day }, dayName(d.day))),
  );
  const view = h("div");
  let redraw: (() => void) | undefined;
  const show = () => {
    redraw = dayView(view, model, ordered.find((d) => d.day === select.value) ?? latest);
  };
  select.addEventListener("change", show);
  // The chart is drawn at the real width, first when the view gets one, then when it changes.
  let width = 0;
  new ResizeObserver(() => {
    if (view.clientWidth === width) return;
    width = view.clientWidth;
    if (redraw) redraw();
    else show();
  }).observe(view);
  return [h("p", {}, h("label", { for: "day" }, "Delivery day "), select), view];
}

/** Show one delivery day in `view` and return a function that redraws its chart. */
function dayView(view: HTMLElement, model: string, day: Day): () => void {
  const times = day.points.map((p) => Date.parse(p.ts));
  const hasActual = day.points.some((p) => p.actual !== undefined);
  const from = athensTime(times[0] ?? 0);
  const to = athensTime((times.at(-1) ?? 0) + QUARTER_MS);
  const label = `Price forecast in EUR/MWh for ${dayName(day.day)}. The table below has the values.`;

  const slider = h("input", {
    type: "range",
    id: "time",
    min: 0,
    max: day.points.length - 1,
    value: 0,
  });
  const readout = h("output", { for: "time" });
  const holder = h("div", { class: "chart" });
  let chart: Chart | undefined;

  const move = (index: number) => {
    const point = day.points[index];
    if (!point) return;
    slider.value = String(index);
    const actual = point.actual === undefined ? "" : `, actual ${price(point.actual)}`;
    const text =
      `${athensZonedTime(times[index] ?? 0)}: forecast ${price(point.p50)}, ` +
      `band ${price(point.p10)} to ${price(point.p90)}${actual} EUR/MWh`;
    readout.value = text;
    slider.setAttribute("aria-valuetext", text);
    chart?.mark(index);
  };
  const draw = () => {
    const drawn = drawChart(day, view.clientWidth, label);
    chart = drawn;
    const point = (event: PointerEvent) => {
      move(drawn.indexAt(event.clientX - drawn.svg.getBoundingClientRect().left));
    };
    drawn.svg.addEventListener("pointermove", point);
    drawn.svg.addEventListener("pointerdown", point);
    holder.replaceChildren(drawn.svg);
    move(Number(slider.value));
  };
  slider.addEventListener("input", () => {
    move(Number(slider.value));
  });

  const legend = h(
    "ul",
    { class: "legend" },
    h("li", { class: "key-forecast" }, "Forecast (P50)"),
    h("li", { class: "key-band" }, "P10-P90 band"),
    ...(hasActual ? [h("li", { class: "key-actual" }, "Actual price")] : []),
  );
  const header = ["Time (Athens)", "P10", "Forecast (P50)", "P90"];
  view.replaceChildren(
    h(
      "p",
      {},
      `Prices in EUR/MWh. Times are Europe/Athens: this market day runs from ${from} to ${to} ` +
        `the next day. Issued ${athensMoment(day.issued_at)} by the model ${model}.`,
    ),
    ...(day.fallback
      ? [
          h(
            "p",
            { class: "notice" },
            "Fallback forecast: the model could not run for this day, so a simple rule made it.",
          ),
        ]
      : []),
    ...(hasActual ? [] : [h("p", {}, "No actual prices are shown for this day.")]),
    legend,
    holder,
    h("p", { class: "slider" }, h("label", { for: "time" }, "Time of day"), slider, readout),
    h(
      "details",
      {},
      h("summary", {}, "Show the values as a table"),
      table(
        `Values for ${dayName(day.day)}, EUR/MWh`,
        hasActual ? [...header, "Actual"] : header,
        day.points.map((p, i) => [
          athensZonedTime(times[i] ?? 0),
          price(p.p10),
          price(p.p50),
          price(p.p90),
          ...(hasActual ? [p.actual === undefined ? "none" : price(p.actual)] : []),
        ]),
      ),
    ),
  );
  draw();
  return draw;
}

function scores({ scores }: Scores): Node[] {
  if (scores.length === 0) return empty("No day has been scored yet.");
  return [
    table(
      "Scores of the most recent delivery days, prices in EUR/MWh",
      ["Day", "Model", "MAE", "rMAE", "Pinball loss", "Coverage", "Fallback"],
      recentScores(scores).map((row) => [
        row.day,
        row.model,
        price(row.mae),
        row.rmae === null ? "none" : row.rmae.toFixed(2),
        price(row.pinball_loss),
        `${row.coverage.toFixed(0)}%`,
        row.fallback ? "yes" : "no",
      ]),
    ),
  ];
}

function leaderboard({ window, rows }: Leaderboard): Node[] {
  if (rows.length === 0) return empty("No backtest has been published yet.");
  return [
    h(
      "p",
      {},
      `Backtest from ${window.start} up to, not including, ${window.end} (${window.scope}). ` +
        "Best MAE first.",
    ),
    table(
      "Backtest leaderboard, prices in EUR/MWh",
      ["Model", "Days", "MAE", "rMAE", "Pinball loss", "Coverage"],
      byMae(rows).map((row) => [
        row.model,
        String(row.days),
        price(row.mae),
        row.rmae.toFixed(2),
        price(row.pinball_loss),
        `${row.coverage.toFixed(1)}%`,
      ]),
    ),
  ];
}

const moment = (iso: string | null): string => (iso === null ? "never" : athensMoment(iso));

function dataStatus(status: Status): Node[] {
  const entries: [string, string][] = [
    ...SOURCES.map((source): [string, string] => [
      `Last ${SOURCE_NAMES[source]} update`,
      moment(status.sources[source].last_ingest_at),
    ]),
    ["Last forecast", moment(status.last_forecast_at)],
    ["Recent fallback days", status.fallback_days.map(dayName).join("; ") || "none"],
  ];
  return [
    h("p", {}, "Times are Europe/Athens."),
    h("dl", {}, ...entries.flatMap(([term, value]) => [h("dt", {}, term), h("dd", {}, value)])),
  ];
}

// Each file loads and renders on its own, so one bad file leaves the other sections working.
void load("forecasts").then((loaded) => {
  section("forecast", loaded, forecast);
});
void load("scores").then((loaded) => {
  section("scores", loaded, scores);
});
void load("leaderboard").then((loaded) => {
  section("leaderboard", loaded, leaderboard);
});
void load("status").then((loaded) => {
  section("status", loaded, dataStatus);
  if (loaded.ok) {
    byId("notices").replaceChildren(
      ...notices(loaded.data, Date.now()).map((text) => h("p", { class: "notice" }, text)),
    );
  }
});
