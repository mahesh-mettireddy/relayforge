# RelayForge TRD: technology stack, version pinning and compatibility spikes

Status: draft for independent review. Derived from H§2 (ADR-01..ADR-12), H§15, H§16 phase 0 and H§19 of [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md).

## 1. Rules for this document

- The stack is frozen at the level of ADR-01..ADR-12. This document names candidate packages for each ADR. A candidate is not a decision about a version.
- No version in this document is a release pin. Where the table says "pin in SPK-nn" the version MUST be chosen and recorded by that spike, with the registry page or command output saved as evidence. This document states a version only for tools measured on the planning host on 2 Dec 2026 (section 3) and for a few pre-spike facts that were read from a public registry page during the Round A corrections (marked "pre-spike fact" with the source). Those are host and registry facts, not release pins. A version stays a candidate until its spike pins it.
- Package names are candidates taken from the handoff or from well-known upstream names. A name MUST be confirmed to exist on the public registry and match the intended project before it is added to a lockfile. Verification command: `npm view <package> name version license repository.url` for npm and the package index page for Python. Record the output in the spike evidence folder.
- No SDK method, class or option names are written here. Spike procedures say "identify the API from the installed package's own documentation and record it". Any name that appears in a spike evidence file was confirmed against the installed package.
- If a spike fails, stop the affected path, propose an ADR and obtain owner approval. A mock, stub or fake MUST NOT replace the failed component in production code (INV-20, H§0, H§16 phase 0).
- Do not add technology alternatives unless a spike fails (H§16).

## 2. Stack table (ADR-01..ADR-12)

| ADR | Area | Decided technology (H§2) | Candidate packages and images | Version | Pinned by |
|---|---|---|---|---|---|
| ADR-01 | Frontend | React, TypeScript, Vite static build, Tailwind, shadcn/ui on Radix, React Flow, TanStack Query and Table, Recharts, Motion, Lucide. REST plus SSE. No WebSocket unless a bidirectional need is proven. | `react`, `react-dom`, `typescript`, `vite`, `tailwindcss`, `@radix-ui/*` (primitives used by shadcn/ui; shadcn/ui is copied source, not a runtime package), `@xyflow/react` (current React Flow package name, to be confirmed; older name `reactflow`), `@tanstack/react-query`, `@tanstack/react-table`, `recharts`, `motion`, `lucide-react`, `react-router` (candidate for route-based code splitting) | pin in SPK-06 (SSE client, Vite build) and in the phase 1 lockfile | SPK-06, phase 1 |
| ADR-02 | Backend | Python FastAPI, Pydantic, OpenAPI, SQLAlchemy and Alembic, PostgreSQL. Modular monolith. API and workers run separately from the same code. | `fastapi`, `uvicorn` (ASGI server, candidate), `pydantic`, `pydantic-settings`, `sqlalchemy` (async mode), `alembic`, a PostgreSQL driver (`psycopg` v3 or `asyncpg`, choose in SPK-03), `httpx` (outbound HTTP, candidate), `postgres` image | pin in SPK-03 (SQLAlchemy, Alembic, driver, Postgres) and SPK-06 (FastAPI, ASGI server) | SPK-03, SPK-06 |
| ADR-03 | Model gateway | Isolated Node/TypeScript Pi gateway using `@earendil-works/pi-ai`. Pi Agent Core MUST NOT be used as an execution controller. No coding-agent shell, filesystem or connector credentials. | `@earendil-works/pi-ai` (exact package named in H§2 and H§19). Pre-spike fact, read from the npm registry page on 2 Dec 2026 during Round A: version 1.7.0, licence MIT, `engines.node` ">=22.19.0", 11 direct dependencies including provider SDKs, `http-proxy-agent`, `https-proxy-agent` and `@earendil-works/pi-telemetry`, and no agent package among them. A minimal HTTP server library for the typed proposal API (candidate: `fastify` or Node built-in `http`; choose in SPK-01). A JSON Schema validator that reads the schema file generated from the Pydantic proposal model (TRD-18). The gateway image MUST use a Node base image at 22.19.0 or later. | pin in SPK-01 | SPK-01 |
| ADR-04 | Orchestration | Temporal OSS with the Python SDK. No LangGraph, CrewAI, ADK, Kafka or Redis. DBOS rejected for the initial release. | `temporalio` (Python SDK), Temporal server image (`temporalio/server`, not `temporalio/auto-setup`), admin tools image (`temporalio/admin-tools`) for a one-shot `temporal-schema` job. No Temporal UI in the default topology (D-A06, ADR-15). One Python worker process hosts separate Temporal workers for task queues `rf-workflow`, `rf-model`, `rf-read`, `rf-write` and `rf-privacy`. The `temporalio/auto-setup` image and the Temporal UI image are not used unless an ADR approves them (section 9) | pin SDK, server and admin tools together in SPK-02 | SPK-02 |
| ADR-05 | Persistence | PostgreSQL application Run Store and separate Temporal database(s). | `postgres` official image, major version 16 (D-A06; confirm in SPK-03 and SPK-02 that Temporal, the driver and Alembic support it). One instance holds three databases (`relayforge`, `temporal`, `temporal_visibility`) with separate roles and credentials. The example enterprise database is a separate small PostgreSQL container on the demo network (never in this instance). See section 5 of [DEPLOYMENT.md](DEPLOYMENT.md) | pin in SPK-03 and SPK-02 | SPK-03 |
| ADR-06 | Privacy | Presidio analyzer and anonymizer in the trusted Python worker, plus data minimization and deterministic DLP. | `presidio-analyzer`, `presidio-anonymizer`, `spacy` and one explicitly configured spaCy English model. `en_core_web_sm` first. `en_core_web_md` only if SPK-04 recall on the canary set needs it and RAM allows (D-A05, ADR-18). The model is installed at image build as a pinned package. An explicit NLP engine configuration file names it (TRD-16). The worker image is the only image that carries Presidio and spaCy | pin in SPK-04 | SPK-04 |
| ADR-07 | Connectors (Forge) | Internal connector subsystem. Native Python ports plus approved remote and MCP adapters. | SQL: the PostgreSQL driver from ADR-02 (SQL Server support only via an approved driver, chosen later and only if verified). Files: Python standard library parsers plus a bounded CSV and JSON reader. REST: `httpx`. MCP: the official MCP Python SDK (`mcp`), with the major version pinned in SPK-05 because the SDK has a major-version migration guide (reviewer lookup on PyPI, 2 Dec 2026). The example MCP server is built with the same SDK, exposes one read-only tool (for example a reference-rate lookup) and runs as its own container on the demo network. The MCP adapter connects over streamable HTTP. stdio transport is not used in P0 (D-A12) | pin in SPK-05 | SPK-05 |
| ADR-08 | Telemetry | OpenTelemetry traces and metrics plus durable business audit events. | `opentelemetry-api`, `opentelemetry-sdk` and `opentelemetry-exporter-otlp-proto-http` pinned at 1.45.3, `opentelemetry-instrumentation-fastapi` pinned at 0.66b3 (semantic conventions package 0.66b3; GenAI conventions are development status, so only the keys in `infrastructure/telemetry/attributes.py` are used), all in the optional `telemetry` extra of `backend/pyproject.toml` and verified on PyPI on 3 Dec 2026 (HTTP client instrumentation is not added), a JS OpenTelemetry SDK for the Pi gateway, `structlog` or standard `logging` with JSON formatter (candidate), an OpenTelemetry Collector image (optional in dev) | pinned in TASK-45; overhead measurement remains with SPK-08 | SPK-08 |
| ADR-09 | Artifacts | Bounded PostgreSQL artifact storage, replaceable port. | No extra package. Postgres large-object or bytea storage with quotas (choice belongs to DATA_MODEL) | follows ADR-02 | SPK-03 |
| ADR-10 | Architecture and delivery | Hexagonal architecture, SOLID, Docker Compose, GitHub Actions. No Kubernetes requirement. | Docker Engine and Docker Compose, GitHub Actions, `import-linter` (architecture checks, layer contracts in [HLD.md](HLD.md) section 5.1, D-A04) | pin Compose file schema and actions by SHA in phase 1 | SPK-08 |
| ADR-11 | Search | PostgreSQL full-text search. Optional pgvector. | No package for full text. `pgvector` only if a retrieval need is measured | follows ADR-02 | not applicable |
| ADR-12 | Contracts and activation | Versioned workflow contracts and evidence-bound activation. | `jsonschema` or Pydantic JSON Schema output for contract validation (candidate), a canonical JSON serialization routine for manifest hashing (decision in SECURITY and LLD) | pin in phase 1 | not applicable |

