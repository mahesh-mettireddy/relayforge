export type Rec = Record<string, unknown>;
export const rec = (v: unknown): Rec | undefined => (v && typeof v === "object" && !Array.isArray(v) ? (v as Rec) : undefined);
export const str = (v: unknown): string | undefined => (typeof v === "string" && v !== "" ? v : undefined);
export const num = (v: unknown): number | undefined => (typeof v === "number" && Number.isFinite(v) ? v : undefined);
export const newKey = (): string => crypto.randomUUID();
export const ifMatch = (revision: string | number): string => `"${String(revision)}"`;
const revisionOf = (o: Rec): string | undefined => {
  const r = o.revision ?? o.version;
  return typeof r === "number" || (typeof r === "string" && r !== "") ? String(r) : undefined;
};
const list = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const strings = (v: unknown): string[] => list(v).flatMap((x) => (typeof x === "string" ? [x] : []));

export type Outcome = "PASS" | "FAIL" | "INCONCLUSIVE" | "ERROR" | "SKIPPED" | "UNKNOWN";
export const toOutcome = (v: unknown): Outcome => {
  const s = typeof v === "string" ? v.toUpperCase() : "";
  return s === "PASS" || s === "FAIL" || s === "INCONCLUSIVE" || s === "ERROR" || s === "SKIPPED" ? s : "UNKNOWN";
};
/** Only PASS is a success. INCONCLUSIVE, ERROR, SKIPPED and UNKNOWN never are. */
export const isSuccess = (o: Outcome): boolean => o === "PASS";

export interface DatasetItem {
  id: string;
  name: string | undefined;
  version: string | undefined;
  designation: string | undefined;
  caseCount: number | undefined;
  contentHash: string | undefined;
  createdAt: string | undefined;
}
export function parseDatasets(items: unknown[]): DatasetItem[] {
  return items.flatMap((i): DatasetItem[] => {
    const o = rec(i);
    const id = str(o?.id);
    if (!o || !id) return [];
    return [{ id, name: str(o.name), version: revisionOf(o), designation: str(o.designation), caseCount: num(o.case_count), contentHash: str(o.content_hash), createdAt: str(o.created_at) }];
  });
}

export interface RunItem {
  id: string;
  state: string | undefined;
  kind: string | undefined;
  datasetId: string | undefined;
  createdAt: string | undefined;
}
export function parseRuns(items: unknown[]): RunItem[] {
  return items.flatMap((i): RunItem[] => {
    const o = rec(i);
    const id = str(o?.id) ?? str(o?.eval_run_id);
    if (!o || !id) return [];
    return [{ id, state: str(o.state), kind: str(o.kind), datasetId: str(o.dataset_id), createdAt: str(o.created_at) ?? str(o.started_at) }];
  });
}

export interface CaseRow {
  id: string;
  category: string | undefined;
  split: string | undefined;
  outcome: Outcome;
  expected: string | undefined;
  actual: string | undefined;
}
export interface MetricRow {
  name: string;
  /** Undefined when null, missing or flagged unknown. Never coerced to zero. */
  value: number | string | undefined;
  numerator: number | undefined;
  denominator: number | undefined;
  inconclusive: number | undefined;
  errors: number | undefined;
  samples: number | undefined;
}
export interface CheckRow {
  name: string;
  result: Outcome;
}
export interface Report {
  id: string | undefined;
  state: string | undefined;
  kind: string | undefined;
  contractRevisionId: string | undefined;
  counts: Record<"pass" | "fail" | "inconclusive" | "error" | "skipped", number | undefined>;
  denominator: number | undefined;
  metrics: MetricRow[];
  cases: CaseRow[];
  baseline: Record<string, string>;
  hashes: Record<string, string>;
  environment: Record<string, string>;
  notTested: string[];
  limitations: string[];
  stale: boolean | undefined;
  staleReason: string | undefined;
  complete: boolean | undefined;
  checks: CheckRow[] | undefined;
}

const scalars = (v: unknown): Record<string, string> => {
  const o = rec(v);
  if (!o) return {};
  return Object.fromEntries(Object.entries(o).flatMap(([k, x]) => (typeof x === "string" || typeof x === "number" || typeof x === "boolean" ? [[k, String(x)]] : x === null ? [[k, "UNKNOWN"]] : [])));
};

