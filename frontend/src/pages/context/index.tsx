import { useState, type ReactNode } from "react";
import { useParams } from "react-router";
import { useApiQuery } from "../../api/hooks";
import { KeyValue } from "../../components/KeyValue";
import { PageHeader } from "../../components/PageHeader";
import { ShadowComparisonPanel } from "../runs/ShadowComparisonPanel";
import { RunPicker } from "../runs/RunPicker";
import { artifactDownloadHref, QueryBoundary, Time } from "../runs/runModel";
import { type ContextBuild, type CountValue, type NoteRow, parseContext } from "./contextModel";

const nf = new Intl.NumberFormat("en-US");

/** A known number, or UNKNOWN. Never 0 for a missing value (UI-112). */
function Tokens({ v }: { v: CountValue | undefined }) {
  if (!v || v.state === "UNKNOWN" || v.value === null) return <span className="text-muted">UNKNOWN</span>;
  return (
    <span>
      <span className="mono">{nf.format(v.value)}</span> <span className="text-xs text-muted">({v.state === "ACTUAL" ? "actual" : "estimated"})</span>
    </span>
  );
}
const Known = ({ n }: { n: number | undefined }) => (n === undefined ? <span className="text-muted">UNKNOWN</span> : <span className="mono">{nf.format(n)}</span>);

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mb-6" aria-label={title}>
      <h2 className="mb-2 text-base font-semibold">{title}</h2>
      {children}
    </section>
  );
}

function NoteList({ rows, none }: { rows: NoteRow[]; none: string }) {
  if (rows.length === 0) return <p className="text-muted">{none}</p>;
  return (
    <ul className="grid gap-1 text-sm">
      {rows.map((n, i) => (
        <li key={i}>
          {n.label}
          {n.detail ? <span className="text-muted">: {n.detail}</span> : null}
        </li>
      ))}
    </ul>
  );
}