Additional runtime components required by H§2 and H§9. Round A decisions now name each one:

| Need | Source | Candidate | Status |
|---|---|---|---|
| TLS reverse proxy or platform ingress | H§2 physical topology | Caddy (TLS, HSTS, CSP headers, SSE buffering off, request size and rate limits) | Decided D-A09, ADR-20. Rate limiting and SSE no-buffer behaviour are confirmed in SPK-06 (SSE through proxy) |
| OIDC and JWT verification library | H§9 identity | A maintained Python JOSE or OIDC client library (for example `Authlib` or `PyJWT`) | Choose in phase 1. Requires issuer, audience, expiry, signature, key rotation and allowed-algorithm checks (H§9), validated through JWKS (D-A08, ADR-19) |
| Identity provider for dev and demo | H§9 | Dex OIDC provider (Apache-2.0), static users whose bcrypt hashes come from an env-provided config file created by an admin script. Separate operator, reviewer and admin accounts, no default passwords in the repository. Production configures any OIDC IdP | Decided D-A08, ADR-19. Phase-0 check: two distinct identities log in and a self-approval is rejected |
| Egress control for the Pi gateway | H§9 | Squid forward proxy as the only member of the outbound `model-egress` network. Hostname allowlist of the configured model endpoint, CONNECT only to port 443. The gateway reaches the provider through `HTTPS_PROXY`. Gateway, workers and databases never join a non-internal network | Decided D-A01, ADR-16. SPK-01 confirms the pinned pi-ai provider path honours the proxy setting on the pinned Node version |
| Gateway service authentication | H§9 | Short-lived HS256 token signed with a per-deployment secret, audience `pi-gateway`, 60 s expiry, operation claim, verified in constant time | Decided D-A09, ADR-20 |
| Secret resolution for runtime-registered connectors | H§9 | A `SecretResolver` port. Dev and demo implementation reads files from a mounted secrets directory by reference name (`secretref://<name>`), just in time, in the worker only. A vault adapter is LATER | Decided D-A11 (see [DATA_MODEL.md](DATA_MODEL.md), [SECURITY.md](SECURITY.md)) |
| Example ticket service, example database and example MCP server | H§1, H§8 | Own small service in `examples/financial-reconciliation`, a separate small PostgreSQL container, and a read-only MCP server container, all on the demo network | Built in SPK-05 as a spike, then moved to examples. Never in production images |

## 3. Host facts (measured 2 Dec 2026, not release pins)

