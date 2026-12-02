import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import { ReplayCache, verifyServiceToken } from "./auth.js";
import type { Settings } from "./config.js";
import { validateProposalRequest } from "./validate.js";

/**
 * Readiness is reported as four separate facts (RF-A05). A configured key does not mean the integration works.
 * `provider_integration` stays NOT_IMPLEMENTED until SPK-01 pins and verifies the Pi SDK and TASK-08 lands.
 */
export const PROVIDER_INTEGRATION: "NOT_IMPLEMENTED" | "READY" = "NOT_IMPLEMENTED";

export interface GatewayDeps {
  settings: Settings;
  now: () => number;
}

const UNKNOWN = { state: "UNKNOWN", value: null } as const;
const UNKNOWN_USAGE = { input_tokens: UNKNOWN, output_tokens: UNKNOWN, cost: UNKNOWN };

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

export function readiness(settings: Settings) {
  return {
    status: "ok",
    provider_credential: settings.providerKeyConfigured ? "configured" : "absent",
    provider_integration: PROVIDER_INTEGRATION === "READY" ? "ready" : "not_implemented",
    provider_availability: "unknown",
    model_available: false as boolean,
  };
}

export function createGateway(deps: GatewayDeps): Server {
  const { settings: s } = deps;
  const replay = new ReplayCache();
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
    if (req.method === "GET" && url === "/health/ready") return send(res, 200, readiness(s));
    if (!(req.method === "POST" && url === "/internal/v1/proposals")) return send(res, 404, { code: "NOT_FOUND" });

    const auth = verifyServiceToken(req.headers.authorization, s.auth, replay, Math.floor(deps.now() / 1000));
    if (!auth.ok) {
      // Only the status class is returned. The reason stays server-side as a code and never includes token content.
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

      // Typed failures with unknown usage. No proposal is fabricated and nothing is retried here (INV-20, D-A10).
      const failure = !s.providerKeyConfigured
        ? { code: "MODEL_UNAVAILABLE", retryable: false, safe_message: "No model provider credential is configured." }
        : { code: "MODEL_UNAVAILABLE", retryable: false, safe_message: "The provider integration is not implemented in this build." };
      return send(res, 200, {
        request_id: v.value.request_id,
        status: "FAILED",
        proposal: null,
        failure,
        usage: UNKNOWN_USAGE,
        provider: { model_id_reported: null },
      });
    } finally {
      inFlight -= 1;
    }
  }
}
