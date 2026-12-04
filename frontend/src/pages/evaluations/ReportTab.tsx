import { useState } from "react";
import { useApiQuery } from "../../api/hooks";
import { DataTable } from "../../components/DataTable";
import { EmptyState } from "../../components/PageState";
import { MetricCards, reportedFraction, TechnicalDetails } from "../../components/EvidenceSummary";
import { KeyValue } from "../../components/KeyValue";
import { ActivationPanel } from "./ActivationPanel";
import { Gate } from "./Gate";
import { parseReport, type CaseRow, type MetricRow, type Outcome, type Report, toOutcome } from "./lib";
import { ResultBadge } from "./ResultBadge";
import type { ColumnDef } from "@tanstack/react-table";

const cell = (v: number | string | undefined) => (v === undefined ? <span className="text-muted">UNKNOWN</span> : v);

function Counts({ r }: { r: Report }) {
  const items: [string, number | undefined][] = [
    ["Pass", r.counts.pass],
    ["Fail", r.counts.fail],
    ["Inconclusive", r.counts.inconclusive],
    ["Error", r.counts.error],
    ["Skipped", r.counts.skipped],
    ["Eligible cases (denominator)", r.denominator],
  ];
  return (
    <section aria-labelledby="rep-sum-h" className="space-y-2">
      <h3 id="rep-sum-h" className="font-semibold">
        Summary
      </h3>
      <MetricCards items={items.map(([label, value]) => ({
        label, value,
        ...(label === "Pass" ? { tone: "success" } : label === "Inconclusive" ? { tone: "waiting" } : {}),
      }))} />
      <div className="grid gap-3 sm:grid-cols-2">
        {([{ label: "Passed", count: r.counts.pass, className: "" },
          { label: "Inconclusive", count: r.counts.inconclusive, className: "console-meter-waiting" }]).map(({ label, count, className }) => (
          <div key={label} className="console-card space-y-2">
            <p className="font-medium">{label}: {reportedFraction(count, r.denominator) ? `${count} of ${r.denominator}` : "fraction UNKNOWN"}</p>
            {reportedFraction(count, r.denominator) ? <progress className={`console-meter ${className}`} aria-label={`${label} cases`} value={count} max={r.denominator} /> : null}
          </div>
        ))}
      </div>
      <p className="text-sm text-muted">
        {r.counts.pass !== undefined && r.denominator !== undefined
          ? `${r.counts.pass} of ${r.denominator} eligible cases passed.`
          : "The pass fraction is UNKNOWN because the pass count or the denominator was not reported."}{" "}
        INCONCLUSIVE, ERROR and SKIPPED cases stay in the denominator and are never counted as success.
      </p>
    </section>
  );
}