function BudgetBar({ build }: { build: ContextBuild }) {
  const known = build.buckets.filter((b) => b.allocated !== undefined);
  const total = build.contextLimit ?? known.reduce((s, b) => s + (b.allocated ?? 0), 0);
  const all = build.buckets.length > 0 && known.length === build.buckets.length && total > 0;
  return (
    <div>
      {all ? (
        <div aria-hidden="true" className="mb-3 flex h-4 overflow-hidden rounded-md border border-line">
          {known.map((b, i) => (
            <div key={b.bucket} title={b.bucket} style={{ width: `${((b.allocated ?? 0) / total) * 100}%`, opacity: 0.35 + ((i % 5) * 0.13) }} className="bg-focus" />
          ))}
        </div>
      ) : null}
      {build.buckets.length === 0 ? (
        <p className="text-muted">The server did not report a budget allocation. Composition is UNKNOWN.</p>
      ) : (
        <table className="w-full text-left text-sm">
          <caption className="sr-only">Token budget by section</caption>
          <thead>
            <tr>
              <th scope="col" className="py-1">Section</th>
              <th scope="col" className="py-1">Allocated tokens</th>
              <th scope="col" className="py-1">Used tokens</th>
            </tr>
          </thead>
          <tbody>
            {build.buckets.map((b) => (
              <tr key={b.bucket} className="border-t border-line">
                <th scope="row" className="py-1 font-normal">{b.bucket}</th>
                <td><Known n={b.allocated} /></td>
                <td><Tokens v={b.used} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function BuildView({ build }: { build: ContextBuild }) {
  return (
    <>
      <Section title="Budget composition">
        <KeyValue
          className="mb-3"
          items={[
            { label: "Context limit (tokens)", value: build.contextLimit === undefined ? undefined : <Known n={build.contextLimit} /> },
            { label: "Reserved for output (tokens)", value: build.outputReserve === undefined ? undefined : <Known n={build.outputReserve} /> },
            { label: "Safety margin (tokens)", value: build.safetyMargin === undefined ? undefined : <Known n={build.safetyMargin} /> },
          ]}
        />
        <BudgetBar build={build} />
      </Section>
      <Section title="Estimated and actual tokens">
        <KeyValue
          items={[
            { label: "Input, estimated", value: <Tokens v={build.estimatedInput} /> },
            { label: "Input, actual", value: <Tokens v={build.actualInput} /> },
            { label: "Output, estimated", value: <Tokens v={build.estimatedOutput} /> },
            { label: "Output, actual", value: <Tokens v={build.actualOutput} /> },
          ]}
        />
        {build.modelCalls?.length ? (
          <table className="mt-3 w-full text-left text-sm">
            <caption className="text-left font-semibold">Token usage by model call</caption>
            <thead><tr>
              <th scope="col">Call</th><th scope="col">Outcome</th>
              <th scope="col">Input</th><th scope="col">Output</th>
            </tr></thead>
            <tbody>{build.modelCalls.map((call) => (
              <tr key={call.id}>
                <th scope="row" className="break-all font-normal">{call.id}</th>
                <td>{call.outcome}{call.failureCode ? ` (${call.failureCode})` : ""}</td>
                <td><Tokens v={call.input} /></td><td><Tokens v={call.output} /></td>
              </tr>
            ))}</tbody>
          </table>
        ) : null}
        <p className="mt-2 text-sm text-muted">
          {build.baseline.measured && build.baseline.reduction
            ? `Reduction versus the measured baseline: ${build.baseline.reduction}. Baseline definition: ${build.baseline.definition ?? "UNKNOWN"}.`
            : "Reduction versus baseline: Not measured."}
        </p>
      </Section>
      <Section title="Allowed capabilities">
        {build.capabilities.length === 0 ? <p className="text-muted">No capabilities reported.</p> : <ul className="mono text-sm">{build.capabilities.map((c) => <li key={c}>{c}</li>)}</ul>}
      </Section>
      <Section title="Fact revisions and provenance">
        {build.facts.length === 0 ? (
          <p className="text-muted">No fact revisions reported.</p>
        ) : (
          <table className="w-full text-left text-sm">
            <caption className="sr-only">Fact revisions</caption>
            <thead>
              <tr>
                <th scope="col">Fact</th>
                <th scope="col">Revision</th>
                <th scope="col">Provenance</th>
                <th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              {build.facts.map((f, i) => (
                <tr key={`${f.key}-${i}`} className="border-t border-line">
                  <th scope="row" className="font-normal">{f.key}</th>
                  <td className="mono">{f.revision ?? "UNKNOWN"}</td>
                  <td>
                    {f.artifactId ? (
                      <a className="underline" href={artifactDownloadHref(f.artifactId)}>
                        {f.provenance ?? "Open artifact"}
                      </a>
                    ) : (
                      (f.provenance ?? "UNKNOWN")
                    )}
                  </td>
                  <td>{f.superseded === undefined ? "UNKNOWN" : f.superseded ? "Superseded" : "Current"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Section>
      <Section title="Dependency vector">
        {build.envelopeHash || build.dependencyHash ? <KeyValue className="mb-3" items={[
          { label: "Envelope SHA-256", value: build.envelopeHash, mono: true },
          { label: "Dependency vector SHA-256", value: build.dependencyHash, mono: true },
        ]} /> : null}
        {build.dependencyVector.length === 0 ? <p className="text-muted">No dependency vector reported.</p> : <KeyValue items={build.dependencyVector.map((d) => ({ label: d.key, value: d.value, mono: true }))} />}
      </Section>
      <Section title="Provenance entries"><NoteList rows={build.provenance} none="No provenance entries reported." /></Section>
      <Section title="Retrieval decisions"><NoteList rows={build.retrieval} none="No retrieval decisions reported." /></Section>
      <Section title="Compaction decisions"><NoteList rows={build.compaction} none="No compaction decisions reported." /></Section>
      <Section title="Sanitization counters">
        {build.sanitization.length === 0 ? <p className="text-muted">No sanitization counters reported.</p> : <KeyValue items={build.sanitization.map((d) => ({ label: d.key, value: d.value, mono: true }))} />}
      </Section>
      <Section title="Truncation"><NoteList rows={build.truncation} none="No truncation reported." /></Section>
      <Section title="Stale invalidation"><NoteList rows={build.invalidations} none="No invalidations reported." /></Section>
    </>
  );
}

function Inspector({ runId }: { runId: string }) {
  const [selected, setSelected] = useState<string | undefined>();
  const query = useApiQuery({
    key: ["GET", "/v1/runs/{id}/context", { id: runId }],
    fetcher: (client, signal) => client.GET("/v1/runs/{id}/context", { params: { path: { id: runId } }, signal }),
  });
  return (
    <>
      <PageHeader title="Context Inspector" description="Sanitized metadata of the context built for this run. No raw prompt is shown." breadcrumbs={[{ label: "Runs", to: "/runs" }, { label: runId, to: `/runs/${runId}` }, { label: "Context" }]} />
      <QueryBoundary query={query} endpoint="GET /v1/runs/{id}/context" label="Context">
        {(data) => {
          const builds = parseContext(data);
          if (builds.length === 0) {
            return (
              <>
                <p role="status" className="rounded-md border border-line p-4 text-muted">
                  No context has been built for this run yet. Token usage is unknown.
                </p>
                <ShadowComparisonPanel runId={runId} provenanceOnly />
              </>
            );
          }
          const build = builds.find((b) => b.id === selected) ?? builds[builds.length - 1]!;
          return (
            <>
              {builds.length > 1 ? (
                <label className="mb-4 grid max-w-md gap-1 text-sm">
                  Model call or step
                  <select className="min-h-8 rounded-md border border-line bg-surface px-2" value={build.id} onChange={(e) => setSelected(e.target.value)}>
                    {builds.map((b, i) => (
                      <option key={b.id} value={b.id}>
                        {`Build ${i + 1}${b.stepId ? `, step ${b.stepId}` : ""}`}
                      </option>
                    ))}
                  </select>
                </label>
              ) : null}
              <p className="mb-4 text-sm text-muted">
                Built <Time value={build.builtAt} />
              </p>
              <BuildView build={build} />
              <ShadowComparisonPanel runId={runId} provenanceOnly />
            </>
          );
        }}
      </QueryBoundary>
    </>
  );
}

export default function ContextPage() {
  const { id } = useParams();
  return id ? <Inspector runId={id} /> : <RunPicker title="Context Inspector" description="Choose a run to inspect the metadata of its built context." target="context" />;
}
