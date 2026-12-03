import type { ColumnDef } from "@tanstack/react-table";
import { useMemo, useState, type FormEvent } from "react";
import type { DisplayError } from "../../api/client";
import { useApiMutation } from "../../api/hooks";
import { objectField, type BodyOf } from "../../api/operations";
import { DataTable } from "../../components/DataTable";
import { Drawer } from "../../components/Drawer";
import { KeyValue } from "../../components/KeyValue";
import { PageHeader } from "../../components/PageHeader";
import { ForbiddenState } from "../../components/PageState";
import { Tabs } from "../../components/Tabs";
import { useSession } from "../../session/SessionProvider";
import {
  buttonCls,
  ChangeError,
  deep,
  emptySecretRef,
  Field,
  inputCls,
  JsonView,
  ListFooter,
  newIdempotencyKey,
  parseJsonObjectField,
  primaryCls,
  QueryGate,
  rec,
  recs,
  SecretRefFields,
  secretRefBody,
  text,
  TextBadge,
  useInvalidate,
  useListQuery,
  validateSecretRef,
  type Rec,
  type SecretRefValue,
} from "../studio/kit";

type Kind = "model" | "prompt";
type ModelBody = BodyOf<"/v1/model-profiles", "post">;
type PromptBody = BodyOf<"/v1/prompt-versions", "post">;
type Created = { kind: "model"; body: ModelBody } | { kind: "prompt"; body: PromptBody };
const DESTINATION_CLASSES = ["PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED"] as const;
const DECIMAL = /^-?[0-9]+(\.[0-9]+)?$/;
const PATH = { model: "/v1/model-profiles", prompt: "/v1/prompt-versions" } as const;
const WRITE: Record<Kind, string> = { model: "profile:write", prompt: "profile:write" };

function Lifecycle({ value }: { value: string | undefined }) {
  if (!value) return <TextBadge label="Lifecycle UNKNOWN" />;
  return <TextBadge label={value} tone={value === "APPROVED" ? "good" : value === "RETIRED" ? "bad" : "warn"} title={value === "APPROVED" ? "Approved configuration" : undefined} />;
}

const shortHash = (h: string | undefined) => (h ? h.slice(0, 16) : undefined);

function VersionTable({ kind, onSelect }: { kind: Kind; onSelect: (r: Rec) => void }) {
  const { can } = useSession();
  const { q, cur } = useListQuery(PATH[kind], { enabled: can("profile:read") });
  const columns = useMemo<ColumnDef<Rec, unknown>[]>(
    () => [
      {
        id: "name",
        header: "Name",
        accessorFn: (r) => text(r, "name") ?? text(r, "id"),
        cell: ({ row }) => (
          <button type="button" className="font-medium underline" aria-label={`${text(row.original, "name") ?? text(row.original, "id") ?? "UNKNOWN"} version ${text(row.original, "version_no") ?? "UNKNOWN"}`} onClick={() => onSelect(row.original)}>
            {text(row.original, "name") ?? text(row.original, "id") ?? "UNKNOWN"}
          </button>
        ),
      },
      { id: "version", header: "Version", accessorFn: (r) => text(r, "version_no") },
      { id: "lifecycle", header: "Lifecycle", accessorFn: (r) => text(r, "lifecycle"), cell: ({ row }) => <Lifecycle value={text(row.original, "lifecycle")} /> },
      ...(kind === "model"
        ? ([
            { id: "provider", header: "Provider and model", accessorFn: (r) => [text(r, "provider"), text(r, "model_id")].filter(Boolean).join(" / ") },
            { id: "ctx", header: "Context limit", accessorFn: (r) => text(r, "context_limit_tokens") },
            { id: "out", header: "Output cap", accessorFn: (r) => text(r, "max_output_tokens") },
          ] as ColumnDef<Rec, unknown>[])
        : []),
      { id: "fp", header: "Fingerprint", accessorFn: (r) => shortHash(text(r, "fingerprint")), cell: ({ row }) => <span className="mono">{shortHash(text(row.original, "fingerprint")) ?? "UNKNOWN"}</span> },
    ],
    [kind, onSelect],
  );
  if (!can("profile:read")) return <ForbiddenState />;
  return (
    <QueryGate q={q} endpoint={`GET ${PATH[kind]}`} title={kind === "model" ? "Model profiles" : "Prompt versions"}>
      {(page) => (
        <>
          <DataTable
            columns={columns}
            data={recs(page.items)}
            caption={kind === "model" ? "Model profiles" : "Prompt versions"}
            getRowId={(r) => text(r, "id") ?? JSON.stringify(r)}
            emptyTitle={kind === "model" ? "No model profiles" : "No prompt versions"}
            emptyReason="The server returned none. Create a first version to begin."
          />
          <ListFooter cur={cur} next={page.next_cursor} />
        </>
      )}
    </QueryGate>
  );
}

