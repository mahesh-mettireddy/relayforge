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
