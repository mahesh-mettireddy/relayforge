import { GatedL2 } from "../../components/GatedL2";
import { secureContextText } from "../../api/errors";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useApiMutation, useApiQuery } from "../../api/hooks";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { KeyValue } from "../../components/KeyValue";
import { EmptyState } from "../../components/PageState";
import { UnavailableState } from "../../components/UnavailableState";
import { useSession } from "../../session/SessionProvider";
import { activationBlockers, ifMatch, newKey, parseActivations, type Report } from "./lib";

const RUN_MODES = ["live", "shadow", "dry_run"] as const;
type RunMode = (typeof RUN_MODES)[number];

const CODE_TEXT: Record<string, string> = {
  ACTIVATION_STALE: "The evidence is stale. Revalidate by starting a new evaluation run.",
  EVIDENCE_INCOMPLETE: "The evidence is incomplete or a critical check failed or is unknown.",
};

export function ActivationPanel({ report, runId }: { report: Report; runId: string }) {
  const { can, me } = useSession();
  const qc = useQueryClient();
  const blockers = activationBlockers(report);
  if (me?.release_profile === "l1-shadow") blockers.push("Activation publication is unavailable in L1 Shadow.");
  if (!can("activation:publish")) blockers.push("Publishing needs the activation:publish permission.");
  const [open, setOpen] = useState(false);
  const [contract, setContract] = useState(report.contractRevisionId ?? "");
  const [caps, setCaps] = useState("");
  const [expires, setExpires] = useState("");
  const [modes, setModes] = useState<RunMode[]>([]);
  const [revoking, setRevoking] = useState<{ id: string; revision: string } | undefined>();
  const [reason, setReason] = useState("");

  const acts = useApiQuery({
    key: ["GET", "/v1/activations", { contract: report.contractRevisionId }],
    enabled: can("activation:read"),
    fetcher: (client, signal) => client.GET("/v1/activations", { params: { query: { limit: 25, ...(report.contractRevisionId ? { contract_id: report.contractRevisionId } : {}) } }, signal }),
  });
  const refresh = () => void qc.invalidateQueries({ predicate: (q) => JSON.stringify(q.queryKey).includes("/v1/activations") });

  const publish = useApiMutation({
    mutator: (client, v: { contract: string; caps: string[]; expires: string; modes: RunMode[] }) =>
      client.POST("/v1/activations", {
        params: { header: { "Idempotency-Key": newKey() } },
        body: { contract_revision_id: v.contract, eval_run_id: runId, capability_ids: v.caps, expires_at: v.expires, scope: { modes: v.modes } },
      }),
    onSuccess: () => {
      setOpen(false);
      refresh();
    },
  });
  const revoke = useApiMutation({
    mutator: (client, v: { id: string; revision: string; reason: string }) =>
      client.POST("/v1/activations/{id}/revoke", {
        params: { path: { id: v.id }, header: { "Idempotency-Key": newKey(), "If-Match": ifMatch(v.revision) } },
        body: { reason: v.reason },
      }),
    onSuccess: () => {
      setRevoking(undefined);
      setReason("");
      refresh();
    },
  });

  const capList = caps.split(",").map((s) => s.trim()).filter(Boolean);
  const formReady = contract.trim() !== "" && capList.length > 0 && expires !== "" && modes.length > 0;
  const blocked = blockers.length > 0;
  const err = publish.error?.display;

  return (
    <section aria-labelledby="act-h" className="rounded-md border border-line p-4">
      <h3 id="act-h" className="font-semibold">
        Activation
      </h3>
      <p className="text-sm text-muted">Activation is never automatic. Publishing needs complete, current evidence and no failed or unknown critical check.</p>
      {me?.release_profile === "l1-shadow" ? <GatedL2 feature="Activation publish" /> : null}
      {blocked ? (
        <ul id="act-blockers" className="my-2 ml-5 list-disc text-waiting">
          {blockers.map((b) => (
            <li key={b}>{b}</li>
          ))}
        </ul>
      ) : (
        <p className="my-2">Evidence is complete and current. Publishing is available.</p>
      )}
      <button
        type="button"
        disabled={blocked}
        aria-describedby={blocked ? "act-blockers" : undefined}
        onClick={() => {
          publish.reset();
          setOpen(true);
        }}
        className="min-h-8 rounded-md border border-focus px-3 font-semibold disabled:opacity-50"
      >
        Publish activation
      </button>

      <h4 className="mt-4 font-semibold">Activations</h4>
      {!can("activation:read") ? (
        <p className="text-muted">Viewing activations needs the activation:read permission.</p>
      ) : acts.isPending ? (
        <p role="status">Loading activations</p>
      ) : acts.unavailable ? (
        <UnavailableState endpoint="GET /v1/activations" error={acts.displayError} />
      ) : acts.isError ? (
        <p role="alert">Activations could not be loaded.{acts.displayError?.requestId ? ` Request ID: ${acts.displayError.requestId}` : ""}</p>
      ) : (
        (() => {
          const items = parseActivations(((acts.data as { items?: unknown[] }).items ?? []) as unknown[]);
          if (items.length === 0) return <EmptyState title="No activations" reason="Nothing has been published for this contract." />;
          return (
            <ul className="space-y-2">
              {items.map((a) => {
                const reasonText = !can("activation:revoke") ? "Needs the activation:revoke permission" : a.revision === undefined ? "Revision is UNKNOWN" : undefined;
                return (
                  <li key={a.id} className="rounded-md border border-line p-2">
                    <KeyValue items={[{ label: "Activation", value: a.id, mono: true }, { label: "Status", value: a.status }, { label: "Manifest hash", value: a.manifestHash, mono: true }, { label: "Expires", value: a.expiresAt }]} />
                    {a.status === "ACTIVE" ? (
                      <button
                        type="button"
                        disabled={reasonText !== undefined}
                        title={reasonText}
                        aria-label={`Revoke activation ${a.id}${reasonText ? `. Disabled: ${reasonText}` : ""}`}
                        onClick={() => {
                          revoke.reset();
                          if (a.revision) setRevoking({ id: a.id, revision: a.revision });
                        }}
                        className="mt-2 min-h-6 rounded-md border border-danger px-2 text-danger disabled:opacity-50"
                      >
                        Revoke
                      </button>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          );
        })()
      )}

      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title="Publish activation"
        description="This makes the evaluated contract revision eligible for governed runs in the chosen scope. Individual actions still need their own approval. The result is shown only after the server confirms it."
        confirmLabel="Publish activation"
        busy={publish.isPending || !formReady}
        onConfirm={() => publish.mutate({ contract: contract.trim(), caps: capList, expires: new Date(expires).toISOString(), modes })}
      >
        <div className="space-y-2">
          {(
            [
              ["Contract revision ID", contract, setContract, "act-contract"],
              ["Capability IDs (comma separated)", caps, setCaps, "act-caps"],
            ] as const
          ).map(([label, value, set, id]) => (
            <div key={id}>
              <label htmlFor={id} className="block text-sm">
                {label}
              </label>
              <input id={id} value={value} onChange={(e) => set(e.target.value)} className="mono min-h-8 w-full rounded-md border border-line bg-surface px-2" />
            </div>
          ))}
          <fieldset>
            <legend className="text-sm">Scope: run modes</legend>
            {RUN_MODES.map((m) => (
              <label key={m} className="mr-4 inline-flex items-center gap-2">
                <input type="checkbox" checked={modes.includes(m)} onChange={(e) => setModes(e.target.checked ? [...modes, m] : modes.filter((x) => x !== m))} />
                {m}
              </label>
            ))}
          </fieldset>
          <div>
            <label htmlFor="act-exp" className="block text-sm">
              Expires
            </label>
            <input id="act-exp" type="datetime-local" value={expires} onChange={(e) => setExpires(e.target.value)} className="min-h-8 rounded-md border border-line bg-surface px-2" />
          </div>
          {publish.isError ? (
            <p role="alert" className="text-danger">
              {secureContextText(err) ?? (err?.code && CODE_TEXT[err.code]) ?? (err?.kind === "forbidden" ? "You do not have permission to publish." : "The activation was not published.")}
              {err?.requestId ? ` Request ID: ${err.requestId}` : ""}
            </p>
          ) : null}
        </div>
      </ConfirmDialog>

      <ConfirmDialog
        open={revoking !== undefined}
        onOpenChange={(o) => {
          if (!o) setRevoking(undefined);
        }}
        title="Revoke activation"
        description="Revoking stops new governed runs under this activation. It cannot be undone; publish a new activation to restore it."
        confirmLabel="Revoke activation"
        destructive
        busy={revoke.isPending || reason.trim() === ""}
        onConfirm={() => revoking && revoke.mutate({ ...revoking, reason: reason.trim() })}
      >
        <label htmlFor="act-reason" className="block text-sm font-medium">
          Reason (required)
        </label>
        <input id="act-reason" value={reason} onChange={(e) => setReason(e.target.value)} className="mt-1 min-h-8 w-full rounded-md border border-line bg-surface px-2" />
        {revoke.isError ? (
          <p role="alert" className="mt-2 text-danger">
            {secureContextText(revoke.error.display) ?? (revoke.error.display.kind === "conflict" ? "The activation changed. Reload and try again." : "The activation was not revoked.")}
            {revoke.error.display.requestId ? ` Request ID: ${revoke.error.display.requestId}` : ""}
          </p>
        ) : null}
      </ConfirmDialog>
    </section>
  );
}
