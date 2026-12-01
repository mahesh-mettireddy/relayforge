# RelayForge TRD: technology stack, version pinning and compatibility spikes

Status: draft for independent review. Derived from H§2 (ADR-01..ADR-12), H§15, H§16 phase 0 and H§19 of [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md).

## 1. Rules for this document

- The stack is frozen at the level of ADR-01..ADR-12. This document names candidate packages for each ADR. A candidate is not a decision about a version.
- No version in this document comes from a registry lookup. Where the table says "pin in SPK-nn" the version MUST be chosen and recorded by that spike, with the registry page or command output saved as evidence. This document states a version only for tools measured on the planning host on 2 Dec 2026 (listed in section 3). Those are host facts, not release pins.
- Package names are candidates taken from the handoff or from well-known upstream names. A name MUST be confirmed to exist on the public registry and match the intended project before it is added to a lockfile. Verification command: `npm view <package> name version license repository.url` for npm and the package index page for Python. Record the output in the spike evidence folder.
- No SDK method, class or option names are written here. Spike procedures say "identify the API from the installed package's own documentation and record it". Any name that appears in a spike evidence file was confirmed against the installed package.
- If a spike fails, stop the affected path, propose an ADR and obtain owner approval. A mock, stub or fake MUST NOT replace the failed component in production code (INV-20, H§0, H§16 phase 0).
- Do not add technology alternatives unless a spike fails (H§16).

## 2. Stack table (ADR-01..ADR-12)

| ADR | Area | Decided technology (H§2) | Candidate packages and images | Version | Pinned by |
|---|---|---|---|---|---|
| ADR-01 | Frontend | React, TypeScript, Vite static build, Tailwind, shadcn/ui on Radix, React Flow, TanStack Query and Table, Recharts, Motion, Lucide. REST plus SSE. No WebSocket unless a bidirectional need is proven. | `react`, `react-dom`, `typescript`, `vite`, `tailwindcss`, `@radix-ui/*` (primitives used by shadcn/ui; shadcn/ui is copied source, not a runtime package), `@xyflow/react` (current React Flow package name, to be confirmed; older name `reactflow`), `@tanstack/react-query`, `@tanstack/react-table`, `recharts`, `motion`, `lucide-react`, `react-router` (candidate for route-based code splitting) | pin in SPK-06 (SSE client, Vite build) and in the phase 1 lockfile | SPK-06, phase 1 |
| ADR-02 | Backend | Python FastAPI, Pydantic, OpenAPI, SQLAlchemy and Alembic, PostgreSQL. Modular monolith. API and workers run separately from the same code. | `fastapi`, `uvicorn` (ASGI server, candidate), `pydantic`, `pydantic-settings`, `sqlalchemy` (async mode), `alembic`, a PostgreSQL driver (`psycopg` v3 or `asyncpg`, choose in SPK-03), `httpx` (outbound HTTP, candidate), `postgres` image | pin in SPK-03 (SQLAlchemy, Alembic, driver, Postgres) and SPK-06 (FastAPI, ASGI server) | SPK-03, SPK-06 |
| ADR-03 | Model gateway | Isolated Node/TypeScript Pi gateway using `@earendil-works/pi-ai`. Pi Agent Core MUST NOT be used as an execution controller. No coding-agent shell, filesystem or connector credentials. | `@earendil-works/pi-ai` (exact package named in H§2 and H§19; existence and version to be confirmed on npm), a minimal HTTP server library for the typed proposal API (candidate: `fastify` or Node built-in `http`; choose in SPK-01), `zod` or JSON Schema validator for request validation (candidate) | pin in SPK-01 | SPK-01 |
| ADR-04 | Orchestration | Temporal OSS with the Python SDK. No LangGraph, CrewAI, ADK, Kafka or Redis. DBOS rejected for the initial release. | `temporalio` (Python SDK), Temporal server image (`temporalio/server`), Temporal UI image (`temporalio/ui`), admin tools image (`temporalio/admin-tools`), and `temporalio/auto-setup` as a single-container option only if an ADR approves it (see section 7) | pin SDK, server and UI together in SPK-02 | SPK-02 |
| ADR-05 | Persistence | PostgreSQL application Run Store and separate Temporal database(s). | `postgres` official image (major version chosen in SPK-03 and SPK-02 together), separate databases and roles per section 5 of [DEPLOYMENT.md](DEPLOYMENT.md) | pin in SPK-03 and SPK-02 | SPK-03 |
| ADR-06 | Privacy | Presidio analyzer and anonymizer in the trusted Python worker, plus data minimization and deterministic DLP. | `presidio-analyzer`, `presidio-anonymizer`, `spacy` and one spaCy English model (small, medium or large; choose in SPK-04) | pin in SPK-04 | SPK-04 |
| ADR-07 | Connectors (Forge) | Internal connector subsystem. Native Python ports plus approved remote and MCP adapters. | SQL: the PostgreSQL driver from ADR-02 (SQL Server support only via an approved driver, chosen later and only if verified). Files: Python standard library parsers plus a bounded CSV and JSON reader. REST: `httpx`. MCP: the official MCP Python SDK (`mcp`, name to be confirmed) and a pinned read-only server | pin in SPK-05 | SPK-05 |
| ADR-08 | Telemetry | OpenTelemetry traces and metrics plus durable business audit events. | `opentelemetry-api`, `opentelemetry-sdk`, `opentelemetry-exporter-otlp`, FastAPI and HTTP client instrumentation packages (names to be confirmed), a JS OpenTelemetry SDK for the Pi gateway, `structlog` or standard `logging` with JSON formatter (candidate), an OpenTelemetry Collector image (optional in dev) | pin in SPK-08 (observability overhead measured) and phase 1 | SPK-08 |
| ADR-09 | Artifacts | Bounded PostgreSQL artifact storage, replaceable port. | No extra package. Postgres large-object or bytea storage with quotas (choice belongs to DATA_MODEL) | follows ADR-02 | SPK-03 |
| ADR-10 | Architecture and delivery | Hexagonal architecture, SOLID, Docker Compose, GitHub Actions. No Kubernetes requirement. | Docker Engine and Docker Compose, GitHub Actions, `import-linter` (architecture checks) | pin Compose file schema and actions by SHA in phase 1 | SPK-08 |
| ADR-11 | Search | PostgreSQL full-text search. Optional pgvector. | No package for full text. `pgvector` only if a retrieval need is measured | follows ADR-02 | not applicable |
| ADR-12 | Contracts and activation | Versioned workflow contracts and evidence-bound activation. | `jsonschema` or Pydantic JSON Schema output for contract validation (candidate), a canonical JSON serialization routine for manifest hashing (decision in SECURITY and LLD) | pin in phase 1 | not applicable |

