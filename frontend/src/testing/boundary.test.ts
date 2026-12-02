import { readdirSync, readFileSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { describe, expect, it } from "vitest";

const SRC = join(process.cwd(), "src");
const walk = (d: string): string[] =>
  readdirSync(d, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? walk(join(d, e.name)) : [join(d, e.name)]));

const isProduction = (f: string) => {
  const rel = relative(SRC, f).split(sep);
  return /\.(ts|tsx)$/.test(f) && rel[0] !== "testing" && !/\.test\.(ts|tsx)$/.test(f);
};

describe("test fixture boundary", () => {
  const production = walk(SRC).filter(isProduction);

  it("finds production sources to check", () => {
    expect(production.length).toBeGreaterThan(5);
  });

  it("no production module imports from src/testing", () => {
    const offenders = production.filter((f) => {
      const text = readFileSync(f, "utf8");
      return /from\s+["'][^"']*\/testing(\/[^"']*)?["']|import\(\s*["'][^"']*\/testing/.test(text);
    });
    expect(offenders.map((f) => relative(SRC, f))).toEqual([]);
  });

  it("the fixture marker appears only under src/testing", () => {
    const offenders = walk(SRC)
      .filter((f) => relative(SRC, f).split(sep)[0] !== "testing")
      .filter((f) => !/boundary\.test\.ts$/.test(f))
      .filter((f) => readFileSync(f, "utf8").includes("RF_TEST_FIXTURE_DO_NOT_SHIP"));
    expect(offenders).toEqual([]);
  });
});

describe("public contract boundary", () => {
  const all = walk(SRC).filter((f) => /\.(ts|tsx)$/.test(f) && !/boundary\.test\.ts$/.test(f));
  const generated = (f: string) => relative(SRC, f).split(sep).slice(0, 2).join("/") === "api/generated";

  it("no frontend code references the internal gateway contract", () => {
    const offenders = all.filter((f) => /openapi-gateway/i.test(readFileSync(f, "utf8")));
    expect(offenders.map((f) => relative(SRC, f))).toEqual([]);
  });

  it("scripts, config and the generated schema do not reference the gateway contract", () => {
    const root = process.cwd();
    const files = [
      ...readdirSync(join(root, "scripts")).map((n) => join(root, "scripts", n)),
      join(root, "package.json"),
      join(root, "vite.config.ts"),
      join(root, "playwright.config.ts"),
      ...all.filter(generated),
    ];
    const offenders = files.filter((f) => /openapi-gateway/i.test(readFileSync(f, "utf8")));
    expect(offenders.map((f) => relative(root, f))).toEqual([]);
  });

  it("the generator defaults to the public contract", () => {
    expect(readFileSync(join(process.cwd(), "scripts", "gen-api.mjs"), "utf8")).toContain('"../contracts/openapi.json"');
  });

  it("the committed schema is generated from the public contract (no hand edits to paths)", () => {
    const contract = JSON.parse(readFileSync(join(process.cwd(), "..", "contracts", "openapi.json"), "utf8")) as { paths: Record<string, unknown> };
    const schema = readFileSync(join(SRC, "api", "generated", "schema.ts"), "utf8");
    for (const p of Object.keys(contract.paths)) expect(schema).toContain(`"${p}": {`);
  });
});
