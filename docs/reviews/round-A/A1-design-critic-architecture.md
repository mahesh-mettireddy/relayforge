# Round A, reviewer A1: Design Critic Goldfish (architecture and feasibility)

Persona: `.kiro/egm/upstream/agents/design_critic.md`, Mode: REVIEW. Standard: `.kiro/egm/upstream/resources/document_standards/feature-spec-standard.md`.

## Scope

This report audits `docs/HLD.md` (454 lines), `docs/ADR.md` (393 lines), `docs/TRD.md` (508 lines) and `docs/DEPLOYMENT.md` (537 lines) against the baseline `docs/handoff/RelayForge_Kiro_Handoff.md` (cited as H§n and "H line n") and the ID map `docs/README.md`. The focus is Round A: architecture soundness, hexagonal and SOLID boundaries, one owner per state, dependency direction and import rules, coupling, technology compatibility, and feasibility on the stated host (Windows, 8 logical CPUs, 7.9 GB RAM, Docker Desktop) before the deadline in H§18. I opened LLD.md, DATA_MODEL.md, SECURITY.md, API_CONTRACTS.md and SRD.md only to check cross-references. External facts were checked against public registries and vendor documentation (URLs are given in each finding). Host facts were re-checked on 2 Dec 2026 with read-only commands (`docker --version`, `docker compose version`, `node --version`, `python --version`, `uv --version`, `Get-CimInstance`, the per-user uninstall registry and `%USERPROFILE%\.wslconfig`). No file other than this report was written, and git was not run.

## Severity counts

| Severity | Count | IDs |
|---|---|---|
| Blocker | 1 | A1-01 |
| Major | 15 | A1-02 to A1-16 |
| Nit | 10 | A1-17 to A1-26 |
| Total | 26 | |

## Summary of Blocker and Major findings

| ID | Severity | Title |
|---|---|---|
| A1-01 | Blocker | The Pi gateway gets a direct internet route through `model-egress`, so the egress proxy can be bypassed |
| A1-02 | Major | The reconciler is a second control-flow and timer authority that calls Temporal directly and runs adapters outside Temporal |
| A1-03 | Major | The internet-facing API process runs connector validation and Presidio, which breaks ADR-06 and the credential boundary |
| A1-04 | Major | The import-linter contracts cannot be met with the H§3 composition placement and five process entry points |
| A1-05 | Major | Presidio loads and auto-downloads `en_core_web_lg` by default, so the image installs packages at runtime and the fail-closed spike is invalid |
| A1-06 | Major | The RAM estimate ignores the Docker Desktop VM cap (50% of host RAM by default) and leaves out several containers |
| A1-07 | Major | TRD option C places the example database in the shared application PostgreSQL instance, which the baseline forbids |
| A1-08 | Major | The phase-0 hosting decision depends on a full-stack SPK-08 run, and the spike plan has no time-boxes against a 2.5-day deadline |
| A1-09 | Major | Critical-path components (proxy, IdP, egress control, service authentication) say "ADR required", but no ADR is proposed |
| A1-10 | Major | Readiness and `depends_on` couple the API to Temporal and the worker to a provider key, which contradicts the HLD failure domains and the CI smoke plan |
| A1-11 | Major | No Temporal schema-setup job exists, and the application `migrate` job is drawn with Temporal database access |
| A1-12 | Major | No component, container or network hosts the P0 MCP server |
| A1-13 | Major | No secret-resolution port or backing store exists for connectors registered at runtime |
| A1-14 | Major | One Python worker process runs workflow tasks, CPU-bound Presidio, model, read and write pools together |
| A1-15 | Major | The ADR and HLD alternatives sections fail the standard's Alternatives Rule |
| A1-16 | Major | The restore runbook asks for reconciliation while every service that can do it is stopped |

---

## Findings

### A1-01 The Pi gateway gets a direct internet route through `model-egress`, so the egress proxy can be bypassed

