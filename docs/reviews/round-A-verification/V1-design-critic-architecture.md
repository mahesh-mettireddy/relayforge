# Round A verification, reviewer V1: Design Critic Goldfish (architecture and requirement consistency)

| Field | Value |
|---|---|
| Reviewer | V1 |
| Persona | `design_critic.md` (Design Critic Goldfish), `/projects/sandbox/tools/egm-up/agents/design_critic.md` |
| Mode | REVIEW (verification of prior findings plus new-issue scan) |
| Standard | `feature-spec-standard.md` (Feature Specification Standard), `/projects/sandbox/tools/egm-up/resources/document_standards/feature-spec-standard.md` |
| Upstream EGM revision | a05c9c7c53e92188ba2c10f8f63a59eab19a2572 |
| Reviewed commit SHA | d5e55d56f1ef9c8c295530b373ab052f5860cf9b (branch `review/round-a-verification`, working tree `/projects/sandbox/wt/review-round-a`) |
| Independence mechanism | Fresh-context Kiro reviewer subagent, no author conversation |
| Scoped input files | Targets: `docs/HLD.md` (531 lines), `docs/ADR.md` (510), `docs/TRD.md` (551), `docs/DEPLOYMENT.md` (600). Baseline: `docs/handoff/RelayForge_Kiro_Handoff.md`, `docs/README.md`. Prior findings: `docs/reviews/round-A/A1-design-critic-architecture.md`, `docs/reviews/round-A/RESOLUTION.md`. Cross-reference checks only (grep, no judgement on those documents): `docs/LLD.md`, `docs/DATA_MODEL.md`, `docs/TASKS.md`. Not read: other review reports, CORRECTIONS-* files, git history, implementation code. |

Method: the documents were judged as written. Each A1 finding was re-checked against the current text of the four targets and against the A1 acceptance test. Line numbers refer to the files at the reviewed commit. No file other than this report was written.

## Severity counts

| Severity | Count | IDs |
|---|---|---|
| Blocker | 0 | none |
| Major | 4 | V1-01, V1-02, V1-03, V1-04 (all new or residual findings, section "New and residual findings") |
| Nit | 7 new | V1-05 to V1-11 |

Prior A1 findings (26): 20 RESOLVED, 4 PARTIALLY_RESOLVED (A1-01, A1-04, A1-08, A1-09), 2 CONTESTED_BY_DECISION (A1-14, A1-15), 0 NOT_RESOLVED. The residual of A1-01 is carried as V1-01 and the residual of A1-04 as V1-02, both Major.

## Verdict

**FAIL.** There is no Blocker, and the original Blocker A1-01 is closed for the model path. Four Majors remain unresolved (V1-01 to V1-04), so the PASS condition is not met. Each Major has a small, local edit (see below).

## Per-finding verification

