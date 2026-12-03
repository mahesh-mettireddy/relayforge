import type { Context, Models } from "@earendil-works/pi-ai";
import { builtinModels } from "@earendil-works/pi-ai/providers/all";
import { EgressDenied, createGuardedFetch } from "./egress.js";

/**
 * Pi provider adapter (SPK-01, TASK-08, TASK-26). Uses the lower-level model API of `@earendil-works/pi-ai` only.
 * No tools are passed, so nothing can be called and nothing is executed. Retries are disabled in the library: a retry
 * decision belongs to the workflow, which also reserves budget for it (D-A10).
 * Usage is copied from the provider response. A value the provider did not report stays UNKNOWN. Nothing is estimated here.
 */
export type Count = { state: "ACTUAL"; value: number } | { state: "UNKNOWN"; value: null };
export interface ProviderUsage {
  input_tokens: Count;
  output_tokens: Count;
}
export const UNKNOWN_COUNT: Count = { state: "UNKNOWN", value: null };
export const UNKNOWN_PROVIDER_USAGE: ProviderUsage = { input_tokens: UNKNOWN_COUNT, output_tokens: UNKNOWN_COUNT };

export type ProviderDiagnostic =
  | "AUTHENTICATION" | "PERMISSION" | "MODEL_NOT_FOUND" | "QUOTA_OR_RATE_LIMIT"
  | "PROXY" | "TLS" | "DNS" | "EGRESS_DENIED" | "PROVIDER_REJECTED";

const GOOGLE_ERROR_REASONS = [
  "API_KEY_INVALID", "API_KEY_SERVICE_BLOCKED", "SERVICE_DISABLED",
  "CONSUMER_INVALID", "BILLING_DISABLED", "RATE_LIMIT_EXCEEDED", "QUOTA_EXCEEDED",
] as const;
type GoogleErrorReason = (typeof GOOGLE_ERROR_REASONS)[number];

async function googleErrorReason(response: Response): Promise<GoogleErrorReason | undefined> {
  if (!response.headers.get("content-type")?.startsWith("application/json")) return;
  const reader = response.clone().body?.getReader();
  if (!reader) return;
  const decoder = new TextDecoder();
  let body = "", bytes = 0;
  try {
    for (;;) {
      const chunk = await reader.read();
      if (chunk.done) break;
      bytes += chunk.value.byteLength;
      if (bytes > 8192) return;
      body += decoder.decode(chunk.value, { stream: true });
    }
    const details: unknown = JSON.parse(body + decoder.decode()).error?.details;
    if (!Array.isArray(details)) return;
    return GOOGLE_ERROR_REASONS.find(reason => details.some(detail =>
      detail?.["@type"] === "type.googleapis.com/google.rpc.ErrorInfo" &&
      detail.domain === "googleapis.com" && detail.reason === reason));
  } catch {
    // Pi handles the original response. Evidence only carries known Google reasons.
  } finally {
    void reader.cancel().catch(() => {});
  }
}

function httpDiagnostic(status: number): ProviderDiagnostic {
  switch (status) {
    case 401: return "AUTHENTICATION";
    case 403: return "PERMISSION";
    case 404: return "MODEL_NOT_FOUND";
    case 407: return "PROXY";
    case 429: return "QUOTA_OR_RATE_LIMIT";
    default: return "PROVIDER_REJECTED";
  }
}

function transportDiagnostic(error: unknown): ProviderDiagnostic | undefined {
  if (error instanceof EgressDenied) return "EGRESS_DENIED";
  for (let current = error, depth = 0; current instanceof Error && depth < 4; depth++, current = current.cause) {
    const code = "code" in current ? current.code : undefined;
    if (/^ERR_TLS_|^CERT_|^UNABLE_TO_VERIFY_|^SELF_SIGNED_|^DEPTH_ZERO_SELF_SIGNED_|^UNABLE_TO_GET_ISSUER_CERT/.test(String(code))) return "TLS";
    if (code === "ENOTFOUND" || code === "EAI_AGAIN") return "DNS";
    if (code === "UND_ERR_PROXY" || /^Proxy response \(\d{3}\)/.test(current.message)) return "PROXY";
  }
  return undefined;
}

