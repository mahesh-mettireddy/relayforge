import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const root = new URL("..", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1");

function walk(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? walk(join(dir, e.name)) : [join(dir, e.name)]));
}

describe("production artifact exclusions (RF-A02, RF-A08)", () => {
  it("source contains no token signing function", () => {
    for (const f of walk(join(root, "src"))) {
      const text = readFileSync(f, "utf8");
      expect(text, f).not.toMatch(/\.digest\("base64url"\)/);
      expect(text, f).not.toMatch(/function\s+sign/i);
    }
  });

  it("the production build contains only compiled sources: no tests, helpers, fixtures or dev dependencies", () => {
    execFileSync(process.execPath, [join(root, "node_modules", "typescript", "bin", "tsc"), "-p", "tsconfig.build.json"], { cwd: root });
    const dist = join(root, "dist");
    expect(existsSync(dist)).toBe(true);
    const files = walk(dist).map((f) => f.slice(dist.length + 1).replaceAll("\\", "/"));
    expect(files.length).toBeGreaterThan(0);
    for (const f of files) {
      expect(f).not.toMatch(/test|helper|fixture|vitest/i);
      expect(readFileSync(join(dist, f), "utf8")).not.toMatch(/vitest|test-secret-not-a-real|vector-secret/);
    }
  });
});
