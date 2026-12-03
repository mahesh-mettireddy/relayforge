import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Tooltip, XAxis, YAxis } from "recharts";
import { useApiQuery } from "../../api/hooks";
import { Link } from "react-router";
import { EmptyState, ErrorState, ForbiddenState, LoadingState } from "../../components/PageState";
import { PageHeader } from "../../components/PageHeader";
import { UnavailableState } from "../../components/UnavailableState";
import { useSession } from "../../session/SessionProvider";
import { parseHealthDetail, parseOperations, scalarRows, str, rec, toHealthState, type HealthState, type OpsMetric } from "./lib";

const WINDOWS = ["1h", "6h", "24h", "7d"] as const;

const HEALTH_TEXT: Record<HealthState, string> = { healthy: "Healthy", degraded: "Degraded", unavailable: "Unavailable", unknown: "Unknown" };
const HEALTH_CLASS: Record<HealthState, string> = {
  healthy: "text-success border-success",
  degraded: "text-waiting border-waiting border-dashed",
  unavailable: "text-danger border-danger border-double border-4",
  unknown: "text-neutral border-neutral border-dotted border-2",
};

export function HealthBadge({ state }: { state: HealthState }) {
  return (
    <span data-health={state} className={`inline-flex min-h-6 items-center rounded-md border px-2 text-xs font-medium ${HEALTH_CLASS[state]}`}>
      {HEALTH_TEXT[state]}
    </span>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  const id = `ops-${title.toLowerCase().replace(/\W+/g, "-")}`;
  return (
    <section aria-labelledby={id} className="mt-6">
      <h2 id={id} className="mb-2 text-lg font-semibold">
        {title}
      </h2>
      {children}
    </section>
  );
}

function Table({ caption, columns, rows }: { caption: string; columns: string[]; rows: Record<string, string>[] }) {
  return (
    <div className="overflow-x-auto rounded-md border border-line">
      <table className="w-full text-left text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead className="bg-raised">
          <tr>
            {columns.map((c) => (
              <th key={c} scope="col" className="px-3 py-2 font-semibold">
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className="border-t border-line">
              {columns.map((c) => {
                const v = r[c];
                const health = c === "state" || c === "status" ? toHealthState(v) : undefined;
                return (
                  <td key={c} className="px-3 py-2">
                    {v === undefined ? <span className="text-muted">UNKNOWN</span> : health && v !== undefined && health !== "unknown" ? <HealthBadge state={health} /> : v}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** A projected structure from GET /v1/operations. Missing means UNKNOWN, an empty list means the API reported nothing. */
function Projected({ title, value }: { title: string; value: unknown }) {
  const view = scalarRows(value);
  return (
    <Section title={title}>
      {value === undefined || value === null || !view ? (
        <p className="text-muted">UNKNOWN. The API did not report this.</p>
      ) : view.rows.length === 0 ? (
        <EmptyState title={`No ${title.toLowerCase()} reported`} reason="The API returned an empty set. This is not a measurement of health." />
      ) : (
        <Table caption={title} columns={view.columns} rows={view.rows} />
      )}
    </Section>
  );
}

function MetricsSection({ metrics, window, sampleCount }: { metrics: OpsMetric[]; window: string | undefined; sampleCount: number | undefined }) {
  const measured = metrics.filter((m): m is OpsMetric & { value: number } => m.state === "MEASURED" && typeof m.value === "number");
  const unit = measured[0]?.unit;
  const chartable = unit ? measured.filter((m) => m.unit === unit) : [];
  return (
    <Section title="Measured metrics">
      <p className="text-sm text-muted">
        Window: {window ?? "UNKNOWN"}. Sample size: {sampleCount === undefined ? "UNKNOWN" : sampleCount}. Nothing here is an SLO or an availability claim.
      </p>
      {metrics.length === 0 ? (
        <EmptyState title="No metrics reported" reason="The API returned no metrics for this window." />
      ) : (
        <>
          <div className="mt-2 overflow-x-auto rounded-md border border-line">
            <table className="w-full text-left text-sm">
              <caption className="sr-only">Metrics with state, value and unit</caption>
              <thead className="bg-raised">
                <tr>
                  <th scope="col" className="px-3 py-2">Metric</th>
                  <th scope="col" className="px-3 py-2">State</th>
                  <th scope="col" className="px-3 py-2">Value</th>
                  <th scope="col" className="px-3 py-2">Unit</th>
                </tr>
              </thead>
              <tbody>
                {metrics.map((m) => (
                  <tr key={m.name} className="border-t border-line">
                    <th scope="row" className="px-3 py-2 font-normal">{m.name}</th>
                    <td className="px-3 py-2">{m.state}</td>
                    <td className="mono px-3 py-2">{m.state === "MEASURED" ? m.value : m.state}</td>
                    <td className="px-3 py-2">{m.unit ?? (m.state === "MEASURED" ? "UNKNOWN" : "")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {chartable.length >= 2 ? (
            <figure className="mt-4 overflow-x-auto">
              <figcaption className="text-sm text-muted">
                Measured values only, unit {unit}, window {window ?? "UNKNOWN"}, n={sampleCount ?? "UNKNOWN"}. The table above is the accessible alternative.
              </figcaption>
              <BarChart width={Math.max(320, chartable.length * 90)} height={220} data={chartable} aria-hidden="true">
                <CartesianGrid strokeDasharray="3 3" />
                <XAxis dataKey="name" />
                <YAxis />
                <Tooltip />
                <Bar dataKey="value" fill="currentColor" isAnimationActive={false} />
              </BarChart>
            </figure>
          ) : null}
        </>
      )}
    </Section>
  );
}

function HealthSection() {
  const { can } = useSession();
  const ready = useApiQuery({
    key: ["GET", "/health/ready"],
    fetcher: async (client, signal) => {
      const res = await client.GET("/health/ready", { signal });
      // The served route answers 503 with an ErrorEnvelope (code SERVICE_UNAVAILABLE), not a status body. A 503
      // from readiness is the answer "not ready", not an unavailable endpoint.
      if (res.response.status === 503) return { data: { status: "not_ready" } as unknown, response: new Response(null, { status: 200 }) };
      return res as { data?: unknown; error?: unknown; response: Response };
    },
  });
  const detailAllowed = can("ops:health_detail");
  const detail = useApiQuery({
    key: ["GET", "/health/detail"],
    enabled: detailAllowed,
    fetcher: (client, signal) => client.GET("/health/detail", { signal }),
  });
  const status = str(rec(ready.data)?.status);
  const components = parseHealthDetail(detail.data);
  return (
    <Section title="Service health">
      {ready.isPending ? (
        <LoadingState label="Loading readiness" />
      ) : ready.unavailable ? (
        <UnavailableState title="Readiness unavailable" endpoint="GET /health/ready" error={ready.displayError} onRetry={() => void ready.refetch()} />
      ) : ready.isError ? (
        <ErrorState requestId={ready.displayError?.requestId} onRetry={() => void ready.refetch()} />
      ) : (
        <p>
          Readiness:{" "}
          {status === "ready" ? <HealthBadge state="healthy" /> : status === "not_ready" ? <HealthBadge state="unavailable" /> : <HealthBadge state="unknown" />}
          <span className="ml-2 text-muted">{status === "ready" ? "Ready" : status === "not_ready" ? "Not ready" : "Unknown"}</span>
        </p>
      )}
      <h3 className="mt-4 font-semibold">Component detail</h3>
      {!detailAllowed ? (
        <p className="text-muted">Component detail needs the ops:health_detail permission.</p>
      ) : detail.isPending ? (
        <LoadingState label="Loading component health" />
      ) : detail.unavailable ? (
        <UnavailableState title="Component health unavailable" endpoint="GET /health/detail" error={detail.displayError} onRetry={() => void detail.refetch()} />
      ) : detail.displayError?.kind === "forbidden" ? (
        <ForbiddenState />
      ) : detail.isError ? (
        <ErrorState requestId={detail.displayError?.requestId} onRetry={() => void detail.refetch()} />
      ) : components.length === 0 ? (
        <EmptyState title="No components reported" reason="The API returned no component list." />
      ) : (
        <Table
          caption="Component health"
          columns={["name", "state", "checked_at"]}
          rows={components.map((c) => ({ name: c.name, state: c.state, ...(c.checkedAt ? { checked_at: c.checkedAt } : {}) }))}
        />
      )}
    </Section>
  );
}

export default function OperationsPage() {
  const { can } = useSession();
  const qc = useQueryClient();
  const [win, setWin] = useState<(typeof WINDOWS)[number]>("1h");
  const allowed = can("ops:read");
  const ops = useApiQuery({
    key: ["GET", "/v1/operations", { window: win }],
    enabled: allowed,
    fetcher: (client, signal) => client.GET("/v1/operations", { params: { query: { window: win } }, signal }),
  });
  const view = ops.data ? parseOperations(ops.data) : undefined;

  return (
    <>
      <PageHeader
        title="Operations"
        description="Measured health, queues, recovery and metrics. Unknown values are shown as unknown, never as zero."
        breadcrumbs={[{ label: "RelayForge", to: "/" }, { label: "Operations" }]}
        actions={
          <>
            <label className="flex items-center gap-2 text-sm">
              Window
              <select
                value={win}
                onChange={(e) => setWin(e.target.value as (typeof WINDOWS)[number])}
                className="min-h-8 rounded-md border border-line bg-surface px-2"
              >
                {WINDOWS.map((w) => (
                  <option key={w} value={w}>
                    {w}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              className="min-h-8 rounded-md border border-line px-3"
              onClick={() => {
                void qc.invalidateQueries();
              }}
            >
              Refresh
            </button>
          </>
        }
      />
      <HealthSection />
      {!allowed ? (
        <Section title="Operations metrics">
          <ForbiddenState />
        </Section>
      ) : ops.isPending ? (
        <Section title="Operations metrics">
          <LoadingState label="Loading operations" />
        </Section>
      ) : ops.unavailable ? (
        <Section title="Operations metrics">
          <UnavailableState endpoint="GET /v1/operations" error={ops.displayError} onRetry={() => void ops.refetch()} />
        </Section>
      ) : ops.displayError?.kind === "forbidden" ? (
        <Section title="Operations metrics">
          <ForbiddenState />
        </Section>
      ) : ops.isError || !view ? (
        <Section title="Operations metrics">
          <ErrorState requestId={ops.displayError?.requestId} onRetry={() => void ops.refetch()} />
        </Section>
      ) : (
        <>
          <MetricsSection metrics={view.metrics} window={view.window} sampleCount={view.sampleCount} />
          <Projected title="Queues" value={view.queues} />
          <Projected title="Circuit states" value={view.circuits} />
          <Projected title="Connector health" value={view.connectors} />
          <Projected title="Recovery status" value={view.recovery} />
          <Projected title="Observability freshness" value={view.freshness} />
          <Section title="Runbooks">
            <p>
              Incident and recovery guidance is in <Link className="underline" to="/docs?page=recovery-operations">Recovery and operational guidance</Link>.
            </p>
          </Section>
        </>
      )}
    </>
  );
}