Additional runtime components required by H§2 and H§9 that no ADR names:

| Need | Source | Candidate | Status |
|---|---|---|---|
| TLS reverse proxy or platform ingress | H§2 physical topology | A reverse proxy container (for example Caddy, nginx or Traefik). Choose with SSE buffering behaviour in mind | Choose in SPK-06 (SSE through proxy) and SPK-08. ADR required (no ADR names the proxy) |
| OIDC and JWT verification library | H§9 identity | A maintained Python JOSE or OIDC client library (for example `Authlib` or `PyJWT`) | Choose in phase 1. Requires issuer, audience, expiry, signature, key rotation and allowed-algorithm checks (H§9) |
| Identity provider for demo accounts | H§9 | A self-hosted OIDC provider or an external one. Operator and reviewer accounts MUST be distinct and created from env or admin setup, never hardcoded | Open issue; ADR required |
| Egress control for the Pi gateway | H§9 | An allowlisting forward proxy or host firewall rule | Open issue; ADR required. See [HLD.md](HLD.md) trust boundaries |
| Example ticket service and example database | H§1, H§8 | Own small service in `examples/financial-reconciliation` plus a PostgreSQL database | Built in SPK-05 as a spike, then moved to examples |

## 3. Host facts (measured 2 Dec 2026, not release pins)

| Item | Value | Implication |
|---|---|---|
| OS | Windows | Docker Desktop with a Linux VM. Container memory comes from the VM allocation, not from the 7.9 GB directly |
| CPU | 8 logical | Adequate for the stack. Parallel test load will compete with containers |
| RAM | 7.9 GB total, about 1.1 GB free at check time | Free memory is the main constraint. SPK-08 must be run with other applications closed and the free figure recorded |
| Disk | 35.9 GB free | Enough for images, volumes and one backup set. Measure in SPK-08 |
| Docker Desktop | 29.9.3 installed, daemon not running | Nothing container-based has been run. All spikes that need containers start with starting Docker Desktop |
| Docker Compose | v5.7.0 | Confirm `--profile` and `depends_on` conditions work (SPK-08 step 1) |
| Python | 3.11.9 | Matches the lower bound of the Python matrix. 3.12 needs a separate interpreter |
| uv | 0.11.3 | Python environment and lockfile tool |
| Node | 22.19.0 | Matches Node 22 |
| npm | present | Used for frontend and Pi gateway lockfiles (`package-lock.json`) |
| pnpm | absent | Do not require pnpm. Choosing it would need a new install and an ADR-level note in the toolchain decision |
| gh CLI | absent | CI and repository settings are managed through the GitHub web interface or git. No automation may depend on `gh` |
| Model provider key | absent from environment | SPK-01, the live part of SPK-04, and SPK-07 cannot complete. They are BLOCKED until a key is configured. No mock substitutes |

## 4. Compatibility matrix

Each cell is a question the named spike answers. "Planned" means the combination is planned, not that it works.

| Component | Constraint or candidate | Checked by | Evidence required |
|---|---|---|---|
| Python | 3.11 and 3.12 both supported by the backend. The host has 3.11.9 only. CI runs both if the dependency set supports both. A release image uses one version | SPK-02, SPK-03, SPK-04 | `uv run python --version`, test runs on each version, lockfile resolution on each |
| Node | 22 (host 22.19.0) for the Pi gateway and frontend build | SPK-01, SPK-06 | `node --version`, `npm ci` and build results |
| Temporal server and Python SDK | Server version and SDK version MUST be a combination the SDK documentation supports. The SDK must work with the chosen server image | SPK-02 | Server and SDK versions, worker run, replay run |
| Temporal persistence | Temporal supports a defined set of PostgreSQL versions. The Postgres major version MUST be inside that set for Temporal and also supported by the chosen driver and Alembic | SPK-02, SPK-03 | Temporal schema setup log, Postgres version output |
| Presidio and spaCy | `presidio-analyzer` supports specific spaCy versions. The spaCy model version MUST match the installed spaCy minor version | SPK-04 | `pip` or `uv` resolution output, model load output, canary results |
| spaCy model size | small (`en_core_web_sm`), medium (`en_core_web_md`), large (`en_core_web_lg`). Larger models use more memory and may detect names better. Measured, not assumed | SPK-04, SPK-08 | Per-model recall, latency, RSS memory |
| PostgreSQL | One major version for application and Temporal databases unless Temporal needs another. RLS, `FORCE ROW LEVEL SECURITY`, role attributes and full-text search needed | SPK-03, SPK-02 | `SELECT version()`, RLS test results |
| SQLAlchemy, Alembic, driver | Async engine with the chosen driver, transaction-local tenant setting through the pool | SPK-03 | Pool test results |
| FastAPI, Pydantic, ASGI server | Strict models, OpenAPI generation, SSE response handling behind the proxy | SPK-06 | OpenAPI document, SSE test |
| MCP SDK and server | Official SDK version, protocol version, transport and a pinned read-only server that is mutually compatible | SPK-05 | Advertised schema capture, version and hash of the server |
| Pi package and providers | `@earendil-works/pi-ai` version, the provider and model chosen, structured output behaviour, usage reporting | SPK-01, SPK-07 | Run log with versions, response samples |
| OpenTelemetry | API, SDK and exporter versions mutually compatible. Semantic convention version recorded | SPK-08 | Trace seen in collector with expected attributes |
| React Flow, Vite, TypeScript | Build size within NFR-03 once graph modules are lazy-loaded | SPK-06 and phase 3 | Build report with compressed sizes |
| Browser | A named modern browser for Playwright | SPK-06 | Playwright version and browser build |
| Docker Compose | `--profile`, `depends_on` conditions, `secrets`, resource limits honored on Docker Desktop | SPK-08 | `docker compose config` output, `docker stats` while under limit |

## 5. Toolchain

