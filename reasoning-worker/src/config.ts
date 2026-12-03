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
  /** Unexpired token ids remembered per process (SEC-91). When full, new tokens are refused with 503. */
  replayCacheCapacity: number;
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

const HOST = /^[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?$/;
const PROVIDER_ID = /^[a-z0-9][a-z0-9-]{0,63}$/;
const MODEL_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/;

/**
 * With a provider credential the gateway needs a complete, fail-closed egress configuration: one provider, one model, one
 * permitted host, and the egress proxy. Node ignores HTTPS_PROXY unless NODE_USE_ENV_PROXY=1, so a proxy variable without
 * it would silently bypass the proxy. Both are required.
 */
/** NODE_USE_ENV_PROXY exists from Node 22.21.0 in the 22 line and from 24.5.0. An older runtime ignores it silently. */
export function supportsEnvProxy(version: string): boolean {
  const m = /^v?(\d+)\.(\d+)\.(\d+)/.exec(version);
  if (!m) return false;
  const [maj, min] = [Number(m[1]), Number(m[2])];
  if (maj === 22) return min >= 21;
  if (maj === 24) return min >= 5;
  return maj > 24;
}

function providerProblems(env: Env, nodeVersion: string): string[] {
  const out: string[] = [];
  if (!PROVIDER_ID.test(env["MODEL_PROVIDER"] ?? "")) out.push("MODEL_PROVIDER is required when a provider credential is configured");
  if (!MODEL_ID.test(env["MODEL_ID"] ?? "")) out.push("MODEL_ID is required when a provider credential is configured");
  if (!HOST.test(env["MODEL_ALLOWED_HOST"] ?? "")) out.push("MODEL_ALLOWED_HOST must be the provider host[:port]");
  const proxy = env["HTTPS_PROXY"] ?? "";
  if (!/^https?:\/\/[^\s/]+(:[0-9]{1,5})?\/?$/.test(proxy)) out.push("HTTPS_PROXY must name the egress proxy when a provider credential is configured");
  if (env["NODE_USE_ENV_PROXY"] !== "1") out.push("NODE_USE_ENV_PROXY=1 is required so the egress proxy is actually used");
  if (!supportsEnvProxy(nodeVersion)) out.push("this Node.js runtime ignores NODE_USE_ENV_PROXY (need 22.21.0 or later, or 24.5.0 or later)");
  return out;
}

export interface ProviderSettings {
  providerId: string;
  modelId: string;
  allowedHost: string;
  apiKey: string;
}

/** Reads the provider credential for the adapter. Kept out of `Settings` so the secret is never part of a settings object. */
export function loadProviderSettings(env: Env, read: FileReader = defaultFileReader, nodeVersion: string = process.versions.node): ProviderSettings | null {
  const path = env["MODEL_PROVIDER_KEY_FILE"];
  if (!path) return null;
  const k = read(path);
  const apiKey = k ? k.toString("utf8").trim() : "";
  if (!apiKey || providerProblems(env, nodeVersion).length > 0) return null;
  return { providerId: env["MODEL_PROVIDER"]!, modelId: env["MODEL_ID"]!, allowedHost: env["MODEL_ALLOWED_HOST"]!.toLowerCase(), apiKey };
}

/** Validates every setting at startup. Values and secret contents are never part of a message (RF-A04). */
export function parseSettings(env: Env, read: FileReader = defaultFileReader, nodeVersion: string = process.versions.node): Settings {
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
  const replayCacheCapacity = intIn(env, "GATEWAY_REPLAY_CACHE_CAPACITY", 10_000, 1, 1_000_000, problems);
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
  if (providerKeyConfigured) problems.push(...providerProblems(env, nodeVersion));
  if (problems.length > 0) throw new ConfigError(problems);
  return {
    port,
    auth: { keys, defaultKid: "current", issuer, allowedSubjects: new Set(subjects) },
    providerKeyConfigured,
    maxBodyBytes,
    maxAggregateChars,
    limits: { maxCapabilities: 64, maxSections: 32, maxSectionChars: 65_536, maxAggregateChars },
    maxConcurrent,
    replayCacheCapacity,
    requestTimeoutMs,
    headersTimeoutMs,
    socketTimeoutMs,
  };
}
