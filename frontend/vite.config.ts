/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";

// The dev server proxies API calls to the backend. The target is configuration, never a
// fallback to sample data.
const apiTarget = process.env.API_PROXY_TARGET ?? "http://localhost:8000";

// Policy the ingress must send. The preview server sends it so e2e/csp.spec.ts proves the production build runs
// under it. deploy/caddy/Caddyfile must carry the identical string; `npm run check:ingress-csp` compares them.
export const INGRESS_CSP =
  "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // react-remove-scroll injects an inline <style>, which style-src 'self' blocks. The shim keeps Radix working and
  // locks scroll with a class from the bundled stylesheet (src/components/useScrollLock.ts).
  resolve: {
    alias: [{ find: /^react-remove-scroll$/, replacement: fileURLToPath(new URL("./src/shims/react-remove-scroll.tsx", import.meta.url)) }],
  },
  server: { proxy: { "/v1": apiTarget, "/auth": apiTarget, "/health": apiTarget } },
  preview: { headers: { "Content-Security-Policy": INGRESS_CSP } },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["src/testing/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    css: false,
    // Inline Radix so the react-remove-scroll alias above applies in tests exactly as in the production build.
    server: { deps: { inline: [/@radix-ui\//] } },
  },
});
