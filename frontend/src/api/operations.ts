import type { ApiClient } from "./client";
import { ClientValidationError } from "./errors";
import type { paths } from "./generated/schema";

/**
 * Typed read operations keyed by literal contract path. Every branch is a call the generated openapi-fetch
 * client type-checks against contracts/openapi.json, so a path that is not in the contract does not compile.
 * Query parameters arrive from UI state as loose values. Each operation converts them explicitly to its own
 * generated query type and rejects unknown names or wrong types at runtime. There are no casts.
 */
type Q<P extends keyof paths> = paths[P] extends { get: { parameters: { query?: infer T } } } ? NonNullable<T> : never;
export type Query = Record<string, string | number | undefined>;

/** A query parameter the operation does not declare, or one with the wrong type. */
export class QueryParamError extends ClientValidationError {
  constructor(readonly param: string, readonly reason: "unknown" | "type" | "missing") {
    super(`Invalid query parameter ${param}: ${reason}`);
    this.name = "QueryParamError";
  }
}

const str = <K extends string>(q: Query, k: K): { [P in K]?: string } => {
  const v = q[k];
  if (v === undefined) return {};
  if (typeof v !== "string") throw new QueryParamError(k, "type");
  return { [k]: v } as { [P in K]?: string };
};
const int = <K extends string>(q: Query, k: K): { [P in K]?: number } => {
  const v = q[k];
  if (v === undefined) return {};
  const n = typeof v === "number" ? v : /^\d+$/.test(v) ? Number(v) : NaN;
  if (!Number.isSafeInteger(n) || n < 0) throw new QueryParamError(k, "type");
  return { [k]: n } as { [P in K]?: number };
};
/** An optional string that must be one of the contract's enum values. */
const oneOf = <K extends string, V extends string>(q: Query, k: K, allowed: readonly V[]): { [P in K]?: V } => {
  const v = q[k];
  if (v === undefined) return {};
  const hit = allowed.find((a) => a === v);
  if (hit === undefined) throw new QueryParamError(k, "type");
  return { [k]: hit } as { [P in K]?: V };
};
const reqInt = <K extends string>(q: Query, k: K): { [P in K]: number } => {
  const v = q[k];
  if (v === undefined || v === "") throw new QueryParamError(k, "missing");
  return { [k]: int(q, k)[k] } as { [P in K]: number };
};
/** Rejects names the operation does not declare. */
function only(q: Query, allowed: readonly string[]): void {
  for (const k of Object.keys(q)) if (!allowed.includes(k)) throw new QueryParamError(k, "unknown");
}
const page = (q: Query) => ({ ...int(q, "limit"), ...str(q, "cursor") });

export const toActivationsQuery = (q: Query): Q<"/v1/activations"> => (only(q, ["limit", "cursor", "status", "contract_id"]), { ...page(q), ...oneOf(q, "status", ["ACTIVE", "STALE", "REVOKED", "EXPIRED"] as const), ...str(q, "contract_id") });
export const toCapabilitiesQuery = (q: Query): Q<"/v1/capabilities"> => (only(q, ["limit", "cursor", "connector_id", "effect_class"]), { ...page(q), ...str(q, "connector_id"), ...oneOf(q, "effect_class", ["READ", "WRITE"] as const) });
export const toConnectorsQuery = (q: Query): Q<"/v1/connectors"> => (only(q, ["limit", "cursor", "protocol", "lifecycle_state"]), { ...page(q), ...oneOf(q, "protocol", ["SQL", "FILE", "REST", "MCP", "BUILTIN"] as const), ...oneOf(q, "lifecycle_state", ["DISCONNECTED", "REGISTERED", "VALIDATING", "VALIDATED", "FAILED", "SHADOW_READY", "REVOKED", "STALE"] as const) });
export const toContractsQuery = (q: Query): Q<"/v1/contracts"> => (only(q, ["limit", "cursor", "q"]), { ...page(q), ...str(q, "q") });
export const toRevisionsQuery = (q: Query): Q<"/v1/contracts/{id}/revisions"> => (only(q, ["limit", "cursor"]), page(q));
export const toGrantsQuery = (q: Query): Q<"/v1/grants"> => (only(q, ["limit", "cursor", "principal_id"]), { ...page(q), ...str(q, "principal_id") });
export const toMembershipsQuery = (q: Query): Q<"/v1/memberships"> => (only(q, ["limit", "cursor", "status"]), { ...page(q), ...oneOf(q, "status", ["ACTIVE", "REVOKED"] as const) });
export const toModelProfilesQuery = (q: Query): Q<"/v1/model-profiles"> => (only(q, ["limit", "cursor"]), page(q));
export const toPoliciesQuery = (q: Query): Q<"/v1/policies"> => (only(q, ["limit", "cursor", "diff_from"]), { ...page(q), ...int(q, "diff_from") });
export const toPrivacyPoliciesQuery = (q: Query): Q<"/v1/privacy-policies"> => (only(q, ["limit", "cursor"]), page(q));
export const toPromptVersionsQuery = (q: Query): Q<"/v1/prompt-versions"> => (only(q, ["limit", "cursor"]), page(q));
export const toDiffQuery = (q: Query): Q<"/v1/contracts/{id}/diff"> => (only(q, ["from", "to"]), { ...reqInt(q, "from"), ...reqInt(q, "to") });