interface ModelForm {
  name: string;
  provider: string;
  model_id: string;
  structured_output: boolean;
  reasoning_tokens: boolean;
  cached_tokens: boolean;
  region: string;
  context: string;
  output: string;
  temperature: string;
  tokenizer: string;
  costState: "KNOWN" | "UNKNOWN";
  inCost: string;
  outCost: string;
  currency: string;
  destination: string;
  fallback: string;
  secret: SecretRefValue;
}

function modelFormFrom(base: Rec | null): ModelForm {
  const r = base ?? {};
  const caps = rec(r.capabilities);
  const cost = rec(r.cost);
  return {
    name: text(r, "name") ?? "",
    provider: text(r, "provider") ?? "",
    model_id: text(r, "model_id") ?? "",
    structured_output: caps.structured_output === true,
    reasoning_tokens: caps.reasoning_tokens === true,
    cached_tokens: caps.cached_tokens === true,
    region: text(r, "region") ?? "",
    context: text(r, "context_limit_tokens") ?? "",
    output: text(r, "max_output_tokens") ?? "",
    temperature: text(r, "temperature") ?? "",
    tokenizer: text(r, "tokenizer_strategy") ?? "",
    costState: cost.state === "KNOWN" ? "KNOWN" : "UNKNOWN",
    inCost: text(cost, "input_per_mtok") ?? "",
    outCost: text(cost, "output_per_mtok") ?? "",
    currency: text(cost, "currency") ?? "",
    destination: text(r, "allowed_destination_class") ?? "",
    fallback: text(r, "fallback_profile_id") ?? "",
    secret: emptySecretRef,
  };
}

const posInt = (s: string) => /^[1-9]\d*$/.test(s.trim());

