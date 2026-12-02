# Database interface requests answered by the 0004 hardening branch

Source of truth: `docs/DATA_MODEL.md` (grant matrix in section 7, DATA-ROL-02, DATA-IMM-01, DATA-T14, DATA-T45 to DATA-T47),
`docs/LLD.md` STM-V, `docs/EVALUATION_SPEC.md`. Migration 0004 is edited in place because it is unmerged.

## Applied

* **recovery_mode_events forced RLS** (DATA-RLS-01: every table with `tenant_id`). `ENABLE` and `FORCE ROW LEVEL SECURITY`
  with no policy, so every role without `BYPASSRLS` is denied by default. `rf_admin` (bootstrap superuser, owner, runs the
  audit trigger and the erasure redaction) and `rf_backup` (`NOSUPERUSER BYPASSRLS`, pg_dump) bypass by attribute.

## Declined, no migration change

* **`GRANT DELETE ON contract_revision_capabilities TO rf_api`**. DATA-ROL-02 and the matrix: "No service role has DELETE.
  Deletion happens only through rf_admin retention jobs", and the Config row gives `S, I` on this table. No document defines
  removing a capability from a DRAFT revision. Handlers should insert the full capability set when the draft is created, or
  create a new DRAFT revision (DATA-T14: CAS on the draft row, new `revision_no`). DOC_DECISION_NEEDED if in-place draft
  editing of the capability set is wanted: the owner must amend DATA-ROL-02 and the matrix first.
  Related finding: no trigger guards `contract_revision_capabilities` (DATA-IMM-01 lists none), so rf_api, which holds INSERT,
  can add a row to a PUBLISHED revision. DATA-T14 says a published revision is immutable. DOC_DECISION_NEEDED whether
  the capability set is part of that immutability. If yes, a guard trigger (reject INSERT, UPDATE, DELETE when the parent
  revision is PUBLISHED, allow the retention path) must land together with any DELETE grant.

## Package B schema gaps (docs/interface-requests/task-28-37-interfaces.md, item 6)

| Request | Docs | Decision |
|---|---|---|
| `UNKNOWN` eval case outcome | DATA-T46: `outcome IN ('PASS','FAIL','INCONCLUSIVE','ERROR')`. EVALUATION_SPEC has no UNKNOWN case outcome. | DOC_DECISION_NEEDED. Migration matches the docs. Use `INCONCLUSIVE` or `ERROR` with a `reason_code`. |
| `BLOCKED` eval run state | DATA-T45: `state IN ('QUEUED','RUNNING','COMPLETED','FAILED','INCONCLUSIVE')`. No BLOCKED anywhere in the three documents. | DOC_DECISION_NEEDED. Migration matches the docs. Keep the verdict in `summary`. |
| `INVALIDATED` vs `STALE` activation | DATA-T47 and LLD STM-V: `ACTIVE, STALE, REVOKED, EXPIRED`. | No change. `STALE` is the defined name, as Package B already uses. |
| rf_worker UPDATE on `activations.revision`, `updated_at` | Matrix: rf_worker `S, U (status, stale_reason)`. The doc defines no further columns. | DOC_DECISION_NEEDED. No grant. The `activations_restrict` trigger would accept those columns once the matrix lists them. |
