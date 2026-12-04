import { secureContextText } from "../../api/errors";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useApiMutation, useApiQuery } from "../../api/hooks";
import { scopedKey } from "../../api/queryKeys";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Drawer } from "../../components/Drawer";
import { GatedL2, useL2Gated } from "../../components/GatedL2";
import { KeyValue } from "../../components/KeyValue";
import { useSession } from "../../session/SessionProvider";
import { scalar } from "../context/contextModel";
import { newIdempotencyKey, QueryBoundary, Time, toRecord } from "../runs/runModel";

const isPending = (s: unknown) => typeof s === "string" && s.toUpperCase().includes("PENDING");

/**
 * Review drawer for one approval (UI-79). It shows the server's reviewable fields. Decision controls appear only for an
 * authorized reviewer who is not the requester (UI-78). Approved is shown only from the status read back from the server (UI-102).
 */
export function ApprovalDrawer({ runId, actionId, open, onOpenChange }: { runId: string; actionId: string; open: boolean; onOpenChange: (o: boolean) => void }) {
  const { can, me, scope } = useSession();
  const qc = useQueryClient();
  const list = useApiQuery({
    key: ["GET", "/v1/approvals", { run_id: runId }],
    enabled: open,
    fetcher: (client, signal) => client.GET("/v1/approvals", { params: { query: { run_id: runId, limit: 50 } }, signal }),
  });
  const found = list.data?.items.filter((a) => a.action_id === actionId);
  const approvalId = (found?.find((a) => isPending(a.effective_status)) ?? found?.[0])?.id;
  const detail = useApiQuery({
    key: ["GET", "/v1/approvals/{id}", { id: approvalId }],
    enabled: open && approvalId !== undefined,
    fetcher: (client, signal) => client.GET("/v1/approvals/{id}", { params: { path: { id: approvalId ?? "" } }, signal }),
  });
  const [confirm, setConfirm] = useState<"APPROVE" | "REJECT" | null>(null);
  const [reason, setReason] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const l2Gated = useL2Gated();
  const decide = useApiMutation({
    mutator: (client, v: { decision: "APPROVE" | "REJECT"; revision: number; hash: string }) =>
      client.POST("/v1/approvals/{id}/decision", {
        params: { path: { id: approvalId ?? "" }, header: { "Idempotency-Key": newIdempotencyKey(), "If-Match": `"${v.revision}"` } },
        body: { decision: v.decision, action_hash: v.hash, reason: reason.trim() },
      }),
    onSuccess: () => {
      setConfirm(null);
      setReason("");
      setSubmitted(true);
      if (scope) void qc.invalidateQueries({ queryKey: scopedKey(scope, "GET", "/v1/approvals") });
    },
    onError: (e) => {
      if (e.display.kind === "conflict") {
        // UI-39: refetch and drop the confirmation. The reason text is kept, a fresh review is required.
        setConfirm(null);
        void detail.refetch();
      }
    },
  });

  return (
    <Drawer open={open} onOpenChange={onOpenChange} title="Approval review" description="The exact action as the reviewer must see it.">
      {approvalId === undefined ? (
        <QueryBoundary query={list} endpoint="GET /v1/approvals" label="Approval">
          {() => <p role="status">No approval request was found for this action.</p>}
        </QueryBoundary>
      ) : (
        <QueryBoundary query={detail} endpoint="GET /v1/approvals/{id}" label="Approval">
          {(ap) => {

            const review = ap.review;
            const maker = toRecord(ap.maker);
            const makerId = scalar(maker?.id);
            const status = ap.effective_status;
            const pending = isPending(status);
            const isRequester = makerId !== undefined && makerId === me?.principal.id;
            const allowed = !l2Gated && can("approval:decide") && !isRequester && pending;
            const why = l2Gated ? undefined : !pending ? `This approval is ${status}. No decision can be made.` : isRequester ? "You requested this action. A different reviewer must decide (maker/checker)." : !can("approval:decide") ? "You need the approval:decide permission." : undefined;
            const args = Object.entries(review.material_arguments ?? {}).flatMap(([k, v]) => {
              const s = scalar(v);
              return s === undefined ? [{ label: k, value: "Not shown (structured value)" }] : [{ label: k, value: s }];
            });
            return (
              <div>
                <KeyValue
                  items={[
                    { label: "Status", value: `${status}${ap.stale_reason ? ` (stale: ${ap.stale_reason})` : ""}` },
                    { label: "Operation", value: review.operation },
                    { label: "Destination", value: review.destination },
                    { label: "Risk", value: review.risk_class },
                    { label: "Desired outcome", value: review.desired_outcome },
                    { label: "Justification", value: review.justification },
                    { label: "Requested by", value: scalar(maker?.display_name) ?? makerId },
                    { label: "Expires", value: <Time value={ap.expires_at} /> },
                    { label: "Action hash", value: ap.action_hash, mono: true },
                    { label: "Resource versions", value: ap.bound_resources.length === 0 ? "None" : ap.bound_resources.map((r) => `${r.entity_id} r${r.revision_no}`).join(", "), mono: true },
                    { label: "Evidence", value: review.evidence.length === 0 ? "None" : review.evidence.map((e) => e.artifact_id).join(", "), mono: true },
                  ]}
                />
                <h3 className="mt-4 text-sm font-semibold">Reviewable fields (redacted by the server)</h3>
                {args.length === 0 ? <p className="text-sm text-muted">No material fields.</p> : <KeyValue items={args} />}
                {submitted ? (
                  <p role="status" className="mt-4">
                    Decision sent. Status read back from the server: <strong>{String(status)}</strong>
                    {pending ? ". It is still pending, so nothing is approved yet." : "."}
                  </p>
                ) : null}
                <div className="mt-4 flex flex-wrap gap-2">
                  <button type="button" disabled={!allowed} onClick={() => setConfirm("APPROVE")} className="min-h-8 rounded-md border border-line px-3 disabled:opacity-50">Approve</button>
                  <button type="button" disabled={!allowed} onClick={() => setConfirm("REJECT")} className="min-h-8 rounded-md border border-line px-3 disabled:opacity-50">Reject</button>
                </div>
                {l2Gated ? <GatedL2 feature="Approval decisions" /> : null}
                {why ? <p className="mt-2 text-sm text-muted" data-testid="approval-why">{why}</p> : null}
                <ConfirmDialog
                  open={confirm !== null}
                  onOpenChange={(o) => !o && setConfirm(null)}
                  destructive={confirm === "REJECT"}
                  title={confirm === "APPROVE" ? "Approve this exact action" : "Reject this action"}
                  description={`Bound to action hash ${ap.action_hash.slice(0, 12)}... at revision ${ap.revision}. If it changed, the decision is refused.`}
                  confirmLabel={confirm === "APPROVE" ? "Approve" : "Reject"}
                  busy={decide.isPending || reason.trim().length === 0}
                  onConfirm={() => confirm && decide.mutate({ decision: confirm, revision: ap.revision, hash: ap.action_hash })}
                >
                  <label className="grid gap-1 text-sm">
                    Reason
                    <textarea value={reason} maxLength={2000} onChange={(e) => setReason(e.target.value)} className="min-h-16 rounded-md border border-line bg-surface p-2" />
                  </label>
                  {decide.isError ? <p role="alert" className="mt-2 text-danger">{secureContextText(decide.error.display) ?? (decide.error.display.kind === "conflict" ? "The approval changed. Review it again." : "The decision failed. Nothing was changed.")}</p> : null}
                </ConfirmDialog>
                {decide.isError && decide.error.display.kind === "conflict" ? <p role="alert" className="mt-2 text-danger">The approval changed since you opened it. It was reloaded. Review it again before deciding.</p> : null}
              </div>
            );
          }}
        </QueryBoundary>
      )}
    </Drawer>
  );
}