export type FailureCode = "MODEL_UNAVAILABLE" | "PROVIDER_ERROR" | "MODEL_TIMEOUT" | "MODEL_RATE_LIMITED" | "MODEL_OUTPUT_INVALID";
export type ProviderOutcome =
  | { ok: true; text: string; usage: ProviderUsage; modelIdReported: string | null }
  | { ok: false; diagnostic?: ProviderDiagnostic | undefined; httpStatus?: number | undefined; googleReason?: GoogleErrorReason | undefined; code: FailureCode; retryable: boolean; usage: ProviderUsage; modelIdReported: string | null };

export interface ProviderCall {
  system: string;
  user: string;
  maxOutputTokens: number;
  timeoutMs: number;
}

export interface ModelProvider {
  complete(call: ProviderCall): Promise<ProviderOutcome>;
}

export interface PiProviderConfig {
  providerId: string;
  modelId: string;
  /** `host` or `host:port` of the single permitted provider endpoint. */
  allowedHost: string;
  apiKey: string;
}

export interface PiProviderDeps {
  /** Tests only: a Models collection with a local wire-format server. Production uses the built-in catalog. */
  models?: Models;
  scheme?: "https:" | "http:";
  base?: typeof globalThis.fetch;
}

const fail = (code: FailureCode, retryable: boolean, usage: ProviderUsage = UNKNOWN_PROVIDER_USAGE, modelIdReported: string | null = null): Extract<ProviderOutcome, { ok: false }> => ({
  ok: false, code, retryable, usage, modelIdReported,
});

const count = (n: unknown): Count => (typeof n === "number" && Number.isSafeInteger(n) && n > 0 ? { state: "ACTUAL", value: n } : UNKNOWN_COUNT);

/** Only a positive number counts as reported. A zero from a failed or aborted call is "not reported", never "free". */
export function usageFrom(u: { input?: number; cacheRead?: number; cacheWrite?: number; output?: number } | undefined): ProviderUsage {
  if (!u) return UNKNOWN_PROVIDER_USAGE;
  const input = [u.input, u.cacheRead, u.cacheWrite].reduce<number>((a, b) => a + (typeof b === "number" && Number.isFinite(b) && b > 0 ? b : 0), 0);
  return { input_tokens: count(input), output_tokens: count(u.output) };
}

/** The message text is classified only. It is never returned, because provider errors can echo request content. */
function classify(message: string | undefined): { code: FailureCode; retryable: boolean } {
  const m = (message ?? "").toLowerCase();
  if (/\b429\b|rate.?limit|too many requests/.test(m)) return { code: "MODEL_RATE_LIMITED", retryable: true };
  if (/timed? ?out|timeout|aborted|abort/.test(m)) return { code: "MODEL_TIMEOUT", retryable: true };
  return { code: "PROVIDER_ERROR", retryable: false };
}

/** Pi's Google adapter consumes the SSE stream but does not surface Gemini's modelVersion. */
function observeGeminiVersion(fetch: typeof globalThis.fetch, report: (version: string | null) => void): typeof globalThis.fetch {
  return async (input, init) => {
    const response = await fetch(input, init);
    if (!response.ok || !response.body || !response.headers.get("content-type")?.startsWith("text/event-stream")) return response;
    // Observe the same stream Pi consumes, retaining at most one bounded Gemini JSON line.
    const decoder = new TextDecoder();
    let line: string | null = "";
    const inspect = (text: string) => {
      const parts = text.split("\n");
      for (const [index, part] of parts.entries()) {
        line = line !== null && line.length + part.length <= 64 * 1024 ? line + part : null;
        if (index === parts.length - 1) break;
        if (line?.startsWith("data:")) {
          try {
            const frame: unknown = JSON.parse(line.slice(5));
            if (frame && typeof frame === "object" && "modelVersion" in frame) {
              const version = frame.modelVersion;
              report(typeof version === "string" && /^gemini-[a-z0-9.-]{1,80}$/.test(version) ? version : null);
            }
          } catch {
            // Pi remains responsible for parsing and validating the provider response.
          }
        }
        line = "";
      }
    };
    const body = response.body.pipeThrough(new TransformStream<Uint8Array, Uint8Array>({
      transform(chunk, controller) {
        inspect(decoder.decode(chunk, { stream: true }));
        controller.enqueue(chunk);
      },
      flush() { inspect(decoder.decode() + "\n"); },
    }));
    return new Response(body, { status: response.status, statusText: response.statusText, headers: response.headers });
  };
}

