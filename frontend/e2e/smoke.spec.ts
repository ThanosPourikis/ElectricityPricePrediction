// The page as the web image serves it, at desktop and phone width.
import { readFileSync } from "node:fs";

import { AxeBuilder } from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

// Just after the fixtures were generated, so their data is not stale.
const NOW = new Date("2026-10-27T09:00:00Z");

const VIEWS = [
  { view: "forecast", charts: 3 },
  { view: "prices", charts: 4 },
  { view: "mix", charts: 4 },
  { view: "inputs", charts: 11 },
  { view: "drivers", charts: 2 },
  { view: "models", charts: 5 },
  { view: "plants", charts: 3 },
];

function problems(page: Page): string[] {
  const found: string[] = [];
  page.on("pageerror", (error) => found.push(error.message));
  page.on("console", (message) => {
    if (["error", "warning"].includes(message.type())) found.push(message.text());
  });
  return found;
}

const noSidewaysScroll = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);

async function open(page: Page, view: string, charts: number): Promise<void> {
  await page.goto(`/#/${view}`);
  await expect(page.locator(".panel")).toHaveCount(charts);
  // A heatmap has a second canvas, so count the charts that have one.
  await expect(page.locator(".panel:has(canvas)")).toHaveCount(charts);
}

interface Series {
  series: Record<string, unknown>;
}

const fixture = (name: string): unknown => JSON.parse(readFileSync(`fixtures/${name}.json`, "utf8"));

const dates = (page: Page) => page.getByRole("group", { name: "Dates shown" });
const from = (page: Page) => dates(page).getByLabel("From");
const to = (page: Page) => dates(page).getByLabel("To");

/** Choose one delivery day in the two date fields. */
async function pickDay(page: Page, day: string): Promise<void> {
  await from(page).fill(day);
  await to(page).fill(day);
  await to(page).blur();
  await expect(from(page)).toHaveValue(day);
  await expect(to(page)).toHaveValue(day);
}

interface Live {
  days: { day: string; live: boolean }[];
  start: string;
  p10: (number | null)[];
  p50: (number | null)[];
  p90: (number | null)[];
  actual?: (number | null)[];
}

const priced = (name: string): Live => fixture(name) as Live;

/** An export without the data of the power exchange: no prices, volumes, borders or actuals. */
async function withoutMarket(page: Page): Promise<void> {
  await page.route("**/data/market-daily.json", (route) => route.fulfill({ status: 404 }));
  await page.route("**/data/market-20*.json", (route) => {
    const name = /market-[\d-]+/.exec(route.request().url())?.[0] ?? "";
    const month = fixture(name) as Series;
    const kept = Object.entries(month.series).filter(([id]) => !id.startsWith("henex."));
    return route.fulfill({ json: { ...month, series: Object.fromEntries(kept) } });
  });
  await page.route(/data\/model-\w+-\d{4}\.json$/, (route) => {
    const name = /model-\w+-\d+/.exec(route.request().url())?.[0] ?? "";
    const rest = fixture(name) as Record<string, unknown>;
    delete rest.actual;
    return route.fulfill({ json: rest });
  });
  // Without the prices there are no actual prices, no fallback days and no simple rules.
  await page.route("**/data/live-index.json", (route) => {
    const index = fixture("live-index") as { models: Record<string, unknown> };
    delete index.models.epf_naive;
    return route.fulfill({ json: index });
  });
  await page.route(/data\/live-\w+-\d{4}\.json$/, (route) => {
    const file = priced(/live-\w+-\d+/.exec(route.request().url())?.[0] ?? "");
    delete file.actual;
    return route.fulfill({ json: file });
  });
}

test.beforeEach(async ({ page }) => {
  await page.clock.setFixedTime(NOW);
  await page.addInitScript(() => {
    document.addEventListener("securitypolicyviolation", (event) => {
      console.error(`CSP violation: ${event.violatedDirective} ${event.blockedURI}`);
    });
  });
});

