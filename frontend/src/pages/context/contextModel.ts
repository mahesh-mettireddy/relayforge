import { toArray, toRecord } from "../runs/runModel";

/**
 * GET /v1/runs/{id}/context exposes sanitized envelope metadata. This module reads it defensively.
 * Only named, whitelisted fields are extracted. Anything else, including any prompt text, is dropped. A
 * missing or malformed value becomes `undefined`, which the page shows as UNKNOWN. It is never turned into 0.
 */

export type CountState = "ESTIMATED" | "ACTUAL" | "UNKNOWN";
export interface CountValue {
  value: number | null;
  state: CountState;
}

export function parseCount(v: unknown): CountValue | undefined {
  const r = toRecord(v);
  if (!r) return undefined;
  const state = r.state;
  if (state !== "ESTIMATED" && state !== "ACTUAL" && state !== "UNKNOWN") return undefined;
  if (state === "UNKNOWN") return { value: null, state };
  return typeof r.value === "number" && Number.isFinite(r.value) ? { value: r.value, state } : { value: null, state: "UNKNOWN" };
}

const num = (v: unknown): number | undefined => (typeof v === "number" && Number.isFinite(v) ? v : undefined);
const str = (v: unknown): string | undefined => (typeof v === "string" && v.length > 0 ? v : undefined);
/** A scalar for display. Objects and arrays are not stringified, so nested content can never leak through. */
export const scalar = (v: unknown): string | undefined =>
  typeof v === "string" ? v : typeof v === "number" || typeof v === "boolean" ? String(v) : undefined;

export interface BucketRow {
  bucket: string;
  allocated: number | undefined;
  used: CountValue | undefined;
}
export interface FactRow {
  key: string;
  revision: string | undefined;
  provenance: string | undefined;
  artifactId: string | undefined;
  superseded: boolean | undefined;
}
export interface NoteRow {
  label: string;
  detail: string | undefined;
}
interface ModelCallRow {
  id: string;
  outcome: string;
  failureCode: string | undefined;
  input: CountValue | undefined;
  output: CountValue | undefined;
}
export interface ContextBuild {
  id: string;
  stepId: string | undefined;
  builtAt: string | undefined;
  envelopeHash?: string | undefined;
  dependencyHash?: string | undefined;
  modelCalls?: ModelCallRow[];
  contextLimit: number | undefined;
  outputReserve: number | undefined;
  safetyMargin: number | undefined;
  estimatedInput: CountValue | undefined;
  actualInput: CountValue | undefined;
  estimatedOutput: CountValue | undefined;
  actualOutput: CountValue | undefined;
  buckets: BucketRow[];
  capabilities: string[];
  facts: FactRow[];
  dependencyVector: { key: string; value: string }[];
  provenance: NoteRow[];
  retrieval: NoteRow[];
  compaction: NoteRow[];
  sanitization: { key: string; value: string }[];
  truncation: NoteRow[];
  invalidations: NoteRow[];
  baseline: { measured: boolean; definition: string | undefined; reduction: string | undefined };
}

const counters = (v: unknown): { key: string; value: string }[] => {
  const r = toRecord(v);
  if (!r) return [];
  return Object.entries(r).flatMap(([key, val]) => {
    const s = scalar(val);
    return s === undefined ? [] : [{ key, value: s }];
  });
};

const notes = (v: unknown, labelKeys: string[], detailKeys: string[]): NoteRow[] =>
  (toArray(v) ?? []).flatMap((item) => {
    const r = toRecord(item);
    if (!r) {
      const s = scalar(item);
      return s ? [{ label: s, detail: undefined }] : [];
    }
    const label = labelKeys.map((k) => str(r[k])).find(Boolean);
    const detail = detailKeys.map((k) => scalar(r[k])).find((d) => d !== undefined);
    return [{ label: label ?? "UNKNOWN", detail }];
  });

