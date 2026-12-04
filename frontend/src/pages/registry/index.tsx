import type { ColumnDef } from "@tanstack/react-table";
import { useMemo, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";
import type { DisplayError } from "../../api/client";
import { useApiMutation } from "../../api/hooks";
import { objectField } from "../../api/operations";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DataTable } from "../../components/DataTable";
import { Drawer } from "../../components/Drawer";
import { TechnicalDetails } from "../../components/EvidenceSummary";
import { KeyValue } from "../../components/KeyValue";
import { PageHeader } from "../../components/PageHeader";
import { ForbiddenState } from "../../components/PageState";
import { Tabs } from "../../components/Tabs";
import { useSession } from "../../session/SessionProvider";
import {
  buttonCls,
  ChangeError,
  deep,
  dropSecrets,
  emptySecretRef,
  Field,
  fmtTime,
  inputCls,
  JsonView,
  ListFooter,
  looksLikeSecretConfig,
  newIdempotencyKey,
  parseJsonObjectField,
  primaryCls,
  QueryGate,
  quoted,
  rec,
  recs,
  SecretRefFields,
  secretRefBody,
  strList,
  text,
  TextBadge,
  useGetEtag,
  useInvalidate,
  useListQuery,
  validateSecretRef,
  type Rec,
  type SecretRefValue,
} from "../studio/kit";

const PROTOCOLS = ["SQL", "REST", "FILE", "MCP"] as const;
type Protocol = (typeof PROTOCOLS)[number];

const lifecycleOf = (c: Rec) => deep(c, ["effective_state"], ["lifecycle_state"], ["latest_revision", "lifecycle_state"], ["current_revision", "lifecycle_state"]);
const healthOf = (c: Rec) => deep(c, ["health", "health_state"], ["health_state"], ["latest_revision", "health_state"]);

/** Lifecycle and health are separate indicators (UI-88). Health is not proof of semantic readiness. */
function LifecycleBadge({ state }: { state: string | undefined }) {
  if (!state) return <TextBadge label="Lifecycle UNKNOWN" />;
  const tone = state === "VALIDATED" || state === "SHADOW_READY" ? "good" : state === "FAILED" || state === "REVOKED" || state === "STALE" ? "bad" : "neutral";
  return <TextBadge label={`Lifecycle ${state}`} tone={tone} />;
}
function HealthBadge({ state }: { state: string | undefined }) {
  const label = state ? state.toLowerCase() : "unknown";
  const tone = label === "healthy" ? "good" : label === "degraded" ? "warn" : label === "unavailable" ? "bad" : "neutral";
  return <TextBadge label={`Health ${label}`} tone={tone} title="Health is not proof of semantic readiness" />;
}
/** READ capabilities cannot change external systems. WRITE capabilities can, and need approval policy. */
function EffectBadge({ effect }: { effect: string | undefined }) {
  if (effect === "READ") return <TextBadge label="READ (read-only)" tone="good" />;
  if (effect === "WRITE") return <TextBadge label="WRITE (changes external systems)" tone="warn" />;
  return <TextBadge label="Effect UNKNOWN" />;
}

function ConnectorTable({ protocol }: { protocol: (typeof PROTOCOLS)[number] }) {
  const navigate = useNavigate();
  const { q, cur } = useListQuery("/v1/connectors", { extra: { protocol } });
  const columns = useMemo<ColumnDef<Rec, unknown>[]>(
    () => [
      {
        id: "name",
        header: "Name",
        accessorFn: (r) => text(r, "name") ?? text(r, "id"),
        cell: ({ row }) => (
          <Link className="font-medium underline" to={`/connectors/${text(row.original, "id") ?? ""}`}>
            {text(row.original, "name") ?? text(row.original, "id") ?? "UNKNOWN"}
          </Link>
        ),
      },
      { id: "protocol", header: "Protocol", accessorFn: (r) => text(r, "protocol") },
      { id: "lifecycle", header: "Lifecycle", accessorFn: (r) => lifecycleOf(r), cell: ({ row }) => <LifecycleBadge state={lifecycleOf(row.original)} /> },
      { id: "health", header: "Health", accessorFn: (r) => healthOf(r), cell: ({ row }) => <HealthBadge state={healthOf(row.original)} /> },
      { id: "revision", header: "Revision", accessorFn: (r) => deep(r, ["latest_revision", "revision_no"], ["current_revision", "revision_no"], ["revision_no"]) },
    ],
    [],
  );
  return (
    <QueryGate q={q} endpoint="GET /v1/connectors" title={`${protocol} connectors`}>
      {(page) => {
        const items = recs(page.items).filter((c) => !text(c, "protocol") || text(c, "protocol") === protocol);
        return (
          <>
            <DataTable
              columns={columns}
              data={items}
              caption={`${protocol} connectors`}
              getRowId={(r) => text(r, "id") ?? JSON.stringify(r)}
              onRowActivate={(r) => text(r, "id") && void navigate(`/connectors/${text(r, "id")}`)}
              emptyTitle={protocol === "MCP" ? "Not available in this release" : `No ${protocol} connectors`}
              emptyReason={protocol === "MCP" ? "No MCP connector is reported by the server. None is shown as enabled." : "The server returned no connectors for this protocol."}
            />
            <ListFooter cur={cur} next={page.next_cursor} />
          </>
        );
      }}
    </QueryGate>
  );
}

