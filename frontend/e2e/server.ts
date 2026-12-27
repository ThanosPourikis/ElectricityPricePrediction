// Serves the built site the way production will: the CSP header, and the JSON under data/.
// The JSON here is the invented fixtures.
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { extname, join, normalize } from "node:path";

const root = join(import.meta.dirname, "..");
const types: Record<string, string> = {
  ".css": "text/css",
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript",
  ".json": "application/json",
  ".svg": "image/svg+xml",
};

createServer((request, response) => {
  const { pathname } = new URL(request.url ?? "/", "http://localhost");
  // normalize() of an absolute path cannot climb above "/".
  const path = normalize(pathname === "/" ? "/index.html" : pathname);
  const file = path.startsWith("/data/")
    ? join(root, "fixtures", path.slice("/data/".length))
    : join(root, "dist", path);
  readFile(file).then(
    (body) => {
      response.writeHead(200, {
        "Content-Security-Policy": "default-src 'self'",
        "Content-Type": types[extname(file)] ?? "application/octet-stream",
        "X-Content-Type-Options": "nosniff",
      });
      response.end(body);
    },
    () => {
      response.writeHead(404).end("not found");
    },
  );
}).listen(4173, "127.0.0.1");
