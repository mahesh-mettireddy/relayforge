#!/usr/bin/env node
// Revert-proof check. For each fix, copy the working tree to a temp dir, disable that one fix there, run the
// tests that guard it and require them to FAIL. The real tree is never modified, so no broken code can be committed.
// Usage: node scripts/mutation-check.mjs [--report <markdown path>] [--only <id>]
import { spawnSync } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const args = process.argv.slice(2);
const opt = (name) => (args.includes(name) ? args[args.indexOf(name) + 1] : undefined);
const only = opt("--only");

/** id, label, file, find (must occur exactly once), replace, tests (vitest file filters). */
const MUTATIONS = [
  { id: "B1", fix: "Confirm workspace switch with the backend first", file: "src/session/SessionProvider.tsx",
    find: 'me.workspace_id === workspaceId && me.principal.id === current.principal.id ? "confirmed" : "not_applied"', replace: '"confirmed"',
    tests: ["src/session/workspaceSwitch.test.tsx"] },
  { id: "W1", fix: "Switch a cookie session with POST /v1/session/workspace (api_006)", file: "src/session/SessionProvider.tsx",
    find: 'if (res.response.ok) cookieOutcome = parseMe(unwrap(res)).workspace_id === workspaceId ? "confirmed" : "not_applied";',
    replace: 'if (res.response.ok) cookieOutcome = "bearer";',
    tests: ["src/session/workspaceSwitch.test.tsx"] },
  { id: "C1", fix: "Cap intent keys (LRU eviction)", file: "src/api/idempotency.ts",
    find: "while (pending.size > max) pending.delete(pending.keys().next().value as string);", replace: "",
    tests: ["src/api/idempotency.test.ts"] },
  { id: "C2", fix: "Expire intent keys after the TTL", file: "src/api/idempotency.ts",
    find: "if (v.expires <= t) pending.delete(k);", replace: "void t;",
    tests: ["src/api/idempotency.test.ts"] },
  { id: "C3", fix: "Clear intent keys on logout and workspace change", file: "src/session/SessionProvider.tsx",
    find: "sessionScope.registerClear(() => intents.clear())", replace: "sessionScope.registerClear(() => {})",
    tests: ["src/session/workspaceSwitch.test.tsx", "src/api/idempotency.test.ts"] },
  { id: "D1", fix: "Reject undeclared query parameters", file: "src/api/operations.ts",
    find: 'for (const k of Object.keys(q)) if (!allowed.includes(k)) throw new QueryParamError(k, "unknown");', replace: "void allowed;",
    tests: ["src/api/operations.test.ts"] },
  { id: "D2", fix: "Reject wrongly typed integer query parameters", file: "src/api/operations.ts",
    find: 'if (!Number.isSafeInteger(n) || n < 0) throw new QueryParamError(k, "type");', replace: "",
    tests: ["src/api/operations.test.ts"] },
  { id: "E1", fix: "Strict objectField (no coercion to {})", file: "src/api/operations.ts",
    find: 'if (!isJsonObject(v)) throw new ClientValidationError("Expected a JSON object");', replace: "if (!isJsonObject(v)) return {} as Record<string, never>;",
    tests: ["src/api/operations.test.ts"] },
  { id: "F1", fix: "Run gate matches activations to the published revision", file: "src/pages/studio/runGate.ts",
    find: "const mine = valid.filter((a) => a.contractRevisionId === pubId);", replace: "const mine = valid;",
    tests: ["src/pages/studio/runGate.test.ts", "src/pages/studio/studio.test.tsx"] },
  { id: "F2", fix: "Run gate requires ACTIVE, not stale, unexpired activations", file: "src/pages/studio/runGate.ts",
    find: 'a.status === "ACTIVE" && a.staleReason === null && a.expiresAt > g.now', replace: "true",
    tests: ["src/pages/studio/runGate.test.ts", "src/pages/studio/studio.test.tsx"] },
  { id: "F3", fix: "Truncated activation list disables live", file: "src/pages/studio/runGate.ts",
    find: "if (g.activations.truncated) return", replace: "if (false as boolean) return",
    tests: ["src/pages/studio/runGate.test.ts", "src/pages/studio/studio.test.tsx"] },
  { id: "F4", fix: "Run gate blocks live while activations load", file: "src/pages/studio/runGate.ts",
    find: "if (g.activations.pending) return", replace: "if (false as boolean) return",
    tests: ["src/pages/studio/studio.test.tsx"] },
  { id: "A1", fix: "Unknown effective_status is invalid (no fallback to status)", file: "src/pages/studio/activationDto.ts",
    find: 'if (typeof st !== "string" || !STATUSES.includes(st)) return bad(', replace: 'if (false as boolean) return bad(',
    tests: ["src/pages/studio/runGate.test.ts", "src/pages/studio/studio.test.tsx"] },
  { id: "A2", fix: "expires_at is required and must parse", file: "src/pages/studio/activationDto.ts",
    find: 'if (typeof raw.expires_at !== "string" || Number.isNaN(Date.parse(raw.expires_at))) return bad(', replace: 'if (false as boolean) return bad(',
    tests: ["src/pages/studio/runGate.test.ts"] },
  { id: "A3", fix: "A malformed activation for the published revision blocks live", file: "src/pages/studio/runGate.ts",
    find: "if (malformed.length > 0) return", replace: "if (false as boolean) return",
    tests: ["src/pages/studio/runGate.test.ts", "src/pages/studio/studio.test.tsx"] },
  { id: "A4", fix: "Missing capability set means scope unknown", file: "src/pages/studio/runGate.ts",
    find: "if (scoped.length === 0) return", replace: "if (false as boolean) return",
    tests: ["src/pages/studio/runGate.test.ts", "src/pages/studio/studio.test.tsx"] },
  { id: "A5", fix: "Capability effect_class must be exactly READ or WRITE", file: "src/pages/studio/activationDto.ts",
    find: '(c.effect_class !== "READ" && c.effect_class !== "WRITE")', replace: 'typeof c.effect_class !== "string"',
    tests: ["src/pages/studio/runGate.test.ts", "src/pages/studio/studio.test.tsx"] },
  { id: "B2", fix: "Ticking clock re-renders at expiry", file: "src/pages/studio/useNow.ts",
    find: "const timer = setTimeout(() => setNow(Date.now()), delay);", replace: "const timer = setTimeout(() => {}, delay);",
    tests: ["src/pages/studio/studio.test.tsx"] },
  { id: "B3", fix: "Gate re-evaluated with Date.now() right before start", file: "src/pages/studio/detail.tsx",
    find: "const fresh = gate(mode, Date.now()).reason;", replace: "const fresh = gate(mode, now).reason;",
    tests: ["src/pages/studio/studio.test.tsx"] },
  { id: "B4", fix: "Start run is disabled in an open dialog once not eligible", file: "src/pages/studio/detail.tsx",
    find: "confirmDisabled={mode !== null && reasons[mode] !== null}", replace: "confirmDisabled={false}",
    tests: ["src/pages/studio/studio.test.tsx"] },
  { id: "C4", fix: "SHA-256 only, fail closed without SubtleCrypto", file: "src/api/idempotency.ts",
    find: "if (!subtle || typeof subtle.digest !== \"function\") throw new SecureContextRequiredError();", replace: 'if (!subtle || typeof subtle.digest !== "function") return parts.join("|");',
    tests: ["src/api/idempotency.test.ts"] },
  { id: "S1", fix: "Modal body scroll lock class is applied", file: "src/components/useScrollLock.ts",
    find: "document.body.classList.add(SCROLL_LOCK_CLASS);", replace: "void SCROLL_LOCK_CLASS;",
    tests: ["src/components/scrollLock.test.tsx"] },
  { id: "S2", fix: "Nested modals keep the scroll lock until the last closes", file: "src/components/useScrollLock.ts",
    find: "if (holders <= 0) {", replace: "if (true as boolean) {",
    tests: ["src/components/scrollLock.test.tsx"] },
  { id: "S3", fix: "Modal scroll lock does not inject an inline <style> (shim replaces react-remove-scroll)", file: "src/shims/react-remove-scroll.tsx",
    find: "useScrollLock(enabled);", replace: "document.head.appendChild(document.createElement(\"style\")); useScrollLock(enabled);",
    tests: ["src/components/scrollLock.test.tsx"] },
  { id: "I1", fix: "Query keys carry the workspace id", file: "src/api/queryKeys.ts",
    find: '"tenant", scope.tenantId, ', replace: '"tenant", ',
    tests: ["src/session/cacheIsolation.test.tsx"] },
  { id: "I2", fix: "Session reset purges the query cache", file: "src/session/sessionScope.ts",
    find: "this.queryClient.clear();", replace: "",
    tests: ["src/session/cacheIsolation.test.tsx"] },
  { id: "I3", fix: "A principal or workspace change under the UI resets the session scope", file: "src/session/SessionProvider.tsx",
    find: "identityKey.current !== undefined && identityKey.current !== key", replace: "false as boolean",
    tests: ["src/session/cacheIsolation.test.tsx", "src/session/session.test.tsx"] },
  { id: "I4", fix: "Session expiry found on an identity re-read purges the cache", file: "src/session/SessionProvider.tsx",
    find: 'if (display.kind === "unauthenticated") sessionScope.reset();', replace: "",
    tests: ["src/session/cacheIsolation.test.tsx"] },
  { id: "I5", fix: "A confirmed workspace switch purges the cache (late workspace A responses cannot land)", file: "src/session/SessionProvider.tsx",
    find: "      sessionScope.reset();\n      sessionScope.requestWorkspace(target);", replace: "      sessionScope.requestWorkspace(target);",
    tests: ["src/session/cacheIsolation.test.tsx", "src/session/workspaceSwitch.test.tsx"] },
  { id: "U1", fix: "A 401 on any query or mutation (not only useApiQuery) purges the session", file: "src/session/SessionProvider.tsx",
    find: 'if (toApiError(error).display.kind === "unauthenticated") queueMicrotask(() => reportUnauthenticatedRef.current());', replace: "void error;",
    tests: ["src/session/unauthenticatedPurge.test.tsx"] },
  { id: "SL4", fix: "Scroll lock blocks wheel and touch scrolling outside the dialog", file: "src/shims/react-remove-scroll.tsx",
    find: "if (e.cancelable) e.preventDefault();", replace: "void e;",
    tests: ["src/components/scrollLock.test.tsx"] },
  { id: "SL5", fix: "Scroll lock compensates for the vanished scrollbar", file: "src/components/useScrollLock.ts",
    find: "document.body.style.setProperty(SCROLLBAR_GAP_VAR, `${gap}px`);", replace: "void gap;",
    tests: ["src/components/scrollLock.test.tsx"] },
  { id: "SL6", fix: "Dialog content passed as a shard stays scrollable", file: "src/shims/react-remove-scroll.tsx",
    find: "(shardsRef.current ?? []).some((s) => Boolean(s.current?.contains(target)))", replace: "false",
    tests: ["src/components/scrollLock.test.tsx"] },
  { id: "LG1", fix: "Live guard fails a spec file whose skips exceed its passes", file: "e2e/support/liveGuard.ts",
    find: "else if (t.skipped.length > t.passed)", replace: "else if (false as boolean)",
    tests: ["src/e2e-support/liveGuard.test.ts"] },
  { id: "LG2", fix: "Live guard enforces the declared minimum passes of journey specs", file: "e2e/support/liveGuard.ts",
    find: "t.passed < floor", replace: "t.passed < 0",
    tests: ["src/e2e-support/liveGuard.test.ts"] },
  { id: "LG3", fix: "Live guard fails a spec file with no passing test", file: "e2e/support/liveGuard.ts",
    find: "if (t.passed === 0) out.push(", replace: "if (false as boolean) out.push(",
    tests: ["src/e2e-support/liveGuard.test.ts"] },
  { id: "LG4", fix: "Live guard fails a skip with no stated precondition", file: "e2e/support/liveGuard.ts",
    find: "if (!s.reason.trim())", replace: "if (false as boolean)",
    tests: ["src/e2e-support/liveGuard.test.ts"] },
  { id: "AU1", fix: "Asset audit detects secret patterns", file: "scripts/check-assets.mjs",
    find: "if (m) add(f, `secret pattern: ${kind}`", replace: "if (m && false) add(f, `secret pattern: ${kind}`",
    tests: ["src/e2e-support/scripts.test.ts"] },
  { id: "AU2", fix: "Asset audit rejects shipped source maps", file: "scripts/check-assets.mjs",
    find: 'if (f.endsWith(".map")) add(f, "source map shipped");', replace: "",
    tests: ["src/e2e-support/scripts.test.ts"] },
  { id: "AU3", fix: "Asset audit rejects test fixtures", file: "scripts/check-assets.mjs",
    find: "if (text.includes(needle))", replace: "if (false)",
    tests: ["src/e2e-support/scripts.test.ts"] },
  { id: "AU4", fix: "Asset audit rejects absolute API URLs", file: "scripts/check-assets.mjs",
    find: 'else if (/\\/(v1|auth|health)(\\/|$)/.test(u)) add(f, "absolute API URL", u);', replace: "",
    tests: ["src/e2e-support/scripts.test.ts"] },
  { id: "CSP1", fix: "Ingress check fails when the Caddyfile policy differs from INGRESS_CSP", file: "scripts/check-ingress-csp.mjs",
    find: "if (expected !== actual) {", replace: "if (false) {",
    tests: ["src/e2e-support/scripts.test.ts"] },
  { id: "CSP2", fix: "Ingress check fails when a policy cannot be read", file: "scripts/check-ingress-csp.mjs",
    find: "if (!expected || !actual) {", replace: "if (false) {",
    tests: ["src/e2e-support/scripts.test.ts"] },
];

