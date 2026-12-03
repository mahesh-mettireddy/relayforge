import type { ColumnDef } from "@tanstack/react-table";
import { useMemo, useState } from "react";
import type { DisplayError } from "../../api/client";
import type { BodyOf } from "../../api/operations";
import { useApiMutation } from "../../api/hooks";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DataTable } from "../../components/DataTable";
import { ForbiddenState } from "../../components/PageState";
import { useSession } from "../../session/SessionProvider";
import {
  buttonCls,
  ChangeError,
  deep,
  Field,
  fmtTime,
  inputCls,
  ListFooter,
  newIdempotencyKey,
  primaryCls,
  QueryGate,
  quoted,
  recs,
  text,
  TextBadge,
  useInvalidate,
  useListQuery,
  type Rec,
} from "../studio/kit";

const principalOf = (r: Rec) => deep(r, ["principal", "display_name"], ["principal_display_name"], ["principal", "id"], ["principal_id"]);

type MembershipChange = { kind: "revoke" | "role" | "add"; target?: Rec };

type MembershipBody = BodyOf<"/v1/memberships", "post">;

export function MembershipPanel() {
  const { can } = useSession();
  const invalidate = useInvalidate();
  const { q, cur } = useListQuery("/v1/memberships", { enabled: can("membership:read") });
  const [change, setChange] = useState<MembershipChange | null>(null);
  const [reason, setReason] = useState("");
  const [role, setRole] = useState("");
  const [issuer, setIssuer] = useState("");
  const [subject, setSubject] = useState("");
  const [error, setError] = useState<DisplayError | undefined>();
  const [notice, setNotice] = useState<string | null>(null);
  const writable = can("membership:write");

  const patch = useApiMutation<unknown, { id: string; ifMatch: string; body: BodyOf<"/v1/memberships/{id}", "patch"> }>({
    mutator: (c, v, signal) => c.PATCH("/v1/memberships/{id}", { params: { path: { id: v.id }, header: { "Idempotency-Key": newIdempotencyKey(), "If-Match": v.ifMatch } }, body: v.body, signal }),
  });
  const add = useApiMutation<unknown, MembershipBody>({
    mutator: (c, body, signal) => c.POST("/v1/memberships", { params: { header: { "Idempotency-Key": newIdempotencyKey() } }, body, signal }),
  });

  const columns = useMemo<ColumnDef<Rec, unknown>[]>(
    () => [
      { id: "principal", header: "Principal", accessorFn: (r) => principalOf(r) },
      { id: "role", header: "Role", accessorFn: (r) => text(r, "role_key") },
      { id: "status", header: "Status", accessorFn: (r) => text(r, "status"), cell: ({ row }) => <TextBadge label={text(row.original, "status") ?? "UNKNOWN"} tone={text(row.original, "status") === "REVOKED" ? "bad" : "neutral"} /> },
      { id: "created", header: "Since", accessorFn: (r) => fmtTime(text(r, "created_at")) },
      {
        id: "actions",
        header: "Actions",
        enableSorting: false,
        cell: ({ row }) =>
          writable && text(row.original, "status") !== "REVOKED" ? (
            <span className="flex gap-2">
              <button type="button" className={buttonCls} aria-label={`Change role of ${principalOf(row.original) ?? "UNKNOWN"}`} onClick={() => { setError(undefined); setReason(""); setRole(text(row.original, "role_key") ?? ""); setChange({ kind: "role", target: row.original }); }}>
                Change role
              </button>
              <button type="button" className={`${buttonCls} border-danger text-danger`} aria-label={`Revoke membership of ${principalOf(row.original) ?? "UNKNOWN"}`} onClick={() => { setError(undefined); setReason(""); setChange({ kind: "revoke", target: row.original }); }}>
                Revoke
              </button>
            </span>
          ) : null,
      },
    ],
    [writable],
  );
  if (!can("membership:read")) return <ForbiddenState />;

  function run() {
    if (!change) return;
    setError(undefined);
    const done = async (msg: string) => {
      setChange(null);
      await invalidate("/v1/memberships");
      setNotice(msg);
    };
    const fail = (e: { display: DisplayError }) => {
      setError(e.display);
      setChange(null);
      if (e.display.kind === "conflict") void invalidate("/v1/memberships");
    };
    if (change.kind === "add") {
      add.mutate({ principal_ref: { issuer: issuer.trim(), subject: subject.trim() }, role_key: role.trim() }, { onSuccess: () => done("Membership created. The revocation epoch was bumped by the server."), onError: fail });
      return;
    }
    const t = change.target!;
    const ifMatch = quoted(text(t, "revision") ?? "");
    const body = change.kind === "revoke" ? { status: "REVOKED" as const, reason: reason.trim() } : { role_key: role.trim(), reason: reason.trim() };
    patch.mutate({ id: text(t, "id") ?? "", ifMatch, body }, { onSuccess: () => done("Change committed. The table shows the server read-back."), onError: fail });
  }

  const target = change?.target ? principalOf(change.target) : undefined;
  return (
    <QueryGate q={q} endpoint="GET /v1/memberships" title="Memberships">
      {(page) => (
        <>
          {notice ? (
            <p role="status" data-testid="gov-notice" className="mb-3 rounded-md border border-line p-2 text-sm">
              {notice}
            </p>
          ) : null}
          <div className="mb-3 flex flex-wrap items-center gap-2">
            {writable ? (
              <button type="button" className={primaryCls} onClick={() => { setError(undefined); setRole(""); setIssuer(""); setSubject(""); setReason(""); setChange({ kind: "add" }); }}>
                Add membership
              </button>
            ) : (
              <span className="text-xs text-muted">Changing memberships needs membership:write.</span>
            )}
          </div>
          <DataTable columns={columns} data={recs(page.items)} caption="Memberships" getRowId={(r) => text(r, "id") ?? JSON.stringify(r)} emptyTitle="No memberships" emptyReason="The server returned none." />
          <ListFooter cur={cur} next={page.next_cursor} />
          <ChangeError error={error} />
          <ConfirmDialog
            open={change !== null}
            onOpenChange={(o) => !o && setChange(null)}
            title={change?.kind === "revoke" ? `Revoke membership of ${target ?? ""}?` : change?.kind === "role" ? `Change role of ${target ?? ""}?` : "Add membership?"}
            description={
              change?.kind === "revoke"
                ? "The principal loses this membership and its grants are enforced against the new state before each sensitive read or dispatch."
                : change?.kind === "role"
                  ? "The role changes for this workspace. The change bumps the revocation epoch and can make activations stale."
                  : "Adds a principal to this workspace with the role below. This is a privileged change."
            }
            confirmLabel={change?.kind === "revoke" ? "Revoke membership" : change?.kind === "role" ? "Change role" : "Add membership"}
            destructive={change?.kind === "revoke"}
            busy={patch.isPending || add.isPending}
            onConfirm={run}
          >
            {change?.kind === "add" ? (
              <>
                <Field id="mb-issuer" label="Issuer">
                  <input id="mb-issuer" className={inputCls} value={issuer} onChange={(e) => setIssuer(e.target.value)} />
                </Field>
                <Field id="mb-subject" label="Subject">
                  <input id="mb-subject" className={inputCls} value={subject} onChange={(e) => setSubject(e.target.value)} />
                </Field>
                <Field id="mb-role" label="Role key">
                  <input id="mb-role" className={inputCls} value={role} onChange={(e) => setRole(e.target.value)} />
                </Field>
              </>
            ) : (
              <>
                {change?.kind === "role" ? (
                  <Field id="mb-role" label="New role key">
                    <input id="mb-role" className={inputCls} value={role} onChange={(e) => setRole(e.target.value)} />
                  </Field>
                ) : null}
                <Field id="mb-reason" label="Reason (required)">
                  <textarea id="mb-reason" className={inputCls} rows={2} maxLength={2000} value={reason} onChange={(e) => setReason(e.target.value)} />
                </Field>
              </>
            )}
          </ConfirmDialog>
        </>
      )}
    </QueryGate>
  );
}