for (const { view, charts } of VIEWS) {
  test(`shows ${view} without console or CSP errors, each chart with a table`, async ({ page, baseURL }) => {
    const found = problems(page);
    const requests: string[] = [];
    page.on("request", (request) => requests.push(request.url()));
    await open(page, view, charts);
    await expect(page.locator(".flag")).toHaveCount(0);
    await expect(page.locator(`nav a[href="#/${view}"]`)).toHaveAttribute("aria-current", "page");
    for (let i = 0; i < charts; i++) {
      const panel = page.locator(".panel").nth(i);
      await panel.locator("summary").click();
      await expect(panel.locator("tbody tr").first()).toBeVisible();
    }
    expect(await noSidewaysScroll(page)).toBe(true);
    expect(requests.filter((url) => !url.startsWith(`${baseURL ?? ""}/`))).toEqual([]);
    expect(found).toEqual([]);
  });

  for (const scheme of ["light", "dark"] as const) {
    test(`has no axe violation on ${view} in ${scheme} mode`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme, reducedMotion: "reduce" });
      await open(page, view, charts);
      await page.locator(".panel summary").first().click();
      const { violations } = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
        .analyze();
      expect(violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join()}`)).toEqual([]);
    });
  }
}

const PUBLIC = [
  { view: "forecast", charts: 3, says: "The real prices are not shown here" },
  { view: "prices", charts: 1, says: "Market prices are not shown here" },
  { view: "mix", charts: 1, says: "are not shown here" },
  { view: "inputs", charts: 10, says: "Market prices and volumes are not shown here" },
  { view: "drivers", charts: 2, says: "use our forecast price instead" },
  { view: "models", charts: 4, says: "The real prices are not shown here" },
];

for (const { view, charts, says } of PUBLIC) {
  test(`works on ${view} without the market data, and says what is missing`, async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await withoutMarket(page);
    await open(page, view, charts);
    await expect(page.locator(".flag")).toContainText(says);
    await expect(page.locator(".legend")).not.toContainText(["Real price"]);
    expect(errors).toEqual([]);
  });
}

// The holdout rule (DEC-021): a forecast made afterwards is never drawn next to the real price.

/** Every day that was not forecast in advance gets a forecast that no price comes near. */
async function marked(page: Page): Promise<void> {
  await page.route("**/data/live-average_full-2026.json", (route) => {
    const file = priced("live-average_full-2026");
    const made = new Set(file.days.filter((d) => d.live).map((d) => d.day));
    // A delivery day starts at 22:00 or 23:00 UTC of the day before.
    const dayOf = (i: number) => new Date(Date.parse(file.start) + i * 900_000 + 2 * 3_600_000).toISOString().slice(0, 10);
    for (const [i, value] of file.p50.entries()) {
      if (value === null || made.has(dayOf(i))) continue;
      [file.p10[i], file.p50[i], file.p90[i]] = [7777, 8888, 9999];
    }
    return route.fulfill({ json: file });
  });
}

const NEVER = /7,777|8,888|9,999/;

test("never draws the forecast of a day that was not forecast in advance", async ({ page }) => {
  await marked(page);
  await open(page, "forecast", 3);
  await pickDay(page, "2026-10-21");
  await expect(page.locator(".chosen")).toContainText("real price only");
  await expect(page.locator("#made")).toContainText("Real price only");
  await expect(page.locator(".figures")).not.toContainText("Width of the likely range");
  await expect(page.locator(".figures")).not.toContainText("Missed");
  const chart = page.locator(".panel").first();
  await chart.locator("summary").click();
  await expect(chart.locator("tbody tr")).toHaveCount(96);
  await expect(chart.locator("tbody tr").first()).toContainText("not shown");
  await expect(chart.locator("thead")).toContainText("Real price");
  await page.getByRole("button", { name: "All days" }).click();
  await expect(page.locator(".view")).not.toContainText(NEVER);
  // The vertical axis would reach the marked values if they were drawn.
  await chart.getByRole("slider").focus();
  await page.keyboard.press("Home");
  await expect(chart.getByRole("slider")).not.toHaveAttribute("aria-valuetext", NEVER);
});

test("draws forecasts made afterwards where no real price is shown", async ({ page }) => {
  await withoutMarket(page);
  await marked(page);
  await open(page, "forecast", 3);
  await pickDay(page, "2026-10-21");
  await expect(page.locator(".chosen")).toContainText("made later");
  const chart = page.locator(".panel").first();
  await chart.locator("summary").click();
  await expect(chart.locator("tbody tr").first()).toContainText("8,888");
});

test("shows the forecast and the real price of a day forecast in advance", async ({ page }) => {
  await open(page, "forecast", 3);
  await pickDay(page, "2026-10-27");
  const legend = page.locator(".legend").first();
  await expect(legend).toContainText("Real price");
  await expect(legend).toContainText("Average of Chronos-2 and TabPFN-2");
  await expect(legend).toContainText("Likely range");
  await expect(page.locator(".view")).toContainText("Missed the real price by");
  // The price of the newest day is not out yet.
  await page.getByRole("button", { name: "Next day" }).click();
  await expect(page.getByRole("button", { name: "Next day" })).toBeDisabled();
  await expect(page.locator("#made")).toContainText("not published yet");
  await expect(page.locator(".figures")).not.toContainText("Missed");
});

const chip = (page: Page, name: string) => page.locator(".chips").getByRole("button", { name, exact: true });
const AVERAGE = "Average of Chronos-2 and TabPFN-2";

/** Choose a range in the two date fields. */
async function pickRange(page: Page, first: string, last: string): Promise<void> {
  await from(page).fill(first);
  await to(page).fill(last);
  await to(page).blur();
}

test("starts with the latest days and the model of the daily forecast, and loads no other file", async ({ page }) => {
  const files: string[] = [];
  page.on("request", (request) => {
    const name = /data\/(model-\w+-\d+|live-\w+-\d+|market-\d{4}-\d{2})\.json/.exec(request.url())?.[1];
    if (name) files.push(name);
  });
  await open(page, "forecast", 3);
  await expect(page.locator('.chips [aria-pressed="true"]')).toHaveText([AVERAGE]);
  await expect(to(page)).toHaveValue("2026-10-28");
  await expect(page.locator(".chosen")).toContainText("live forecast");
  // The last month says where the data ends.
  expect(files.sort()).toEqual(["live-average_full-2026", "market-2026-10"]);
});

test("loads the months and model years that a range needs", async ({ page }) => {
  const found = problems(page);
  const files: string[] = [];
  page.on("request", (request) => {
    const name = /data\/(model-\w+-\d+)\.json/.exec(request.url())?.[1];
    if (name) files.push(name);
  });
  await open(page, "forecast", 3);
  await pickRange(page, "2026-06-29", "2026-06-30");
  const legend = page.locator(".legend").first();
  await expect(legend).toContainText(AVERAGE);
  await expect(legend).toContainText("Likely range");
  await expect(page.locator(".chosen")).toContainText("Mon, 29 Jun 2026 to Tue, 30 Jun 2026");
  await chip(page, "Simple rule (EPF naive)").click();
  await expect(legend).toContainText("Simple rule (EPF naive)");
  await expect(legend).not.toContainText("Likely range");
  expect(files.sort()).toEqual(["model-average_full-2026", "model-epf_naive-2026"]);
  const chart = page.locator(".panel").first();
  await chart.locator("summary").click();
  await expect(chart.locator("tbody tr").first()).toContainText("(backtest)");
  await page.getByRole("button", { name: "Latest", exact: true }).click();
  await expect(to(page)).toHaveValue("2026-10-28");
  await expect(chart.locator("tbody tr").first()).toContainText("(live forecast)");
  expect(found).toEqual([]);
});

test("says that a day of the backtest was not a live forecast", async ({ page }) => {
  await open(page, "forecast", 3);
  await pickDay(page, "2026-06-29");
  await expect(page.locator(".chosen")).toContainText("backtest, not a live forecast");
  await expect(page.locator("#made")).toContainText("not a forecast that was made at the time");
});

test("says why a chosen model has nothing, and marks what a model may have seen", async ({ page }) => {
  await open(page, "forecast", 3);
  await pickDay(page, "2025-10-30");
  const why = page.locator(".note.why");
  await expect(why).toContainText([`${AVERAGE}: its forecasts start on Mon, 29 Jun 2026.`]);
  await expect(page.locator(".view")).not.toContainText("may have seen those prices");
  await chip(page, "Chronos-2").click();
  await expect(page.locator(".view")).toContainText("Chronos-2 may have seen those prices in training");
  await pickDay(page, "2026-10-22");
  await expect(page.locator(".view")).toContainText("Chronos-2: from 1 July 2026 only live forecasts are drawn");
  await expect(page.locator(".view")).not.toContainText("may have seen those prices");
  // The fixtures have no market data of August, so the chart moves to the nearest day that has.
  await pickRange(page, "2026-08-15", "2026-08-15");
  await expect(page.locator(".view")).toContainText("only live forecasts are drawn");
});

test("draws daily values where a range is too long for 15 minutes", async ({ page }) => {
  const found = problems(page);
  await open(page, "forecast", 3);
  await page.getByRole("button", { name: "All days" }).click();
  await expect(from(page)).toHaveValue("2025-10-01");
  const chart = page.locator(".panel").first();
  await expect(chart.locator(".note").first()).toContainText("more than the 92");
  // The load and renewables have no daily values.
  await expect(page.locator(".panel:visible")).toHaveCount(2);
  await expect(page.locator(".figures")).toContainText("Highest day average");
  await chart.locator("summary").click();
  await expect(chart.locator("tbody tr").first()).toContainText("1 Oct");
  await page.getByRole("button", { name: "Latest", exact: true }).click();
  await expect(page.locator(".panel:visible")).toHaveCount(3);
  await expect(chart.locator(".note").first()).not.toContainText("more than the 92");
  expect(found).toEqual([]);
});

test("draws every model's live forecast, each with its own range and its own words", async ({ page }) => {
  const found = problems(page);
  await open(page, "forecast", 3);
  await pickDay(page, "2026-10-26");
  const made = page.locator("#made");
  await expect(made).toContainText(`by a simple rule, because ${AVERAGE} could not run`);
  await chip(page, "Chronos-2").click();
  await expect(made).toContainText("by Chronos-2.");
  await expect(made).toContainText(`The figures of the day are of ${AVERAGE}.`);
  await expect(page.locator(".legend").first()).toContainText("Chronos-2");
  await chip(page, AVERAGE).click();
  await expect(page.locator(".legend").first()).toContainText("Likely range");
  await expect(made).not.toContainText(AVERAGE);
  await expect(page.locator(".chosen")).toContainText("live forecast");
  await chip(page, "Simple rule (EPF naive)").click();
  await pickDay(page, "2026-10-22");
  await expect(page.locator(".note.why")).toContainText(["Chronos-2: from 1 July 2026 only live forecasts are drawn"]);
  expect(found).toEqual([]);
});

test("compares the models on the live days that all of them were scored on", async ({ page }) => {
  await open(page, "forecast", 3);
  const chart = page.locator(".panel").filter({ hasText: "Live scores" });
  await expect(chart.locator(".legend")).toContainText(AVERAGE);
  await chip(page, "Chronos-2").click();
  await expect(chart.locator(".legend")).toContainText("Chronos-2");
  const ranking = page.locator(".live-ranking");
  await expect(ranking).toContainText("Over the 2 days on which all 4 models were scored");
  await expect(ranking.locator("tbody tr")).toHaveCount(4);
  await expect(ranking.locator("tbody tr").first()).toContainText("Chronos-2");
  await expect(ranking).not.toContainText("proves nothing");
  await expect(ranking).toContainText("not the backtest ranking");
  await page.route("**/data/scores.json", (route) => {
    const file = fixture("scores") as { scores: { day: string }[] };
    return route.fulfill({ json: { ...file, scores: file.scores.filter((s) => s.day === "2026-10-27") } });
  });
  await page.reload();
  await expect(ranking).toContainText("Over the 1 day");
  await expect(ranking).toContainText("One day proves nothing");
});

test("leads from the models to their forecasts over the same days", async ({ page }) => {
  await open(page, "models", 5);
  await page.getByRole("link", { name: "against the real price" }).click();
  await expect(page).toHaveURL(/#\/forecast\/2026-01-01\/2026-06-30$/);
  await expect(page.locator(".chosen")).toContainText("Thu, 1 Jan 2026 to Tue, 30 Jun 2026");
});

test("gives RMSE and R2 beside the average miss, with what they mean", async ({ page }) => {
  await open(page, "models", 5);
  const table = page.locator(".ranking table");
  await expect(table.locator("thead")).toContainText("RMSE, EUR/MWh");
  await expect(table.locator("thead")).toContainText("R\u00b2");
  await expect(table.getByRole("row", { name: /Yesterday/ })).toContainText("no data");
  await expect(page.locator(".ranking")).toContainText("a large miss counts for more");
  await expect(page.locator(".ranking")).toContainText("share of the ups and downs");
});

test("shows a plant's day without data as such, not as zero", async ({ page }) => {
  await open(page, "plants", 3);
  await expect(page.getByRole("list", { name: "Colours of the availability" })).toContainText("no data");
  const lignite = page.locator(".panel").first();
  await lignite.locator("summary").click();
  await pickDay(page, "2026-08-30");
  // The stop in the fixtures: zero for one plant, no data for another.
  await expect(lignite.locator("tbody tr")).toContainText(["0 of"]);
  const hydro = page.locator(".panel").nth(2);
  await hydro.locator("summary").click();
  await expect(hydro.locator("tbody tr")).toContainText(["no data"]);
});

test("documents every data file with its fields and schema", async ({ page, request }) => {
  const found = problems(page);
  await page.goto("/#/api");
  await expect(page.locator(".file")).toHaveCount(13);
  const live = page.locator(".file").filter({ has: page.getByRole("heading", { name: "live-<name>-<year>.json" }) });
  await live.locator("summary").click();
  await expect(live.locator("tbody")).toContainText("days[].fallback");
  for (const link of await page.getByRole("link", { name: /^JSON Schema of/ }).all()) {
    const answer = await request.get(new URL((await link.getAttribute("href")) ?? "", page.url()).href);
    expect(answer.status()).toBe(200);
    expect(await answer.json()).toHaveProperty("$schema");
  }
  await expect(page.locator(".file").filter({ hasText: "market-recent.json" }).first()).toContainText(
    "not published here",
  );
  expect(await noSidewaysScroll(page)).toBe(true);
  // The browser logs the answer for the one file that the fixtures leave out.
  expect(found.filter((line) => !line.includes("404"))).toEqual([]);
});

for (const scheme of ["light", "dark"] as const) {
  test(`has no axe violation on the API view and the daily values in ${scheme} mode`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: "reduce" });
    const scan = async () => {
      const { violations } = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
        .analyze();
      expect(violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join()}`)).toEqual([]);
      expect(await noSidewaysScroll(page)).toBe(true);
    };
    await page.goto("/#/api");
    await expect(page.locator(".file")).toHaveCount(13);
    await page.locator(".file summary").first().click();
    await scan();
    await page.goto("/#/forecast/2025-10-01/2026-06-30");
    await expect(page.locator(".panel canvas").first()).toBeVisible();
    await page.locator(".panel summary").first().click();
    await scan();
  });
}

