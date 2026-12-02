#!/usr/bin/env node
// Fails when the Content-Security-Policy in deploy/caddy/Caddyfile differs from INGRESS_CSP in vite.config.ts,
// the policy that e2e/csp.spec.ts proves the production build runs under.
// Usage: node scripts/check-ingress-csp.mjs [path/to/Caddyfile]
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const caddyPath = resolve(process.argv[2] ?? join(root, "../deploy/caddy/Caddyfile"));
const vite = readFileSync(join(root, "vite.config.ts"), "utf8");
const expected = /INGRESS_CSP\s*=\s*\n?\s*"([^"]+)"/.exec(vite)?.[1];
const caddy = readFileSync(caddyPath, "utf8");
const actual = /^\s*Content-Security-Policy\s+"([^"]+)"/m.exec(caddy)?.[1];
if (!expected || !actual) {
  console.error(`check-ingress-csp: could not read both policies (vite: ${Boolean(expected)}, caddy: ${Boolean(actual)}).`);
  process.exit(2);
}
if (expected !== actual) {
  console.error(`check-ingress-csp: MISMATCH\n  INGRESS_CSP: ${expected}\n  Caddyfile:   ${actual}`);
  process.exit(1);
}
console.log("check-ingress-csp: Caddyfile policy matches INGRESS_CSP");
