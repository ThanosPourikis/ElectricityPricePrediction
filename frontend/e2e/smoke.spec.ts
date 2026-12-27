// The built site, served with the production CSP, at desktop and phone width.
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

test.beforeEach(async ({ page }) => {
  await page.clock.setFixedTime(NOW);
  await page.addInitScript(() => {
    document.addEventListener("securitypolicyviolation", (event) => {
      console.error(`CSP violation: ${event.violatedDirective} ${event.blockedURI}`);
    });
  });
});

test("shows every section without console or CSP errors", async ({ page, baseURL }) => {
  const found = problems(page);
  const requests: string[] = [];
  page.on("request", (request) => requests.push(request.url()));

  const response = await page.goto("/");
  expect(response?.headers()["content-security-policy"]).toBe("default-src 'self'");

  const forecast = page.locator("#forecast");
  await expect(forecast.locator("path.band")).toBeVisible();
  await expect(forecast).toContainText("No actual prices are shown for this day.");
  await expect(page.locator("#scores tbody tr")).toHaveCount(4);
  await expect(page.locator("#leaderboard tbody tr").first()).toContainText("invented-average");
  await expect(page.locator("#status")).toContainText("Last ADMIE update");
  await expect(page.locator("#notices")).toContainText("fallback");
  await expect(page.locator("#notices")).not.toContainText("out of date");
  await expect(page.locator("footer")).toContainText("Weather data by Open-Meteo.com");

  const day = page.getByLabel("Delivery day", { exact: true });
  const days = [
    ["2026-03-29", 92],
    ["2026-10-25", 100],
    ["2026-10-26", 96],
  ] as const;
  for (const [value, rows] of days) {
    await day.selectOption(value);
    await forecast.getByText("Show the values as a table").click();
    await expect(forecast.locator("tbody tr")).toHaveCount(rows);
    await expect(forecast.locator("tbody tr").first()).toBeVisible();
    await expect(forecast.locator("path.actual")).toHaveAttribute("d", /^M/);
  }
  await expect(forecast).toContainText("Fallback forecast");

  await page.getByLabel("Time of day").press("ArrowRight");
  await expect(forecast.locator("output")).toContainText("01:15 GMT+2");
  await forecast.locator("svg").click({ position: { x: 150, y: 100 } });
  await expect(forecast.locator("output")).not.toContainText("01:15");

  // The page itself never scrolls sideways; wide tables scroll inside their box.
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  expect(requests.filter((url) => !url.startsWith(`${baseURL ?? ""}/`))).toEqual([]);
  expect(found).toEqual([]);
});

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
