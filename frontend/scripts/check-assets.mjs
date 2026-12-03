#!/usr/bin/env node
// Production asset audit. Scans a built dist directory and exits 1 on any finding:
//  - secrets (private keys, bearer tokens, cloud keys, client secrets, password assignments)
//  - test fixtures (marker, fixture identities, UUIDs recorded in src/testing/realBackend/captures.json)
//  - source maps and files that are not html, js or css
//  - absolute API URLs (every API call must be relative and same-origin) and localhost origins
// Usage: node scripts/check-assets.mjs [distDir]   (default: dist)
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const dist = resolve(process.argv[2] ?? join(root, "dist"));
if (!existsSync(dist)) {
  console.error(`check-assets: ${dist} does not exist. Run the build first.`);
  process.exit(2);
}

const walk = (d) => readdirSync(d, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? walk(join(d, e.name)) : [join(d, e.name)]));
const files = walk(dist);

const SECRETS = [
  ["private key", /-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----/],
  ["bearer token", /\bBearer\s+[A-Za-z0-9._~+/=-]{20,}/],
  ["AWS access key id", /\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/],
  ["JWT", /\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}/],
  ["client secret assignment", /client[_-]?secret["']?\s*[:=]\s*["'][^"'\s]{8,}["']/i],
  ["password assignment", /\bpassword["']?\s*[:=]\s*["'][^"'\s]{4,}["']/i],
  ["password in URL", /[a-z][a-z0-9+.-]*:\/\/[^/\s:@"']+:[^/\s@"']+@[^/\s"']+/i],
  ["GitHub token", /\bgh[pousr]_[A-Za-z0-9]{30,}\b/],
  ["Slack token", /\bxox[abprs]-[A-Za-z0-9-]{10,}/],
];

const FIXTURES = ["RF_TEST_FIXTURE_DO_NOT_SHIP", "ci-user@example.test", "E2E Fixture User", "e2e-principal", "e2e-ws-a", "e2e-ws-b", "src/testing", "realBackend"];
const capturesPath = join(root, "src/testing/realBackend/captures.json");
if (existsSync(capturesPath)) {
  const uuids = readFileSync(capturesPath, "utf8").match(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/g) ?? [];
  FIXTURES.push(...new Set(uuids));
}

// Absolute URLs that are not API calls: XML namespaces and documentation or attribution links inside bundled libraries
// (tailwind and router banners, React Flow attribution, Redux error pages from recharts). They are strings, never fetched.
const URL_ALLOW = [/^https?:\/\/(www\.)?w3\.org\//, /^https?:\/\/(react\.dev|reactjs\.org|developer\.mozilla\.org|github\.com|reactflow\.dev|xyflow\.com|recharts\.org|tailwindcss\.com|reactrouter\.com|redux\.js\.org|redux-toolkit\.js\.org|bit\.ly)(\/|$|\?)/, /^https:\/\/\$\{[a-z]\}flow\.dev\//, /^https?:\/\/(www\.)?(example\.com|localhost)\/?$/];

const findings = [];
const add = (file, kind, detail) => findings.push(`${file.slice(dist.length + 1) || file}: ${kind}${detail ? ` (${detail})` : ""}`);

for (const f of files) {
  if (f.endsWith(".map")) add(f, "source map shipped");
  if (!/\.(html|js|css)$/.test(f)) {
    if (!f.endsWith(".map")) add(f, "unexpected file type");
    continue;
  }
  const text = readFileSync(f, "utf8");
  if (/\/\/# sourceMappingURL=/.test(text) || /\/\*# sourceMappingURL=/.test(text)) add(f, "sourceMappingURL reference");
  for (const [kind, re] of SECRETS) {
    const m = re.exec(text);
    if (m) add(f, `secret pattern: ${kind}`, `${m[0].slice(0, 12)}...`);
  }
  for (const needle of FIXTURES) if (text.includes(needle)) add(f, "test fixture", needle);
  for (const u of new Set(text.match(/https?:\/\/[^\s"'`)<>\\]+/g) ?? [])) {
    if (/^https?:\/\/(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])/.test(u) && !URL_ALLOW.some((a) => a.test(u))) add(f, "localhost origin", u);
    else if (/\/(v1|auth|health)(\/|$)/.test(u)) add(f, "absolute API URL", u);
    else if (!URL_ALLOW.some((a) => a.test(u))) add(f, "unreviewed absolute URL", u);
  }
}

if (findings.length) {
  console.error(`check-assets: ${findings.length} finding(s) in ${dist}`);
  for (const x of findings) console.error(`  ${x}`);
  process.exit(1);
}
console.log(`check-assets: ${files.length} files in ${dist} have no secrets, test fixtures, source maps or absolute API URLs`);