test("reads a chart with the keyboard", async ({ page }) => {
  const found = problems(page);
  await open(page, "forecast", 3);
  await pickDay(page, "2026-10-25");
  const chart = page.getByRole("slider").first();
  await chart.focus();
  await chart.press("Home");
  await expect(chart).toHaveAttribute("aria-valuetext", /01:00.*Real price .*Average of/);
  const first = await chart.getAttribute("aria-valuenow");
  await chart.press("ArrowRight");
  await expect(chart).not.toHaveAttribute("aria-valuenow", first ?? "");
  // The linked chart below shows its own tooltip too.
  await expect(page.locator(".tip").first()).toBeVisible();
  await chart.blur();
  await expect(page.locator(".tip").first()).toBeHidden();
  expect(found).toEqual([]);
});

test("moves all the inputs together", async ({ page }) => {
  await open(page, "inputs", 11);
  const rows = async (i: number) => {
    const panel = page.locator(".panel").nth(i);
    await panel.locator("summary").click();
    await expect(panel.locator("tbody tr").first()).toBeVisible();
    const count = await panel.locator("tbody tr").count();
    await panel.locator("summary").click();
    return count;
  };
  await page.getByRole("button", { name: "2 days" }).click();
  await expect.poll(() => rows(5)).toBe(await rows(0));
  const before = await rows(5);
  await page.getByRole("slider").nth(3).focus();
  await page.keyboard.press("-");
  await expect.poll(() => rows(5)).toBeGreaterThan(before);
  await expect.poll(() => rows(0)).toBe(await rows(5));
});

