import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";
import { useApiQuery } from "../../api/hooks";
import { DataTable } from "../../components/DataTable";
import { Pagination } from "../../components/Pagination";
import { Gate } from "./Gate";
import { parseRuns, type RunItem } from "./lib";

export function RunsTab({ onOpenReport }: { onOpenReport: (id: string) => void }) {
  const [cursors, setCursors] = useState<(string | undefined)[]>([undefined]);
  const cursor = cursors[cursors.length - 1];
  const q = useApiQuery({
    key: ["GET", "/v1/eval-runs", { cursor }],
    fetcher: (client, signal) => client.GET("/v1/eval-runs", { params: { query: { limit: 25, ...(cursor ? { cursor } : {}) } }, signal }),
  });
  const columns: ColumnDef<RunItem, unknown>[] = [
    { id: "id", header: "Run", cell: ({ row }) => <span className="mono">{row.original.id}</span> },
    { id: "kind", header: "Kind", accessorFn: (r) => r.kind ?? "UNKNOWN" },
    { id: "state", header: "State", accessorFn: (r) => r.state ?? "UNKNOWN" },
    { id: "dataset", header: "Dataset", cell: ({ row }) => <span className="mono">{row.original.datasetId ?? "UNKNOWN"}</span> },
    { id: "created", header: "Started", accessorFn: (r) => r.createdAt ?? "UNKNOWN" },
    {
      id: "open",
      header: "Report",
      enableSorting: false,
      cell: ({ row }) => (
        <button type="button" className="min-h-6 rounded-md border border-line px-2" aria-label={`Open report for run ${row.original.id}`} onClick={() => onOpenReport(row.original.id)}>
          Open report
        </button>
      ),
    },
  ];
  return (
    <Gate query={q} endpoint="GET /v1/eval-runs" label="evaluation runs">
      {(data) => {
        const page = data as { items?: unknown[]; next_cursor?: string | null };
        return (
          <>
            <DataTable columns={columns} data={parseRuns(page.items ?? [])} caption="Evaluation runs" getRowId={(r) => r.id} emptyTitle="No evaluation runs" emptyReason="Start an evaluation from a dataset." />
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
  );
}
