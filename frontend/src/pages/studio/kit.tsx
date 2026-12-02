import { useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import type { ApiClient, DisplayError } from "../../api/client";
import type { ApiQueryResult } from "../../api/hooks";
import { useApiQuery } from "../../api/hooks";
import { scopedKey } from "../../api/queryKeys";
import { Pagination } from "../../components/Pagination";
import { ErrorState, ForbiddenState, LoadingState, NotFoundState } from "../../components/PageState";
import { UnavailableState } from "../../components/UnavailableState";
import { useSession } from "../../session/SessionProvider";

/**
 * Helpers shared by the configuration and governance pages (studio, registry, agents, governance, approvals).
 * Several response schemas in the public contract are skeletons without properties, so values are read
 * defensively from a record and anything missing is shown as UNKNOWN, never invented.
 */
export type Rec = Record<string, unknown>;
export type Fetched<D> = { data?: D; error?: unknown; response: Response };
export interface Page {
  items: unknown[];
  next_cursor: string | null;
}

export const rec = (v: unknown): Rec => (v && typeof v === "object" && !Array.isArray(v) ? (v as Rec) : {});
export const recs = (v: unknown): Rec[] => (Array.isArray(v) ? v.map(rec) : []);
export function text(r: Rec, key: string): string | undefined {
  const v = r[key];
  if (typeof v === "string" && v !== "") return v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  return undefined;
}
export const num = (r: Rec, key: string): number | undefined => (typeof r[key] === "number" ? (r[key] as number) : undefined);
export const strList = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);

/** Idempotency-Key for one user intent. The key is created when the form is submitted and reused by retries of that intent. */
export const newIdempotencyKey = (): string => globalThis.crypto?.randomUUID?.() ?? `rf-${Date.now()}-${Math.random().toString(36).slice(2)}`;
export const quoted = (revision: string | number): string => `"${String(revision).replace(/^"|"$/g, "")}"`;

const SECRET_NAME = /(password|passwd|token|api[_-]?key|private[_-]?key|secret|credential|authorization|bearer)/i;
const REF_NAME = /(^|_)refs?$/i;
const SECRET_REF_NAME = /secret_ref$/i;
const SECRET_REF_ALLOWED = new Set(["provider", "ref", "version"]);

/**
 * Display copy of a value with anything that looks like secret material replaced. Secret references
 * ({provider, ref, version}) are kept, every other key inside them is dropped. This is defence in depth: the
 * contract says credentials are never returned.
 */
export function redact(value: unknown, parentKey = "", depth = 0): unknown {
  if (depth > 8) return "[truncated]";
  if (Array.isArray(value)) return value.map((v) => redact(v, parentKey, depth + 1));
  if (value && typeof value === "object") {
    const insideSecretRef = SECRET_REF_NAME.test(parentKey);
    return Object.fromEntries(
      Object.entries(value as Rec).map(([k, v]) => {
        if (insideSecretRef) return [k, SECRET_REF_ALLOWED.has(k) ? redact(v, k, depth + 1) : "[redacted]"];
        if (SECRET_NAME.test(k) && !REF_NAME.test(k) && !SECRET_REF_NAME.test(k)) return [k, "[redacted]"];
        return [k, redact(v, k, depth + 1)];
      }),
    );
  }
  return value;
}

export function JsonView({ value, label }: { value: unknown; label: string }) {
  return (
    // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- scrollable region must be keyboard reachable (WCAG 2.1.1)
    <pre role="region" tabIndex={0} aria-label={label} className="mono max-h-96 overflow-auto rounded-md border border-line bg-raised p-3 text-xs whitespace-pre-wrap break-all">
      {JSON.stringify(redact(value), null, 2)}
    </pre>
  );
}

/** Parses JSON typed by the user. Returns undefined plus a message on a syntax error. This is a convenience check only, the server validates. */
export function parseJsonField(raw: string): { value?: unknown; error?: string } {
  if (raw.trim() === "") return { value: {} };
  try {
    return { value: JSON.parse(raw) as unknown };
  } catch {
    return { error: "Not valid JSON" };
  }
}

