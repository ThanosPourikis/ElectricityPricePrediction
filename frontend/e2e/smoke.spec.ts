// The built site, served with the production CSP, at desktop and phone width.
import { AxeBuilder } from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

// Just after the fixtures were generated, so their data is not stale.
const NOW = new Date("2026-10-27T09:00:00Z");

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

const pick = (page: Page, day: string) => page.locator(`button[data-day="${day}"]`).click();

test.beforeEach(async ({ page }) => {
  await page.clock.setFixedTime(NOW);
  await page.addInitScript(() => {
    document.addEventListener("securitypolicyviolation", (event) => {
      console.error(`CSP violation: ${event.violatedDirective} ${event.blockedURI}`);
    });
  });
});

test("answers first, without console or CSP errors", async ({ page, baseURL }) => {
  const found = problems(page);
  const requests: string[] = [];
  page.on("request", (request) => requests.push(request.url()));

  const response = await page.goto("/");
  expect(response?.headers()["content-security-policy"]).toBe("default-src 'self'");

  const forecast = page.locator("#forecast");
  await expect(forecast.locator("h2")).toHaveText(
    /Cheapest \d\d:\d\d to \d\d:\d\d, most expensive \d\d:\d\d to \d\d:\d\d/,
  );
  await expect(forecast).toContainText("Forecast for tomorrow, Wednesday 28 October");
  await expect(forecast.locator(".figures strong")).toHaveCount(3);
  await expect(forecast.getByRole("slider")).toBeInViewport();
  await expect(forecast.locator("path.band")).toBeVisible();
  await expect(forecast.locator("text.extreme")).toHaveText([/^Low /, /^High /]);
  await expect(forecast).toContainText("No actual prices are shown for this day.");
  await expect(forecast.locator(".flag")).toHaveCount(0);

  await expect(page.locator("#scores .columns li")).toHaveCount(14);
  await expect(page.locator("#scores .columns li.marked")).toContainText("fallback day");
  await expect(page.locator("#scores tbody tr")).toHaveCount(14);
  const bars = page.locator("#leaderboard .bars li");
  await expect(bars).toHaveCount(7);
  await expect(bars.first()).toContainText("Average of Chronos-2 and TabPFN-2");
  await expect(bars.last()).toContainText("Simple rule (EPF naive)");
  await expect(page.locator("#leaderboard")).toContainText("about 43% closer than a simple rule");
  await expect(page.locator("#leaderboard tbody tr")).toHaveCount(13);
  await expect(page.locator("#leaderboard .marked")).toContainText("used above");
  await expect(page.locator("#status")).toContainText("ADMIE");
  await expect(page.locator("#status")).toContainText("Monday 26 October");
  await expect(page.locator("#stale")).toBeEmpty();
  for (const text of ["HEnEx", "ADMIE / IPTO", "Weather data by Open-Meteo.com", "CC BY 4.0"]) {
    await expect(page.locator("footer")).toContainText(text);
  }
  await expect(page.locator("footer")).toContainText("Built with PriorLabs-TabPFN");
  await page.evaluate(() => document.fonts.ready);
  // The self-hosted typeface loaded.
  const loaded = await page.evaluate(() =>
    [...document.fonts].filter((face) => face.status === "loaded").map((face) => face.family),
  );
  expect(loaded).toContain("Bricolage Grotesque Variable");

  await expect(page.locator(".days button")).toHaveCount(8);
  const days = [
    ["2026-10-25", 100, false],
    ["2026-10-26", 96, true],
  ] as const;
  for (const [day, rows, fallback] of days) {
    await pick(page, day);
    await expect(page.locator(`button[data-day="${day}"]`)).toHaveAttribute("aria-pressed", "true");
    await forecast.locator("summary").click();
    await expect(forecast.locator("tbody tr")).toHaveCount(rows);
    await expect(forecast.locator("tbody tr").first()).toBeVisible();
    await expect(forecast.locator("path.actual")).toHaveAttribute("d", /^M/);
    await expect(forecast.locator(".flag")).toHaveCount(fallback ? 1 : 0);
  }
  await expect(forecast.locator(".flag")).toContainText("Fallback forecast");
  // A flat noon is named as one stretch, with the lowest price inside it.
  await pick(page, "2026-10-27");
  await expect(forecast.locator("h2")).toContainText("Cheapest 10:45 to 16:15");
  await expect(forecast.locator(".figures dt").first()).toHaveText("Cheapest hours");
  await expect(forecast.locator(".legend")).toContainText("Cheapest and most expensive hours");
  await expect(forecast).toContainText("within 0.75 c/kWh");
  await pick(page, "2026-10-24");
  await expect(forecast.locator(".figures dt").nth(1)).toHaveText("Most expensive hour");

  expect(await noSidewaysScroll(page)).toBe(true);
  expect(requests.filter((url) => !url.startsWith(`${baseURL ?? ""}/`))).toEqual([]);
  expect(found).toEqual([]);
});