| A1 ID | Orig. severity | Status | Evidence in current targets | Remaining gap |
|---|---|---|---|---|
| A1-01 | Blocker | PARTIALLY_RESOLVED | The gateway now sits only on internal networks: DEPLOYMENT.md:58-68 (`model-internal` internal, `model-egress` has `egress-proxy` as the only member), :73, :80, test at :81. HLD.md:42 (COMP-30), :23 (COMP-11), :122-137 diagram, B4 in §4. ADR-16 (ADR.md:373-386). DEP-06 (DEPLOYMENT.md:373). SPK-01 step 8 (TRD.md:174) and SPK-08 step 7 (TRD.md:453) test the proxy path. The bypass counterexample is closed for the gateway. | Items 3 of the A1 correction (worker connector destinations, API JWKS fetch) have no mechanism: DEPLOYMENT.md:79-80, :299, :579, ADR.md:380, :499 (OI-12). See V1-01. |
| A1-02 | Major | RESOLVED | The reconciler container is gone. HLD.md:17 (COMP-05 is a workflow plus Schedule on the worker, no adapter ports of its own), HLD.md:16 (relay is delivery only), HLD.md:263 text and §8 row 1 (Temporal owns timers and reconciliation), approval expiry owned by the workflow timer (HLD.md:17). ADR-17 (ADR.md:387-402), DEP-27 (DEPLOYMENT.md:394). COMP-06 inbound lists only COMP-04 and COMP-07 (HLD.md:18). | A cross-reference nit in LLD (V1-10). |
| A1-03 | Major | RESOLVED | COMP-03 never runs adapters, validation, Presidio or model calls and never calls Temporal (HLD.md:15). COMP-10 runs Presidio only in the worker (HLD.md:22). COMP-15 limits COMP-03 to registry records and moves validation to a worker job (HLD.md:27). Contract `api-has-no-adapters-or-temporal` (HLD.md:279) and the T02 check (HLD.md:286). Dependency lines in DEPLOYMENT.md:190. | The image identity is ambiguous (V1-05). |
| A1-04 | Major | PARTIALLY_RESOLVED | One `entrypoints` package per process and the single composition rule (HLD.md:234-236, :283, :296-303). `domain` stdlib only, `application` allowlist (HLD.md:273-274). `layers` contract (HLD.md:275). Relay and migrate use cases in `application` (HLD.md:265). Closed issues recorded (HLD.md:477-489). | The contract list does not enforce the stated rule that `api` and `worker` reach infrastructure only through ports. See V1-02. |
| A1-05 | Major | RESOLVED | ADR-18 (ADR.md:404-415). TRD-16 (TRD.md:121), SPK-04 steps 1, 5 and 3 (TRD.md:293-310: explicit configuration, injected analyzer error, network-disabled start, model-removed start). Worker readiness fails closed when the model is absent (DEPLOYMENT.md:150, DEP-26 at :393). T02 check (DEPLOYMENT.md:190). Compatibility row (TRD.md:76-78). | none |
| A1-06 | Major | RESOLVED | Docker VM allocation recorded (TRD.md:53). Budget compared with the VM, not host RAM (TRD.md:469, :495). Missing rows added: `egress-proxy`, `dex`, `example-postgres`, `example-mcp`, build-time peak, schema job (TRD.md:471-491). SPK-08 criterion now sums container limits against the VM allocation, with host free memory as a second criterion (TRD.md:455-462). Total row arithmetic checks (low 2,380, high 5,840 MB, stated as 2,400 to 5,900). ADR-15 and DEP-10 (DEPLOYMENT.md:377). Hosted 16 GB runner added as option E (TRD.md:507) and in ADR-15. | none |
| A1-07 | Major | RESOLVED | TRD option C now excludes the example database (TRD.md:505). ADR-15 decision 2 (ADR.md:355-356). Networks: `demo` holds `example-postgres`, `data` does not (DEPLOYMENT.md:64-66). HLD.md:36 and the §3 notes. | none |
| A1-08 | Major | PARTIALLY_RESOLVED | SPK-08 split into a phase-0 partial run and a full run (TRD.md:412-418), with the order stated (TRD.md:140). Time boxes per spike (TRD.md:136). DEPLOYMENT §11 decision rule names the partial run (DEPLOYMENT.md:409). | Latest finish times in IST and the provider-key decision deadline are deferred to TASKS.md (TRD.md:136), and TASKS.md holds none (its line 139 states only that the key does not exist). TASKS.md:68 also makes the SPK-08 task depend on the Compose skeleton (TASK-16), which contradicts "phase 0, before other spike results are trusted". See V1-04 and V1-11. |
| A1-09 | Major | PARTIALLY_RESOLVED | ADRs added for the proxy, IdP, egress control and service authentication: ADR-16, ADR-19, ADR-20 (ADR.md:373-445). Temporal access is limited to the `control` network (DEPLOYMENT.md:62, DEP-05 at :372). The "ADR required" wording in the targets now cites ADR IDs for those four. | Worker versioning mechanism, backup encryption and key custody, and TLS certificate source still have no ADR: ADR.md:502, DEPLOYMENT.md:580, :583, :587. DEP-21 (DEPLOYMENT.md:388) says backups MUST be encrypted without naming a mechanism. See V1-09. |
| A1-10 | Major | RESOLVED | API readiness checks only the application database (DEPLOYMENT.md:148). Worker no longer depends on the gateway (DEPLOYMENT.md:150). Gateway stays ready with `model_available=false` (DEPLOYMENT.md:151). Smoke job reaches ready without a key (DEPLOYMENT.md:158-160 text, :326 `smoke.yml`). DEP-26 (DEPLOYMENT.md:393). HLD.md:461 row, :463 row. | A small HLD/DEPLOYMENT inconsistency (V1-06). |
| A1-11 | Major | RESOLVED | `temporal-schema` one-shot job (DEPLOYMENT.md:48 service row, :147 and :166-175, DEP-29 at :396). `migrate` has no Temporal credentials (DEPLOYMENT.md:47, :172). HLD COMP-25 and COMP-29 (HLD.md:37, :41) and the §3 diagram has no `MIG --> TPG` edge. `temporalio/server`, not `auto-setup` (TRD.md:19, ADR-15). | none |
| A1-12 | Major | RESOLVED | COMP-28 (HLD.md:40). `example-mcp` service on `demo` (DEPLOYMENT.md:54, :66). TRD-19 (TRD.md:124). SPK-05 step 4 (TRD.md:332): streamable HTTP, image pinned by digest, no stdio. Production MCP is an external endpoint (HLD.md:40). | none |
| A1-13 | Major | RESOLVED | `SecretResolver` port is in COMP-07, COMP-14 and COMP-15 (HLD.md:19, :26, :27). Provisioning without a worker restart and typed failure on a missing file (DEPLOYMENT.md:123). DEP-28 (DEPLOYMENT.md:395). Separate read and write references (HLD.md:27). | none |
| A1-14 | Major | CONTESTED_BY_DECISION | D-A06 / ADR-15 decision 4 keep one worker process with five task queues (ADR.md:358). The consequence is stated openly: the GIL is shared, so CPU-bound Presidio can delay workflow tasks (ADR.md:362). The A1 acceptance test is now SPK-02 step 12 (TRD.md:235) and the pass criterion (TRD.md:246, "No workflow-task or heartbeat timeout under the Presidio load"). Revisit trigger names the split into process types (ADR.md:371). | Accepted as a measured risk. The queue design itself has a separate inconsistency, see V1-03. |
| A1-15 | Major | CONTESTED_BY_DECISION (partly resolved) | RESOLUTION limits this fix. Done: HLD alternatives section (HLD.md:497-514) pointing to ADR-15..ADR-22, which carry rejected options with reasons; ADR-15 is now a decision with rejected options (ADR.md:365-370); TRD option B adds the CLI development server with limits (TRD.md:503). | ADR-02, ADR-08, ADR-10, ADR-11 still say "None recorded in handoff" (ADR.md:76 and peers), and HLD.md:497 states it adds no alternative. Rows for composition placement, health decoupling and MCP placement name no compared option. This follows RESOLUTION and is not a defect of the correction. Residual against the standard: Nit. |
| A1-16 | Major | RESOLVED | DEP-RB-03 now has a reconcile-only mode: `temporal` plus one worker serving only `rf-workflow` and `rf-read`, `relay` and `api` stopped (DEPLOYMENT.md:493-494), full worker started in step 5 (DEPLOYMENT.md:501), DEP-21 (DEPLOYMENT.md:388), verification by an adapter call counter (DEPLOYMENT.md:504). | Two small gaps (V1-08). |
| A1-17 | Nit | RESOLVED | CLI version and Desktop version separated, free memory dated (TRD.md:45-54). | none |
| A1-18 | Nit | RESOLVED | Pre-spike facts recorded (TRD.md:20, :62), Node 22.19.0 bound (TRD.md:20, :62, DEPLOYMENT.md:191), `pi-telemetry` inspection in SPK-01 step 8 (TRD.md:174), ADR.md OI-02 (:490). | none |
| A1-19 | Nit | RESOLVED | COMP-06 inbound, COMP-03 outbound (no Temporal), COMP-18 and COMP-21 zones corrected (HLD.md:18, :15, :30, :33). Every edge in the §3 diagram has a matching cell in §1. | none |
| A1-20 | Nit | RESOLVED | Admission commit writes CREATED then QUEUED (HLD.md:344) with an explanatory sentence (HLD.md:385). | none |
| A1-21 | Nit | RESOLVED | One decision: the api image serves assets (DEPLOYMENT.md:38, :189 row "Frontend", HLD.md:15, TRD.md:516). | none |
| A1-22 | Nit | RESOLVED | COMP-19 states the shared poller (HLD.md:31). Pool budget counts SSE pollers (DEPLOYMENT.md:136). SPK-06 records the connection count (TRD.md:371). | none |
| A1-23 | Nit | RESOLVED | `.gitattributes` rule (TRD-17 at TRD.md:122, TRD.md:59, DEPLOYMENT.md:192). Symlink tests in Linux containers. | none |
| A1-24 | Nit | RESOLVED | DEP-RB-03 step 1 cites `rf_backup` with BYPASSRLS and the empty-dump trap (DEPLOYMENT.md:466-467), `backup` volume (DEPLOYMENT.md:106), SPK-03 step 8 row-count round trip (TRD.md:284). | none |
| A1-25 | Nit | RESOLVED | Option B and the compatibility row cite the Temporal docker-compose repository and the visibility page (TRD.md:74, :503, :75). | none |
| A1-26 | Nit | RESOLVED | TRD-18 makes the Pydantic model the single schema owner (TRD.md:123), SPK-01 step 4 (TRD.md:155), ADR-03 row (TRD.md:20). | none |