interface FormState {
  name: string;
  protocol: Protocol;
  config: string;
  scopes: string;
  read: SecretRefValue;
  write: SecretRefValue;
}
const blank: FormState = { name: "", protocol: "REST", config: "{}", scopes: "", read: emptySecretRef, write: emptySecretRef };

/** Register a connector or add a configuration revision. Secret REFERENCES only: no field accepts a secret value. */
function ConnectorForm({ mode, initial, submitting, error, onSubmit, onCancel }: { mode: "register" | "revise"; initial?: Partial<FormState>; submitting: boolean; error: DisplayError | undefined; onSubmit: (v: { name: string; protocol: Protocol; config: unknown; scopes: string[]; read: SecretRefValue; write: SecretRefValue }) => void; onCancel: () => void }) {
  const [s, setS] = useState<FormState>({ ...blank, ...initial });
  const [errors, setErrors] = useState<Record<string, string | undefined>>({});
  function submit(e: FormEvent) {
    e.preventDefault();
    const cfg = parseJsonObjectField(s.config);
    const next: Record<string, string | undefined> = {
      name: mode === "register" && (!s.name.trim() || s.name.length > 120) ? "Name is required (up to 120 characters)" : undefined,
      config: cfg.error ?? (cfg.value !== undefined && looksLikeSecretConfig(cfg.value) ? "Configuration must not contain secret values. Use the secret reference fields." : undefined),
      read: validateSecretRef(s.read, true),
      write: validateSecretRef(s.write, false),
      scopes: /(^|\n)\s*(javascript|data|file):/i.test(s.scopes) ? "Network scopes must be host names or https URLs" : undefined,
    };
    setErrors(next);
    if (Object.values(next).some(Boolean)) return;
    onSubmit({ name: s.name.trim(), protocol: s.protocol, config: cfg.value, scopes: s.scopes.split("\n").map((x) => x.trim()).filter(Boolean), read: s.read, write: s.write });
  }
  return (
    <form onSubmit={submit} noValidate aria-label={mode === "register" ? "Register connector" : "New configuration revision"}>
      {mode === "register" ? (
        <>
          <Field id="cn-name" label="Name" error={errors.name}>
            <input id="cn-name" className={inputCls} value={s.name} maxLength={120} onChange={(e) => setS({ ...s, name: e.target.value })} />
          </Field>
          <Field id="cn-protocol" label="Protocol">
            <select id="cn-protocol" className={inputCls} value={s.protocol} onChange={(e) => setS({ ...s, protocol: PROTOCOLS.find((p) => p === e.target.value) ?? s.protocol })}>
              {PROTOCOLS.map((p) => (
                <option key={p}>{p}</option>
              ))}
            </select>
          </Field>
        </>
      ) : null}
      <Field id="cn-config" label="Safe configuration (JSON)" hint="Host names, schemas and options only. Credentials are not accepted here." error={errors.config}>
        <textarea id="cn-config" className={`${inputCls} mono`} rows={5} value={s.config} onChange={(e) => setS({ ...s, config: e.target.value })} aria-describedby="cn-config-hint" />
      </Field>
      <Field id="cn-scopes" label="Network scopes (one per line)" error={errors.scopes}>
        <textarea id="cn-scopes" className={`${inputCls} mono`} rows={3} value={s.scopes} onChange={(e) => setS({ ...s, scopes: e.target.value })} />
      </Field>
      <SecretRefFields id="cn-read" label="Read credential reference" value={s.read} required onChange={(read) => setS({ ...s, read })} error={errors.read} />
      <SecretRefFields id="cn-write" label="Write credential reference (only for connectors with write capability)" value={s.write} required={false} onChange={(write) => setS({ ...s, write })} error={errors.write} />
      <p className="mb-3 text-sm text-muted">A new connector or revision starts as REGISTERED. It is not enabled until it is validated and activated.</p>
      <ChangeError error={error} />
      <div className="mt-3 flex gap-2">
        <button type="submit" className={primaryCls} disabled={submitting}>
          {mode === "register" ? "Register connector" : "Create revision"}
        </button>
        <button type="button" className={buttonCls} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function RegisterConnector({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate();
  const invalidate = useInvalidate();
  const [error, setError] = useState<DisplayError | undefined>();
  const key = useMemo(() => newIdempotencyKey(), []);
  const m = useApiMutation<unknown, Parameters<Parameters<typeof ConnectorForm>[0]["onSubmit"]>[0]>({
    mutator: (c, v, signal) =>
      c.POST("/v1/connectors", {
        params: { header: { "Idempotency-Key": key } },
        body: { name: v.name, protocol: v.protocol, config: objectField(v.config), read_secret_ref: secretRefBody(v.read), ...(v.write.ref ? { write_secret_ref: secretRefBody(v.write) } : {}), network_scopes: v.scopes },
        signal,
      }),
  });
  return (
    <ConnectorForm
      mode="register"
      submitting={m.isPending}
      error={error}
      onCancel={onClose}
      onSubmit={(v) => {
        setError(undefined);
        m.mutate(v, {
          onSuccess: async (created) => {
            await invalidate("/v1/connectors");
            const id = text(rec(created), "id");
            onClose();
            if (id) void navigate(`/connectors/${id}`);
          },
          onError: (e) => setError(e.display),
        });
      }}
    />
  );
}

function ConnectorDetail({ id }: { id: string }) {
  const { can } = useSession();
  const invalidate = useInvalidate();
  const q = useGetEtag<Rec>("/v1/connectors/{id}", { id }, can("connector:read"));
  const caps = useListQuery("/v1/capabilities", { extra: { connector_id: id }, enabled: can("capability:read") });
  const [reviseOpen, setReviseOpen] = useState(false);
  const [error, setError] = useState<DisplayError | undefined>();
  const [notice, setNotice] = useState<string | null>(null);
  const [revoking, setRevoking] = useState<Rec | null>(null);
  const [reason, setReason] = useState("");

  const revise = useApiMutation<unknown, { v: Parameters<Parameters<typeof ConnectorForm>[0]["onSubmit"]>[0]; ifMatch: string; base: number }>({
    mutator: (c, { v, ifMatch, base }, signal) =>
      c.POST("/v1/connectors/{id}/revisions", {
        params: { path: { id }, header: { "Idempotency-Key": newIdempotencyKey(), "If-Match": ifMatch } },
        body: { config: objectField(v.config), read_secret_ref: secretRefBody(v.read), ...(v.write.ref ? { write_secret_ref: secretRefBody(v.write) } : {}), network_scopes: v.scopes, base_revision_no: base },
        signal,
      }),
  });
  const validate = useApiMutation<unknown, string>({
    mutator: (c, revisionId, signal) =>
      c.POST("/v1/connectors/{id}/validate", { params: { path: { id }, header: { "Idempotency-Key": newIdempotencyKey() } }, body: { revision_id: revisionId }, signal }),
  });
  const revoke = useApiMutation<unknown, { revisionId: string; ifMatch: string; reason: string }>({
    mutator: (c, v, signal) =>
      c.POST("/v1/connectors/{id}/revisions/{revision_id}/revoke", {
        params: { path: { id, revision_id: v.revisionId }, header: { "Idempotency-Key": newIdempotencyKey(), "If-Match": v.ifMatch } },
        body: { reason: v.reason },
        signal,
      }),
  });

  if (!can("connector:read")) return <ForbiddenState />;
  return (
    <QueryGate q={q} endpoint={`GET /v1/connectors/${id}`} title="Connector">
      {({ body, etag }) => {
        const c = rec(body);
        const revisions = recs(c.revisions);
        const latest = c.latest_revision ? rec(c.latest_revision) : (revisions[0] ?? rec(c.current_revision));
        const latestId = text(latest, "id");
        const latestNo = Number(text(latest, "revision_no") ?? text(c, "revision_no") ?? NaN);
        const connectorRevision = etag ?? (text(c, "revision") ? quoted(text(c, "revision")!) : undefined);
        const health = rec(c.health);
        const validation = rec(c.latest_validation ?? c.validation_summary ?? c.validation);
        const checks = recs(validation.checks);
        const notTested = Array.isArray(validation.not_tested) ? validation.not_tested : [];
        const writable = can("connector:write");
        const reviseBlock = !writable ? "Your role does not include connector:write." : !connectorRevision ? "The server did not report the connector revision, so a change cannot be checked." : Number.isNaN(latestNo) ? "The latest revision number is not reported." : null;
        return (
          <div>
            {notice ? (
              <p role="status" data-testid="registry-notice" className="mb-3 rounded-md border border-line p-2 text-sm">
                {notice}
              </p>
            ) : null}
            <p className="mb-3 flex flex-wrap items-center gap-2">
              <LifecycleBadge state={lifecycleOf(c) ?? deep(latest, ["lifecycle_state"])} />
              <HealthBadge state={deep(health, ["health_state"]) ?? healthOf(c)} />
              <TextBadge label={`Trust ${deep(latest, ["trust_state"]) ?? "UNKNOWN"}`} />
            </p>
            <Tabs
              label="Connector sections"
              items={[
                {
                  id: "overview",
                  label: "Overview",
                  content: (
                    <>
                      <KeyValue
                        items={[
                          { label: "Name", value: text(c, "name") },
                          { label: "Protocol", value: text(c, "protocol") },
                          { label: "Latest revision", value: Number.isNaN(latestNo) ? undefined : String(latestNo) },
                          { label: "Read credential reference", value: refLabel(c.read_secret_ref ?? latest.read_secret_ref), mono: true },
                          { label: "Write credential reference", value: refLabel(c.write_secret_ref ?? latest.write_secret_ref) ?? "None", mono: true },
                          { label: "Network scopes", value: strList(c.network_scopes ?? latest.network_scopes).join(", ") || undefined },
                        ]}
                      />
                      <div className="mt-4">
                        <TechnicalDetails label="Connector identifiers and safe configuration">
                          <KeyValue items={[
                            { label: "Connector ID", value: id, mono: true },
                            { label: "Config hash", value: deep(latest, ["config_hash"]) ?? deep(c, ["config_hash"]), mono: true },
                            { label: "Adapter fingerprint", value: deep(latest, ["adapter_fingerprint"]), mono: true },
                          ]} />
                          <JsonView value={c.config ?? latest.config ?? {}} label="Safe configuration" />
                        </TechnicalDetails>
                      </div>
                      <div className="mt-4 flex flex-wrap items-center gap-2">
                        <button type="button" className={buttonCls} disabled={reviseBlock !== null} onClick={() => setReviseOpen(true)}>
                          New configuration revision
                        </button>
                        {reviseBlock ? <span className="text-xs text-muted">{reviseBlock}</span> : null}
                      </div>
                    </>
                  ),
                },
                {
                  id: "capabilities",
                  label: "Capabilities",
                  content: (
                    <QueryGate q={caps.q} endpoint="GET /v1/capabilities" title="Capabilities">
                      {(page) => (
                        <>
                          <p className="mb-2 text-sm text-muted">Only allowed, scoped capabilities appear. Unconfigured capabilities are not listed. Enabling a capability has no endpoint in this release.</p>
                          <DataTable
                            caption="Capabilities"
                            data={recs(page.items)}
                            getRowId={(r) => text(r, "id") ?? JSON.stringify(r)}
                            emptyTitle="No capabilities visible"
                            emptyReason="The server reports no capabilities for this connector in your scope."
                            columns={[
                              { id: "key", header: "Capability", accessorFn: (r) => text(r, "capability_key") ?? text(r, "id") },
                              { id: "version", header: "Version", accessorFn: (r) => text(r, "capability_version") },
                              { id: "effect", header: "Effect", accessorFn: (r) => text(r, "effect_class"), cell: ({ row }) => <EffectBadge effect={text(row.original, "effect_class")} /> },
                              { id: "risk", header: "Risk", accessorFn: (r) => text(r, "risk_class") },
                              { id: "state", header: "Validation", accessorFn: (r) => deep(r, ["validation_state"], ["validation", "state"]) },
                            ]}
                          />
                          <ListFooter cur={caps.cur} next={page.next_cursor} />
                        </>
                      )}
                    </QueryGate>
                  ),
                },
                {
                  id: "validation",
                  label: "Validation evidence",
                  content: (
                    <>
                      <div className="mb-3 flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          className={buttonCls}
                          disabled={!can("connector:validate") || !latestId || validate.isPending}
                          onClick={() => {
                            setError(undefined);
                            validate.mutate(latestId!, {
                              onSuccess: async (r) => {
                                setNotice(`Validation accepted${text(rec(r), "validation_id") ? ` (${text(rec(r), "validation_id")})` : ""}. The result is not known yet. Refresh to read the observed outcome.`);
                                await invalidate("/v1/connectors/{id}");
                              },
                              onError: (e) => setError(e.display),
                            });
                          }}
                        >
                          Validate latest revision
                        </button>
                        <button type="button" className={buttonCls} onClick={() => void q.refetch()}>
                          Refresh evidence
                        </button>
                        {!can("connector:validate") ? <span className="text-xs text-muted">Your role does not include connector:validate.</span> : null}
                      </div>
                      <KeyValue items={[{ label: "Outcome", value: deep(validation, ["outcome"], ["status"]) ?? "NOT OBSERVED" }, { label: "Validated at", value: fmtTime(deep(validation, ["finished_at"], ["validated_at"]) ?? deep(latest, ["validated_at"])) }]} />
                      <h3 className="mt-4 font-semibold">Tested</h3>
                      {checks.length === 0 ? <p className="text-sm text-muted">No checks reported.</p> : (
                        <ul className="text-sm">
                          {checks.map((k, i) => (
                            <li key={i}>
                              {text(k, "name") ?? text(k, "check") ?? "check"}: {text(k, "result") ?? text(k, "outcome") ?? "UNKNOWN"}
                            </li>
                          ))}
                        </ul>
                      )}
                      <h3 className="mt-4 font-semibold">Not tested</h3>
                      {notTested.length === 0 ? <p className="text-sm text-muted">The server reported no untested items. This is not a statement that everything was tested.</p> : (
                        <ul className="text-sm">
                          {notTested.map((n, i) => (
                            <li key={i}>{typeof n === "string" ? n : (text(rec(n), "name") ?? JSON.stringify(redactNote(n)))}</li>
                          ))}
                        </ul>
                      )}
                    </>
                  ),
                },
                {
                  id: "revisions",
                  label: "Revisions",
                  content: (
                    <>
                      <p className="mb-2 text-sm text-muted">Revisions are immutable. A configuration change creates a new revision.</p>
                      <DataTable
                        caption="Connector revisions"
                        data={revisions}
                        getRowId={(r) => text(r, "id") ?? JSON.stringify(r)}
                        emptyTitle="No revisions reported"
                        columns={[
                          { id: "no", header: "Revision", accessorFn: (r) => text(r, "revision_no") },
                          { id: "life", header: "Lifecycle", accessorFn: (r) => text(r, "lifecycle_state"), cell: ({ row }) => <LifecycleBadge state={text(row.original, "lifecycle_state")} /> },
                          { id: "trust", header: "Trust", accessorFn: (r) => text(r, "trust_state") },
                          { id: "created", header: "Validated", accessorFn: (r) => fmtTime(text(r, "validated_at")) },
                          {
                            id: "actions",
                            header: "Actions",
                            enableSorting: false,
                            cell: ({ row }) =>
                              can("connector:revoke") && text(row.original, "lifecycle_state") !== "REVOKED" ? (
                                <button type="button" className={`${buttonCls} border-danger text-danger`} onClick={() => setRevoking(row.original)}>
                                  Revoke revision {text(row.original, "revision_no")}
                                </button>
                              ) : null,
                          },
                        ]}
                      />
                    </>
                  ),
                },
                {
                  id: "health",
                  label: "Health",
                  content: (
                    <>
                      <KeyValue
                        items={[
                          { label: "Health", value: deep(health, ["health_state"]) },
                          { label: "Circuit", value: deep(health, ["circuit_state"]) },
                          { label: "Last probe", value: fmtTime(deep(health, ["last_probe_at"])) },
                          { label: "Detail code", value: deep(health, ["detail_code"]) },
                        ]}
                      />
                      <p className="mt-2 text-sm text-muted">Health is not proof of semantic readiness.</p>
                    </>
                  ),
                },
              ]}
            />
            <ChangeError error={error} />
            <Drawer open={reviseOpen} onOpenChange={setReviseOpen} title="New configuration revision" description="Creates a new immutable revision. Secret references only.">
              <ConnectorForm
                mode="revise"
                initial={{
                  config: JSON.stringify(dropSecrets(c.config ?? latest.config ?? {}), null, 2),
                  scopes: strList(c.network_scopes ?? latest.network_scopes).join("\n"),
                }}
                submitting={revise.isPending}
                error={reviseBlock ? undefined : error}
                onCancel={() => setReviseOpen(false)}
                onSubmit={(v) => {
                  setError(undefined);
                  revise.mutate(
                    { v, ifMatch: connectorRevision!, base: latestNo },
                    {
                      onSuccess: async () => {
                        setReviseOpen(false);
                        setNotice("Revision created in REGISTERED state. It is not enabled and has not been validated.");
                        await invalidate("/v1/connectors/{id}", "/v1/connectors");
                      },
                      onError: (e) => {
                        setError(e.display);
                        if (e.display.kind === "conflict") void q.refetch();
                      },
                    },
                  );
                }}
              />
            </Drawer>
            <ConfirmDialog
              open={revoking !== null}
              onOpenChange={(o) => !o && setRevoking(null)}
              title={`Revoke revision ${text(revoking ?? {}, "revision_no") ?? ""}?`}
              description={`Revokes revision ${text(revoking ?? {}, "revision_no") ?? ""} of ${text(c, "name") ?? id}. REVOKED is terminal. Activations that reference it are revoked.`}
              confirmLabel="Revoke revision"
              destructive
              busy={revoke.isPending}
              onConfirm={() => {
                const rv = revoking!;
                const ifMatch = text(rv, "revision") ? quoted(text(rv, "revision")!) : quoted(text(rv, "revision_no") ?? "");
                setError(undefined);
                revoke.mutate(
                  { revisionId: text(rv, "id") ?? "", ifMatch, reason: reason.trim() },
                  {
                    onSuccess: async () => {
                      setRevoking(null);
                      setReason("");
                      await invalidate("/v1/connectors/{id}", "/v1/connectors");
                      setNotice("Revoke committed. The revision state shown above is the server read-back.");
                    },
                    onError: (e) => {
                      setRevoking(null);
                      setError(e.display);
                      if (e.display.kind === "conflict") void q.refetch();
                    },
                  },
                );
              }}
            >
              <Field id="rv-reason" label="Reason (required)">
                <textarea id="rv-reason" className={inputCls} rows={2} maxLength={2000} value={reason} onChange={(e) => setReason(e.target.value)} />
              </Field>
            </ConfirmDialog>
          </div>
        );
      }}
    </QueryGate>
  );
}

const redactNote = (n: unknown) => (typeof n === "object" ? rec(n) : n);
function refLabel(v: unknown): string | undefined {
  const r = rec(v);
  const provider = text(r, "provider");
  if (!provider) return undefined;
  const ref = text(r, "ref");
  return ref ? `${provider}:${ref}${text(r, "version") ? `@${text(r, "version")}` : ""}` : provider;
}

export default function RegistryPage() {
  const { id } = useParams();
  const { can } = useSession();
  const [registering, setRegistering] = useState(false);
  const denied = !can("connector:read");
  return (
    <>
      <PageHeader
        title="Forge Registry"
        description="Connectors, their capabilities, validation evidence and health. Credentials are referenced by name and are never shown."
        breadcrumbs={[{ label: "RelayForge", to: "/" }, { label: "Forge Registry", ...(id ? { to: "/connectors" } : {}) }, ...(id ? [{ label: id }] : [])]}
        actions={
          !id && !denied ? (
            can("connector:write") ? (
              <button type="button" className={primaryCls} onClick={() => setRegistering(true)}>
                Register connector
              </button>
            ) : (
              <span className="text-xs text-muted">Registering needs connector:write.</span>
            )
          ) : null
        }
      />
      {denied ? (
        <ForbiddenState />
      ) : id ? (
        <ConnectorDetail key={id} id={id} />
      ) : (
        <>
          <Tabs label="Connector protocols" items={PROTOCOLS.map((p) => ({ id: p.toLowerCase(), label: p, content: <ConnectorTable protocol={p} /> }))} />
        </>
      )}
      <Drawer open={registering} onOpenChange={setRegistering} title="Register connector" description="Secret references only. The connector starts REGISTERED and is not enabled.">
        {registering ? <RegisterConnector onClose={() => setRegistering(false)} /> : null}
      </Drawer>
    </>
  );
}
