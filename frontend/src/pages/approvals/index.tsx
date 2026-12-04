import { isDefinitiveResponse } from "../../api/idempotency";
import type { ColumnDef } from "@tanstack/react-table";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { useApiMutation, useApiQuery } from "../../api/hooks";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DataTable } from "../../components/DataTable";
import { GatedL2, L2_GATED_TEXT, useL2Gated } from "../../components/GatedL2";
import { Drawer } from "../../components/Drawer";
import { KeyValue } from "../../components/KeyValue";
import { PageHeader } from "../../components/PageHeader";
import { ForbiddenState } from "../../components/PageState";
import { Tabs } from "../../components/Tabs";
import { useSession } from "../../session/SessionProvider";
import {
  buttonCls,
  ChangeError,
  DisabledReason,
  Field,
  fmtTime,
  inputCls,
  JsonView,
  ListFooter,
  newIdempotencyKey,
  QueryGate,
  quoted,
  useCursor,
  useInvalidate,
} from "../studio/kit";
import type { components } from "../../api/generated/schema";
import type { DisplayError } from "../../api/client";

type ApprovalView = components["schemas"]["ApprovalView"];
type PageApproval = components["schemas"]["Page_ApprovalView"];

const HISTORY_STATUSES = ["", "APPROVED", "REJECTED", "EXPIRED", "REVOKED", "CONSUMED"] as const;

/** Status as text with a distinct shape per state, never colour alone. */
export function ApprovalStatusText({ status }: { status: string }) {
  const cls: Record<string, string> = {
    PENDING: "border-double border-4 border-waiting text-waiting",
    APPROVED: "border-success text-success",
    REJECTED: "border-danger text-danger",
    EXPIRED: "border-neutral text-neutral line-through",
    REVOKED: "border-dashed border-neutral text-neutral",
    CONSUMED: "border-dotted border-2 border-neutral text-neutral",
  };
  return (
    <span data-status={status} className={`inline-flex min-h-6 items-center rounded-md border px-2 text-xs font-medium ${cls[status] ?? "border-neutral text-neutral"}`}>
      {status || "UNKNOWN"}
    </span>
  );
}

function ApprovalList({ status, exclude }: { status: string; exclude?: string }) {
  const navigate = useNavigate();
  const cur = useCursor();
  const q = useApiQuery<PageApproval>({
    key: ["GET", "/v1/approvals", { status, cursor: cur.cursor }],
    fetcher: (c, signal) =>
      c.GET("/v1/approvals", { params: { query: { limit: 25, ...(status ? { status } : {}), ...(cur.cursor ? { cursor: cur.cursor } : {}) } }, signal }),
  });
  const columns = useMemo<ColumnDef<ApprovalView, unknown>[]>(
    () => [
      {
        id: "operation",
        header: "Operation",
        accessorFn: (r) => r.review.operation,
        cell: ({ row }) => (
          <Link className="font-medium underline" to={`/approvals/${row.original.id}`}>
            {row.original.review.operation}
            <span className="sr-only"> review {row.original.id}</span>
          </Link>
        ),
      },
      { id: "destination", header: "Destination", accessorFn: (r) => r.review.destination },
      { id: "risk", header: "Risk", accessorFn: (r) => r.review.risk_class },
      { id: "status", header: "Status", accessorFn: (r) => r.effective_status, cell: ({ row }) => <ApprovalStatusText status={row.original.effective_status} /> },
      { id: "expires", header: "Expires", accessorFn: (r) => r.expires_at, cell: ({ row }) => fmtTime(row.original.expires_at) },
      { id: "maker", header: "Requested by", accessorFn: (r) => r.maker.display_name ?? r.maker.id },
    ],
    [],
  );
  return (
    <QueryGate q={q} endpoint="GET /v1/approvals" title="Approvals">
      {(page) => {
        const items = (page.items as ApprovalView[]).filter((a) => !exclude || a.effective_status !== exclude);
        return (
          <>
            <DataTable
              columns={columns}
              data={items}
              caption="Approvals"
              getRowId={(r) => r.id}
              onRowActivate={(r) => void navigate(`/approvals/${r.id}`)}
              emptyTitle={status === "PENDING" ? "No pending approvals" : "No approvals in this view"}
              emptyReason="The server returned no approvals for this filter."
            />
            <ListFooter cur={cur} next={page.next_cursor} />
          </>
        );
      }}
    </QueryGate>
  );
}

function History() {
  const [status, setStatus] = useState<string>("");
  return (
    <div>
      <Field id="approval-history-status" label="Status">
        <select id="approval-history-status" className={`${inputCls} max-w-xs`} value={status} onChange={(e) => setStatus(e.target.value)}>
          {HISTORY_STATUSES.map((s) => (
            <option key={s} value={s}>
              {s || "All decided"}
            </option>
          ))}
        </select>
      </Field>
      <ApprovalList key={status} status={status} exclude="PENDING" />
    </div>
  );
}

