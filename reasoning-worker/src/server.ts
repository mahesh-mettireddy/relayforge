import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import { verifyServiceToken } from "./auth.js";
import { validateProposalRequest, type Limits } from "./validate.js";

export interface GatewayConfig {
  tokenSecret: Buffer;
  /** True only when a provider credential is configured. The credential value never enters this object. */
  providerConfigured: boolean;
  maxBodyBytes: number;
  limits: Limits;
  maxConcurrent: number;
  now: () => number;
}

const UNKNOWN = { state: "UNKNOWN", value: null } as const;
const UNKNOWN_USAGE = { input_tokens: UNKNOWN, output_tokens: UNKNOWN, cost: UNKNOWN };

function send(res: ServerResponse, status: number, body: unknown, headers: Record<string, string> = {}): void {
  const text = JSON.stringify(body);
  res.writeHead(status, { "content-type": "application/json", "cache-control": "no-store", ...headers });
  res.end(text);
}

async function readBody(req: IncomingMessage, max: number): Promise<Buffer | "TOO_LARGE"> {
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

export function createGateway(cfg: GatewayConfig): Server {
  let inFlight = 0;
  return createServer((req, res) => {
    void handle(req, res).catch(() => send(res, 500, { code: "INTERNAL_ERROR" }));
  });

  async function handle(req: IncomingMessage, res: ServerResponse): Promise<void> {
    const url = req.url ?? "";
    if (req.method === "GET" && url === "/health/live") return send(res, 200, { status: "ok" });
    if (req.method === "GET" && url === "/health/ready") {
      // Live without a provider key. Readiness reports model availability and never a key value (D-A10).
      return send(res, 200, { status: "ok", model_available: cfg.providerConfigured });
    }
    if (!(req.method === "POST" && url === "/internal/v1/proposals")) return send(res, 404, { code: "NOT_FOUND" });

    const auth = verifyServiceToken(req.headers.authorization, cfg.tokenSecret, Math.floor(cfg.now() / 1000));
    if (!auth.ok) return send(res, auth.status, { code: auth.status === 401 ? "SERVICE_AUTH_FAILED" : "FORBIDDEN" });

    if (inFlight >= cfg.maxConcurrent) return send(res, 429, { code: "RATE_LIMITED" }, { "retry-after": "1" });
    inFlight += 1;
    try {
      const body = await readBody(req, cfg.maxBodyBytes);
      if (body === "TOO_LARGE") return send(res, 413, { code: "PAYLOAD_TOO_LARGE" });
      let parsed: unknown;
      try {
        parsed = JSON.parse(body.toString("utf8"));
      } catch {
        return send(res, 422, { code: "VALIDATION_FAILED" });
      }
      const v = validateProposalRequest(parsed, cfg.limits);
      if (!v.ok) return send(res, 422, { code: "VALIDATION_FAILED", detail: v.reason });

      if (!cfg.providerConfigured) {
        // Typed failure. No fake proposal is ever produced (INV-20, D-A10).
        return send(res, 200, {
          request_id: v.value.request_id,
          status: "FAILED",
          proposal: null,
          failure: { code: "MODEL_UNAVAILABLE", retryable: true, safe_message: "No model provider is configured." },
          usage: UNKNOWN_USAGE,
          provider: { model_id_reported: null },
        });
      }
      // The provider call is added by TASK-08 after SPK-01 pins and verifies the Pi SDK.
      return send(res, 501, { code: "NOT_IMPLEMENTED" });
    } finally {
      inFlight -= 1;
    }
  }
}
