import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const backend = "http://127.0.0.1:5024";

export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "dist",
    assetsDir: "assets",
    emptyOutDir: true,
    // the shell's CSP is script-src 'self': never inline the module preload polyfill
    modulePreload: { polyfill: false },
    assetsInlineLimit: 0,
  },
  experimental: {
    // CSS url() relative to the CSS file (both live in /assets/), so it still resolves when a reverse proxy serves
    // the app under a subpath (X-Forwarded-Prefix). index.html stays root-absolute and is rewritten by the server;
    // a relative base for everything would break deep links. (review ab26aa7 B2)
    renderBuiltUrl(_filename, { hostType }) {
      return hostType === "css" ? { relative: true } : undefined;
    },
  },
  server: {
    host: "127.0.0.1",
    proxy: { "/api": backend, "/health": backend },
  },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.ts", "src/**/*.test.tsx"],
  },
});
