// Fails if test fixtures leaked into the production bundle.
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

const MARKER = "RF_TEST_FIXTURE_DO_NOT_SHIP";
const walk = (d) =>
  readdirSync(d, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? walk(join(d, e.name)) : [join(d, e.name)]));
const bad = walk("dist").filter((f) => /\.(js|css|html|map)$/.test(f) && readFileSync(f, "utf8").includes(MARKER));
if (bad.length) {
  console.error(`test fixture marker found in production output: ${bad.join(", ")}`);
  process.exit(1);
}
console.log("dist is free of test fixtures");
