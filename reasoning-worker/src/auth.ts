import { createHmac, timingSafeEqual } from "node:crypto";

export const AUDIENCE = "pi-gateway";
export const OPERATION = "proposals:generate";
export const MAX_LIFETIME_SECONDS = 60;
export const MAX_TOKEN_CHARS = 2048;
const CLOCK_SKEW_SECONDS = 5;
const B64URL = /^[A-Za-z0-9_-]+$/;

export interface AuthPolicy {
  /** Accepted signing keys by key ID. Rotation: configure the new key first, switch the issuer, then drop the old key. */
  keys: ReadonlyMap<string, Buffer>;
  /** Key ID assumed when the token header has no `kid`. */
  defaultKid: string;
  issuer: string;
  /** Worker service identities that may call the gateway. Any other subject is forbidden. */
  allowedSubjects: ReadonlySet<string>;
}

export type AuthFailure = "REPLAY_CACHE_FULL" | "MALFORMED" | "BAD_SIGNATURE" | "BAD_CLAIMS" | "EXPIRED" | "REPLAY" | "SUBJECT_FORBIDDEN" | "OPERATION_FORBIDDEN";
export type AuthResult = { ok: true; subject: string } | { ok: false; status: 401 | 403 | 503; reason: AuthFailure };

const fail = (status: 401 | 403 | 503, reason: AuthFailure): AuthResult => ({ ok: false, status, reason });

/** Re-encoding must reproduce the segment exactly. This rejects padding, whitespace and non-canonical encodings. */
function decodeCanonical(segment: string): Buffer | null {
  if (segment.length === 0 || !B64URL.test(segment)) return null;
  const buf = Buffer.from(segment, "base64url");
  return buf.toString("base64url") === segment ? buf : null;
}

function parseObject(segment: string): Record<string, unknown> | null {
  const buf = decodeCanonical(segment);
  if (!buf) return null;
  try {
    const v: unknown = JSON.parse(buf.toString("utf8"));
    return typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

const safeInt = (v: unknown): v is number => typeof v === "number" && Number.isSafeInteger(v) && v >= 0;

/**
 * Bounded record of token IDs seen inside their lifetime. A token whose `jti` was already accepted is rejected.
 * The record is per process and in memory, so it is a defence in depth and not a distributed replay guarantee.
 * The 60 s lifetime is the outer bound (SEC-91). With several gateway replicas a token may be replayed once per replica.
 */
export class ReplayCache {
  private readonly seen = new Map<string, number>();
  constructor(private readonly capacity = 10_000) {}

  /**
   * Returns "ok" when the id is new, "replay" when it was already used inside its lifetime and "full" when the cache holds
   * `capacity` unexpired ids. Tokens may carry different lifetimes, so insertion order does not follow expiry: every
   * expired entry is removed before a request is refused for capacity. An unexpired id is never evicted, so a full cache
   * refuses new ids (fail closed) and the caller reports it as overload, not as an authentication failure.
   */
  accept(jti: string, expSeconds: number, nowSeconds: number): "ok" | "replay" | "full" {
    if (this.seen.size >= this.capacity) this.sweep(nowSeconds);
    else this.sweepIfExpiredPresent(jti, nowSeconds);
    if (this.seen.has(jti)) return "replay";
    if (this.seen.size >= this.capacity) return "full";
    this.seen.set(jti, expSeconds);
    return "ok";
  }

  get size(): number {
    return this.seen.size;
  }

  private sweep(nowSeconds: number): void {
    for (const [id, exp] of this.seen) if (exp <= nowSeconds) this.seen.delete(id);
  }

  /** An id whose entry already expired is new again only if the token itself is unexpired, which the verifier checks first. */
  private sweepIfExpiredPresent(jti: string, nowSeconds: number): void {
    const exp = this.seen.get(jti);
    if (exp !== undefined && exp <= nowSeconds) this.seen.delete(jti);
  }
}

/** Verifies a short-lived HS256 service token (SEC-91, API-G-01). The algorithm is fixed and never read from the token. */
export function verifyServiceToken(
  authorization: string | undefined,
  policy: AuthPolicy,
  replay: ReplayCache,
  nowSeconds: number,
): AuthResult {
  if (!authorization || !authorization.startsWith("Bearer ")) return fail(401, "MALFORMED");
  const token = authorization.slice("Bearer ".length);
  if (token.length > MAX_TOKEN_CHARS) return fail(401, "MALFORMED");
  const parts = token.split(".");
  if (parts.length !== 3) return fail(401, "MALFORMED");
  const [h, p, s] = parts as [string, string, string];
  const header = parseObject(h);
  const claims = parseObject(p);
  const given = decodeCanonical(s);
  if (!header || !claims || !given) return fail(401, "MALFORMED");
  if (header["alg"] !== "HS256") return fail(401, "MALFORMED");
  if (header["typ"] !== undefined && header["typ"] !== "JWT") return fail(401, "MALFORMED");
  const kid = header["kid"] === undefined ? policy.defaultKid : header["kid"];
  if (typeof kid !== "string") return fail(401, "MALFORMED");
  const key = policy.keys.get(kid);
  if (!key) return fail(401, "BAD_SIGNATURE");

  const expected = createHmac("sha256", key).update(`${h}.${p}`).digest();
  if (given.length !== expected.length || !timingSafeEqual(given, expected)) return fail(401, "BAD_SIGNATURE");

  const { aud, iss, exp, iat, sub, jti, op } = claims;
  if (aud !== AUDIENCE || iss !== policy.issuer) return fail(401, "BAD_CLAIMS");
  if (!safeInt(exp) || !safeInt(iat) || exp <= iat) return fail(401, "BAD_CLAIMS");
  if (exp - iat > MAX_LIFETIME_SECONDS) return fail(401, "BAD_CLAIMS");
  if (iat > nowSeconds + CLOCK_SKEW_SECONDS) return fail(401, "BAD_CLAIMS");
  if (exp <= nowSeconds) return fail(401, "EXPIRED");
  if (typeof sub !== "string" || sub.length === 0 || sub.length > 128) return fail(401, "BAD_CLAIMS");
  if (typeof jti !== "string" || jti.length < 8 || jti.length > 128) return fail(401, "BAD_CLAIMS");
  if (op !== OPERATION) return fail(403, "OPERATION_FORBIDDEN");
  if (!policy.allowedSubjects.has(sub)) return fail(403, "SUBJECT_FORBIDDEN");
  const seen = replay.accept(jti, exp, nowSeconds);
  if (seen === "replay") return fail(401, "REPLAY");
  if (seen === "full") return fail(503, "REPLAY_CACHE_FULL");
  return { ok: true, subject: sub };
}