test("changes what the controls choose", async ({ page }) => {
  const found = problems(page);
  await open(page, "mix", 4);
  for (const name of ["15 minutes", "Week", "Month"]) {
    await page.getByRole("button", { name, exact: true }).click();
  }
  await page.locator(".panel select").selectOption({ label: "Batteries" });
  await expect(page.locator(".panel h2").last()).toContainText("When it runs: Batteries");

  await open(page, "drivers", 2);
  await page.locator(".intro select").selectOption("openmeteo.ecmwf_ifs.athens.temperature_2m");
  await expect(page.locator(".panel h2").first()).toContainText("Temperature, Athens against the price");

  await open(page, "models", 5);
  const chips = page.locator(".chips");
  await chips.getByRole("button", { name: "Simple rule (EPF naive)" }).click();
  await chips.getByRole("button", { name: "LightGBM, all inputs" }).click();
  // One model always stays.
  await chips.getByRole("button", { name: "Average of Chronos-2 and TabPFN-2" }).click();
  await expect(chips.locator('[aria-pressed="true"]')).toHaveCount(1);
  await chips.getByRole("button", { name: "Chronos-2", exact: true }).click();
  await expect(page.locator(".legend").first()).toContainText("Chronos-2");

  await open(page, "prices", 4);
  await page.getByRole("button", { name: "Months", exact: true }).click();
  await page.locator(".panel select").selectOption("05");
  expect(found).toEqual([]);
});

