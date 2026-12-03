import { secureContextText } from "../../api/errors";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useApiMutation, useApiQuery } from "../../api/hooks";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { ErrorState, ForbiddenState, LoadingState } from "../../components/PageState";
import { UnavailableState } from "../../components/UnavailableState";
import { useSession } from "../../session/SessionProvider";
import { ifMatch, newKey, parseSettings, QUOTA_FIELDS, type SettingsView } from "./lib";

type Draft = Record<string, string>;
const toDraft = (m: Record<string, number | string | undefined>): Draft => Object.fromEntries(Object.entries(m).map(([k, v]) => [k, v === undefined ? "" : String(v)]));
/** Whole numbers within [min, max]. Quotas allow 0, retention is 1 to 3650 days. */
const parseInt0 = (min: number, max = Number.MAX_SAFE_INTEGER) => (s: string): number | undefined | "invalid" => {
  if (s.trim() === "") return undefined;
  const n = Number(s);
  return Number.isInteger(n) && n >= min && n <= max ? n : "invalid";
};
const parseQuota = parseInt0(0);
const parseRetention = parseInt0(1, 3650);
/** Budget ceilings are decimal strings. They are validated by shape and kept as text, never parsed to a float. */
const parseBudget = (s: string): string | undefined | "invalid" => {
  const t = s.trim();
  if (t === "") return undefined;
  return /^[0-9]+(\.[0-9]+)?$/.test(t) ? t : "invalid";
};

/** Drops keys the server did not report, so only configured values are sent back. */
function defined<T>(m: Record<string, T | undefined>): Record<string, T> {
  const out: Record<string, T> = {};
  for (const [k, v] of Object.entries(m)) if (v !== undefined) out[k] = v;
  return out;
}
const quotaUpdate = (m: Record<string, number>) => Object.fromEntries(QUOTA_FIELDS.flatMap((f) => (m[f.key] === undefined ? [] : [[f.key, m[f.key]]])));