## New and residual findings

### V1-01 Production profile cannot reach connectors or its IdP, and DEP-06 forbids the only path

- **Severity:** Major (residual of A1-01 item 3)
- **Section:** DEPLOYMENT.md §2 (lines 73, 79-80), §8.4 (line 299), §10 DEP-06 (line 373), §13 issue 3 (line 579); ADR.md ADR-16 "Open" (line 380) and OI-12 (line 499); HLD.md §3 note on production allowlisting and §10 issue 4.
- **Counterexample:** An operator builds the `production` profile exactly as written. `worker` sits only on `control`, `data`, `model-internal`, `demo` (not present in production) and `obs`, all internal. `api` sits only on `app` (internal). The worker therefore cannot open a connection to any customer enterprise system, which is the product's purpose, and the API cannot fetch JWKS from the "configured OIDC IdP required" (DEPLOYMENT.md:25 profile row). The operator "fixes" this by attaching `worker` and `api` to a non-internal network, which breaks DEP-06 ("workers... MUST NOT join any network with external connectivity") and the A1-01 test at DEPLOYMENT.md:81. Both ADR-16 and the DEPLOYMENT issue list say the mechanism is undecided. DEP-01 and DEP-03 (L1 tier) require the production profile to be documented, and today it is documented in a form that cannot work.
- **Proposed edit:** Add a short ADR (for example ADR-24) and edit DEPLOYMENT §2 to add two allowlisting proxies built the same way as `egress-proxy`: a `connector-proxy` (hostname allowlist taken from validated connector revisions, CONNECT or HTTPS only) and an `idp-proxy` or a shared proxy limited to the configured issuer and JWKS host. Each is the only member of its own non-internal network. Reword DEP-06 and the §2 rules to say "no component except an allowlisting proxy". If the team chooses not to decide now, state in DEP-03, §8.4 and HLD §3 that the production profile is reference-only and does not claim connector or IdP connectivity, and remove the `WK --> ES` and `API -.-> IDP` edges from the §8.4 diagram.
- **Acceptance test:** Document check: DEP-06, §2 rules and §8.4 agree on how `worker` reaches a connector host and how `api` reaches a JWKS host, and every non-internal network lists only proxies. Executable (T21, T28): from `worker` in the production profile, a non-allowlisted host fails, an allowlisted connector host succeeds through the proxy, and `docker network inspect` shows no service except the proxies on a non-internal network.

