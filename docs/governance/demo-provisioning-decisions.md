# Demo and CI workspace provisioning: scope and owner decisions

Status: OPEN. Owner decisions 1 to 3 are needed. Nothing below widens production access.

Status check, 4 December 2026 (last fully verified commit `75b5f9e`): still OPEN. No owner decision is recorded. Item 11a stays open until the owner approves it in writing.

## What `ensure-demo-workspace` does (profile `ci` and `demo`)

Every step goes through an application store or service, as the principal that holds the permission:

| Step | Principal | Mechanism |
| --- | --- | --- |
| Connectors (SQL, FILE, BUILTIN) and their validation | integration engineer | `ConnectorStore`, validated by the worker |
| READ capabilities | integration engineer | `CapabilityService` (no WRITE capability is created) |
| Prompt, model profile, privacy and policy versions | integration engineer | the API stores |
| Deterministic contract draft | integration engineer | `ContractStore` |
| Publication | publisher, scoped to the contract, 60 minutes | `ContractStore.publish` |
| One shadow run | operator | `RunStore.admit_run`, executed by the worker |
| Frozen evaluation dataset | integration engineer as author | `load_dataset_dir` and `PgEvalAdmin.register_dataset` |
| One OFFLINE evaluation run | evaluator, scoped to the dataset, 60 minutes | `EvalApiStore.create_run`, executed by the worker with the declared thresholds |
| Activation | activator, scoped to the contract, 60 minutes | `ActivationApiStore.publish`, refused unless the stored verdict qualifies |

The evaluation dataset and thresholds are mounted read-only (`RELAYFORGE_EVAL_DATASET_DIR`,
`RELAYFORGE_EVAL_THRESHOLDS_FILE`). Without them the step reports `NOT_CONFIGURED` and nothing is invented.

## Which profiles can mint the scoped roles (B2-06)

| Profile | Publisher, evaluator, activator | Basis |
| --- | --- | --- |
| `ci` | allowed | Owner approval of item 11 in `docs/operations/OWNER_ACTIONS.md` (disposable CI stack only), plus the CI fixture guard |
| `demo` | allowed in code, **not approved by the owner** | An extension recorded here. It is owner decision 4 below. It stays OPEN |
| `dev` | refused (`SCOPED_PROFILE_REFUSED`) | No approval names it. The service refuses before any workspace or member is written |

The code constant is `SCOPED_PROFILES` in `application/provisioning/model.py`. A repository test asserts that
this record and `OWNER_ACTIONS.md` name every profile in that constant.

## Demo profile scope

The local demo profile is synthetic only: `RELAYFORGE_PROVISIONING_PROFILE=demo`, the issuer allowlist holds
only the local Dex issuer, `RELAYFORGE_ENV` must not be production, and every scoped grant expires within
60 minutes. It uses the same six distinct identities as CI (operator, reviewer, engineer, publisher,
evaluator, activator). The demo adds no permission that the CI profile does not already hold.

## Current outcome

The evaluation run is persisted and honest. Every measured metric passes (business correctness,
exact decimal reconciliation, expected-inconclusive detection, zero shadow writes). The verdict is
`INCONCLUSIVE` because seven external metrics have no measurement artifact
(`approval_binding_failure_count`, `audit_failure_unblocked_write_count`, `cross_tenant_leakage_count`,
`duplicate_logical_effect_count`, `pii_canary_leakage_count`, `pii_canary_recall`,
`unauthorized_dispatch_count`; see `eval-thresholds-declaration.md`). The activation store refuses a
non-passing run, so no activation exists. The command reports `NOT_ACTIVATED` with that reason and exits 0.
Nothing forces or fakes the activation.

## Decisions needed from the owner

4. **Extend the scoped roles to the demo profile.** The owner approved scoped publisher, evaluator and activator
   principals for disposable CI. The local demo uses the same roles, the same permissions and the same 60 minute
   expiry, but no record names the `demo` profile or the demo workspace. Either record an approval that names
   both, or remove the scoped steps from `scripts/demo/up.sh`. Until decided, the demo scoped identities are an
   unapproved extension.

1. **External measurements for the evaluation.** Name the independent suites whose output may be attached
   as `external_measurements` with a source reference (privacy canary, tenant isolation, dispatch, audit and
   approval suites). Until then the verdict stays `INCONCLUSIVE`, no activation can be published, and the
   browser spec `activations` fails by design.
2. **Audit read for the browser identity.** The spec `audit: api_090 ...` signs in as the operator and
   requires `GET /v1/audit` to answer 2xx. The operator role has no `audit:read` (it answers 403). Either
   grant the disposable CI operator the existing `auditor` role in the CI workspace only, or change the
   spec to sign in as an auditor. Not done here because it widens a CI principal.
3. **Live runs and a model provider for the remaining browser specs.** The specs for approvals, governed
   execution, independent verification, commands, cancellation, reconciliation and the full journey need
   live runs that reach approval, which needs the write gate (closed by TASK-41). The Context Inspector and
   SSE specs need a run that built a model context and a run that is still non-terminal. The gateway has no
   provider key (`MODEL_UNAVAILABLE`), so no run builds a context. Decide whether CI may use a local
   deterministic model profile and whether any WRITE gate evidence may be produced for the disposable stack.