test("draws the clock-change days", async ({ page }) => {
  const found = problems(page);
  await open(page, "forecast", 3);
  const chart = page.locator(".panel").first();
  await chart.locator("summary").click();
  await pickDay(page, "2026-10-25");
  await expect(chart.locator("tbody tr")).toHaveCount(100);
  await page.route("**/data/live-average_full-2026.json", (route) => route.fulfill({ path: "fixtures/live-spring.json" }));
  await page.route("**/data/live-index.json", (route) => {
    const entry = { first_day: "2026-03-29", last_day: "2026-03-29", years: [2026] };
    return route.fulfill({ json: { ...(fixture("live-index") as object), models: { average_full: entry } } });
  });
  await page.reload();
  await pickDay(page, "2026-03-29");
  await chart.locator("summary").click();
  await expect(chart.locator("tbody tr")).toHaveCount(92);
  expect(found).toEqual([]);
});

test("fits 320 px", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  for (const { view, charts } of VIEWS) {
    await open(page, view, charts);
    expect(await noSidewaysScroll(page), view).toBe(true);
  }
});

test("says in one line that the data is old, and calls no day tomorrow", async ({ page }) => {
  await page.clock.setFixedTime(new Date("2026-12-28T09:00:00Z"));
  await page.goto("/");
  await expect(page.locator("#stale")).toContainText("May be out of date");
  await expect(page.locator(".chosen")).not.toContainText("Tomorrow");
});

