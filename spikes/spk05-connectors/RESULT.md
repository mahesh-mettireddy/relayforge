# SPK-05 result: SQL, file, REST (ticket service) and MCP read-only connectors

Status: PARTIAL. Local run covers file, REST and MCP only. SQL runs only in CI (no PostgreSQL available locally).
Exit workflow: `spk-05-connectors` (`.github/workflows/spk-05-connectors.yml`). No CI run exists yet for this branch.

## What exists
- `connectors.py`: spike adapters for SEC-79 (named parameterized SQL, typed params, row and time limits), SEC-80 (file root, traversal and symlink rejection, size, encoding, checksum), SEC-81 (fixed GET template, no redirects, size bound, schema validation, scoped bearer token), SEC-82 (MCP tool allowlist with pinned descriptor hash, drift rejection, result bound).
- `ticket_service.py`: small real HTTP ticket service (stdlib), bearer token, read-only (405 on writes).
- `mcp_server.py`: real MCP server (official `mcp` SDK, stdio) with `get_ticket` (read-only) and a mutating `delete_ticket` used to prove the allowlist blocks it.
- `test_connectors.py`: 23 tests. SQL tests use a real PostgreSQL and a read-only role with SELECT on an approved view only (SEC-94). `SPK05_ADMIN_DSN` is required, so a missing database errors instead of passing.

## Verified locally (Python 3.11, venv from `requirements.txt`)
`pytest -k "not sql"`: 15 passed (file, REST, MCP, 8 SQL tests deselected).

## Unverified until CI
- The 8 SQL tests (named query, tenant predicate, injection payload as data, role cannot INSERT/UPDATE/DDL or read the raw table, statement timeout, row limit). Never executed.
- The workflow itself (not run). The `pydantic==2.11.7` pin was needed locally because the latest pydantic broke `mcp==1.12.4` import.

## Not covered (out of spike scope)
- REST private-address policy and DNS revalidation per connection and redirect hop (SEC-81 second half), TLS, and MCP resource/prompt/sampling callback disabling, authentication to the MCP server (stdio only).
- Time limits for file and REST beyond socket timeout; circuit breakers (SEC-87).
- SQL dialect advertisement and stored procedure allowlisting.
These need production adapter work (T21). Nothing here is a production adapter and no spike code is imported by production code.
