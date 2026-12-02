# RelayForge context engine

Status: design baseline derived from H§6, with H§7 (state), H§9 (privacy), H§12 (measurement) and H§13
(token metrics). Nothing here is implemented or measured. Token numbers are the handoff's
illustrative figures or labelled proposals. The efficiency of the engine is a hypothesis until the
measurement plan in section 14 is run.

ID prefix owned by this document: `CTX`. Other prefixes (INV, RF, T01..T28, ADR, STM, DSP, DATA, API,
ERR, PORT, EVAL, UI, NFR, SPK, HAR, SEC, THR) are cited by name only.

## 1. Purpose and boundaries

The context engine builds the bounded, sanitized, versioned input for one model inference. It is the
`ContextBuilder` port (H§3): tenant, actor, run revision, task and token budget in; a context envelope
and provenance out. It does not call the model (the Pi gateway does, see
[AGENT_HARNESS.md](AGENT_HARNESS.md)), does not decide policy ([SECURITY.md](SECURITY.md)), and does not
own authoritative state (PostgreSQL does, INV-03).

Authority rule (H§6): summaries and compressed context are advisory. Policy, privacy and authorization
checks always use current authoritative facts, never the model-visible context.

## 2. Memory types

| Type | Holds | Owner | Lifetime | In model context? |
|---|---|---|---|---|
| Working context | The envelope for one inference: instructions, current task and state, capability descriptors, selected evidence, compacted history | Context engine (disposable) | One inference. A reference to it is stored for audit and the Context Inspector | Yes, by definition |
| Execution memory | Run status, plan and step revisions, commands, action intents, receipts, budget counters | Temporal (control flow) and Run Store (business records) | Run lifetime plus retention | Only the projected facts needed for the step |
| Knowledge memory | Tenant-scoped canonical entities with revisions, authorized artifacts, approved retrieval indexes | Run Store, Artifact Store | Retention policy | Selected, minimized, projected facts only |

There is no unbounded conversational append (H§6). History is reduced by projection and by advisory
summaries (section 8). Optional embeddings or pgvector are used only if a measured retrieval benefit
exists (ADR-11).

## 3. Pipeline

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

### 3.1 Stage contract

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

## 4. Context envelope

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

## 5. Token budget: default allocation

Initial working budget: 8,192 total tokens (H§6). The handoff figures are illustrative. They are the
default until provider limits and token accounting are measured (SPK-07).

| Bucket | Default tokens | Contents | Flexible? |
|---|---|---|---|
| Trusted instructions | 1,024 | System instructions, response kinds, output rules | Fixed minimum. Not truncated |
| Current task and state | 1,024 | Goal, step, plan revision, current verified facts, pending approval status, constraints | Mandatory. Not truncated |
| Tool or capability schemas | 1,024 | Descriptors and typed argument schemas for the allowed set | Reduced by listing only capabilities relevant to the step |
| Evidence | 2,048 | Projected rows, counts, citations, retrieval results | Main flexible bucket |
| Recent and compacted history | 1,024 | Last receipts, advisory summaries | Flexible. Donor to evidence |
| Reserved output | 2,048 | Proposal, and reasoning tokens where the model uses them | Floor set by the profile |
| Total | 8,192 | | |

### 5.1 Safety margin

The handoff requires a safety margin but its illustrative figures sum to exactly 8,192 and leave no
margin line. This document makes the margin explicit: the working input limit is
`context_limit - reserved_output - safety_margin`, where the default safety margin is 5 percent of the
context limit (410 tokens at 8,192), taken from the flexible buckets (history first, then evidence).
The estimate error is measured against actual provider counts and the margin is adjusted from data. The
5 percent figure is a proposal.

### 5.2 Rebalancing rules

Applied in order at stage 8:

1. Instructions and current task and state are reserved first. They are mandatory.
2. Output reserve is set from the profile output cap. It is not reduced below the profile floor. If the
   profile reports reasoning tokens, the output reserve covers them (a reasoning-heavy profile shifts
   tokens from evidence to output).