test("says which file is missing or invalid and keeps the rest", async ({ page }) => {
  await page.route("**/data/scores.json", (route) => route.fulfill({ status: 404 }));
  await page.route("**/data/market-months.json", (route) => route.fulfill({ json: { ts: 1 } }));
  await page.route("**/data/status.json", (route) => route.fulfill({ body: "not json" }));
  await page.goto("/");
  await expect(page.locator(".view")).toContainText("scores.json is not available");
  await expect(page.locator("#status")).toContainText("status.json could not be read");
  await expect(page.locator(".panel canvas")).toHaveCount(1);
  await page.goto("/#/inputs");
  await expect(page.locator(".flag")).toContainText("market-months.json is not in the expected format");
});

// The charts of the views with a time axis, by the name of the view. `last` is the last day chosen:
// two days of quarter-hours, or the seven days of an axis of days.
for (const { view, charts, min, max, first, last, shown } of [
  { view: "forecast", charts: 3, min: "2025-10-01", max: "2026-10-28", first: "2026-10-23", last: "2026-10-24", shown: 192 },
  { view: "inputs", charts: 11, min: "2025-10-01", max: "2026-10-28", first: "2026-10-23", last: "2026-10-24", shown: 192 },
  { view: "prices", charts: 4, min: "2026-01-01", max: "2026-10-27", first: "2026-03-10", last: "2026-03-16", shown: 7 },
  { view: "mix", charts: 4, min: "2026-01-01", max: "2026-10-27", first: "2026-03-10", last: "2026-03-16", shown: 7 },
]) {
  test(`links the dates of ${view} with its zoom, both ways`, async ({ page }) => {
    const found = problems(page);
    await open(page, view, charts);
    await expect(from(page)).toHaveAttribute("min", min);
    await expect(to(page)).toHaveAttribute("max", max);
    const chart = page.locator(".panel").first();
    await chart.locator("summary").click();
    const rows = chart.locator("tbody tr");
    // From the fields to the chart.
    await from(page).fill(first);
    await to(page).fill(last);
    await to(page).blur();
    await expect(from(page)).toHaveValue(first);
    await expect(to(page)).toHaveValue(last);
    await expect(rows).toHaveCount(shown);
    // From the chart to the fields: zoom out with the keyboard.
    await chart.getByRole("slider").focus();
    await page.keyboard.press("-");
    await expect.poll(() => rows.count()).toBeGreaterThan(shown);
    await expect(from(page)).not.toHaveValue(first);
    expect(found).toEqual([]);
  });
}

