# Interface requests from the second handler group (branch `feat/api-handlers-g2`)

Nothing outside the files this branch owns was edited. No migration, `deploy/**`, `.github/**` or `frontend/**`
file was changed. Each request names its owner. The decisions behind the handlers are in ADR-28.

## Migration owner

| # | Request | Why | What the API does until then |
|---|---|---|---|
| 1 | Add `START_AUDIT_EXPORT` to `outbox.kind`, `AUDIT_EXPORT` to `outbox.subject_type`, and a discovery policy or an outbox row the worker can read for the export request (the worker cannot list `audit_exports` across tenants). | No job can produce an audit export file: the file needs an artifact (`kind EXPORT`, `rf_worker` can insert it) and an update of `audit_exports` (`rf_worker` can update it), but nothing starts the job. | `POST /v1/audit/exports` records the request (state REQUESTED) and the read reports EXPIRED after `expires_at`. It never reports RUNNING or READY unless the worker role wrote that state. |
| 2 | Add `audit_exports.format text NOT NULL CHECK (format IN ('ndjson','csv'))`. | The request is stored inside the `filter` column as `{"criteria": ..., "format": ...}` because the table has no format column. | Works as is. A migration can copy `filter->>'format'` into the new column. |