export type Page = { items: unknown[]; next_cursor: string | null };
type Result<D> = { data?: D; error?: unknown; response: Response };

export type ListPath =
  | "/v1/activations"
  | "/v1/capabilities"
  | "/v1/connectors"
  | "/v1/contracts"
  | "/v1/contracts/{id}/revisions"
  | "/v1/grants"
  | "/v1/memberships"
  | "/v1/model-profiles"
  | "/v1/policies"
  | "/v1/privacy-policies"
  | "/v1/prompt-versions";

export type GetPath = "/v1/connectors/{id}" | "/v1/contracts/{id}/diff" | "/v1/contracts/{id}/revisions/{revision_id}";

export function fetchList(c: ApiClient, path: ListPath, query: Query, pathParams: Record<string, string> | undefined, signal: AbortSignal): Promise<Result<Page>> {
  switch (path) {
    case "/v1/activations":
      return c.GET(path, { params: { query: toActivationsQuery(query) }, signal });
    case "/v1/capabilities":
      return c.GET(path, { params: { query: toCapabilitiesQuery(query) }, signal });
    case "/v1/connectors":
      return c.GET(path, { params: { query: toConnectorsQuery(query) }, signal });
    case "/v1/contracts":
      return c.GET(path, { params: { query: toContractsQuery(query) }, signal });
    case "/v1/contracts/{id}/revisions":
      return c.GET(path, { params: { path: { id: pathParams?.id ?? "" }, query: toRevisionsQuery(query) }, signal });
    case "/v1/grants":
      return c.GET(path, { params: { query: toGrantsQuery(query) }, signal });
    case "/v1/memberships":
      return c.GET(path, { params: { query: toMembershipsQuery(query) }, signal });
    case "/v1/model-profiles":
      return c.GET(path, { params: { query: toModelProfilesQuery(query) }, signal });
    case "/v1/policies":
      return c.GET(path, { params: { query: toPoliciesQuery(query) }, signal });
    case "/v1/privacy-policies":
      return c.GET(path, { params: { query: toPrivacyPoliciesQuery(query) }, signal });
    case "/v1/prompt-versions":
      return c.GET(path, { params: { query: toPromptVersionsQuery(query) }, signal });
  }
}

export function fetchOne(c: ApiClient, path: GetPath, pathParams: Record<string, string>, query: Query, signal: AbortSignal): Promise<Result<unknown>> {
  switch (path) {
    case "/v1/connectors/{id}":
      only(query, []);
      return c.GET(path, { params: { path: { id: pathParams.id ?? "" } }, signal });
    case "/v1/contracts/{id}/diff":
      return c.GET(path, { params: { path: { id: pathParams.id ?? "" }, query: toDiffQuery(query) }, signal });
    case "/v1/contracts/{id}/revisions/{revision_id}":
      only(query, []);
      return c.GET(path, { params: { path: { id: pathParams.id ?? "", revision_id: pathParams.revision_id ?? "" } }, signal });
  }
}

/** Declared JSON request body of an operation, taken from the generated contract types. */
export type BodyOf<P extends keyof paths, M extends "post" | "put" | "patch"> = paths[P] extends Record<M, { requestBody: { content: { "application/json": infer B } } }> ? B : never;

/** True for a JSON object (not null, not an array). */
export const isJsonObject = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

/**
 * The contract declares some fields as a bare `object` (config, secret references, activation scope, inputs).
 * openapi-typescript renders those as an empty record. The value is checked here and nowhere else. Anything
 * that is not a JSON object is rejected, never replaced by `{}`. Forms validate with parseJsonObjectField
 * first so the user sees the message beside the field. This is the backstop that stops the request.
 */
export function objectField(v: unknown): Record<string, never> {
  if (!isJsonObject(v)) throw new ClientValidationError("Expected a JSON object");
  return v as Record<string, never>;
}
