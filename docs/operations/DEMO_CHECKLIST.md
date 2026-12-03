# Demo checklist (TASK-50)

A product-focused checklist for the seven-step journey: Connect, Validate, Shadow, Activate, Execute, Verify, Evaluate. Each step carries two statuses taken from the repository at the time of writing, not from any run:

- **Implemented**: code for the step exists in `backend/src`, `frontend` or `reasoning-worker`.
- **Tested**: an automated test of that code exists. This says nothing about the step working end to end in a deployment.

No outcome, timing or metric is recorded here. Do not show a step as working when this table says it is not. Competition-specific material is kept apart in [competition/](competition/README.md).

| Step | Implemented (code evidence) | Tested (test evidence) | End to end demonstrable |
|---|---|---|---|
| Connect: register a connector and its secret references | Domain state machine for connectors in `backend/src/relayforge/domain/connector.py`. Adapters `backend/src/relayforge/forge/{files,mcp,rest,sql}/__init__.py` are empty. No API route. | Domain tests in `tests/unit/domain`. No adapter test. | NO |
| Validate: check the connector against its contract | Health state types in `connector.py`. No validation workflow (`backend/src/relayforge/worker/workflows/__init__.py` is empty). | Not tested beyond the domain types. | NO |
| Shadow: compare proposed actions with real results without writing | Only the connector state `SHADOW_READY` (`domain/connector.py`) and the rule that shadow and dry-run runs cannot claim a write capability (`domain/action.py`). No shadow run code. | Domain tests for the write rule only. | NO |
| Activate: evidence-bound activation and exact approval | Activation state machine `domain/activation.py`. Approval domain `domain/approval.py` and store `infrastructure/approvals/repository.py`. No API route. | `tests/unit/approvals`, `tests/unit/domain/test_domain_action_approval.py`, `tests/security/approvals` (needs PostgreSQL). | NO |
| Execute: run the action through the outbox and worker | Run and action state machines (`domain/run.py`, `domain/action.py`). `relay` and `worker` entry points are placeholders. | `tests/unit/domain/test_domain_run_machine.py`, `tests/security/test_relay_isolation.py`. No relay or worker test. | NO |
| Verify: independent read to confirm the effect | Domain concepts only (verification capability in the descriptor model). No verifier. | None. | NO |
| Evaluate: grade outcomes and report | `rf_grader` role in `deploy/postgres/01-roles.sh`. No grader or eval harness code. | None. | NO |

Supporting parts that do exist and have tests: retention and erasure jobs (`backend/src/relayforge/entrypoints/retention.py`, `tests/unit/retention`, `tests/integration/retention`), identity helpers (`backend/src/relayforge/infrastructure/identity`, `tests/unit/identity`), privacy filter (`infrastructure/privacy`), the gateway (`reasoning-worker`), backup and restore tooling ([evidence](../evidence/operational-readiness/backup_restore_evidence.md)).

## Readiness checklist before any demo

- [ ] Every step shown is marked end to end demonstrable above, with evidence recorded under `docs/evidence/`. Today none is.
- [ ] Hosting decided by the owner ([DEPLOYMENT_OPTIONS.md](DEPLOYMENT_OPTIONS.md)).
- [ ] Stack starts from a clean clone ([INSTALL](../runbooks/INSTALL.md), [STARTUP_HEALTH](../runbooks/STARTUP_HEALTH.md)).
- [ ] Reset procedure exists and was exercised ([DEMO_RESET](../runbooks/DEMO_RESET.md)). Today it does not exist.
- [ ] Synthetic data only. Separate operator, reviewer and admin accounts ([OIDC_DEX](../runbooks/OIDC_DEX.md)).
- [ ] Model provider state stated truthfully: with no key the gateway reports `model_available=false` ([MODEL_PROVIDER](../runbooks/MODEL_PROVIDER.md)).
- [ ] Unfinished features are shown as unfinished.
