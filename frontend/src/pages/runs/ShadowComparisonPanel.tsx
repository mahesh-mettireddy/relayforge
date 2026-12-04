import type { ColumnDef } from "@tanstack/react-table";
import { useApiQuery } from "../../api/hooks";
import { DataTable } from "../../components/DataTable";
import { MetricCards, reportedFraction, TechnicalDetails } from "../../components/EvidenceSummary";
import { KeyValue } from "../../components/KeyValue";
import { StatusBadge } from "../../components/StatusBadge";
import { artifactDownloadHref, QueryBoundary, toSafeArtifact, type SafeArtifact } from "./runModel";
import { advisoryName, CANDIDATE_NAME, type ComparisonView, type DisagreementRow, parseComparison, parseShadowAdvisory, REPORT_NAME, totalDifference } from "./shadowModel";

export const LEGACY_LABEL = "Legacy baseline (existing process)";
export const CANDIDATE_LABEL = "RelayForge candidate";
const CURRENCY = "currency_mismatch";
const isCurrency = (r: DisagreementRow) => r.baseline === CURRENCY || r.candidate === CURRENCY || r.kind === CURRENCY;

const disagreementColumns: ColumnDef<DisagreementRow, unknown>[] = [
  { id: "key", header: "Record", accessorFn: (r) => r.key },
  {
    id: "category",
    header: "Category",
    accessorFn: (r) => (isCurrency(r) ? CURRENCY : r.candidate),
    cell: ({ row }) => (isCurrency(row.original) ? <StatusBadge status="currency_mismatch" /> : <span className="mono">{row.original.candidate}</span>),
  },
  { id: "kind", header: "Difference", accessorFn: (r) => r.kind },
  { id: "baseline", header: LEGACY_LABEL, accessorFn: (r) => r.baseline, cell: ({ row }) => <span className="font-medium">{row.original.baseline}</span> },
  { id: "candidate", header: CANDIDATE_LABEL, accessorFn: (r) => r.candidate, cell: ({ row }) => <span className="font-semibold">{row.original.candidate}</span> },
  { id: "detail", header: "Detail", accessorFn: (r) => r.detail ?? "" },
];

const countRows = (a?: Record<string, number>, b?: Record<string, number>) =>
  [...new Set([...Object.keys(a ?? {}), ...Object.keys(b ?? {})])].sort().map((category) => ({ category, baseline: a?.[category], candidate: b?.[category] }));
type CountRow = ReturnType<typeof countRows>[number];

const countColumns: ColumnDef<CountRow, unknown>[] = [
  { id: "category", header: "Category", accessorFn: (r) => r.category },
  { id: "baseline", header: LEGACY_LABEL, accessorFn: (r) => (r.baseline === undefined ? "UNKNOWN" : r.baseline) },
  { id: "candidate", header: CANDIDATE_LABEL, accessorFn: (r) => (r.candidate === undefined ? "UNKNOWN" : r.candidate) },
];

function useStoredText(artifactId: string | undefined, runId: string, name: string) {
  return useApiQuery({
    key: ["GET", "/v1/artifacts/{id}", { id: artifactId, run: runId, name }],
    enabled: artifactId !== undefined,
    fetcher: (client, signal) =>
      client.GET("/v1/artifacts/{id}", { params: { path: { id: artifactId ?? "" }, query: { download: true } }, parseAs: "text", signal }),
  });
}

function Advisory({ runId, view, artifact }: { runId: string; view: ComparisonView; artifact: SafeArtifact | undefined }) {
  const query = useStoredText(artifact?.id, runId, artifact?.name ?? "shadow-explanation");
  if (!artifact) {
    return <p className="text-sm text-muted">No AI advisory is stored for this result. A model failure such as MODEL_UNAVAILABLE leaves the deterministic comparison available.</p>;
  }
  return (
    <section aria-label="AI advisory" className="mt-4">
      <h2 className="font-semibold">AI advisory</h2>
      <QueryBoundary query={query} endpoint="GET /v1/artifacts/{id}" label="AI advisory">
        {(text) => {
          const explanation = parseShadowAdvisory(String(text), view);
          return explanation
            ? <p className="mt-2 whitespace-pre-wrap break-words">{explanation}</p>
            : <p role="alert">The stored advisory could not be matched to this comparison.</p>;
        }}
      </QueryBoundary>
    </section>
  );
}