test("corrects dates to the nearest valid range", async ({ page }) => {
  await open(page, "inputs", 11);
  const chart = page.locator(".panel").first();
  await chart.locator("summary").click();
  await from(page).fill("2020-01-01");
  await from(page).blur();
  // The first day with data, and of that range only as many days as the charts take.
  await expect(page.locator(".view")).toContainText("at most 92 days");
  await from(page).fill("2026-10-27");
  await from(page).blur();
  await to(page).fill("2026-10-22");
  await to(page).blur();
  await expect(from(page)).toHaveValue("2026-10-22");
  await expect(to(page)).toHaveValue("2026-10-22");
  await to(page).fill("");
  await to(page).blur();
  await expect(to(page)).toHaveValue("2026-10-22");
  await expect(chart.locator("tbody tr").first()).toBeVisible();
});

test("moves what the drivers count with the dates", async ({ page }) => {
  await open(page, "drivers", 2);
  const note = page.locator(".panel .note").first();
  const before = await note.textContent();
  await pickDay(page, "2026-10-23");
  await expect(note).toContainText("over 96 quarter-hours");
  expect(before).not.toContain("over 96 quarter-hours");
  await page.getByRole("button", { name: "60 days" }).click();
  await expect(from(page)).toHaveValue("2026-08-29");
});

