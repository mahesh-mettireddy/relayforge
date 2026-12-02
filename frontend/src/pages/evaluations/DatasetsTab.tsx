import { secureContextText } from "../../api/errors";
import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";
import { useApiMutation, useApiQuery } from "../../api/hooks";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DataTable } from "../../components/DataTable";
import { Pagination } from "../../components/Pagination";
import { useSession } from "../../session/SessionProvider";
import { Gate } from "./Gate";
import { newKey, parseDatasets, rec, str, type DatasetItem } from "./lib";

const KINDS = ["OFFLINE", "SHADOW", "REGRESSION", "ADVERSARIAL", "REPLAY"] as const;

export function DatasetsTab({ onOpenReport }: { onOpenReport: (id: string) => void }) {
  const { can } = useSession();
  const [cursors, setCursors] = useState<(string | undefined)[]>([undefined]);
  const cursor = cursors[cursors.length - 1];
  const q = useApiQuery({
    key: ["GET", "/v1/eval-datasets", { cursor }],
    fetcher: (client, signal) => client.GET("/v1/eval-datasets", { params: { query: { limit: 25, ...(cursor ? { cursor } : {}) } }, signal }),
  });
  const [target, setTarget] = useState<DatasetItem | undefined>();
  const [contract, setContract] = useState("");
  const [kind, setKind] = useState<(typeof KINDS)[number]>("OFFLINE");
  const [baseline, setBaseline] = useState("");
  const canRun = can("eval:run");

  const start = useApiMutation({
    mutator: (client, v: { dataset: string; contract: string; kind: (typeof KINDS)[number]; baseline: string }) =>
      client.POST("/v1/eval-runs", {
        params: { header: { "Idempotency-Key": newKey() } },
        body: { dataset_id: v.dataset, contract_revision_id: v.contract, kind: v.kind, ...(v.baseline ? { baseline_run_id: v.baseline } : {}) },
      }),
  });
  const accepted = start.data ? str(rec(start.data)?.eval_run_id) : undefined;

  const columns: ColumnDef<DatasetItem, unknown>[] = [
    { id: "name", header: "Name", accessorFn: (d) => d.name ?? "UNKNOWN" },
    { id: "version", header: "Version", accessorFn: (d) => d.version ?? "UNKNOWN" },
    { id: "designation", header: "Designation", accessorFn: (d) => d.designation ?? "UNKNOWN" },
    { id: "cases", header: "Cases", accessorFn: (d) => (d.caseCount === undefined ? "UNKNOWN" : d.caseCount) },
    { id: "hash", header: "Content hash", cell: ({ row }) => <span className="mono break-all">{row.original.contentHash ?? "UNKNOWN"}</span> },
    {
      id: "actions",
      header: "Actions",
      enableSorting: false,
      cell: ({ row }) => (
        <button
          type="button"
          disabled={!canRun}
          title={canRun ? undefined : "Needs the eval:run permission"}
          aria-label={`Start evaluation on ${row.original.name ?? row.original.id}${canRun ? "" : ". Disabled: needs the eval:run permission"}`}
          onClick={() => {
            start.reset();
            setTarget(row.original);
          }}
          className="min-h-6 rounded-md border border-line px-2 disabled:opacity-50"
        >
          Start evaluation
        </button>
      ),
    },
  ];

  return (
    <div>
      <p className="mb-2 text-sm text-muted">Holdout cases are never listed here. Creating a dataset version is not offered in this release.</p>
      <Gate query={q} endpoint="GET /v1/eval-datasets" label="datasets">
        {(data) => {
          const page = data as { items?: unknown[]; next_cursor?: string | null };
          return (
            <>
              <DataTable columns={columns} data={parseDatasets(page.items ?? [])} caption="Evaluation datasets" getRowId={(d) => d.id} emptyTitle="No datasets" emptyReason="The API returned no dataset versions." />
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
      <ConfirmDialog
        open={target !== undefined}
        onOpenChange={(o) => {
          if (!o) setTarget(undefined);
        }}
        title="Start evaluation"
        description={`Starts an evaluation run on ${target?.name ?? target?.id ?? "this dataset"}. The run is queued and finishes later. Starting it does not activate anything.`}
        confirmLabel="Start evaluation"
        busy={start.isPending || contract.trim() === "" || accepted !== undefined}
        onConfirm={() => target && start.mutate({ dataset: target.id, contract: contract.trim(), kind, baseline: baseline.trim() })}
      >
        <div className="space-y-2">
          <div>
            <label htmlFor="ev-contract" className="block text-sm">
              Contract revision ID (required)
            </label>
            <input id="ev-contract" value={contract} onChange={(e) => setContract(e.target.value)} className="mono min-h-8 w-full rounded-md border border-line bg-surface px-2" />
          </div>
          <div>
            <label htmlFor="ev-kind" className="block text-sm">
              Kind
            </label>
            <select id="ev-kind" value={kind} onChange={(e) => setKind(e.target.value as (typeof KINDS)[number])} className="min-h-8 rounded-md border border-line bg-surface px-2">
              {KINDS.map((k) => (
                <option key={k}>{k}</option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="ev-baseline" className="block text-sm">
              Baseline run ID (optional)
            </label>
            <input id="ev-baseline" value={baseline} onChange={(e) => setBaseline(e.target.value)} className="mono min-h-8 w-full rounded-md border border-line bg-surface px-2" />
          </div>
          {start.isError ? (
            <p role="alert" className="text-danger">
              {secureContextText(start.error.display) ?? (start.error.display.code === "CONNECTOR_NOT_VALIDATED" ? "A connector in this contract is not validated." : start.error.display.code === "QUOTA_EXCEEDED" ? "The evaluation quota is exhausted." : "The evaluation was not started.")}
              {start.error.display.requestId ? ` Request ID: ${start.error.display.requestId}` : ""}
            </p>
          ) : null}
          {accepted ? (
            <p role="status">
              Accepted. The run is queued, not finished. Run ID <span className="mono">{accepted}</span>.{" "}
              <button
                type="button"
                className="underline"
                onClick={() => {
                  setTarget(undefined);
                  onOpenReport(accepted);
                }}
              >
                Open report
              </button>
            </p>
          ) : null}
        </div>
      </ConfirmDialog>
    </div>
  );
}
