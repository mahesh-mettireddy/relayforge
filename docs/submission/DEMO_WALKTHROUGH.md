# Demo walkthrough: AI reconciliation on top of a legacy ledger

A finance team keeps its settlement ledger (PostgreSQL), its daily settlement files and its exception ticket
service. RelayForge adds an AI reconciliation workflow on top of them without changing any of the three.

Routes are the frontend routes in `frontend/src/routes/menus.ts`. Operations are the IDs and paths in
`contracts/openapi.json`. Each step is marked with what it depends on:

| Marker | Meaning |
|---|---|
| **Ready** | Works on a fresh `scripts/demo/up.sh` install. |
| **[Provisioning]** | Not used by any step of this build: `ensure-demo-workspace` provisions every role and record the walkthrough needs. If a checkout reports a step as `NOT_AVAILABLE`, `scripts/demo/up.sh` lists it and exits with code 3; create that record through the application before recording. |
| **[Model key]** | Needs a model provider key configured for the gateway (`docs/runbooks/MODEL_PROVIDER.md`). Without one the planning step fails with a model-unavailable code and nothing is invented. |
| **[Write gate]** | Needs a registered write capability, which the ADR-22 gate keeps closed in every deployment profile of this release. Do not show it as working. |

## 0. Start and check the install (Ready)

```
scripts/demo/up.sh
scripts/demo/check.sh
```

`check.sh` calls `GET /health/live` (api_001) and `GET /health/ready` (api_002), then logs in as the demo operator
through Dex and reads `GET /v1/me` (api_004). Passwords are in `.demo/demo-users.txt`.

## 1. Sign in and see the workspace (Ready)

Open `http://localhost:8080`, sign in as `demo-operator@...`. **Overview** `/` loads the identity (api_004) and the
workspace list (api_005). The shell shows the thirteen menus. Menus without data say so; none shows invented
figures.

## 2. Connect the legacy ledger (Ready after provisioning)

**Forge Registry** `/connectors`. Register the `example-postgres` SQL connector with the secret reference
`example_pg_reader` (read-only role, SELECT on `settlement_ledger_v` only): `POST /v1/connectors` (api_011). Validate
it: `POST /v1/connectors/{id}/validate` (api_014), result at `/connectors/:id` from
`GET /v1/connectors/{id}/validations/{validation_id}` (api_017). Published capabilities: `GET /v1/capabilities`
(api_015). Provisioning registers and validates the demo connectors through the integration engineer identity, so on a
provisioned install this step is already done. Check the Forge Registry instead of creating them again.

## 3. Describe the workflow (Ready after provisioning)

**Workflow Studio** `/workflows`. Create the reconciliation contract (`POST /v1/contracts`, api_021), edit the draft
(api_028, api_022), compare revisions (api_025) and publish (`POST /v1/contracts/{id}/publish`, api_026).
Provisioning drafts and publishes the deterministic contract (the scoped publisher identity), so on a provisioned
install the published workflow already exists.

## 4. Run it in shadow mode (Ready to admit; [Model key] to plan)

From `/workflows/:id` start a run in mode `shadow`: `POST /v1/runs` (api_040). **Run Explorer** `/runs` lists it
(api_041); `/runs/:id` shows its state (api_042). **Mission Control** `/runs/:id/mission` follows the durable event
stream `GET /v1/runs/{id}/events` (api_045, SSE with replay from `Last-Event-ID`). Admission works without a model
key; planning and the read steps need one. Point out that shadow mode writes nothing: `GET /v1/runs/{id}/actions`
(api_046) shows no executed effect.

## 5. Inspect the context ([Model key])

**Context Inspector** `/runs/:id/context` reads `GET /v1/runs/{id}/context` (api_047): which records went into the
model input, their provenance and the token counts labelled as estimated, actual or unknown.

## 6. Steer a run ([Model key] for a run that stays active)

Pause, resume or cancel from the run page: `POST /v1/runs/{id}/commands` (api_043), `POST /v1/runs/{id}/cancel`
(api_044). The Commands tab (api_049) shows each command as pending until the workflow applies it at a safe
boundary.

## 7. Evaluate (Ready when provisioning reports the evaluation run)

**Evaluation Lab** `/evaluations`: the frozen synthetic dataset (api_060) and the evaluation run that
provisioning created (api_063, api_064). A new run starts with `POST /v1/eval-runs` (api_062, `eval:run`) and
needs the thresholds declaration mounted into the API. The run scores the deterministic shadow path offline.
Show the verdict as persisted. A fresh demo install has no measurement set, so the seven externally measured
gates are unknown and the verdict is INCONCLUSIVE. Say so on screen. Do not describe it as passed. No AI model
answer is evaluated.

## 8. Activate on evidence (shows a refusal)

**Governance Center** `/governance`: list activations (api_070). Provisioning reports the activation as
`NOT_ACTIVATED` with the reason: the run is not a passing holdout run, and the committed dataset has no recorded
independent review. Publishing (`POST /v1/activations`, api_071) is refused by the server for this evidence, and
the L1 profile blocks new publication in any case. Do not show an activation as created.

## 9. Approve the exact action ([Write gate])

**Approval Inbox** `/approvals` (api_050), `/approvals/:id` (api_051): the reviewer, a different person from the
operator, sees the exact action, destination, risk and evidence, and decides with
`POST /v1/approvals/{id}/decision` (api_052). The maker cannot approve their own action.

## 10. Execute and verify ([Write gate])

The executor re-checks authority at claim time, sends the ticket once with an idempotency key and verifies it at the
ticket service. `/runs/:id` shows the action, attempt and receipt (api_046). An unknown outcome is resolved with
`POST /v1/actions/{id}/reconcile` (api_055), never by sending again. The chaos suite (`tests/chaos`) demonstrates
the same guarantees against the real ticket service with killed worker processes.

## 11. Audit and operations (Provisioning for audit)

**Operations** `/operations` (api_093) shows component health. The audit trail (`GET /v1/audit`, api_090) needs
`audit:read`.

## 12. Recovery (Ready)

```
scripts/demo/down.sh      # containers stop, data stays
scripts/demo/up.sh        # the same install resumes
scripts/demo/reset.sh --yes   # delete everything for a clean start
```

Worker restart and resume of an active run ([Model key]):

```
set -a; . .demo/runtime.env; set +a
docker compose restart worker
```

The run continues from its last durable step (`docs/runbooks/WORKER_RESTART_RECOVERY.md`).