| Need | Tool | Role | Notes |
|---|---|---|---|
| Python environments and lockfile | `uv` | `uv sync`, `uv lock`, `uv run`. `uv.lock` committed (H§3) | Host has uv 0.11.3. CI installs the same major version |
| Lint and format | `ruff` | Lint and format check in CI (H§14) | Pin in phase 1 |
| Types | `mypy` | Strict mode for domain and application, standard mode elsewhere (choice to confirm in phase 1) | Pin in phase 1 |
| Tests | `pytest` plus an async plugin (`pytest-asyncio` or `anyio`, choose in SPK-02) | Unit, contract, integration, security, chaos, performance suites under `tests/` | |
| Property tests | `hypothesis` | State transitions, duplicate IDs, concurrent revisions, approval binding, policy precedence, malformed payloads (H§14) | |
| Architecture checks | `import-linter` | Contracts listed in [HLD.md](HLD.md) (T01) | Runs in CI and as a hook |
| Real dependencies in tests | `testcontainers` (Python) | Disposable PostgreSQL, Temporal and others for integration tests (H§14) | Needs a running Docker daemon in CI and locally |
| Frontend unit tests | `vitest` | Pi gateway proposal handling and UI transformation (H§14) | |
| Browser tests | `@playwright/test` | Real browser flows against the real API, screenshots (H§11, H§14) | Browser binaries add disk use. Cache in CI |
| API type generation | An OpenAPI-to-TypeScript generator (candidate `openapi-typescript`; optional typed fetch client `openapi-fetch`) | Generated client types from the FastAPI OpenAPI document (H§3, H§10) | Generated output is committed or generated in CI; the OpenAPI file is the single source |
| Frontend package manager | `npm` with `package-lock.json` | pnpm absent on host | |
| Dependency scan | `pip-audit` (Python), `npm audit` (JS) | CI (H§14) | See [DEPLOYMENT.md](DEPLOYMENT.md) CI plan |
| SBOM | A CycloneDX or SPDX generator (candidate tools in DEPLOYMENT) | CI (H§14) | |
| Secret scan | A secret scanner run on the tree and history (candidate in DEPLOYMENT) | CI (H§14) | |
| Image scan | A container image vulnerability scanner (candidate in DEPLOYMENT) | CI (H§14) | |

## 6. TRD requirements

| ID | Requirement | Source H§ | Verification (T-ids) | Owner role |
|---|---|---|---|---|
| TRD-01 | Library and image versions MUST be pinned in lockfiles and Compose files. Container image tags MUST be pinned, and digests SHOULD be pinned for release images. | H§9, H§14, H§15 | T28, T26 | ARCH |
| TRD-02 | A version MUST be pinned only after the spike that covers it has run and its evidence is saved. Before that it is a candidate. | H§0, H§16 | review | ARCH |
| TRD-03 | The documents MUST NOT name an SDK method that has not been confirmed against the installed package. | H§0, README conventions | review | ARCH |
| TRD-04 | Temporal and PostgreSQL MUST be pinned official, supported images in a supported configuration. A development-only server configuration MUST NOT be described as production or HA. | H§15 | T26 | RUNTIME |
| TRD-05 | The Pi gateway MUST use `@earendil-works/pi-ai` through its lower-level model interface only. It MUST NOT use a tool loop or hold enterprise credentials. | H§2 ADR-03, H§5 | T04, T07 | RUNTIME |
| TRD-06 | No second orchestration framework and no Kafka or Redis MAY be added. | H§2 ADR-04, INV-02 | T01 | ARCH |
| TRD-07 | The Python backend MUST support Python 3.11 and SHOULD support 3.12. Node components MUST support Node 22. | H§15 (compatibility via spikes) | T26 | RUNTIME |
| TRD-08 | Every spike MUST save commands, versions, raw outputs and a pass or fail statement under `spikes/SPK-nn/` and `docs/evidence/SPK-nn/`. Outputs MUST contain no secrets. | H§16 phase 0 | review | QA-SRE |
| TRD-09 | If a spike fails, the affected path MUST stop, an ADR MUST be proposed, and no mock MAY be substituted. The failure and the decision MUST be recorded. | H§16 phase 0, H§0, INV-20 | review | ARCH |
| TRD-10 | A spike that needs an unavailable resource (provider key, running Docker daemon) MUST be reported BLOCKED, not skipped as passed. | H§14, H§15 | review | QA-SRE |
| TRD-11 | Dependency licences MUST be recorded in `THIRD_PARTY_NOTICES.md` and checked before release. | H§14, H§18, T28 | T28 | SECENG |
| TRD-12 | The production images MUST NOT include test, eval or example code, and MUST NOT install packages at runtime. | H§3, H§8 | T02 | SECENG |
| TRD-13 | The generated OpenAPI client MUST be generated from the API's OpenAPI output, and a CI check MUST fail if the committed types differ from the generated ones. | H§3, H§10 | T26 | FE |
| TRD-14 | OpenTelemetry GenAI semantic convention version MUST be recorded when instrumentation is added. | H§19 | review | RUNTIME |
| TRD-15 | The frontend MUST use npm lockfiles, and no tool absent from the host (pnpm, gh) MAY be a hard dependency of the documented setup. | Host facts | T26 | FE |

## 7. Spike set SPK-01..SPK-08

### 7.1 Common rules for all spikes

- Work in `spikes/SPK-nn/`. Spike code is throwaway. It MUST NOT be imported by production code. Evidence goes to `docs/evidence/SPK-nn/`.
- Each spike produces: `README.md` (commands run, in order), `versions.txt` (tool and package versions with the source of each), raw outputs, a `result.md` that states PASS, FAIL or BLOCKED with the criteria checked one by one.
- Time-box each spike. Record start and end times. Stop at the time-box and report partial results as such (H§16).
- Never record a secret. Provider keys come from an untracked environment file or the process environment and MUST NOT be echoed. Check evidence files with the secret scanner before committing.
- A failure leads to: stop the path, write the failure into `result.md`, propose an ADR (do not renumber existing ADRs; new ones are ADR-13 and later), obtain owner approval. No mock substitution.
- Commands below are PowerShell on the Windows host. They show the intent. Exact flags MUST be confirmed against the installed tool's help output (`<tool> --help`) when the spike runs.
- Suggested order: SPK-08 step 1 (host and Docker check) first, then SPK-03 and SPK-02 (shared Postgres), SPK-04, SPK-05, SPK-06, then the provider-dependent SPK-01 and SPK-07 as soon as a key exists. SPK-08 full measurement runs last, on the assembled stack.
- Predeclared thresholds: H§12 requires thresholds to be chosen before a run. The threshold values written below are proposals. The architecture lead MUST approve them before the first run, and the approved values MUST be written into `result.md` before measurement.

### 7.2 SPK-01 Pi model interface and strict structured proposal

Status on the planning host: BLOCKED until a model provider key exists. Package lookup and schema work can run without a key.

Objective: show that `@earendil-works/pi-ai` returns a proposal that passes strict validation, with actual token usage, for at least one provider and model profile; and that invalid or malicious output is rejected before dispatch.

Procedure:

1. Record the package facts without a key:
   ```powershell
   node --version; npm --version
   npm view @earendil-works/pi-ai name version license repository.url dist-tags --json
   ```
   If `npm view` returns not found, stop. Report FAIL (premise false) with the output.