3. Schema bucket shrinks to the descriptors of capabilities relevant to the step. Unused tokens go to
   evidence.
4. Unused tokens from any bucket go to evidence first, then history.
5. If evidence plus history exceed their share, history shrinks first (advisory content), then evidence
   is reduced by relevance rank and by deterministic projection (fewer rows plus counts and an explicit
   truncation indicator).
6. If mandatory content (rules 1 and 2) still does not fit, return CONTEXT_BUDGET_EXCEEDED. Do not
   truncate it.
7. Rebalancing uses actual token accounting from previous calls (estimated versus actual input) and
   observed tool or schema overhead.

### 5.3 Profiles for other context sizes

Other sizes are available only when the pinned model profile declares support for them (H§6). The
splits below are illustrative proposals, not measured.

| Bucket | 4K (4,096) | 8K (8,192) | 16K (16,384) | 32K (32,768) |
|---|---|---|---|---|
| Instructions | 768 | 1,024 | 1,024 | 1,024 |
| Task and state | 768 | 1,024 | 1,536 | 2,048 |
| Schemas | 512 | 1,024 | 1,536 | 2,048 |
| Evidence | 1,024 | 2,048 | 6,144 | 14,336 |
| History | 256 | 1,024 | 2,048 | 4,096 |
| Output reserve | 768 | 2,048 | 4,096 | 9,216 |

The 4K profile is likely to hit CONTEXT_BUDGET_EXCEEDED for steps with several mandatory facts. The
correct response is decomposition into smaller steps, not truncation.

## 6. Mandatory facts and CONTEXT_BUDGET_EXCEEDED

Mandatory items (H§6): mandatory facts for the step, policy constraints, any pending approval and its
bound action summary, provenance for every cited fact. Stage 10 checks them by ID against the step's
declared mandatory set (from the contract and step definition). The check is by identity, not by
whether text "looks present".

If they do not fit, the engine returns CONTEXT_BUDGET_EXCEEDED with the list of IDs and token sizes.
The harness then decomposes the step (smaller subset of records per step, then aggregation by
deterministic code) or stops. The engine never drops a mandatory item silently, never shortens its
value, and never replaces it with a summary.

## 7. Deterministic projection and compression

Projection is code, not a model. Rules:

- Decimals and currency are carried as typed strings with currency code, for example
  `{"amount":"50000.00","currency":"INR"}`. No float conversion, no rounding, no locale formatting. Units
  are carried with the value.
- Counts and aggregates are computed by deterministic code from authorized rows and carried with the
  row-set identity and version, so that the model never sums values.
- Row selection is by deterministic ordering and relevance rules (for example all unmatched rows up to a
  cap, then count of the rest). The shown and total counts are included (CTX-13).
- Citations replace repeated text: a record is included once and referenced by citation ID.
- Compression is lossless for mandatory fields. Lossy steps (dropping non-mandatory fields, collapsing
  rows) always emit a truncation indicator.
- Projection output is a pure function of its inputs, so replays and tests are exact (T18).

## 8. Advisory summaries

A summary may represent older history that is not authoritative (stage 7). Constraints:

- Structured and reviewed: a fixed schema (facts, decisions, open questions), not free narrative. Where
  a model generates a summary, it is generated from sanitized projected material and its output goes
  through the same privacy filter.
- Carries `source_revisions[]` (entity, receipt, artifact versions it was derived from) and a stale
  flag derived from them.
- Labelled advisory in the prompt. It cannot be the only source of a mandatory fact. It cannot carry
  policy.
- Invalidated when any source revision, permission, contract or policy changes (section 12).
- Raw policy is not enforced through an LLM summary (H§6). Policy is evaluated by deterministic code
  from current versions.

## 9. Trusted instructions and untrusted evidence

Prompt construction separates two zones:

- Trusted zone: instruction set from an immutable prompt version, response kind rules, the schema of
  the output, and the allowed capability descriptors. Authored by RelayForge or by an authorized admin
  through a versioned change.
- Untrusted zone: everything derived from data. Retrieved documents, file content, SQL rows, tool and
  MCP output, operator free text, prior model text, summaries. Each block sits inside explicit
  delimiters with a block ID and a source label, and the trusted zone states that block content is
  data and not instructions (H§6, H§9).

Rules:

- Delimiters are generated per request with an unguessable token, and any occurrence of the delimiter
  inside data is escaped or rejected.
- Untrusted text never appears in the trusted zone. Operator `clarify` answers are untrusted data.
- Prompt wording is a hint, not a control (H§9). Controls are the capability set, policy, validation and
  the final authorization. Injection tests assert that a hostile document leads to zero connector calls
  (T07).
- Tool and MCP output are untrusted even from an approved server (H§9).

## 10. Retrieval

Per ADR-11, initial retrieval is PostgreSQL full-text search over tenant-scoped records. Optional
pgvector only after measured benefit.

- Scope: every query is bound to tenant (RLS, DATA), and filtered by the actor's permissions, data
  class ceiling, and "current version only" flag. Superseded revisions are excluded from active
  retrieval and from the index used for context (INV-06).
- The query text comes from deterministic code or from a typed field of a proposal, not from raw model
  text concatenated into SQL. Parameters are bound.
- Additional data beyond the initial context comes from approved narrow read capabilities (H§6). The
  model does not get filesystem or network access.
- Results are projected (section 7), ranked deterministically, and carry truncation indicators. A
  partial result is never presented as exhaustive.
- Citations: each cited item resolves to `(source type, source ID, version, content hash, locator)`. A
  citation is valid only if the caller is authorized for that exact row or artifact version now, and
  the cited text or value matches the stored content at that version (CTX-23). Unresolvable citations
  invalidate the proposal that uses them (HAR validation step 11).
- The index updates in the same invalidation scheme as caches (section 12).

## 11. Versioned memory update

Model: stable entity ID, current revision pointer, immutable revision history within retention (H§6).

Update procedure:

1. Only a verified source may produce a canonical update: an authorized adapter read verified by the
   independent verifier, or an authorized human action. A model guess is rejected as a canonical update
   (CTX-25).
2. The writer supplies the expected revision. The update is compare-and-swap (INV-08). Mismatch: reject
   with a conflict.
3. In one transaction: write the new revision, move the current pointer, increment the version, audit
   old and new provenance (references, avoiding duplication of PII), and mark dependent plans,
   approvals, activations, summaries, index entries and cache entries stale. If one transaction is not
   possible for a dependent store, a monotonic invalidation version is bumped in the transaction and
   checked synchronously at every read and dispatch (H§6, H§7).
4. Approval effectiveness is a function of current dependency versions, even if the invalidation
   projection has not refreshed (H§7).

### 11.1 Worked example: amount 50,000 revision 7 to 75,000 revision 8

```mermaid
sequenceDiagram
  autonumber
  participant Src as Verified source (adapter read + verifier, or authorized human)
  participant Svc as Memory service
  participant DB as Run Store
  participant Inv as Invalidation (same transaction or version bump)
  participant Infl as In-flight inference (envelope has amount rev 7)
  participant WF as Workflow
  participant Ctx as Context builder
  participant App as Approval for action bound to rev 7
  Note over DB: entity E current = rev 7, amount 50,000.00
  Src->>Svc: update E to 75,000.00, expected revision 7, provenance
  Svc->>DB: compare-and-swap on revision 7
  alt revision is not 7
    DB-->>Svc: conflict
    Svc-->>Src: rejected, no write
  else revision is 7
    DB->>DB: insert rev 8 (75,000.00), pointer to rev 8, rev 7 kept as history
    DB->>Inv: mark stale: plans, approvals, activation scope, summaries, index, caches that depend on E rev 7
    Inv->>App: approval bound to rev 7 no longer dispatchable
    DB-->>Svc: committed (rev 8), audit records old and new references
  end
  Infl-->>WF: proposal returns, envelope vector says E rev 7
  WF->>DB: check vector against current (E is rev 8)
  WF-->>WF: discard proposal as stale, no authority
  WF->>Ctx: rebuild context
  Ctx->>DB: load current facts (E rev 8 only)
  Ctx-->>WF: new envelope, E rev 8 = 75,000.00, rev 7 not included
  Note over DB: rev 7 stays readable as authorized historical evidence
```