/** New immutable version. There is no in-place edit of a stored version (UI-93). No raw provider keys are collected (UI-94). */
function ModelProfileForm({ base, profiles, submitting, error, onSubmit, onCancel }: { base: Rec | null; profiles: Rec[]; submitting: boolean; error: DisplayError | undefined; onSubmit: (body: ModelBody) => void; onCancel: () => void }) {
  const [f, setF] = useState<ModelForm>(() => modelFormFrom(base));
  const [errs, setErrs] = useState<Record<string, string | undefined>>({});
  const set = <K extends keyof ModelForm>(k: K, v: ModelForm[K]) => setF((s) => ({ ...s, [k]: v }));
  function submit(e: FormEvent) {
    e.preventDefault();
    const costKnown = f.costState === "KNOWN";
    const destination = DESTINATION_CLASSES.find((c) => c === f.destination);
    const next: Record<string, string | undefined> = {
      name: f.name.trim() ? undefined : "Name is required",
      provider: f.provider.trim() ? undefined : "Provider is required",
      model_id: f.model_id.trim() ? undefined : "Model ID is required",
      context: posInt(f.context) ? undefined : "Enter a whole number above zero",
      output: posInt(f.output) ? undefined : "Enter a whole number above zero",
      // Decimal strings are sent as typed. Money and temperature are never converted to floating point.
      temperature: f.temperature === "" || (DECIMAL.test(f.temperature) && !f.temperature.startsWith("-") && f.temperature.split(".")[0]!.length === 1 && Number(f.temperature) <= 2) ? undefined : "Temperature is a decimal between 0 and 2",
      tokenizer: f.tokenizer.trim() ? undefined : "Tokenizer strategy is required",
      destination: destination ? undefined : "Choose a destination class",
      inCost: !costKnown || DECIMAL.test(f.inCost) ? undefined : "Enter a decimal amount",
      outCost: !costKnown || DECIMAL.test(f.outCost) ? undefined : "Enter a decimal amount",
      currency: !costKnown || /^[A-Z]{3}$/.test(f.currency) ? undefined : "Enter a 3 letter code such as EUR",
      secret: validateSecretRef(f.secret, true),
    };
    setErrs(next);
    if (Object.values(next).some(Boolean) || destination === undefined) return;
    const baseNo = Number(text(base ?? {}, "version_no"));
    onSubmit({
      name: f.name.trim(),
      provider: f.provider.trim(),
      model_id: f.model_id.trim(),
      capabilities: { structured_output: f.structured_output, reasoning_tokens: f.reasoning_tokens, cached_tokens: f.cached_tokens },
      ...(f.region.trim() ? { region: f.region.trim() } : {}),
      context_limit_tokens: Number(f.context),
      max_output_tokens: Number(f.output),
      ...(f.temperature !== "" ? { temperature: f.temperature } : {}),
      tokenizer_strategy: f.tokenizer.trim(),
      cost: costKnown ? { state: "KNOWN", input_per_mtok: f.inCost, output_per_mtok: f.outCost, currency: f.currency } : { state: "UNKNOWN", input_per_mtok: null, output_per_mtok: null, currency: null },
      allowed_destination_class: destination,
      ...(f.fallback ? { fallback_profile_id: f.fallback } : {}),
      secret_ref: secretRefBody(f.secret),
      ...(Number.isInteger(baseNo) && baseNo >= 1 ? { base_version_no: baseNo } : {}),
    });
  }
  const txt = (id: keyof ModelForm & string, label: string, extra: { hint?: string; type?: string } = {}) => (
    <Field id={`mp-${id}`} label={label} hint={extra.hint} error={errs[id]}>
      <input id={`mp-${id}`} type={extra.type ?? "text"} className={inputCls} autoComplete="off" value={f[id] as string} onChange={(e) => set(id, e.target.value as never)} aria-invalid={errs[id] ? true : undefined} />
    </Field>
  );
  return (
    <form onSubmit={submit} noValidate aria-label="New model profile version">
      {base ? <p className="mb-3 text-sm text-muted">Based on {text(base, "name")} version {text(base, "version_no")}. Saving creates a new immutable version. The existing version is not changed.</p> : null}
      {txt("name", "Name")}
      {txt("provider", "Provider")}
      {txt("model_id", "Model ID")}
      <fieldset className="mb-3">
        <legend className="text-sm font-medium">Provider capability flags</legend>
        {(["structured_output", "reasoning_tokens", "cached_tokens"] as const).map((k) => (
          <label key={k} className="mr-4 inline-flex items-center gap-2">
            <input type="checkbox" checked={f[k]} onChange={(e) => set(k, e.target.checked)} />
            {k}
          </label>
        ))}
      </fieldset>
      {txt("region", "Region (optional)")}
      {txt("context", "Context budget (tokens)")}
      {txt("output", "Output budget (tokens)")}
      {txt("temperature", "Temperature (optional)", { hint: "A decimal between 0 and 2, sent as text." })}
      {txt("tokenizer", "Tokenizer strategy")}
      <Field id="mp-costState" label="Cost metadata">
        <select id="mp-costState" className={inputCls} value={f.costState} onChange={(e) => set("costState", e.target.value as "KNOWN" | "UNKNOWN")}>
          <option value="UNKNOWN">UNKNOWN</option>
          <option value="KNOWN">KNOWN</option>
        </select>
      </Field>
      {f.costState === "KNOWN" ? (
        <>
          {txt("inCost", "Input cost per million tokens")}
          {txt("outCost", "Output cost per million tokens")}
          {txt("currency", "Currency (3 letters)")}
        </>
      ) : null}
      <Field id="mp-destination" label="Allowed destination class" error={errs.destination}>
        <select id="mp-destination" className={inputCls} value={f.destination} onChange={(e) => set("destination", e.target.value)} aria-invalid={errs.destination ? true : undefined}>
          <option value="">Choose</option>
          {DESTINATION_CLASSES.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>
      </Field>
      <Field id="mp-fallback" label="Fallback profile (optional)" hint="A fallback is an explicit, separately approved profile. The system never switches provider silently.">
        <select id="mp-fallback" className={inputCls} value={f.fallback} onChange={(e) => set("fallback", e.target.value)}>
          <option value="">None</option>
          {profiles.map((p) => (
            <option key={text(p, "id")} value={text(p, "id")}>
              {text(p, "name")} v{text(p, "version_no")} ({text(p, "lifecycle") ?? "UNKNOWN"})
            </option>
          ))}
        </select>
      </Field>
      <SecretRefFields id="mp-secret" label="Provider credential reference" value={f.secret} required onChange={(v) => set("secret", v)} error={errs.secret} />
      <ChangeError error={error} />
      <div className="mt-3 flex gap-2">
        <button type="submit" className={primaryCls} disabled={submitting}>
          Create new version
        </button>
        <button type="button" className={buttonCls} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function PromptForm({ base, submitting, error, onSubmit, onCancel }: { base: Rec | null; submitting: boolean; error: DisplayError | undefined; onSubmit: (body: PromptBody) => void; onCancel: () => void }) {
  const [name, setName] = useState(text(base ?? {}, "name") ?? "");
  const [tpl, setTpl] = useState(text(base ?? {}, "template_ref") ?? "");
  const [vars, setVars] = useState(JSON.stringify(rec(base).variables_schema ?? {}));
  const [errs, setErrs] = useState<Record<string, string | undefined>>({});
  function submit(e: FormEvent) {
    e.preventDefault();
    const v = parseJsonObjectField(vars);
    const next = {
      name: name.trim() ? undefined : "Name is required",
      tpl: /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(tpl.trim()) ? undefined : "Enter the template artifact ID (a UUID)",
      vars: v.error,
    };
    setErrs(next);
    if (Object.values(next).some(Boolean)) return;
    const baseNo = Number(text(base ?? {}, "version_no"));
    onSubmit({ name: name.trim(), template_ref: tpl.trim(), variables_schema: objectField(v.value), ...(Number.isInteger(baseNo) && baseNo >= 1 ? { base_version_no: baseNo } : {}) });
  }
  return (
    <form onSubmit={submit} noValidate aria-label="New prompt version">
      {base ? <p className="mb-3 text-sm text-muted">Based on {text(base, "name")} version {text(base, "version_no")}. Saving creates a new immutable version.</p> : null}
      <Field id="pv-name" label="Name" error={errs.name}>
        <input id="pv-name" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} />
      </Field>
      <Field id="pv-tpl" label="Template artifact ID" hint="Prompt text lives in an artifact. This form never takes raw prompt text." error={errs.tpl}>
        <input id="pv-tpl" className={`${inputCls} mono`} value={tpl} onChange={(e) => setTpl(e.target.value)} />
      </Field>
      <Field id="pv-vars" label="Variables schema (JSON)" error={errs.vars}>
        <textarea id="pv-vars" className={`${inputCls} mono`} rows={3} value={vars} onChange={(e) => setVars(e.target.value)} />
      </Field>
      <ChangeError error={error} />
      <div className="mt-3 flex gap-2">
        <button type="submit" className={primaryCls} disabled={submitting}>
          Create new version
        </button>
        <button type="button" className={buttonCls} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function Inspector({ kind, row, history, onNewVersion }: { kind: Kind; row: Rec; history: Rec[]; onNewVersion: () => void }) {
  const { can } = useSession();
  const versions = history.filter((h) => text(h, "name") === text(row, "name")).sort((a, b) => Number(text(b, "version_no")) - Number(text(a, "version_no")));
  const fallback = history.find((h) => text(h, "id") === text(row, "fallback_profile_id"));
  return (
    <div>
      <p className="mb-2 flex items-center gap-2">
        <Lifecycle value={text(row, "lifecycle")} />
        <TextBadge label="Immutable version" />
      </p>
      <KeyValue
        items={[
          { label: "Name", value: text(row, "name") },
          { label: "Version", value: text(row, "version_no") },
          { label: "Approved configuration fingerprint", value: text(row, "fingerprint"), mono: true },
          { label: "Availability", value: deep(row, ["availability"], ["availability_state"], ["status"]) },
          ...(kind === "model"
            ? [
                { label: "Provider", value: text(row, "provider") },
                { label: "Model ID", value: text(row, "model_id") },
                { label: "Region", value: text(row, "region") },
                { label: "Context budget (tokens)", value: text(row, "context_limit_tokens") },
                { label: "Output budget (tokens)", value: text(row, "max_output_tokens") },
                { label: "Temperature", value: text(row, "temperature") },
                { label: "Tokenizer strategy", value: text(row, "tokenizer_strategy") },
                { label: "Cost", value: costText(row.cost) },
                { label: "Destination class", value: text(row, "allowed_destination_class") },
                { label: "Compatibility test status", value: deep(row, ["compatibility_status"], ["compatibility", "status"]) },
                {
                  label: "Fallback",
                  value: text(row, "fallback_profile_id")
                    ? `${fallback ? `${text(fallback, "name")} v${text(fallback, "version_no")} (${text(fallback, "lifecycle") ?? "UNKNOWN"})` : text(row, "fallback_profile_id")}. Not switched automatically.`
                    : "None configured",
                },
                { label: "Credential reference", value: refText(row.secret_ref), mono: true },
              ]
            : [
                { label: "Template artifact", value: text(row, "template_ref"), mono: true },
              ]),
        ]}
      />
      {kind === "model" ? <JsonView value={row.capabilities ?? {}} label="Provider capability flags" /> : <JsonView value={row.variables_schema ?? {}} label="Variables schema" />}
      {kind === "model" ? <p className="mt-2 text-sm text-muted">A compatibility test cannot be started here: the contract has no endpoint for it. The status above is what the server reports.</p> : null}
      <h3 className="mt-4 font-semibold">Version history</h3>
      <ul className="text-sm">
        {versions.map((v) => (
          <li key={text(v, "id")}>
            Version {text(v, "version_no")}: {text(v, "lifecycle") ?? "UNKNOWN"}, fingerprint <span className="mono">{shortHash(text(v, "fingerprint")) ?? "UNKNOWN"}</span>
          </li>
        ))}
      </ul>
      <div className="mt-4">
        {can(WRITE[kind]) ? (
          <button type="button" className={primaryCls} onClick={onNewVersion}>
            New version from this
          </button>
        ) : (
          <p className="text-xs text-muted">Creating a version needs {WRITE[kind]}.</p>
        )}
      </div>
    </div>
  );
}

/** Prices are decimal strings from the contract and are shown as received. */
function costText(v: unknown): string {
  const c = rec(v);
  if (c.state !== "KNOWN") return "UNKNOWN";
  return `${text(c, "input_per_mtok") ?? "?"} in / ${text(c, "output_per_mtok") ?? "?"} out per Mtok ${text(c, "currency") ?? ""}`.trim();
}

function refText(v: unknown): string | undefined {
  const r = rec(v);
  return text(r, "provider") ? `${text(r, "provider")}:${text(r, "ref") ?? ""}${text(r, "version") ? `@${text(r, "version")}` : ""}` : undefined;
}

export default function AgentsPage() {
  const { can } = useSession();
  const invalidate = useInvalidate();
  const [tab, setTab] = useState<Kind>("model");
  const [selected, setSelected] = useState<Rec | null>(null);
  const [creating, setCreating] = useState<{ base: Rec | null } | null>(null);
  const [error, setError] = useState<DisplayError | undefined>();
  const [notice, setNotice] = useState<string | null>(null);
  const profiles = useListQuery(PATH.model, { enabled: can("profile:read"), limit: 100 });
  const prompts = useListQuery(PATH.prompt, { enabled: can("profile:read"), limit: 100 });
  const create = useApiMutation<unknown, Created & { key: string }>({
    mutator: (c, v, signal) => {
      const params = { header: { "Idempotency-Key": v.key } };
      return v.kind === "model" ? c.POST("/v1/model-profiles", { params, body: v.body, signal }) : c.POST("/v1/prompt-versions", { params, body: v.body, signal });
    },
  });
  const denied = !can("profile:read");
  const history = recs((tab === "model" ? profiles.q.data : prompts.q.data)?.items);
  const modelOptions = recs(profiles.q.data?.items);
  return (
    <>
      <PageHeader
        title="Agent Profiles"
        description="Model profiles and prompt versions. Every change creates a new immutable version. Only safe metadata and credential reference names are shown."
        breadcrumbs={[{ label: "RelayForge", to: "/" }, { label: "Agent Profiles" }]}
        actions={
          denied ? null : can(WRITE[tab]) ? (
            <button type="button" className={primaryCls} onClick={() => { setError(undefined); setCreating({ base: null }); }}>
              {tab === "model" ? "New model profile" : "New prompt version"}
            </button>
          ) : (
            <span className="text-xs text-muted">Creating needs {WRITE[tab]}.</span>
          )
        }
      />
      {notice ? (
        <p role="status" data-testid="agents-notice" className="mb-3 rounded-md border border-line p-2 text-sm">
          {notice}
        </p>
      ) : null}
      {denied ? (
        <ForbiddenState />
      ) : (
        <Tabs
          label="Profile types"
          value={tab}
          onValueChange={(v) => setTab(v as Kind)}
          items={[
            { id: "model", label: "Model profiles", content: <VersionTable kind="model" onSelect={setSelected} /> },
            { id: "prompt", label: "Prompt versions", content: <VersionTable kind="prompt" onSelect={setSelected} /> },
          ]}
        />
      )}
      <Drawer open={selected !== null} onOpenChange={(o) => !o && setSelected(null)} title={`${tab === "model" ? "Model profile" : "Prompt version"} ${text(selected ?? {}, "name") ?? ""}`} description="Safe metadata for this immutable version">
        {selected ? <Inspector kind={tab} row={selected} history={history} onNewVersion={() => { setError(undefined); setCreating({ base: selected }); setSelected(null); }} /> : null}
      </Drawer>
      <Drawer open={creating !== null} onOpenChange={(o) => !o && setCreating(null)} title={tab === "model" ? "New model profile version" : "New prompt version"} description="Creates a new immutable version. Credentials are referenced by name only.">
        {creating ? (
          (() => {
            const submit = (created: Created) => {
              setError(undefined);
              create.mutate(
                { ...created, key: newIdempotencyKey() },
                {
                  onSuccess: async () => {
                    setCreating(null);
                    await invalidate(PATH[tab]);
                    setNotice("New version created. It is listed with the lifecycle the server reports. Creating a version does not approve or activate it.");
                  },
                  onError: (e) => setError(e.display),
                },
              );
            };
            return tab === "model" ? (
              <ModelProfileForm base={creating.base} profiles={modelOptions} submitting={create.isPending} error={error} onSubmit={(body) => submit({ kind: "model", body })} onCancel={() => setCreating(null)} />
            ) : (
              <PromptForm base={creating.base} submitting={create.isPending} error={error} onSubmit={(body) => submit({ kind: "prompt", body })} onCancel={() => setCreating(null)} />
            );
          })()
        ) : null}
      </Drawer>
    </>
  );
}
