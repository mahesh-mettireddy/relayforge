import { useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import type { DisplayError } from "../../api/client";
import { fetchList, fetchOne, isJsonObject, type GetPath, type ListPath } from "../../api/operations";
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
export type { Page } from "../../api/operations";
import type { Page } from "../../api/operations";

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
export { newIdempotencyKey } from "../../api/idempotency";
export const quoted = (revision: string | number): string => `"${String(revision).replace(/^"|"$/g, "")}"`;

import { looksLikeSecretValue as valueLooksSecret } from "../../api/redaction";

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
  if (typeof value === "string" && valueLooksSecret(value)) return "[redacted]";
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

/** Like parseJsonField, for fields the contract declares as an object. A valid JSON value that is not an object is an error. */
export function parseJsonObjectField(raw: string): { value?: Record<string, unknown>; error?: string } {
  const p = parseJsonField(raw);
  if (p.error) return { error: p.error };
  if (!isJsonObject(p.value)) return { error: 'Must be a JSON object such as {"key": "value"}. Arrays, strings, numbers and null are not accepted.' };
  return { value: p.value };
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
  if (d.secureContextRequired) return "The request was not sent: this page needs a secure context (HTTPS or localhost) to protect repeated submissions. Nothing was sent.";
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

export interface ListOptions {
  extra?: Record<string, string | number | undefined>;
  enabled?: boolean;
  limit?: number;
  pathParams?: Record<string, string>;
}

/** GET list endpoint with cursor paging. The key carries the path and parameters only. */
export function useListQuery(path: ListPath, { extra = {}, enabled = true, limit = 25, pathParams }: ListOptions = {}) {
  const cur = useCursor();
  const query = Object.fromEntries(Object.entries({ limit, ...extra, cursor: cur.cursor }).filter(([, v]) => v !== undefined && v !== ""));
  const q = useApiQuery<Page>({
    key: ["GET", path, { ...pathParams, ...query }],
    enabled,
    fetcher: (c, signal) => fetchList(c, path, query, pathParams, signal),
  });
  return { q, cur };
}

/** GET by path with path parameters. */
export function useGetQuery<D = unknown>(path: GetPath, pathParams: Record<string, string>, opts: { enabled?: boolean; query?: Record<string, string | undefined> } = {}) {
  const query = Object.fromEntries(Object.entries(opts.query ?? {}).filter(([, v]) => v !== undefined && v !== ""));
  return useApiQuery<D>({
    key: ["GET", path, { ...pathParams, ...query }],
    enabled: opts.enabled ?? true,
    fetcher: (c, signal) => fetchOne(c, path, pathParams, query, signal) as Promise<Fetched<D>>,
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

/** Reads a nested value from a record by key path. */
export function deep(r: Rec, ...paths: string[][]): string | undefined {
  for (const path of paths) {
    let cur: unknown = r;
    for (const k of path) cur = rec(cur)[k];
    if (typeof cur === "string" && cur !== "") return cur;
    if (typeof cur === "number" || typeof cur === "boolean") return String(cur);
  }
  return undefined;
}

/** GET that also returns the ETag, for If-Match on the next change. */
export function useGetEtag<D = unknown>(path: GetPath, pathParams: Record<string, string>, enabled = true) {
  return useApiQuery<{ body: D; etag: string | undefined }>({
    key: ["GET", path, pathParams],
    enabled,
    fetcher: async (c, signal) => {
      const res = await fetchOne(c, path, pathParams, {}, signal);
      return { ...res, data: res.data === undefined ? undefined : { body: res.data as D, etag: res.response.headers.get("etag") ?? undefined } };
    },
  });
}

/** Text label with a distinct border shape, so meaning never relies on colour. */
export function TextBadge({ label, tone = "neutral", title }: { label: string; tone?: "neutral" | "good" | "warn" | "bad"; title?: string }) {
  const cls = {
    neutral: "border-neutral text-neutral",
    good: "border-success text-success",
    warn: "border-double border-4 border-waiting text-waiting",
    bad: "border-dashed border-danger text-danger",
  }[tone];
  return (
    <span {...(title ? { title } : {})} className={`inline-flex min-h-6 items-center rounded-md border px-2 text-xs font-medium ${cls}`}>
      {label}
    </span>
  );
}

const SECRET_VALUE_SHAPES = [/^sk-/i, /^gh[pousr]_/i, /^AKIA[0-9A-Z]{8,}/, /^xox[abprs]-/i, /^eyJ[\w-]+\./, /-----BEGIN/, /\s/, /^[A-Za-z0-9+/=]{40,}$/];
/** True when a "reference name" looks like a pasted secret value. A hint only, the server rejects unsafe input authoritatively. */
export const looksLikeSecretValue = (s: string): boolean => s.length > 200 || SECRET_VALUE_SHAPES.some((re) => re.test(s));
export const looksLikeSecretConfig = (v: unknown): boolean => JSON.stringify(redact(v)).includes('"[redacted]"');

export interface SecretRefValue {
  provider: string;
  ref: string;
  version: string;
}
export const emptySecretRef: SecretRefValue = { provider: "", ref: "", version: "" };

export function validateSecretRef(v: SecretRefValue, required: boolean): string | undefined {
  if (!v.provider && !v.ref) return required ? "A secret reference is required" : undefined;
  if (!v.provider) return "Provider is required";
  if (!v.ref) return "Reference name is required";
  if (looksLikeSecretValue(v.ref)) return "This looks like a secret value. Enter the reference name only";
  if (!/^[A-Za-z0-9_./:@-]{1,200}$/.test(v.ref)) return "Reference names use letters, digits and _ . / : @ -";
  return undefined;
}
export const secretRefBody = (v: SecretRefValue) => ({ provider: v.provider.trim(), ref: v.ref.trim(), ...(v.version.trim() ? { version: v.version.trim() } : {}) });

/** Secret reference inputs. Plain text fields for a reference NAME. The UI never asks for or shows a secret value. */
export function SecretRefFields({ id, label, value, onChange, required, error }: { id: string; label: string; value: SecretRefValue; onChange: (v: SecretRefValue) => void; required: boolean; error?: string | undefined }) {
  return (
    <fieldset className="mb-3 rounded-md border border-line p-3" aria-describedby={error ? `${id}-err` : undefined}>
      <legend className="px-1 text-sm font-medium">{label}</legend>
      <div className="grid gap-2 sm:grid-cols-3">
        <Field id={`${id}-provider`} label="Provider">
          <input id={`${id}-provider`} className={inputCls} autoComplete="off" value={value.provider} required={required} onChange={(e) => onChange({ ...value, provider: e.target.value })} />
        </Field>
        <Field id={`${id}-ref`} label="Secret reference (name only)" hint="A name that points to a secret in your secret store, never the secret itself.">
          <input id={`${id}-ref`} className={inputCls} type="text" autoComplete="off" spellCheck={false} value={value.ref} required={required} onChange={(e) => onChange({ ...value, ref: e.target.value })} />
        </Field>
        <Field id={`${id}-version`} label="Version (optional)">
          <input id={`${id}-version`} className={inputCls} autoComplete="off" value={value.version} onChange={(e) => onChange({ ...value, version: e.target.value })} />
        </Field>
      </div>
      {error ? (
        <p id={`${id}-err`} role="alert" className="text-xs text-danger">
          {error}
        </p>
      ) : null}
    </fieldset>
  );
}

/** Copy of a value without any secret-looking entries, for prefilling an edit form. */
export function dropSecrets(value: unknown): unknown {
  const walk = (v: unknown): unknown => {
    if (Array.isArray(v)) return v.map(walk);
    if (v && typeof v === "object") return Object.fromEntries(Object.entries(redact(v) as Rec).filter(([, x]) => x !== "[redacted]").map(([k, x]) => [k, walk(x)]));
    return v;
  };
  return walk(value);
}

export interface DiffLine {
  kind: "same" | "added" | "removed";
  text: string;
}
/** Line diff by longest common subsequence. Used for text views only, the server stays authoritative for hashes and compatibility. */
export function textDiff(before: string, after: string): DiffLine[] {
  const a = before.split("\n");
  const b = after.split("\n");
  const lcs: number[][] = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--) lcs[i]![j] = a[i] === b[j] ? lcs[i + 1]![j + 1]! + 1 : Math.max(lcs[i + 1]![j]!, lcs[i]![j + 1]!);
  const out: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      out.push({ kind: "same", text: a[i]! });
      i++;
      j++;
    } else if (lcs[i + 1]![j]! >= lcs[i]![j + 1]!) out.push({ kind: "removed", text: a[i++]! });
    else out.push({ kind: "added", text: b[j++]! });
  }
  while (i < a.length) out.push({ kind: "removed", text: a[i++]! });
  while (j < b.length) out.push({ kind: "added", text: b[j++]! });
  return out;
}

/** Diff lines carry text markers (+, -) so meaning never depends on colour. */
export function DiffView({ lines, label }: { lines: readonly DiffLine[]; label: string }) {
  const changed = lines.filter((l) => l.kind !== "same").length;
  return (
    <div>
      <p className="text-sm text-muted">{changed === 0 ? "No differences." : `${changed} changed lines.`}</p>
      {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- scrollable region must be keyboard reachable (WCAG 2.1.1) */}
      <pre role="region" aria-label={label} tabIndex={0} className="mono max-h-96 overflow-auto rounded-md border border-line bg-raised p-3 text-xs">
        {lines.map((l, i) => (
          <div key={i} data-diff={l.kind}>
            <span aria-hidden="true">{l.kind === "added" ? "+ " : l.kind === "removed" ? "- " : "  "}</span>
            <span className="sr-only">{l.kind === "added" ? "added: " : l.kind === "removed" ? "removed: " : "unchanged: "}</span>
            {l.text}
          </div>
        ))}
      </pre>
    </div>
  );
}