const clockChanges = (page: Page) =>
  page.route("**/data/forecasts.json", (route) =>
    route.fulfill({ path: "fixtures/forecasts-clock-changes.json" }),
  );

test("says when a forecast was not made in advance", async ({ page }) => {
  await page.goto("/");
  const forecast = page.locator("#forecast");
  const label = forecast.locator(".afterwards");

  await pick(page, "2026-10-27");
  await expect(label).toHaveCount(0);
  await expect(forecast).toContainText("Made 26 Oct, 10:02");
  await expect(forecast).toContainText("from data known at 10:00.");

  const button = page.locator('button[data-day="2026-10-21"]');
  await expect(button).toContainText("made later");
  await expect(button).not.toContainText("fallback");
  await button.click();
  await expect(label).toHaveText("Made afterwards, with the data known at 10:00 the day before.");
  await expect(label).toBeInViewport();
  await expect(forecast.locator(".flag")).toHaveCount(0);
  await expect(forecast).toContainText("Made 23 Oct, 15:30");
  await expect(forecast).toContainText("from data known at 20 Oct, 10:00.");
  await expect(page.locator('button[data-day="2026-10-26"]')).not.toContainText("made later");
});

test("draws the clock-change days and negative prices", async ({ page }) => {
  const found = problems(page);
  await clockChanges(page);
  await page.goto("/");
  const forecast = page.locator("#forecast");
  for (const [day, rows] of [
    ["2026-03-29", 92],
    ["2026-10-25", 100],
  ] as const) {
    await pick(page, day);
    await forecast.locator("summary").click();
    await expect(forecast.locator("tbody tr")).toHaveCount(rows);
    await expect(forecast.locator("path.forecast")).toHaveAttribute("d", /^M/);
  }
  await pick(page, "2026-03-29");
  await expect(forecast.locator("text.extreme").first()).toContainText("\u2212");
  await expect(forecast.locator(".figures")).toContainText("below zero");
  expect(found).toEqual([]);
});

test("shows the whole chart on the first screen of a phone", async ({ page, isMobile }) => {
  test.skip(!isMobile, "a phone's first screen");
  await page.goto("/");
  for (const day of ["2026-10-21", "2026-10-26", "2026-10-27", "2026-10-28"]) {
    await pick(page, day);
    await page.evaluate(() => {
      scrollTo(0, 0);
    });
    const box = await page.getByRole("slider").boundingBox();
    expect((box?.y ?? 0) + (box?.height ?? 0)).toBeLessThanOrEqual(812);
  }
});

test("never puts the tooltip on the point it describes", async ({ page }) => {
  await page.goto("/");
  for (const day of ["2026-10-24", "2026-10-27"]) {
    await pick(page, day);
    const slider = page.getByRole("slider");
    await slider.focus();
    await slider.press("Home");
    for (let i = 0; i < 24; i++) {
      const [tip, dot] = [
        await page.locator(".tip").boundingBox(),
        await page.locator(".cursor-dot").boundingBox(),
      ];
      const apart =
        tip &&
        dot &&
        (dot.x + dot.width <= tip.x ||
          dot.x >= tip.x + tip.width ||
          dot.y + dot.height <= tip.y ||
          dot.y >= tip.y + tip.height);
      expect(apart, `${day}, point ${i * 4}`).toBe(true);
      await slider.press("PageUp");
    }
  }
});

test("says that a flat day has about the same price all day", async ({ page }) => {
  const points = Array.from({ length: 96 }, (_, i) => ({
    ts: new Date(Date.parse("2026-10-26T23:00:00Z") + i * 900_000).toISOString(),
    p10: 90,
    p50: 100,
    p90: 110,
  }));
  const day = {
    day: "2026-10-27",
    issued_at: "2026-10-26T08:00:00Z",
    made_at: "2026-10-26T08:02:00Z",
    live: true,
    fallback: false,
    points,
  };
  await page.route("**/data/forecasts.json", (route) =>
    route.fulfill({
      json: {
        schema_version: 1,
        generated_at: "2026-10-27T08:05:00Z",
        model: "average_full",
        days: [day],
      },
    }),
  );
  await page.goto("/");
  const forecast = page.locator("#forecast");
  await expect(forecast.locator("h2")).toHaveText("About the same price all day");
  await expect(forecast.locator(".figures dt")).toHaveText(["Day average"]);
  await expect(forecast.locator("rect.window")).toHaveCount(0);
});

test("says that live scores have not started, and still gives an accuracy", async ({ page }) => {
  await page.route("**/data/scores.json", (route) =>
    route.fulfill({
      json: { schema_version: 1, generated_at: "2026-10-27T08:05:00Z", scores: [] },
    }),
  );
  await page.goto("/");
  await expect(page.locator("#scores")).toContainText(
    "Live scores start after the first scored day",
  );
  await expect(page.locator("#leaderboard .lead")).toContainText("c/kWh");
});