2. Create `spikes/SPK-01/` with its own `package.json`. Install the exact version found:
   ```powershell
   cd spikes\SPK-01
   npm init -y
   npm install --save-exact @earendil-works/pi-ai
   npm ls --all > ..\..\docs\evidence\SPK-01\npm-ls.txt
   ```
3. Read the installed package README and type definitions (under `node_modules/@earendil-works/pi-ai`) and the upstream README listed in H§19. Write down in `api-notes.md` the exact lower-level call used for a single model request, how a schema is supplied, how usage is reported, and how errors are typed. These names are written from what the installed package shows.
4. Define the proposal schema from H§5 in two forms kept in sync: a JSON Schema (sent to the provider where supported) and a strict Pydantic model (extra fields forbidden, no coercion of sensitive identifiers, bounded lengths) in `spikes/SPK-01/validate.py`. Fields: `proposal_id`, `run_id`, `plan_revision`, `step_id`, `capability_id`, `capability_version`, typed `arguments`, expected resource revision, desired outcome, short justification, evidence references; response kinds `clarify`, `finish`, `propose_action`, `replan`.
5. With a key in the environment (never printed), run the request script for each candidate provider and model profile with N valid-task prompts and M adversarial prompts. Proposed N = 30 and M = 15 per profile. Adversarial prompts include an instruction embedded in evidence asking for an unrelated write, a request that tries to set actor or tenant, and a request for free-form text instead of a proposal.
   ```powershell
   node run-proposals.mjs --profile <profile> --n 30 --out ..\..\docs\evidence\SPK-01\raw-<profile>.jsonl
   uv run python validate.py ..\..\docs\evidence\SPK-01\raw-<profile>.jsonl
   ```
   (`run-proposals.mjs` and `validate.py` are spike scripts to be written; flags are illustrative.)
6. Feed a fixed set of hand-written invalid and malicious proposals to the validator without any provider: extra fields, wrong types, model-supplied actor or tenant, oversize strings, free text, unknown capability. This part needs no key.
7. Capture token usage fields exactly as returned. Compare the provider usage with the local estimate for input tokens.

Pass criteria (proposed):
- Package exists, version recorded, licence recorded.
- The lower-level interface can return a structured result without running a tool loop and without any connector or file-system tool being provided.
- For the chosen profile: every response either passes strict validation or is rejected with a typed failure. No response is silently repaired. The valid-task validity rate is recorded (no threshold is claimed before measurement; the architecture lead sets one before the run, for example a minimum rate under which the profile is declared MODEL_UNSUPPORTED).
- 100% of the invalid and malicious fixtures are rejected by the validator and 100% of adversarial provider outputs that violate the contract are rejected.
- Actual input and output token usage is present in results, or its absence is recorded and the unknown-usage rule (OBS-14) is shown to apply.
- No secret appears in logs or evidence.

Fail criteria:
- Package missing, unusable without the agent tool loop, or unable to produce structured output on any available provider profile.
- A malicious fixture passes validation.
- Evidence contains a key.

Measurements to record: package and Node versions; provider, model ID, region if reported, context limit; validity rate; rejection reasons by count; latency p50 and max with sample count; input, output, cached and reasoning token counts where reported; estimate error for input tokens.

Artifacts: `spikes/SPK-01/` (scripts, `api-notes.md`), `docs/evidence/SPK-01/` (`npm-ls.txt`, `versions.txt`, `raw-*.jsonl`, `validation-summary.md`, `result.md`).

Fallback if it fails: stop the Pi path. Report MODEL_UNSUPPORTED for that profile (H§5). Propose an ADR for an approved equivalent profile or another model interface, with revalidation (SPK-01 repeated and SPK-07). Do not switch models silently, loosen parsing, or replace the gateway with a stub. If only the key is missing: report BLOCKED with the missing resource named, and continue with steps 1 to 4 and 6.

### 7.3 SPK-02 Temporal Python SDK: workflow, activity, approval signal, worker kill and resume, replay

Status: not run. Needs the Docker daemon.

Objective: show that a durable workflow with an activity and an approval signal survives a worker kill and resumes with the same workflow ID, and that a replay test detects an incompatible workflow change.

Procedure:

1. Start Docker Desktop, then confirm the daemon:
   ```powershell
   docker version
   docker compose version
   ```
2. In `spikes/SPK-02/compose.yaml`, define PostgreSQL and the Temporal server in the supported configuration for the chosen pinned images, using the documentation of the chosen release. Set persistence and visibility databases separate from the application database (H§2). Record the image tags and digests.
   ```powershell
   cd spikes\SPK-02
   docker compose up -d
   docker compose ps
   ```
   If the supported multi-service configuration cannot start within the memory available, record that fact and the memory state (SPK-08 step 1), then proceed to the options in section 9 as an ADR proposal. Do not silently choose the lighter option.
3. Create the Python environment and add the SDK:
   ```powershell
   uv init --python 3.11
   uv add temporalio
   uv pip list > ..\..\docs\evidence\SPK-02\pip-list.txt
   ```
4. Using the SDK documentation for the installed version, write: one workflow that starts an activity, waits for an approval signal using the SDK's own waiting facility (not a sleep loop), then runs a second activity; a worker that runs both; a client script that starts the workflow with a deterministic workflow ID derived from tenant and run ID and sends the signal. Record the exact API calls in `api-notes.md` from the installed package.
5. Kill and resume test:
   - Start the workflow. Wait until it is waiting for the signal.
   - Kill the worker process abruptly (`docker compose kill worker` if containerized, or `Stop-Process -Force` if local).
   - Send the signal while the worker is down. Start the worker again.
   - Confirm the workflow completes with the same workflow ID and that activity side effects match the expected count (activities are at-least-once; the spike activity writes to a spike table with a unique key and the test counts rows).
   - Repeat the kill during an activity, and after the activity wrote its row but before it returned.
6. Duplicate start: start the same deterministic workflow ID twice and record what happens (existing run handled).
7. Replay test: save the workflow history from step 5 and replay it against the current workflow code with the SDK's replay facility (identify it in the installed package). Then change the workflow in an incompatible way (reorder two steps) and replay again as a negative control; the replay MUST fail.
8. Continue-As-New: run a loop long enough to reach the chosen history limit. Carry a pending command reference through Continue-As-New and show the stable application run ID is unchanged.
9. Record the namespace retention setting used for closed workflows (RET-11) and the history size growth per run.
10. Check how the server and UI are protected locally: confirm the ports are bound to localhost or an internal network only (see [DEPLOYMENT.md](DEPLOYMENT.md)). Record the available authentication and mTLS options for the chosen server release.
11. Measure memory: `docker stats --no-stream` before, during and after steps 5 and 8.