export function ReportView({ report, runId }: { report: Report; runId: string }) {
  const [filter, setFilter] = useState<Outcome | "ALL">("ALL");
  const cases = report.cases.filter((c) => filter === "ALL" || c.outcome === filter);
  const metricCols: ColumnDef<MetricRow, unknown>[] = [
    { id: "name", header: "Metric", accessorFn: (m) => m.name },
    { id: "value", header: "Value", cell: ({ row }) => cell(row.original.value) },
    { id: "num", header: "Numerator", cell: ({ row }) => cell(row.original.numerator) },
    { id: "den", header: "Denominator", cell: ({ row }) => cell(row.original.denominator) },
    { id: "inc", header: "Inconclusive", cell: ({ row }) => cell(row.original.inconclusive) },
    { id: "err", header: "Errors", cell: ({ row }) => cell(row.original.errors) },
    { id: "n", header: "Samples", cell: ({ row }) => cell(row.original.samples) },
  ];
  const caseCols: ColumnDef<CaseRow, unknown>[] = [
    { id: "id", header: "Case", cell: ({ row }) => <span className="mono">{row.original.id}</span> },
    { id: "category", header: "Category", accessorFn: (c) => c.category ?? "UNKNOWN" },
    { id: "split", header: "Split", accessorFn: (c) => c.split ?? "UNKNOWN" },
    { id: "outcome", header: "Outcome", accessorFn: (c) => c.outcome, cell: ({ row }) => <ResultBadge outcome={row.original.outcome} /> },
  ];
  const failures = report.cases.filter((c) => c.outcome === "FAIL");
  return (
    <div className="space-y-6">
      <section aria-label="Evaluation verdict" className="console-card flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">Evaluation verdict</h2>
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-sm text-muted">{report.kind ?? "UNKNOWN"}</span>
          {report.state && toOutcome(report.state) === "UNKNOWN" && report.state !== "UNKNOWN"
            ? <span className="console-badge rounded-full border px-2.5 text-xs">{report.state}</span>
            : <ResultBadge outcome={toOutcome(report.state)} />}
        </div>
      </section>
      <Counts r={report} />
      <ActivationPanel report={report} runId={runId} />
      <TechnicalDetails label="Evaluation ID and evidence hashes">
        <KeyValue items={[
          { label: "Run ID", value: runId, mono: true },
          ...Object.entries(report.hashes).map(([k, v]) => ({ label: k, value: v, mono: true })),
        ]} />
      </TechnicalDetails>

      <section aria-labelledby="rep-metrics-h">
        <h3 id="rep-metrics-h" className="mb-2 font-semibold">
          Measured outcomes
        </h3>
        <DataTable columns={metricCols} data={report.metrics} caption="Metrics with numerator, denominator and sample count" emptyTitle="No metrics reported" emptyReason="The report contains no metric entries." />
      </section>

      <section aria-labelledby="rep-cases-h">
        <h3 id="rep-cases-h" className="mb-2 font-semibold">
          Cases
        </h3>
        <label htmlFor="case-filter" className="mr-2 text-sm">
          Outcome
        </label>
        <select id="case-filter" value={filter} onChange={(e) => setFilter(e.target.value as Outcome | "ALL")} className="mb-2 min-h-8 rounded-md border border-line bg-surface px-2">
          {["ALL", "PASS", "FAIL", "INCONCLUSIVE", "ERROR", "SKIPPED", "UNKNOWN"].map((o) => (
            <option key={o}>{o}</option>
          ))}
        </select>
        <DataTable columns={caseCols} data={cases} caption="Per-case outcomes" getRowId={(c) => c.id} emptyTitle="No cases" emptyReason="No case matches this filter or the report lists none." />
      </section>

      <section aria-labelledby="rep-diff-h">
        <h3 id="rep-diff-h" className="mb-2 font-semibold">
          Failure diff
        </h3>
        {failures.length === 0 ? (
          <EmptyState title="No failed cases" reason="Inconclusive and error cases are listed above and are not failures or passes." />
        ) : (
          <ul className="space-y-2">
            {failures.map((c) => (
              <li key={c.id} className="rounded-md border border-line p-2">
                <span className="mono">{c.id}</span>
                <div className="grid gap-2 md:grid-cols-2">
                  <div>
                    <div className="text-xs text-muted">Expected</div>
                    <pre className="mono whitespace-pre-wrap text-sm">{c.expected ?? "UNKNOWN or redacted"}</pre>
                  </div>
                  <div>
                    <div className="text-xs text-muted">Actual</div>
                    <pre className="mono whitespace-pre-wrap text-sm">{c.actual ?? "UNKNOWN"}</pre>
                  </div>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="rep-base-h">
        <h3 id="rep-base-h" className="mb-2 font-semibold">
          Baseline comparison
        </h3>
        <p className="text-sm text-muted">The baseline may itself be wrong. A difference from the baseline is not proof of correctness.</p>
        {Object.keys(report.baseline).length === 0 ? <p>UNKNOWN. No baseline comparison was reported.</p> : <KeyValue items={Object.entries(report.baseline).map(([k, v]) => ({ label: k, value: v }))} />}
      </section>

      <section aria-labelledby="rep-env-h">
        <h3 id="rep-env-h" className="mb-2 font-semibold">
          Environment and evidence provenance
        </h3>
        {Object.keys(report.environment).length === 0 ? <p>UNKNOWN. No environment was reported.</p> : <KeyValue items={Object.entries(report.environment).map(([k, v]) => ({ label: k, value: v }))} />}
      </section>

      <section aria-labelledby="rep-nt-h">
        <h3 id="rep-nt-h" className="mb-2 font-semibold">
          What was not tested
        </h3>
        {report.notTested.length === 0 ? <p>UNKNOWN. The report did not list untested areas.</p> : <ul className="ml-5 list-disc">{report.notTested.map((t) => <li key={t}>{t}</li>)}</ul>}
        <h3 className="mt-3 mb-2 font-semibold">Known limitations</h3>
        {report.limitations.length === 0 ? <p>UNKNOWN. The report did not list limitations.</p> : <ul className="ml-5 list-disc">{report.limitations.map((t) => <li key={t}>{t}</li>)}</ul>}
      </section>

    </div>
  );
}

export function ReportTab({ runId, onSelectRun }: { runId: string | undefined; onSelectRun: (id: string) => void }) {
  const [draft, setDraft] = useState(runId ?? "");
  const q = useApiQuery({
    key: ["GET", "/v1/eval-runs/{id}", runId],
    enabled: runId !== undefined,
    fetcher: (client, signal) => client.GET("/v1/eval-runs/{id}", { params: { path: { id: runId ?? "" } }, signal }),
  });
  return (
    <div className="space-y-4">
      <form
        className="flex items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (draft.trim()) onSelectRun(draft.trim());
        }}
      >
        <div>
          <label htmlFor="run-id" className="block text-sm">
            Evaluation run ID
          </label>
          <input id="run-id" value={draft} onChange={(e) => setDraft(e.target.value)} className="mono min-h-8 w-80 max-w-full rounded-md border border-line bg-surface px-2" />
        </div>
        <button type="submit" className="min-h-8 rounded-md border border-line px-3">
          Load report
        </button>
      </form>
      {runId === undefined ? (
        <EmptyState title="No report selected" reason="There is no list of reports. Open a run from the Runs tab or enter a run ID." />
      ) : (
        <Gate query={q} endpoint="GET /v1/eval-runs/{id}" label="report">
          {(data) => <ReportView report={parseReport(data)} runId={runId} />}
        </Gate>
      )}
    </div>
  );
}