export function parseReport(raw: unknown): Report {
  const r = rec(raw) ?? {};
  const c = rec(r.counts) ?? rec(r.summary) ?? r;
  const pick = (...keys: string[]) => keys.flatMap((k) => [num(c[k]), num(r[k])]).find((v) => v !== undefined);
  const metrics = list(r.metrics).flatMap((m): MetricRow[] => {
    const o = rec(m);
    const name = str(o?.name);
    if (!o || !name) return [];
    const v = typeof o.value === "number" || typeof o.value === "string" ? o.value : undefined;
    return [
      {
        name,
        value: o.unknown_flag === true ? undefined : v,
        numerator: num(o.numerator),
        denominator: num(o.denominator),
        inconclusive: num(o.inconclusive_count),
        errors: num(o.error_count),
        samples: num(o.sample_count),
      },
    ];
  });
  const cases = list(r.cases ?? r.case_results ?? r.per_case).flatMap((x): CaseRow[] => {
    const o = rec(x);
    const id = str(o?.case_id) ?? str(o?.id);
    if (!o || !id) return [];
    const show = (v: unknown) => (typeof v === "string" ? v : typeof v === "number" || typeof v === "boolean" ? String(v) : undefined);
    return [{ id, category: str(o.category), split: str(o.split), outcome: toOutcome(o.outcome), expected: show(o.expected), actual: show(o.actual) }];
  });
  const checks = Array.isArray(r.critical_checks)
    ? list(r.critical_checks).flatMap((x): CheckRow[] => {
        const o = rec(x);
        const name = str(o?.name);
        return o && name ? [{ name, result: toOutcome(o.result) }] : [];
      })
    : undefined;
  return {
    id: str(r.id) ?? str(r.report_id),
    state: str(r.state),
    kind: str(r.kind) ?? str(r.mode),
    contractRevisionId: str(r.contract_revision_id),
    counts: {
      pass: pick("pass", "pass_count", "passed"),
      fail: pick("fail", "fail_count", "failed"),
      inconclusive: pick("inconclusive", "inconclusive_count"),
      error: pick("error", "error_count"),
      skipped: pick("skipped", "skipped_count"),
    },
    denominator: pick("denominator", "eligible_cases", "eligible"),
    metrics,
    cases,
    baseline: scalars(r.baseline_comparison),
    hashes: { ...scalars({ config_hash: r.config_hash, dataset_hash: r.dataset_hash, grader_hash: r.grader_hash, threshold_hash: r.threshold_hash, manifest_hash: r.manifest_hash }), ...scalars(r.provenance_hashes ?? r.hashes) },
    environment: scalars(r.environment),
    notTested: strings(r.not_tested),
    limitations: strings(r.known_limitations),
    stale: typeof r.stale === "boolean" ? r.stale : undefined,
    staleReason: str(r.stale_reason),
    complete: typeof r.evidence_complete === "boolean" ? r.evidence_complete : undefined,
    checks,
  };
}

/** UI-117 and EVAL-23. Returns the reasons activation is blocked. Anything not affirmatively good blocks, so UNKNOWN blocks. */
export function activationBlockers(r: Report): string[] {
  const out: string[] = [];
  if (r.stale === true) out.push(`Evidence is stale${r.staleReason ? `: ${r.staleReason}` : ""}. Start a new evaluation run to revalidate.`);
  else if (r.stale === undefined) out.push("Evidence freshness is UNKNOWN.");
  if (r.complete === false) out.push("Evidence is incomplete.");
  else if (r.complete === undefined) out.push("Evidence completeness is UNKNOWN.");
  if (r.checks === undefined) out.push("Critical checks are UNKNOWN.");
  else for (const c of r.checks) if (c.result !== "PASS") out.push(`Critical check ${c.name} is ${c.result}.`);
  return out;
}

export interface FeedbackItem {
  id: string;
  kind: string | undefined;
  annotation: string | undefined;
  reviewState: string | undefined;
  revision: string | undefined;
}
export function parseFeedback(items: unknown[]): FeedbackItem[] {
  return items.flatMap((i): FeedbackItem[] => {
    const o = rec(i);
    const id = str(o?.id);
    if (!o || !id) return [];
    return [{ id, kind: str(o.kind), annotation: str(o.sanitized_annotation) ?? str(o.annotation), reviewState: str(o.review_state), revision: revisionOf(o) }];
  });
}

export interface ActivationItem {
  id: string;
  status: string | undefined;
  manifestHash: string | undefined;
  expiresAt: string | undefined;
  revision: string | undefined;
}
export function parseActivations(items: unknown[]): ActivationItem[] {
  return items.flatMap((i): ActivationItem[] => {
    const o = rec(i);
    const id = str(o?.id);
    if (!o || !id) return [];
    return [{ id, status: str(o.status), manifestHash: str(o.manifest_hash), expiresAt: str(o.expires_at), revision: revisionOf(o) }];
  });
}
