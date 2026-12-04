import type { ColumnDef } from "@tanstack/react-table";
import { useMemo, useState } from "react";
import type { DisplayError } from "../../api/client";
import { useApiMutation } from "../../api/hooks";
import type { BodyOf } from "../../api/operations";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DataTable } from "../../components/DataTable";
import { GatedL2 } from "../../components/GatedL2";
import { Drawer } from "../../components/Drawer";
import { KeyValue } from "../../components/KeyValue";
import { ForbiddenState } from "../../components/PageState";
import { useSession } from "../../session/SessionProvider";
import {
  buttonCls,
  ChangeError,
  Field,
  fmtTime,
  inputCls,
  JsonView,
  ListFooter,
  newIdempotencyKey,
  primaryCls,
  QueryGate,
  quoted,
  recs,
  strList,
  text,
  TextBadge,
  useInvalidate,
  useListQuery,
  type Rec,
} from "../studio/kit";

const statusOf = (r: Rec) => text(r, "effective_status") ?? text(r, "status");

/** ACTIVE is the only usable state. STALE, EXPIRED and REVOKED each get their own text and shape. */
export function ActivationStatus({ r }: { r: Rec }) {
  const s = statusOf(r);
  const tone = s === "ACTIVE" ? "good" : s === "STALE" ? "warn" : s === "REVOKED" ? "bad" : "neutral";
  return <TextBadge label={s ?? "UNKNOWN"} tone={tone} />;
}

type RunMode = BodyOf<"/v1/activations", "post">["scope"]["modes"][number];
const RUN_MODES: readonly RunMode[] = ["live", "shadow", "dry_run"];

const STATUS_FILTERS = ["", "ACTIVE", "STALE", "REVOKED", "EXPIRED"];

