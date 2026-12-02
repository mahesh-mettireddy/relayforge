import type { ApiClient } from "./client";
import type { paths } from "./generated/schema";

/**
 * Typed read operations keyed by literal contract path. Every branch is a call the generated openapi-fetch
 * client type-checks against contracts/openapi.json, so a path that is not in the contract does not compile.
 * Query parameters arrive from UI state as strings and are narrowed to the operation's declared query type.
 */
type Q<P extends keyof paths> = paths[P] extends { get: { parameters: { query?: infer T } } } ? NonNullable<T> : never;
export type Query = Record<string, string | number | undefined>;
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
  const init = <P extends keyof paths>() => ({ params: { query: query as Q<P> }, signal });
  switch (path) {
    case "/v1/activations":
      return c.GET(path, init<typeof path>());
    case "/v1/capabilities":
      return c.GET(path, init<typeof path>());
    case "/v1/connectors":
      return c.GET(path, init<typeof path>());
    case "/v1/contracts":
      return c.GET(path, init<typeof path>());
    case "/v1/contracts/{id}/revisions":
      return c.GET(path, { params: { path: { id: pathParams?.id ?? "" }, query: query as Q<typeof path> }, signal });
    case "/v1/grants":
      return c.GET(path, init<typeof path>());
    case "/v1/memberships":
      return c.GET(path, init<typeof path>());
    case "/v1/model-profiles":
      return c.GET(path, init<typeof path>());
    case "/v1/policies":
      return c.GET(path, init<typeof path>());
    case "/v1/privacy-policies":
      return c.GET(path, init<typeof path>());
    case "/v1/prompt-versions":
      return c.GET(path, init<typeof path>());
  }
}

export function fetchOne(c: ApiClient, path: GetPath, pathParams: Record<string, string>, query: Query, signal: AbortSignal): Promise<Result<unknown>> {
  switch (path) {
    case "/v1/connectors/{id}":
      return c.GET(path, { params: { path: { id: pathParams.id ?? "" } }, signal });
    case "/v1/contracts/{id}/diff":
      return c.GET(path, { params: { path: { id: pathParams.id ?? "" }, query: query as Q<typeof path> }, signal });
    case "/v1/contracts/{id}/revisions/{revision_id}":
      return c.GET(path, { params: { path: { id: pathParams.id ?? "", revision_id: pathParams.revision_id ?? "" } }, signal });
  }
}

/** Declared JSON request body of an operation, taken from the generated contract types. */
export type BodyOf<P extends keyof paths, M extends "post" | "put" | "patch"> = paths[P] extends Record<M, { requestBody: { content: { "application/json": infer B } } }> ? B : never;

/**
 * The contract declares some fields as a bare `object` (config, secret references, activation scope, inputs).
 * openapi-typescript renders those as an empty record, so the value is narrowed here and nowhere else.
 */
export const objectField = (v: unknown): Record<string, never> => (v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, never>) : {});
