import { secureContextText } from "../../api/errors";
import { useState } from "react";
import { useApiMutation, useApiQuery } from "../../api/hooks";
import { KeyValue } from "../../components/KeyValue";
import { UnavailableState } from "../../components/UnavailableState";
import { newKey, rec, str } from "./lib";

export function AuditTab() {
  const [format, setFormat] = useState<"ndjson" | "csv">("ndjson");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [eventType, setEventType] = useState("");
  const [rangeError, setRangeError] = useState<string | undefined>();
  const [exportId, setExportId] = useState<string | undefined>();

  const request = useApiMutation({
    mutator: (client, v: { from: string; to: string }) =>
      client.POST("/v1/audit/exports", {
        params: { header: { "Idempotency-Key": newKey() } },
        body: {
          format,
          filter: {
            from: v.from,
            to: v.to,
            ...(eventType.trim() ? { event_type: eventType.trim() } : {}),
          },
        },
      }),
    onSuccess: (d) => setExportId(str(rec(d)?.id)),
  });
  const status = useApiQuery({
    key: ["GET", "/v1/audit/exports/{id}", exportId],
    enabled: exportId !== undefined,
    fetcher: (client, signal) => client.GET("/v1/audit/exports/{id}", { params: { path: { id: exportId ?? "" } }, signal }),
  });

  const accepted = request.data ? rec(request.data) : undefined;
  const state = str(rec(status.data)?.state) ?? str(accepted?.state);

  return (
    <div className="max-w-xl space-y-4">
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          request.reset();
          setExportId(undefined);
          const f = from ? new Date(from) : undefined;
          const t = to ? new Date(to) : undefined;
          if (!f || !t || f.getTime() > t.getTime()) {
            setRangeError("Choose a From time that is not after the To time");
            return;
          }
          setRangeError(undefined);
          request.mutate({ from: f.toISOString(), to: t.toISOString() });
        }}
      >
        <div>
          <label htmlFor="exp-format" className="block text-sm">
            Format
          </label>
          <select id="exp-format" value={format} onChange={(e) => setFormat(e.target.value as "ndjson" | "csv")} className="min-h-8 rounded-md border border-line bg-surface px-2">
            <option value="ndjson">NDJSON</option>
            <option value="csv">CSV</option>
          </select>
        </div>
        <div>
          <label htmlFor="exp-from" className="block text-sm">
            From (required)
          </label>
          <input id="exp-from" type="datetime-local" value={from} onChange={(e) => setFrom(e.target.value)} className="min-h-8 rounded-md border border-line bg-surface px-2" />
        </div>
        <div>
          <label htmlFor="exp-to" className="block text-sm">
            To (required)
          </label>
          <input id="exp-to" type="datetime-local" value={to} onChange={(e) => setTo(e.target.value)} className="min-h-8 rounded-md border border-line bg-surface px-2" />
        </div>
        <div>
          <label htmlFor="exp-type" className="block text-sm">
            Event type (optional)
          </label>
          <input id="exp-type" value={eventType} onChange={(e) => setEventType(e.target.value)} className="min-h-8 w-full rounded-md border border-line bg-surface px-2" />
        </div>
        {rangeError ? (
          <p role="alert" className="text-danger">
            {rangeError}
          </p>
        ) : null}
        <button type="submit" disabled={request.isPending} className="min-h-8 rounded-md border border-focus px-3 font-semibold disabled:opacity-50">
          Request export
        </button>
      </form>

      {request.isError ? (
        request.error.display.kind === "unavailable" || request.error.display.status === 501 || (request.error.display.status === 404 && request.error.display.code === undefined) ? (
          <UnavailableState endpoint="POST /v1/audit/exports" error={request.error.display} />
        ) : (
          <p role="alert" className="text-danger">
            {secureContextText(request.error.display) ?? (request.error.display.kind === "forbidden" ? "You do not have permission to export the audit log." : "The export was not requested.")}
            {request.error.display.requestId ? ` Request ID: ${request.error.display.requestId}` : ""}
          </p>
        )
      ) : null}
      {accepted ? (
        <section aria-labelledby="exp-status-h" className="rounded-md border border-line p-4">
          <h2 id="exp-status-h" className="font-semibold">
            Export request
          </h2>
          <p role="status" className="text-sm">
            Accepted for processing. It is not complete until the state is READY.
          </p>
          <KeyValue items={[{ label: "Export ID", value: str(accepted.id), mono: true }, { label: "State", value: state }]} />
          {exportId ? (
            <button type="button" className="mt-2 min-h-8 rounded-md border border-line px-3" onClick={() => void status.refetch()}>
              Check status
            </button>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}
