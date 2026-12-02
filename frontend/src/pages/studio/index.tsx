import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import type { DisplayError } from "../../api/client";
import { DataTable } from "../../components/DataTable";
import { Drawer } from "../../components/Drawer";
import { PageHeader } from "../../components/PageHeader";
import { ForbiddenState } from "../../components/PageState";
import { useSession } from "../../session/SessionProvider";
import { ContractDetail } from "./detail";
import { useCreateContract } from "./draft";
import { ChangeError, Field, inputCls, ListFooter, primaryCls, QueryGate, rec, recs, text, useInvalidate, useListQuery } from "./kit";

function ContractList() {
  const { can } = useSession();
  const navigate = useNavigate();
  const invalidate = useInvalidate();
  const [q, setQ] = useState("");
  const [term, setTerm] = useState("");
  const list = useListQuery("/v1/contracts", { enabled: can("contract:read"), extra: { q: term } });
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [nameError, setNameError] = useState<string | undefined>();
  const [error, setError] = useState<DisplayError | undefined>();
  const create = useCreateContract();
  if (!can("contract:read")) return <ForbiddenState />;
  return (
    <>
      <div className="mb-3 flex flex-wrap items-end gap-3">
        <form
          role="search"
          onSubmit={(e) => {
            e.preventDefault();
            setTerm(q.trim());
            list.cur.reset();
          }}
          className="flex items-end gap-2"
        >
          <Field id="ct-q" label="Search contracts">
            <input id="ct-q" className={inputCls} value={q} onChange={(e) => setQ(e.target.value)} />
          </Field>
          <button type="submit" className="mb-3 min-h-8 rounded-md border border-line px-3">
            Search
          </button>
        </form>
        {can("contract:write") ? (
          <button type="button" className={`${primaryCls} mb-3`} onClick={() => { setError(undefined); setNameError(undefined); setName(""); setCreating(true); }}>
            New contract
          </button>
        ) : (
          <span className="mb-3 text-xs text-muted">Creating a contract needs contract:write.</span>
        )}
      </div>
      <QueryGate q={list.q} endpoint="GET /v1/contracts" title="Contracts">
        {(page) => (
          <>
            <DataTable
              caption="Contracts"
              data={recs(page.items)}
              getRowId={(r) => text(r, "id") ?? JSON.stringify(r)}
              onRowActivate={(r) => text(r, "id") && void navigate(`/workflows/${text(r, "id")}`)}
              emptyTitle={term ? "No contracts match" : "No contracts"}
              emptyReason="The server returned no contracts for this search."
              columns={[
                {
                  id: "name",
                  header: "Name",
                  accessorFn: (r) => text(r, "name") ?? text(r, "id"),
                  cell: ({ row }) => (
                    <Link className="font-medium underline" to={`/workflows/${text(row.original, "id") ?? ""}`}>
                      {text(row.original, "name") ?? text(row.original, "id") ?? "UNKNOWN"}
                    </Link>
                  ),
                },
                { id: "pub", header: "Latest published revision", accessorFn: (r) => text(r, "latest_published_revision_id") ?? "None" },
                { id: "upd", header: "Updated", accessorFn: (r) => text(r, "updated_at") },
              ]}
            />
            <ListFooter cur={list.cur} next={page.next_cursor} />
          </>
        )}
      </QueryGate>
      <Drawer open={creating} onOpenChange={setCreating} title="New contract" description="Creates the contract with an empty DRAFT revision. Edit and validate it on the next page.">
        <form
          aria-label="New contract"
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            if (!name.trim() || name.length > 120) return setNameError("Name is required (up to 120 characters)");
            setNameError(undefined);
            setError(undefined);
            create.mutate(
              { name: name.trim(), draft: {} },
              {
                onSuccess: async (c) => {
                  await invalidate("/v1/contracts");
                  setCreating(false);
                  const id = text(rec(c), "id");
                  if (id) void navigate(`/workflows/${id}`);
                },
                onError: (err) => setError(err.display),
              },
            );
          }}
        >
          <Field id="nc-name" label="Name" error={nameError}>
            <input id="nc-name" className={inputCls} value={name} maxLength={120} onChange={(e) => setName(e.target.value)} />
          </Field>
          <ChangeError error={error} />
          <button type="submit" className={primaryCls} disabled={create.isPending}>
            Create contract
          </button>
        </form>
      </Drawer>
    </>
  );
}

export default function StudioPage() {
  const { id } = useParams();
  return (
    <>
      <PageHeader
        title="Workflow Studio"
        description="Contracts, drafts and immutable published revisions. Server validation is authoritative."
        breadcrumbs={[{ label: "RelayForge", to: "/" }, { label: "Workflow Studio", ...(id ? { to: "/workflows" } : {}) }, ...(id ? [{ label: id }] : [])]}
      />
      {id ? <ContractDetail key={id} id={id} /> : <ContractList />}
    </>
  );
}
