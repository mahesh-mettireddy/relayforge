import { describe, expect, it, vi } from "vitest";
import { EgressDenied, createGuardedFetch } from "../src/egress.js";

describe("egress guard", () => {
  const base = vi.fn(async () => new Response("ok"));
  const f = createGuardedFetch({ allowedHost: "API.Example.test", base: base as unknown as typeof fetch });

  it("allows only https to the configured host and forbids redirects", async () => {
    await f("https://api.example.test/v1/chat");
    expect(base).toHaveBeenCalledOnce();
    expect((base.mock.calls[0] as unknown[])[1]).toMatchObject({ redirect: "error" });
  });

  it.each([
    "http://api.example.test/v1",
    "https://other.example.test/v1",
    "https://api.example.test.evil.test/v1",
    "https://api.example.test:8443/v1",
    "https://user:pw@api.example.test/v1",
    "https://169.254.169.254/latest/meta-data",
    "not a url",
  ])("denies %s", (u) => {
    base.mockClear();
    expect(() => f(u)).toThrow(EgressDenied);
    expect(base).not.toHaveBeenCalled();
  });
});
