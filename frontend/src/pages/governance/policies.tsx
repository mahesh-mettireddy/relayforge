import type { ColumnDef } from "@tanstack/react-table";
import { useMemo, useState, type FormEvent } from "react";
import type { DisplayError } from "../../api/client";
import { useApiMutation } from "../../api/hooks";
import { objectField } from "../../api/operations";
import { DataTable } from "../../components/DataTable";
import { Drawer } from "../../components/Drawer";
import { KeyValue } from "../../components/KeyValue";
import { ForbiddenState } from "../../components/PageState";
import { useSession } from "../../session/SessionProvider";
import {
  buttonCls,
  ChangeError,
  DiffView,
  Field,
  fmtTime,
  inputCls,
  JsonView,
  ListFooter,
  looksLikeSecretConfig,
  newIdempotencyKey,
  parseJsonField,
  primaryCls,
  QueryGate,
  recs,
  redact,
  text,
  textDiff,
  TextBadge,
  useInvalidate,
  useListQuery,
  type Rec,
} from "../studio/kit";

type Kind = "policy" | "privacy";
const CFG = {
  policy: { path: "/v1/policies", read: "policy:read", write: "policy:write", noun: "policy", fields: [["rules", "Rules (JSON)"]] },
  privacy: {
    path: "/v1/privacy-policies",
    read: "privacy:read",
    write: "privacy:write",
    noun: "privacy policy",
    fields: [
      ["classification_rules", "Classification rules (JSON)"],
      ["recognizer_config", "Recognizer settings (JSON)"],
      ["destination_allowlist", "Destination allowlist (JSON)"],
    ],
  },
} as const;

const content = (kind: Kind, r: Rec): Rec => Object.fromEntries(CFG[kind].fields.map(([k]) => [k, r[k]]));

