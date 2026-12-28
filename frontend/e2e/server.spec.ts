// The web server of the site: headers, methods, unknown paths, caching and a replaced data file.
import { renameSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import { expect, test, type APIRequestContext } from "@playwright/test";

// The directory that `make site-serve` mounts as the export volume.
const data = join(import.meta.dirname, "..", ".smoke-data");

const SECURITY = {
  "content-security-policy":
    "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; object-src 'none'",
  "x-content-type-options": "nosniff",
  "referrer-policy": "no-referrer",
  "permissions-policy": "camera=(), geolocation=(), microphone=(), payment=(), usb=()",
  "cross-origin-opener-policy": "same-origin",
  "cross-origin-resource-policy": "same-origin",
  // The name alone, without a version.
  server: "nginx",
};

const IMMUTABLE = "public, max-age=31536000, immutable";

async function asset(request: APIRequestContext): Promise<string> {
  const page = await (await request.get("/")).text();
  const path = /assets\/index-[^"]+\.js/.exec(page)?.[0];
  expect(path).toBeDefined();
  return `/${path ?? ""}`;
}

test("sends the security headers with every answer, and no HSTS", async ({ request }) => {
  const answers = [
    await request.get("/"),
    await request.get(await asset(request)),
    await request.get("/data/status.json"),
    await request.get("/nothing"),
    await request.post("/"),
  ];
  for (const answer of answers) {
    expect(answer.headers(), answer.url()).toMatchObject(SECURITY);
    expect(answer.headers()).not.toHaveProperty("strict-transport-security");
  }
});

test("answers GET and HEAD only", async ({ request }) => {
  expect((await request.head("/")).status()).toBe(200);
  for (const method of ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"]) {
    for (const path of ["/", "/data/status.json", "/nothing"]) {
      const answer = await request.fetch(path, { method });
      expect(answer.status(), `${method} ${path}`).toBe(405);
      expect(answer.headers().allow).toBe("GET, HEAD");
    }
  }
});

test("finds no unknown path and lists no directory", async ({ request }) => {
  writeFileSync(join(data, ".partial.json"), "{}");
  writeFileSync(join(data, "partial.tmp"), "{}");
  for (const path of [
    "/nothing",
    "/assets",
    "/assets/",
    "/data",
    "/data/",
    "/data/.partial.json",
    "/data/partial.tmp",
    "/data/absent.json",
    "/nginx.conf",
    "/data/%2e%2e/%2e%2e/etc/passwd",
  ]) {
    const answer = await request.get(path, { maxRedirects: 0 });
    expect([400, 404], path).toContain(answer.status());
  }
});

test("caches hashed assets for good and revalidates the rest", async ({ request }) => {
  const script = await asset(request);
  expect((await request.get(script)).headers()["cache-control"]).toBe(IMMUTABLE);
  for (const path of ["/", "/data/live-index.json", "/favicon.svg"]) {
    const first = await request.get(path);
    expect(first.headers()["cache-control"], path).toBe("no-cache");
    const etag = first.headers().etag ?? "";
    expect(etag, path).not.toBe("");
    const again = await request.get(path, { headers: { "If-None-Match": etag } });
    expect(again.status(), path).toBe(304);
    expect(again.headers()["cache-control"]).toBe("no-cache");
  }
  const missing = await request.get("/assets/absent.js");
  expect(missing.status()).toBe(404);
  expect(missing.headers()["cache-control"]).toBe("no-cache");
});

test("sends gzip to a client that accepts it", async ({ request }) => {
  for (const path of ["/", await asset(request), "/data/live-index.json"]) {
    const packed = await request.get(path, { headers: { "Accept-Encoding": "gzip" } });
    expect(packed.headers()["content-encoding"], path).toBe("gzip");
    expect(packed.headers().vary).toBe("Accept-Encoding");
    const plain = await request.get(path, { headers: { "Accept-Encoding": "identity" } });
    expect(plain.headers()).not.toHaveProperty("content-encoding");
    expect(await plain.text()).toBe(await packed.text());
  }
});

test("shows a replaced data file at once", async ({ request }) => {
  const file = join(data, "replaced.json");
  const replace = (content: string) => {
    writeFileSync(`${file}.tmp`, content, { mode: 0o644 });
    renameSync(`${file}.tmp`, file);
  };
  rmSync(file, { force: true });
  expect((await request.get("/data/replaced.json")).status()).toBe(404);
  replace('{"run": 1}');
  const first = await request.get("/data/replaced.json");
  expect(await first.json()).toEqual({ run: 1 });
  replace('{"run": 22}');
  const second = await request.get("/data/replaced.json", {
    headers: { "If-None-Match": first.headers().etag ?? "" },
  });
  expect(second.status()).toBe(200);
  expect(await second.json()).toEqual({ run: 22 });
  rmSync(file);
});
