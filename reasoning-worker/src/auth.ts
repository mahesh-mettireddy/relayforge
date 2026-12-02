import { createHmac, timingSafeEqual } from "node:crypto";

export const AUDIENCE = "pi-gateway";
export const OPERATION = "proposals:generate";
const MAX_LIFETIME_SECONDS = 60;
const CLOCK_SKEW_SECONDS = 5;

export type AuthResult = { ok: true; subject: string } | { ok: false; status: 401 | 403 };

function b64url(input: Buffer | string): string {
  return Buffer.from(input).toString("base64url");
}

/** Verifies a short-lived HS256 service token (SEC-91, API-G-01). The algorithm is fixed, never read from the token. */
export function verifyServiceToken(authorization: string | undefined, secret: Buffer, nowSeconds: number): AuthResult {
  if (!authorization || !authorization.startsWith("Bearer ")) return { ok: false, status: 401 };
  const parts = authorization.slice("Bearer ".length).split(".");
  if (parts.length !== 3) return { ok: false, status: 401 };
  const [h, p, s] = parts as [string, string, string];
  let header: unknown;
  let claims: unknown;
  try {
    header = JSON.parse(Buffer.from(h, "base64url").toString("utf8"));
    claims = JSON.parse(Buffer.from(p, "base64url").toString("utf8"));
  } catch {
    return { ok: false, status: 401 };
  }
  if (typeof header !== "object" || header === null || (header as Record<string, unknown>)["alg"] !== "HS256") {
    return { ok: false, status: 401 };
  }
  const expected = createHmac("sha256", secret).update(`${h}.${p}`).digest();
  const given = Buffer.from(s, "base64url");
  if (given.length !== expected.length || !timingSafeEqual(given, expected)) return { ok: false, status: 401 };
  if (typeof claims !== "object" || claims === null) return { ok: false, status: 401 };
  const c = claims as Record<string, unknown>;
  const { aud, exp, iat, sub, jti, op } = c;
  if (aud !== AUDIENCE) return { ok: false, status: 401 };
  if (typeof exp !== "number" || typeof iat !== "number") return { ok: false, status: 401 };
  if (exp <= nowSeconds || iat > nowSeconds + CLOCK_SKEW_SECONDS) return { ok: false, status: 401 };
  if (exp - iat > MAX_LIFETIME_SECONDS) return { ok: false, status: 401 };
  if (typeof sub !== "string" || sub.length === 0 || typeof jti !== "string" || jti.length === 0) {
    return { ok: false, status: 401 };
  }
  if (op !== OPERATION) return { ok: false, status: 403 };
  return { ok: true, subject: sub };
}