- **ID:** A1-01
- **Severity:** Blocker
- **Location:** DEPLOYMENT.md §2 Networks, lines 55-69; HLD.md §3 Physical topology, lines 104-106, 125-126 and 140; HLD.md §4 boundary B4, line 210.
- **Failure scenario:** The team builds the Compose file as written. `model-egress` is declared "Outbound to the model provider only" and both `egress-proxy` and `reasoning-worker` join it. Compose cannot express "provider only": any network that is not `internal: true` gets full external connectivity. Two things then go wrong. (1) A compromised transitive npm dependency of the gateway, or a provider base-URL setting changed by environment variable, sends the sanitized context or the provider key to any host on the internet, with no proxy in the path. (2) If the provider SDK in use ignores the proxy setting, model calls go direct and still succeed. The "model call works" test passes and nobody notices that the egress proxy is never used. In both cases H§9 "The Pi gateway may reach only its configured model endpoint" (H line 270) and DEP-06 (line 328) are false in the shipped demo, and T07 and T21 have no oracle that detects it. The same pattern gives `worker` unrestricted egress through `connector-egress` (line 61) and `api` unrestricted egress through `edge` (line 57).
- **Evidence:**
  - DEPLOYMENT line 60: "`model-egress` | Outbound to the model provider only | egress-proxy, reasoning-worker | No inbound".
  - DEPLOYMENT line 58 puts `reasoning-worker (non-egress leg)` on `app`, which confirms that the gateway is meant to have a second, egress-capable leg.
  - DEPLOYMENT line 69: "A container needing outbound access gets it through a named egress network and an allowlisting mechanism, not through a default route to the internet". Membership of a non-internal network is exactly that default route.
  - Docker Compose reference, `internal`: "By default, Compose provides external connectivity to networks. `internal`, when set to `true`, lets you create an externally isolated network" (https://docs.docker.com/reference/compose-file/networks/).
  - SECURITY.md line 312 says "Implementation is Compose network policy in the demo profile". Compose has network membership only. It has no network policy.
  - The npm registry entry for `@earendil-works/pi-ai@1.7.0` lists 11 direct dependencies, including `openai`, `@anthropic-ai/sdk`, `@google/genai`, `@aws-sdk/client-bedrock-runtime`, `http-proxy-agent` and `https-proxy-agent` (https://registry.npmjs.org/@earendil-works/pi-ai/latest). The supply-chain surface is large, and proxy handling differs per provider path.
- **Proposed correction:**
  1. In DEPLOYMENT §2, attach `reasoning-worker` only to `internal: true` networks: `app` (to receive calls from the worker) and a new `model-internal` (internal) shared with `egress-proxy`. Make `egress-proxy` the only member of the non-internal `model-egress` network.
  2. Configure `egress-proxy` to allow exactly the provider host and port 443 (CONNECT or SNI allowlist). Deny everything else, including DNS for other names where the proxy resolves.
  3. Apply the same pattern to `worker` (a `connector-proxy` allowlisting validated connector destinations) and to `api` (JWKS fetch through the egress proxy). Alternatively, record in an ADR why direct egress is accepted for that service.
  4. In HLD §3, draw the gateway with no external leg. Change line 140 from "proposal" to a requirement that names the mechanism.
  5. Add an SPK-01 step that confirms the chosen pi-ai provider path honours the proxy configuration on the pinned Node version.
  6. Correct SECURITY line 312 to "Compose network membership plus the allowlisting proxies".
- **Acceptance test:** An executable network test runs in CI smoke (T21/T28) and in SPK-08. (a) `docker network inspect` shows `reasoning-worker` attached only to networks with `Internal: true`. (b) From inside `reasoning-worker`, TCP connections to a public IP on port 443 and to a non-provider hostname fail, and DNS for a non-provider name does not resolve. (c) A provider request through the proxy succeeds when a key is configured, or is refused by the proxy (not by DNS) when it is not. (d) The equivalent checks pass for `worker` against a non-allowlisted host.

### A1-02 The reconciler is a second control-flow and timer authority that calls Temporal directly and runs adapters outside Temporal

- **ID:** A1-02
- **Severity:** Major
- **Location:** HLD.md §1 COMP-05, line 17; COMP-06 inbound list, line 18; §3 lines 120-121; §8 state ownership, line 386; DEPLOYMENT.md §1.1 line 40 and §2 lines 61-62.
- **Failure scenario:** The reconciler is implemented from HLD COMP-05: it has a timer inbound and RunStore, WorkflowScheduler and Read/WriteAdapter outbound. (1) It re-signals a workflow directly and then crashes before recording the action, or records first and crashes before signalling. That is the DB-plus-Temporal dual write that H§7 forbids ("Use transactional outbox for changes crossing DB/Temporal", H line 226). (2) For action X in OUTCOME_UNKNOWN, the periodic reconciler runs an adapter lookup while the workflow's own recovery activity (LLD REC-07) handles X. Both write a verification result, or the reconciler releases X's reservation while the activity is retrying. (3) Approval expiry is applied by the periodic job (LLD REC-06 f) while a Temporal timer also owns the wait. That gives two timer owners, against HLD line 386 "timers, signals | Temporal". (4) In Compose the reconciler is on neither `connector-egress` nor `demo` (DEPLOYMENT lines 61-62). Every REC-02 lookup against `example-tickets` therefore fails as INCONCLUSIVE, and T12 cannot pass in the demo.
- **Evidence:**
  - HLD line 17: "Inbound ports: Schedule (timer) | Outbound ports: RunStore, WorkflowScheduler, ReadAdapter and WriteAdapter (reconcile)".
  - HLD line 121: "REC --> TS".
  - HLD line 18 lists Temporal inbound callers as COMP-04, COMP-07 and COMP-03, and omits COMP-05, so the HLD contradicts itself.
  - LLD.md line 492 (REC-06) routes starts through the outbox ("ensure an outbox row exists", "enqueue a new start"), applies approval expiry in a periodic job (f), and runs REC-02 adapter lookups from the reconciler (h).
  - ADR.md line 114 rejects "A custom scheduler".
  - DATA_MODEL.md line 758 defines roles `rf_api`, `rf_worker` and `rf_relay`, with no reconciler role, while DEPLOYMENT line 107 requires per-service credentials.
- **Proposed correction:**
  1. In HLD COMP-05, remove WorkflowScheduler and the adapter ports from the outbound list. The reconciler only detects problems and writes commands and outbox rows in one transaction. The relay is the only component that calls Temporal start or signal.
  2. Action-level reconciliation (REC-02 lookups, reservation release) runs as a Temporal activity on the worker's read pool. It is triggered by the workflow, or by a `RECONCILE_ACTION` command that the reconciler enqueues. The reconciler then needs no connector credentials and no connector or demo network.
  3. Approval expiry is owned by the workflow timer. The periodic job only detects and reports expiries that were missed.
  4. Add an alternatives note to the HLD: a Temporal Schedule-triggered reconciliation workflow, compared with a separate periodic process. Record the choice in LLD and ADR.
  5. Add the reconciler role to DATA_MODEL, or record that it shares `rf_relay` and why.
- **Acceptance test:**
  - Document check: no HLD row except COMP-04 lists WorkflowScheduler start or signal, and no non-worker component lists Read/WriteAdapter.
  - Executable (T15/T12): kill the reconciler between its DB write and the next relay pass, and assert the command is delivered exactly once by command ID.
  - Executable: run a concurrent reconciliation on one action from the periodic path and from REC-07, and assert one verification transition with no reservation release before a verified outcome.

### A1-03 The internet-facing API process runs connector validation and Presidio, which breaks ADR-06 and the credential boundary

- **ID:** A1-03
- **Severity:** Major
- **Location:** HLD.md §1 COMP-10, line 22, and COMP-15, line 27; §4 B5, line 211.
- **Failure scenario:** (1) RF-01 "test connectivity" is implemented inside the API because COMP-15 lists COMP-03 as a caller for validation. The API process then needs connector secrets and egress to destinations that an admin enters. That puts connector credentials and an SSRF surface in the internet-facing Z2 process, against B5 and SEC-46. In Compose the API is not on `connector-egress` (DEPLOYMENT line 61), so validation fails at runtime and someone "fixes" it by adding the API to that network. (2) COMP-10 runs Presidio at "API ingress" as well as in the worker. A second copy of the spaCy model lands in the API container, which TRD line 455 budgets at 150-400 MB against 600-1,200 MB for the worker (line 456). On the default Docker Desktop VM that risks OOM kills (see A1-06). Because privacy fails closed, an analyzer fault in the API also fails every ingress request.
- **Evidence:**
  - HLD line 22: "In COMP-07 process (ADR-06) and API ingress".
  - H line 36 (ADR-06): "Presidio analyzer/anonymizer in trusted Python worker".
  - ADR.md line 151: "Presidio analyzer and anonymizer run in the trusted Python worker".
  - SECURITY.md line 253: "Presidio analyzer and anonymizer in the trusted Python worker (ADR-06)".
  - HLD line 27: "Called by COMP-07, COMP-05 and COMP-03 (registry, validation)".
  - SECURITY.md line 311: "The API reaches Run Store and the outbox."
  - H§10 describes `POST /v1/connectors/{id}/revisions; /validate` as "async validation".
- **Proposed correction:**
  1. In HLD COMP-15, limit COMP-03 to registry reads and writes of descriptors and revisions. Validation runs only as an asynchronous Temporal-scheduled job on the worker: the API writes the revision, a command and an outbox row.
  2. In COMP-10, remove "API ingress" as a Presidio location. State that API ingress applies only deterministic schema, size, classification and allowlist checks with no NLP model, and that Presidio runs only in the worker.
  3. Update TRD §8 so that only the worker carries the spaCy memory.
- **Acceptance test:**
  - Document check: HLD lines 22 and 27 no longer place Presidio or adapter validation in COMP-03.
  - Executable: T02 image or dependency inspection shows `presidio_analyzer` and `spacy` are not importable from the API entry point's dependency set, or an import-linter contract forbids `relayforge.api` from importing them.
  - Executable: a connector validation request returns 202 and completes through the worker. The API container has no connector secret mounts (`docker inspect`).

### A1-04 The import-linter contracts cannot be met with the H§3 composition placement and five process entry points

- **ID:** A1-04
- **Severity:** Major
- **Location:** HLD.md §5, lines 219-252, and §5.1 contracts, lines 258-270; §6 line 286; §10 open issues 2-3, lines 429-430.
- **Failure scenario:** The team follows H§3 and puts composition under `relayforge/api/` (H line 90: "FastAPI routes, auth, SSE, composition"). That module imports `infrastructure` and `forge`, which breaks `siblings-are-independent` (line 263). The worker, relay and reconciler entry points then need wiring too. They either import `api.composition`, which breaks the rule again and drags FastAPI into the worker, or each defines its own wiring inside `worker`, which breaks `composition-root-only` (line 269). The relay and reconciler have no package in the H§3 layout at all. The CI contract (T01) is red from the first commit, and the likely "fix" is to weaken the contracts. There is a second conflict. Line 248 says "application imports only domain", while line 261 forbids only a named list of frameworks, and ADR-02 and ADR-03 (ADR.md lines 66 and 83) require strict Pydantic validation of proposals, which must live in application or infrastructure. Two readings of the same rule will produce two configurations.
- **Evidence:** HLD lines 248, 250, 263 and 269 as quoted. HLD COMP-04 (line 16), COMP-05 (line 17) and COMP-25 (line 37) define three more entry points from the backend image. ADR.md line 83: "Strict Pydantic validation in Python runs independently of provider structured-output features".
- **Proposed correction:**
  1. Add a `relayforge.bootstrap` package (or `relayforge.entrypoints`) with one module per process: `api`, `worker`, `relay`, `reconciler`, `migrate`. It is the only package allowed to import concrete `infrastructure` and `forge` classes, and nothing imports it. Record this as an ADR because it departs from the H§3 comment.
  2. Place relay and reconciler use cases in `application`. Their Temporal client adapter lives in `infrastructure`.
  3. Replace line 248's "application imports only domain" with an explicit allowlist (for example: standard library, `pydantic`, `typing_extensions`) and state the same list for `domain` (decide open issue 3 now; plain dataclasses in domain is the stricter option).
  4. Express §5.1 as one `layers` contract (`bootstrap` > `api | worker | infrastructure | forge` > `application` > `domain`) plus `independence` and `forbidden` contracts.
- **Acceptance test:** A skeleton repository with the five entry points, an `.importlinter` file implementing §5.1 as amended, and `lint-imports` exiting 0. A deliberate import of `relayforge.infrastructure` from `relayforge.api` makes it exit non-zero (T01).

### A1-05 Presidio loads and auto-downloads `en_core_web_lg` by default, so the image installs packages at runtime and the fail-closed spike is invalid

- **ID:** A1-05
- **Severity:** Major
- **Location:** TRD.md §2 ADR-06 row, line 23; §7.5 SPK-04 steps 1 and 5, lines 286-295; §8 lines 456-457; §9 option A, line 474; DEPLOYMENT.md §5 worker readiness, line 131.
- **Failure scenario:** SPK-04 installs `en_core_web_sm` (line 289), and the worker image is built the same way. Application code builds the analyzer with the default configuration. Presidio's default configuration names `en_core_web_lg`, and its spaCy engine downloads a missing model at load time. Three things follow. (1) In production the container installs a package at runtime, against TRD-12 (line 116) and DEPLOYMENT line 160. (2) Worker memory moves into the "large model" row (1,500-3,000 MB, line 457), which OOMs on the default Docker VM (A1-06). (3) In a container without egress, startup hangs or fails. SPK-04 step 5 tests fail-closed by "stop loading the model". If that is done by removing the model, Presidio downloads it instead of failing. The test passes for the wrong reason, or the spike machine silently gains the large model.
- **Evidence:**
  - Presidio default analyzer configuration: `model_name: en_core_web_lg` (https://raw.githubusercontent.com/microsoft/presidio/main/presidio-analyzer/presidio_analyzer/conf/default.yaml).
  - Presidio spaCy engine source: when no models are configured it uses `en_core_web_lg`, and at load it logs "Model ... is not installed. Downloading..." and calls the spaCy download routine (https://raw.githubusercontent.com/microsoft/presidio/main/presidio-analyzer/presidio_analyzer/nlp_engine/spacy_nlp_engine.py).
  - Note: the same default configuration ignores spaCy `MONEY`, `CARDINAL` and `QUANTITY` labels. That helps the "amounts unchanged" criterion (line 294), and the criterion should be measured against the configuration that ships.
- **Proposed correction:**
  1. In TRD §2 and §4, require an explicit NLP engine configuration file that names the pinned model chosen in SPK-04, versioned with the privacy policy.
  2. Install the model at image build time as a pinned package with a hash.
  3. At worker startup, assert that the configured model is an installed package before the analyzer is constructed, and fail readiness otherwise. Never reach the download path.
  4. Change SPK-04 step 5 to inject an analyzer error or timeout, not to remove the model.
  5. Add a T02 check that no unchosen spaCy model is present in the image and that the worker container makes no outbound connection to package hosts at startup.
- **Acceptance test:**
  - Executable: start the worker image with network disabled and the chosen model installed. Readiness passes with no download log line.
  - Executable: start it with the model package removed. Readiness fails closed within the time-box, and no download is attempted (no outbound connection in the capture).
  - Executable: the SPK-04 fail-closed test with an injected analyzer exception denies the send.

### A1-06 The RAM estimate ignores the Docker Desktop VM cap (50% of host RAM by default) and leaves out several containers

- **ID:** A1-06
- **Severity:** Major
- **Location:** TRD.md §3 lines 45-47; §7.9 SPK-08 step 7, line 431; §8 table, lines 446-466; ADR.md ADR-15, lines 343-367; DEPLOYMENT.md §11 option A, line 355.
- **Failure scenario:** The stack is started on the host. The host has no `.wslconfig` (checked 2 Dec 2026: the file is absent), so the WSL 2 VM that runs Docker Desktop gets the default of 50% of host memory, about 3.9 GB. TRD §8's own range of 2.5 to 5.0 GB already uses 64% to 128% of that VM before the rows that are missing below. Containers are OOM-killed inside the VM while Windows still shows free memory. SPK-08's pass criterion "at least 1 GB host free memory at peak" (line 431) measures the wrong memory pool and can pass while containers restart in a loop. These rows are missing from the estimate:
  - a separate `example-db` container (line 451 counts it inside the shared instance, which A1-07 shows is not allowed);
  - `egress-proxy`;
  - a self-hosted `idp` (DEPLOYMENT line 51);
  - a separate `reconciler` container (line 458 merges it with the relay, while DEPLOYMENT line 40 and HLD line 17 propose separate containers);
  - Presidio in the API (A1-03);
  - the Temporal schema-setup tool (A1-11);
  - peak memory during `--build` (frontend `tsc` and `vite build`, `uv sync`), which runs inside the same VM during `docker compose --profile demo up --build`.
  Free host memory measured during this review was 0.37 GB (TRD line 47 records about 1.1 GB).
- **Evidence:**
  - Microsoft WSL configuration reference: `memory` default "50% of total memory on Windows"; `swap` default "25% of memory size" (https://learn.microsoft.com/en-us/windows/wsl/wsl-config).
  - Host: 7.87 GB total, 8 logical CPUs, 0.37 GB free, no `%USERPROFILE%\.wslconfig`.
  - TRD line 464: "Total ... about 2,500 to 5,000".
  - Mitigation evidence that the documents do not use: standard GitHub-hosted runners for public repositories provide 4 vCPU, 16 GB RAM and 14 GB SSD on `ubuntu-latest` (https://docs.github.com/en/actions/reference/runners/github-hosted-runners). H§18 requires a public repository, so this applies, and it answers ADR.md OI-07 (line 381).
- **Proposed correction:**
  1. In TRD §3, add a row "Docker VM memory allocation: default 50% of host, about 3.9 GB, no `.wslconfig` present" with its source.
  2. In §8, add the missing rows above and a build-time peak row, and compare the total with the VM allocation, not with host RAM.
  3. Change the SPK-08 pass criterion to "sum of container memory limits at most VM allocation minus a stated reserve, no OOM kill (`docker inspect` OOMKilled=false), no restart loop", and keep host free memory as a second criterion.
  4. In ADR-15, add "full-stack runs on the GitHub-hosted 16 GB runner, local development on a staged profile" as an evaluated option with this evidence, and give a recommendation.
- **Acceptance test:**
  - Document check: TRD §8 total is compared against a recorded VM allocation.
  - Executable: SPK-08 output includes `docker info` total memory (the VM), per-container peaks, and the OOMKilled and restart counts at all capture moments.

### A1-07 TRD option C places the example database in the shared application PostgreSQL instance, which the baseline forbids

- **ID:** A1-07
- **Severity:** Major
- **Location:** TRD.md §8 line 451; §9 option C, line 476.
- **Failure scenario:** To save memory, the team applies option C as written ("Shared PostgreSQL instance with separate databases and roles for application, Temporal persistence, Temporal visibility and the example service"). For `example-tickets` to reach its database, the shared `postgres` container must join the `demo` network. The demo-only, synthetic-data service then has a network path to the instance holding the application and Temporal databases. That defeats the separate demo network and makes it harder to keep the example out of production deployments. The memory estimate (line 451, "application and example databases, shared instance") also under-counts what DEPLOYMENT actually deploys.
- **Evidence:**
  - H line 74: "Separate example service/database on demo network, never included in production images."
  - DEPLOYMENT line 50: "`example-db` | Official `postgres` image | ... | Separate database, role and network".
  - DEPLOYMENT line 62 puts `example-db` on `demo`, while `postgres` is on `data` (line 59).
  - HLD line 36: "`example-tickets`, `example-db` containers".
  - TRD line 476 itself says "The example database MUST remain separate from production images and networks", which contradicts putting it in the shared instance in the same sentence.
- **Proposed correction:** Limit option C to the application, Temporal persistence and Temporal visibility databases. State that `example-db` is always a separate container on `demo` and is never on `data`. Add a separate RAM row for it in §8.
- **Acceptance test:**
  - Document check: TRD option C no longer lists the example service, and §8 has an `example-db` row.
  - Executable: `docker network inspect` for the demo profile shows `postgres` not attached to `demo` and `example-db` not attached to `data`.

### A1-08 The phase-0 hosting decision depends on a full-stack SPK-08 run, and the spike plan has no time-boxes against a 2.5-day deadline

- **ID:** A1-08
- **Severity:** Major
- **Location:** TRD.md §7.1 lines 127 and 131; §7.2 lines 136 and 157; §7.7 lines 345 and 354; §7.9 lines 416, 421 and 431; §10 issue 7, line 490; DEPLOYMENT.md §11 line 359; ADR.md ADR-15, lines 349-367.
- **Failure scenario:** The baseline gives Dec 2 for foundations and the governed read workflow, Dec 3 for write, recovery, evidence and UI, and Dec 4 for verification and hosted deployment, with the deadline at Sat 5 Dec 03:30 IST (H lines 413 and 451). It also requires hosting and provider feasibility in phase 0. DEPLOYMENT line 359 allows a hosting option only "if SPK-08 passes on that platform with the demo profile". SPK-08 step 2 needs "the assembled Compose file (phase 1 output)", and step 3 needs the T24 load at 100 accepted workflows and a 30-minute idle check. That cannot happen before phase 4, so the hosting decision moves to the last day, which H§16 forbids. The spike procedures add up to more than a day of work with no hour budget:
  - SPK-01: 30 valid and 15 adversarial prompts per profile;
  - SPK-02: three kill points, a replay negative control and Continue-As-New;
  - SPK-06: 1,000 events, 10 scenarios and 50 concurrent streams;
  - SPK-08: one re-measurement per option, never combined (line 431).
  Line 127 says "Time-box each spike" but gives no values. The provider key is absent (TRD line 57), and T04 is a release gate. No document sets the time by which the owner must supply the key or accept a recorded MODEL_UNSUPPORTED or incomplete status.
- **Evidence:** As quoted. TRD line 490 states the circularity itself ("its full-stack measurement depends on code that does not exist yet") but proposes no decision rule.
- **Proposed correction:**
  1. Split SPK-08 into SPK-08a and SPK-08b.
     - SPK-08a runs in phase 0 on the infrastructure skeleton: postgres with option C databases, the Temporal server, a worker with Presidio loaded, the reasoning-worker skeleton, the proxy and egress-proxy. It has predeclared limits and drives the hosting decision on Dec 2.
     - SPK-08b is the full measurement in phase 4.
  2. Give every spike an hour time-box and a latest finish time in IST in TRD §7.
  3. Add an owner decision deadline for the provider key (for example Dec 2 18:00 IST) with the predeclared consequence from H§1 release discipline.
  4. Allow SPK-01 and SPK-06 to run a reduced N first, with full N later as evidence.
  5. Update DEPLOYMENT §11's decision rule to reference SPK-08a.
- **Acceptance test:** Document check: TRD §7 has a time-box and deadline per spike. DEPLOYMENT §11 names SPK-08a. The TASKS.md critical path places SPK-08a and the provider-key decision before any phase-1 task that depends on them.

### A1-09 Critical-path components (proxy, IdP, egress control, service authentication) say "ADR required", but no ADR is proposed

- **ID:** A1-09
- **Severity:** Major
- **Location:** ADR.md index, lines 12-28; HLD.md §10 issues 5, 6 and 9, lines 432, 433 and 436; TRD.md §2 lines 35-38 and §10 issue 5, line 488; DEPLOYMENT.md §1.1 lines 37, 48 and 51, DEP-05 line 327, §12 DEP-RB-04 line 457, §13 issues 3, 4, 7, 11 and 12.
- **Failure scenario:** Each target document defers the same decisions to "an ADR", and ADR.md proposes none of them (only ADR-15). Implementation starts with these undecided, and two MUSTs fail.
  - (1) Demo login. HLD line 134 draws a browser OIDC redirect to the IdP. DEP-04 (line 326) allows only the proxy to be public. A self-hosted `idp` container (DEPLOYMENT line 51) is on no network in §2. Either login fails, or the IdP is published on its own port and breaks DEP-04.
  - (2) DEP-05 (line 327): "Internal services MUST authenticate with scoped credentials". The Temporal frontend sits on `data` with `api`, `relay`, `reconciler`, `worker`, `migrate` and `temporal-ui` (line 59). With no mTLS or authorizer configured, the internet-facing `api` process can terminate, cancel or reset any workflow. That is a denial-of-service path that the "restricted internal network/service identity" in H line 270 does not prevent.
  - (3) Edge rate limiting (HLD line 14) depends on the proxy product. Some candidates need an extra module for it.
- **Evidence:** ADR.md index lines 12-28 list ADR-01 to ADR-15 with no proxy, IdP, egress, service-auth, Temporal versioning, backup-encryption or TLS-source record. TRD line 488: "Each needs an ADR". SECURITY.md lines 459-462 leave both the gateway auth and the Temporal demo auth open.
- **Proposed correction:** Add Proposed ADRs (ADR-16 onward) in ADR.md, each with options, trade-offs, a recommendation and a decision deadline:
  - reverse proxy (with SSE no-buffer and rate limiting as criteria);
  - IdP for the demo, routed through the proxy on a path or sub-host, and the OIDC library;
  - egress allowlisting mechanism (see A1-01);
  - Pi gateway caller authentication (for example a per-caller bearer token from a secret file, compared in constant time);
  - Temporal authentication (mTLS with a locally generated CA for demo and production, plus a namespace-level authorizer if needed);
  - worker versioning mechanism;
  - backup encryption and key custody;
  - TLS certificate source.
  Link each from the HLD, TRD and DEPLOYMENT open issues.
- **Acceptance test:**
  - Document check: the ADR index lists these records with status and deadline, and every "ADR required" phrase in the four documents names an ADR ID.
  - Executable: T22 includes an unauthenticated call to the gateway (expect 401) and an unauthenticated Temporal client from the `api` container attempting a workflow terminate (expect rejection).

### A1-10 Readiness and `depends_on` couple the API to Temporal and the worker to a provider key, which contradicts the HLD failure domains and the CI smoke plan

- **ID:** A1-10
- **Severity:** Major
- **Location:** DEPLOYMENT.md §5 lines 128 and 131-133; §9.2 `smoke.yml`, line 285; HLD.md §9 lines 414 and 417.
- **Failure scenario:**
  - (1) API readiness includes "Temporal reachable" (line 128), and the proxy depends on the API being healthy (line 133). When Temporal is down, readiness fails and the proxy (or any orchestrator) stops routing. Run reads, approvals inbox and SSE all go dark, against HLD line 414 ("Run Store reads still work").
  - (2) The worker depends on `reasoning-worker healthy` (line 131), whose readiness requires "Model endpoint configured" (line 132). In `smoke.yml`, which has no provider key (line 285: "model-dependent steps report SKIPPED"), the reasoning-worker never becomes ready. The worker never starts, and the clean-clone smoke (T26) fails outright. It does not run deterministic steps and skip only model steps.
  - (3) For the same reason, a gateway outage at worker restart blocks read and write activities, against HLD line 417 ("Reads and writes already authorized are not affected").
- **Evidence:** As quoted.
- **Proposed correction:**
  1. Split API health into `/health/ready` (Run Store and schema only) and a degraded-dependency signal that reports Temporal state without failing readiness.
  2. Remove the worker's `depends_on` on the reasoning-worker. The worker treats the gateway as a runtime dependency with a circuit breaker.
  3. Reasoning-worker readiness: "schema loaded, configuration parsed". Report "provider not configured" as an explicit state that model activities turn into a typed failure (MODEL_UNAVAILABLE), never into fake success.
- **Acceptance test:**
  - Executable: stop `temporal`, and `GET /health/ready` stays 200 with a degraded-dependency field while `GET /v1/runs/{id}` works.
  - Executable: the smoke job with no provider key reaches all-services-ready and reports model steps as SKIPPED with a typed reason.

### A1-11 No Temporal schema-setup job exists, and the application `migrate` job is drawn with Temporal database access

- **ID:** A1-11
- **Severity:** Major
- **Location:** HLD.md §3 lines 129-130 and COMP-25, line 37; DEPLOYMENT.md §1.1 lines 35-51, §5 line 127 and §6 lines 146 and 151.
- **Failure scenario:** `temporal` depends on "migration of Temporal schema complete" (line 127), but no service performs it. §6 line 151 says it is "a separate one-shot step", and the service table has no such service. A developer follows HLD line 130 (`MIG --> TPG`) and gives the application `migrate` job the Temporal database credentials. That breaks DEPLOYMENT line 107 ("neither is the migration role, the backup role or the Temporal role") and DATA_MODEL line 758 ("Temporal uses its own persistence and visibility databases with their own roles"). Or they reach for `temporalio/auto-setup`, which TRD option B restricts.
- **Evidence:** As quoted. The archived Temporal docker-compose repository states that its files "utilize an auto-setup script" and that in production "You should use the temporalio/server image instead of temporalio/auto-setup" (https://github.com/temporalio/docker-compose).
- **Proposed correction:**
  1. Add a `temporal-schema` one-shot service (from the pinned admin-tools image or the tool bundled with the pinned release, identified in SPK-02) with its own Temporal-schema credentials. Make `temporal` depend on it with `service_completed_successfully`.
  2. Remove `MIG --> TPG` from HLD §3, and add COMP-29 (or extend COMP-26) for the job.
- **Acceptance test:**
  - Document check: the DEPLOYMENT §1.1 service table and HLD §3 show the job, and `migrate` has no Temporal credentials.
  - Executable: `docker compose config` shows no Temporal database secret mounted into `migrate`, and `temporal` starts only after `temporal-schema` exits 0.

### A1-12 No component, container or network hosts the P0 MCP server

- **ID:** A1-12
- **Severity:** Major
- **Location:** HLD.md §1 COMP-15, line 27, and component list, lines 13-39; DEPLOYMENT.md §1.1 lines 35-51 and §2 lines 55-62; TRD.md SPK-05 step 4, line 320.
- **Failure scenario:** MCP is a P0 interface (H§1, H§8). SPK-05 picks "a pinned MCP server that exposes only read-only tools", but nothing says where it runs. With stdio transport, the server binary must live in the worker image. Many reference servers are Node or need `npx` or `uvx` at startup, which is a runtime install (TRD-12, DEPLOYMENT line 160) or adds a second runtime to the worker image. With HTTP transport, it needs a container on a network. `demo` is the natural fit, but it is not listed, and in production it must go through `connector-egress`. Either way, T02 (image contents), T21 (MCP drift) and the network tests cannot be specified, and the decision lands during phase 2.
- **Evidence:** The MCP Python SDK (`mcp` on PyPI, Python 3.10+, MIT) supports "stdio, Streamable HTTP, and SSE" transports (https://pypi.org/pypi/mcp/json). The current release line is v2 with a migration guide, so SPK-05 must pin the major version. No HLD component and no DEPLOYMENT service names an MCP server.
- **Proposed correction:** Add a component (for example COMP-28 "Example MCP server, demo and test only") and a DEPLOYMENT service `example-mcp` on `demo`, using Streamable HTTP with a pinned image digest. For production, declare MCP servers as external Z7 endpoints reached through the connector egress control. Forbid stdio transport in P0, or record it in an ADR with its image impact. Pin the SDK major version in TRD §2.
- **Acceptance test:**
  - Document check: the HLD component table and DEPLOYMENT services and networks include the MCP server.
  - Executable: the SPK-05 MCP test runs against the `example-mcp` container, and T02 shows no MCP server binary in the production worker image.

### A1-13 No secret-resolution port or backing store exists for connectors registered at runtime

- **ID:** A1-13
- **Severity:** Major
- **Location:** HLD.md §8 line 396 ("Secrets | Deployment secret store (referenced by ID)"); COMP-15, line 27; DEPLOYMENT.md §4.2 lines 103-112; DEP-RB-06 line 503.
- **Failure scenario:** RF-01 lets a tenant admin register a connector at runtime with a secret reference. DEPLOYMENT §4.2 injects secrets as Compose file-backed `secrets`, which are fixed when the container starts. A connector registered after start references a secret that the running worker cannot see. Resolution fails, or someone adds the secret value to the database "temporarily", which breaks INV-11. DEP-RB-06 step 3 ("create a new secret reference version, update the connector configuration as a new revision") assumes a versioned store that is not in the stack. No port in H§3 or HLD resolves a reference.
- **Evidence:** H line 247: "Production config is operator-provided and replaceable without source edits". H§9: "resolve secret reference server-side just in time". DEPLOYMENT line 106: "Compose `secrets` (file-backed) mounted read-only in the container". HLD has no SecretResolver port among the ports it lists.
- **Proposed correction:**
  1. Add a `SecretResolver` port (in API_CONTRACTS, cited by HLD COMP-15 and COMP-14) that maps `secret_ref@version` to a value at dispatch time, returns typed failures, and never logs the value.
  2. For P0, back it with a read-only bind-mounted directory, one file per reference and version, read on each resolution. The operator adds files without restarting the worker.
  3. Record a vault-backed adapter as LATER.
  4. State in DEPLOYMENT §4.2 how an operator provisions a connector secret.
- **Acceptance test:** Executable: with the worker running, add a new secret file and register a connector that references it. Validation succeeds with no restart. A reference to a missing file yields a typed failure and no partial dispatch. The canary secret value is absent from the DB, logs and traces (T08/T28).

### A1-14 One Python worker process runs workflow tasks, CPU-bound Presidio, model, read and write pools together

- **ID:** A1-14
- **Severity:** Major
- **Location:** HLD.md §1 COMP-07, line 19, and COMP-08 to COMP-16 "In COMP-07 process", lines 20-28; DEPLOYMENT.md §1.1 line 41.
- **Failure scenario:** Under the 100-accepted-workflow target (H§15), several context-build activities run Presidio on 2,048-token evidence blocks at once. spaCy NER is CPU-bound and holds the GIL. Workflow-task processing in the same process waits for the interpreter. Workflow tasks then risk exceeding their timeout, and activity heartbeats are delayed, so Temporal retries or reschedules work. That adds load and can produce duplicate at-least-once activity attempts in exactly the dispatch path. Separate pools in one process (line 19) do not isolate CPU. The baseline asks for "separate bounded concurrency pools/queues for model, read and write activities" (H line 234), and queues are not designed.
- **Evidence:** HLD line 19: "Separate bounded pools for model, read and write activities" in a single `worker` container. No task-queue design appears in HLD or DEPLOYMENT. TRD §8 budgets one worker process.
- **Proposed correction:**
  1. Define Temporal task queues in the HLD: `wf` (workflow tasks plus short DB activities), `privacy-model` (context build, Presidio and gateway calls), `read` and `write`.
  2. Allow them to run as separate processes from the same image, with Presidio loaded in exactly one process type to avoid duplicate model memory. Alternatively run Presidio in a bounded process pool.
  3. Record the memory trade-off in TRD §8 and the choice in an ADR. SPK-02 measures workflow-task latency with Presidio load running.
- **Acceptance test:** Executable (T24 and SPK-02 extension): run N concurrent context builds while the workflows wait on signals. Assert no workflow task timeout, no heartbeat timeout, and the recorded p95 workflow-task latency under the predeclared threshold.

### A1-15 The ADR and HLD alternatives sections fail the standard's Alternatives Rule

- **ID:** A1-15
- **Severity:** Major
- **Location:** ADR.md ADR-02 line 69, ADR-15 lines 349-363, OI-10 line 384; HLD.md (whole document, no alternatives section); TRD.md §9 option B, line 475.
- **Failure scenario:** A reviewer applying the feature-spec standard rejects the set, because the standard fails "a single path without proving that other viable designs were considered and rejected for specific, documented reasons". Specifically:
  - ADR-02 records "H§2 records none".
  - ADR-15 lists seven options "without a recommendation", with "Rejected alternatives. None recorded".
  - The HLD makes structural choices with no compared options, for example separate relay and reconciler containers versus worker-hosted or Temporal-scheduled ones, and API-served static assets versus proxy-served ones.
  - TRD option B weighs only `auto-setup` and omits the Temporal CLI development server as the lightest non-production option.
  Choosing "do not invent" is right for attribution, but the standard allows author-side technical comparison as long as it is not attributed to a maintainer.
- **Evidence:** Standard, "The Alternatives Rule". ADR.md line 30: "Where H§2 states no rejected alternative, the record says so rather than inventing one". ADR.md line 384 (OI-10).
- **Proposed correction:**
  1. For ADR-02, ADR-08, ADR-10 and ADR-11, add an "Alternatives evaluated by the documentation authors" subsection with concrete trade-offs, clearly marked as not from the handoff. For example: ADR-02, a Litestar or Django stack, and Core-only SQLAlchemy versus ORM. ADR-10, Podman Compose and plain Docker run scripts.
  2. Add an "Alternatives considered" section to the HLD for process placement (A1-02, A1-14) and static asset serving.
  3. In ADR-15, give a recommended default sequence (for example option 2, then option 1, then option 3 using the 16 GB runner) with reasons.
  4. In TRD option B, add the CLI development server with its limits (SQLite persistence, not a production configuration).
- **Acceptance test:** Document check: every ADR and the HLD have at least one alternative with a concrete rejection reason not attributed to an unnamed maintainer, and ADR-15 states a recommendation.

### A1-16 The restore runbook asks for reconciliation while every service that can do it is stopped

- **ID:** A1-16
- **Severity:** Major
- **Location:** DEPLOYMENT.md DEP-RB-03 restore, lines 432-449.
- **Failure scenario:** Step 1 stops api, relay, reconciler, worker and reasoning-worker. Step 4c asks the operator to "read the actual external state through the independent read capability", and step 4d leaves items "for the reconciler to resolve". Read capabilities exist only inside the worker (HLD COMP-15/16), and the reconciler is stopped. The operator either runs nothing or starts the worker, and the restored Temporal state then immediately resumes workflows and dispatches writes before reconciliation, which is exactly what step 4 forbids. Step 5 also starts `worker` before `relay` and `reconciler`, so resumed workflows act before outbox and command state are re-checked.
- **Evidence:** DEPLOYMENT line 434: "Stop all application services". Line 441: "Do NOT start the worker, relay or API yet. Reconcile first". Line 444 (4c) and line 445 (4d). Line 448: start order "temporal, reasoning-worker, worker, relay and reconciler, api, proxy".
- **Proposed correction:**
  1. Define a "reconcile-only" mode: a worker started on a dedicated `reconcile` task queue with write dispatch disabled by configuration (the write pool is absent) and admission closed, plus the reconciler in report-only mode.
  2. Alternatively, keep Temporal stopped and run a one-shot reconciliation tool from the backend image that uses only read capabilities.
  3. Rewrite steps 4 and 5 to use it. Start relay and reconciler, then workers with writes enabled, and the API last.
- **Acceptance test:** Executable T25 drill: restore a backup taken with an intent in DISPATCHING, and assert no write-adapter call happens before the reconciliation report is recorded (adapter call counter is zero until step 5 completes).

---

### A1-17 TRD host facts mislabel the Docker CLI version as Docker Desktop

- **ID:** A1-17
- **Severity:** Nit
- **Location:** TRD.md §3 lines 47 and 49.
- **Failure scenario:** A spike compares Docker Desktop release notes for "29.9.3" and finds nothing, or a reviewer flags the host record as invented.
- **Evidence:** On this host, `docker --version` prints "Docker version 29.9.3, build 5457199", which is the CLI. The per-user uninstall registry lists "Docker Desktop 4.99.0". Free memory measured 0.37 GB, against "about 1.1 GB" in line 47.
- **Proposed correction:** Line 49: "Docker Desktop 4.99.0; Docker CLI 29.9.3". Keep the free-memory value as a dated observation with the command used.
- **Acceptance test:** Document check against SPK-08 `host-before.txt`, which records `docker version` (client and server) and the Desktop version.

### A1-18 Facts about `@earendil-works/pi-ai` that are now verifiable are still listed as unknowns

- **ID:** A1-18
- **Severity:** Nit
- **Location:** ADR.md OI-02 line 376 and ADR-03 line 87; TRD.md §2 line 20 and §10 issues 1 and 10, lines 484 and 493.
- **Failure scenario:** The node base image tag in the gateway is pinned to a Node 22 release older than 22.19.0, and the install fails on the engines check. Separately, `@earendil-works/pi-telemetry` ships in the isolated gateway unexamined and attempts outbound telemetry, which A1-01's proxy then blocks noisily (or, without A1-01, sends out).
- **Evidence:** https://registry.npmjs.org/@earendil-works/pi-ai/latest shows version 1.7.0, licence MIT, repository `earendil-works/pi`, directory `packages/ai`, maintainers including badlogic and mitsuhiko, `"engines":{"node":">=22.19.0"}`, and dependencies `@earendil-works/pi-schema`, `@earendil-works/pi-telemetry`, provider SDKs and proxy agents. No agent package appears among the dependencies. The host Node version is 22.19.0, exactly the lower bound.
- **Proposed correction:** Record these as pre-spike facts (the version remains a candidate until SPK-01 pins it). Require a Node base image of 22.19.0 or later. Add an SPK-01 step to inspect `pi-telemetry` for network behaviour. Close TRD issue 10's dependency question for this version.
- **Acceptance test:** SPK-01 `npm-ls.txt` shows no agent package, `node --version` in the gateway image is 22.19.0 or later, and the gateway with egress blocked logs no telemetry connection attempts.

### A1-19 The HLD component and port tables are inconsistent with the diagrams and with DATA_MODEL roles

- **ID:** A1-19
- **Severity:** Nit
- **Location:** HLD.md lines 18, 30, 33 and 115-134.
- **Failure scenario:** Network and credential rules derived from the component table miss real callers.
- **Evidence:**
  - COMP-06 inbound (line 18) omits COMP-05, while line 121 draws `REC --> TS`.
  - COMP-03 is listed as querying Temporal (line 18), but §3 draws no `API --> TS`, and SECURITY.md line 311 says "The API reaches Run Store and the outbox".
  - COMP-18 and COMP-21 are in-process libraries in Z2 and Z3 but are labelled Z6 (lines 30 and 33).
- **Proposed correction:** Make line 18, the §3 diagram and SECURITY §10 agree on exactly which processes call Temporal. Label library components by the zone of their host process, and the stored data as Z6.
- **Acceptance test:** Document check: every arrow in §3 has a matching inbound or outbound cell in §1, and the reverse.

### A1-20 The walkthrough has no owner for the CREATED to QUEUED transition

- **ID:** A1-20
- **Severity:** Nit
- **Location:** HLD.md §7 lines 327 and 334.
- **Failure scenario:** The API writes CREATED and the worker moves "QUEUED to PLANNING", so no component sets QUEUED. A run sits in CREATED, or the worker's guard rejects CREATED.
- **Evidence:** H§7 table: "CREATED | admission commit | QUEUED". HLD line 327: "run CREATED, run event, outbox row". Line 334: "QUEUED to PLANNING".
- **Proposed correction:** Line 327: "run CREATED then QUEUED in the admission transaction (or name the component that sets QUEUED, per LLD STM)".
- **Acceptance test:** Document check against LLD STM rows for CREATED and QUEUED.

### A1-21 Who serves the frontend static assets is decided differently in two places

- **ID:** A1-21
- **Severity:** Nit
- **Location:** DEPLOYMENT.md line 38 against line 167; line 162.
- **Failure scenario:** The api image build context must include the frontend build output, but line 162 lists a separate "frontend" context and the service table has no frontend service. Exclusion rules (T02) are then written for the wrong context.
- **Evidence:** Line 38: "Serves static frontend assets (H§2)". Line 167: "copied into the api image or served by the proxy. The decision follows SPK-06".
- **Proposed correction:** Pick one option now (H line 74 says FastAPI serves them). Describe the multi-stage build or Compose additional build context that brings `frontend/dist` into the api image, with its exclusion list.
- **Acceptance test:** T02 lists the api image filesystem and finds `dist` assets and no `frontend/src`, tests or node_modules.

### A1-22 The SSE tailing mechanism is missing from the HLD and from connection-pool budgeting

- **ID:** A1-22
- **Severity:** Nit
- **Location:** HLD.md §7 line 363 and COMP-19, line 31; DEPLOYMENT.md §4.3 line 119.
- **Failure scenario:** Each open SSE stream polls `run_events` (API_CONTRACTS.md API-S-04, line 330). With 50 streams (SPK-06) and a pool sized only for api, relay, reconciler and worker request work, streams compete with admission for connections.
- **Evidence:** HLD line 363: "DB-->>SSE: committed events in sequence" with no mechanism. DEPLOYMENT line 119 sizes pools without SSE.
- **Proposed correction:** In COMP-19, cite API-S-04 (polling with an optional LISTEN/NOTIFY hint). Add SSE pollers (one shared poller per API process, fanning out) to the pool budget in DEPLOYMENT §4.3.
- **Acceptance test:** SPK-06 records the DB connection count with 50 streams open. It stays at or below the budgeted value.

### A1-23 Windows host specifics are not covered

- **ID:** A1-23
- **Severity:** Nit
- **Location:** TRD.md §3 and §7.1 line 130; DEPLOYMENT.md DEP-RB-01.
- **Failure scenario:** Shell entrypoints checked out with CRLF line endings on Windows fail inside Linux containers ("/bin/sh^M: bad interpreter"). T21 symlink-escape tests behave differently on bind mounts from NTFS than on the Linux CI runner, so a local pass does not predict CI.
- **Evidence:** The host is Windows (TRD line 45) and all spike commands are PowerShell (line 130). No `.gitattributes` or line-ending rule appears in any target document.
- **Proposed correction:** Add a `.gitattributes` requirement (`* text=auto eol=lf` for scripts and Dockerfiles). State that file-adapter security tests run inside Linux containers or on CI, not against Windows bind mounts.
- **Acceptance test:** CI and a clean Windows clone both build and start containers. T21 symlink cases run in a Linux container.

### A1-24 The backup runbook does not state the RLS bypass that pg_dump needs, and no backup volume is defined

- **ID:** A1-24
- **Severity:** Nit
- **Location:** DEPLOYMENT.md DEP-RB-03 lines 418-428, §4.1 lines 91-97; TRD.md SPK-03 step 2, line 250.
- **Failure scenario:** The backup role is created as "read-only plus what the dump tool needs" without BYPASSRLS, and `pg_dump` errors on FORCE RLS tables. If someone adds `--enable-row-security` to make it run, the dump contains zero rows (no tenant set, fail-closed policy), and the backup is silently empty. The dump writes to `/backup` inside the `postgres` container, but no volume exists, so it is lost on container recreation.
- **Evidence:** PostgreSQL `pg_dump`: "By default, pg_dump will set row_security to off ... If the user does not have sufficient privileges to bypass row security, then an error is thrown" (https://www.postgresql.org/docs/current/app-pgdump.html). DATA_MODEL.md line 758 already gives `rf_backup` BYPASSRLS, but DEPLOYMENT and TRD do not.
- **Proposed correction:** Cite DATA-ROL-01 in DEP-RB-03 step 1. Add a `pg_dump` as `rf_backup` with a row-count check to SPK-03. Add a `backup` volume (or a host path outside the repository) to §4.1.
- **Acceptance test:** In SPK-03 and T25, a dump and restore round-trip as `rf_backup` reproduces the per-tenant row counts.

### A1-25 TRD option B can cite current Temporal guidance instead of "believed"

- **ID:** A1-25
- **Severity:** Nit
- **Location:** TRD.md §9 option B, line 475; §2 line 21.
- **Failure scenario:** The decision waits on SPK-02 for a fact that is already published.
- **Evidence:** The Temporal docker-compose repository is archived ("All docker-compose examples have been moved to the samples-server repository") and says "You should use the temporalio/server image instead of temporalio/auto-setup" in production (https://github.com/temporalio/docker-compose). The auto-setup Docker Hub page lists allowed `DB` values `cassandra`, `mysql8` and `postgres12` (https://hub.docker.com/r/temporalio/auto-setup). PostgreSQL visibility needs v12 or later with Temporal Server v1.20 or later (https://docs.temporal.io/self-hosted-guide/visibility).
- **Proposed correction:** Replace "believed" with the citation and date. Point SPK-02 at the current samples-server compose files as its starting reference.
- **Acceptance test:** Document check that the citation is present. SPK-02 records which reference compose file it started from.

### A1-26 The proposal schema is maintained twice, in JSON Schema and in Pydantic

- **ID:** A1-26
- **Severity:** Nit
- **Location:** TRD.md SPK-01 step 4, line 156; TRD §2 line 20 (`zod` candidate).
- **Failure scenario:** The Node gateway validates against a hand-written schema that drifts from the Pydantic model. Valid proposals are rejected in Node, or the Node error codes differ from the Python ones, and T04 fails intermittently after a field change.
- **Evidence:** Line 156: "two forms kept in sync". No component owns the schema.
- **Proposed correction:** Make the Pydantic model the single owner. Generate JSON Schema from it at build time, have the gateway validate against the generated artifact (a JSON Schema validator rather than a separate zod model), and run a CI diff check like TRD-13.
- **Acceptance test:** A CI job regenerates the schema and fails on a diff. A contract test feeds the same fixtures to both validators and expects identical accept or reject results.

---

## Notes for the Elephant

- Already handled elsewhere: RLS role design (DATA_MODEL DATA-ROL-01), SSE polling (API_CONTRACTS API-S-04) and reconciler outbox usage (LLD REC-06) are better specified in the non-target documents. Several findings above (A1-02, A1-22, A1-24) are about the target documents contradicting or omitting those owners, not about missing design.
- Facts confirmed, so these items can be closed or narrowed:
  - `@earendil-works/pi-ai` exists at 1.7.0 (MIT).
  - The `mcp` Python SDK exists (Python 3.10+, v2 line).
  - Temporal supports PostgreSQL 12 or later for visibility.
  - Standard public-repository GitHub runners have 16 GB RAM.
- Not verified here: exact pi-ai lower-level API names (deliberately not named, per TRD-03), Presidio and spaCy version pairing for the chosen release, and the current Temporal server and Python SDK compatibility matrix. These belong to SPK-01, SPK-04 and SPK-02.
