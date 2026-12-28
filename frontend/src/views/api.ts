// The data files of the site, for a reader who wants to use them. The fields are read from the
// JSON Schemas of the files, so this page cannot fall behind them.
import leaderboardUrl from "../../../schemas/leaderboard.schema.json?url&no-inline";
import liveIndexUrl from "../../../schemas/live-index.schema.json?url&no-inline";
import liveUrl from "../../../schemas/live.schema.json?url&no-inline";
import marketDailyUrl from "../../../schemas/market-daily.schema.json?url&no-inline";
import marketMonthsUrl from "../../../schemas/market-months.schema.json?url&no-inline";
import marketRecentUrl from "../../../schemas/market-recent.schema.json?url&no-inline";
import modelErrorsUrl from "../../../schemas/model-errors.schema.json?url&no-inline";
import modelUrl from "../../../schemas/model.schema.json?url&no-inline";
import modelsIndexUrl from "../../../schemas/models-index.schema.json?url&no-inline";
import plantsUrl from "../../../schemas/plants.schema.json?url&no-inline";
import scoresUrl from "../../../schemas/scores.schema.json?url&no-inline";
import statusUrl from "../../../schemas/status.schema.json?url&no-inline";
import { load, schemas } from "../data.ts";
import { h, table } from "../dom.ts";
import { fieldsOf, type SchemaNode } from "../fields.ts";
import { intro } from "./parts.ts";

interface File {
  name: string;
  schema: keyof typeof schemas;
  url: string;
  units: string;
  /** The file of the example, where the name holds a model, a year or a month. */
  example?: string;
}

const PRICES = "Prices in EUR/MWh.";

async function files(): Promise<File[]> {
  const [months, index, liveIndex] = await Promise.all([
    load("market-months"),
    load("models-index"),
    load("live-index"),
  ]);
  const [liveModel, liveEntry] = (liveIndex.ok ? Object.entries(liveIndex.data.models)[0] : undefined) ?? [];
  const liveExample = `live-${liveModel ?? "average_full"}-${liveEntry?.years.at(-1) ?? 2026}.json`;
  const month = (months.ok ? months.data.months.at(-1) : undefined) ?? "2026-01";
  const [model, entry] = (index.ok ? Object.entries(index.data.models)[0] : undefined) ?? [];
  const example = `model-${model ?? "lear"}-${entry?.years.at(-1) ?? 2026}.json`;
  const series = "Each series names its unit: EUR/MWh for prices, MW for power, and the units of the weather.";
  return [
    { name: "live-index.json", schema: "live-index", url: liveIndexUrl, units: "Delivery days." },
    { name: "live-<name>-<year>.json", schema: "live", url: liveUrl, units: PRICES, example: liveExample },
    { name: "scores.json", schema: "scores", url: scoresUrl, units: "Errors in EUR/MWh, coverage in percent." },
    { name: "status.json", schema: "status", url: statusUrl, units: "Times only." },
    { name: "market-recent.json", schema: "market-recent", url: marketRecentUrl, units: series },
    { name: "market-months.json", schema: "market-months", url: marketMonthsUrl, units: "Months of delivery days." },
    { name: "market-YYYY-MM.json", schema: "market-recent", url: marketRecentUrl, units: series, example: `market-${month}.json` },
    { name: "market-daily.json", schema: "market-daily", url: marketDailyUrl, units: "Prices in EUR/MWh, power in MW." },
    { name: "plants.json", schema: "plants", url: plantsUrl, units: "MW per delivery day." },
    { name: "models-index.json", schema: "models-index", url: modelsIndexUrl, units: "Delivery days." },
    { name: "model-<name>-<year>.json", schema: "model", url: modelUrl, units: PRICES, example },
    { name: "leaderboard.json", schema: "leaderboard", url: leaderboardUrl, units: "Errors in EUR/MWh, coverage in percent." },
    { name: "model-errors.json", schema: "model-errors", url: modelErrorsUrl, units: "Errors in EUR/MWh, coverage in percent, Athens hours." },
  ];
}

/** Whether the export has a file: it can leave some out. */
async function published(file: string): Promise<boolean> {
  try {
    return (await fetch(`data/${file}`, { method: "HEAD", cache: "no-cache" })).ok;
  } catch (error) {
    console.warn(`asking for ${file} failed`, error);
    return false;
  }
}

function section(file: File, there: boolean): HTMLElement {
  const schema = schemas[file.schema] as SchemaNode;
  const name = file.example ?? file.name;
  const address = new URL(`data/${name}`, location.href);
  address.hash = "";
  return h(
    "section",
    { class: "file" },
    h("h2", {}, file.name),
    h("p", {}, schema.title ?? ""),
    h(
      "dl",
      {},
      h("dt", {}, "Units"),
      h("dd", {}, file.units),
      h("dt", {}, "Example"),
      h("dd", {}, h("a", { href: `data/${name}` }, address.href), there ? "" : " (not published here)"),
      h("dt", {}, "Schema"),
      h("dd", {}, h("a", { href: file.url }, `JSON Schema of ${file.name}`)),
    ),
    h(
      "details",
      {},
      h("summary", {}, `Fields of ${file.name}`),
      table(
        `Fields of ${file.name}`,
        ["Field", "Type", "Present", "Meaning"],
        fieldsOf(schema).map((f) => [f.name, f.type, f.required ? "always" : "not always", f.about]),
      ),
    ),
  );
}

export async function api(root: HTMLElement): Promise<void> {
  const list = await files();
  const there = await Promise.all(list.map((file) => published(file.example ?? file.name)));
  root.replaceChildren(
    intro("API", "Every chart of this site is drawn from these JSON files. You can read them too."),
    h(
      "ul",
      { class: "rules" },
      h("li", {}, "Fetch a file with a plain GET request. There is no key. The files are replaced after each run."),
      h("li", {}, "Times are in UTC and end in Z."),
      h(
        "li",
        {},
        "A day is a delivery day of the market, which is a day in Brussels. It starts at 01:00 in Athens " +
          "(22:00 UTC in summer, 23:00 UTC in winter). The clock changes give days of 23 and 25 hours.",
      ),
      h("li", {}, "A null is a value that is missing, which is not zero."),
      h(
        "li",
        {},
        "A file or a field with market prices is there only where the export is allowed to include the data " +
          "of the Greek power exchange (HEnEx).",
      ),
    ),
    ...list.map((file, i) => section(file, there[i] ?? false)),
  );
}
