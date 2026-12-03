import { useState, type FormEvent } from "react";
import type { DisplayError } from "../../api/client";
import { useApiMutation } from "../../api/hooks";
import { objectField, type BodyOf } from "../../api/operations";
import { Field, inputCls, looksLikeSecretConfig, parseJsonField, primaryCls, ChangeError, newIdempotencyKey, recs, strList, text, useListQuery, type Rec } from "./kit";

/** The full contract draft. Every field is required by the contract (ContractDraft). */
export type DraftBodyT = BodyOf<"/v1/contracts/{id}/draft", "put">;
type RunMode = DraftBodyT["default_mode"];

export const JSON_FIELDS = [
  ["input_schema", "Input schema"],
  ["output_schema", "Output schema"],
  ["business_assertions", "Business assertions"],
  ["budgets", "Budgets"],
  ["approval_policy", "Approval requirements"],
  ["evaluation_requirements", "Activation and evaluation requirements"],
  ["step_graph", "Step graph"],
] as const;
export const REF_FIELDS = [
  ["prompt_version_id", "Prompt version", "/v1/prompt-versions"],
  ["model_profile_id", "Model profile", "/v1/model-profiles"],
  ["policy_version_id", "Policy version", "/v1/policies"],
  ["privacy_version_id", "Privacy version", "/v1/privacy-policies"],
] as const;
const MODES: readonly RunMode[] = ["dry_run", "shadow", "live"];
const BUDGET_KINDS = ["TOKENS", "COST", "WALL_TIME_MS", "STEPS", "MODEL_CALLS", "TOOL_CALLS", "RETRIES", "OUTPUT_BYTES"];
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

/** Shape checks that stop a request the contract cannot accept. Limits and semantics stay with the server, which is authoritative. */
const FIELD_CHECK: Record<string, (v: unknown) => string | undefined> = {
  input_schema: (v) => (isObj(v) ? undefined : "Must be a JSON object"),
  output_schema: (v) => (isObj(v) ? undefined : "Must be a JSON object"),
  business_assertions: (v) =>
    isObj(v) && Object.values(v).every((a) => isObj(a) && typeof a.description === "string" && a.description !== "" && isObj(a.parameters)) ? undefined : "Must be an object of assertions, each with description and parameters",
  budgets: (v) => (isObj(v) && Object.entries(v).every(([k, n]) => BUDGET_KINDS.includes(k) && typeof n === "number" && n >= 0) ? undefined : `Must be an object keyed by ${BUDGET_KINDS.join(", ")} with numbers of zero or more`),
  approval_policy: (v) =>
    isObj(v) && (v.minimum_risk_class === undefined || ["LOW", "MEDIUM", "HIGH"].includes(String(v.minimum_risk_class))) && (v.expires_in_seconds === undefined || Number.isInteger(v.expires_in_seconds)) ? undefined : "minimum_risk_class is LOW, MEDIUM or HIGH and expires_in_seconds is a whole number",
  evaluation_requirements: (v) => (isObj(v) && (v.min_pass_rate === undefined || typeof v.min_pass_rate === "string") ? undefined : "Must be an object. min_pass_rate is a decimal string"),
  step_graph: (v) =>
    isObj(v) && (v.steps === undefined || (Array.isArray(v.steps) && v.steps.every((n) => isObj(n) && typeof n.step_key === "string" && typeof n.title === "string" && Array.isArray(n.capability_ids) && Array.isArray(n.depends_on)))) ? undefined : "Each step needs step_key, title, capability_ids and depends_on",
};

export interface DraftState {
  json: Record<string, string>;
  refs: Record<string, string>;
  mode: string;
  /** Capability IDs, one per line. */
  capabilities: string;
}

export function draftFrom(r: Rec): DraftState {
  return {
    json: Object.fromEntries(JSON_FIELDS.map(([k]) => [k, JSON.stringify(r[k] ?? {}, null, 2)])),
    refs: Object.fromEntries(REF_FIELDS.map(([k]) => [k, text(r, k) ?? ""])),
    mode: text(r, "default_mode") ?? "dry_run",
    capabilities: strList(r.capability_ids).join("\n"),
  };
}

