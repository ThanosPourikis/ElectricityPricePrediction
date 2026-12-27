import { defineConfig } from "vite";

export default defineConfig({
  // Relative asset paths, so the site works under any path.
  base: "./",
  build: {
    // An inlined data: URI would break the CSP (default-src 'self').
    assetsInlineLimit: 0,
  },
});
