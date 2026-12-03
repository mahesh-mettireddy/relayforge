import { secureContextText } from "../../api/errors";
import { useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";
import { useApiMutation, useApiQuery } from "../../api/hooks";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DataTable } from "../../components/DataTable";
import { Pagination } from "../../components/Pagination";
import { useSession } from "../../session/SessionProvider";
import { Gate } from "./Gate";
import { ifMatch, newKey, parseFeedback, type FeedbackItem } from "./lib";

const REVIEW_STATES = ["PENDING", "ACCEPTED", "REJECTED"] as const;
type ReviewState = (typeof REVIEW_STATES)[number];
const FEEDBACK_KINDS = ["PLAN", "INCORRECT_RESULT", "FAILURE", "OTHER"] as const;
type FeedbackKind = (typeof FEEDBACK_KINDS)[number];

export function FeedbackTab() {
  const { can } = useSession();
  const qc = useQueryClient();
  const [state, setState] = useState<ReviewState | "">("");
  const [cursors, setCursors] = useState<(string | undefined)[]>([undefined]);
  const cursor = cursors[cursors.length - 1];
  const [target, setTarget] = useState<FeedbackItem | undefined>();
  const [decision, setDecision] = useState<"ACCEPT" | "REJECT">("REJECT");
  const [reason, setReason] = useState("");
  const [kind, setKind] = useState<FeedbackKind | "">("");
  const [annotation, setAnnotation] = useState("");
  const [submitted, setSubmitted] = useState(false);

  const q = useApiQuery({
    key: ["GET", "/v1/feedback", { state, cursor }],
    fetcher: (client, signal) =>
      client.GET("/v1/feedback", { params: { query: { limit: 25, ...(state ? { review_state: state } : {}), ...(cursor ? { cursor } : {}) } }, signal }),
  });
  const refresh = () => void qc.invalidateQueries({ predicate: (x) => JSON.stringify(x.queryKey).includes("/v1/feedback") });

  const review = useApiMutation({
    mutator: (client, v: { id: string; revision: string; decision: "ACCEPT" | "REJECT"; reason: string }) =>
      client.POST("/v1/feedback/{id}/review", {
        params: { path: { id: v.id }, header: { "Idempotency-Key": newKey(), "If-Match": ifMatch(v.revision) } },
        body: { decision: v.decision, reason: v.reason },
      }),
    onSuccess: () => {
      setTarget(undefined);
      setReason("");
      refresh();
    },
  });
  const submit = useApiMutation({
    mutator: (client, v: { kind: FeedbackKind; annotation: string }) =>
      client.POST("/v1/feedback", { params: { header: { "Idempotency-Key": newKey() } }, body: { kind: v.kind, annotation: v.annotation } }),
    onSuccess: () => {
      setKind("");
      setAnnotation("");
      setSubmitted(true);
      refresh();
    },
  });

  const canReview = can("feedback:review");
  const columns: ColumnDef<FeedbackItem, unknown>[] = [
    { id: "kind", header: "Kind", accessorFn: (f) => f.kind ?? "UNKNOWN" },
    { id: "state", header: "Review state", accessorFn: (f) => f.reviewState ?? "UNKNOWN" },
    { id: "annotation", header: "Annotation (sanitized)", accessorFn: (f) => f.annotation ?? "UNKNOWN" },
    {
      id: "actions",
      header: "Actions",
      enableSorting: false,
      cell: ({ row }) => {
        const f = row.original;
        if (f.reviewState !== "PENDING") return null;
        const why = !canReview ? "Needs the feedback:review permission" : f.revision === undefined ? "Revision is UNKNOWN" : undefined;
        return (
          <button
            type="button"
            disabled={why !== undefined}
            title={why}
            aria-label={`Review feedback ${f.id}${why ? `. Disabled: ${why}` : ""}`}
            onClick={() => {
              review.reset();
              setTarget(f);
            }}
            className="min-h-6 rounded-md border border-line px-2 disabled:opacity-50"
          >
            Review
          </button>
        );
      },
    },
  ];

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted">Feedback stays out of every dataset until it is reviewed and sanitized. Reviewing never changes prompts, models or activations.</p>
      <div>
        <label htmlFor="fb-state" className="mr-2 text-sm">
          Review state
        </label>
        <select
          id="fb-state"
          value={state}
          onChange={(e) => {
            setState(REVIEW_STATES.find((s) => s === e.target.value) ?? "");
            setCursors([undefined]);
          }}
          className="min-h-8 rounded-md border border-line bg-surface px-2"
        >
          <option value="">All</option>
          <option value="PENDING">Pending</option>
          <option value="ACCEPTED">Accepted</option>
          <option value="REJECTED">Rejected</option>
        </select>
      </div>
      <Gate query={q} endpoint="GET /v1/feedback" label="feedback">
        {(data) => {
          const page = data as { items?: unknown[]; next_cursor?: string | null };
          return (
            <>
              <DataTable columns={columns} data={parseFeedback(page.items ?? [])} caption="Feedback" getRowId={(f) => f.id} emptyTitle="No feedback" emptyReason="The API returned no feedback for this filter." />
              <Pagination
                hasPrevious={cursors.length > 1}
                hasNext={Boolean(page.next_cursor)}
                onPrevious={() => setCursors((c) => c.slice(0, -1))}
                onNext={() => page.next_cursor && setCursors((c) => [...c, page.next_cursor as string])}
              />
            </>
          );
        }}
      </Gate>

      {can("feedback:write") ? (
        <form
          aria-labelledby="fb-submit-h"
          className="max-w-md space-y-2 rounded-md border border-line p-4"
          onSubmit={(e) => {
            e.preventDefault();
            setSubmitted(false);
            if (kind !== "") submit.mutate({ kind, annotation: annotation.trim() });
          }}
        >
          <h3 id="fb-submit-h" className="font-semibold">
            Submit feedback
          </h3>
          <div>
            <label htmlFor="fb-kind" className="block text-sm">
              Kind
            </label>
            <select id="fb-kind" required value={kind} onChange={(e) => setKind(FEEDBACK_KINDS.find((k) => k === e.target.value) ?? "")} className="min-h-8 w-full rounded-md border border-line bg-surface px-2">
              <option value="">Choose</option>
              {FEEDBACK_KINDS.map((k) => (
                <option key={k} value={k}>
                  {k}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="fb-note" className="block text-sm">
              Annotation (1 to 4000 characters, do not include secrets or personal data)
            </label>
            <textarea id="fb-note" required maxLength={4000} value={annotation} onChange={(e) => setAnnotation(e.target.value)} className="min-h-20 w-full rounded-md border border-line bg-surface px-2" />
          </div>
          {submit.isError ? (
            <p role="alert" className="text-danger">
              {secureContextText(submit.error.display) ?? (submit.error.display.code === "PRIVACY_BLOCKED" ? "The annotation was blocked by the privacy check." : "The feedback was not submitted.")}
              {submit.error.display.requestId ? ` Request ID: ${submit.error.display.requestId}` : ""}
            </p>
          ) : null}
          {submitted ? <p role="status">Submitted. It is pending review and is not part of any dataset.</p> : null}
          <button type="submit" disabled={submit.isPending} className="min-h-8 rounded-md border border-focus px-3 font-semibold disabled:opacity-50">
            Submit feedback
          </button>
        </form>
      ) : null}

      <ConfirmDialog
        open={target !== undefined}
        onOpenChange={(o) => {
          if (!o) setTarget(undefined);
        }}
        title="Review feedback"
        description="The reviewer is not the author. Accepting does not add the item to a dataset by itself and never changes prompts or models."
        confirmLabel={decision === "ACCEPT" ? "Accept feedback" : "Reject feedback"}
        destructive={decision === "REJECT"}
        busy={review.isPending || reason.trim() === ""}
        onConfirm={() => target?.revision && review.mutate({ id: target.id, revision: target.revision, decision, reason: reason.trim() })}
      >
        <fieldset>
          <legend className="text-sm font-medium">Decision</legend>
          {(["ACCEPT", "REJECT"] as const).map((d) => (
            <label key={d} className="mr-4 inline-flex min-h-6 items-center gap-1">
              <input type="radio" name="decision" checked={decision === d} onChange={() => setDecision(d)} />
              {d === "ACCEPT" ? "Accept" : "Reject"}
            </label>
          ))}
        </fieldset>
        <label htmlFor="fb-reason" className="mt-2 block text-sm font-medium">
          Reason (required)
        </label>
        <input id="fb-reason" value={reason} onChange={(e) => setReason(e.target.value)} className="min-h-8 w-full rounded-md border border-line bg-surface px-2" />
        {review.isError ? (
          <p role="alert" className="mt-2 text-danger">
            {secureContextText(review.error.display) ?? (review.error.display.kind === "conflict" ? "This item changed. Reload and try again." : "The review was not saved.")}
            {review.error.display.requestId ? ` Request ID: ${review.error.display.requestId}` : ""}
          </p>
        ) : null}
      </ConfirmDialog>
    </div>
  );
}