function CreateForm({ kind, versions, onDone, onCancel }: { kind: Kind; versions: Rec[]; onDone: () => void; onCancel: () => void }) {
  const cfg = CFG[kind];
  const invalidate = useInvalidate();
  const [name, setName] = useState("");
  const [base, setBase] = useState("");
  const [vals, setVals] = useState<Record<string, string>>(() => Object.fromEntries(cfg.fields.map(([k]) => [k, "{}"])));
  const [errs, setErrs] = useState<Record<string, string | undefined>>({});
  const [error, setError] = useState<DisplayError | undefined>();
  const latest = useMemo(() => Math.max(0, ...versions.filter((v) => text(v, "name") === name.trim()).map((v) => Number(text(v, "version_no")) || 0)), [versions, name]);
  const m = useApiMutation<unknown, Rec>({
    mutator: (c, body, signal) => {
      const params = { header: { "Idempotency-Key": newIdempotencyKey() } };
      return kind === "policy"
        ? c.POST("/v1/policies", { params, body: { name: body.name, rules: body.rules, base_version_no: body.base_version_no }, signal })
        : c.POST("/v1/privacy-policies", { params, body: objectField(body), signal });
    },
  });
  function submit(e: FormEvent) {
    e.preventDefault();
    const next: Record<string, string | undefined> = { name: name.trim() ? undefined : "Name is required" };
    const body: Rec = { name: name.trim(), base_version_no: base === "" ? latest : Number(base) };
    if (!Number.isInteger(body.base_version_no) || (body.base_version_no as number) < 0) next.base = "Base version is a whole number, 0 for a first version";
    for (const [k] of cfg.fields) {
      const p = parseJsonField(vals[k]!);
      next[k] = p.error ?? (looksLikeSecretConfig(p.value) ? "Must not contain secret values" : undefined);
      body[k] = p.value;
    }
    setErrs(next);
    if (Object.values(next).some(Boolean)) return;
    setError(undefined);
    m.mutate(body, {
      onSuccess: async () => {
        await invalidate(cfg.path);
        onDone();
      },
      onError: (err) => setError(err.display),
    });
  }
  return (
    <form onSubmit={submit} noValidate aria-label={`New ${cfg.noun} revision`}>
      <p className="mb-3 text-sm text-muted">Creates a new immutable revision and bumps the revocation epoch, which can make approvals and activations stale. Existing revisions are never edited.</p>
      <Field id="gv-name" label="Name" error={errs.name}>
        <input id="gv-name" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} />
      </Field>
      <Field id="gv-base" label="Base version" hint={`Latest known version for this name: ${latest}. The server rejects a stale base.`} error={errs.base}>
        <input id="gv-base" className={inputCls} inputMode="numeric" placeholder={String(latest)} value={base} onChange={(e) => setBase(e.target.value)} />
      </Field>
      {cfg.fields.map(([k, label]) => (
        <Field key={k} id={`gv-${k}`} label={label} error={errs[k]}>
          <textarea id={`gv-${k}`} className={`${inputCls} mono`} rows={4} value={vals[k]} onChange={(e) => setVals({ ...vals, [k]: e.target.value })} />
        </Field>
      ))}
      <ChangeError error={error}>
        {error?.kind === "conflict" ? (
          <button type="button" className={`${buttonCls} mt-2`} onClick={() => void invalidate(cfg.path)}>
            Reload latest versions
          </button>
        ) : null}
      </ChangeError>
      <div className="mt-3 flex gap-2">
        <button type="submit" className={primaryCls} disabled={m.isPending}>
          Create revision
        </button>
        <button type="button" className={buttonCls} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

export function PolicyPanel({ kind }: { kind: Kind }) {
  const cfg = CFG[kind];
  const { can } = useSession();
  const [selected, setSelected] = useState<Rec | null>(null);
  const [creating, setCreating] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const { q, cur } = useListQuery(cfg.path, { enabled: can(cfg.read), limit: 100 });
  const columns = useMemo<ColumnDef<Rec, unknown>[]>(
    () => [
      {
        id: "name",
        header: "Name",
        accessorFn: (r) => text(r, "name"),
        cell: ({ row }) => (
          <button type="button" className="font-medium underline" aria-label={`${text(row.original, "name") ?? text(row.original, "id") ?? "UNKNOWN"} version ${text(row.original, "version_no") ?? "UNKNOWN"}`} onClick={() => setSelected(row.original)}>
            {text(row.original, "name") ?? text(row.original, "id") ?? "UNKNOWN"}
          </button>
        ),
      },
      { id: "v", header: "Version", accessorFn: (r) => text(r, "version_no") },
      { id: "life", header: "Lifecycle", accessorFn: (r) => text(r, "lifecycle"), cell: ({ row }) => <TextBadge label={text(row.original, "lifecycle") ?? "UNKNOWN"} /> },
      { id: "diff", header: "Change summary", accessorFn: (r) => text(r, "diff_summary") },
      { id: "created", header: "Created", accessorFn: (r) => fmtTime(text(r, "created_at")) },
    ],
    [],
  );
  if (!can(cfg.read)) return <ForbiddenState />;
  return (
    <QueryGate q={q} endpoint={`GET ${cfg.path}`} title={kind === "policy" ? "Policies" : "Privacy policies"}>
      {(page) => {
        const items = recs(page.items);
        const prev = selected ? items.filter((r) => text(r, "name") === text(selected, "name") && Number(text(r, "version_no")) < Number(text(selected, "version_no"))).sort((a, b) => Number(text(b, "version_no")) - Number(text(a, "version_no")))[0] : undefined;
        return (
          <>
            {kind === "policy" ? <p className="mb-3 text-sm">Hard deny always wins over allow and approval.</p> : <p className="mb-3 text-sm text-muted">Classification and recognizer settings decide what data may leave the workspace. Privacy blocks are not overridden by approvals.</p>}
            {notice ? (
              <p role="status" data-testid="gov-notice" className="mb-3 rounded-md border border-line p-2 text-sm">
                {notice}
              </p>
            ) : null}
            <div className="mb-3">
              {can(cfg.write) ? (
                <button type="button" className={primaryCls} onClick={() => setCreating(true)}>
                  New {cfg.noun} revision
                </button>
              ) : (
                <span className="text-xs text-muted">Creating a revision needs {cfg.write}.</span>
              )}
            </div>
            <DataTable columns={columns} data={items} caption={kind === "policy" ? "Policies" : "Privacy policies"} getRowId={(r) => text(r, "id") ?? JSON.stringify(r)} emptyTitle={`No ${cfg.noun} revisions`} emptyReason="The server returned none." />
            <ListFooter cur={cur} next={page.next_cursor} />
            <Drawer open={selected !== null} onOpenChange={(o) => !o && setSelected(null)} title={`${text(selected ?? {}, "name") ?? ""} version ${text(selected ?? {}, "version_no") ?? ""}`} description="Immutable revision">
              {selected ? (
                <div>
                  <KeyValue
                    items={[
                      { label: "Author", value: text(selected, "author") ?? text(selected, "created_by"), mono: true },
                      { label: "Fingerprint", value: text(selected, "fingerprint"), mono: true },
                      { label: "Lifecycle", value: text(selected, "lifecycle") },
                      { label: "Revocation epoch", value: text(selected, "revocation_epoch") },
                      { label: "Previous version", value: text(selected, "diff_from_version_no") },
                      { label: "Summary", value: text(selected, "diff_summary") },
                    ]}
                  />
                  <h3 className="mt-4 font-semibold">Content</h3>
                  <JsonView value={content(kind, selected)} label={`${cfg.noun} content`} />
                  <h3 className="mt-4 font-semibold">Changes from {prev ? `version ${text(prev, "version_no")}` : "nothing (no earlier version loaded)"}</h3>
                  <DiffView lines={textDiff(prev ? JSON.stringify(redact(content(kind, prev)), null, 2) : "", JSON.stringify(redact(content(kind, selected)), null, 2))} label="Revision differences" />
                </div>
              ) : null}
            </Drawer>
            <Drawer open={creating} onOpenChange={setCreating} title={`New ${cfg.noun} revision`} description="Immutable. The base version is checked by the server.">
              {creating ? (
                <CreateForm
                  kind={kind}
                  versions={items}
                  onCancel={() => setCreating(false)}
                  onDone={() => {
                    setCreating(false);
                    setNotice("Revision created. The list above is the server read-back. Dependent approvals and activations may now be stale.");
                  }}
                />
              ) : null}
            </Drawer>
          </>
        );
      }}
    </QueryGate>
  );
}
