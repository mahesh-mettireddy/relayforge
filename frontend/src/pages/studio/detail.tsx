import { useState } from "react";
import { useNavigate } from "react-router";
import type { DisplayError } from "../../api/client";
import { SECURE_CONTEXT_TEXT } from "../../api/errors";
import { useApiMutation } from "../../api/hooks";
import { objectField } from "../../api/operations";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DataTable } from "../../components/DataTable";
import { GatedL2 } from "../../components/GatedL2";
import { KeyValue } from "../../components/KeyValue";
import { EmptyState, ForbiddenState } from "../../components/PageState";
import { Tabs } from "../../components/Tabs";
import { useSession } from "../../session/SessionProvider";
import { DraftForm, type DraftBodyT } from "./draft";
import { isInvalid, parseActivation, parseCapabilities } from "./activationDto";
import { evaluateRunGate, type RunMode } from "./runGate";
import { useNow } from "./useNow";
import {
  buttonCls,
  ChangeError,
  DisabledReason,
  Field,
  fmtTime,
  inputCls,
  JsonView,
  newIdempotencyKey,
  parseJsonObjectField,
  primaryCls,
  QueryGate,
  quoted,
  rec,
  recs,
  redact,
  text,
  TextBadge,
  useGetEtag,
  useGetQuery,
  useInvalidate,
  useListQuery,
  type Rec,
} from "./kit";

export const REV_PATH = "/v1/contracts/{id}/revisions";
const REV_ONE = "/v1/contracts/{id}/revisions/{revision_id}";

export const StateBadge = ({ state }: { state: string | undefined }) =>
  state === "DRAFT" ? <TextBadge label="DRAFT (editable)" tone="warn" /> : state === "PUBLISHED" ? <TextBadge label="PUBLISHED (immutable)" tone="good" /> : <TextBadge label="State UNKNOWN" />;

function Compare({ id, revisions }: { id: string; revisions: Rec[] }) {
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [pair, setPair] = useState<{ from: string; to: string } | null>(null);
  const diff = useGetQuery<{ changes: unknown[] }>("/v1/contracts/{id}/diff", { id }, { enabled: pair !== null, query: { from: pair?.from, to: pair?.to } });
  // The diff endpoint takes revision numbers (integers), not revision IDs.
  const opt = (r: Rec) => (
    <option key={text(r, "id")} value={text(r, "revision_no")}>
      Revision {text(r, "revision_no") ?? "?"} ({text(r, "state") ?? "UNKNOWN"})
    </option>
  );
  return (
    <div>
      <div className="flex flex-wrap items-end gap-3">
        <Field id="cmp-from" label="From">
          <select id="cmp-from" className={inputCls} value={from} onChange={(e) => setFrom(e.target.value)}>
            <option value="">Select</option>
            {revisions.filter((r) => text(r, "revision_no") !== undefined).map(opt)}
          </select>
        </Field>
        <Field id="cmp-to" label="To">
          <select id="cmp-to" className={inputCls} value={to} onChange={(e) => setTo(e.target.value)}>
            <option value="">Select</option>
            {revisions.filter((r) => text(r, "revision_no") !== undefined).map(opt)}
          </select>
        </Field>
        <button type="button" className={`${buttonCls} mb-3`} disabled={!from || !to} onClick={() => setPair({ from, to })}>
          Compare
        </button>
      </div>
      {pair ? (
        <QueryGate q={diff} endpoint={`GET /v1/contracts/${id}/diff`} title="Revision diff">
          {(d) => {
            const changes = recs(d.changes);
            return changes.length === 0 ? (
              <EmptyState title="No differences" reason="The server reports no changes between these revisions." />
            ) : (
              <ul className="mono text-xs" aria-label="Revision differences">
                {changes.map((c, i) => (
                  <li key={i} className="mb-2">
                    <div>{text(c, "path") ?? "path UNKNOWN"}</div>
                    <div>
                      <span aria-hidden="true">- </span>
                      <span className="sr-only">removed: </span>
                      {JSON.stringify(redact(c.before))}
                    </div>
                    <div>
                      <span aria-hidden="true">+ </span>
                      <span className="sr-only">added: </span>
                      {JSON.stringify(redact(c.after))}
                    </div>
                  </li>
                ))}
              </ul>
            );
          }}
        </QueryGate>
      ) : null}
    </div>
  );
}