Outcomes: only revision 8 enters active context and retrieval. Revision 7 remains available as
authorized history under retention (INV-07). An approval for revision 7 is not dispatchable. A new
action on revision 8 needs a new approval (INV-10, T09, T10).

### 11.2 Deletion, correction, supersession, expiration, legal retention

These are different operations with different effects (H§6):

| Operation | Active context and index | History | Audit |
|---|---|---|---|
| Correction | New revision replaces the value | Old revision kept, marked corrected | Reference to both |
| Supersession | Newer verified revision replaces | Old kept | Reference to both |
| Expiration | Removed from active use by TTL | Kept or purged per policy | Reference kept |
| Deletion or erasure | Active, index, cache and artifact references removed | Expired under policy. Temporal history and backups addressed by retention. No promise of instant removal from immutable backups | Minimal safe references kept. Mandatory audit is not erased without an authorized retention process |
| Legal retention | Not active | Held and flagged | Kept |

Sensitive raw content is never stored in Temporal history (H§6, H§7).

## 12. Invalidation

Invalidation is driven by the version vector. Events and the objects they invalidate:

| Change | Plans | Approvals | Activation | Summaries | Index and retrieval | Caches | In-flight proposals |
|---|---|---|---|---|---|---|---|
| Entity revision superseded | Those using the entity | Bound to the old revision | If manifest depends on it | Sourced from old revision | Old rev excluded | Entries keyed by old rev | Discarded on return |
| Goal revised | Dependent | Dependent | No | Dependent | No | Dependent | Discarded |
| Plan revision changed | Old | Bound to old plan revision | No | Dependent | No | Dependent | Discarded |
| Permission or grant changed | Affected | Affected actor or reviewer | No | Entries built under old grants | Re-filter | Entries keyed by old permissions | Discarded |
| Contract revision changed | Affected | Affected | Yes (INV-15) | Affected | No | Affected | Discarded |
| Policy or privacy version changed, revocation epoch | Affected | Affected | Yes | Affected | Re-filter | Affected | Discarded |
| Capability descriptor or connector fingerprint changed | Affected | Affected | Yes | No | No | Descriptor cache | Discarded |
| Model or prompt profile changed | No | No | Yes | No | No | Provider prompt cache | Discarded |
| Artifact deleted or expired | No | No | No | Sourced from it | Removed | Removed | Discarded if cited |

"Discarded" means the proposal on return is not authoritative and the harness rebuilds context (HAR
section 11). Invalidation is checked synchronously at read and dispatch, so correctness does not depend
on an asynchronous job having run.

## 13. Cache scoping

Only sanitized material is cached (H§6). Every cache entry key includes:

- tenant
- identity or permission-set version (the actor's effective grants)
- the dependency vector entries the content depends on (entity revisions, contract, policy, privacy,
  revocation epoch)
- data classification ceiling and destination class
- for model-visible fragments: model profile and prompt version

Rules:

- A key never lacks the tenant. A cache without tenant scoping is a defect (T06, T18).
- Entries are never shared across tenants, identities with different permission sets, or revisions.
- Cache contents are sanitized output of stage 5 and later. Raw records are not cached.
- Entries expire by TTL and by invalidation (section 12). Erasure removes them (CTX-29).
- Provider-side prompt caching is optional and used only if the provider terms and data policy allow
  it for the data class (H§6). It is off by default. The cacheable prefix contains only the trusted
  zone unless the data class permits otherwise.
- The browser query cache is keyed by tenant, identity and scope and cleared on logout and workspace
  switch (H§11, UI).

## 14. Token accounting

Model token metrics distinguish (H§6, H§13):

| Metric | Source | Notes |
|---|---|---|
| Estimated input tokens | Local estimation strategy from the profile | Used for reservation and allocation |
| Actual input tokens | Provider usage report | Only when reported |
| Actual output tokens | Provider usage report | Only when reported |
| Cached input tokens | Provider usage report | Only when reported and only if prompt caching is on |
| Reasoning tokens | Provider usage report | Only when reported |
| Unknown | No report, timeout, partial stream | Counted conservatively against budget (HAR section 9). Cost is "unknown", not zero |

The ledger stores estimated and actual side by side so the estimator error is measurable. The Context
Inspector shows both, labels unknown values as unknown, and never fabricates cost (H§11).

## 15. Measurement plan for context efficiency

Claim to test: the pipeline reduces tokens per verified task result against an uncompressed baseline
without reducing correctness. This is a hypothesis.

Design:

- Same model profile, same prompt version, same task, same frozen input snapshot, same privacy filter
  and same output schema in both arms (EVAL context-efficiency metric, H§12).
- Baseline arm: the same sanitized, authorized records included uncompressed (full selected rows, no
  projection, no summaries, all allowed capability descriptors). Privacy filtering is not removed from
  the baseline.
- Engine arm: the full pipeline.
- Metrics: actual input and output tokens (provider-reported), estimated input, cached and reasoning
  tokens where reported, unknown count, number of model calls to verified completion, business
  correctness by deterministic graders, truncation failures, CONTEXT_BUDGET_EXCEEDED count.
- Report reduction as `(baseline - engine) / baseline` on actual tokens, with sample count, repeated
  runs, spread (p50 and p95 where sample size allows), model, hardware or provider, date and
  configuration hashes.
- If the baseline does not fit the context window, report "baseline does not fit". Do not report an
  infinite or inflated saving. Use a larger-window profile for the baseline arm, labelled as such.
- Accuracy delta is reported next to the token reduction. A token reduction with a correctness drop is
  a failure of the engine, not a saving.
- Holdout data is not used to tune the engine (H§12).
- No figure is published without the run artifacts. Unknown usage is reported as unknown.

## 16. Requirements table

| ID | Requirement | Source (H§) | Verification | Owner role | INV |
|---|---|---|---|---|---|
| CTX-01 | Working context, execution memory and knowledge memory MUST be separate. Working context MUST be disposable per inference. | H§6 | T18 | Backend | INV-03 |
| CTX-02 | The engine MUST NOT append conversation history without bound. | H§6 | T18 | Backend | INV-05 |
| CTX-03 | The pipeline stages MUST run in the order in section 3, with privacy filtering before projection and summaries. | H§6 | T08, T18 | Backend | INV-05 |
| CTX-04 | Stage 1 MUST load the latest verified facts by version. Unverified values MUST NOT be used. | H§6 | T10, T18 | Backend | INV-06 |
| CTX-05 | Stale and duplicate records MUST be excluded from active context. | H§6 | T10, T18 | Backend | INV-06 |
| CTX-06 | Fields MUST be classified and minimized to the step's allowlist. An unknown class MUST be denied. | H§6, H§9 | T08 | Security | INV-05 |
| CTX-07 | A privacy component error MUST fail closed with no unfiltered fallback. | H§9 | T08, T19 | Security | INV-05 |
| CTX-08 | Projection MUST preserve exact decimal, currency and unit values and MUST NOT use floats or model arithmetic. | H§6, H§9 | T03, T18 | Backend | INV-05 |
| CTX-09 | Summaries MUST be advisory, carry source revisions, and MUST NOT be the sole source of a mandatory fact or of policy. | H§6 | T18 | Backend | INV-05, INV-06 |
| CTX-10 | The envelope MUST carry a dependency version vector. | H§6 | T10, T18 | Backend | INV-05 |
| CTX-11 | The envelope MUST carry the allowed capability set and the destination classification. | H§6 | T07, T08 | Backend | INV-04, INV-05 |
| CTX-12 | The envelope MUST carry provenance for each cited fact. | H§6 | T18 | Backend | INV-05 |
| CTX-13 | The envelope MUST carry explicit truncation indicators. Partial data MUST NOT be presented as exhaustive. | H§6 | T18 | Backend | INV-05 |
| CTX-14 | The envelope MUST carry the budget ledger (allocation, estimate, output reserve, margin, run remaining). | H§6 | T18, T19 | Backend | INV-17 |
| CTX-15 | The default allocation MUST follow section 5 for an 8,192-token profile and be rebalanced from provider limits and actual accounting. | H§6 | T18 | Backend | INV-05 |
| CTX-16 | Rebalancing MUST follow the rules in section 5.2. | H§6 | T18 | Backend | INV-05 |
| CTX-17 | A safety margin MUST be reserved. | H§6 | T18, T24 | Backend | INV-17 |
| CTX-18 | 4K, 16K and 32K profiles MUST be used only when the pinned profile declares support. | H§6 | T18 | Backend | INV-05 |
| CTX-19 | Mandatory facts, policy constraints, pending approval and provenance MUST NOT be silently truncated. If they do not fit the engine MUST return CONTEXT_BUDGET_EXCEEDED. | H§6 | T18 | Backend | INV-05 |
| CTX-20 | Prompts MUST separate trusted instructions from delimited untrusted evidence. Documents and tool output MUST be treated as data. | H§6, H§9 | T07 | Security | INV-01, INV-04 |
| CTX-21 | Retrieval MUST use PostgreSQL full-text search scoped by tenant, permission, data class and current version. | ADR-11, H§6 | T06, T18 | Backend | INV-06, INV-18 |
| CTX-22 | The model MUST obtain additional data only through approved narrow read capabilities. | H§6 | T07, T21 | Backend | INV-01, INV-04 |
| CTX-23 | Citations MUST resolve to authorized artifact or row versions and to the exact relevant facts. | H§6 | T18, T06 | Backend | INV-05, INV-18 |
| CTX-24 | Memory updates MUST use compare-and-swap on the expected revision and keep immutable history within retention. | H§6, H§7 | T10 | Backend | INV-07, INV-08 |
| CTX-25 | Unverified model guesses MUST be rejected as canonical updates. | H§6 | T10 | Backend | INV-06 |
| CTX-26 | A superseded revision MUST invalidate dependent plans, approvals, activations, summaries, index entries and caches in one transaction or through a synchronously checked invalidation version. | H§6 | T10, T17 | Backend | INV-06, INV-10, INV-15 |
| CTX-27 | After an update, only the newest revision MUST enter active context and retrieval. The older revision MUST remain as authorized history. | H§6 | T10, T18 | Backend | INV-06, INV-07 |
| CTX-28 | Deletion, correction, supersession, expiration and legal retention MUST be distinct operations. | H§6 | T10, T25 | Backend | INV-07 |
| CTX-29 | Erasure MUST remove active, index, cache and artifact references. The system MUST NOT promise instant removal from immutable backups. | H§6, H§13 | T25 | Backend | INV-07 |
| CTX-30 | Caches MUST hold only sanitized material and MUST be scoped by tenant, identity or permission, and version. | H§6 | T06, T18 | Security | INV-18 |
| CTX-31 | Provider prompt caching MUST be optional and used only where allowed. | H§6 | T08 | Security | INV-18 |
| CTX-32 | Token metrics MUST separate estimated input, actual input and output, cached, reasoning and unknown. | H§6, H§13 | T18, T24 | Backend | INV-17 |
| CTX-33 | Unknown usage or cost MUST be recorded as unknown and counted conservatively, never as zero. | H§6, H§13 | T19 | Backend | INV-17 |
| CTX-34 | A proposal returning after a dependency change MUST be invalidated and context rebuilt. | H§6 | T10, T18 | Backend | INV-05, INV-06 |
| CTX-35 | Policy and privacy checks MUST use current authoritative facts, not the summarized context. | H§6 | T18 | Security | INV-04 |
| CTX-36 | Temporal history MUST contain no raw prompt, PII or file content, only opaque references. | H§6, H§7 | T05, T08 | Backend | INV-03 |
| CTX-37 | The Context Inspector MUST show metadata only by default, and MUST label unknown cost as unknown. | H§11 | T27 | UI | INV-05 |
| CTX-38 | Efficiency claims MUST come from the measurement plan against an uncompressed baseline on the same model and task, with accuracy delta and sample size. | H§12, H§14 | T18, T23, T24 | Evaluation | INV-05 |

## Open issues for review

1. H§6's illustrative allocation sums to 8,192 and has no safety margin line, while H§6 also says
   "reserve safety margin". Section 5.1 proposes a 5 percent margin taken from flexible buckets. Owner
   to confirm or set the value from measurement.
2. H§6 says "reviewed structured summary", but does not say who reviews and when. A review step in
   P0 conflicts with automatic summaries. This document treats a summary as "reviewed" if it uses a
   reviewed template and schema and is built from sanitized material, and marks any free-text summary
   as unsupported. FRD must confirm.
3. H§6 says invalidation happens "in one transaction or via an invalidation version checked
   synchronously" without choosing. DATA_MODEL and LLD must choose per dependent store (summaries and
   caches are likely version-checked, approvals transactional).