export const fmtTime = (v: string | undefined): string | undefined => (v ? new Date(v).toISOString().replace("T", " ").replace(/\.\d+Z$/, "Z") : undefined);

export type ConflictKind = "conflict" | "validation" | "forbidden" | "other";
export function classifyError(d: DisplayError): ConflictKind {
  if (d.kind === "conflict") return "conflict";
  if (d.status === 422 || d.code === "VALIDATION_FAILED") return "validation";
  if (d.kind === "forbidden") return "forbidden";
  return "other";
}

const CODE_TEXT: Partial<Record<string, string>> = {
  SELF_APPROVAL_FORBIDDEN: "The server refused this decision: the requester cannot approve their own request (maker/checker).",
  REVISION_CONFLICT: "The revision changed since you loaded it.",
  PRECONDITION_FAILED: "The revision changed since you loaded it.",
  PRECONDITION_REQUIRED: "The request did not carry the expected revision.",
  STATE_CONFLICT: "The resource is in a state that does not allow this change.",
  APPROVAL_STALE: "A dependency of this approval changed. It must be reviewed again.",
  APPROVAL_EXPIRED: "The approval has expired.",
  APPROVAL_NOT_PENDING: "The approval is no longer pending. Another decision may have been recorded.",
  APPROVAL_HASH_MISMATCH: "The action changed since you reviewed it.",
  ACTIVATION_STALE: "An activation dependency changed.",
  EVIDENCE_INCOMPLETE: "The evidence for this activation is incomplete.",
  DUPLICATE_NAME: "That name is already used.",
  RESOURCE_CONFLICT: "The resource conflicts with the current state.",
  VALIDATION_FAILED: "The server rejected the input. Check the values and try again.",
  IDEMPOTENCY_KEY_REUSED: "This request key was already used for a different request.",
  IDEMPOTENCY_IN_PROGRESS: "The same request is still being processed.",
  FORBIDDEN: "You do not have permission to do this.",
};

export function describeError(d: DisplayError): string {
  const byCode = d.code ? CODE_TEXT[d.code] : undefined;
  if (byCode) return byCode;
  if (d.kind === "forbidden") return CODE_TEXT.FORBIDDEN!;
  if (d.kind === "conflict") return "The resource changed or the request conflicts with its current state.";
  if (d.status === 422) return CODE_TEXT.VALIDATION_FAILED!;
  if (d.kind === "network") return "The request did not reach the server. Nothing was confirmed.";
  return "The request failed. Nothing was confirmed.";
}

/** Accessible error block for a failed change. It states that nothing was applied and gives the request ID. */
export function ChangeError({ error, children }: { error: DisplayError | undefined; children?: ReactNode }) {
  if (!error) return null;
  return (
    <div role="alert" data-testid="change-error" className="mt-3 rounded-md border border-danger p-3 text-sm">
      <p className="font-semibold">Not applied</p>
      <p>{describeError(error)}</p>
      {error.code ? (
        <p className="text-muted">
          Code: <span className="mono">{error.code}</span>
        </p>
      ) : null}
      {error.requestId ? (
        <p className="text-muted">
          Request ID: <span className="mono">{error.requestId}</span>
        </p>
      ) : null}
      {children}
    </div>
  );
}

/** Renders the loading, unavailable, denied, not found and error states of a query, then the data. */
export function QueryGate<D>({ q, endpoint, children, title }: { q: ApiQueryResult<D>; endpoint: string; title?: string; children: (data: D) => ReactNode }) {
  if (q.isPending && !q.unavailable && !q.displayError) return <LoadingState label={`Loading ${title ?? endpoint}`} />;
  if (q.unavailable) return <UnavailableState {...(title ? { title } : {})} endpoint={endpoint} error={q.displayError} onRetry={() => void q.refetch()} />;
  if (q.displayError?.kind === "forbidden") return <ForbiddenState />;
  if (q.displayError?.kind === "not_found") return <NotFoundState />;
  if (q.isError) return <ErrorState requestId={q.displayError?.requestId} onRetry={() => void q.refetch()} />;
  if (q.data === undefined) return <LoadingState label={`Loading ${title ?? endpoint}`} />;
  return <>{children(q.data)}</>;
}

