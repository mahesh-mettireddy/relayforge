import { secureContextText } from "../../api/errors";
import { useRef, useState, type ReactNode } from "react";
import { useApiMutation } from "../../api/hooks";
import type { components } from "../../api/generated/schema";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { useSession } from "../../session/SessionProvider";
import { type ActionView, type Command, type CommandType, newIdempotencyKey, type Run, TERMINAL_RUN_STATUSES } from "../runs/runModel";

type CommandBody = components["schemas"]["CommandCreate"];
type Payload = CommandBody["payload"];
type Kind = "pause" | "resume" | "cancel" | "replan" | "clarify" | "revise" | "revoke" | "budget";

const NUMBER = /^-?[0-9]+(\.[0-9]+)?$/;

interface Props {
  run: Run;
  /** Highest control revision known, from the projection or a newer event. */
  controlRevision: number;
  actions: readonly ActionView[];
  clarificationId: string | undefined;
  /** Command types that are stored or delivered but not applied. A second one of the same type is not offered. */
  pendingTypes: ReadonlySet<CommandType>;
  onAck: (c: Command) => void;
  onConflict: () => void;
}

export function SteeringPanel({ run, controlRevision, actions, clarificationId, pendingTypes, onAck, onConflict }: Props) {
  const { can } = useSession();
  const [open, setOpen] = useState<Kind | null>(null);
  const [text, setText] = useState("");
  const [capability, setCapability] = useState("");
  const [budgetKind, setBudgetKind] = useState("");
  const [limit, setLimit] = useState("");
  const keys = useRef(new Map<string, string>());
  const keyFor = (k: string) => {
    let v = keys.current.get(k);
    if (!v) {
      v = newIdempotencyKey();
      keys.current.set(k, v);
    }
    return v;
  };

  const m = useApiMutation<Command, { kind: Kind; payload: Payload; type: CommandType }>({
    mutator: (client, v) => {
      const header = { "Idempotency-Key": keyFor(v.kind) };
      if (v.kind === "cancel") {
        const reason = (v.payload as { reason?: string }).reason;
        return client.POST("/v1/runs/{id}/cancel", { params: { path: { id: run.id }, header }, body: { expected_control_revision: controlRevision, ...(reason ? { reason } : {}) } });
      }
      return client.POST("/v1/runs/{id}/commands", { params: { path: { id: run.id }, header }, body: { type: v.type, expected_control_revision: controlRevision, payload: v.payload } });
    },
    onSuccess: (c, v) => {
      keys.current.delete(v.kind);
      setOpen(null);
      setText("");
      onAck(c);
    },
    onError: (e) => {
      if (e.display.kind === "conflict") {
        keys.current.clear();
        onConflict();
      }
    },
  });

  if (TERMINAL_RUN_STATUSES.has(run.status)) {
    return (
      <p role="status" className="text-sm text-muted">
        This run is finished ({run.status}). Steering controls are removed.
      </p>
    );
  }

  const send = (kind: Kind, type: CommandType, payload: Payload) => m.mutate({ kind, type, payload });
  const paused = run.status === "PAUSED";
  const capabilities = [...new Map(actions.map((a) => [a.capability.id, a.capability])).values()];
  const budgets = run.budgets;

  interface Btn {
    kind: Kind;
    label: string;
    perm: string;
    blocked?: string | undefined;
    onClick: () => void;
  }
  const buttons: Btn[] = [
    { kind: "pause", label: "Pause", perm: "run:steer", blocked: paused || run.status === "PAUSING" || run.pause_requested || pendingTypes.has("PAUSE") ? "Pause is already requested or in effect" : undefined, onClick: () => send("pause", "PAUSE", {}) },
    { kind: "resume", label: "Resume", perm: "run:steer", blocked: !paused ? "The run is not paused" : pendingTypes.has("RESUME") ? "Resume is already requested" : undefined, onClick: () => send("resume", "RESUME", {}) },
    { kind: "cancel", label: "Cancel run", perm: "run:cancel", blocked: run.status === "CANCEL_REQUESTED" || pendingTypes.has("CANCEL") ? "Cancel is already requested" : undefined, onClick: () => setOpen("cancel") },
    { kind: "replan", label: "Replan", perm: "run:steer", blocked: pendingTypes.has("REPLAN") ? "Replan is already requested" : undefined, onClick: () => setOpen("replan") },
    { kind: "clarify", label: "Answer clarification", perm: "run:steer", blocked: clarificationId ? undefined : "No open clarification has been seen on this run", onClick: () => setOpen("clarify") },
    { kind: "revise", label: "Revise goal", perm: "run:steer", onClick: () => { setText(run.goal); setOpen("revise"); } },
    { kind: "revoke", label: "Revoke capability", perm: "run:revoke_capability", blocked: capabilities.length === 0 ? "This run has no capability in use to revoke" : undefined, onClick: () => setOpen("revoke") },
    { kind: "budget", label: "Adjust budget", perm: "run:adjust_budget", blocked: budgets.length === 0 ? "The run reports no budgets" : undefined, onClick: () => setOpen("budget") },
  ];
  const reasons = buttons.flatMap((b) => (!can(b.perm) ? [`${b.label}: needs the ${b.perm} permission`] : b.blocked ? [`${b.label}: ${b.blocked}`] : []));

  const err = m.error;
  const errorText =
    secureContextText(err?.display) ??
    (err?.display.kind === "conflict"
      ? "The run changed since you loaded it. The view was refreshed. Review it and try again."
      : err?.display.kind === "forbidden"
        ? "You do not have permission to do this."
        : err
          ? "The request failed. No command was stored."
          : undefined);

  const close = (o: boolean) => {
    if (!o) {
      setOpen(null);
      m.reset();
    }
  };
  const field = "min-h-8 rounded-md border border-line bg-surface px-2";
  const errNode: ReactNode = errorText ? (
    <p role="alert" className="mt-2 text-danger">
      {errorText}
      {err?.display.requestId ? ` Request ID: ${err.display.requestId}` : ""}
    </p>
  ) : null;
  const reasonField = (label: string) => (
    <label className="grid gap-1 text-sm">
      {label}
      <textarea value={text} maxLength={2000} onChange={(e) => setText(e.target.value)} className="min-h-16 rounded-md border border-line bg-surface p-2" />
    </label>
  );
  const trimmed = text.trim();

  return (
    <div>
      <div className="flex flex-wrap gap-2" role="group" aria-label="Steering controls">
        {buttons.map((b) => (
          <button key={b.kind} type="button" disabled={!can(b.perm) || Boolean(b.blocked) || m.isPending} onClick={b.onClick} className="min-h-8 rounded-md border border-line px-3 text-sm disabled:opacity-50">
            {b.label}
          </button>
        ))}
      </div>
      {reasons.length > 0 ? (
        <ul className="mt-2 text-xs text-muted" aria-label="Why some controls are disabled" data-testid="steering-reasons">
          {reasons.map((r) => <li key={r}>{r}</li>)}
        </ul>
      ) : null}

      <ConfirmDialog open={open === "cancel"} onOpenChange={close} destructive title="Cancel this run" description="A cancel request is stored first and applied later. The run stays active until the server reports it cancelled." confirmLabel="Request cancel" busy={m.isPending} onConfirm={() => send("cancel", "CANCEL", trimmed ? { reason: trimmed } : {})}>
        {reasonField("Reason (optional)")}
        {errNode}
      </ConfirmDialog>
      <ConfirmDialog open={open === "replan"} onOpenChange={close} title="Request a new plan" description="The run is asked to replan at the next safe point." confirmLabel="Request replan" busy={m.isPending} onConfirm={() => send("replan", "REPLAN", trimmed ? { reason: trimmed } : {})}>
        {reasonField("Reason (optional)")}
        {errNode}
      </ConfirmDialog>
      <ConfirmDialog open={open === "clarify"} onOpenChange={close} title="Answer the clarification" description="Your answer is stored as a command and applied by the run later." confirmLabel="Send answer" busy={m.isPending || trimmed.length === 0 || !clarificationId} onConfirm={() => clarificationId && send("clarify", "CLARIFY", { clarification_id: clarificationId, answer: trimmed })}>
        {reasonField("Answer")}
        {errNode}
      </ConfirmDialog>
      <ConfirmDialog open={open === "revise"} onOpenChange={close} title="Revise the goal" description={`Sent with goal revision ${run.goal_revision}. If the goal changed meanwhile, the request is refused.`} confirmLabel="Request revision" busy={m.isPending || trimmed.length === 0} onConfirm={() => send("revise", "REVISE_GOAL", { expected_goal_revision: run.goal_revision, goal: trimmed })}>
        {reasonField("Goal")}
        {errNode}
      </ConfirmDialog>
      <ConfirmDialog open={open === "revoke"} onOpenChange={close} destructive title="Revoke a capability for this run" description="This applies to this run only. Other runs and the workspace are not changed." confirmLabel="Revoke for this run" busy={m.isPending || !capability || trimmed.length === 0} onConfirm={() => send("revoke", "REVOKE_CAPABILITY", { capability_id: capability, reason: trimmed })}>
        <label className="mb-2 grid gap-1 text-sm">
          Capability
          <select className={field} value={capability} onChange={(e) => setCapability(e.target.value)}>
            <option value="">Choose a capability</option>
            {capabilities.map((c) => <option key={c.id} value={c.id}>{`${c.key} v${c.version}`}</option>)}
          </select>
        </label>
        {reasonField("Reason")}
        {errNode}
      </ConfirmDialog>
      <ConfirmDialog
        open={open === "budget"}
        onOpenChange={close}
        title="Adjust a budget limit"
        description="The new limit is stored first and applied later. The displayed limit changes only when the server reports it."
        confirmLabel="Request adjustment"
        busy={m.isPending || !budgetKind || !NUMBER.test(limit)}
        onConfirm={() => {
          const b = budgets.find((x) => x.kind === budgetKind);
          if (b) send("budget", "ADJUST_BUDGET", { kind: b.kind, new_limit: limit, ...(b.currency ? { currency: b.currency } : {}) });
        }}
      >
        <label className="mb-2 grid gap-1 text-sm">
          Budget
          <select className={field} value={budgetKind} onChange={(e) => setBudgetKind(e.target.value)}>
            <option value="">Choose a budget</option>
            {budgets.map((b) => <option key={b.kind} value={b.kind}>{`${b.kind} (limit ${b.limit})`}</option>)}
          </select>
        </label>
        <label className="grid gap-1 text-sm">
          New limit
          <input className={`${field} mono`} inputMode="decimal" value={limit} onChange={(e) => setLimit(e.target.value)} />
        </label>
        {errNode}
      </ConfirmDialog>
    </div>
  );
}