### V1-02 The import-linter contracts do not enforce "api and worker reach infrastructure only through ports"

- **Severity:** Major (residual of A1-04)
- **Section:** HLD.md §5 (lines 265, 275) and §5.1 (lines 267-286).
- **Counterexample:** HLD.md:265 says "`api` and `worker` reach infrastructure and forge only through ports injected by their entry point" and "Forbidden: any arrow not drawn". The diagram draws no `api -> infrastructure` or `worker -> infrastructure` arrow. The contract list, however, expresses direction as one `layers` contract with `api | worker` above `infrastructure | forge` (HLD.md:275), which permits any higher layer to import a lower one. The only `forbidden` contracts on `api` target `forge`, the Temporal client, `presidio_*`, `spacy` and model SDKs (HLD.md:279). A developer writes `from relayforge.infrastructure.db.session import get_session` in an API route. `lint-imports` exits 0, and the route is now coupled to SQLAlchemy and the concrete session class, so the port boundary that ADR-10 relies on has eroded. The same applies to `worker` activities importing `infrastructure.db`.
- **Proposed edit:** Add a forbidden contract `api-and-worker-use-ports`: `relayforge.api` and `relayforge.worker` MUST NOT import `relayforge.infrastructure` or `relayforge.forge` (only `entrypoints` may). Keep `layers` for the remaining direction. Update the diagram note to match.
- **Acceptance test:** Skeleton repository with the contract file: a deliberate import of `relayforge.infrastructure` from `relayforge.api.routes` and from `relayforge.worker.activities` each makes `lint-imports` exit non-zero (T01). An import from `relayforge.entrypoints.api` passes.

