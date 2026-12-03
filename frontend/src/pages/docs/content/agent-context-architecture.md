### 1. Purpose and boundaries

The context engine builds the bounded, sanitized, versioned input for one model inference. It is the
`ContextBuilder` port (H§3): tenant, actor, run revision, task and token budget in; a context envelope
and provenance out. It does not call the model (the Pi gateway does, see
[AGENT_HARNESS.md](AGENT_HARNESS.md)), does not decide policy ([SECURITY.md](SECURITY.md)), and does not
own authoritative state (PostgreSQL does, INV-03).

Authority rule (H§6): summaries and compressed context are advisory. Policy, privacy and authorization
checks always use current authoritative facts, never the model-visible context.

### 2. Memory types

| Type | Holds | Owner | Lifetime | In model context? |
|---|---|---|---|---|
| Working context | The envelope for one inference: instructions, current task and state, capability descriptors, selected evidence, compacted history | Context engine (disposable) | One inference. A reference to it is stored for audit and the Context Inspector | Yes, by definition |
| Execution memory | Run status, plan and step revisions, commands, action intents, receipts, budget counters | Temporal (control flow) and Run Store (business records) | Run lifetime plus retention | Only the projected facts needed for the step |
| Knowledge memory | Tenant-scoped canonical entities with revisions, authorized artifacts, approved retrieval indexes | Run Store, Artifact Store | Retention policy | Selected, minimized, projected facts only |

There is no unbounded conversational append (H§6). History is reduced by projection and by advisory
summaries (section 8). Optional embeddings or pgvector are used only if a measured retrieval benefit
exists (ADR-11).

### 3. Pipeline

```mermaid
flowchart TD
  P1["1 Load goal and latest verified facts by version"] --> P2["2 Select authorized artifacts and capability descriptors"]
  P2 --> P3["3 Exclude stale and duplicate records"]
  P3 --> P4["4 Classify and minimize fields"]
  P4 --> P5["5 Privacy: Presidio, custom recognizers, deterministic allowlist"]
  P5 -->|"component error or prohibited data"| X1["fail closed: PRIVACY_BLOCKED"]
  P5 --> P6["6 Deterministic projection and compression"]
  P6 --> P7["7 Optional reviewed advisory summary of non-authoritative history"]
  P7 --> P8["8 Enforce provider-aware token budget"]
  P8 -->|"mandatory facts do not fit"| X2["CONTEXT_BUDGET_EXCEEDED: decompose or stop"]
  P8 --> P9["9 Build prompt: trusted instructions plus delimited untrusted evidence"]
  P9 --> P10["10 Validate mandatory context and envelope"]
  P10 -->|"missing mandatory item"| X2
  P10 --> P11["11 Send via Pi gateway (see AGENT_HARNESS)"]
```

#### 3.1 Stage contract