function RunEligibility({ id, published }: { id: string; published: Rec | undefined }) {
  const { can, me } = useSession();
  const navigate = useNavigate();
  const acts = useListQuery("/v1/activations", { extra: { contract_id: id }, enabled: can("activation:read"), limit: 100 });
  const [mode, setMode] = useState<"dry_run" | "shadow" | "live" | null>(null);
  const [goal, setGoal] = useState("");
  const [inputs, setInputs] = useState("{}");
  const [error, setError] = useState<DisplayError | undefined>();
  const [refusal, setRefusal] = useState<string | undefined>();
  const [formError, setFormError] = useState<string | undefined>();
  const [inputsError, setInputsError] = useState<string | undefined>();
  const start = useApiMutation<unknown, { mode: "live" | "shadow" | "dry_run"; goal: string; inputs: unknown; rev: string }>({
    mutator: (c, v, signal) =>
      c.POST("/v1/runs", { params: { header: { "Idempotency-Key": newIdempotencyKey() } }, body: { contract_revision: v.rev, mode: v.mode, goal: v.goal, inputs: objectField(v.inputs) }, signal }),
  });
  const pubId = text(published ?? {}, "id");
  const actItems = recs(acts.q.data?.items);
  const expiries = actItems.map(parseActivation).flatMap((p) => (isInvalid(p) || p.contractRevisionId !== pubId ? [] : [p.expiresAt]));
  // A ticking clock, so an activation that expires while the page is open disables live without a re-read.
  const now = useNow(expiries);
  const parsedActs = actItems.map(parseActivation).flatMap((p) => (isInvalid(p) ? [] : [p]));
  const activeFor = parsedActs.find((a) => a.status === "ACTIVE" && a.staleReason === null && a.expiresAt > now && a.contractRevisionId === pubId);
  const hasCaps = parsedActs.some((a) => (a.capabilityIds?.length ?? 0) > 0);
  const capsQ = useListQuery("/v1/capabilities", { enabled: can("capability:read") && can("activation:read") && hasCaps, limit: 100 });
  const capabilities = capsQ.q.data && capsQ.q.data.next_cursor === null ? parseCapabilities(capsQ.q.data.items) : undefined;
  const gate = (m: RunMode, at: number) =>
    m === "live" && me?.release_profile === "l1-shadow"
      ? { reason: "Live runs are unavailable in L1 Shadow.", notes: [] }
      : evaluateRunGate(m, {
      published,
      canCreateRun: can("run:create"),
      canReadActivations: can("activation:read"),
      activations: { unavailable: acts.q.unavailable, pending: acts.q.isPending && !acts.q.unavailable && !acts.q.displayError, items: actItems, truncated: acts.q.data?.next_cursor != null },
      capabilities,
      now: at,
    });
  const gates = { dry_run: gate("dry_run", now), shadow: gate("shadow", now), live: gate("live", now) };
  const reasons: Record<string, string | null> = { dry_run: gates.dry_run.reason, shadow: gates.shadow.reason, live: gates.live.reason };
  const invalidate = useInvalidate();
  /** Admission answers are authoritative. 403 and 409 are shown as the server's decision and the gating data is re-read. */
  const admissionText = (d: DisplayError): string | undefined => {
    if (d.secureContextRequired) return SECURE_CONTEXT_TEXT;
    if (d.code === "MODE_FORBIDS_WRITE") return "The server refused this run: the selected mode does not allow write capabilities. Nothing was started.";
    if (d.code === "ACTIVATION_REQUIRED" || d.code === "ACTIVATION_STALE" || d.code === "ACTIVATION_EXPIRED")
      return "The server refused this run: the activation is missing, stale or expired. Nothing was started. Eligibility was re-read.";
    if (d.kind === "forbidden") return "The server refused this run: you are not permitted to start it. Nothing was started.";
    if (d.kind === "conflict") return "The server refused this run because of a conflict with the current state. Nothing was started. Eligibility was re-read.";
    return undefined;
  };
  return (
    <div>
      <p className="mb-3 text-sm text-muted">Eligibility is read from the published revision and its activations. The server re-checks every start and may still refuse it.</p>
      <KeyValue
        items={[
          { label: "Published revision", value: published ? `Revision ${text(published, "revision_no") ?? "?"}` : "None" },
          { label: "Active activation for it", value: !can("activation:read") ? undefined : acts.q.isPending ? "Loading" : acts.q.unavailable ? "UNAVAILABLE" : activeFor ? activeFor.id : "None" },
        ]}
      />
      <ul className="mt-4 grid gap-3">
        {(["dry_run", "shadow", "live"] as const).map((m) => (
          <li key={m}>
            <button type="button" className={buttonCls} disabled={reasons[m] !== null} onClick={() => { setError(undefined); setFormError(undefined); setInputsError(undefined); setRefusal(undefined); setMode(m); }}>
              Start {m.replace("_", " ")} run
            </button>
            {m === "live" && me?.release_profile === "l1-shadow" ? <GatedL2 feature="Governed execution (live run)" /> : null}
            {reasons[m] ? <DisabledReason>Not eligible: {reasons[m]}</DisabledReason> : <DisabledReason>Eligible according to the data above. The server decides when you start.{gates[m].notes.length ? ` ${gates[m].notes.join(" ")}` : ""}</DisabledReason>}
          </li>
        ))}
      </ul>
      <ChangeError error={error}>{error && admissionText(error) ? <p>{admissionText(error)}</p> : null}</ChangeError>
      <ConfirmDialog
        open={mode !== null}
        onOpenChange={(o) => !o && setMode(null)}
        title={`Start ${mode?.replace("_", " ") ?? ""} run?`}
        description={`Starts a ${mode ?? ""} run of revision ${text(published ?? {}, "revision_no") ?? "?"}. The run is accepted for processing. Its outcome is shown in Runs.`}
        confirmLabel="Start run"
        busy={start.isPending}
        confirmDisabled={mode !== null && reasons[mode] !== null}
        onConfirm={() => {
          const parsed = parseJsonObjectField(inputs);
          setFormError(!goal.trim() ? "A goal is required" : undefined);
          setInputsError(parsed.error);
          if (!goal.trim() || parsed.error || !parsed.value || !mode || !pubId) return;
          // Re-evaluate against the real clock right before sending. The rendered state may be a tick old.
          const fresh = gate(mode, Date.now()).reason;
          if (fresh !== null) {
            setRefusal(fresh);
            return;
          }
          setRefusal(undefined);
          start.mutate(
            { mode, goal: goal.trim(), inputs: parsed.value, rev: pubId },
            {
              onSuccess: (r) => {
                setMode(null);
                const runId = text(rec(r), "run_id");
                if (runId) void navigate(`/runs/${runId}`);
              },
              onError: (e) => {
                setMode(null);
                setError(e.display);
                if (e.display.kind === "forbidden" || e.display.kind === "conflict") void invalidate("/v1/activations", "/v1/contracts/{id}/revisions", "/v1/capabilities");
              },
            },
          );
        }}
      >
        {mode !== null && (reasons[mode] ?? refusal) ? (
          <p role="alert" data-testid="run-refusal" className="mb-2 text-sm text-danger">
            Not eligible: {reasons[mode] ?? refusal} Nothing was started.
          </p>
        ) : null}
        <Field id="run-goal" label="Goal" error={formError}>
          <textarea id="run-goal" className={inputCls} rows={2} maxLength={4000} value={goal} onChange={(e) => setGoal(e.target.value)} />
        </Field>
        <Field id="run-inputs" label="Inputs (JSON)" error={inputsError}>
          <textarea id="run-inputs" className={`${inputCls} mono`} rows={3} value={inputs} onChange={(e) => setInputs(e.target.value)} />
        </Field>
      </ConfirmDialog>
    </div>
  );
}