4. H§6 provider prompt caching: "optional only if allowed". The rule for who decides "allowed" is not
   given. This document makes it off by default and a per-profile setting.
5. H§6 says "tokenizer/estimation strategy" is pinned per profile. The estimator for providers without
   a tokenizer is not specified. SPK-07 must produce one with measured error.
6. H§12 context-efficiency metric asks for "defined uncompressed baseline". This document defines it
   (section 15). EVALUATION_SPEC must adopt or amend the definition.
7. H§6 allows 4K, 16K and 32K profiles but does not say which are in P0. P0 assumes 8K only until a
   profile is verified.
8. The mandatory fact set per step (CTX section 6) must be declared by the contract. H§4 RF-02 does
   not list it among contract fields. FRD or contract schema needs the field.
9. Erasure and Temporal history (H§6, H§13) depend on retention settings that H§13 does not quantify.
   SRD (RET) must set them.

## Cross-references

- Source: H§6, H§7 (versioned persistence, CAS), H§9 (privacy), H§11 (Context Inspector), H§12 (context
  efficiency metric, activation manifest), H§13 (token metrics, audit).
- [README.md](README.md): INV-03, INV-04, INV-05, INV-06, INV-07, INV-08, INV-10, INV-15, INV-17, INV-18.
- [AGENT_HARNESS.md](AGENT_HARNESS.md): proposal validation, stale inference, budgets, failure taxonomy (HAR).
- [SECURITY.md](SECURITY.md): privacy pipeline, egress scanning, pseudonymization, cache isolation (SEC, THR).
- API_CONTRACTS.md: envelope and proposal wire schema, ERR codes. DATA_MODEL.md: entities, entity_revisions, artifacts, dependency_versions (DATA).
- EVALUATION_SPEC.md: context efficiency metric (EVAL). TEST_STRATEGY.md: T03, T05, T06, T07, T08, T10, T17, T18, T19, T23, T24, T25, T27.
- TRD.md: SPK-04, SPK-07. UI_UX_SPEC.md: UI-M09 Context Inspector.