export function ActivationPanel() {
  const { can, me } = useSession();
  const l1Shadow = me?.release_profile === "l1-shadow";
  const invalidate = useInvalidate();
  const [filter, setFilter] = useState("");
  const { q, cur } = useListQuery("/v1/activations", { enabled: can("activation:read"), extra: { status: filter } });
  const [selected, setSelected] = useState<Rec | null>(null);
  const [revoking, setRevoking] = useState<Rec | null>(null);
  const [reason, setReason] = useState("");
  const [publishing, setPublishing] = useState(false);
  const [confirmPublish, setConfirmPublish] = useState(false);
  const [error, setError] = useState<DisplayError | undefined>();
  const [notice, setNotice] = useState<string | null>(null);
  const [f, setF] = useState({ contract_revision_id: "", eval_run_id: "", expires_at: "", modes: [] as RunMode[], caps: [] as string[] });
  const [formError, setFormError] = useState<string | undefined>();
  const caps = useListQuery("/v1/capabilities", { enabled: can("capability:read") && publishing, limit: 100 });

  const revoke = useApiMutation<unknown, { id: string; ifMatch: string; reason: string }>({
    mutator: (c, v, signal) => c.POST("/v1/activations/{id}/revoke", { params: { path: { id: v.id }, header: { "Idempotency-Key": newIdempotencyKey(), "If-Match": v.ifMatch } }, body: { reason: v.reason }, signal }),
  });
  const publish = useApiMutation<unknown, BodyOf<"/v1/activations", "post">>({
    mutator: (c, body, signal) => c.POST("/v1/activations", { params: { header: { "Idempotency-Key": newIdempotencyKey() } }, body, signal }),
  });

  const columns = useMemo<ColumnDef<Rec, unknown>[]>(
    () => [
      {
        id: "id",
        header: "Activation",
        accessorFn: (r) => text(r, "id"),
        cell: ({ row }) => (
          <button type="button" className="mono font-medium underline" onClick={() => setSelected(row.original)}>
            {text(row.original, "id") ?? "UNKNOWN"}
          </button>
        ),
      },
      { id: "status", header: "Status", accessorFn: (r) => statusOf(r), cell: ({ row }) => <ActivationStatus r={row.original} /> },
      { id: "stale", header: "Stale reason", accessorFn: (r) => text(r, "stale_reason") },
      { id: "rev", header: "Contract revision", accessorFn: (r) => text(r, "contract_revision_id") },
      { id: "expires", header: "Expires", accessorFn: (r) => fmtTime(text(r, "expires_at")) },
    ],
    [],
  );
  if (!can("activation:read")) return <ForbiddenState />;

  const validPublish = f.contract_revision_id.trim() && f.eval_run_id.trim() && f.expires_at && f.caps.length > 0 && f.modes.length > 0;
  return (
    <QueryGate q={q} endpoint="GET /v1/activations" title="Activations">
      {(page) => (
        <>
          {notice ? (
            <p role="status" data-testid="gov-notice" className="mb-3 rounded-md border border-line p-2 text-sm">
              {notice}
            </p>
          ) : null}
          <div className="mb-3 flex flex-wrap items-end gap-3">
            <Field id="act-status" label="Status">
              <select id="act-status" className={`${inputCls} max-w-xs`} value={filter} onChange={(e) => { setFilter(e.target.value); cur.reset(); }}>
                {STATUS_FILTERS.map((s) => (
                  <option key={s} value={s}>
                    {s || "All"}
                  </option>
                ))}
              </select>
            </Field>
            {!l1Shadow && can("activation:publish") ? (
              <button type="button" className={`${primaryCls} mb-3`} onClick={() => { setFormError(undefined); setError(undefined); setPublishing(true); }}>
                Publish activation
              </button>
            ) : (
              l1Shadow ? <div className="mb-3"><p className="text-xs text-muted">Activation publication is unavailable in L1 Shadow.</p><GatedL2 feature="Activation publish" /></div> : <span className="mb-3 text-xs text-muted">Publishing needs activation:publish.</span>
            )}
          </div>
          <p className="mb-3 text-sm text-muted">A material change to a dependency turns an activation STALE. A stale, expired or revoked activation cannot authorize a run.</p>
          <DataTable columns={columns} data={recs(page.items)} caption="Activations" getRowId={(r) => text(r, "id") ?? JSON.stringify(r)} emptyTitle="No activations" emptyReason="The server returned none for this filter." />
          <ListFooter cur={cur} next={page.next_cursor} />
          <ChangeError error={error} />

          <Drawer open={selected !== null} onOpenChange={(o) => !o && setSelected(null)} title={`Activation ${text(selected ?? {}, "id") ?? ""}`} description="Evidence and manifest fingerprints">
            {selected ? (
              <div>
                <p className="mb-2 flex items-center gap-2">
                  <ActivationStatus r={selected} />
                  {text(selected, "stale_reason") ? <span className="text-sm">Reason: {text(selected, "stale_reason")}</span> : null}
                </p>
                <KeyValue
                  items={[
                    { label: "Contract revision", value: text(selected, "contract_revision_id"), mono: true },
                    { label: "Evaluation run (evidence)", value: text(selected, "eval_run_id"), mono: true },
                    { label: "Manifest hash", value: text(selected, "manifest_hash"), mono: true },
                    { label: "Scope hash", value: text(selected, "scope_hash"), mono: true },
                    { label: "Version vector hash", value: text(selected, "version_vector_hash"), mono: true },
                    { label: "Revocation epoch", value: text(selected, "revocation_epoch") },
                    { label: "Approver", value: text(selected, "approver_principal_id"), mono: true },
                    { label: "Expires", value: fmtTime(text(selected, "expires_at")) },
                    { label: "Revoked at", value: fmtTime(text(selected, "revoked_at")) },
                    { label: "Revoke reason", value: text(selected, "revoke_reason") },
                    { label: "Capabilities", value: strList(selected.capability_ids).join(", ") || undefined },
                  ]}
                />
                {selected.scope !== undefined ? <JsonView value={selected.scope} label="Activation scope" /> : null}
                <div className="mt-4">
                  {can("activation:revoke") ? (
                    statusOf(selected) === "REVOKED" || statusOf(selected) === "EXPIRED" ? (
                      <p className="text-sm text-muted">This activation is {statusOf(selected)}. Nothing to revoke.</p>
                    ) : (
                      <button type="button" className={`${buttonCls} border-danger text-danger`} onClick={() => { setReason(""); setRevoking(selected); }}>
                        Revoke activation
                      </button>
                    )
                  ) : (
                    <p className="text-xs text-muted">Revoking needs activation:revoke.</p>
                  )}
                </div>
              </div>
            ) : null}
          </Drawer>

          <ConfirmDialog
            open={revoking !== null}
            onOpenChange={(o) => !o && setRevoking(null)}
            title="Revoke this activation?"
            description={`Activation ${text(revoking ?? {}, "id") ?? ""} for contract revision ${text(revoking ?? {}, "contract_revision_id") ?? "UNKNOWN"}, manifest ${(text(revoking ?? {}, "manifest_hash") ?? "UNKNOWN").slice(0, 16)}. Runs that depend on it stop being authorized. The revocation epoch is bumped.`}
            confirmLabel="Revoke activation"
            destructive
            busy={revoke.isPending}
            onConfirm={() => {
              const t = revoking!;
              setError(undefined);
              revoke.mutate(
                { id: text(t, "id") ?? "", ifMatch: quoted(text(t, "revision") ?? ""), reason: reason.trim() },
                {
                  onSuccess: async () => {
                    setRevoking(null);
                    setSelected(null);
                    await invalidate("/v1/activations");
                    setNotice("Revoke committed. The table shows the server read-back of the status.");
                  },
                  onError: (e) => {
                    setRevoking(null);
                    setError(e.display);
                    if (e.display.kind === "conflict") void invalidate("/v1/activations");
                  },
                },
              );
            }}
          >
            <Field id="act-reason" label="Reason (required)">
              <textarea id="act-reason" className={inputCls} rows={2} maxLength={2000} value={reason} onChange={(e) => setReason(e.target.value)} />
            </Field>
          </ConfirmDialog>

          <Drawer open={publishing} onOpenChange={setPublishing} title="Publish activation" description="Requires complete current evidence. The server computes and returns the manifest hash.">
            <form
              aria-label="Publish activation"
              noValidate
              onSubmit={(e) => {
                e.preventDefault();
                const msg = !validPublish ? "Contract revision, evaluation run, at least one capability, at least one mode and an expiry are required" : undefined;
                setFormError(msg);
                if (!msg) setConfirmPublish(true);
              }}
            >
              <Field id="pa-rev" label="Contract revision ID">
                <input id="pa-rev" className={`${inputCls} mono`} value={f.contract_revision_id} onChange={(e) => setF({ ...f, contract_revision_id: e.target.value })} />
              </Field>
              <Field id="pa-eval" label="Evaluation run ID (evidence)">
                <input id="pa-eval" className={`${inputCls} mono`} value={f.eval_run_id} onChange={(e) => setF({ ...f, eval_run_id: e.target.value })} />
              </Field>
              <fieldset className="mb-3">
                <legend className="text-sm font-medium">Capabilities to approve</legend>
                <QueryGate q={caps.q} endpoint="GET /v1/capabilities" title="Capabilities">
                  {(p) =>
                    recs(p.items).length === 0 ? (
                      <p className="text-sm text-muted">No capabilities visible to select.</p>
                    ) : (
                      <ul>
                        {recs(p.items).map((c) => {
                          const id = text(c, "id") ?? "";
                          return (
                            <li key={id}>
                              <label className="flex items-center gap-2">
                                <input type="checkbox" checked={f.caps.includes(id)} onChange={(e) => setF({ ...f, caps: e.target.checked ? [...f.caps, id] : f.caps.filter((x) => x !== id) })} />
                                {text(c, "capability_key") ?? id} {text(c, "effect_class") === "WRITE" ? "(WRITE)" : "(READ)"}
                              </label>
                            </li>
                          );
                        })}
                      </ul>
                    )
                  }
                </QueryGate>
              </fieldset>
              <Field id="pa-exp" label="Expires">
                <input id="pa-exp" type="datetime-local" className={inputCls} value={f.expires_at} onChange={(e) => setF({ ...f, expires_at: e.target.value })} />
              </Field>
              <fieldset className="mb-3">
                <legend className="text-sm font-medium">Scope: run modes</legend>
                <ul>
                  {RUN_MODES.map((m) => (
                    <li key={m}>
                      <label className="flex items-center gap-2">
                        <input type="checkbox" checked={f.modes.includes(m)} onChange={(e) => setF({ ...f, modes: e.target.checked ? [...f.modes, m] : f.modes.filter((x) => x !== m) })} />
                        {m}
                      </label>
                    </li>
                  ))}
                </ul>
                {formError ? (
                  <p role="alert" className="text-sm text-danger">
                    {formError}
                  </p>
                ) : null}
              </fieldset>
              <ChangeError error={error} />
              <button type="submit" className={primaryCls}>
                Review and publish
              </button>
            </form>
          </Drawer>
          <ConfirmDialog
            open={confirmPublish}
            onOpenChange={setConfirmPublish}
            title="Publish this activation?"
            description={`Contract revision ${f.contract_revision_id}, evaluation run ${f.eval_run_id}, ${f.caps.length} capabilities, modes ${f.modes.join(", ")}, expires ${f.expires_at}. The server rejects it if evidence is incomplete or stale.`}
            confirmLabel="Publish activation"
            busy={publish.isPending}
            onConfirm={() => {
              setError(undefined);
              publish.mutate(
                { contract_revision_id: f.contract_revision_id.trim(), eval_run_id: f.eval_run_id.trim(), capability_ids: f.caps, expires_at: new Date(f.expires_at).toISOString(), scope: { modes: f.modes } },
                {
                  onSuccess: async () => {
                    setConfirmPublish(false);
                    setPublishing(false);
                    await invalidate("/v1/activations");
                    setNotice("Activation published. The status shown in the table is the server read-back.");
                  },
                  onError: (e) => {
                    setConfirmPublish(false);
                    setError(e.display);
                  },
                },
              );
            }}
          />
        </>
      )}
    </QueryGate>
  );
}