function Report({ runId, report, candidate, produced, provenanceOnly, shadowMode }: {
  shadowMode: boolean; runId: string; report: SafeArtifact; candidate: SafeArtifact | undefined;
  produced: SafeArtifact[]; provenanceOnly: boolean;
}) {
  const reportText = useStoredText(report.id, runId, REPORT_NAME);
  const candidateText = useStoredText(candidate?.id, runId, CANDIDATE_NAME);
  return (
    <QueryBoundary query={reportText} endpoint="GET /v1/artifacts/{id}" label="Comparison report">
      {(text) => {
        const view = parseComparison(String(text));
        if (!view) return <p role="alert">The stored report is not a comparison report. Nothing is shown from it.</p>;
        if (provenanceOnly) {
          if (view.inputProvenance.length === 0) return null;
          return (
            <section className="console-card mt-4" aria-label="Deterministic input provenance">
              <h2 className="font-semibold">Deterministic input provenance</h2>
              <p className="text-sm text-muted">Inputs recorded by the stored shadow comparison.</p>
              <ul className="mt-2 space-y-2">
                {view.inputProvenance.map((input) => (
                  <li key={input.name}>
                    <a className="underline" href={artifactDownloadHref(input.artifactId)}>{input.name}</a>
                  </li>
                ))}
              </ul>
              <div className="mt-3">
                <TechnicalDetails label="Input hashes">
                  <KeyValue items={view.inputProvenance.map((input) => ({
                    label: input.name, value: `SHA-256 ${input.sha256}`, mono: true,
                  }))} />
                </TechnicalDetails>
              </div>
            </section>
          );
        }
        const total = candidate ? (candidateText.data === undefined ? undefined : totalDifference(String(candidateText.data))) : undefined;
        const name = advisoryName(view);
        return <>
          <ReportView shadowMode={shadowMode} view={view} total={total} totalPending={candidate !== undefined && candidateText.isLoading} />
          <Advisory runId={runId} view={view} artifact={name ? produced.find((a) => a.name === name) : undefined} />
        </>;
      }}
    </QueryBoundary>
  );
}