function parseBuild(raw: unknown, index: number): ContextBuild | undefined {
  const r = toRecord(raw);
  if (!r) return undefined;
  const ledger = toRecord(r.budget_ledger) ?? toRecord(r.budget) ?? {};
  const alloc = toRecord(ledger.allocation) ?? {};
  const usedBy = toRecord(ledger.used) ?? toRecord(r.usage_by_bucket) ?? {};
  const usage = toRecord(r.usage) ?? {};
  const buckets = Object.entries(alloc).map(([bucket, a]) => ({ bucket, allocated: num(a), used: parseCount(usedBy[bucket]) }));
  const facts: FactRow[] = (toArray(r.facts) ?? toArray(r.fact_revisions) ?? []).flatMap((f) => {
    const fr = toRecord(f);
    if (!fr) return [];
    return [
      {
        key: str(fr.key) ?? str(fr.name) ?? str(fr.fact_id) ?? "UNKNOWN",
        revision: scalar(fr.revision) ?? scalar(fr.revision_no),
        provenance: str(fr.provenance) ?? str(toRecord(fr.provenance)?.source_type) ?? str(fr.source_type),
        artifactId: str(toRecord(fr.provenance)?.artifact_id) ?? str(fr.artifact_id),
        superseded: typeof fr.superseded === "boolean" ? fr.superseded
          : fr.status === "SUPERSEDED" ? true : fr.status === "CURRENT" ? false : undefined,
      },
    ];
  });
  const caps = (toArray(r.allowed_capability_set) ?? toArray(r.capabilities) ?? toArray(r.selected_capability_ids) ?? []).flatMap((c) => {
    const cr = toRecord(c);
    if (!cr) return scalar(c) ? [scalar(c) as string] : [];
    const name = str(cr.key) ?? str(cr.capability_key) ?? str(cr.capability_id);
    const ver = scalar(cr.capability_version) ?? scalar(cr.version);
    return name ? [ver ? `${name} v${ver}` : name] : [];
  });
  const dv = toRecord(r.dependency_vector) ?? toRecord(r.version_vector) ?? {};
  const baseline = toRecord(r.baseline);
  const measured = baseline?.measured === true;
  return {
    id: str(r.id) ?? str(r.build_id) ?? `build-${index}`,
    stepId: str(r.step_id),
    builtAt: str(r.built_at) ?? str(r.created_at),
    contextLimit: num(ledger.context_limit),
    outputReserve: num(ledger.output_reserve) ?? num(ledger.reserved_output),
    safetyMargin: num(ledger.safety_margin),
    estimatedInput: parseCount(usage.estimated_input_tokens) ?? parseCount(ledger.estimated_input) ?? undefined,
    actualInput: parseCount(usage.input_tokens),
    estimatedOutput: parseCount(usage.estimated_output_tokens),
    actualOutput: parseCount(usage.output_tokens),
    buckets,
    capabilities: caps,
    facts,
    dependencyVector: counters(dv),
    provenance: notes(r.provenance, ["citation_id", "source_id"], ["source_type"]),
    retrieval: notes(r.retrieval ?? r.retrieval_decisions, ["source", "decision", "id"], ["reason", "outcome"]),
    compaction: notes(r.compaction ?? r.compaction_decisions, ["kind", "decision", "id"], ["reason", "outcome"]),
    sanitization: counters(r.sanitization ?? r.sanitization_counters),
    truncation: notes(r.truncation, ["source"], ["reason"]),
    invalidations: notes(r.invalidations ?? r.invalidation, ["reason", "entity", "id"], ["at", "detail"]),
    baseline: { measured, definition: measured ? str(baseline?.definition) : undefined, reduction: measured ? scalar(baseline?.reduction) : undefined },
  };
}

function parseEnvelope(value: unknown, index: number): ContextBuild | undefined {
  const envelope = toRecord(value);
  if (!envelope || !str(envelope.envelope_id)) return undefined;
  const budget = toRecord(envelope.budget);
  const estimate = num(envelope.estimated_input_tokens);
  const notesByKind = (kind: string) => (toArray(envelope.notes) ?? [])
    .map(toRecord).filter((n) => n?.kind === kind)
    .map((n) => ({ code: n?.code, detail: n?.detail }));
  const build = parseBuild({
    id: envelope.envelope_id, step_id: envelope.step_id, created_at: envelope.created_at,
    budget: { ...budget, allocation: budget?.granted },
    usage: { estimated_input_tokens: { state: "ESTIMATED", value: estimate }, input_tokens: envelope.input_tokens },
    fact_revisions: (toArray(envelope.fact_revisions) ?? []).map((f) => {
      const fact = toRecord(f);
      return { fact_id: fact?.entity_id, revision_no: fact?.revision_no, provenance: fact?.provenance_ref };
    }),
    selected_capability_ids: envelope.selected_capability_ids,
    sanitization: envelope.sanitization,
  }, index);
  if (!build) return undefined;
  return {
    ...build,
    envelopeHash: str(envelope.envelope_hash),
    dependencyHash: str(envelope.dependency_vector_hash),
    retrieval: notes(notesByKind("RETRIEVAL"), ["code"], ["detail"]),
    compaction: notes(notesByKind("COMPACTION"), ["code"], ["detail"]),
    invalidations: notes(notesByKind("INVALIDATION"), ["code"], ["detail"]),
    dependencyVector: (toArray(envelope.dependency_revisions) ?? []).flatMap((item) => {
      const dependency = toRecord(item);
      const type = str(dependency?.dep_type);
      const id = str(dependency?.dep_id);
      const revision = num(dependency?.revision_no);
      return type && id && revision !== undefined ? [{ key: `${type} ${id}`, value: String(revision) }] : [];
    }),
    modelCalls: (toArray(envelope.model_calls) ?? []).flatMap((item) => {
      const call = toRecord(item);
      const id = str(call?.id);
      const outcome = str(call?.outcome);
      const usage = toRecord(call?.usage);
      return id && outcome ? [{
        id, outcome, failureCode: str(call?.failure_code),
        input: parseCount(usage?.input_tokens), output: parseCount(usage?.output_tokens),
      }] : [];
    }),
  };
}

/** Reads API-047 envelopes, newest first, and preserves the older build shapes for existing callers. */
export function parseContext(raw: unknown): ContextBuild[] {
  const r = toRecord(raw);
  if (!r) return [];
  if ("envelopes" in r) {
    return (toArray(r.envelopes) ?? []).map(parseEnvelope).filter((b): b is ContextBuild => b !== undefined).reverse();
  }
  const list = toArray(r.items) ?? toArray(r.builds) ?? toArray(r.manifests);
  const rows = list ?? (Object.keys(r).length > 0 ? [r] : []);
  return rows.map(parseBuild).filter((b): b is ContextBuild => b !== undefined);
}