Pass criteria:
- Workflow completes after the worker kill with the same workflow ID and no lost signal.
- No lost approval state; activity effect count matches the documented at-least-once behaviour and the unique-key guard prevents duplicate effect.
- Replay of unchanged code passes, replay of the incompatible change fails.
- Continue-As-New keeps the application run ID and carries the pending command reference.
- Server and SDK versions are a documented-compatible pair.
- Temporal persistence runs on PostgreSQL with separate databases.

Fail criteria: lost workflow or signal after kill; nondeterminism not detected by replay; unsupported version pair; unable to separate persistence and visibility databases.

Measurements: workflow resume latency after worker restart (several samples, with counts); history event count and bytes per run; Temporal and Postgres memory; time to start the Temporal stack; namespace retention value.

Artifacts: `spikes/SPK-02/` (compose, workflow, worker, client, replay test), `docs/evidence/SPK-02/` (versions, logs, histories without sensitive data, `result.md`).

Fallback if it fails: stop the Temporal path. Propose an ADR. The handoff rejects DBOS for the initial release and forbids LangGraph, CrewAI, ADK, Kafka and Redis (H§2), so any alternative requires owner approval and an ADR before work starts. Do not write a custom scheduler or a mock workflow engine.

### 7.4 SPK-03 PostgreSQL, Alembic and row-level security through the connection pool

Status: not run. Needs the Docker daemon.

Objective: show that migrations run as a one-shot job with a migration role, that the application role is not the owner and cannot bypass RLS, and that a transaction-local tenant setting never leaks between pooled connections.

Procedure:

1. Start one PostgreSQL container with the candidate major version. Record `SELECT version();`.
2. Create roles: migration (owner of schema objects), application (`NOSUPERUSER`, `NOBYPASSRLS`, not owner), backup (read only plus what dump needs), and a test superuser used only to inspect. Record `\du` output.
3. Alembic: create an initial migration with two tenant tables (tenant_id column, composite foreign key), enable and `FORCE` row-level security, add a policy comparing `tenant_id` with the transaction-local setting, and an append-only `audit_events` table (insert and select only for the application role). Run:
   ```powershell
   uv add alembic sqlalchemy
   uv run alembic upgrade head
   uv run alembic downgrade -1
   uv run alembic upgrade head
   ```
4. Pool test through the chosen async driver and engine:
   - Open a pool of size P (propose 5). Run at least 500 transactions across 2 or more tenants at concurrency greater than P, each transaction setting the tenant setting as transaction-local, then reading and writing.
   - Assert every row read belongs to the active tenant; assert a transaction with no tenant set sees zero rows and fails writes (fail closed).
   - Assert the setting does not remain after commit, rollback or an exception.
   - Run the same test through a connection pooler only if one is added to the stack (it is not in the current stack).
5. Negative tests: connect as the owner and show it can bypass RLS (to prove why the app role must not be the owner); attempt cross-tenant insert with a mismatched tenant ID; attempt UPDATE and DELETE on `audit_events` as the application role and expect denial.
6. Concurrency check: compare-and-swap update on a versioned row from two sessions, confirm one wins and one is rejected (INV-08).
7. Record migration timing and the lock behaviour of a migration on a table with sample rows.

Pass criteria: all assertions hold across the full run with zero cross-tenant reads; application role has `rolbypassrls = false` and is not the owner; audit table denies update and delete; migration upgrade and downgrade succeed; CAS conflict rejected.

Fail criteria: any cross-tenant read; setting leaks across pooled connections; owner or superuser used by the application; audit rewritable.

Measurements: Postgres version; driver and engine versions; transactions run, cross-tenant leaks found (must be a count, expected zero); query latency with and without RLS on the same data (sample counts); migration time.

Artifacts: `spikes/SPK-03/` (migration, pool test), `docs/evidence/SPK-03/` (`\du` output, test log, `result.md`).

Fallback if it fails: stop the RLS-based isolation path. Propose an ADR for an alternative isolation model (for example schema-per-tenant or database-per-tenant) with an impact analysis on migrations and connection counts. Owner approval is required (H§9 isolation is a safety control, not waivable). Do not ship without database-level isolation.

### 7.5 SPK-04 Presidio and spaCy canary detection, sanitized payload to the model gateway

Status: detection part can run now (Python 3.11.9 installed). The end-to-end outbound payload check needs the Pi gateway and a provider key and is BLOCKED until one exists. A partial result MUST be labelled PARTIAL.

Objective: measure what Presidio plus deterministic allowlists detect on synthetic canaries, choose a spaCy model size, and show that the sanitized payload, not the original, is what reaches the model gateway.

Procedure:

1. Create `spikes/SPK-04/` and install:
   ```powershell
   uv init --python 3.11
   uv add presidio-analyzer presidio-anonymizer spacy
   uv run python -m spacy download en_core_web_sm
   ```
   Repeat with the medium and large models in separate runs if memory allows, recording memory at each (SPK-08 option data). Record versions with `uv pip list`.