export class PiProvider implements ModelProvider {
  private readonly models: Models;
  private readonly fetchImpl: typeof globalThis.fetch;

  constructor(private readonly cfg: PiProviderConfig, deps: PiProviderDeps = {}) {
    this.models = deps.models ?? builtinModels();
    this.fetchImpl = createGuardedFetch({ allowedHost: cfg.allowedHost, ...(deps.scheme ? { scheme: deps.scheme } : {}), ...(deps.base ? { base: deps.base } : {}) });
  }

  /** The configured model must exist and must live on the permitted host. Otherwise no request is made. */
  private resolve() {
    const model = this.models.getModel(this.cfg.providerId, this.cfg.modelId);
    if (!model) return null;
    try {
      if (new URL(model.baseUrl).host.toLowerCase() !== this.cfg.allowedHost.toLowerCase()) return null;
    } catch {
      return null;
    }
    return model;
  }

  async complete(call: ProviderCall): Promise<ProviderOutcome> {
    const model = this.resolve();
    if (!model) return fail("MODEL_UNAVAILABLE", false);
    const context: Context = { systemPrompt: call.system, messages: [{ role: "user", content: call.user, timestamp: Date.now() }] };
    const geminiVersions = new Set<string | null>();
    const isGemini = model.api === "google-generative-ai" && this.cfg.providerId === "google";
    const fetch = isGemini ? observeGeminiVersion(this.fetchImpl, (version) => {
      if (geminiVersions.size < 2) geminiVersions.add(version);
    }) : this.fetchImpl;
    let diagnostic: ProviderDiagnostic | undefined;
    let httpStatus: number | undefined;
    let googleReason: GoogleErrorReason | undefined;
    const observedFetch: typeof globalThis.fetch = async (input, init) => {
      try {
        const response = await fetch(input, init);
        if (!response.ok) {
          httpStatus = response.status;
          diagnostic = httpDiagnostic(httpStatus);
          if (isGemini) {
            googleReason = await googleErrorReason(response);
            if (googleReason === "API_KEY_INVALID") diagnostic = "AUTHENTICATION";
          }
        }
        return response;
      } catch (error) {
        diagnostic = transportDiagnostic(error);
        throw error;
      }
    };
    try {
      const msg = await this.models.complete(model, context, {
        apiKey: this.cfg.apiKey,
        fetch: observedFetch,
        signal: AbortSignal.timeout(call.timeoutMs),
        timeoutMs: call.timeoutMs,
        maxRetries: 0,
        maxTokens: call.maxOutputTokens,
      });
      const usage = usageFrom(msg.usage);
      const reported = isGemini ? (geminiVersions.size === 1 ? geminiVersions.values().next().value ?? null : null)
        : typeof msg.responseModel === "string" && msg.responseModel.length <= 200 ? msg.responseModel : null;
      if (msg.stopReason === "error" || msg.stopReason === "aborted") {
        const c = classify(msg.errorMessage);
        return { ...fail(c.code, c.retryable, usage, reported), diagnostic, httpStatus, googleReason };
      }
      if (msg.stopReason !== "stop") return fail("MODEL_OUTPUT_INVALID", false, usage, reported); // length, toolUse, pending, deferred
      if (msg.content.some((b) => b.type === "toolCall")) return fail("MODEL_OUTPUT_INVALID", false, usage, reported);
      const text = msg.content.flatMap((b) => (b.type === "text" ? [b.text] : [])).join("");
      return { ok: true, text, usage, modelIdReported: reported };
    } catch (e) {
      if (e instanceof EgressDenied) return { ...fail("PROVIDER_ERROR", false), diagnostic, httpStatus, googleReason };
      const c = classify(e instanceof Error ? e.message : undefined);
      return { ...fail(c.code, c.retryable), diagnostic, httpStatus, googleReason };
    }
  }
}
