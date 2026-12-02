import { useState, type FormEvent } from "react";
import type { DisplayError } from "../../api/client";
import { useApiMutation } from "../../api/hooks";
import { objectField } from "../../api/operations";
import { Field, inputCls, looksLikeSecretConfig, parseJsonField, primaryCls, ChangeError, recs, newIdempotencyKey, text, useListQuery, type Rec } from "./kit";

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
const MODES = ["dry_run", "shadow", "live"] as const;

export interface DraftState {
  json: Record<string, string>;
  refs: Record<string, string>;
  mode: string;
}

export function draftFrom(r: Rec): DraftState {
  return {
    json: Object.fromEntries(JSON_FIELDS.map(([k]) => [k, JSON.stringify(r[k] ?? {}, null, 2)])),
    refs: Object.fromEntries(REF_FIELDS.map(([k]) => [k, text(r, k) ?? ""])),
    mode: text(r, "default_mode") ?? "dry_run",
  };
}

/** Builds the draft body. JSON that does not parse is reported as a hint only, the server validates authoritatively (UI-82). */
export function draftBody(s: DraftState): { body?: Rec; errors: Record<string, string> } {
  const errors: Record<string, string> = {};
  const body: Rec = { default_mode: s.mode };
  for (const [k] of JSON_FIELDS) {
    const p = parseJsonField(s.json[k]!);
    if (p.error) errors[k] = p.error;
    else if (looksLikeSecretConfig(p.value)) errors[k] = "Must not contain secret values or credentials";
    else body[k] = p.value;
  }
  for (const [k] of REF_FIELDS) if (s.refs[k]) body[k] = s.refs[k];
  return { body, errors };
}

function RefSelect({ field, label, path, value, onChange, disabled }: { field: string; label: string; path: (typeof REF_FIELDS)[number][2]; value: string; onChange: (v: string) => void; disabled: boolean }) {
  const { q } = useListQuery(path, { limit: 100 });
  const items = recs(q.data?.items);
  return (
    <Field id={`dr-${field}`} label={label} hint={q.unavailable ? "UNAVAILABLE: the list could not be read, so no choices are offered." : undefined}>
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
export function DraftForm({ initial, readOnly, saving, error, onSave }: { initial: Rec; readOnly: boolean; saving: boolean; error: DisplayError | undefined; onSave: (body: Rec) => void }) {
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
        <RefSelect key={k} field={k} label={label} path={path} value={s.refs[k]!} disabled={readOnly} onChange={(v) => setS({ ...s, refs: { ...s.refs, [k]: v } })} />
      ))}
      <p className="mb-3 text-sm text-muted" data-testid="draft-capabilities-unavailable">
        UNAVAILABLE: the capability set of a draft has no field in the public contract (ContractDraft declares no properties), so it is not edited here.
      </p>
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
            Save draft
          </button>
        </>
      )}
    </form>
  );
}

export function useCreateContract() {
  return useApiMutation<unknown, { name: string; draft: Rec }>({
    mutator: (c, v, signal) => c.POST("/v1/contracts", { params: { header: { "Idempotency-Key": newIdempotencyKey() } }, body: { name: v.name, draft: objectField(v.draft) }, signal }),
  });
}