### V1-03 Presidio's separate concurrency limit does not exist if `plan_next_step` builds context inside the `rf-model` activity

- **Severity:** Major
- **Section:** HLD.md COMP-07 (line 19), COMP-08 (line 20), COMP-10 (line 22), §7 sequence (lines 345-350); ADR.md ADR-15 decision 4 and consequence (lines 358-362); DEPLOYMENT.md line 43; TRD.md SPK-02 step 12 (line 235).
- **Counterexample:** D-A14 defines the Planner as one `plan_next_step` activity that builds context and calls the gateway, and HLD COMP-08 places it on `rf-model` (line 20). COMP-10 says Presidio runs on `rf-privacy` (line 22), and the sequence at HLD.md:347-350 shows context build, Presidio and the model call inside the one `plan_next_step` step. A Temporal activity runs on exactly one task queue. If Presidio runs as a function call inside the `rf-model` activity, queue `rf-privacy` receives no work and the concurrency limit on `rf-model` governs CPU-bound Presidio and slow model I/O together. ADR-15's stated benefit, "separate queues allow separate concurrency limits for Presidio, model, read and write work" (ADR.md:361), then does not hold. A burst of context builds starves model calls, or the opposite, and the SPK-02 step 12 measurement cannot tell the two designs apart.
- **Proposed edit:** Choose one. Either (a) split `plan_next_step` into a `build_context` activity on `rf-privacy` and a `call_model` activity on `rf-model`, sequenced by the workflow (COMP-08 stays the owner of plan revisions), or (b) delete `rf-privacy` from the queue list and state that Presidio is bounded by an in-process semaphore inside the `rf-model` activity. Update COMP-07, COMP-08, COMP-10, ADR-15 and DEPLOYMENT.md:43 to match.
- **Acceptance test:** Document check: each of the five queues has at least one named activity in the HLD, and no activity spans two queues. Executable (SPK-02 step 12): with the concurrency of `rf-privacy` set to 1 and `rf-model` to 8, N concurrent plan steps show at most one Presidio call at a time and model calls continue while the privacy queue is saturated.

### V1-04 ADR-23 (hosted runners as the test laboratory) contradicts TRD, DEPLOYMENT and ADR-15 and is not integrated