function run(cmd, cmdArgs, cwd) {
  return spawnSync(cmd, cmdArgs, { cwd, encoding: "utf8", env: { ...process.env, CI: "1", FORCE_COLOR: "0" }, maxBuffer: 64 * 1024 * 1024 });
}

function withCopy(fn) {
  const dir = mkdtempSync(join(tmpdir(), "rf-mutation-"));
  try {
    cpSync(root, dir, { recursive: true, filter: (src) => !/[\\/](node_modules|dist|test-results|playwright-report|coverage)([\\/]|$)/.test(src.slice(root.length)) });
    symlinkSync(join(root, "node_modules"), join(dir, "node_modules"), "dir");
    return fn(dir);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

function vitest(dir, tests) {
  const out = join(dir, "vitest-result.json");
  const r = run("npx", ["vitest", "run", ...tests, "--reporter=json", `--outputFile=${out}`], dir);
  let failed = [];
  let total = 0;
  try {
    const json = JSON.parse(readFileSync(out, "utf8"));
    total = json.numTotalTests;
    failed = json.testResults.flatMap((f) => f.assertionResults.filter((a) => a.status === "failed").map((a) => a.fullName));
  } catch {
    // No report means vitest did not run (config or syntax failure).
  }
  return { status: r.status, failed, total };
}

const rows = [];
let bad = 0;
const selected = MUTATIONS.filter((m) => !only || m.id === only);

// Baseline: the unmutated copy must pass, otherwise a failure proves nothing.
const allTests = [...new Set(selected.flatMap((m) => m.tests))];
const base = withCopy((dir) => vitest(dir, allTests));
if (base.status !== 0 || base.total === 0) {
  console.error(`Baseline copy does not pass (${base.failed.join("; ") || "no report"}). Aborting.`);
  process.exit(2);
}
console.log(`baseline ok (${base.total} tests)`);

for (const m of selected) {
  const res = withCopy((dir) => {
    const file = join(dir, m.file);
    const src = readFileSync(file, "utf8");
    const count = src.split(m.find).length - 1;
    if (count !== 1) return { error: `mutation target found ${count} times in ${m.file}` };
    writeFileSync(file, src.replace(m.find, () => m.replace));
    return vitest(dir, m.tests);
  });
  const caught = !res.error && res.status !== 0 && res.failed.length > 0;
  if (!caught) bad++;
  rows.push({ ...m, result: res.error ? `ERROR: ${res.error}` : caught ? "CAUGHT" : "NOT CAUGHT", failed: res.failed ?? [] });
  console.log(`${caught ? "CAUGHT    " : "NOT CAUGHT"} ${m.id} ${m.fix} (${(res.failed ?? []).length} failing)`);
}

const report = opt("--report");
if (report) {
  const esc = (t) => t.replace(/\|/g, "\\|");
  const lines = [
    "# Regression revert proof",
    "",
    "Generated by `node scripts/mutation-check.mjs --report <this file>`. For each fix, the script copies the working tree to a temp directory, disables that one fix there (the real tree is never modified), runs the guarding tests and requires them to fail. The unmutated copy passed first (" + base.total + " tests in the files below).",
    "",
    "| ID | Fix | Mutation applied in the copy | Result | Failing tests |",
    "| --- | --- | --- | --- | --- |",
    ...rows.map((r) => `| ${r.id} | ${esc(r.fix)} | \`${r.file}\`: \`${esc(r.find.slice(0, 70))}\` replaced | ${r.result} | ${r.failed.length ? esc(r.failed.slice(0, 4).join("; ")) + (r.failed.length > 4 ? ` (+${r.failed.length - 4} more)` : "") : "none"} |`),
    "",
    `Mutations: ${rows.length}, caught: ${rows.length - bad}, not caught: ${bad}.`,
    "",
  ];
  writeFileSync(report, lines.join("\n"));
}
process.exit(bad === 0 ? 0 : 1);