| # | Stage | Input | Output | Failure mode and handling |
|---|---|---|---|---|
| 1 | Load current state | Tenant, actor, run revision, goal revision, step | Goal text, latest verified entity revisions with version numbers, plan revision, pending approvals, budget ledger | Missing or unverifiable fact: step cannot proceed. Never substitute a model guess. Read error: activity retry per HAR catalogue |
| 2 | Select candidates | Step needs, contract capability set, actor grants, retrieval query | Authorized artifact and row versions, capability descriptors in the allowed set | Authorization failure: item omitted and a counter recorded. Retrieval returns nothing: marked as "no result", not as "none exist" (CTX-13) |
| 3 | Exclude stale and duplicate | Candidates, entity current-revision pointers | Candidates containing only current versions, deduplicated by entity ID and content hash | Pointer unavailable: fail the build. Old revisions are not used as a fallback |
| 4 | Classify and minimize | Candidates with data class labels | Field-minimized records: only fields the step requires, per field allowlist | Unknown data class: denied by default (H§9). Unknown binary content rejected |
| 5 | Privacy filtering | Minimized records, destination classification | Sanitized records, pseudonyms where needed, safe counters and rule IDs | Presidio or recognizer error, timeout or missing configuration: fail closed, no unfiltered fallback (H§9, INV-05). Prohibited data: block |
| 6 | Deterministic projection | Sanitized records, step schema | Counts, relevant rows, citations, exact decimal/currency/unit values, truncation indicators | Projection error: fail the build. Arithmetic is not done by the model (H§9) |
| 7 | Optional advisory summary | Older non-authoritative history, reviewed summary templates | Structured summary with source revisions and a stale flag | Source revision changed: summary dropped or rebuilt. A summary is never the only source of a mandatory fact |
| 8 | Enforce token budget | Items with estimated tokens, profile limits, ledger | Items within the allocation, rebalanced (section 6) | Mandatory items exceed the budget: CONTEXT_BUDGET_EXCEEDED |
| 9 | Build prompt | Trusted instruction set, delimited evidence blocks | Final prompt structure (section 9) | Template error: fail the build |
| 10 | Validate mandatory context | Final prompt, envelope metadata | Pass, or the specific missing mandatory item | Missing mandatory fact, constraint, pending approval or provenance: CONTEXT_BUDGET_EXCEEDED or build failure. Never send |
| 11 | Send | Envelope reference, model profile | Candidate proposal or typed failure (see harness) | Handled by harness failure taxonomy |

The order is fixed. Privacy filtering (5) happens before projection and before any summary. A summary
is built only from sanitized, projected material.

### 4. Context envelope

The envelope is the only thing the gateway receives besides the model profile. The JSON Schema for the
wire format is owned by API_CONTRACTS. The semantic content is:

```text
ContextEnvelope
  envelope_id              server-issued ID, immutable once stored
  tenant_ref, run_id, control_revision, goal_revision, plan_revision, step_id, proposal_id
  model_profile_id         pinned immutable profile
  prompt_version_id        pinned immutable prompt version
  dependency_version_vector
      entities[]           { entity_id, revision }
      contract_revision
      policy_version, privacy_version, revocation_epoch
      activation_fingerprint (when mode needs activation)
      capability_descriptors[]  { capability_id, capability_version, descriptor_hash }
      grants_version       version or epoch of the actor's effective permissions
      artifacts[]          { artifact_id, version, content_hash }
      goal_revision, plan_revision
  allowed_capability_set   [{ capability_id, capability_version }]
  destination_classification  e.g. model endpoint class, allowed max data class
  instructions             trusted block reference
  state                    projected current facts (typed values; decimals as strings with currency)
  evidence[]               delimited untrusted blocks, each with provenance and citation
  history                  compacted items, summaries flagged advisory with source revisions
  provenance[]             { citation_id, source_type, source_id, version, content_hash, locator }
  truncation[]             { source, kind: rows|bytes|items, shown, total_or_unknown, reason }
  budget_ledger            { context_limit, allocation by bucket, estimated_input, output_reserve,
                             safety_margin, run_remaining: calls|tokens|cost|time }
  built_at                 UTC timestamp (taken in an activity)
```

Rules:

- The envelope contains no secrets, no credentials, no secret references the model could use, and no
  raw identifiers that the privacy policy pseudonymizes (SEC privacy section).
- `allowed_capability_set` lists capabilities the actor, contract, policy and activation currently
  allow. It is informational for the model. Enforcement is by the server checks (HAR validation).
- `destination_classification` states the maximum data class the destination may receive. The privacy
  filter enforces it.
- The vector is compared again on return from inference and at dispatch (AGENT_HARNESS section 11).
- The persisted envelope is stored as an artifact or row with sensitivity and retention. Only its ID
  appears in Temporal history.
- The Context Inspector (UI-M09) reads envelope metadata, not the raw prompt, by default (H§11).


_Source: docs/CONTEXT_ENGINE.md._
