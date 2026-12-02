import { secureContextText } from "../../api/errors";
import { useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";
import { useApiMutation, useApiQuery } from "../../api/hooks";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DataTable } from "../../components/DataTable";
import { ErrorState, ForbiddenState, LoadingState } from "../../components/PageState";
import { Pagination } from "../../components/Pagination";
import { UnavailableState } from "../../components/UnavailableState";
import { useSession } from "../../session/SessionProvider";
import { ifMatch, newKey, parseMembers, type Member } from "./lib";

type Status = "ACTIVE" | "REVOKED" | "";

export function MembersTab() {
  const { can } = useSession();
  const qc = useQueryClient();
  const canWrite = can("membership:write");
  const [status, setStatus] = useState<Status>("ACTIVE");
  const [cursors, setCursors] = useState<(string | undefined)[]>([undefined]);
  const cursor = cursors[cursors.length - 1];
  const [target, setTarget] = useState<Member | undefined>();
  const [reason, setReason] = useState("");
  const [issuer, setIssuer] = useState("");
  const [subject, setSubject] = useState("");
  const [roleKey, setRoleKey] = useState("");
  const [notice, setNotice] = useState<string | undefined>();

  const list = useApiQuery({
    key: ["GET", "/v1/memberships", { status, cursor }],
    fetcher: (client, signal) =>
      client.GET("/v1/memberships", { params: { query: { limit: 25, ...(status ? { status } : {}), ...(cursor ? { cursor } : {}) } }, signal }),
  });

  const refresh = () => void qc.invalidateQueries({ predicate: (q) => JSON.stringify(q.queryKey).includes("/v1/memberships") });

  const revoke = useApiMutation({
    mutator: (client, v: { id: string; revision: string; reason: string }) =>
      client.PATCH("/v1/memberships/{id}", {
        params: { path: { id: v.id }, header: { "Idempotency-Key": newKey(), "If-Match": ifMatch(v.revision) } },
        body: { status: "REVOKED", reason: v.reason },
      }),
    onSuccess: () => {
      setTarget(undefined);
      setReason("");
      setNotice("Member revoked.");
      refresh();
    },
  });
  const add = useApiMutation({
    mutator: (client, v: { issuer: string; subject: string; role: string }) =>
      client.POST("/v1/memberships", {
        params: { header: { "Idempotency-Key": newKey() } },
        body: { // The generated type leaves principal_ref's members unnamed; the contract is { issuer, subject } (API-111).
        principal_ref: { issuer: v.issuer, subject: v.subject } as unknown as Record<string, undefined>, role_key: v.role },
      }),
    onSuccess: () => {
      setIssuer("");
      setSubject("");
      setRoleKey("");
      setNotice("Member added.");
      refresh();
    },
  });

  if (list.isPending) return <LoadingState label="Loading members" />;
  if (list.unavailable) return <UnavailableState endpoint="GET /v1/memberships" error={list.displayError} onRetry={() => void list.refetch()} />;
  if (list.displayError?.kind === "forbidden") return <ForbiddenState />;
  if (list.isError) return <ErrorState requestId={list.displayError?.requestId} onRetry={() => void list.refetch()} />;

  const page = list.data as { items?: unknown[]; next_cursor?: string | null };
  const members = parseMembers(page.items ?? []);
  const columns: ColumnDef<Member, unknown>[] = [
    { id: "principal", header: "Principal", accessorFn: (m) => m.principal ?? "UNKNOWN" },
    { id: "role", header: "Role", accessorFn: (m) => m.role ?? "UNKNOWN" },
    { id: "status", header: "Status", accessorFn: (m) => m.status },
    {
      id: "actions",
      header: "Actions",
      enableSorting: false,
      cell: ({ row }) => {
        const m = row.original;
        if (m.status !== "ACTIVE") return null;
        const reasonText = !canWrite ? "Needs the membership:write permission" : m.revision === undefined ? "Revision is UNKNOWN, so the change cannot be checked" : undefined;
        return (
          <button
            type="button"
            disabled={reasonText !== undefined}
            title={reasonText}
            aria-label={`Revoke ${m.principal ?? m.id}${reasonText ? `. Disabled: ${reasonText}` : ""}`}
            onClick={() => {
              revoke.reset();
              setTarget(m);
            }}
            className="min-h-6 rounded-md border border-danger px-2 text-danger disabled:opacity-50"
          >
            Revoke
          </button>
        );
      },
    },
  ];
  const conflict = revoke.error?.display.kind === "conflict";

  return (
    <div className="space-y-4">
      {notice ? (
        <p role="status" className="text-sm">
          {notice}
        </p>
      ) : null}
      <div>
        <label htmlFor="member-status" className="mr-2 text-sm font-medium">
          Status
        </label>
        <select
          id="member-status"
          value={status}
          onChange={(e) => {
            setStatus(e.target.value as Status);
            setCursors([undefined]);
          }}
          className="min-h-8 rounded-md border border-line bg-surface px-2"
        >
          <option value="ACTIVE">Active</option>
          <option value="REVOKED">Revoked</option>
          <option value="">All</option>
        </select>
      </div>
      <DataTable
        columns={columns}
        data={members}
        caption="Workspace members"
        getRowId={(m) => m.id}
        emptyTitle="No members"
        emptyReason="The API returned no members for this filter."
      />
      <Pagination
        hasPrevious={cursors.length > 1}
        hasNext={Boolean(page.next_cursor)}
        onPrevious={() => setCursors((c) => c.slice(0, -1))}
        onNext={() => page.next_cursor && setCursors((c) => [...c, page.next_cursor as string])}
      />

      {canWrite ? (
        <form
          aria-labelledby="add-member-h"
          className="max-w-md space-y-2 rounded-md border border-line p-4"
          onSubmit={(e) => {
            e.preventDefault();
            add.mutate({ issuer: issuer.trim(), subject: subject.trim(), role: roleKey.trim() });
          }}
        >
          <h2 id="add-member-h" className="font-semibold">
            Add member
          </h2>
          {[
            ["Issuer", issuer, setIssuer],
            ["Subject", subject, setSubject],
            ["Role key", roleKey, setRoleKey],
          ].map(([label, value, set]) => (
            <div key={label as string}>
              <label className="block text-sm" htmlFor={`add-${label}`}>
                {label as string}
              </label>
              <input
                id={`add-${label}`}
                required
                value={value as string}
                onChange={(e) => (set as (v: string) => void)(e.target.value)}
                className="min-h-8 w-full rounded-md border border-line bg-surface px-2"
              />
            </div>
          ))}
          {add.isError ? (
            <p role="alert" className="text-danger">
              {secureContextText(add.error.display) ?? (add.error.display.kind === "conflict" ? "This member already has that role." : "The member was not added.")}
              {add.error.display.requestId ? ` Request ID: ${add.error.display.requestId}` : ""}
            </p>
          ) : null}
          <button type="submit" disabled={add.isPending} className="min-h-8 rounded-md border border-focus px-3 font-semibold disabled:opacity-50">
            Add member
          </button>
        </form>
      ) : (
        <p className="text-sm text-muted">Adding members needs the membership:write permission.</p>
      )}

      <ConfirmDialog
        open={target !== undefined}
        onOpenChange={(o) => {
          if (!o) setTarget(undefined);
        }}
        title="Revoke member"
        description={`Revoking ${target?.principal ?? "this member"} ends their access to this workspace. Sessions and grants are rechecked on the next sensitive request. This is audited.`}
        confirmLabel="Revoke member"
        destructive
        busy={revoke.isPending || reason.trim() === ""}
        onConfirm={() => target?.revision && revoke.mutate({ id: target.id, revision: target.revision, reason: reason.trim() })}
      >
        <label htmlFor="revoke-reason" className="block text-sm font-medium">
          Reason (required)
        </label>
        <input
          id="revoke-reason"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          className="mt-1 min-h-8 w-full rounded-md border border-line bg-surface px-2"
        />
        {revoke.isError ? (
          <p role="alert" className="mt-2 text-danger">
            {secureContextText(revoke.error.display) ?? (conflict ? "This member changed since the list was loaded. Reload the list and try again." : "The member was not revoked.")}
            {revoke.error.display.requestId ? ` Request ID: ${revoke.error.display.requestId}` : ""}
          </p>
        ) : null}
        {conflict ? (
          <button
            type="button"
            className="mt-2 min-h-6 rounded-md border border-line px-3"
            onClick={() => {
              setTarget(undefined);
              revoke.reset();
              refresh();
            }}
          >
            Reload list
          </button>
        ) : null}
      </ConfirmDialog>
    </div>
  );
}