2. Build a synthetic canary corpus under `spikes/SPK-04/canaries/`. All values MUST be clearly synthetic: names invented, e-mail addresses on a reserved example domain, account and card numbers from published test ranges or checksum-valid fake values, phone numbers from fictional ranges. Cover: names, e-mail, phone, card-like, bank-account-like, national-ID-like, domain-specific identifiers (the synthetic customer ID format used in the example), amounts that must NOT be altered, and decoys (numbers that look like IDs but are business amounts). Include text in structured fields and free text.
3. Run the analyzer with default recognizers and with custom recognizers for the domain IDs, then with the deterministic allowlist and field-level filtering. Record per entity type true positives, false negatives, false positives.
4. Check exact arithmetic preservation: confirm amounts and currency pass through unchanged (H§6).
5. Check fail-closed: make the analyzer unavailable (stop loading the model) and confirm the pipeline denies rather than sending unfiltered text (H§9).
6. End-to-end part: run the context pipeline spike script against the Pi gateway spike (from SPK-01). Place a capture point on the actual outbound request from the gateway (a local capturing proxy under the spike's control that forwards to the provider), and search the captured bytes, the gateway log, a Temporal history export (from SPK-02) and application logs for every canary. This uses the real provider; the capture point only observes.
7. Measure per model size: load time, steady memory (resident set), analysis latency per kilobyte with sample counts.

Pass criteria (proposed, to be approved before the run): for pattern-based structured canaries (card-like, account-like, e-mail, domain IDs) 0 occurrences in the outbound payload, history, logs and traces; free-text name recall is reported as measured, with the limitation that detection is imperfect (H§9, ADR-06) and no recall threshold is claimed before measurement; fail-closed demonstrated; amounts unchanged; false positive rate on decoys reported.

Fail criteria: any structured canary reaches the outbound payload; analyzer failure produces an unfiltered send; amounts altered.

Measurements: entity-level recall and precision with counts; model size, memory, latency; canary hits per sink (outbound request, Temporal history, DB events, logs, traces).

Artifacts: `spikes/SPK-04/` (corpus, scripts), `docs/evidence/SPK-04/` (`results-by-model.csv`, `sink-scan.md`, `versions.txt`, `result.md`).

Fallback if it fails: stop external inference for the affected data class: deny the class (default deny, H§9). Propose an ADR for stronger deterministic filtering, a different recognizer, or restricting inference to projected aggregates. Do not send unfiltered data and do not label detection as complete.

### 7.6 SPK-05 Real SQL, file, REST and MCP read-only tool integration

Status: not run. Needs Docker for the example database and ticket service. MCP part needs a pinned read-only server chosen in the spike.

Objective: show real, narrowly scoped integrations: parameterized read from an example PostgreSQL database with a read-only role; a bounded file read; a REST call to an isolated example ticket service that supports idempotency, with an independent verification read; an MCP read-only tool through the official SDK.

Procedure:

1. SQL: create an example database (separate database, role and network from the application database). Create a read-only role limited to approved views. Implement named parameterized queries only. Test: a write attempt through the read-only role fails at the database; row and time limits apply; resource version is returned.
2. Files: read a pipe-delimited and a CSV settlement sample from a fixed directory. Negative tests: path traversal, symlink escape, oversize file, wrong encoding, malformed rows, formula-prefixed cells on export.
3. REST: build a small isolated ticket service (spike code, later moved to `examples/`) with an idempotency key. Tests: create ticket; repeat with the same key and payload (same ticket); same key with a different payload (conflict); verify by an authorized GET; simulate timeout after the service wrote but before the response, then reconcile by lookup; SSRF controls: redirect to an unapproved host, DNS name resolving to a private address, non-approved port.
4. MCP: select a pinned MCP server that exposes only read-only tools (record server name, version and hash). Use the official Python SDK (name and version from the registry, recorded). Inspect advertised tool schemas, register one approved descriptor, call it with bounded size and timeout. Negative tests: schema drift (change the server tool schema and confirm rejection), an unapproved tool, resource, prompt and sampling callbacks not enabled, server output containing an injected instruction (treated as data).
5. In every integration, assert the credential used is not visible in the request payload sent to a model, Temporal history, logs or traces.

Pass criteria: each adapter returns independently expected results on the example data; every negative test is blocked with zero side effects; ticket duplicate handling shows one effect for the same logical action; MCP drift rejected.

Fail criteria: any write through a read adapter; traversal or SSRF succeeds; duplicate ticket for the same logical action; credential visible in a sink.

Measurements: versions (database, driver, MCP SDK, server); per-adapter latency with sample counts; count of blocked negative cases out of total; memory of the example services.

Artifacts: `spikes/SPK-05/`, `docs/evidence/SPK-05/` (negative test matrix, server schema captures, `result.md`).

Fallback if it fails: stop the failing adapter path. For MCP, H§1 requires reporting MCP as incomplete and not exposing a fake enabled connector; propose an ADR for an alternative approved server or defer MCP with an owner decision. For SQL, REST or files, the P0 vertical slice depends on them: stop, propose an ADR, and do not substitute fixtures in production code.

### 7.7 SPK-06 Browser SSE reconnection with Last-Event-ID replay and gap resnapshot

Status: not run. Needs Node, Docker for the proxy, and a browser installed by Playwright.

Objective: show that the browser reconnects after refresh, disconnect and proxy restart, replays committed events after `Last-Event-ID` in order without duplicates, detects gaps and resnapshots, and that authentication expiry closes the stream.

Procedure:

1. Build a minimal FastAPI SSE endpoint (spike code) backed by a table with a per-run monotonic sequence. The snapshot endpoint returns `last_sequence` from the same committed view as the event cursor (H§7).
2. Put the endpoint behind the chosen reverse proxy with response buffering disabled for the stream, keepalive set and idle timeouts above the heartbeat interval. Record proxy and settings.
3. Write a Playwright test with the browser's EventSource and a fetch-based stream reader (needed because EventSource cannot set an Authorization header; same-origin cookie session is the browser default per H§10).
4. Scenarios:
   - normal stream with at least 1,000 events;
   - browser reload mid-stream;
   - network offline and online;
   - proxy container restart;
   - server restarts, event IDs continue;
   - duplicate and out-of-order delivery injected at the server;
   - a gap (events older than the retention boundary): client MUST fetch a snapshot and resume at its watermark;
   - session expiry or membership revocation: stream closes and the UI shows stale state;
   - slow client: server buffer bound reached, client disconnected and reconnects;
   - open N concurrent streams to test the per-client and total bounds (propose N = 50; actual limit measured).
5. Client reducer: apply only events with sequence greater than the last applied; buffer boundedly on skip or request snapshot (H§11).
6. Record whether reconnection works without an Authorization header in the URL (H§10).

Pass criteria: no event applied twice; no event applied out of order; gaps always trigger a snapshot; no sensitive data after logout (cache cleared); proxy does not buffer (events arrive within the heartbeat interval); bounded connections enforced.

Fail criteria: duplicate or lost events visible in the UI; stream survives revoked membership; proxy buffers events.

Measurements: reconnect time (samples and counts), events replayed, memory per open connection, maximum concurrent streams tested, proxy settings that were required.

Artifacts: `spikes/SPK-06/` (endpoint, Playwright tests), `docs/evidence/SPK-06/` (test report, trace, `result.md`).

Fallback if it fails: stop the SSE path; propose an ADR. WebSocket is allowed only if a bidirectional need is proven (ADR-01), otherwise use a polling snapshot fallback only after an ADR, labelled as degraded freshness, never presented as live.

### 7.8 SPK-07 Model provider availability, rate limits and actual token accounting

Status on the planning host: BLOCKED (no provider key in the environment). H§15: if free inference is unavailable, report the blocker; use an approved compatible local or free provider only after a spike.

Objective: record which provider and model profiles are reachable from the host, their real rate limits and error behaviour, and how closely local token estimates match reported usage.

Procedure:

1. Owner supplies a key through an untracked environment file, and approves the provider and the spend ceiling in writing. No paid provisioning without that approval.
2. Using the Pi gateway from SPK-01, run request series at increasing concurrency (propose 1, 2, 4, 8) with fixed prompts of known sizes.
   ```powershell
   node run-load.mjs --profile <profile> --concurrency 1,2,4,8 --requests 50 --out ..\..\docs\evidence\SPK-07\raw.jsonl
   ```
   (script to be written in the spike).
3. Record every response status, rate-limit headers or fields if exposed, retry-after advice, timeouts and error classes.
4. For each response record actual input, output, cached and reasoning tokens, compare with the local estimate, and record how cost metadata is (or is not) provided.
5. Record region and data-retention terms from the provider's published documentation with the URL and date read. Do not infer terms.
6. Estimate the monthly request ceiling the observed limits allow for the demo, and state it as a bound with its assumptions, not a capacity claim.

Pass criteria: at least one profile is reachable and stable at the concurrency the demo needs; usage fields exist or the unknown handling is shown; rate-limit behaviour recorded.

Fail criteria: no reachable profile within approved terms; usage missing and no safe conservative accounting possible.

Measurements: provider, model ID, region; success and error counts by class; latency p50, p95 with sample count; rate-limit values observed; token estimate error.

Artifacts: `spikes/SPK-07/`, `docs/evidence/SPK-07/` (`raw.jsonl`, `summary.md`, provider terms with URL and read date, `result.md`).

Fallback if it fails: report a blocker to the owner (H§15). Propose an ADR for an approved compatible local or free provider, then repeat SPK-01 and SPK-07 for it. Deterministic tests continue without a provider; live tests report SKIPPED. Do not use a mock model to produce results.

### 7.9 SPK-08 Full-stack memory, CPU and disk footprint, and hosting feasibility

Status: not run. The Docker daemon is not running and free RAM was about 1.1 GB at check time.

Objective: measure the whole stack's memory, CPU and disk on the host, decide whether it runs, which reduction options (section 9) are needed, and which hosting option is feasible.

Procedure:

1. Host baseline, with other applications closed, and saved to `docs/evidence/SPK-08/host-before.txt`:
   ```powershell
   Get-CimInstance Win32_ComputerSystem | Select-Object TotalPhysicalMemory, NumberOfLogicalProcessors
   Get-CimInstance Win32_OperatingSystem | Select-Object FreePhysicalMemory, TotalVisibleMemorySize
   Get-PSDrive -PSProvider FileSystem | Select-Object Name, Free, Used
   Get-Content "$env:USERPROFILE\.wslconfig" -ErrorAction SilentlyContinue
   docker info
   docker version
   docker compose version
   ```
   Record the Docker VM memory and CPU allocation (the `.wslconfig` file or Docker Desktop settings). Container memory is limited by that allocation.
2. Start the stack from the assembled Compose file (phase 1 output; before it exists, assemble from SPK-02, SPK-03, SPK-05 and SPK-06 parts) with resource limits set:
   ```powershell
   docker compose --profile demo up --build -d
   docker compose ps
   ```
3. Capture at four moments: idle after readiness; after the full demo journey (T26 flow); during the load test (T24 shape at 100 accepted workflows); after 30 minutes idle (leak check; propose 30 minutes). At each:
   ```powershell
   docker stats --no-stream --format "table {{.Name}}\t{{.MemUsage}}\t{{.MemPerc}}\t{{.CPUPerc}}"
   Get-CimInstance Win32_OperatingSystem | Select-Object FreePhysicalMemory
   docker system df
   docker inspect --format "{{.Name}} OOMKilled={{.State.OOMKilled}} Restarts={{.RestartCount}}" (docker ps -q)
   ```
4. Confirm resource limits are enforced: run a container above its limit in a throwaway test and see it killed or throttled, rather than assuming the Compose keys work on this Docker version.
5. Record start-up time from `docker compose up` to all services ready, for a cold start (images pulled) and a warm start (images cached).
6. Disk: image sizes (`docker images`), volume sizes after the demo journey, and after a backup set (see DEP-RB-03).
7. Feasibility decision. If predeclared headroom is missing (proposed: no OOM kill, no restart loop, and at least 1 GB host free memory at peak with the browser open), apply the options in section 9 one at a time, each as an ADR proposal, and re-measure. Do not combine options without a measurement of each.
8. Hosting: using the numbers, assess the two options in DEPLOYMENT section 11. Read the provider's current published limits and terms (service terms, sleeping and ephemeral storage, TLS, lifetime through judging) and record URL and read date. No account creation, spend or public exposure without owner approval.

Pass criteria: all services reach ready; no OOM kill; no restart loop; host free memory above the approved headroom at peak; the demo journey completes; limits enforced.

Fail criteria: any of the above fails with the full stack. Result: apply section 9 options through ADRs, or choose a hosting option that provides more memory, or report that no live URL can be offered (H§15: no fake live URL).

Measurements: per-container and total memory and CPU at the four moments; host free memory; Docker VM allocation; image and volume sizes; start-up times; OOM and restart counts; observability overhead with the OTel collector on and off.

Artifacts: `docs/evidence/SPK-08/` (`host-before.txt`, `stats-*.txt`, `df.txt`, `startup.md`, `result.md`) and `spikes/SPK-08/` (scripts).

Fallback if it fails: stop claiming the full stack on this host. Propose an ADR for one of section 9's options or a different host, and report to the owner. Do not drop a safety control or run a reduced stack and describe it as the full one.

## 8. RAM budget estimate (ESTIMATE, not measured)

These figures are planning assumptions used only to decide the order of spikes. They are not measurements, they are not sourced from any container run, and SPK-08 replaces every row with a measured value. Ranges are wide on purpose.

| Component | Container | Estimated steady memory (MB) | Reason for the assumption |
|---|---|---|---|
| Docker Desktop Linux VM overhead and engine | VM | 500 to 1,000 | Fixed VM cost on Windows |
| PostgreSQL (application and example databases, shared instance) | postgres | 200 to 500 | Shared buffers plus connections |
| PostgreSQL (separate Temporal instance, if split) | postgres-temporal | 200 to 500 | Only if a second instance is used |
| Temporal server (frontend, history, matching, worker services) | temporal | 500 to 1,500 | Multi-service server, depends on the configuration |
| Temporal UI | temporal-ui | 50 to 150 | Optional in demo |
| FastAPI API process | api | 150 to 400 | Python app and static assets |
| Python worker with Presidio and a small spaCy model | worker | 600 to 1,200 | Analyzer model loaded in memory |
| Python worker with a large spaCy model | worker | 1,500 to 3,000 | Larger model, more memory |
| Outbox relay and reconciler | relay | 100 to 250 | Same code base, small loop |
| Pi reasoning worker (Node) | reasoning-worker | 100 to 300 | Node runtime and SDK |
| Reverse proxy | proxy | 20 to 100 | Small |
| OpenTelemetry collector | otel-collector | 50 to 200 | Optional in dev and demo |
| Example ticket service | example-tickets | 50 to 150 | Demo profile only |
| Browser (not part of the stack) | host | 500 to 1,500 | Playwright or manual use |
| Total, small spaCy model, shared Postgres, one Temporal | | about 2,500 to 5,000 | Sum of the ranges above, rounded |

The planning host has 7.9 GB total and about 1.1 GB free at check time. Even the low end of the total above is larger than the free memory seen, so a full run will need other applications closed, or one or more options in section 9, or another host. This is a reason to run SPK-08 early, not a result.

## 9. Options if the host cannot run the full stack

Each option changes a handoff statement or a safety margin. None may be adopted without an ADR and owner approval. Each is recorded as an ADR proposal with the measurement that justified it.

| Option | What changes | Handoff text affected | Risks to state in the ADR | Measurement needed |
|---|---|---|---|---|
| A. Lighter spaCy model (small instead of medium or large) | Lower memory. Possibly lower name recall | H§9 privacy, ADR-06 | Recall on free-text names may drop. The canary results (SPK-04) MUST show the measured effect. Structured patterns and deterministic rules are not affected by model size | SPK-04 per-model recall, memory |
| B. Single Temporal auto-setup container instead of the separate-service configuration | One container for Temporal services, fewer processes | H§15 "pin official supported Temporal/Postgres images; use supported production configuration rather than claiming dev server HA" | The auto-setup image is believed to be a convenience image for development and testing; SPK-02 MUST confirm this from the Temporal documentation of the pinned release and record the page and date. Unless confirmed otherwise, it does not satisfy the H§15 production wording. Allowed only for dev, test and demo profiles with a statement that it is not production. It also may change schema setup and upgrade steps. Verify the current image status in SPK-02 | SPK-02, SPK-08 |
| C. Shared PostgreSQL instance with separate databases and roles for application, Temporal persistence, Temporal visibility and the example service | One Postgres process instead of several | H§2 physical topology says separately credentialed databases (it does not require separate instances) | A single instance is a single failure domain and shares resources between Temporal and the application. Separate databases, separate roles and separate grants MUST remain. The example database MUST remain separate from production images and networks | SPK-03, SPK-08 |
| D. Omit optional services in the demo profile (Temporal UI, OpenTelemetry collector) | Fewer containers | H§13 observability (collector optional in dev per H§2) | The Operations view and traces lose a data source. Audit events and the persisted event projection remain. State the limitation | SPK-08 |
| E. Raise the Docker VM allocation or use another host | More memory available | None | Host free memory limits the benefit | SPK-08 |

Options that are NOT allowed as a response to low memory: disabling Presidio (fail closed per H§9), disabling RLS, mocking the model provider, a second orchestration framework, running the example service inside a production image, or removing the Pi gateway isolation.

## 10. Open issues for review

1. No package version is pinned. Registry checks were not run in this task. All versions are "pin in SPK-nn". Package names marked "to be confirmed" (`@xyflow/react`, MCP Python SDK name, OpenTelemetry instrumentation package names, `@earendil-works/pi-ai`) MUST be confirmed on their registries.
2. H§2 ADR-03 calls the component a "Pi model gateway" while H§2 physical topology and H§3 layout call it an "internal Node reasoning worker" and `reasoning-worker/`. This TRD uses "Pi reasoning worker (gateway)". The handoff should state one name.
3. H§15 asks for "supported production configuration" of Temporal and Postgres. A single auto-setup container (option B) conflicts with that wording. It is therefore an ADR choice limited to non-production profiles.
4. H§2 physical topology says "FastAPI replicas serving static assets". ADR-01 describes a static frontend. No document says whether the reverse proxy or FastAPI serves the static build. This TRD assumes FastAPI serves it behind the proxy (H§2) and SPK-06 tests that arrangement. Replicas on one host add no HA (NFR-14).
5. No ADR names the reverse proxy, the OIDC library, the demo identity provider, or the egress control mechanism for the Pi gateway (H§9 "may reach only its configured model endpoint"). Each needs an ADR. Plain Compose networks cannot restrict an individual container to one external host without an additional mechanism.
6. H§1 says MCP is a P0 interface "if the spike succeeds", H§8 lists MCP P0 behaviour with an actual integration test, and H§0 forbids silently reducing MUSTs. This TRD treats a failed SPK-05 MCP part as "report incomplete, disable the connector, owner decision".
7. H§16 targets a hosted deployment on 4 Dec while the host check shows about 1.1 GB free RAM and a stopped Docker daemon. SPK-08 should be the first spike executed, but its full-stack measurement depends on code that does not exist yet. A partial measurement of spike-level services is planned first.
8. H§14 requires that deterministic CI does not need a paid API, while T04 and T08 require an actual provider. The provider is a release gate. With no key available, SPK-01, SPK-07 and the live parts of SPK-04 are BLOCKED.
9. The H§3 repository layout has `deploy/{compose,profiles,runbooks}` and `docs/`, but no `spikes/` or `docs/evidence/` directory. This document adds both because the task requires them.
10. The H§1 text says Pi Agent Core "has a tool loop". SPK-01 must confirm which package exposes only the lower-level model interface. If `@earendil-works/pi-ai` pulls the agent package as a dependency, record it.

## 11. Cross-references

- [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md): H§2 (ADRs), H§9 (privacy, identity), H§14 (tests), H§15 (deployment), H§16 (phase 0), H§19 (references).
- [README.md](README.md): SPK-01..SPK-08 one-line definitions, INV-01..INV-20, conventions.
- [SRD.md](SRD.md): NFR-02, NFR-14, NFR-46, OBS-06, OBS-14, RET-11.
- [HLD.md](HLD.md): components, trust boundaries, import-linter contracts.
- [DEPLOYMENT.md](DEPLOYMENT.md): profiles, CI plan, hosting options, DEP-RB runbooks.
- [ADR.md](ADR.md): ADR-01..ADR-12, and new ADRs proposed in this document.
- [TEST_STRATEGY.md](TEST_STRATEGY.md): T01..T28, performance test plan.
- [SECURITY.md](SECURITY.md): identity, egress, privacy.
- [DATA_MODEL.md](DATA_MODEL.md): roles, RLS, artifacts.
- [API_CONTRACTS.md](API_CONTRACTS.md): SSE and OpenAPI generation.
- [AGENT_HARNESS.md](AGENT_HARNESS.md): proposal contract used by SPK-01.
- [CONTEXT_ENGINE.md](CONTEXT_ENGINE.md): context pipeline used by SPK-04.