for (const timezoneId of ["America/New_York", "Asia/Tokyo"]) {
  test.describe(`in ${timezoneId}`, () => {
    test.use({ timezoneId });

    test("chooses the same delivery day", async ({ page }) => {
      await open(page, "forecast", 3);
      await expect(to(page)).toHaveValue("2026-10-28");
      await pickDay(page, "2026-10-25");
      await expect(page.locator(".chosen")).toContainText("25 Oct");
      const chart = page.locator(".panel").first();
      await chart.locator("summary").click();
      await expect(chart.locator("tbody tr")).toHaveCount(100);
      await expect(chart.locator("tbody tr").first()).toContainText("25 Oct");
    });
  });
}

test("has a dark calendar in dark mode", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await open(page, "inputs", 11);
  const scheme = () => from(page).evaluate((e) => getComputedStyle(e).colorScheme);
  await page.getByRole("button", { name: "Dark", exact: true }).click();
  expect(await scheme()).toBe("dark");
});

// An axis of days shows exactly what was chosen, one day too.
for (const { view, charts } of [
  { view: "prices", charts: 4 },
  { view: "mix", charts: 4 },
]) {
  test(`shows exactly the chosen days on ${view}`, async ({ page }) => {
    const found = problems(page);
    await open(page, view, charts);
    const chart = page.locator(".panel").first();
    await chart.locator("summary").click();
    const rows = chart.locator("tbody tr");
    await from(page).fill("2026-08-20");
    await to(page).fill("2026-08-21");
    await to(page).blur();
    await expect(rows).toHaveCount(2);
    await expect(from(page)).toHaveValue("2026-08-20");
    await expect(to(page)).toHaveValue("2026-08-21");
    await pickDay(page, "2026-08-20");
    await expect(rows).toHaveCount(1);
    await expect(rows.first()).toContainText("20 Aug");
    // And out again with the keyboard.
    await chart.getByRole("slider").focus();
    await page.keyboard.press("-");
    await expect(rows).toHaveCount(3);
    expect(found).toEqual([]);
  });
}

const pressed = (page: Page, group: string) =>
  page.getByRole("group", { name: group, exact: true }).locator('button[aria-pressed="true"]');

for (const { view, charts, group, button, chosen, day } of [
  { view: "prices", charts: 4, group: "Range", button: "1 month", chosen: "3 months", day: "2026-08-20" },
  { view: "inputs", charts: 11, group: "Range", button: "2 days", chosen: "1 week", day: "2026-10-23" },
  { view: "drivers", charts: 2, group: "Period", button: "1 week", chosen: "1 month", day: "2026-10-23" },
]) {
  test(`highlights a range of ${view} only while it is shown`, async ({ page }) => {
    await open(page, view, charts);
    // A phone starts with a shorter range.
    if (view !== "prices") await expect(pressed(page, group)).toHaveText(chosen);
    else await expect(pressed(page, group)).toHaveCount(1);
    await page.getByRole("button", { name: button, exact: true }).click();
    await expect(pressed(page, group)).toHaveText(button);
    await pickDay(page, day);
    await expect(pressed(page, group)).toHaveCount(0);
    await page.getByRole("button", { name: button, exact: true }).click();
    await expect(pressed(page, group)).toHaveText(button);
    // The drivers have no chart along time to zoom.
    if (view === "drivers") return;
    await page.getByRole("slider").first().focus();
    await page.keyboard.press("-");
    await expect(page.getByRole("button", { name: button, exact: true })).toHaveAttribute("aria-pressed", "false");
  });
}
