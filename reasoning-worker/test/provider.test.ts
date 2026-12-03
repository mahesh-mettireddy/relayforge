// Provider adapter protocol tests. The server is a TEST-ONLY local implementation of the provider wire format (wire-server.ts).
import { afterEach, describe, expect, it } from "vitest";
import { PiProvider, usageFrom, type ProviderCall } from "../src/provider.js";
import { startWire, type Script } from "./wire-server.js";

const CALL: ProviderCall = { system: "SYSTEM-PROMPT", user: "USER-CONTENT", maxOutputTokens: 321, timeoutMs: 3000 };
let closers: (() => void)[] = [];
afterEach(() => { closers.forEach((c) => c()); closers = []; });

async function setup(script: Script | (() => Script), over: { allowedHost?: string } = {}) {
  const w = await startWire(typeof script === "function" ? script : () => script);
  closers.push(w.close);
  const provider = new PiProvider(
    { providerId: "wire-test", modelId: "wire-model", allowedHost: over.allowedHost ?? w.host, apiKey: "wire-api-key-value" },
    { models: w.models, scheme: "http:" },
  );
  return { w, provider };
}

describe("PiProvider against a local wire-format server (test only)", () => {
  it("returns the text and the provider-reported usage as ACTUAL", async () => {
    const { w, provider } = await setup({ kind: "text", text: '{"kind":"finish"}', usage: { prompt_tokens: 123, completion_tokens: 45 } });
    const out = await provider.complete(CALL);
    expect(out).toMatchObject({ ok: true, text: '{"kind":"finish"}', modelIdReported: "wire-model-reported" });
    if (out.ok) expect(out.usage).toEqual({ input_tokens: { state: "ACTUAL", value: 123 }, output_tokens: { state: "ACTUAL", value: 45 } });
    expect(w.seen).toHaveLength(1);
  });

  it("keeps usage UNKNOWN when the provider reports none", async () => {
    const { provider } = await setup({ kind: "text", text: "{}", usage: null });
    const out = await provider.complete(CALL);
    expect(out.ok).toBe(true);
    expect(out.usage).toEqual({ input_tokens: { state: "UNKNOWN", value: null }, output_tokens: { state: "UNKNOWN", value: null } });
  });

  it("sends no tools, passes the output cap and uses the key only as the credential header", async () => {
    const { w, provider } = await setup({ kind: "text", text: "{}", usage: { prompt_tokens: 1, completion_tokens: 1 } });
    await provider.complete(CALL);
    const s = w.seen[0]!;
    expect(s.body["tools"]).toBeUndefined();
    expect(s.body["tool_choice"]).toBeUndefined();
    expect(JSON.stringify(s.body)).toContain("USER-CONTENT");
    expect(JSON.stringify(s.body)).not.toContain("wire-api-key-value");
    expect(Number(s.body["max_tokens"] ?? s.body["max_completion_tokens"])).toBe(321);
    expect(s.headers["authorization"]).toBe("Bearer wire-api-key-value");
  });

  it.each([
    [401, "AUTHENTICATION"], [403, "PERMISSION"], [404, "MODEL_NOT_FOUND"],
    [429, "QUOTA_OR_RATE_LIMIT"], [400, "PROVIDER_REJECTED"],
  ] as const)("reports a fixed diagnostic for HTTP %s", async (status, diagnostic) => {
    const { provider } = await setup({ kind: "http", status, body: '{"error":{"message":"private payload"}}' });
    const outcome = await provider.complete(CALL);
    expect(outcome).toMatchObject({ ok: false, diagnostic, httpStatus: status });
    expect(JSON.stringify(outcome)).not.toContain("private payload");
  });

  it("preserves only an allowlisted Google ErrorInfo reason on HTTP 400", async () => {
    const provider = new PiProvider({
      providerId: "google", modelId: "gemini-3.1-flash-lite",
      allowedHost: "generativelanguage.googleapis.com", apiKey: "synthetic-key",
    }, { base: async () => Response.json({ error: {
      code: 400, message: "private payload", details: [
        { "@type": "type.googleapis.com/google.rpc.ErrorInfo", domain: "googleapis.com", reason: "API_KEY_INVALID" },
      ],
    } }, { status: 400 }) });
    const outcome = await provider.complete(CALL);
    expect(outcome).toMatchObject({ ok: false, httpStatus: 400,
      googleReason: "API_KEY_INVALID", diagnostic: "AUTHENTICATION" });
    expect(JSON.stringify(outcome)).not.toContain("private payload");
  });

  it.each([
    ["ERR_TLS_CERT_ALTNAME_INVALID", "TLS"],
    ["UND_ERR_PROXY", "PROXY"],
    ["ENOTFOUND", "DNS"],
  ] as const)("keeps only a fixed transport diagnostic for %s", async (code, diagnostic) => {
    const provider = new PiProvider({
      providerId: "google", modelId: "gemini-3.1-flash-lite",
      allowedHost: "generativelanguage.googleapis.com", apiKey: "synthetic-key",
    }, { base: async () => {
      const cause = Object.assign(new Error("private transport detail"), { code });
      throw new TypeError("fetch failed", { cause });
    } });
    const outcome = await provider.complete(CALL);
    expect(outcome).toMatchObject({ ok: false, diagnostic });
    expect(JSON.stringify(outcome)).not.toContain("private transport detail");
  });

  it("maps a 429 to a retryable MODEL_RATE_LIMITED and does not retry inside the library", async () => {
    const { w, provider } = await setup({ kind: "http", status: 429, body: '{"error":{"message":"rate limit LEAK-ME"}}', headers: { "retry-after": "1" } });
    const out = await provider.complete(CALL);
    expect(out).toMatchObject({ ok: false, code: "MODEL_RATE_LIMITED", retryable: true });
    expect(JSON.stringify(out)).not.toContain("LEAK-ME");
    expect(w.seen).toHaveLength(1);
  });

  it("maps a 500 to a non-retryable PROVIDER_ERROR with unknown usage and no provider text", async () => {
    const { w, provider } = await setup({ kind: "http", status: 500, body: '{"error":{"message":"internal LEAK-ME"}}' });
    const out = await provider.complete(CALL);
    expect(out).toMatchObject({ ok: false, code: "PROVIDER_ERROR", retryable: false });
    expect(out.usage.input_tokens.state).toBe("UNKNOWN");
    expect(JSON.stringify(out)).not.toContain("LEAK-ME");
    expect(w.seen).toHaveLength(1);
  });

  it("maps a stalled provider to MODEL_TIMEOUT", async () => {
    const { provider } = await setup({ kind: "hang" });
    const out = await provider.complete({ ...CALL, timeoutMs: 400 });
    expect(out).toMatchObject({ ok: false, code: "MODEL_TIMEOUT", retryable: true });
  });

  it("treats a truncated answer (finish_reason length) as invalid output but keeps the usage that was reported", async () => {
    const { provider } = await setup({ kind: "text", text: '{"kind":', finish: "length", usage: { prompt_tokens: 10, completion_tokens: 321 } });
    const out = await provider.complete(CALL);
    expect(out).toMatchObject({ ok: false, code: "MODEL_OUTPUT_INVALID", retryable: false });
    expect(out.usage.output_tokens).toEqual({ state: "ACTUAL", value: 321 });
  });

  it("makes no request when the model host is not the configured host (egress allowlist)", async () => {
    const { w, provider } = await setup({ kind: "text", text: "{}" }, { allowedHost: "api.other.example" });
    expect(await provider.complete(CALL)).toMatchObject({ ok: false, code: "MODEL_UNAVAILABLE", retryable: false });
    expect(w.seen).toHaveLength(0);
  });

  it("makes no request for an unknown model", async () => {
    const { w } = await setup({ kind: "text", text: "{}" });
    const p = new PiProvider({ providerId: "wire-test", modelId: "missing", allowedHost: w.host, apiKey: "k-value-1" }, { models: w.models, scheme: "http:" });
    expect(await p.complete(CALL)).toMatchObject({ ok: false, code: "MODEL_UNAVAILABLE" });
    expect(w.seen).toHaveLength(0);
  });
});

