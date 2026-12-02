/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The dev server proxies API calls to the backend. The target is configuration, never a
// fallback to sample data.
const apiTarget = process.env.API_PROXY_TARGET ?? "http://localhost:8000";

// Same policy as the Caddy ingress (deploy/caddy/Caddyfile, Content-Security-Policy). The preview server sends it
// so e2e/csp.spec.ts proves the production build runs under it. Keep the two strings identical.
export const INGRESS_CSP = "default-src 'self'; frame-ancestors 'none'";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { proxy: { "/v1": apiTarget, "/auth": apiTarget, "/health": apiTarget } },
  preview: { headers: { "Content-Security-Policy": INGRESS_CSP } },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["src/testing/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    css: false,
  },
});