function SettingsForm({ view, canWrite, onSaved }: { view: SettingsView; canWrite: boolean; onSaved: () => void }) {
  const [quotas, setQuotas] = useState<Draft>(toDraft(view.quotas));
  const [retention, setRetention] = useState<Draft>(toDraft(view.retention));
  const [budgets, setBudgets] = useState<Draft>(toDraft(view.budgets));
  const [confirm, setConfirm] = useState(false);

  const editable = canWrite && view.revision !== undefined;
  const disabledReason = !canWrite ? "Editing needs the workspace:write permission." : view.revision === undefined ? "The revision is UNKNOWN, so changes cannot be checked. Editing is disabled." : undefined;

  const diff = <T extends number | string>(draft: Draft, orig: Record<string, T | undefined>, parse: (s: string) => T | undefined | "invalid") => {
    const out: Record<string, T> = {};
    let invalid = false;
    for (const [k, s] of Object.entries(draft)) {
      const v = parse(s);
      if (v === "invalid") invalid = true;
      else if (v !== undefined && v !== orig[k]) out[k] = v;
    }
    return { out, invalid };
  };
  const q = diff(quotas, view.quotas, parseQuota);
  const r = diff(retention, view.retention, parseRetention);
  const b = diff(budgets, view.budgets, parseBudget);
  const invalid = q.invalid || r.invalid || b.invalid;
  const changed = Object.keys(q.out).length + Object.keys(r.out).length + Object.keys(b.out).length > 0;
  const shortened = Object.entries(r.out).some(([k, v]) => (view.retention[k] ?? Infinity) > v);

  const save = useApiMutation({
    mutator: (client) =>
      client.PATCH("/v1/workspace-settings", {
        params: { header: { "Idempotency-Key": newKey(), "If-Match": ifMatch(view.revision ?? "") } },
        body: {
          ...(Object.keys(q.out).length ? { quotas: quotaUpdate(q.out) } : {}),
          ...(Object.keys(r.out).length ? { retention_days: defined({ ...view.retention, ...r.out }) } : {}),
          ...(Object.keys(b.out).length ? { run_budget_ceilings: defined({ ...view.budgets, ...b.out }) } : {}),
        },
      }),
    onSuccess: () => {
      setConfirm(false);
      onSaved();
    },
  });
  const conflict = save.error?.display.kind === "conflict";

  const field = (id: string, label: string, draft: Draft, set: (d: Draft) => void, key: string, parseField: (s: string) => unknown) => (
    <div key={id}>
      <label htmlFor={id} className="block text-sm">
        {label}
      </label>
      <input
        id={id}
        inputMode={parseField === parseBudget ? "decimal" : "numeric"}
        disabled={!editable}
        value={draft[key] ?? ""}
        placeholder="NOT SET"
        aria-invalid={parseField(draft[key] ?? "") === "invalid"}
        onChange={(e) => set({ ...draft, [key]: e.target.value })}
        className="mono min-h-8 w-48 rounded-md border border-line bg-surface px-2 disabled:opacity-70"
      />
    </div>
  );

  return (
    <form
      className="space-y-6"
      onSubmit={(e) => {
        e.preventDefault();
        if (changed && !invalid) {
          save.reset();
          setConfirm(true);
        }
      }}
    >
      <p className="text-sm text-muted">
        Revision: <span className="mono">{view.revision ?? "UNKNOWN"}</span>. A blank field means not configured, which is not the same as zero.
      </p>
      {disabledReason ? <p className="text-sm text-muted">{disabledReason}</p> : null}
      <fieldset className="space-y-2">
        <legend className="font-semibold">Quotas</legend>
        {QUOTA_FIELDS.map((f) => field(`q-${f.key}`, f.label, quotas, setQuotas, f.key, parseQuota))}
      </fieldset>
      <fieldset className="space-y-2">
        <legend className="font-semibold">Retention in days, per class</legend>
        {Object.keys(retention).length === 0 ? <p className="text-muted">No retention classes were reported.</p> : null}
        {Object.keys(retention).map((k) => field(`r-${k}`, k, retention, setRetention, k, parseRetention))}
      </fieldset>
      <fieldset className="space-y-2">
        <legend className="font-semibold">Run budget ceilings, per kind</legend>
        {Object.keys(budgets).length === 0 ? <p className="text-muted">No budget ceilings were reported.</p> : null}
        {Object.keys(budgets).map((k) => field(`b-${k}`, k, budgets, setBudgets, k, parseBudget))}
      </fieldset>
      {invalid ? (
        <p role="alert" className="text-danger">
          Quotas are whole numbers of zero or more, retention is 1 to 3650 whole days, budget ceilings are decimal numbers such as 12.50.
        </p>
      ) : null}
      <button type="submit" disabled={!editable || !changed || invalid} className="min-h-8 rounded-md border border-focus px-3 font-semibold disabled:opacity-50">
        Review changes
      </button>
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title="Save workspace settings"
        description={
          shortened
            ? "A retention period is being shortened. Data older than the new period can be purged and cannot be restored."
            : "These changes apply to the whole workspace, are versioned and audited."
        }
        confirmLabel="Save settings"
        destructive={shortened}
        busy={save.isPending}
        onConfirm={() => save.mutate()}
      >
        <ul className="mono text-sm">
          {[...Object.entries(q.out), ...Object.entries(r.out), ...Object.entries(b.out)].map(([k, v]) => (
            <li key={k}>
              {k}: {v}
            </li>
          ))}
        </ul>
        {save.isError ? (
          <p role="alert" className="mt-2 text-danger">
            {secureContextText(save.error.display) ?? (conflict ? "The settings changed since you loaded them. Nothing was saved. Reload to see the current values." : "The settings were not saved.")}
            {save.error.display.requestId ? ` Request ID: ${save.error.display.requestId}` : ""}
          </p>
        ) : null}
        {conflict ? (
          <button type="button" className="mt-2 min-h-6 rounded-md border border-line px-3" onClick={() => { setConfirm(false); save.reset(); onSaved(); }}>
            Reload settings
          </button>
        ) : null}
      </ConfirmDialog>
    </form>
  );
}

export function QuotasTab() {
  const { can } = useSession();
  const qc = useQueryClient();
  const q = useApiQuery({ key: ["GET", "/v1/workspace-settings"], fetcher: (client, signal) => client.GET("/v1/workspace-settings", { signal }) });
  if (q.isPending) return <LoadingState label="Loading workspace settings" />;
  if (q.unavailable) return <UnavailableState endpoint="GET /v1/workspace-settings" error={q.displayError} onRetry={() => void q.refetch()} />;
  if (q.displayError?.kind === "forbidden") return <ForbiddenState />;
  if (q.isError) return <ErrorState requestId={q.displayError?.requestId} onRetry={() => void q.refetch()} />;
  const view = parseSettings(q.data);
  return (
    <SettingsForm
      key={view.revision ?? "unknown"}
      view={view}
      canWrite={can("workspace:write")}
      onSaved={() => void qc.invalidateQueries({ predicate: (x) => JSON.stringify(x.queryKey).includes("/v1/workspace-settings") })}
    />
  );
}