describe("usageFrom", () => {
  it("sums cached input, and treats zero or missing as unknown, never as free", () => {
    expect(usageFrom({ input: 10, cacheRead: 5, cacheWrite: 2, output: 7 })).toEqual({ input_tokens: { state: "ACTUAL", value: 17 }, output_tokens: { state: "ACTUAL", value: 7 } });
    expect(usageFrom({ input: 0, cacheRead: 0, cacheWrite: 0, output: 0 }).input_tokens.state).toBe("UNKNOWN");
    expect(usageFrom(undefined).output_tokens.state).toBe("UNKNOWN");
    expect(usageFrom({ input: Number.NaN, output: -3 }).output_tokens.state).toBe("UNKNOWN");
  });
});

it.each([
  [["gemini-3.1-flash-lite-001"], "gemini-3.1-flash-lite-001"],
  [[undefined], null],
  [["gemini-3.1-flash-lite\nfixture"], null],
  [["other-provider-model"], null],
  [["gemini-3.1-flash-lite-001", "other-provider-model"], null],
  [["other-provider-model", "gemini-3.1-flash-lite-001"], null],
  [["gemini-3.1-flash-lite-001", "gemini-3.1-flash-lite-002"], null],
] as const)("uses the guarded Gemini fetch with reported metadata %j", async (versions, reportedVersion) => {
  const requests: Request[] = [];
  const provider = new PiProvider({
    providerId: "google",
    modelId: "gemini-3.1-flash-lite",
    allowedHost: "generativelanguage.googleapis.com",
    apiKey: "synthetic-google-key",
  }, {
    base: async (input, init) => {
      requests.push(new Request(input, init));
      const chunk = {
        candidates: [{
          index: 0,
          content: { role: "model", parts: [{ text: '{"kind":"finish"}' }] },
          finishReason: "STOP",
        }],
        usageMetadata: {
          promptTokenCount: 19, cachedContentTokenCount: 3, candidatesTokenCount: 7, totalTokenCount: 26,
          thoughtsTokenCount: 2,
        },
      };
      const frames = versions.slice(0, -1).map((modelVersion) => ({ modelVersion }));
      const payload = [...frames, { ...chunk, modelVersion: versions.at(-1) }]
        .map((frame) => `data: ${JSON.stringify(frame)}\r\n\r\n`).join("");
      const encoder = new TextEncoder();
      const body = new ReadableStream({
        start(controller) {
          for (let offset = 0; offset < payload.length; offset += 13) {
            controller.enqueue(encoder.encode(payload.slice(offset, offset + 13)));
          }
          controller.close();
        },
      });
      return new Response(body, {
        headers: { "content-type": "text/event-stream" },
      });
    },
  });

  const outcome = await provider.complete(CALL);
  expect(outcome).toMatchObject({
    ok: true,
    text: '{"kind":"finish"}',
    modelIdReported: reportedVersion,
    usage: { input_tokens: { state: "ACTUAL", value: 19 }, output_tokens: { state: "ACTUAL", value: 9 } },
  });
  expect(requests).toHaveLength(1);
  const request = requests[0]!;
  const url = new URL(request.url);
  expect(url.origin).toBe("https://generativelanguage.googleapis.com");
  expect(url.pathname).toBe("/v1beta/models/gemini-3.1-flash-lite:streamGenerateContent");
  expect(request.redirect).toBe("error");
  expect(request.headers.get("x-goog-api-key")).toBe("synthetic-google-key");
  expect(request.url).not.toContain("synthetic-google-key");
  const body: unknown = await request.json();
  expect(JSON.stringify(body)).not.toContain("synthetic-google-key");
  expect(body).toMatchObject({ generationConfig: { maxOutputTokens: CALL.maxOutputTokens } });
  expect(body).not.toHaveProperty("tools");
});
