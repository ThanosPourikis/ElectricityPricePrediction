// How good the forecast has been, and when the data last arrived.
import { max } from "d3-array";

import { SOURCES, type Leaderboard, type Score, type Scores, type Status } from "./data.ts";
import { h, table } from "./dom.ts";
import {
  accuracy,
  athensMoment,
  byMae,
  cents,
  closerThanSimpleRule,
  dayName,
  dayShort,
  modelName,
  price,
  recentScores,
  shownRows,
  SOURCE_NAMES,
} from "./logic.ts";

/** One column per day, oldest first; the value and the day are written on each. */
function columns(label: string, rows: Score[]): HTMLElement {
  const top = max(rows, (row) => row.mae) || 1;
  return h(
    "ol",
    { class: "columns", "aria-label": label },
    ...rows.map((row) => {
      const bar = h("i");
      bar.style.height = `${(row.mae / top) * 7}rem`;
      const fallback = row.fallback ? ", fallback day" : "";
      return h(
        "li",
        row.fallback ? { class: "marked" } : {},
        h("span", { class: "hidden" }, `${dayName(row.day)}: ${cents(row.mae)} cents${fallback}`),
        h("b", { "aria-hidden": "true" }, cents(row.mae)),
        h("span", { class: "track", "aria-hidden": "true" }, bar),
        h("span", { "aria-hidden": "true" }, String(Number(row.day.slice(8)))),
      );
    }),
  );
}

interface Bar {
  label: string;
  value: number;
  tag?: string;
  marked?: boolean;
}

/** Horizontal bars with their values as text; the length is only the picture of the number. */
function bars(label: string, rows: Bar[]): HTMLElement {
  const top = max(rows, (row) => row.value) || 1;
  return h(
    "ul",
    { class: "bars", "aria-label": label },
    ...rows.map((row) => {
      const bar = h("i", { "aria-hidden": "true" });
      bar.style.width = `${(row.value / top) * 100}%`;
      return h(
        "li",
        row.marked ? { class: "marked" } : {},
        h("span", {}, row.label, ...(row.tag ? [h("em", {}, row.tag)] : [])),
        h("span", { class: "track" }, bar),
        h("strong", {}, `${cents(row.value)} c/kWh`),
      );
    }),
  );
}

export function recentRecord({ scores }: Scores, model: string | undefined): Node[] {
  const record = accuracy(scores, model);
  if (!record) {
    return [
      h("p", { class: "lead" }, "Live scores start after the first scored day."),
      h(
        "p",
        {},
        "A day is scored once its real prices are published. Until then, the tests on past days " +
          "show how good the forecast is.",
      ),
    ];
  }
  const n = record.days.length;
  const oldest = [...record.days].reverse();
  return [
    h(
      "p",
      { class: "lead" },
      `Over the last ${n === 1 ? "scored day" : `${n} scored days`}, the forecast missed the ` +
        "real price by ",
      h("b", {}, `${cents(record.mae)} c/kWh`),
      " on average.",
    ),
    h(
      "p",
      {},
      `The real price fell inside the likely range ${record.coverage.toFixed(0)}% of the time ` +
        "(the aim is 80%).",
    ),
    h("h3", {}, "Average miss each day, in cents per kWh"),
    columns(`Average miss by day of ${modelName(record.model)}`, oldest),
    h(
      "p",
      { class: "range" },
      `${dayShort(oldest[0]?.day ?? "")} to ${dayShort(oldest.at(-1)?.day ?? "")}.` +
        (oldest.some((s) => s.fallback) ? " Striped: a fallback day." : ""),
    ),
    h(
      "details",
      {},
      h("summary", {}, "Exact daily scores and what they mean"),
      h(
        "p",
        {},
        "MAE (mean absolute error) is the average miss: lower is better. rMAE is the MAE divided " +
          "by that of a simple rule that repeats an earlier day's price: below 1 beats the rule. " +
          "Pinball loss scores the two edges of the likely range: lower is better. Coverage is " +
          "the share of prices inside that range.",
      ),
      table(
        "Daily scores, prices in EUR/MWh",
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
    ),
  ];
}

export function leaderboard({ window, rows }: Leaderboard, model: string | undefined): Node[] {
  const sorted = byMae(rows);
  const [best] = sorted;
  if (!best) return [h("p", {}, "No backtest has been published yet.")];
  // The model behind the forecast, or the best one if that is not known or not listed.
  const used = sorted.find((row) => row.model === model);
  const subject = used ?? best;
  const closer = closerThanSimpleRule(rows, subject);
  return [
    h(
      "p",
      { class: "lead" },
      `In tests on past days, ${used ? "the model behind this forecast" : modelName(subject.model)} ` +
        "missed the real price by ",
      h("b", {}, `${cents(subject.mae)} c/kWh`),
      " on average" +
        (closer
          ? `, about ${closer}% closer than a simple rule that repeats an earlier day's price.`
          : "."),
    ),
    h(
      "p",
      {},
      `Tested from ${window.start} up to, not including, ${window.end} (${window.scope}). ` +
        "Shorter is better.",
    ),
    bars(
      "Average miss by model, cents per kWh",
      shownRows(rows, model).map((row) => ({
        label: modelName(row.model),
        value: row.mae,
        ...(row === used ? { tag: "used above", marked: true } : {}),
      })),
    ),
    h(
      "details",
      {},
      h("summary", {}, `Exact results of all ${rows.length} models`),
      table(
        "Backtest leaderboard, prices in EUR/MWh",
        ["Model", "Days", "MAE", "rMAE", "Pinball loss", "Coverage"],
        sorted.map((row) => [
          row.model,
          String(row.days),
          price(row.mae),
          row.rmae.toFixed(2),
          price(row.pinball_loss),
          `${row.coverage.toFixed(1)}%`,
        ]),
      ),
    ),
  ];
}

const moment = (iso: string | null): string => (iso === null ? "never" : athensMoment(iso));

export function dataStatus(status: Status): Node[] {
  const entries: [string, string | null][] = [
    ...SOURCES.map((source): [string, string | null] => [
      SOURCE_NAMES[source],
      status.sources[source].last_ingest_at,
    ]),
    ["Forecast", status.last_forecast_at],
  ];
  return [
    h(
      "dl",
      {},
      ...entries.map(([term, iso]) => h("div", {}, h("dt", {}, term), h("dd", {}, moment(iso)))),
    ),
    h(
      "p",
      {},
      `Athens time. Recent fallback days: ${status.fallback_days.map(dayName).join("; ") || "none"}.`,
    ),
  ];
}
