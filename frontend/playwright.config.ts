import { defineConfig } from "@playwright/test";

// The tests run against the web image, started by `make site-serve` (`make site-smoke` does both).
const baseURL = process.env.SITE_URL ?? "http://127.0.0.1:8081";

export default defineConfig({
  testDir: "e2e",
  forbidOnly: Boolean(process.env.CI),
  use: { baseURL },
  projects: [
    { name: "desktop", use: { viewport: { width: 1280, height: 900 } } },
    {
      name: "phone",
      use: { viewport: { width: 375, height: 812 }, isMobile: true, hasTouch: true },
      // The server does not care about the screen.
      testIgnore: "server.spec.ts",
    },
  ],
});