/** Builds the draft body. Shape problems are reported per field. The server validates authoritatively (UI-82). */
export function draftBody(s: DraftState): { body?: DraftBodyT; errors: Record<string, string> } {
  const errors: Record<string, string> = {};
  const parsed: Record<string, unknown> = {};
  const mode = MODES.find((m) => m === s.mode);
  if (!mode) errors.mode = "Choose a default mode";
  for (const [k] of JSON_FIELDS) {
    const p = parseJsonField(s.json[k]!);
    if (p.error) errors[k] = p.error;
    // Budget keys are fixed contract names (TOKENS is one) and every value must be a number, so the secret-name scan does not apply.
    else if (k !== "budgets" && looksLikeSecretConfig(p.value)) errors[k] = "Must not contain secret values or credentials";
    else {
      const bad = FIELD_CHECK[k]?.(p.value);
      if (bad) errors[k] = bad;
      else parsed[k] = p.value;
    }
  }
  for (const [k, label] of REF_FIELDS) if (!UUID.test(s.refs[k] ?? "")) errors[k] = `Select a ${label.toLowerCase()}`;
  const capabilityIds = s.capabilities.split("\n").map((x) => x.trim()).filter(Boolean);
  if (!capabilityIds.every((c) => UUID.test(c)) || new Set(capabilityIds).size !== capabilityIds.length) errors.capabilities = "One distinct capability ID (UUID) per line";
  if (Object.keys(errors).length > 0 || !mode) return { errors };
  // Each field was shape-checked above. The generated JsonDocument type cannot express object contents.
  const body: DraftBodyT = {
    input_schema: objectField(parsed.input_schema),
    output_schema: objectField(parsed.output_schema),
    business_assertions: parsed.business_assertions as DraftBodyT["business_assertions"],
    budgets: parsed.budgets as DraftBodyT["budgets"],
    default_mode: mode,
    approval_policy: parsed.approval_policy as DraftBodyT["approval_policy"],
    evaluation_requirements: parsed.evaluation_requirements as DraftBodyT["evaluation_requirements"],
    step_graph: parsed.step_graph as DraftBodyT["step_graph"],
    capability_ids: capabilityIds,
    prompt_version_id: s.refs.prompt_version_id!,
    model_profile_id: s.refs.model_profile_id!,
    policy_version_id: s.refs.policy_version_id!,
    privacy_version_id: s.refs.privacy_version_id!,
  };
  return { body, errors };
}

function RefSelect({ field, label, path, value, onChange, disabled, error }: { field: string; label: string; error?: string | undefined; path: (typeof REF_FIELDS)[number][2]; value: string; onChange: (v: string) => void; disabled: boolean }) {
  const { q } = useListQuery(path, { limit: 100 });
  const items = recs(q.data?.items);
  return (
    <Field id={`dr-${field}`} label={label} error={error} hint={q.unavailable ? "UNAVAILABLE: the list could not be read, so no choices are offered." : undefined}>
      <select id={`dr-${field}`} className={inputCls} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
        <option value="">Not selected</option>
        {value && !items.some((i) => text(i, "id") === value) ? <option value={value}>{value}</option> : null}
        {items.map((i) => (
          <option key={text(i, "id")} value={text(i, "id")}>
            {text(i, "name") ?? text(i, "id")} v{text(i, "version_no") ?? "?"} ({text(i, "lifecycle") ?? "UNKNOWN"})
          </option>
        ))}
      </select>
    </Field>
  );
}

/** Guided form. Editable only for a DRAFT. A published revision renders the same fields read-only. */
export function DraftForm({ initial, readOnly, saving, error, onSave, submitLabel = "Save draft" }: { initial: Rec; readOnly: boolean; saving: boolean; error: DisplayError | undefined; onSave: (body: DraftBodyT) => void; submitLabel?: string }) {
  const [s, setS] = useState<DraftState>(() => draftFrom(initial));
  const [errs, setErrs] = useState<Record<string, string>>({});
  function submit(e: FormEvent) {
    e.preventDefault();
    const r = draftBody(s);
    setErrs(r.errors);
    if (Object.keys(r.errors).length === 0 && r.body) onSave(r.body);
  }
  return (
    <form onSubmit={submit} noValidate aria-label={readOnly ? "Published revision (read only)" : "Draft revision"}>
      <Field id="dr-mode" label="Default mode">
        <select id="dr-mode" className={inputCls} disabled={readOnly} value={s.mode} onChange={(e) => setS({ ...s, mode: e.target.value })}>
          {MODES.map((m) => (
            <option key={m}>{m}</option>
          ))}
        </select>
      </Field>
      {REF_FIELDS.map(([k, label, path]) => (
        <RefSelect key={k} field={k} label={label} path={path} value={s.refs[k]!} error={errs[k]} disabled={readOnly} onChange={(v) => setS({ ...s, refs: { ...s.refs, [k]: v } })} />
      ))}
      <Field id="dr-capabilities" label="Capability IDs (one per line)" hint="Capabilities the draft may use. Choose from the connector pages." error={errs.capabilities}>
        <textarea id="dr-capabilities" className={`${inputCls} mono`} rows={3} readOnly={readOnly} value={s.capabilities} onChange={(e) => setS({ ...s, capabilities: e.target.value })} />
      </Field>
      {JSON_FIELDS.map(([k, label]) => (
        <Field key={k} id={`dr-${k}`} label={`${label} (JSON)`} error={errs[k]}>
          <textarea id={`dr-${k}`} className={`${inputCls} mono`} rows={4} readOnly={readOnly} value={s.json[k]} onChange={(e) => setS({ ...s, json: { ...s.json, [k]: e.target.value } })} />
        </Field>
      ))}
      {readOnly ? null : (
        <>
          <p className="mb-2 text-sm text-muted">Only structured fields are accepted. There is no code or URL entry. Server validation is authoritative.</p>
          <ChangeError error={error} />
          <button type="submit" className={`${primaryCls} mt-2`} disabled={saving}>
            {submitLabel}
          </button>
        </>
      )}
    </form>
  );
}

export function useCreateContract() {
  return useApiMutation<unknown, { name: string; draft: DraftBodyT }>({
    mutator: (c, v, signal) => c.POST("/v1/contracts", { params: { header: { "Idempotency-Key": newIdempotencyKey() } }, body: { name: v.name, draft: v.draft }, signal }),
  });
}
