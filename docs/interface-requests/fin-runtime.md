# Interface requests of the deterministic runtime (fin-runtime, ADR-29)

Needs of the runtime that sit in code owned elsewhere. Each item names the exact interface.

1. **API: carry the deterministic step graph** (done in wave 2: `StepGraph` carries `execution_mode` and `deterministic`, ADR-29 amendment 1) (`backend/src/relayforge/api/schemas_contracts.py`, `StepGraph`).
   Add two optional fields so a contract can be created and published through `POST /v1/contracts` and
   `PUT /v1/contracts/{id}/draft`:
   - `execution_mode: Literal["planner", "deterministic"] | None = None`
   - `deterministic: DeterministicBlock | None = None`, where `DeterministicBlock` is a strict model with the
     fields parsed by `relayforge.application.shadow.plan.parse_plan`: `capabilities` (`file`, `query`, `match`
     capability keys), `query`, `baseline_format` (`category_map` plus optional field names), `digest_fields`,
     `key_field`, `amount_field`, `currency_field`, `tolerance` (decimal string), `max_rows`, `explain`,
     `exact_fields`.
   Then regenerate `contracts/openapi.json`. Until then the journey test publishes through `ContractStore`
   (`tests/integration/journey/journeylib.py::publish_contract`). `step_graph` is stored as given, so no
   migration is needed.
2. **Provisioning: register capabilities from a connector manifest.** (done in wave 2: `CapabilityService`, ADR-29 amendment 2) No service writes `capabilities` rows
   (only the CI-guarded fixture does). A service for connector revisions that reads `config.capability` (key,
   adapter_id, destination, data_classification, resource_resolver) and inserts one READ capability per
   revision (`effect_class = READ`, `credential_class = READ`, `capability_version = 1`) would remove the
   `rf_admin` insert in `journeylib.register_and_validate`.
3. **Privacy: field-level handling from the privacy version.** `exact_fields` is declared in the contract today.
   `privacy_versions.classification_rules` (`handling: ALLOW`) is the stored place for the same decision.
   `infrastructure/privacy` would expose it so `StructuredFieldFilter` can take the list from the approved
   privacy version instead of the contract.
4. **Deployment: `RELAYFORGE_FILE_ROOTS`.** The worker reads `name=/directory,name2=/directory2` (logical root
   to read-only mount). `deploy/` needs the variable and a read-only mount of the export directory for a FILE
   connector whose `config.root` is that name. Unset, FILE capabilities refuse with `FILE_ROOT_UNAVAILABLE`.
5. **UI: expose the run's result.** `GET /v1/runs/{id}/artifacts` lists the six artifacts of a deterministic run
   (`input.baseline`, `input.left`, `input.snapshot`, `input.ledger`, `candidate`, `comparison.report`, by
   `original_name`). The body is JSON: `comparison.report` holds `report.outcome`, `report.reason_codes`,
   `report.disagreements`, `report.snapshot` and the hashes. A failed comparison has `status_reason`
   `SHADOW_INCONCLUSIVE`. The audit trail of the run has `run.deterministic_plan_created`, `shadow.inputs_read`,
   `shadow.candidate_computed`, `shadow.compared` and `run.completed` or `run.failed`.
