import { describe, expect, it } from "vitest";
import { json, RUN_ID, routedFetch } from "../testing/fixtures";
import { createApiClient } from "./client";
import { readCsrfToken } from "./csrf";

describe("readCsrfToken", () => {
  it("reads the __Host- cookie among others", () => {
    expect(readCsrfToken("a=1; __Host-rf_csrf=tok%2B1; b=2")).toBe("tok+1");
  });
  it("ignores look-alike names and absent cookies", () => {
    expect(readCsrfToken("rf_csrf=x; __Host-rf_csrf_other=y")).toBeNull();
    expect(readCsrfToken("")).toBeNull();
  });
  it("returns null for a malformed value", () => {
    expect(readCsrfToken("__Host-rf_csrf=%E0%A4%A")).toBeNull();
  });
});

describe("client CSRF header", () => {
  const body = { contract_revision: RUN_ID, mode: "shadow", goal: "g", inputs: {} } as const;

  it("adds X-CSRF-Token to a mutation of the contract", async () => {
    const { fetch, calls } = routedFetch({ "POST /v1/runs": () => json({}, 202) });
    const api = createApiClient("http://localhost", fetch, () => "tok-1");
    await api.POST("/v1/runs", { body, params: { header: { "Idempotency-Key": "key-0000001" } } });
    expect(calls[0]?.headers.get("X-CSRF-Token")).toBe("tok-1");
  });

  it("never adds it to a read", async () => {
    const { fetch, calls } = routedFetch({ "GET /v1/runs": () => json({ items: [], next_cursor: null }) });
    const api = createApiClient("http://localhost", fetch, () => "tok-1");
    await api.GET("/v1/runs");
    expect(calls[0]?.headers.has("X-CSRF-Token")).toBe(false);
  });

  it("sends no header when the cookie is absent", async () => {
    const { fetch, calls } = routedFetch({ "POST /v1/runs": () => json({}, 202) });
    const api = createApiClient("http://localhost", fetch, () => null);
    await api.POST("/v1/runs", { body, params: { header: { "Idempotency-Key": "key-0000001" } } });
    expect(calls[0]?.headers.has("X-CSRF-Token")).toBe(false);
  });
});