export function GrantPanel() {
  const { can } = useSession();
  const invalidate = useInvalidate();
  const { q, cur } = useListQuery("/v1/grants", { enabled: can("grant:read") });
  const [open, setOpen] = useState(false);
  const [f, setF] = useState({ principal_id: "", permission: "", resource_type: "", resource_id: "", expires_at: "" });
  const [error, setError] = useState<DisplayError | undefined>();
  const [notice, setNotice] = useState<string | null>(null);
  const add = useApiMutation<unknown, BodyOf<"/v1/grants", "post">>({
    mutator: (c, body, signal) => c.POST("/v1/grants", { params: { header: { "Idempotency-Key": newIdempotencyKey() } }, body, signal }),
  });
  if (!can("grant:read")) return <ForbiddenState />;
  const valid = f.principal_id.trim() && f.permission.trim() && f.resource_type.trim();
  return (
    <QueryGate q={q} endpoint="GET /v1/grants" title="Grants">
      {(page) => (
        <>
          {notice ? (
            <p role="status" data-testid="gov-notice" className="mb-3 rounded-md border border-line p-2 text-sm">
              {notice}
            </p>
          ) : null}
          <div className="mb-3">
            {can("grant:write") ? (
              <button type="button" className={primaryCls} onClick={() => { setError(undefined); setOpen(true); }}>
                Add grant
              </button>
            ) : (
              <span className="text-xs text-muted">Adding a grant needs grant:write.</span>
            )}
          </div>
          <DataTable
            caption="Grants"
            data={recs(page.items)}
            getRowId={(r) => text(r, "id") ?? JSON.stringify(r)}
            emptyTitle="No grants"
            emptyReason="The server returned none."
            columns={[
              { id: "principal", header: "Principal", accessorFn: (r) => principalOf(r) },
              { id: "permission", header: "Permission", accessorFn: (r) => text(r, "permission") },
              { id: "resource", header: "Resource", accessorFn: (r) => [text(r, "resource_type"), text(r, "resource_id")].filter(Boolean).join(" ") },
              { id: "expires", header: "Expires", accessorFn: (r) => fmtTime(text(r, "expires_at")) },
              { id: "status", header: "Status", accessorFn: (r) => text(r, "status") },
            ]}
          />
          <ListFooter cur={cur} next={page.next_cursor} />
          <p className="mt-2 text-sm text-muted">Grants cannot be revoked here: the contract has no revoke endpoint for grants.</p>
          <ChangeError error={error} />
          <ConfirmDialog
            open={open}
            onOpenChange={setOpen}
            title="Add grant?"
            description="Grants the permission below to the principal. This is a privileged change that bumps the revocation epoch."
            confirmLabel="Add grant"
            busy={add.isPending}
            onConfirm={() => {
              if (!valid) return;
              setError(undefined);
              add.mutate(
                { principal_id: f.principal_id.trim(), permission: f.permission.trim(), resource_type: f.resource_type.trim(), ...(f.resource_id.trim() ? { resource_id: f.resource_id.trim() } : {}), ...(f.expires_at ? { expires_at: new Date(f.expires_at).toISOString() } : {}) },
                {
                  onSuccess: async () => {
                    setOpen(false);
                    await invalidate("/v1/grants");
                    setNotice("Grant created. The table shows the server read-back.");
                  },
                  onError: (e) => {
                    setOpen(false);
                    setError(e.display);
                  },
                },
              );
            }}
          >
            {(["principal_id", "permission", "resource_type", "resource_id"] as const).map((k) => (
              <Field key={k} id={`gr-${k}`} label={`${k.replace("_", " ")}${k === "resource_id" ? " (optional)" : ""}`}>
                <input id={`gr-${k}`} className={inputCls} value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} />
              </Field>
            ))}
            <Field id="gr-expires" label="Expires (optional)">
              <input id="gr-expires" type="datetime-local" className={inputCls} value={f.expires_at} onChange={(e) => setF({ ...f, expires_at: e.target.value })} />
            </Field>
          </ConfirmDialog>
        </>
      )}
    </QueryGate>
  );
}

/** What the signed-in identity can do, from GET /v1/me. Other principals' effective permissions have no endpoint. */
export function EffectivePermissions() {
  const { me } = useSession();
  return (
    <section aria-labelledby="eff-perm" className="mt-6 rounded-md border border-line p-3">
      <h3 id="eff-perm" className="font-semibold">
        Your effective permissions
      </h3>
      <p className="text-sm text-muted">Reported by the server for your session. The effective permissions of other principals are not available in this release.</p>
      <p className="mt-2 text-sm">Roles: {me?.roles.length ? me.roles.join(", ") : "none reported"}</p>
      <ul className="mono mt-1 flex flex-wrap gap-2 text-xs">
        {(me?.permissions ?? []).map((p) => (
          <li key={p} className="rounded-md border border-line px-2 py-1">
            {p}
          </li>
        ))}
      </ul>
    </section>
  );
}
