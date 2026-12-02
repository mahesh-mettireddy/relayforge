### 5. RF-02 Workflow Studio (contracts)

**Purpose.** Create, validate, version and publish workflow contracts. A contract is the versioned definition of goal, schemas, permitted capabilities, invariants, budgets, approval policy and evaluation requirements (H§4 RF-02).

**Actors.** PRD-U-02 workflow owner (primary), PRD-U-01 integration engineer, PRD-U-05 security administrator.

**Preconditions.** Caller has a contract-authoring grant. The referenced capabilities, model profiles and prompt versions exist and the caller is authorized to select them.

**Main flow.**
1. The actor creates a draft contract (`POST /v1/contracts`) and edits it. The draft is editable. Published revisions are not.
2. The server validates schemas, references, DAG dependencies when static, and bounds on dynamic planning.
3. The actor compares revisions (`GET /v1/contracts/{id}/revisions`).
4. The actor publishes the exact draft revision (`POST /v1/contracts/{id}/publish`). The result is an immutable revision.
5. The actor may start a shadow, dry-run or live run only if the revision is eligible (RF-03, RF-04, RF-05).

**Alternate and edge flows.**
- A run already in progress keeps the revision it was admitted with.
- A change that is unsafe for existing activations triggers revocation and revalidation (RF-04).
- Server validation is authoritative. Client-side validation is a convenience.
- Dynamic planning is allowed only inside the bounds the contract states.

**Failure outcomes.**

| Condition | HTTP | Plain-language message |
|---|---|---|
| Contract or revision not visible to caller | 404 | Contract not found. |
| Caller lacks authoring or publish grant | 403 | You do not have permission to change this contract. |
| Schema, reference, DAG, budget or capability error | 422 | The contract is not valid. Field errors list each problem. |
| Draft changed since the caller loaded it | 409 or 412 | The draft was changed by someone else. Reload before publishing. |
| Idempotency key reused with a different request | 409 | This request key was already used for a different request. |

**Sub-requirements.**

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| RF-02.01 | The system MUST allow creation of a draft contract and MUST keep drafts distinct from immutable published revisions. | H§4 RF-02, H§11 | T27 | ARCH | L1 |
| RF-02.02 | The system MUST validate schemas and references on the server. | H§4 RF-02, H§11 | T10, T27 | ARCH | L1 |
| RF-02.03 | Publishing MUST create an immutable revision from the exact draft revision (`POST /v1/contracts/{id}/publish`). | H§4 RF-02, H§10 | T10, T17 | ARCH | L1 |
| RF-02.04 | The system MUST support comparing revisions. | H§4 RF-02 | T27 | FE | L3 |
| RF-02.05 | The contract MUST allow choosing authorized model and prompt profiles. Profiles MUST be immutable versions that pin provider and model ID, capabilities, region, context limit, temperature, output cap, tokenizer or estimation strategy and cost metadata. | H§4 RF-02, H§6 | T04, T18 | ARCH | L1 |
| RF-02.06 | The contract MUST declare business invariants, capability and resource restrictions, execution budgets, output schema, dependencies, approval policy and evaluation requirements. | H§4 RF-02 | T03, T23 | ARCH | L1 |
| RF-02.07 | An existing run MUST pin its contract revision. | H§4 RF-02 | T05 | RUNTIME | L1 |
| RF-02.08 | An unsafe change MUST trigger revocation of affected activations and revalidation. | H§4 RF-02, H§12 | T17 | ARCH | L2 |
| RF-02.09 | The system MUST validate bounded steps and DAG dependencies when static. Dynamic planning MUST be bounded by the contract. | H§4 RF-02 | T04, T19 | RUNTIME | L1 |
| RF-02.10 | The editor MUST NOT permit arbitrary code execution. | H§4 RF-02 | T21 | SECENG | L1 |
| RF-02.11 | P0 authoring MUST be a guided form with graph preview and a YAML or JSON view. A full drag-and-drop programming editor MUST NOT be built. | H§11 | T27 | FE | L1 |
| RF-02.12 | A contract MUST NOT contain unsafe URLs or code. | H§11 | T21 | SECENG | L1 |
| RF-02.13 | Contract endpoints `GET/POST /v1/contracts` and `GET /v1/contracts/{id}/revisions` MUST exist for draft, list, compare and inspect. | H§10 | T27 | RUNTIME | L1 |
| RF-02.14 | Model and prompt profile endpoints (`GET/POST /v1/model-profiles`, `/v1/prompt-versions`) MUST return safe metadata only and MUST create a new immutable version on every edit. | H§10, H§6, H§11 | T04, T22 | RUNTIME | L1 |
| RF-02.15 | Starting a shadow, live or dry run from Studio MUST be offered only if the revision is eligible. | H§11 | T27 | FE | L1 |
| RF-02.16 | Publish and profile creation MUST use the idempotency and compare-and-swap conventions (If-Match or explicit expected revision). | H§10 | T10, T11 | RUNTIME | L1 |
| RF-02.17 | A contract MAY reference the built-in deterministic capabilities of the `compute.*` family by name, with typed parameters only (for example keys, tolerance and currency). A contract MUST NOT contain code or expressions. | H§4 RF-02, D-A13 | T03, T21 | ARCH | L1 |


_Source: docs/FRD.md._