/** Cursor stack: previous is a stack because the contract returns next_cursor only. */
export function useCursor() {
  const [stack, setStack] = useState<(string | undefined)[]>([undefined]);
  return {
    cursor: stack[stack.length - 1],
    hasPrevious: stack.length > 1,
    next: (c: string) => setStack((s) => [...s, c]),
    previous: () => setStack((s) => (s.length > 1 ? s.slice(0, -1) : s)),
    reset: () => setStack([undefined]),
  };
}

type RawClient = Record<"GET" | "POST" | "PUT" | "PATCH", (path: string, init: unknown) => Promise<Fetched<unknown>>>;
/** Untyped view of the generated client for skeleton schemas (bodies and items have no declared properties). Paths are still literal contract paths. */
export const raw = (client: ApiClient): RawClient => client as unknown as RawClient;

export interface ListOptions {
  extra?: Record<string, string | number | undefined>;
  enabled?: boolean;
  limit?: number;
}

/** GET list endpoint with cursor paging. The key carries the path and parameters only. */
export function useListQuery(path: string, { extra = {}, enabled = true, limit = 25 }: ListOptions = {}) {
  const cur = useCursor();
  const query = Object.fromEntries(Object.entries({ limit, ...extra, cursor: cur.cursor }).filter(([, v]) => v !== undefined && v !== ""));
  const q = useApiQuery<Page>({
    key: ["GET", path, query],
    enabled,
    fetcher: (c, signal) => raw(c).GET(path, { params: { query }, signal }) as Promise<Fetched<Page>>,
  });
  return { q, cur };
}

/** GET by path with path parameters. */
export function useGetQuery<D = unknown>(path: string, pathParams: Record<string, string>, opts: { enabled?: boolean; query?: Record<string, string | undefined> } = {}) {
  const query = Object.fromEntries(Object.entries(opts.query ?? {}).filter(([, v]) => v !== undefined && v !== ""));
  return useApiQuery<D>({
    key: ["GET", path, { ...pathParams, ...query }],
    enabled: opts.enabled ?? true,
    fetcher: (c, signal) => raw(c).GET(path, { params: { path: pathParams, query }, signal }) as Promise<Fetched<D>>,
  });
}

/** Marks cached reads of these contract paths as stale after a confirmed change. No data is written to the cache by hand. */
export function useInvalidate() {
  const qc = useQueryClient();
  const { scope } = useSession();
  return (...paths: string[]) => {
    if (!scope) return Promise.resolve();
    return Promise.all(paths.map((p) => qc.invalidateQueries({ queryKey: scopedKey(scope, "GET", p) })));
  };
}

export function Field({ id, label, hint, error, children }: { id: string; label: string; hint?: string | undefined; error?: string | undefined; children: ReactNode }) {
  return (
    <div className="mb-3">
      <label htmlFor={id} className="block text-sm font-medium">
        {label}
      </label>
      {children}
      {hint ? (
        <p id={`${id}-hint`} className="text-xs text-muted">
          {hint}
        </p>
      ) : null}
      {error ? (
        <p id={`${id}-err`} role="alert" className="text-xs text-danger">
          {error}
        </p>
      ) : null}
    </div>
  );
}

export const inputCls = "mt-1 block min-h-8 w-full rounded-md border border-line bg-surface px-2 py-1 text-fg";
export const buttonCls = "min-h-8 rounded-md border border-line px-3 disabled:opacity-50";
export const primaryCls = "min-h-8 rounded-md border border-focus px-3 font-semibold disabled:opacity-50";

/** Reason shown beside a disabled control. Never leave a disabled control unexplained. */
export function DisabledReason({ children }: { children: ReactNode }) {
  return <p className="text-xs text-muted">{children}</p>;
}

export function ListFooter({ cur, next }: { cur: ReturnType<typeof useCursor>; next: string | null | undefined }) {
  return <Pagination hasPrevious={cur.hasPrevious} hasNext={Boolean(next)} onPrevious={cur.previous} onNext={() => next && cur.next(next)} />;
}
