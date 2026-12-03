import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import { ReplayCache, verifyServiceToken } from "./auth.js";
import type { Settings } from "./config.js";
import { SYSTEM_PROMPT, buildUserMessage } from "./prompt.js";
import { parseModelProposal } from "./proposal.js";
import { UNKNOWN_COUNT, type FailureCode, type ProviderDiagnostic, type ModelProvider, type ProviderUsage } from "./provider.js";
import { validateProposalRequest } from "./validate.js";

export interface GatewayDeps {
  settings: Settings;
  now: () => number;
  /** Absent when no provider credential is configured. Then every proposal request is a typed MODEL_UNAVAILABLE. */
  provider?: ModelProvider;
  /** Safe counters only: sizes, usage, latency, outcome code. Never prompt or response content. */
  log?: (entry: Record<string, unknown>) => void;
}

const usageDoc = (u: ProviderUsage | null, latencyMs: number | null) => ({
  input_tokens: u?.input_tokens ?? UNKNOWN_COUNT,
  output_tokens: u?.output_tokens ?? UNKNOWN_COUNT,
  cost: { amount: null, currency: null, state: "UNKNOWN" }, // pricing is not reported by the provider response contract
  latency_ms: latencyMs,
});

const SAFE_MESSAGES: Record<FailureCode, string> = {
  MODEL_UNAVAILABLE: "The model is not available.",
  PROVIDER_ERROR: "The model provider returned an error.",
  MODEL_TIMEOUT: "The model provider did not answer in time.",
  MODEL_RATE_LIMITED: "The model provider rate limited the request.",
  MODEL_OUTPUT_INVALID: "The model output did not match the proposal schema.",
};

type Availability = "unknown" | "available" | "unavailable";

function send(res: ServerResponse, status: number, body: unknown, headers: Record<string, string> = {}): void {
  res.writeHead(status, { "content-type": "application/json", "cache-control": "no-store", ...headers });
  res.end(JSON.stringify(body));
}

async function readBody(req: IncomingMessage, max: number): Promise<Buffer | "TOO_LARGE"> {
  const declared = Number(req.headers["content-length"] ?? 0);
  if (Number.isFinite(declared) && declared > max) return "TOO_LARGE";
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of req) {
    const b = chunk as Buffer;
    size += b.length;
    if (size > max) return "TOO_LARGE";
    chunks.push(b);
  }
  return Buffer.concat(chunks);
}

export function readiness(settings: Settings, hasProvider: boolean, availability: Availability) {
  return {
    status: "ok",
    provider_credential: settings.providerKeyConfigured ? "configured" : "absent",
    provider_integration: hasProvider ? "ready" : "not_implemented",
    provider_availability: availability,
    model_available: availability === "available",
  };
}

export function createGateway(deps: GatewayDeps): Server {
  const { settings: s } = deps;
  const replay = new ReplayCache(s.replayCacheCapacity);
  let availability: Availability = "unknown";
  let inFlight = 0;
  const server = createServer((req, res) => {
    void handle(req, res).catch(() => {
      if (!res.headersSent) send(res, 500, { code: "INTERNAL_ERROR" });
    });
  });
  server.requestTimeout = s.requestTimeoutMs;
  server.headersTimeout = s.headersTimeoutMs;
  server.timeout = s.socketTimeoutMs;
  server.keepAliveTimeout = 5000;
  server.maxHeadersCount = 50;
  return server;

  async function handle(req: IncomingMessage, res: ServerResponse): Promise<void> {
    const url = req.url ?? "";
    if (req.method === "GET" && url === "/health/live") return send(res, 200, { status: "ok" });
    if (req.method === "GET" && url === "/health/ready") return send(res, 200, readiness(s, deps.provider !== undefined, availability));
    if (!(req.method === "POST" && url === "/internal/v1/proposals")) return send(res, 404, { code: "NOT_FOUND" });

    const auth = verifyServiceToken(req.headers.authorization, s.auth, replay, Math.floor(deps.now() / 1000));
    if (!auth.ok) {
      // Only the status class is returned. The reason stays server-side as a code and never includes token content.
      if (auth.status === 503) deps.log?.({ level: "warn", msg: "service token refused", reason: auth.reason });
      if (auth.status === 503) return send(res, 503, { code: "OVERLOADED" }, { "retry-after": "5" }); // replay cache full: fail closed
      return send(res, auth.status, { code: auth.status === 401 ? "SERVICE_AUTH_FAILED" : "FORBIDDEN" });
    }
    if (inFlight >= s.maxConcurrent) return send(res, 429, { code: "RATE_LIMITED" }, { "retry-after": "1" });
    inFlight += 1;
    try {
      const body = await readBody(req, s.maxBodyBytes);
      if (body === "TOO_LARGE") return send(res, 413, { code: "PAYLOAD_TOO_LARGE" });
      let parsed: unknown;
      try {
        parsed = JSON.parse(body.toString("utf8"));
      } catch {
        return send(res, 422, { code: "VALIDATION_FAILED", detail: "request: not valid JSON" });
      }
      const v = validateProposalRequest(parsed, s.limits);
      if (!v.ok) return send(res, 422, { code: "VALIDATION_FAILED", detail: v.reason });

      const pr = v.value;
      const failed = (code: FailureCode, retryable: boolean, usage: ProviderUsage | null, model: string | null, latency: number | null, diagnostic?: ProviderDiagnostic, httpStatus?: number, googleReason?: string) =>
        send(res, 200, {
          request_id: pr.request_id,
          status: "FAILED",
          proposal: null,
          failure: { code, retryable, safe_message: SAFE_MESSAGES[code], ...(diagnostic ? { diagnostic } : {}),
            ...(httpStatus ? { http_status: httpStatus } : {}), ...(googleReason ? { google_reason: googleReason } : {}) },
          usage: usageDoc(usage, latency),
          provider: { model_id_reported: model },
        });
      // No provider: a typed failure with unknown usage. No proposal is fabricated and nothing is retried here (INV-20, D-A10).
      if (!deps.provider) return failed("MODEL_UNAVAILABLE", false, null, null, null);

      const started = deps.now();
      const out = await deps.provider.complete({
        system: SYSTEM_PROMPT,
        user: buildUserMessage(pr),
        maxOutputTokens: pr.budget.max_output_tokens,
        timeoutMs: Math.max(1000, Math.min(pr.budget.deadline_ms, s.socketTimeoutMs - 1000)),
      });
      const latency = Math.max(0, deps.now() - started);
      const log = (outcome: string) =>
        deps.log?.({ level: "info", msg: "proposal", outcome, latency_ms: latency, input_tokens: out.usage.input_tokens.value, output_tokens: out.usage.output_tokens.value });
      if (!out.ok) {
        availability = out.code === "MODEL_UNAVAILABLE" || out.code === "PROVIDER_ERROR" ? "unavailable" : availability;
        log(out.code);
        return failed(out.code, out.retryable, out.usage, out.modelIdReported, latency, out.diagnostic, out.httpStatus, out.googleReason);
      }
      availability = "available"; // the provider answered. Schema validity is a separate fact.
      const pp = parseModelProposal(out.text, pr);
      if (!pp.ok) {
        log("MODEL_OUTPUT_INVALID");
        return failed("MODEL_OUTPUT_INVALID", false, out.usage, out.modelIdReported, latency);
      }
      log("OK");
      return send(res, 200, {
        request_id: pr.request_id,
        status: "OK",
        proposal: pp.proposal,
        failure: null,
        usage: usageDoc(out.usage, latency),
        provider: { model_id_reported: out.modelIdReported },
      });
    } finally {
      inFlight -= 1;
    }
  }
}