const WATCHED: [string, (a: ApprovalView) => string][] = [
  ["Status", (a) => a.effective_status],
  ["Revision", (a) => String(a.revision)],
  ["Action hash", (a) => a.action_hash],
  ["Dependency revisions", (a) => a.dependency_vector_hash],
  ["Expiry", (a) => a.expires_at],
  ["Stale reason", (a) => a.stale_reason ?? ""],
];
export const changedFields = (before: ApprovalView, after: ApprovalView): string[] => WATCHED.filter(([, f]) => f(before) !== f(after)).map(([n]) => n);

type Intent = { kind: "APPROVE" | "REJECT" | "REVOKE" };

/** The review panel for one approval (UI-79, UI-100..105). Nothing is shown as decided until the server read-back says so. */
function ApprovalReview({ id }: { id: string }) {
  const { can, scope } = useSession();
  const l2Gated = useL2Gated();
  const invalidate = useInvalidate();
  const q = useApiQuery<ApprovalView>({
    key: ["GET", "/v1/approvals/{id}", { id }],
    enabled: can("approval:read"),
    fetcher: (c, signal) => c.GET("/v1/approvals/{id}", { params: { path: { id } }, signal }),
  });
  const [reason, setReason] = useState("");
  const [intent, setIntent] = useState<Intent | null>(null);
  const [conflict, setConflict] = useState<{ changes: string[]; code?: string } | null>(null);
  const [acknowledged, setAcknowledged] = useState(true);
  const [error, setError] = useState<DisplayError | undefined>();
  const [outcome, setOutcome] = useState<string | null>(null);
  const snapshot = useRef<ApprovalView | null>(null);
  const key = useRef(newIdempotencyKey());
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    if (q.data && !snapshot.current) snapshot.current = q.data;
  }, [q.data]);
  useEffect(() => {
    heading.current?.focus();
  }, [q.data?.id]);

  const decide = useApiMutation<ApprovalView, { decision: "APPROVE" | "REJECT"; hash: string; revision: number; reason: string; key: string }>({
    mutator: (c, v, signal) =>
      c.POST("/v1/approvals/{id}/decision", {
        params: { path: { id }, header: { "Idempotency-Key": v.key, "If-Match": quoted(v.revision) } },
        body: { decision: v.decision, action_hash: v.hash, reason: v.reason },
        signal,
      }),
  });
  const revoke = useApiMutation<ApprovalView, { revision: number; reason: string; key: string }>({
    mutator: (c, v, signal) =>
      c.POST("/v1/approvals/{id}/revoke", {
        params: { path: { id }, header: { "Idempotency-Key": v.key, "If-Match": quoted(v.revision) } },
        body: { reason: v.reason },
        signal,
      }),
  });

  const approval = q.data;
  const busy = decide.isPending || revoke.isPending;

  async function submit() {
    if (!approval || !intent) return;
    setError(undefined);
    setOutcome(null);
    const before = snapshot.current ?? approval;
    const trimmed = reason.trim();
    try {
      if (intent.kind === "REVOKE") await revoke.mutateAsync({ revision: approval.revision, reason: trimmed, key: key.current });
      else await decide.mutateAsync({ decision: intent.kind, hash: approval.action_hash, revision: approval.revision, reason: trimmed, key: key.current });
      // Read back the committed state before saying anything about the outcome.
      await invalidate("/v1/approvals", "/v1/approvals/{id}");
      const fresh = (await q.refetch()).data;
      snapshot.current = fresh ?? snapshot.current;
      setIntent(null);
      setReason("");
      key.current = newIdempotencyKey();
      if (fresh) {
        const verb = intent.kind === "REVOKE" ? "revoke" : intent.kind === "APPROVE" ? "approval" : "rejection";
        setOutcome(
          `Read back from the server: status is ${fresh.effective_status} (revision ${fresh.revision}). The ${verb} does not dispatch the action. Run progress is asynchronous and is shown in Runs.`,
        );
      }
    } catch (e) {
      const display = (e as { display?: DisplayError }).display;
      setError(display);
      setIntent(null);
      // Keep the key when the outcome is unknown (network error, timeout, 5xx) so a retry replays the same decision.
      if (display?.status != null && isDefinitiveResponse(display.status)) key.current = newIdempotencyKey();
      if (display?.kind === "conflict") {
        const fresh = (await q.refetch()).data;
        const changes = fresh ? changedFields(before, fresh) : [];
        snapshot.current = fresh ?? snapshot.current;
        setConflict({ changes, ...(display.code ? { code: display.code } : {}) });
        setAcknowledged(false);
      }
    }
  }

  const header = (
    <h3 ref={heading} tabIndex={-1} className="text-lg font-semibold">
      Approval review
    </h3>
  );

  return (
    <QueryGate q={q} endpoint={`GET /v1/approvals/${id}`} title="Approval">
      {(a) => {
        const status = a.effective_status;
        const stale = a.stale_reason !== null || a.status !== a.effective_status;
        const isMaker = scope?.principalId === a.maker.id;
        const material = a.review.material_arguments;
        const safe = material !== null && typeof material === "object";
        const pending = status === "PENDING" && !stale;
        let decisionBlock: string | null = null;
        if (l2Gated) decisionBlock = `Gated: ${L2_GATED_TEXT}.`;
        else if (status !== "PENDING") decisionBlock = `This approval is ${status}. No decision can be made.`;
        else if (stale) decisionBlock = `This approval is stale${a.stale_reason ? ` (${a.stale_reason})` : ""}. It must be requested again.`;
        else if (isMaker) decisionBlock = "You requested this action. A different reviewer must decide it (maker/checker). The server enforces this rule.";
        else if (!can("approval:decide")) decisionBlock = "Your role does not include approval:decide.";
        else if (!safe) decisionBlock = "The material fields cannot be shown safely, so approval is not offered.";
        const canRevoke = (status === "PENDING" || status === "APPROVED") && can("approval:revoke");
        const needsReason = reason.trim().length === 0 || reason.length > 2000;
        const controlsLocked = !acknowledged || busy;
        return (
          <div>
            {header}
            {outcome ? (
              <p role="status" data-testid="approval-outcome" className="mt-2 rounded-md border border-line p-2 text-sm">
                {outcome}
              </p>
            ) : null}
            {conflict ? (
              <div role="alert" data-testid="approval-conflict" className="mt-2 rounded-md border border-waiting p-3 text-sm">
                <p className="font-semibold">This approval changed while you were reviewing it</p>
                <p>The panel now shows the current version. Your confirmation was cleared and your reason text was kept.</p>
                <p>{conflict.changes.length > 0 ? `Changed: ${conflict.changes.join(", ")}.` : "The server did not report a visible change. Review again before deciding."}</p>
                <label className="mt-2 flex items-center gap-2">
                  <input type="checkbox" checked={acknowledged} onChange={(e) => setAcknowledged(e.target.checked)} />I have reviewed the current version
                </label>
              </div>
            ) : null}
            <p className="mt-2 flex items-center gap-2">
              <ApprovalStatusText status={status} />
              {stale ? <span className="text-sm text-muted">Stale: {a.stale_reason ?? "state changed"}</span> : null}
            </p>
            <h4 className="mt-4 font-semibold">Exact action</h4>
            <KeyValue
              items={[
                { label: "Operation", value: a.review.operation },
                { label: "Destination", value: a.review.destination },
                { label: "Risk class", value: a.review.risk_class },
                { label: "Desired outcome", value: a.review.desired_outcome },
                { label: "Justification", value: a.review.justification },
                { label: "Action hash", value: a.action_hash, mono: true },
                { label: "Hash version", value: String(a.hash_version) },
                { label: "Dependency vector hash", value: a.dependency_vector_hash, mono: true },
                { label: "Requested by", value: a.maker.display_name ?? a.maker.id },
                { label: "Expires", value: fmtTime(a.expires_at) },
                { label: "Created", value: fmtTime(a.created_at) },
                { label: "Revision", value: String(a.revision) },
                { label: "Run", value: <Link className="underline" to={`/runs/${a.run_id}`}>{a.run_id}</Link> },
                { label: "Action", value: a.action_id, mono: true },
              ]}
            />
            <h4 className="mt-4 font-semibold">Material fields</h4>
            {safe ? <JsonView value={material} label="Material action arguments" /> : <p className="text-sm text-muted">These fields cannot be shown safely.</p>}
            <h4 className="mt-4 font-semibold">Dependency revisions</h4>
            {a.bound_resources.length === 0 ? (
              <p className="text-sm text-muted">No bound resources reported.</p>
            ) : (
              <ul className="mono text-sm">
                {a.bound_resources.map((r) => (
                  <li key={`${r.entity_id}-${r.revision_no}`}>
                    {r.entity_id} at revision {r.revision_no}
                  </li>
                ))}
              </ul>
            )}
            <h4 className="mt-4 font-semibold">Evidence</h4>
            {a.review.evidence.length === 0 ? (
              <p className="text-sm text-muted">No evidence attached.</p>
            ) : (
              <ul className="text-sm">
                {a.review.evidence.map((e) => (
                  <li key={`${e.artifact_id}-${e.locator ?? ""}`} className="mono">
                    {e.artifact_id} {e.locator ? `at ${e.locator}` : ""} {e.revision !== null ? `(revision ${e.revision})` : ""}
                  </li>
                ))}
              </ul>
            )}
            <h4 className="mt-4 font-semibold">Decision history</h4>
            {a.decisions.length === 0 ? (
              <p className="text-sm text-muted">No decisions recorded.</p>
            ) : (
              <ol className="text-sm">
                {a.decisions.map((d, i) => (
                  <li key={i}>
                    {d.decision} by {d.actor === "system" ? "system" : (d.actor.display_name ?? d.actor.id)} at {fmtTime(d.at)}
                    {d.reason ? `: ${d.reason}` : ""}
                  </li>
                ))}
              </ol>
            )}

            <h4 className="mt-4 font-semibold">Decide</h4>
            <p className="text-sm text-muted">Approving records your decision only. It does not dispatch the action.</p>
            {l2Gated ? <GatedL2 feature="Approval decisions" /> : null}
            {pending && decisionBlock === null ? (
              <>
                <Field id="approval-reason" label="Reason (required)" hint="1 to 2000 characters.">
                  <textarea id="approval-reason" className={inputCls} rows={3} maxLength={2000} value={reason} onChange={(e) => setReason(e.target.value)} />
                </Field>
                <div className="flex gap-2">
                  <button type="button" className={buttonCls} disabled={needsReason || controlsLocked} onClick={() => setIntent({ kind: "APPROVE" })}>
                    Approve
                  </button>
                  <button type="button" className={buttonCls} disabled={needsReason || controlsLocked} onClick={() => setIntent({ kind: "REJECT" })}>
                    Reject
                  </button>
                </div>
              </>
            ) : (
              l2Gated ? null : <DisabledReason>{decisionBlock}</DisabledReason>
            )}
            {canRevoke ? (
              <div className="mt-3">
                {!(pending && decisionBlock === null) ? (
                  <Field id="approval-reason" label="Reason (required)" hint="1 to 2000 characters.">
                    <textarea id="approval-reason" className={inputCls} rows={3} maxLength={2000} value={reason} onChange={(e) => setReason(e.target.value)} />
                  </Field>
                ) : null}
                <button type="button" className={`${buttonCls} border-danger text-danger`} disabled={needsReason || controlsLocked} onClick={() => setIntent({ kind: "REVOKE" })}>
                  Revoke approval
                </button>
              </div>
            ) : null}
            <ChangeError error={error} />
            <ConfirmDialog
              open={intent !== null}
              onOpenChange={(o) => !o && setIntent(null)}
              title={intent?.kind === "APPROVE" ? "Approve this action?" : intent?.kind === "REJECT" ? "Reject this action?" : "Revoke this approval?"}
              description={`${a.review.operation} to ${a.review.destination}, risk ${a.review.risk_class}, action hash ${a.action_hash.slice(0, 12)}, revision ${a.revision}. The decision is sent with this exact revision and hash. It does not dispatch the action.`}
              confirmLabel={intent?.kind === "APPROVE" ? "Approve" : intent?.kind === "REJECT" ? "Reject" : "Revoke"}
              destructive={intent?.kind !== "APPROVE"}
              busy={busy}
              onConfirm={() => void submit()}
            >
              <p className="text-sm">
                Reason: <span>{reason.trim()}</span>
              </p>
            </ConfirmDialog>
          </div>
        );
      }}
    </QueryGate>
  );
}

export default function ApprovalsPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { can } = useSession();
  const denied = !can("approval:read");
  return (
    <>
      <PageHeader
        title="Approval Inbox"
        description="Review the exact action, then approve, reject or revoke with a reason. Approval does not dispatch the action."
        breadcrumbs={[{ label: "RelayForge", to: "/" }, { label: "Approval Inbox", ...(id ? { to: "/approvals" } : {}) }, ...(id ? [{ label: id }] : [])]}
      />
      {denied ? (
        <ForbiddenState />
      ) : (
        <Tabs
          label="Approval views"
          items={[
            { id: "pending", label: "Pending", content: <ApprovalList status="PENDING" /> },
            { id: "history", label: "History", content: <History /> },
          ]}
        />
      )}
      {id && !denied ? (
        <Drawer open onOpenChange={(o) => !o && void navigate("/approvals")} title="Approval review" description="Exact action, destination, risk, dependency revisions, expiry and evidence">
          <ApprovalReview key={id} id={id} />
        </Drawer>
      ) : null}
    </>
  );
}