export function ContractDetail({ id }: { id: string }) {
  const { can } = useSession();
  const invalidate = useInvalidate();
  const revs = useListQuery(REV_PATH, { pathParams: { id }, enabled: can("contract:read"), limit: 100 });
  const [formKey, setFormKey] = useState(0);
  const [error, setError] = useState<DisplayError | undefined>();
  const [publishError, setPublishError] = useState<DisplayError | undefined>();
  const [conflict, setConflict] = useState<DisplayError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [confirmPublish, setConfirmPublish] = useState(false);

  const items = recs(revs.q.data?.items);
  const draftSummary = items.find((r) => text(r, "state") === "DRAFT");
  const published = items.filter((r) => text(r, "state") === "PUBLISHED").sort((a, b) => Number(text(b, "revision_no")) - Number(text(a, "revision_no")));
  const draftId = text(draftSummary ?? {}, "id");
  const draft = useGetEtag<Rec>(REV_ONE, { id, revision_id: draftId ?? "" }, Boolean(draftId) && can("contract:read"));

  const save = useApiMutation<unknown, { body: DraftBodyT; ifMatch: string }>({
    mutator: (c, v, signal) => c.PUT("/v1/contracts/{id}/draft", { params: { path: { id }, header: { "Idempotency-Key": newIdempotencyKey(), "If-Match": v.ifMatch } }, body: v.body, signal }),
  });
  const publish = useApiMutation<unknown, { ifMatch: string; draftId: string; hash: string }>({
    mutator: (c, v, signal) =>
      c.POST("/v1/contracts/{id}/publish", { params: { path: { id }, header: { "Idempotency-Key": newIdempotencyKey(), "If-Match": v.ifMatch } }, body: { draft_revision_id: v.draftId, expected_content_hash: v.hash }, signal }),
  });

  if (!can("contract:read")) return <ForbiddenState />;

  const onConflict = (d: DisplayError, set: (e: DisplayError) => void) => {
    set(d);
    if (d.kind === "conflict") {
      setConflict(d);
      void invalidate(REV_PATH, REV_ONE);
    }
  };

  return (
    <QueryGate q={revs.q} endpoint={`GET /v1/contracts/${id}/revisions`} title="Revisions">
      {() => {
        const d = draft.data;
        const draftRec = rec(d?.body);
        const ifMatch = d?.etag ?? (text(draftRec, "revision") ? quoted(text(draftRec, "revision")!) : undefined);
        const hash = text(draftRec, "content_hash") ?? text(draftRec, "draft_content_hash");
        const writeBlock = !can("contract:write") ? "Your role does not include contract:write." : !draftId ? "There is no draft revision." : !ifMatch ? "The server did not report the draft revision, so a change cannot be checked." : null;
        const publishBlock = !can("contract:publish") ? "Your role does not include contract:publish." : !draftId ? "There is no draft revision." : !ifMatch ? "The draft revision is not known." : !hash ? "The server did not report the draft content hash." : null;
        const validation = draftRec.validation ?? draftRec.validation_state ?? draftRec.validation_result;
        return (
          <div>
            {notice ? (
              <p role="status" data-testid="studio-notice" className="mb-3 rounded-md border border-line p-2 text-sm">
                {notice}
              </p>
            ) : null}
            {conflict ? (
              <div role="alert" data-testid="studio-conflict" className="mb-3 rounded-md border border-waiting p-3 text-sm">
                <p className="font-semibold">The draft changed on the server</p>
                <p>Your change was not applied. The newest draft is loaded from the server. Your edits are still in the form until you load the server draft.</p>
                <button
                  type="button"
                  className={`${buttonCls} mt-2`}
                  onClick={() => {
                    setFormKey((k) => k + 1);
                    setConflict(null);
                    setError(undefined);
                    setPublishError(undefined);
                  }}
                >
                  Discard my edits and load the server draft
                </button>
              </div>
            ) : null}
            <Tabs
              label="Contract sections"
              items={[
                {
                  id: "draft",
                  label: "Draft",
                  content: !draftId ? (
                    <EmptyState title="No draft revision" reason="Published revisions cannot be edited. This page does not start a new draft from a published revision." />
                  ) : (
                    <QueryGate q={draft} endpoint={`GET /v1/contracts/${id}/revisions/${draftId}`} title="Draft">
                      {({ body }) => (
                        <div>
                          <p className="mb-3 flex flex-wrap items-center gap-2">
                            <StateBadge state="DRAFT" />
                            <span className="text-sm text-muted">Revision {text(rec(body), "revision") ?? text(rec(body), "revision_no") ?? "UNKNOWN"}</span>
                          </p>
                          {writeBlock ? <DisabledReason>Saving is unavailable: {writeBlock}</DisabledReason> : null}
                          <DraftForm
                            key={`${formKey}-${text(rec(body), "revision") ?? ""}-${d?.etag ?? ""}`}
                            initial={rec(body)}
                            readOnly={writeBlock !== null}
                            saving={save.isPending}
                            error={error}
                            onSave={(b) => {
                              setError(undefined);
                              setNotice(null);
                              save.mutate(
                                { body: b, ifMatch: ifMatch! },
                                {
                                  onSuccess: async () => {
                                    setConflict(null);
                                    await invalidate(REV_PATH, REV_ONE);
                                    setNotice("Draft saved. The form shows the server read-back. Saving does not publish.");
                                  },
                                  onError: (e) => onConflict(e.display, setError),
                                },
                              );
                            }}
                          />
                          <div className="mt-4 border-t border-line pt-3">
                            <button type="button" className={primaryCls} disabled={publishBlock !== null || publish.isPending} onClick={() => { setPublishError(undefined); setConfirmPublish(true); }}>
                              Publish draft
                            </button>
                            <ChangeError error={publishError} />
                            {publishBlock ? <DisabledReason>Publishing is unavailable: {publishBlock}</DisabledReason> : <DisabledReason>Publishing sends this exact draft revision and content hash. A published revision can never be edited.</DisabledReason>}
                          </div>
                        </div>
                      )}
                    </QueryGate>
                  ),
                },
                {
                  id: "published",
                  label: "Revisions",
                  content: (
                    <>
                      <p className="mb-2 text-sm text-muted">Published revisions are immutable. Open one to read it. Version management creates a new revision, it never changes an old one.</p>
                      <DataTable
                        caption="Contract revisions"
                        data={items}
                        getRowId={(r) => text(r, "id") ?? JSON.stringify(r)}
                        emptyTitle="No revisions"
                        columns={[
                          { id: "no", header: "Revision", accessorFn: (r) => text(r, "revision_no") },
                          { id: "rid", header: "Revision ID", accessorFn: (r) => text(r, "id"), cell: ({ row }) => <span className="mono">{text(row.original, "id") ?? "UNKNOWN"}</span> },
                          { id: "state", header: "State", accessorFn: (r) => text(r, "state"), cell: ({ row }) => <StateBadge state={text(row.original, "state")} /> },
                          { id: "hash", header: "Content hash", accessorFn: (r) => text(r, "content_hash"), cell: ({ row }) => <span className="mono">{text(row.original, "content_hash")?.slice(0, 16) ?? "UNKNOWN"}</span> },
                          { id: "at", header: "Published", accessorFn: (r) => fmtTime(text(r, "published_at")) },
                        ]}
                      />
                    </>
                  ),
                },
                { id: "compare", label: "Compare", content: <Compare id={id} revisions={items} /> },
                {
                  id: "json",
                  label: "JSON view",
                  content: draftId ? <JsonView value={d?.body ?? {}} label="Draft revision JSON" /> : <EmptyState title="No draft to show" reason="Only a draft is loaded here." />,
                },
                {
                  id: "validation",
                  label: "Validation",
                  content: (
                    <div>
                      <p className="mb-2 text-sm text-muted">Server validation is authoritative. Checks in this form are hints only.</p>
                      {validation === undefined ? <p>No validation result reported for the draft. It is NOT VALIDATED as far as this page can tell.</p> : <JsonView value={validation} label="Server validation result" />}
                    </div>
                  ),
                },
                { id: "eligibility", label: "Run eligibility", content: <RunEligibility id={id} published={published[0]} /> },
              ]}
            />
            <ConfirmDialog
              open={confirmPublish}
              onOpenChange={setConfirmPublish}
              title="Publish this draft?"
              description={`Publishes draft revision ${text(draftRec, "revision_no") ?? ""} (content hash ${hash?.slice(0, 16) ?? "UNKNOWN"}). It becomes immutable. Dependent activations may become stale.`}
              confirmLabel="Publish"
              busy={publish.isPending}
              onConfirm={() => {
                publish.mutate(
                  { ifMatch: ifMatch!, draftId: draftId!, hash: hash! },
                  {
                    onSuccess: async () => {
                      setConfirmPublish(false);
                      setConflict(null);
                      await invalidate(REV_PATH, REV_ONE, "/v1/contracts");
                      setNotice("Publish committed. The revisions list is the server read-back.");
                    },
                    onError: (e) => {
                      setConfirmPublish(false);
                      onConflict(e.display, setPublishError);
                    },
                  },
                );
              }}
            />
          </div>
        );
      }}
    </QueryGate>
  );
}
