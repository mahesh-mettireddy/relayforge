# Financial reconciliation example (synthetic)

Example environment for the primary demonstration (PRD section 7). Every identifier and amount is generated
(`SYN-T-*` trades, `SYN-CUST-*` customers). No real customer, employer or client data is used. This directory
is never part of a production image or a production Compose file (INV-20). RelayForge does not depend on it
at runtime.

| Part | Path | What it is |
|---|---|---|
| Synthetic data generator | `generate.py` | Deterministic (fixed seed). Writes `data/` and `db/seed.sql`. `--check` fails when committed files drift. |
| Settlement files | `data/settlement_2026-12-01.csv`, `.psv` | Same rows, comma and pipe delimited, for the file adapter. |
| Ledger snapshot | `data/ledger_2026-12-01.csv` | Frozen export of the operational records. Identical to `db/seed.sql`. |
| Example database | `db/schema.sql`, `seed.sql`, `roles.sql`, `init.sh` | Separate PostgreSQL. Table `ledger_entries`, approved view `settlement_ledger_v`, read-only role `example_reader` (SELECT on the view only, read-only transactions, 5 s statement timeout). The password is read from a secret file. |
| Ticket service | `ticket_service/` | REST service, SQLite on a volume. `POST /tickets` needs a write token and an `Idempotency-Key`. `GET /tickets/{id}` and `GET /tickets?reference=&idempotency_key=` need a different read token. |
| MCP server | `mcp_server/` | Official MCP Python SDK, streamable HTTP, bearer token, one read-only tool `get_reference_rate`. |
| Baseline script | `baseline/baseline.py` | The customer's existing process. Writes a deterministic JSON result that RelayForge reads through the file adapter. RelayForge never runs it. |
| Compose override | `../compose.demo.yml` | Adds `example-postgres`, `example-tickets`, `example-mcp` to the `test` and `demo` profiles on the internal `demo` network. |

## Ticket service contract

| Request | Result |
|---|---|
| `POST /tickets` with a new key | 201 and the ticket. |
| Same key, same payload | 200, same ticket, header `Idempotent-Replayed: true`. |
| Same key, different payload | 409 `IDEMPOTENCY_CONFLICT`, no ticket created. |
| Missing or malformed key | 400 `IDEMPOTENCY_KEY_REQUIRED` or `VALIDATION_FAILED`. |
| Wrong scope | 403. Missing or unknown token: 401. |
| `GET /tickets?idempotency_key=K` | Lookup used to reconcile when a response was lost after the write. |

The payload has `reference`, `title`, optional `body` and `priority` (`low`, `normal`, `high`). Unknown fields are rejected.

## Baseline behavior

The baseline joins settlement and ledger on `trade_ref`, compares amounts exactly with `Decimal` and no
tolerance, and reports keys that repeat on either side without comparing them. **It does not compare currency.**
That is a documented limitation of this example's legacy process, so the planted currency mismatches look
matched in the baseline output. A candidate that checks currency will disagree, and per the evaluation spec the
disagreement is a finding. Expected outcomes for evaluation are authored independently under `evals/` (D-A13)
and are not derived from `generate.py`, the baseline or `compute.*`.

The output records the SHA-256 of both inputs so a comparison can verify that baseline and candidate used the same snapshot.

```bash
python baseline/baseline.py \
  --settlement data/settlement_2026-12-01.csv --ledger data/ledger_2026-12-01.csv \
  --output out/baseline_result.json
```

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest        # starts a disposable PostgreSQL 16 (binaries from the pgserver package)
python generate.py --check
ruff check .. --config ../ruff.toml
```

When run as root, PostgreSQL is started as `nobody` because it refuses to run as root.

## Run the containers

```bash
bash scripts/ci/make_ci_secrets.sh                    # platform secrets (throwaway)
bash examples/scripts/make_example_secrets.sh         # example secrets, same directory
chmod -R a+rX .ci-secrets                             # throwaway host only
docker compose -f deploy/compose/compose.yml -f examples/compose.demo.yml --profile demo up --build --wait
bash examples/scripts/smoke.sh                        # with COMPOSE_FILE and COMPOSE_PROFILES set as in ci-integration
```

Reset the example data with `docker compose ... down -v`, then up again. Demonstrate step 9 (amount revision 7 to 8)
with `db/revise_amount.sql`:

```bash
docker compose exec -T example-postgres psql -U example_admin -d example \
  -v trade_ref=SYN-T-000001 -v amount=1234.56 -f /example/db/revise_amount.sql
```

Pick the trade whose ledger revision is 7 (`SELECT trade_ref FROM ledger_entries WHERE revision = 7`).

## Connector credentials the worker needs

| Secret (file in the secrets directory) | Used for |
|---|---|
| `example_pg_reader` | Read-only SQL connector, user `example_reader`, database `example`, host `example-postgres`. |
| `example_tickets_read_token` | Ticket verification (read capability). |
| `example_tickets_write_token` | Ticket creation (write capability, L2 only). |
| `example_mcp_token` | MCP connector, URL `http://example-mcp:8000/mcp`. |
