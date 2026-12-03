import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { afterEach, describe, expect, it } from "vitest";

// Guards scripts/check-assets.mjs and scripts/check-ingress-csp.mjs. scripts/mutation-check.mjs mutates both and
// requires these tests to fail.
const scripts = resolve(__dirname, "../../scripts");
const dirs: string[] = [];
const tmp = () => {
  const d = mkdtempSync(join(tmpdir(), "rf-script-"));
  dirs.push(d);
  return d;
};
afterEach(() => {
  for (const d of dirs.splice(0)) rmSync(d, { recursive: true, force: true });
});
const node = (script: string, args: string[]) => spawnSync("node", [join(scripts, script), ...args], { encoding: "utf8" });

function dist(files: Record<string, string>): string {
  const d = tmp();
  for (const [name, text] of Object.entries(files)) {
    mkdirSync(join(d, name, ".."), { recursive: true });
    writeFileSync(join(d, name), text);
  }
  return d;
}

describe("check-assets", () => {
  it("passes a clean dist", () => {
    const r = node("check-assets.mjs", [dist({ "index.html": "<html></html>", "assets/app.js": "console.log('hi');" })]);
    expect(r.status).toBe(0);
  });
  it("exits 2 when the dist directory is missing", () => {
    expect(node("check-assets.mjs", [join(tmp(), "missing")]).status).toBe(2);
  });
  it("fails on a secret", () => {
    const r = node("check-assets.mjs", [dist({ "assets/app.js": "const k='-----BEGIN PRIVATE KEY-----';" })]);
    expect(r.status).toBe(1);
    expect(r.stderr).toContain("secret pattern: private key");
  });
  it("fails on a shipped source map file and on a sourceMappingURL reference", () => {
    const a = node("check-assets.mjs", [dist({ "assets/app.js.map": "{}" })]);
    expect(a.status).toBe(1);
    expect(a.stderr).toContain("source map shipped");
    const b = node("check-assets.mjs", [dist({ "assets/app.js": "x\n//# sourceMappingURL=app.js.map" })]);
    expect(b.status).toBe(1);
    expect(b.stderr).toContain("sourceMappingURL reference");
  });
  it("fails on a test fixture marker", () => {
    const r = node("check-assets.mjs", [dist({ "assets/app.js": "const m='" + ["RF_TEST_FIXTURE", "DO_NOT_SHIP"].join("_") + "';" })]);
    expect(r.status).toBe(1);
    expect(r.stderr).toContain("test fixture");
  });
  it("fails on an absolute API URL", () => {
    const r = node("check-assets.mjs", [dist({ "assets/app.js": "fetch('https://api.example.org/v1/runs');" })]);
    expect(r.status).toBe(1);
    expect(r.stderr).toContain("absolute API URL");
  });
});

describe("check-ingress-csp", () => {
  const vite = readFileSync(resolve(__dirname, "../../vite.config.ts"), "utf8");
  const policy = /INGRESS_CSP\s*=\s*\n?\s*"([^"]+)"/.exec(vite)![1]!;
  const caddy = (header: string) => {
    const f = join(tmp(), "Caddyfile");
    writeFileSync(f, `example.test {\n  header {\n    ${header}\n  }\n}\n`);
    return f;
  };
  it("passes when the Caddyfile sends exactly INGRESS_CSP", () => {
    expect(node("check-ingress-csp.mjs", [caddy(`Content-Security-Policy "${policy}"`)]).status).toBe(0);
  });
  it("fails when the Caddyfile policy differs, naming both policies", () => {
    const r = node("check-ingress-csp.mjs", [caddy(`Content-Security-Policy "default-src 'self'; frame-ancestors 'none'"`)]);
    expect(r.status).toBe(1);
    expect(r.stderr).toContain("MISMATCH");
    expect(r.stderr).toContain(policy);
  });
  it("fails when a weaker style-src is sent", () => {
    expect(node("check-ingress-csp.mjs", [caddy(`Content-Security-Policy "${policy.replace("style-src 'self'", "style-src 'self' 'unsafe-inline'")}"`)]).status).toBe(1);
  });
  it("exits 2 when the Caddyfile has no policy header", () => {
    expect(node("check-ingress-csp.mjs", [caddy("X-Frame-Options DENY")]).status).toBe(2);
  });
});