test("reads the chart with the keyboard and the pointer", async ({ page, isMobile }) => {
  const found = problems(page);
  await page.goto("/");
  await pick(page, "2026-10-25");
  const slider = page.getByRole("slider");
  const tip = page.locator(".tip");
  await expect(tip).toBeHidden();

  await slider.focus();
  await expect(tip).toBeVisible();
  await slider.press("Home");
  await expect(slider).toHaveAttribute("aria-valuenow", "0");
  await expect(slider).toHaveAttribute("aria-valuetext", /^01:00: .* c\/kWh, likely /);
  await slider.press("PageUp");
  await slider.press("PageUp");
  await expect(slider).toHaveAttribute("aria-valuetext", /^03:00 GMT\+3: /);
  await slider.press("ArrowRight");
  await expect(slider).toHaveAttribute("aria-valuenow", "9");
  await slider.press("End");
  await expect(slider).toHaveAttribute("aria-valuenow", "99");
  // The tooltip stays inside the chart at both edges.
  const inside = async () => {
    const [box, chart] = [await tip.boundingBox(), await slider.boundingBox()];
    return box && chart && box.x >= chart.x - 1 && box.x + box.width <= chart.x + chart.width + 1;
  };
  expect(await inside()).toBe(true);
  await slider.press("Home");
  expect(await inside()).toBe(true);
  await slider.blur();
  await expect(tip).toBeHidden();

  const box = await slider.boundingBox();
  const position = { x: (box?.width ?? 0) / 2, y: 120 };
  if (isMobile) await slider.tap({ position });
  else await slider.hover({ position });
  await expect(tip).toBeVisible();
  await expect(slider).not.toHaveAttribute("aria-valuenow", "0");
  expect(found).toEqual([]);
});

test("fits 320 px and follows a change of width", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await page.goto("/");
  const svg = page.locator("#forecast .chart svg");
  await expect(svg).toBeVisible();
  await expect(page.locator("#leaderboard .bars")).toBeVisible();
  for (const summary of await page.locator("summary").all()) await summary.click();
  expect(await noSidewaysScroll(page)).toBe(true);
  const narrow = (await svg.boundingBox())?.width ?? 0;
  await page.setViewportSize({ width: 700, height: 640 });
  await expect.poll(async () => (await svg.boundingBox())?.width ?? 0).toBeGreaterThan(narrow);
});

test("says in one line that the data is old, and calls no day tomorrow", async ({ page }) => {
  await page.clock.setFixedTime(new Date("2026-12-28T09:00:00Z"));
  await page.goto("/");
  await expect(page.locator("#stale")).toContainText("May be out of date");
  await expect(page.locator("#forecast")).toContainText("Forecast for Wednesday 28 October");
  await expect(page.locator(".days")).not.toContainText("Tomorrow");
});

for (const scheme of ["light", "dark"] as const) {
  test(`has no axe violation in ${scheme} mode`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: "reduce" });
    await page.goto("/");
    await expect(page.locator("#forecast path.band")).toBeVisible();
    await expect(page.locator("#leaderboard .bars")).toBeVisible();
    for (const summary of await page.locator(".record summary").all()) await summary.click();
    // A fallback day, and one that was not made in advance.
    const found: string[] = [];
    for (const day of ["2026-10-26", "2026-10-21"]) {
      await pick(page, day);
      await page.locator("#forecast summary").click();
      await page.getByRole("slider").focus();
      const { violations } = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
        .analyze();
      found.push(...violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join()}`));
    }
    expect(found).toEqual([]);
  });
}

test("says which file is missing or invalid and keeps the other sections", async ({ page }) => {
  await page.route("**/data/scores.json", (route) => route.fulfill({ status: 404 }));
  await page.route("**/data/leaderboard.json", (route) => route.fulfill({ json: { rows: 1 } }));
  await page.route("**/data/status.json", (route) => route.fulfill({ body: "not json" }));
  await page.goto("/");
  await expect(page.locator("#scores")).toContainText("scores.json is not available");
  await expect(page.locator("#leaderboard")).toContainText("not in the expected format");
  await expect(page.locator("#status")).toContainText("status.json could not be read");
  await expect(page.locator("#forecast path.band")).toBeVisible();
});

test("keeps the record when the forecast file is missing", async ({ page }) => {
  await page.route("**/data/forecasts.json", (route) => route.fulfill({ status: 404 }));
  await page.goto("/");
  await expect(page.locator("#forecast")).toContainText("forecasts.json is not available");
  await expect(page.locator("#scores .columns li")).toHaveCount(14);
  await expect(page.locator("#leaderboard .bars li")).toHaveCount(7);
});
