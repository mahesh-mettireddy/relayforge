import type { ColumnDef } from "@tanstack/react-table";
import { useApiQuery } from "../../api/hooks";
import { DataTable } from "../../components/DataTable";
import { KeyValue } from "../../components/KeyValue";
import { artifactDownloadHref, QueryBoundary, toSafeArtifact, type SafeArtifact } from "./runModel";
import { advisoryName, CANDIDATE_NAME, type ComparisonView, type DisagreementRow, parseComparison, parseShadowAdvisory, REPORT_NAME, totalDifference } from "./shadowModel";

const disagreementColumns: ColumnDef<DisagreementRow, unknown>[] = [
  { id: "key", header: "Record", accessorFn: (r) => r.key },
  { id: "kind", header: "Difference", accessorFn: (r) => r.kind },
  { id: "baseline", header: "Baseline", accessorFn: (r) => r.baseline },
  { id: "candidate", header: "Candidate", accessorFn: (r) => r.candidate },
  { id: "detail", header: "Detail", accessorFn: (r) => r.detail ?? "" },
];

const countRows = (a?: Record<string, number>, b?: Record<string, number>) =>
  [...new Set([...Object.keys(a ?? {}), ...Object.keys(b ?? {})])].sort().map((category) => ({ category, baseline: a?.[category], candidate: b?.[category] }));
type CountRow = ReturnType<typeof countRows>[number];

const countColumns: ColumnDef<CountRow, unknown>[] = [
  { id: "category", header: "Category", accessorFn: (r) => r.category },
  { id: "baseline", header: "Baseline", accessorFn: (r) => (r.baseline === undefined ? "UNKNOWN" : r.baseline) },
  { id: "candidate", header: "Candidate", accessorFn: (r) => (r.candidate === undefined ? "UNKNOWN" : r.candidate) },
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

function Report({ runId, report, candidate, produced, provenanceOnly }: {
  runId: string; report: SafeArtifact; candidate: SafeArtifact | undefined;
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
            <section className="mt-4" aria-label="Deterministic input provenance">
              <h2 className="font-semibold">Deterministic input provenance</h2>
              <p className="text-sm text-muted">Inputs recorded by the stored shadow comparison.</p>
              <ul className="mt-2 space-y-2">
                {view.inputProvenance.map((input) => (
                  <li key={input.name}>
                    <a className="underline" href={artifactDownloadHref(input.artifactId)}>{input.name}</a>
                    <span className="block break-all text-xs mono">SHA-256 {input.sha256}</span>
                  </li>
                ))}
              </ul>
            </section>
          );
        }
        const total = candidate ? (candidateText.data === undefined ? undefined : totalDifference(String(candidateText.data))) : undefined;
        const name = advisoryName(view);
        return <>
          <ReportView view={view} total={total} totalPending={candidate !== undefined && candidateText.isLoading} />
          <Advisory runId={runId} view={view} artifact={name ? produced.find((a) => a.name === name) : undefined} />
        </>;
      }}
    </QueryBoundary>
  );
}

function ReportView({ view, total, totalPending }: { view: ComparisonView; total: string | undefined; totalPending: boolean }) {
  const rows = countRows(view.baselineCounts, view.candidateCounts);
  return (
    <div className="grid gap-4" data-testid="shadow-comparison">
      <KeyValue
        items={[
          { label: "Outcome", value: <strong>{view.outcome}</strong> },
          { label: "Reasons", value: view.reasons.length === 0 ? "None" : view.reasons.join(", "), mono: true },
          { label: "Records compared", value: view.comparedKeys === undefined ? undefined : String(view.comparedKeys) },
          { label: "Records that agree", value: view.agreedKeys === undefined ? undefined : String(view.agreedKeys) },
          { label: "Records that differ", value: String(view.disagreements.length) },
          {
            label: "Total amount difference",
            value: totalPending ? "Loading" : total === undefined ? undefined : <span className="mono">{total}</span>,
          },
          { label: "Same snapshot", value: view.sameSnapshot === undefined ? undefined : view.sameSnapshot ? "Yes, both sides read the same snapshot" : "No" },
          { label: "Write capabilities", value: view.writeCapabilities === undefined ? undefined : String(view.writeCapabilities) },
        ]}
      />
      <DataTable columns={countColumns} data={rows} caption="Counts by category" getRowId={(r) => r.category} emptyTitle="No counts" emptyReason="The report holds no category counts." />
      <DataTable columns={disagreementColumns} data={view.disagreements} caption="Records where the candidate and the baseline differ" getRowId={(r) => `${r.key}:${r.kind}`} emptyTitle="No differences" emptyReason="The candidate and the baseline agree on every compared record." />
    </div>
  );
}

/** The comparison of a deterministic shadow run against the baseline, read from the run's persisted artifacts. */
export function ShadowComparisonPanel({ runId, provenanceOnly = false }: { runId: string; provenanceOnly?: boolean }) {
  const listed = useApiQuery({
    key: ["GET", "/v1/runs/{id}/artifacts", { id: runId, purpose: "comparison" }],
    fetcher: (client, signal) => client.GET("/v1/runs/{id}/artifacts", { params: { path: { id: runId }, query: { limit: 200 } }, signal }),
  });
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
        return <Report runId={runId} report={report} candidate={provenanceOnly ? undefined : items.find((a) => a.name === CANDIDATE_NAME)} produced={produced} provenanceOnly={provenanceOnly} />;
      }}
    </QueryBoundary>
  );
}