- **Severity:** Major
- **Section:** ADR.md ADR-23 (lines 474-482) and index (lines 12-34, no ADR-23 row); TRD.md §7.1 (lines 138-140), §7.3 step 1 (line 198), §7.9 (lines 412-463); DEPLOYMENT.md DEP-18 (line 385), §11 (lines 399-409), DEP-RB-01 (lines 417-425); ADR.md ADR-15 decision 5 (line 359). Cross-reference: TASKS.md:68.
- **Counterexample:** ADR-23 states that the full stack "is not started locally until the owner confirms adequate resources" and that resource-heavy verification runs on `ubuntu-24.04` hosted runners (ADR.md:477). TRD §7.1 and §7.3 still instruct the implementer to start Docker Desktop on the Windows host and measure `.wslconfig`, the Docker VM allocation and host free memory (TRD.md:139, :198, :430-436). SPK-08's pass criteria are written against the Docker VM allocation (TRD.md:455-462). DEPLOYMENT §11 option A (local self-host) is decided by "SPK-08 passes on that platform" (DEPLOYMENT.md:409). If SPK-08 runs on a hosted runner as TASKS.md:68 plans, the result says nothing about the owner's 3.9 GB VM, and ADR-23's own sentence "a hosted-runner result does not verify a requirement about a different host" (ADR.md:481) blocks using it for hosting option A. In practice nobody can satisfy both texts. Further defects in the record: the ADR-23 context cites 1.1 GB free RAM, while the TRD records 0.37 GB at the re-check (TRD.md:47 row); ADR-23 is absent from the ADR index and from the cross-reference lists (HLD.md:531, TRD.md:546 say ADR-01..ADR-22); TRD.md:138 says new ADRs start at ADR-23, which now collides; the heading at ADR.md:484 is glued to `---`; and TASKS.md:68 makes SPK-08 depend on the Compose skeleton (TASK-16), against D-A07 (phase 0, before other spike results are trusted for hosting).
- **Proposed edit:** Add ADR-23 to the index and the cross-reference lists, and change TRD §7.1 to "new ADRs are ADR-24 and later". In TRD §7.1, §7.9 and DEPLOYMENT §11 and DEP-18, state which environment each SPK-08 run uses: the hosted runner for the stack footprint and the owner's host for hosting option A, and say that option A needs a separate host measurement or is not selectable without it. Align the 1.1 GB figure with TRD §3. Keep the phase-0 order of D-A07 or record in ADR-23 that it is superseded and why.
- **Acceptance test:** Document check: the ADR index lists ADR-23, the four targets agree on where each spike and SPK-08 run executes, and the hosting decision rule names which measurement supports which option. Grep check: no document claims new ADRs start at ADR-23.

### V1-05 One "Backend image" is named for four services, while Presidio must be present in the worker image only

- **Severity:** Nit
- **Section:** DEPLOYMENT.md lines 41, 42, 43, 47 (service rows) against line 184 ("One image per service") and line 190 ("`presidio_analyzer` and `spacy` are present only in the worker image"); TRD.md ADR-06 row (line 23).
- **Counterexample:** A team builds one `backend` image with one dependency set and four entry points. The import-linter contract passes (the API never imports Presidio), but the API and relay containers contain `spacy`, the model, and the forge adapters, so the A1-03 acceptance check "not importable from the API's dependency set" fails and the 150-400 MB budget for `api` (TRD.md:476) is wrong.
- **Proposed edit:** Name the build targets (for example `backend-api`, `backend-worker`, `backend-relay`, `backend-migrate`) built from one Dockerfile with separate dependency groups, and say in the service table which group each target installs.
- **Acceptance test:** T02 lists each image: `spacy` and the spaCy model exist only in `backend-worker`, `relayforge.forge` exists only in `backend-worker`.

### V1-06 HLD says API readiness carries a Temporal degraded signal, while DEPLOYMENT says the API has no Temporal state

- **Severity:** Nit
- **Section:** HLD.md §9 row "Temporal server" (line 461) against DEPLOYMENT.md §5 `api` row (line 148).
- **Counterexample:** HLD.md:461 says "API readiness stays OK with a degraded-dependency signal (D-A10)". The API has no edge to Temporal (HLD.md:15) and DEPLOYMENT.md:148 says "Temporal state is not part of its readiness". Nobody owns the signal, so an implementer either adds a Temporal client to the API (violating D-A03) or drops the signal.
- **Proposed edit:** In HLD.md:461 replace the signal with "outbox delivery lag visible in the Operations view" (the relay owns it).
- **Acceptance test:** Document check: no cell in HLD §9 names a signal that the HLD §1 table gives no owner for.

### V1-07 The OIDC issuer URL and the internal JWKS path in the demo profile are not reconciled

