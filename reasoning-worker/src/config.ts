import { existsSync, readFileSync, statSync } from "node:fs";
import type { AuthPolicy } from "./auth.js";
import type { Limits } from "./validate.js";

export class ConfigError extends Error {
  constructor(public readonly problems: string[]) {
    super(`invalid gateway configuration: ${problems.join("; ")}`);
  }
}

export interface Settings {
  port: number;
  auth: AuthPolicy;
  providerKeyConfigured: boolean;
  maxBodyBytes: number;
  maxAggregateChars: number;
  limits: Limits;
  maxConcurrent: number;
  requestTimeoutMs: number;
  headersTimeoutMs: number;
  socketTimeoutMs: number;
}

export type Env = Record<string, string | undefined>;
export type FileReader = (path: string) => Buffer | null;

export const defaultFileReader: FileReader = (path) => {
  if (!existsSync(path) || !statSync(path).isFile() || statSync(path).size > 4096) return null;
  return readFileSync(path);
};

function intIn(env: Env, name: string, def: number, min: number, max: number, problems: string[]): number {
  const raw = env[name];
  if (raw === undefined || raw === "") return def;
  if (!/^[0-9]{1,9}$/.test(raw)) {
    problems.push(`${name} must be a plain non-negative integer`);
    return def;
  }
  const n = Number(raw);
  if (!Number.isSafeInteger(n) || n < min || n > max) {
    problems.push(`${name} must be between ${min} and ${max}`);
    return def;
  }
  return n;
}

function weakSecret(b: Buffer): boolean {
  return b.length < 32 || new Set(b).size < 12;
}

/** Validates every setting at startup. Values and secret contents are never part of a message (RF-A04). */
export function parseSettings(env: Env, read: FileReader = defaultFileReader): Settings {
  const problems: string[] = [];
  const keys = new Map<string, Buffer>();
  const current = env["GATEWAY_TOKEN_SECRET_FILE"];
  const previous = env["GATEWAY_TOKEN_SECRET_PREVIOUS_FILE"];
  for (const [kid, path] of [["current", current], ["previous", previous]] as const) {
    if (!path) {
      if (kid === "current") problems.push("GATEWAY_TOKEN_SECRET_FILE is required");
      continue;
    }
    const b = read(path);
    if (!b) problems.push(`${kid} signing secret file is missing, not a file or larger than 4096 bytes`);
    else if (weakSecret(b)) problems.push(`${kid} signing secret is too short or too low in entropy (need 32 bytes or more)`);
    else keys.set(kid, b);
  }
  const subjects = (env["GATEWAY_ALLOWED_SUBJECTS"] ?? "").split(",").map((s) => s.trim()).filter(Boolean);
  if (subjects.length === 0) problems.push("GATEWAY_ALLOWED_SUBJECTS must name at least one worker service identity");
  if (subjects.some((s) => !/^[A-Za-z0-9_.:-]{1,128}$/.test(s))) problems.push("GATEWAY_ALLOWED_SUBJECTS has an invalid entry");
  const issuer = env["GATEWAY_TOKEN_ISSUER"] ?? "relayforge-worker";
  if (!/^[A-Za-z0-9_.:-]{1,128}$/.test(issuer)) problems.push("GATEWAY_TOKEN_ISSUER is invalid");

  const port = intIn(env, "PORT", 8081, 1, 65535, problems);
  const maxBodyBytes = intIn(env, "GATEWAY_MAX_BODY_BYTES", 262_144, 1024, 1_048_576, problems);
  const maxAggregateChars = intIn(env, "GATEWAY_MAX_AGGREGATE_CHARS", 200_000, 1024, 1_000_000, problems);
  const maxConcurrent = intIn(env, "GATEWAY_MAX_CONCURRENT", 4, 1, 64, problems);
  const requestTimeoutMs = intIn(env, "GATEWAY_REQUEST_TIMEOUT_MS", 30_000, 1000, 120_000, problems);
  const headersTimeoutMs = intIn(env, "GATEWAY_HEADERS_TIMEOUT_MS", 5000, 500, 30_000, problems);
  const socketTimeoutMs = intIn(env, "GATEWAY_SOCKET_TIMEOUT_MS", 35_000, 1000, 180_000, problems);
  if (headersTimeoutMs > requestTimeoutMs) problems.push("headers timeout must not exceed request timeout");
  if (maxAggregateChars > maxBodyBytes * 2) problems.push("aggregate input limit exceeds what the body limit can carry");

  const keyPath = env["MODEL_PROVIDER_KEY_FILE"];
  let providerKeyConfigured = false;
  if (keyPath) {
    const k = read(keyPath);
    providerKeyConfigured = k !== null && k.length > 0;
  }
  if (problems.length > 0) throw new ConfigError(problems);
  return {
    port,
    auth: { keys, defaultKid: "current", issuer, allowedSubjects: new Set(subjects) },
    providerKeyConfigured,
    maxBodyBytes,
    maxAggregateChars,
    limits: { maxCapabilities: 64, maxSections: 32, maxSectionChars: 65_536, maxAggregateChars },
    maxConcurrent,
    requestTimeoutMs,
    headersTimeoutMs,
    socketTimeoutMs,
  };
}