function ReportView({ view, total, totalPending, shadowMode }: { view: ComparisonView; total: string | undefined; totalPending: boolean; shadowMode: boolean }) {
  const rows = countRows(view.baselineCounts, view.candidateCounts);
  const currencyRows = view.disagreements.filter(isCurrency).length;
  // Shown only when the stored report itself says zero write capabilities and the run API says SHADOW.
  const unchanged = shadowMode && view.writeCapabilities === 0;
  const totalCompared = view.comparedKeys;
  const agreed = view.agreedKeys;
  const differences = view.disagreements.length;
  const hasBreakdown = totalCompared !== undefined && reportedFraction(agreed, totalCompared) &&
    agreed + differences === totalCompared && view.outcome !== "INCONCLUSIVE";
  return (
    <div className="grid gap-4" data-testid="shadow-comparison">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-lg font-semibold tracking-tight">Reconciliation results</h2>
        <span className={`console-badge rounded-full border px-2.5 py-0.5 text-xs font-semibold ${view.outcome === "AGREEMENT" ? "text-success" : "text-waiting"}`}>{view.outcome}</span>
      </div>
      <p className="text-sm text-muted">
        Two results over the same input. <strong>{LEGACY_LABEL}</strong> is what your current process produced. <strong>{CANDIDATE_LABEL}</strong> is what RelayForge computed beside it. Only the differences below need review.
      </p>
      {unchanged ? (
        <p data-testid="ledger-unchanged" className="inline-flex items-center gap-2 text-sm">
          <StatusBadge status="verified" />
          <span>Original ledger unchanged: shadow mode, 0 writes</span>
        </p>
      ) : null}
      {currencyRows > 0 ? (
        <p role="status" data-testid="currency-alert" className="flex flex-wrap items-center gap-2 rounded-md border border-danger bg-surface p-3 text-sm">
          <StatusBadge status="currency_mismatch" />
          <span>{currencyRows} {currencyRows === 1 ? "record has" : "records have"} a currency mismatch between the two sides.</span>
        </p>
      ) : null}
      <MetricCards items={[
        { label: "Records compared", value: totalCompared },
        { label: "Records that agree", value: agreed, tone: "success" },
        { label: "Discrepancies listed", value: differences, ...(differences > 0 ? { tone: "waiting" } : {}) },
        { label: "Total amount difference", value: totalPending ? "Loading" : total },
        { label: "Write capabilities", value: view.writeCapabilities },
      ]} />
      {hasBreakdown ? (
        <section className="console-card space-y-2" aria-label="Agreement breakdown">
          <div className="flex flex-wrap justify-between gap-x-4 gap-y-1 text-sm font-medium">
            <span className="text-success">{agreed} agreed</span>
            <span className="text-waiting">{differences} differed</span>
          </div>
          <progress className="console-meter console-meter-discrepancy" aria-label="Records in agreement" value={agreed} max={totalCompared} />
        </section>
      ) : <p className="text-sm text-muted">Agreement breakdown unavailable. The report does not establish a complete split.</p>}
      <section className="space-y-2">
        <h3 className="font-semibold">Discrepancy records</h3>
        <DataTable columns={disagreementColumns} data={view.disagreements} caption="Records where the candidate and the baseline differ" getRowId={(r) => `${r.key}:${r.kind}`} rowClassName={() => "console-discrepancy"} emptyTitle="No discrepancies listed" emptyReason="The stored comparison report lists no discrepancy records." />
      </section>
      <section className="space-y-2">
        <h3 className="font-semibold">Counts by category</h3>
        <DataTable columns={countColumns} data={rows} caption="Counts by category" getRowId={(r) => r.category} emptyTitle="No counts" emptyReason="The report holds no category counts." />
      </section>
      {view.reasons.length > 0 ? <p className="text-sm text-muted">Outcome reasons: <span className="mono">{view.reasons.join(", ")}</span></p> : null}
      <p className="text-sm text-muted">Same snapshot: {view.sameSnapshot === undefined ? "UNKNOWN" : view.sameSnapshot ? "Yes, both sides read the same snapshot" : "No"}</p>
    </div>
  );
}

/** The comparison of a deterministic shadow run against the baseline, read from the run's persisted artifacts. */
export function ShadowComparisonPanel({ runId, provenanceOnly = false }: { runId: string; provenanceOnly?: boolean }) {
  const listed = useApiQuery({
    key: ["GET", "/v1/runs/{id}/artifacts", { id: runId, purpose: "comparison" }],
    fetcher: (client, signal) => client.GET("/v1/runs/{id}/artifacts", { params: { path: { id: runId }, query: { limit: 200 } }, signal }),
  });
  const run = useApiQuery({
    key: ["GET", "/v1/runs/{id}", { id: runId, purpose: "shadow-mode" }],
    enabled: !provenanceOnly,
    fetcher: (client, signal) => client.GET("/v1/runs/{id}", { params: { path: { id: runId } }, signal }),
  });
  const shadowMode = String((run.data as { mode?: unknown } | undefined)?.mode).toLowerCase() === "shadow";
  return (
    <QueryBoundary query={listed} endpoint="GET /v1/runs/{id}/artifacts" label="Comparison">
      {(page) => {
        const items = page.items.map(toSafeArtifact).filter((x): x is SafeArtifact => x !== undefined);
        const report = items.find((a) => a.name === REPORT_NAME);
        if (!report) {
          if (provenanceOnly) return null;
          return <p role="status" className="text-muted">This run has persisted no comparison report. A report exists only for a deterministic shadow run that reached the comparison step.</p>;
        }
        const produced = provenanceOnly ? [] : page.items
          .filter((artifact) => artifact.source_run_id === runId && artifact.kind === "REPORT" && artifact.state === "ACTIVE")
          .map(toSafeArtifact).filter((artifact): artifact is SafeArtifact => artifact !== undefined);
        return <Report shadowMode={shadowMode} runId={runId} report={report} candidate={provenanceOnly ? undefined : items.find((a) => a.name === CANDIDATE_NAME)} produced={produced} provenanceOnly={provenanceOnly} />;
      }}
    </QueryBoundary>
  );
}