- **Severity:** Nit
- **Section:** DEPLOYMENT.md line 79; HLD.md §4 B1 and §3 `API -. JWKS .-> DEX`; ADR.md ADR-19 consequence (line 424).
- **Counterexample:** The browser reaches Dex through `caddy` at a public URL, so ID tokens carry that URL as `iss`. The API reaches Dex over `app` at an internal hostname. If the API discovers metadata from the internal URL, the issuer in the metadata may not equal the token `iss`, and the issuer check from B1 either fails or is switched off.
- **Proposed edit:** State that the API is configured with the public issuer string for comparison and an explicit internal `jwks_uri`, or that Dex is configured with the public issuer and `api` resolves the Caddy name on `app`.
- **Acceptance test:** T22 with two demo users: login succeeds, and a token with a wrong `iss` is rejected.

### V1-08 Reconcile-only mode points to an LLD switch that is not defined, and activity-to-queue assignment is open

- **Severity:** Nit
- **Section:** DEPLOYMENT.md line 494 ("The configuration switch is defined in the LLD"); LLD.md (grep for the switch finds no definition; only DSP-09 at line 453 mentions separate queues).
- **Counterexample:** The runbook tells the operator to start a worker serving only `rf-workflow` and `rf-read`, but no document defines the setting. Also, `apply_commands` and short DB activities may run on `rf-workflow` (A1-14 proposal), so a restored run can apply pending commands or cancel before the reconciliation report exists.
- **Proposed edit:** Define one setting (for example a list of enabled queues) in the LLD or DEPLOYMENT, and state which activities run on `rf-workflow`. Say whether restored run workflows may apply commands in this mode.
- **Acceptance test:** T25 as in the runbook, plus an assertion that no command is applied before the reconciliation report is recorded.

### V1-09 Backup encryption, worker versioning and TLS certificate source still have no ADR (residual of A1-09)

- **Severity:** Nit
- **Section:** ADR.md line 502; DEPLOYMENT.md lines 580, 583, 587; DEP-21 (line 388), DEP-14 (line 381).
- **Counterexample:** DEP-21 and DEP-14 are MUSTs with no decided mechanism, and "ADR required" for these three items names no ADR ID, so the A1-09 document check fails for them.
- **Proposed edit:** Add one ADR per item as Proposed with a decision deadline, or restate the MUSTs as "mechanism to be decided before the production profile is claimed".
- **Acceptance test:** Every open-issue phrase about these three items cites an ADR ID or a dated deadline.

### V1-10 LLD still calls the periodic sweep "the periodic reconciler"

- **Severity:** Nit (cross-reference only, LLD is outside the target set)
- **Section:** LLD.md lines 397 (OBX-I-08), 432 (OBX-11) against HLD.md:17 and ADR-17.
- **Counterexample:** A reader of OBX-11 looks for a reconciler process that the HLD and DEPLOYMENT say no longer exists.
- **Proposed edit:** Rename to "the periodic sweep workflow" in the LLD.
- **Acceptance test:** Grep for "reconciler" in LLD returns only text that means the workflow.

### V1-11 SPK-08 partial run has a 45-minute box for a nine-service skeleton, and deadlines are deferred to a file that holds none

- **Severity:** Nit
- **Section:** TRD.md lines 136, 412-418; TASKS.md (no IST deadline or key-decision deadline present).
- **Counterexample:** The partial run needs PostgreSQL, the schema job, Temporal, API, a worker with Presidio, the gateway, Squid, Dex and Caddy, all built from skeletons that do not exist at phase 0. A 45-minute box is not achievable, so the report will say "box exceeded" and the hosting decision slips to the last day, which A1-08 was meant to prevent.
- **Proposed edit:** Give SPK-08 partial a realistic box or reduce its scope to the four memory-dominant containers (`postgres`, `temporal`, `worker`, `gateway`) with the rest estimated. Put the IST deadlines and the provider-key decision date in TRD §7.1 itself, not by reference.
- **Acceptance test:** TRD §7 lists a dated finish time per spike and a provider-key decision date.

## Notes on scope and limits

- The four Majors are consistency and enforcement defects in the written design, not code defects. None involves a new Blocker.
- A1-14 and A1-15 are classed CONTESTED_BY_DECISION because RESOLUTION chose a different path from the A1 proposal (D-A06, and "do not invent alternatives"). I did not count them against the verdict. V1-03 is raised separately because it concerns an internal inconsistency in the chosen design, not the choice.
- No provider-key, host-memory or hosted-runner facts were re-measured. Figures quoted come from the documents.
