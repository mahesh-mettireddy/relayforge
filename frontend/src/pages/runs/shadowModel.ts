// Reads the two persisted artifacts of a deterministic shadow run (ADR-29): `comparison.report.json` and
// `candidate.json`. Nothing here computes a business result. It only validates and presents what the worker stored,
// and a value that is absent or malformed is reported as unknown, never as zero.

export type Outcome = "AGREEMENT" | "DISAGREEMENT" | "INCONCLUSIVE";

export interface DisagreementRow {
  key: string;
  kind: string;
  baseline: string;
  candidate: string;
  detail?: string;
}

export interface ComparisonView {
  outcome: Outcome;
  contentHash?: string;
  reasons: string[];
  comparedKeys?: number;
  agreedKeys?: number;
  sameSnapshot?: boolean;
  writeCapabilities?: number;
  baselineCounts?: Record<string, number>;
  candidateCounts?: Record<string, number>;
  disagreements: DisagreementRow[];
  inputProvenance: { name: string; artifactId: string; sha256: string }[];
}

export const REPORT_NAME = "comparison.report.json";
export const CANDIDATE_NAME = "candidate.json";
const OUTCOMES: readonly string[] = ["AGREEMENT", "DISAGREEMENT", "INCONCLUSIVE"];
const DECIMAL = /^-?[0-9]+(\.[0-9]+)?$/;
const SHA256 = /^[a-f0-9]{64}$/;

function rec(v: unknown): Record<string, unknown> | undefined {
  return v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : undefined;
}

function counts(v: unknown): Record<string, number> | undefined {
  const o = rec(v);
  if (!o) return undefined;
  const out: Record<string, number> = {};
  for (const [k, n] of Object.entries(o)) {
    if (typeof n !== "number" || !Number.isFinite(n)) return undefined;
    out[k] = n;
  }
  return out;
}

function parseJson(text: string): unknown {
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return undefined;
  }
}

/** `undefined` when the document is not a comparison report. */
export function parseComparison(text: string): ComparisonView | undefined {
  const envelope = rec(parseJson(text));
  const report = rec(envelope?.report);
  if (!report || typeof report.outcome !== "string" || !OUTCOMES.includes(report.outcome)) return undefined;
  const reasons = Array.isArray(report.reason_codes) ? report.reason_codes.filter((r): r is string => typeof r === "string") : [];
  const rows: DisagreementRow[] = [];
  if (Array.isArray(report.disagreements)) {
    for (const raw of report.disagreements) {
      const d = rec(raw);
      if (!d || typeof d.key !== "string") continue;
      rows.push({
        key: d.key,
        kind: typeof d.reason === "string" ? d.reason : typeof d.kind === "string" ? d.kind : "UNKNOWN",
        baseline: typeof d.baseline === "string" ? d.baseline : "UNKNOWN",
        candidate: typeof d.candidate === "string" ? d.candidate : "UNKNOWN",
        ...(typeof d.detail === "string" ? { detail: d.detail } : {}),
      });
    }
  }
  const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : undefined);
  const snapshot = rec(report.snapshot);
  const baselineCounts = counts(report.baseline_counts);
  const candidateCounts = counts(report.candidate_counts);
  const compared = num(report.compared_keys);
  const agreed = num(report.agreed_keys);
  const writes = num(report.write_capabilities_registered);
  return {
    outcome: report.outcome as Outcome,
    ...(typeof report.content_sha256 === "string" && SHA256.test(report.content_sha256) ? { contentHash: report.content_sha256 } : {}),
    reasons,
    disagreements: rows,
    inputProvenance: Object.entries(rec(envelope?.input_artifacts) ?? {}).flatMap(([name, value]) => {
      const input = rec(value);
      const id = input?.artifact_id;
      const hash = input?.sha256;
      return typeof id === "string" && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(id)
        && typeof hash === "string" && /^[a-f0-9]{64}$/i.test(hash)
        ? [{ name, artifactId: id, sha256: hash }] : [];
    }),
    ...(compared !== undefined ? { comparedKeys: compared } : {}),
    ...(agreed !== undefined ? { agreedKeys: agreed } : {}),
    ...(typeof snapshot?.same_snapshot === "boolean" ? { sameSnapshot: snapshot.same_snapshot } : {}),
    ...(writes !== undefined ? { writeCapabilities: writes } : {}),
    ...(baselineCounts ? { baselineCounts } : {}),
    ...(candidateCounts ? { candidateCounts } : {}),
  };
}

export function advisoryName(view: ComparisonView): string | undefined {
  return view.contentHash ? `shadow-explanation-${view.contentHash.slice(0, 16)}.json` : undefined;
}

/** Only a stored advisory tied to this specific deterministic result can be shown here. */
export function parseShadowAdvisory(text: string, view: ComparisonView): string | undefined {
  const advisory = rec(parseJson(text));
  if (!view.contentHash || advisory?.kind !== "shadow_explanation" || advisory.advisory !== true ||
      advisory.changes_outcome !== false || advisory.report_content_sha256 !== view.contentHash ||
      advisory.deterministic_outcome !== view.outcome) return undefined;
  const explanation = advisory.explanation;
  return typeof explanation === "string" && explanation.trim() ? explanation : undefined;
}

/** Exact sum of decimal strings (no floating point). `undefined` when any value is not a decimal string. */
export function sumDecimals(values: readonly string[]): string | undefined {
  let scale = 0;
  for (const v of values) {
    if (!DECIMAL.test(v)) return undefined;
    scale = Math.max(scale, (v.split(".")[1] ?? "").length);
  }
  let total = 0n;
  for (const v of values) {
    const negative = v.startsWith("-");
    const [whole = "0", frac = ""] = v.replace("-", "").split(".");
    const units = BigInt(whole + frac.padEnd(scale, "0"));
    total += negative ? -units : units;
  }
  const negative = total < 0n;
  const digits = (negative ? -total : total).toString().padStart(scale + 1, "0");
  const text = scale === 0 ? digits : `${digits.slice(0, -scale)}.${digits.slice(-scale)}`;
  return negative && /[1-9]/.test(text) ? `-${text}` : text;
}

/**
 * Total of the amount differences of the candidate's `amount_mismatch` entries, as a decimal string.
 * `undefined` when the candidate artifact is absent or does not carry the entries.
 */
export function totalDifference(candidateText: string | undefined): string | undefined {
  if (candidateText === undefined) return undefined;
  const result = rec(rec(parseJson(candidateText))?.result);
  const entries = result?.entries;
  if (!Array.isArray(entries)) return undefined;
  const differences: string[] = [];
  for (const raw of entries) {
    const e = rec(raw);
    if (!e || e.category !== "amount_mismatch") continue;
    if (typeof e.difference !== "string") return undefined;
    differences.push(e.difference);
  }
  return sumDecimals(differences);
}