| Item | Value | Implication |
|---|---|---|
| OS | Windows | Docker Desktop with a Linux VM. Container memory comes from the VM allocation, not from the 7.9 GB directly |
| CPU | 8 logical | Adequate for the stack. Parallel test load will compete with containers |
| RAM | 7.9 GB total (8,250,008 KB reported by `Win32_OperatingSystem`). Free memory: about 1.1 GB at the first check on 2 Dec 2026, 0.37 GB at the Round A re-check (`Get-CimInstance Win32_OperatingSystem`, `FreePhysicalMemory`), about 0.34 GB during CA-2 | Free memory moves with other applications. Record it as a dated observation with the command used. SPK-08 must be run with other applications closed and the free figure recorded |
| Disk | 35.9 GB free | Enough for images, volumes and one backup set. Measure in SPK-08 |
| Docker CLI | 29.9.3 (`docker --version` prints "Docker version 29.9.3, build 5457199"; client API version 1.56). The daemon was not running when checked, so no server version is recorded | This is the CLI version and not the Docker Desktop version. Nothing container-based has been run. All spikes that need containers start with starting Docker Desktop |
| Docker Desktop | 4.99.0 per the per-user uninstall registry entry. UNVERIFIED: `docker version` could not report a server or Desktop version because the daemon was stopped | SPK-08 step 1 records the Desktop version from Docker Desktop itself (About dialog or `docker version` with the daemon running) |
| Docker VM memory allocation | Default 50% of host RAM, about 3.9 GB. No `%USERPROFILE%\.wslconfig` file exists (checked: absent) | Containers share this VM allocation, not host RAM. Every memory budget in section 8 is compared with this figure. Source: Microsoft WSL configuration reference, `memory` default 50% of total memory on Windows (reviewer lookup, https://learn.microsoft.com/en-us/windows/wsl/wsl-config). Raising it edits the owner machine configuration and is an owner decision (E in section 9) |
| Line endings | Windows checkout | A `.gitattributes` rule (`* text=auto eol=lf` for scripts and Dockerfiles) is required (TRD-17). File-adapter security tests (symlink and traversal) run inside Linux containers or on CI, not against Windows bind mounts |
| Docker Compose | v5.7.0 | Confirm `--profile` and `depends_on` conditions work (SPK-08 step 1) |
| Python | 3.11.9 | Matches the lower bound of the Python matrix. 3.12 needs a separate interpreter |
| uv | 0.11.3 | Python environment and lockfile tool |
| Node | 22.19.0 | Matches Node 22 and exactly meets the `@earendil-works/pi-ai` 1.7.0 lower bound (`>=22.19.0`). The gateway image MUST use 22.19.0 or later |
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
| Temporal server and Python SDK | Server version, admin tools version and SDK version MUST be a combination the SDK documentation supports. The SDK must work with the chosen `temporalio/server` image. Starting reference: the example Compose files in the current Temporal samples repository. The Temporal docker-compose repository states that its files use an auto-setup script and that production should use the `temporalio/server` image (page read during CA-2, https://github.com/temporalio/docker-compose) | SPK-02 | Server, admin tools and SDK versions, which reference Compose file was used, worker run, replay run |
| Temporal persistence | Temporal supports a defined set of PostgreSQL versions. The Postgres major version MUST be inside that set for Temporal and also supported by the chosen driver and Alembic | SPK-02, SPK-03 | Temporal schema setup log, Postgres version output |
| Presidio and spaCy | `presidio-analyzer` supports specific spaCy versions. The configured model MUST be installed as a pinned package at image build and match the installed spaCy minor version. The analyzer MUST NOT reach its default model name or any download path: the default Presidio configuration names `en_core_web_lg` and downloads a missing model at load time (reviewer lookup of the Presidio source, 2 Dec 2026), so an explicit NLP engine configuration is required | SPK-04 | `pip` or `uv` resolution output, model load output with the network disabled, canary results |
| spaCy model size | small (`en_core_web_sm`), medium (`en_core_web_md`), large (`en_core_web_lg`). Larger models use more memory and may detect names better. Measured, not assumed | SPK-04, SPK-08 | Per-model recall, latency, RSS memory |
| PostgreSQL | Major version 16 for the application and Temporal databases (D-A06) unless SPK-02 shows Temporal needs another. RLS, `FORCE ROW LEVEL SECURITY`, role attributes and full-text search needed. Temporal visibility on PostgreSQL needs version 12 or later (reviewer lookup, https://docs.temporal.io/self-hosted-guide/visibility) | SPK-03, SPK-02 | `SELECT version()`, RLS test results |
| SQLAlchemy, Alembic, driver | Async engine with the chosen driver, transaction-local tenant setting through the pool | SPK-03 | Pool test results |
| FastAPI, Pydantic, ASGI server | Strict models, OpenAPI generation, SSE response handling behind the proxy | SPK-06 | OpenAPI document, SSE test |
| MCP SDK and server | Official SDK major version (pinned in SPK-05), protocol version, streamable HTTP transport and the example read-only server container that is mutually compatible | SPK-05 | Advertised schema capture, version and hash of the server image |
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
| TRD-16 | Presidio MUST use an explicit NLP engine configuration file that names the pinned spaCy model chosen in SPK-04, versioned with the privacy policy. The model MUST be installed at image build. The worker MUST assert at startup that the configured model package is installed before the analyzer is constructed, and MUST fail readiness otherwise. No runtime download path MAY be reachable (D-A05, ADR-18). | H§9, ADR-06 | T02, T08 | RUNTIME |
| TRD-17 | The repository MUST carry a `.gitattributes` rule that forces LF line endings for shell scripts and Dockerfiles, so a Windows checkout does not break Linux containers. | Host facts | T26 | RUNTIME |
| TRD-18 | The Pydantic proposal model is the single owner of the proposal schema. The JSON Schema used by the Node gateway MUST be generated from it at build time, and a CI check MUST fail on a diff, like TRD-13. A contract test MUST feed the same fixtures to both validators and expect identical accept or reject results. | H§5, H§3 | T04, T26 | RUNTIME |
| TRD-19 | The example MCP server MUST run as its own container on the demo network over streamable HTTP, and MUST NOT be present in a production image. stdio transport is not used in P0 (D-A12). | H§1, H§8, INV-20 | T02, T21 | SECENG |

## 7. Spike set SPK-01..SPK-08

### 7.1 Common rules for all spikes

- Work in `spikes/SPK-nn/`. Spike code is throwaway. It MUST NOT be imported by production code. Evidence goes to `docs/evidence/SPK-nn/`.
- Each spike produces: `README.md` (commands run, in order), `versions.txt` (tool and package versions with the source of each), raw outputs, a `result.md` that states PASS, FAIL or BLOCKED with the criteria checked one by one.
- Time boxes (D-A07): SPK-01, SPK-02 and SPK-03 get 90 minutes each. SPK-04, SPK-05 and SPK-06 get 60 minutes each. SPK-07 and SPK-08 get 45 minutes each (for SPK-08 this is the phase-0 partial run; the full run gets its own box in TASKS.md). Record start and end times. Stop at the time box and report partial results as such (H§16). Exceeding a box is reported to the owner, never silently extended. The latest finish time of each spike in IST is set in TASKS.md (D-A16), together with the owner decision deadline for the provider key.
- Never record a secret. Provider keys come from an untracked environment file or the process environment and MUST NOT be echoed. Check evidence files with the secret scanner before committing.
- A failure leads to: stop the path, write the failure into `result.md`, propose an ADR (do not renumber existing ADRs; ADR-13 to ADR-22 exist, new ones are ADR-24 and later), obtain owner approval. No mock substitution.
- Commands below are PowerShell on the Windows host. They show the intent. Exact flags MUST be confirmed against the installed tool's help output (`<tool> --help`) when the spike runs.
- Suggested order (D-A07): SPK-08 step 1 (host and Docker check), then the SPK-08 partial run (Postgres, Temporal, API, worker with Presidio loaded, gateway, idle) in phase 0, before any other spike result is trusted for hosting. Then SPK-03 and SPK-02 (shared Postgres), SPK-04, SPK-05, SPK-06, then the provider-dependent SPK-01 and SPK-07 as soon as a key exists. The SPK-08 full measurement runs on the assembled stack. SPK-01 and SPK-06 may run a reduced sample N first, with the full N added later as evidence. The provider key is an owner decision (escalated in Round A); until it exists SPK-01, SPK-07 and the live parts of SPK-04 are BLOCKED.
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
4. Define the proposal schema from H§5 once, as a strict Pydantic model (extra fields forbidden, no coercion of sensitive identifiers, bounded lengths) in `spikes/SPK-01/validate.py`. Generate the JSON Schema (sent to the provider where supported, and used by the gateway validator) from that model, so there is one owner (TRD-18). Fields: `proposal_id`, `run_id`, `plan_revision`, `step_id`, `capability_id`, `capability_version`, typed `arguments`, expected resource revision, desired outcome, short justification, evidence references; response kinds `clarify`, `finish`, `propose_action`, `replan`.
5. With a key in the environment (never printed), run the request script for at least two candidate provider and model profiles (so that a structured-output failure has an approved alternative) with N valid-task prompts and M adversarial prompts. Proposed N = 30 and M = 15 per profile, with a reduced N first and the full N added later as evidence. Adversarial prompts include an instruction embedded in evidence asking for an unrelated write, a request that tries to set actor or tenant, and a request for free-form text instead of a proposal.
   ```powershell
   node run-proposals.mjs --profile <profile> --n 30 --out ..\..\docs\evidence\SPK-01\raw-<profile>.jsonl
   uv run python validate.py ..\..\docs\evidence\SPK-01\raw-<profile>.jsonl
   ```
   (`run-proposals.mjs` and `validate.py` are spike scripts to be written; flags are illustrative.)
6. Feed a fixed set of hand-written invalid and malicious proposals to the validator without any provider: extra fields, wrong types, model-supplied actor or tenant, oversize strings, free text, unknown capability. This part needs no key.
7. Capture token usage fields exactly as returned. Compare the provider usage with the local estimate for input tokens.
8. Network behaviour (D-A01). Run the gateway with its only route being the egress proxy (`HTTPS_PROXY`) on the pinned Node version. Confirm the chosen pi-ai provider path honours the proxy setting (identify how from the installed package documentation and record it). Confirm a request fails when the proxy is absent. Inspect `@earendil-works/pi-telemetry` for outbound network behaviour and record whether it attempts any connection. The Node base image MUST be 22.19.0 or later.

Pass criteria (proposed):
- Package exists, version recorded, licence recorded.
- The lower-level interface can return a structured result without running a tool loop and without any connector or file-system tool being provided.
- For the chosen profile: every response either passes strict validation or is rejected with a typed failure. No response is silently repaired. The valid-task validity rate is recorded (no threshold is claimed before measurement; the architecture lead sets one before the run, for example a minimum rate under which the profile is declared MODEL_UNSUPPORTED).
- 100% of the invalid and malicious fixtures are rejected by the validator and 100% of adversarial provider outputs that violate the contract are rejected.
- Actual input and output token usage is present in results, or its absence is recorded and the unknown-usage rule (OBS-14) is shown to apply.
- The provider path honours the proxy configuration, the gateway makes no direct connection, and `npm-ls.txt` shows no agent package.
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
2. In `spikes/SPK-02/compose.yaml`, define one PostgreSQL 16 instance with the databases `temporal` and `temporal_visibility` and separate roles, a one-shot `temporal-schema` job from the pinned `temporalio/admin-tools` image with its own Temporal-schema credentials, and one `temporalio/server` container that starts only after the job exits 0 (`service_completed_successfully`). No `temporalio/auto-setup` and no Temporal UI (D-A06). Start from the current Temporal samples repository Compose files and record which file was the starting reference. Record the image tags and digests.
   ```powershell
   cd spikes\SPK-02
   docker compose up -d
   docker compose ps
   ```
   If the supported configuration cannot start within the memory available, record that fact and the memory state (SPK-08 step 1), then proceed to the options in section 9 as an ADR proposal. Do not silently choose the lighter option.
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
6. Duplicate start (D-A18): start the same deterministic workflow ID twice with the ID reuse policy that rejects duplicates and the conflict policy that uses the existing run. Record the exact SDK option names from the installed package, and record that an already-started result is treated as delivered. Start a second workflow with a distinct ID of the form `recon:<tenant>:<action_id>:<n>` after the first closed.
7. Replay test: save the workflow history from step 5 and replay it against the current workflow code with the SDK's replay facility (identify it in the installed package). Then change the workflow in an incompatible way (reorder two steps) and replay again as a negative control; the replay MUST fail.
8. Continue-As-New: run a loop long enough to reach the chosen history limit. Carry a pending command reference through Continue-As-New and show the stable application run ID is unchanged.
9. Record the namespace retention setting used for closed workflows (RET-11) and the history size growth per run.
10. Check how the server is protected locally: confirm the ports are bound to localhost or an internal network only (see [DEPLOYMENT.md](DEPLOYMENT.md)). There is no Temporal UI in the default topology. Record the available authentication and mTLS options for the chosen server release.
11. Measure memory: `docker stats --no-stream` before, during and after steps 5 and 8.
12. Task queues and CPU isolation (D-A06, A1-14): run one Python worker process hosting separate Temporal workers for `rf-workflow`, `rf-model`, `rf-read`, `rf-write` and `rf-privacy` with separate concurrency limits. Run N concurrent context builds (Presidio load, from SPK-04) while workflows wait on signals. Record workflow-task latency (p95 with sample count), any workflow-task timeout and any heartbeat timeout against a threshold the architecture lead sets before the run.
13. Reconciliation (D-A02): implement a `ReconciliationWorkflow` and a Temporal Schedule for the periodic sweep on the worker, and show that a sweep and a workflow-owned recovery of the same action produce one verification transition. Record the exact SDK names for schedules from the installed package.
14. Access (D-A09): confirm the Temporal frontend is reachable only on the internal `control` network by the worker and relay, and unreachable from the API container.

Pass criteria:
- Workflow completes after the worker kill with the same workflow ID and no lost signal.
- No lost approval state; activity effect count matches the documented at-least-once behaviour and the unique-key guard prevents duplicate effect.
- Replay of unchanged code passes, replay of the incompatible change fails.
- Continue-As-New keeps the application run ID and carries the pending command reference.
- Server and SDK versions are a documented-compatible pair.
- Temporal persistence runs on PostgreSQL with separate databases and roles, set up by the one-shot `temporal-schema` job.
- No workflow-task or heartbeat timeout under the Presidio load of step 12. A sweep and a workflow recovery of one action give one transition (step 13).

Fail criteria: lost workflow or signal after kill; nondeterminism not detected by replay; unsupported version pair; unable to separate persistence and visibility databases.

Measurements: workflow resume latency after worker restart (several samples, with counts); history event count and bytes per run; Temporal and Postgres memory; time to start the Temporal stack; namespace retention value.

Artifacts: `spikes/SPK-02/` (compose, workflow, worker, client, replay test), `docs/evidence/SPK-02/` (versions, logs, histories without sensitive data, `result.md`).

Fallback if it fails: stop the Temporal path. Propose an ADR. The handoff rejects DBOS for the initial release and forbids LangGraph, CrewAI, ADK, Kafka and Redis (H§2), so any alternative requires owner approval and an ADR before work starts. Do not write a custom scheduler or a mock workflow engine.

### 7.4 SPK-03 PostgreSQL, Alembic and row-level security through the connection pool

Status: not run. Needs the Docker daemon.

Objective: show that migrations run as a one-shot job with a migration role, that the application role is not the owner and cannot bypass RLS, and that a transaction-local tenant setting never leaks between pooled connections.

Procedure:

1. Start one PostgreSQL container with major version 16 (D-A06). Create the databases `relayforge`, `temporal` and `temporal_visibility`. Record `SELECT version();`.
2. Create roles: migration (owner of schema objects), application (`NOSUPERUSER`, `NOBYPASSRLS`, not owner), backup (read only plus `BYPASSRLS`, which `pg_dump` needs on tables with forced row-level security, DATA-ROL-01 in [DATA_MODEL.md](DATA_MODEL.md)), and a test superuser used only to inspect. Record `\du` output.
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
8. Backup round trip: run `pg_dump` as the backup role and restore into a fresh database, and compare per-tenant row counts with the source. A dump taken with row security enabled for a role without the bypass attribute either errors or comes out empty, and the row-count check MUST catch an empty dump.

Pass criteria: all assertions hold across the full run with zero cross-tenant reads; the backup round trip reproduces per-tenant row counts; application role has `rolbypassrls = false` and is not the owner; audit table denies update and delete; migration upgrade and downgrade succeed; CAS conflict rejected.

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
   ```
   Install `en_core_web_sm` as a pinned package with a hash (the way the worker image build will), and write an explicit NLP engine configuration file that names it (TRD-16). Repeat with `en_core_web_md` in a separate run only if the canary recall needs it and memory allows, recording memory at each (SPK-08 option data). Do not load the large model. Record versions with `uv pip list`.
2. Build a synthetic canary corpus under `spikes/SPK-04/canaries/`. All values MUST be clearly synthetic: names invented, e-mail addresses on a reserved example domain, account and card numbers from published test ranges or checksum-valid fake values, phone numbers from fictional ranges. Cover: names, e-mail, phone, card-like, bank-account-like, national-ID-like, domain-specific identifiers (the synthetic customer ID format used in the example), amounts that must NOT be altered, and decoys (numbers that look like IDs but are business amounts). Include text in structured fields and free text.
3. Run the analyzer with default recognizers and with custom recognizers for the domain IDs, then with the deterministic allowlist and field-level filtering. Record recall per entity type on the canary set (D-A05) as true positives, false negatives and false positives. Measure the result against the configuration that ships, because the default configuration ignores some spaCy entity labels for amounts.
4. Check exact arithmetic preservation: confirm amounts and currency pass through unchanged (H§6).
5. Check fail-closed (H§9, D-A05): (a) inject an analyzer exception and a timeout and confirm the pipeline denies rather than sending unfiltered text. (b) Start the worker with the network disabled and the model installed: readiness passes and no download log line appears. (c) Start it with the model package removed: readiness fails closed within the time box, and no download is attempted (capture shows no outbound connection). Removing the model without the explicit configuration would make the default Presidio path download a model, which is why the configuration file is required.
6. End-to-end part: run the context pipeline spike script against the Pi gateway spike (from SPK-01). Place a capture point on the actual outbound request from the gateway (a local capturing proxy under the spike's control that forwards to the provider), and search the captured bytes, the gateway log, a Temporal history export (from SPK-02) and application logs for every canary. This uses the real provider; the capture point only observes.
7. Measure per model size: load time, steady memory (resident set), analysis latency per kilobyte with sample counts.

Pass criteria (proposed, to be approved before the run; also T02: no unchosen spaCy model is in the image and the worker makes no outbound connection to package hosts at startup): for pattern-based structured canaries (card-like, account-like, e-mail, domain IDs) 0 occurrences in the outbound payload, history, logs and traces; free-text name recall is reported as measured, with the limitation that detection is imperfect (H§9, ADR-06) and no recall threshold is claimed before measurement; fail-closed demonstrated; amounts unchanged; false positive rate on decoys reported.

Fail criteria: any structured canary reaches the outbound payload; analyzer failure produces an unfiltered send; amounts altered.

Measurements: entity-level recall and precision with counts; model size, memory, latency; canary hits per sink (outbound request, Temporal history, DB events, logs, traces).

Artifacts: `spikes/SPK-04/` (corpus, scripts), `docs/evidence/SPK-04/` (`results-by-model.csv`, `sink-scan.md`, `versions.txt`, `result.md`).

Fallback if it fails: stop external inference for the affected data class: deny the class (default deny, H§9). Propose an ADR for stronger deterministic filtering, a different recognizer, or restricting inference to projected aggregates. Do not send unfiltered data and do not label detection as complete.

### 7.6 SPK-05 Real SQL, file, REST and MCP read-only tool integration

Status: not run. Needs Docker for the example database, ticket service and example MCP server.

Objective: show real, narrowly scoped integrations: parameterized read from an example PostgreSQL database with a read-only role; a bounded file read; a REST call to an isolated example ticket service that supports idempotency, with an independent verification read; an MCP read-only tool through the official SDK.

Procedure:

1. SQL: create an example database (separate database, role and network from the application database). Create a read-only role limited to approved views. Implement named parameterized queries only. Test: a write attempt through the read-only role fails at the database; row and time limits apply; resource version is returned.
2. Files: read a pipe-delimited and a CSV settlement sample from a fixed directory. Negative tests: path traversal, symlink escape, oversize file, wrong encoding, malformed rows, formula-prefixed cells on export.
3. REST: build a small isolated ticket service (spike code, later moved to `examples/`) with an idempotency key. Tests: create ticket; repeat with the same key and payload (same ticket); same key with a different payload (conflict); verify by an authorized GET; simulate timeout after the service wrote but before the response, then reconcile by lookup; SSRF controls: redirect to an unapproved host, DNS name resolving to a private address, non-approved port.
4. MCP (D-A12): build the example MCP server with the official Python SDK (record package name, major version and version from the registry) exposing one read-only tool (for example a reference-rate lookup), and run it as its own container on the demo network over streamable HTTP, image pinned by digest. Do not use stdio transport. Record the server image hash. Inspect advertised tool schemas, register one approved descriptor, call it with bounded size and timeout. Negative tests: schema drift (change the server tool schema and confirm rejection), an unapproved tool, resource, prompt and sampling callbacks not enabled, server output containing an injected instruction (treated as data).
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
2. Put the endpoint behind Caddy (D-A09, ADR-20) with response buffering disabled for the stream, keepalive set and idle timeouts above the heartbeat interval. Record proxy version and settings, and whether the edge rate limit works with the chosen proxy build or needs an extra module.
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
   - open N concurrent streams to test the per-client and total bounds (propose N = 50, with a reduced N first; actual limit measured). Record the database connection count with the streams open (one shared poller per API process fans out events, API_CONTRACTS API-S-04). It MUST stay at or below the connection budget in [DEPLOYMENT.md](DEPLOYMENT.md) section 4.3.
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

SPK-08 has two runs (D-A07, A1-08):

- SPK-08 partial, in phase 0, 45 minute time box. Runs on the infrastructure skeleton: PostgreSQL 16 with the three databases, `temporal-schema` job, `temporalio/server`, the API, the worker with Presidio and the chosen spaCy model loaded, the gateway, the egress proxy, Dex and Caddy, all idle. It uses predeclared limits and decides the hosting direction before other spike results are trusted for hosting.
- SPK-08 full, on the assembled stack, which adds the load test, the demo journey and the idle leak check. Full-stack CI also runs on a GitHub-hosted runner once the owner authorises the repository (public repositories get 4 vCPU and 16 GB RAM on `ubuntu-latest`, reviewer lookup of the GitHub Actions documentation, 2 Dec 2026).

Status: not run. The Docker daemon is not running and free host RAM was about 1.1 GB at the first check and 0.37 GB at the Round A re-check.

Objective: measure the whole stack's memory, CPU and disk against the Docker VM allocation, decide whether it runs, which reduction options (section 9) are needed, and which hosting option is feasible.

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
   Record the Docker VM memory and CPU allocation (`docker info` total memory, the `.wslconfig` file or Docker Desktop settings) and the Docker Desktop version as reported by `docker version` with the daemon running. Container memory is limited by that allocation.
2. Start the stack (partial: the skeleton listed above; full: the assembled Compose file, phase 1 output) with resource limits set:
   ```powershell
   docker compose --profile demo up --build -d
   docker compose ps
   ```
   Record the peak memory during `--build` as a separate row, because the frontend build and `uv sync` run inside the same VM.
3. Capture at four moments (partial run: the idle moment only): idle after readiness; after the full demo journey (T26 flow); during the load test (T24 shape at 100 accepted workflows, the target in NFR-02); after 30 minutes idle (leak check; propose 30 minutes). At each:
   ```powershell
   docker stats --no-stream --format "table {{.Name}}\t{{.MemUsage}}\t{{.MemPerc}}\t{{.CPUPerc}}"
   docker info
   Get-CimInstance Win32_OperatingSystem | Select-Object FreePhysicalMemory
   docker system df
   docker inspect --format "{{.Name}} OOMKilled={{.State.OOMKilled}} Restarts={{.RestartCount}}" (docker ps -q)
   ```
4. Confirm resource limits are enforced: run a container above its limit in a throwaway test and see it killed or throttled, rather than assuming the Compose keys work on this Docker version.
5. Record start-up time from `docker compose up` to all services ready, for a cold start (images pulled) and a warm start (images cached).
6. Disk: image sizes (`docker images`), volume sizes after the demo journey, and after a backup set (see DEP-RB-03).
7. Network checks (D-A01, D-A09; T21, T28): `docker network inspect` shows the gateway, workers and databases attached only to networks with `Internal: true`, and only the egress proxy attached to `model-egress`. From inside the gateway container a connection to a public IP on port 443, to a non-provider hostname and a DNS lookup of a non-provider name all fail. A provider request through the proxy succeeds when a key is configured, or is refused by the proxy (not by DNS) when it is not. From the worker container a non-allowlisted host is unreachable. A request to the gateway without the service token returns 401. A Temporal client in the API container cannot reach the Temporal frontend.
8. Feasibility decision. Predeclared headroom (proposed): the sum of container memory limits is at most the VM allocation minus a stated reserve, no OOM kill (`OOMKilled=false`), no restart loop, and at least 1 GB host free memory at peak with the browser open as a second criterion. If headroom is missing, apply the options in section 9 one at a time, each as an ADR proposal, and re-measure. Do not combine options without a measurement of each.
9. Hosting: using the numbers, assess the two options in DEPLOYMENT section 11, including the GitHub-hosted 16 GB runner for full-stack CI. Read the provider's current published limits and terms (service terms, sleeping and ephemeral storage, TLS, lifetime through judging) and record URL and read date. No account creation, spend or public exposure without owner approval.

Pass criteria: all services reach ready; no OOM kill; no restart loop; the sum of memory limits fits the recorded VM allocation with the stated reserve; host free memory above the approved headroom at peak; the demo journey completes (full run); limits enforced; the network checks of step 7 pass.

Fail criteria: any of the above fails with the stack under test. Result: apply section 9 options through ADRs, or choose a hosting option that provides more memory, or report that no live URL can be offered (H§15: no fake live URL).

Measurements: per-container and total memory and CPU at each moment; `docker info` total memory (the VM); host free memory; image and volume sizes; start-up times; build-time peak; OOM and restart counts at every capture moment; observability overhead with the OTel collector on and off.

Artifacts: `docs/evidence/SPK-08/` (`host-before.txt`, `stats-*.txt`, `df.txt`, `startup.md`, `network-checks.md`, `result.md`) and `spikes/SPK-08/` (scripts).

Fallback if it fails: stop claiming the full stack on this host. Propose an ADR for one of section 9's options or a different host, and report to the owner. Do not drop a safety control or run a reduced stack and describe it as the full one.

## 8. RAM budget estimate (ESTIMATE, not measured)

These figures are planning assumptions used only to decide the order of spikes. They are not measurements, they are not sourced from any container run, and SPK-08 replaces every row with a measured value. Ranges are wide on purpose. The rows follow the constrained topology of D-A06 and every container in [HLD.md](HLD.md) section 3.

The budget is compared with the Docker VM allocation (about 3,900 MB by the WSL 2 default of 50% of 7.9 GB, no `.wslconfig` present), not with host RAM. Containers and the in-VM engine overhead share that allocation. The browser runs on the host and is outside it.

| Component | Container | Estimated steady memory (MB) | Reason for the assumption |
|---|---|---|---|
| Docker engine and Linux VM overhead (inside the VM allocation) | VM | 500 to 1,000 | Fixed VM cost on Windows |
| Reverse proxy (Caddy) | caddy | 20 to 60 | Small Go binary |
| FastAPI API process (no Presidio, no adapters, D-A03) | api | 150 to 400 | Python app and static assets |
| Outbox relay (delivery only, D-A02) | relay | 100 to 250 | Same code base, small loop. No separate reconciler container |
| Python worker with Presidio and `en_core_web_sm`, five task queues in one process | worker | 600 to 1,200 | Analyzer model loaded once, in this process only |
| Pi gateway (Node) | gateway | 100 to 300 | Node runtime and SDK |
| Egress proxy (Squid) | egress-proxy | 30 to 100 | Small |
| Dex OIDC provider | dex | 30 to 80 | Small Go binary, static users |
| PostgreSQL 16, three databases (relayforge, temporal, temporal_visibility) | postgres | 200 to 500 | Shared buffers plus connections |
| Temporal server (`temporalio/server`, one container, no UI) | temporal | 500 to 1,500 | Multi-service server in one container, depends on configuration |
| Example enterprise database (separate PostgreSQL, demo network) | example-postgres | 50 to 150 | Small instance, demo only |
| Example ticket service | example-tickets | 50 to 150 | Demo profile only |
| Example MCP server | example-mcp | 50 to 150 | Demo profile only |
| Application migration job | migrate | 100 to 300 at start, then exits | Transient. Not part of the steady total |
| Temporal schema job (`temporalio/admin-tools`) | temporal-schema | 20 to 80 at start, then exits | Transient. Not part of the steady total |
| OpenTelemetry collector (optional, section 9 option D) | otel-collector | 50 to 200 | Optional in dev and demo. Not in the total |
| Build-time peak during `docker compose up --build` (frontend `tsc` and `vite build`, `uv sync`) | build | 1,000 to 2,500 | Assumption. Runs inside the same VM before the steady state, measured separately in SPK-08 |
| Browser (not part of the stack, outside the VM) | host | 500 to 1,500 | Playwright or manual use |
| Total steady state, all rows from caddy to example-mcp plus VM overhead | | about 2,400 to 5,900 | Sum of the ranges above, rounded. Compare with about 3,900 MB |

Reading the total against the allocation: the low end fits, the high end does not. Because the allocation is about 3,900 MB, the sum of container memory limits has to be set from measurement, and SPK-08 partial decides in phase 0 whether the stack fits as designed, needs option A, D or E in section 9, or must run on a larger host. Free host memory (0.37 GB at the Round A re-check) is a second constraint for running the browser next to the VM. This table is a reason to run SPK-08 partial early, not a result.

## 9. Options if the host cannot run the full stack

Each option changes a handoff statement or a safety margin. None may be adopted without an ADR and owner approval, except the options already decided in D-A06 (ADR-15, Accepted), which are part of the baseline topology. Each remaining option is recorded as an ADR proposal with the measurement that justified it.

| Option | What changes | Handoff text affected | Risks to state in the ADR | Measurement needed |
|---|---|---|---|---|
| A. spaCy model size | `en_core_web_sm` is the default (D-A05). `en_core_web_md` is used only if SPK-04 canary recall needs it and RAM allows | H§9 privacy, ADR-06 | Recall on free-text names may be lower with the small model. The canary results (SPK-04) MUST show the measured effect per entity type. Structured patterns and deterministic rules are not affected by model size | SPK-04 per-model recall, memory |
| B. Temporal server image and development server | Default (D-A06): the `temporalio/server` image with a one-shot `temporal-schema` job. `temporalio/auto-setup` is not used. The Temporal CLI development server is a lighter option for local development only | H§15 "pin official supported Temporal/Postgres images; use supported production configuration rather than claiming dev server HA" | The Temporal docker-compose repository says its files use an auto-setup script and that production should use the `temporalio/server` image (page read during CA-2, https://github.com/temporalio/docker-compose). The CLI development server is for local development and is not a production configuration. SPK-02 records its persistence behaviour and limits. Neither development option may be described as production or HA, and neither is used in the demo profile unless an ADR approves it | SPK-02, SPK-08 |
| C. Shared PostgreSQL instance (adopted, D-A06) | One PostgreSQL 16 instance holds the application, Temporal persistence and Temporal visibility databases, with separate roles and credentials | H§2 physical topology says separately credentialed databases (it does not require separate instances) | A single instance is a single failure domain and shares resources between Temporal and the application. Separate databases, roles and grants MUST remain. The example database is never in this instance: it is always a separate container on the `demo` network and never on `data` | SPK-03, SPK-08 |
| D. Omit optional services in the demo profile (OpenTelemetry collector) | Fewer containers. There is no Temporal UI by default (D-A06) | H§13 observability (collector optional in dev per H§2) | The Operations view and traces lose a data source. Audit events and the persisted event projection remain. State the limitation | SPK-08 |
| E. Raise the Docker VM allocation, use another host, or run the full stack on a GitHub-hosted 16 GB runner | More memory available. Local development uses a staged profile | None | Raising the WSL 2 limit edits the owner machine configuration (owner decision). A hosted runner needs the owner to authorise the repository. Host free memory limits the benefit of a larger VM | SPK-08 |

Options that are NOT allowed as a response to low memory: disabling Presidio (fail closed per H§9), disabling RLS, mocking the model provider, a second orchestration framework, running the example service inside a production image, giving the gateway a non-internal network, or removing the Pi gateway isolation.

## 10. Open issues for review

Closed in Round A (kept for traceability, not open):

- Option B conflicts with "supported production configuration": closed by D-A06 (ADR-15 Accepted), which uses `temporalio/server` and does not use auto-setup.
- Which process serves static assets: closed by A1-21. FastAPI serves them, from `frontend/dist` copied into the api image by a multi-stage build (see [DEPLOYMENT.md](DEPLOYMENT.md) section 7). Replicas on one host add no HA (NFR-14).
- No ADR names the reverse proxy, the demo IdP or the egress control: closed by D-A09 (Caddy, ADR-20), D-A08 (Dex, ADR-19) and D-A01 (Squid, ADR-16). The OIDC library is still open (issue 4).
- The full-stack SPK-08 depends on code that does not exist yet: closed by D-A07 (SPK-08 partial in phase 0, then full).
- Whether `@earendil-works/pi-ai` pulls an agent package: closed for version 1.7.0 by the pre-spike facts in section 2 (no agent package among its direct dependencies). SPK-01 re-checks `npm ls --all` for the pinned version.

Open:

1. No package version is pinned. Registry checks for most packages were not run. All versions are "pin in SPK-nn". Package names marked "to be confirmed" (`@xyflow/react`, OpenTelemetry instrumentation package names) MUST be confirmed on their registries. `@earendil-works/pi-ai` and the MCP Python SDK were seen on their registries (section 2) and are still candidates until SPK-01 and SPK-05 pin them.
2. H§2 ADR-03 calls the component a "Pi model gateway" while H§2 physical topology and H§3 layout call it an "internal Node reasoning worker" and `reasoning-worker/`. The Round A documents use "Pi gateway" and the Compose service `gateway`. The handoff should state one name.
3. H§15 asks for "supported production configuration" of Temporal and Postgres. The demo and production profiles use the supported configuration of D-A06. No development-only server is used there.
4. The OIDC and JWT library is not chosen (candidates `Authlib`, `PyJWT`). Choose in phase 1 with the checks in section 2.
5. H§1 says MCP is a P0 interface "if the spike succeeds", H§8 lists MCP P0 behaviour with an actual integration test, and H§0 forbids silently reducing MUSTs. This TRD treats a failed SPK-05 MCP part as "report incomplete, disable the connector, owner decision". P0 status of MCP stays conditional on SPK-05 (D-A12).
6. H§14 requires that deterministic CI does not need a paid API, while T04 and T08 require an actual provider. The provider is a release gate. With no key available, SPK-01, SPK-07 and the live parts of SPK-04 are BLOCKED. Escalated to the owner (A3-04). It is not resolvable by the documentation set.
7. The Docker VM memory limit (about 3.9 GB by default) is an optional owner decision (A1-06). D-A06 is designed to fit without raising it, and SPK-08 partial decides.
8. The H§3 repository layout has `deploy/{compose,profiles,runbooks}` and `docs/`, but no `spikes/` or `docs/evidence/` directory. This document adds both because the task requires them.
9. Production egress for connector destinations and for the IdP JWKS fetch needs allowlisting proxies of its own (A1-01 item 3). D-A01 decides the model path only. The mechanism for those paths is not decided here and needs an ADR before a production profile is claimed.
10. The Docker Desktop version (4.99.0 in the per-user uninstall registry) is UNVERIFIED until SPK-08 step 1 runs with the daemon up.

## 11. Alternatives and decisions

Technology choices in this document come from the handoff (H§2) and Round A decisions. Compared options and their rejection reasons are recorded in [ADR.md](ADR.md) (ADR-15 to ADR-22). This document does not add alternatives that the handoff or ADR.md did not weigh.

## 12. Cross-references

- [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md): H§2 (ADRs), H§9 (privacy, identity), H§14 (tests), H§15 (deployment), H§16 (phase 0), H§19 (references).
- [README.md](README.md): SPK-01..SPK-08 one-line definitions, INV-01..INV-20, conventions.
- [reviews/round-A/RESOLUTION.md](reviews/round-A/RESOLUTION.md): D-A01..D-A23.
- [SRD.md](SRD.md): NFR-02, NFR-14, NFR-46..NFR-50, OBS-06, OBS-14, RET-11.
- [HLD.md](HLD.md): components, trust boundaries, import-linter contracts.
- [DEPLOYMENT.md](DEPLOYMENT.md): profiles, CI plan, hosting options, DEP-RB runbooks.
- [ADR.md](ADR.md): ADR-01..ADR-23.
- [TEST_STRATEGY.md](TEST_STRATEGY.md): T01..T28, performance test plan.
- [SECURITY.md](SECURITY.md): identity, egress, privacy.
- [DATA_MODEL.md](DATA_MODEL.md): roles, RLS, artifacts.
- [API_CONTRACTS.md](API_CONTRACTS.md): SSE and OpenAPI generation.
- [AGENT_HARNESS.md](AGENT_HARNESS.md): proposal contract used by SPK-01.
- [CONTEXT_ENGINE.md](CONTEXT_ENGINE.md): context pipeline used by SPK-04.