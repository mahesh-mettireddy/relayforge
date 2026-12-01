# RelayForge DEPLOYMENT: Compose profiles, CI/CD, hosting and runbooks

Status: draft for independent review. Derived from H§15 (profiles and operations), H§13 (backups), H§2 (physical topology), H§3 (build contexts) and H§14 (CI gates) of [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md). No configuration in this document has been run. The Docker daemon on the planning host was not running on 2 Dec 2026.

Principles:

- Docker Compose gives reproducibility, not high availability (ADR-10). No HA, failover or RTO/RPO claim comes from this document (NFR-14 to NFR-17 in [SRD.md](SRD.md)).
- No secret is written in any file in the repository, including `.kiro`, `.env.example` (placeholders only), logs and screenshots.
- No paid provisioning, public exposure or account action happens without owner approval (H§15, H§16).
- File names below (`deploy/compose/...`) follow the H§3 layout. They are proposals. Nothing in `deploy/` exists yet.

## 1. Profiles

Profiles are `dev`, `test`, `demo` and `production` (H§15). They can be implemented as Compose `profiles`, as separate Compose files under `deploy/profiles/`, or both. The choice is an open issue. The documented command for the demo is `docker compose --profile demo up --build` or an equivalent verified command (H§15).

| Aspect | dev | test | demo | production |
|---|---|---|---|---|
| Purpose | Local development | Ephemeral integration, e2e and CI smoke | Public isolated demonstration | Customer deployment |
| Secrets | Local untracked env file, local-only values | Generated per run, discarded | Secret files on the host outside the repository, demo-only values | Platform secret store or secret files, customer configured |
| Databases | Persistent volume, dev names | Ephemeral, created and destroyed per run | Persistent volume, demo names, reset procedure | Persistent volumes, backups, customer sizing |
| Identity | Local demo accounts created from env or admin setup | Test accounts created by the test harness | Separate operator and reviewer demo accounts created externally. No default privileged identity | Configured OIDC IdP required |
| Ingress | `127.0.0.1` only | Internal only (CI network) | Public ingress through the proxy with TLS, only after owner approval | TLS proxy or platform ingress |
| Example services and data | Optional | Yes (fixtures and examples) | Yes, isolated demo network, synthetic data only | Never. No examples in images |
| Seed data | Dev seed allowed in dev tooling, never in production images | Test fixtures | Documented demo reset creates scoped demo resources | No seed, no default credentials |
| Capabilities | Developer-chosen | Test-chosen | Restricted. Prevalidated resources only, no arbitrary external writes, no policy or destination changes by a public user (H§12) | Customer-configured connectors |
| Quotas | Loose | Test-defined | Tight per-tenant and per-user quotas | Customer-defined |
| Telemetry collector | Optional | Optional | Optional (TRD option D) | Required by operations policy (customer) |
| Temporal | Supported configuration, or auto-setup if an ADR allows it (TRD option B) | Same as dev | Same as dev | Supported production configuration only |
| HA | None | None | None | Not provided by Compose. Future topology only |

Production images and production Compose files MUST NOT contain: the example services, example database, fixtures, eval datasets, test code, fake adapters, demo seed or default credentials (INV-20, T02).

### 1.1 Services

| Service | Image source | dev | test | demo | production | Notes |
|---|---|---|---|---|---|---|
| proxy | Official reverse-proxy image (candidate; ADR needed) | optional | no | yes | yes | Only public listener |
| api | Backend image, API entry point | yes | yes | yes | yes | Serves static frontend assets (H§2) |
| relay | Backend image, relay entry point | yes | yes | yes | yes | Proposed separate container |
| reconciler | Backend image, reconciler entry point | yes | yes | yes | yes | May share the relay container (HLD open issue) |
| worker | Backend image, worker entry point | yes | yes | yes | yes | Python Temporal worker |
| reasoning-worker | Node image from `reasoning-worker/` | yes | yes | yes | yes | Pi gateway, isolated |
| migrate | Backend image, migration entry point | yes | yes | yes | yes | One-shot job (section 6) |
| postgres | Official `postgres` image, pinned | yes | yes | yes | yes | Application, Temporal persistence and visibility databases (shared or separate, TRD option C) |
| temporal | Official pinned Temporal server image | yes | yes | yes | yes | Supported configuration |
| temporal-ui | Official pinned UI image | optional | no | optional | optional, internal only | Never published publicly |
| otel-collector | Official collector image (candidate) | optional | optional | optional | yes | Optional per H§2 for dev |
| egress-proxy | Allowlisting forward proxy (proposed; ADR needed) | optional | optional | yes | yes | Limits `reasoning-worker` to the model endpoint |
| example-tickets | Built from `examples/` | optional | yes | yes | NO | Never in production |
| example-db | Official `postgres` image | optional | yes | yes | NO | Separate database, role and network |
| idp | Self-hosted OIDC provider (open issue) | optional | optional | optional | external | Production uses the customer IdP |

## 2. Networks

| Network | Type | Members | Reachable from the public internet |
|---|---|---|---|
| `edge` | Published side. Only the proxy publishes ports | proxy, api | Only proxy ports 80 and 443 (443 only where TLS is configured; port 80 only to redirect) |
| `app` | Internal (`internal: true`) | api, relay, reconciler, worker, reasoning-worker (non-egress leg), otel-collector, egress-proxy (internal leg) | No |
| `data` | Internal | postgres, temporal, temporal-ui, migrate, api, relay, reconciler, worker | No |
| `model-egress` | Outbound to the model provider only | egress-proxy, reasoning-worker | No inbound |
| `connector-egress` | Outbound to configured connector destinations. Enforced by an allowlist mechanism (open issue) | worker | No inbound |
| `demo` | Internal | example-tickets, example-db, worker (to reach example-tickets) | No |

Rules:

- A private network is not authentication (H§9). Services authenticate each other with scoped service credentials. The mechanism is a SECURITY decision.
- Dev binds published ports to `127.0.0.1` only.
- The `reasoning-worker` has no route to `data`, `connector-egress` or `demo`.
- A container needing outbound access gets it through a named egress network and an allowlisting mechanism, not through a default route to the internet.

## 3. Never publicly exposed

These MUST NOT be reachable from outside the host in any profile (H§2, H§15):

| Service | Why |
|---|---|
| Temporal frontend (gRPC) and Temporal UI | Control-flow authority. A Temporal namespace is not tenant authorization (H§9) |
| PostgreSQL (application, Temporal, example) | Business data |
| Pi reasoning worker | Holds provider access. Accepts only trusted worker calls |
| relay, reconciler, worker | Trusted runtime |
| OpenTelemetry collector | Telemetry endpoint |
| Example services | Demo-only, synthetic |
| Detailed health endpoint | Restricted. Public `/health/live` and `/health/ready` return no secrets or version detail |

For dev, any published port for these MUST bind `127.0.0.1`. The CI smoke job (section 9) MUST check from outside the Compose network that none of these ports answers.

## 4. Volumes, secrets and configuration

### 4.1 Volumes

| Volume | Service | Content | Backup | Profile |
|---|---|---|---|---|
| `pg-data` | postgres | Application and Temporal databases | Yes (DEP-RB-03) | all except test (ephemeral) |
| `example-db-data` | example-db | Example data | No. Reset instead (DEP-RB-02) | dev, demo |
| `proxy-certs` | proxy | TLS material from the deployment | Yes, separately from app data | demo, production |
| `otel-data` | otel-collector | Optional telemetry buffers | No | optional |
| Read-only configuration mounts | services | Non-secret config | In the repository | all |

Rules: volumes carry named, documented content. No volume stores secrets in plain text unless it is a deployment-managed secret file outside the repository. Containers use read-only root filesystems where feasible, with explicit writable tmpfs or volumes.

### 4.2 Secrets injection

| Rule | Detail |
|---|---|
| Source | Deployment-supplied secret files or platform secret store. Never the repository |
| Mechanism | Compose `secrets` (file-backed) mounted read-only in the container, and application configuration that reads secret file paths. Official images that support `_FILE` style variables (for example the PostgreSQL image) use them. Plain environment variables carrying secret values are for dev only |
| Scope | Each service receives only its own secrets: for example the `api` database role is not the `worker` role, neither is the migration role, the backup role or the Temporal role |
| Connectors | Stored as secret references (IDs). Resolved server-side just in time by the worker. Never returned by an API, never in model context, browser, Temporal history, logs or traces (INV-11) |
| Placeholders | `.env.example` lists names and placeholders only |
| Scanning | The secret scan runs on the working tree and on history in CI (section 9) |
| Rotation | DEP-RB-06 |
| Demo credentials | Judge credentials go in the private submission form only (H§15). Never in the repository, logs or screenshots |

### 4.3 Resource caps

- Every service has a memory limit and a CPU limit in the Compose file.
- Initial values are not set in this document. They MUST come from the SPK-08 measurement: observed peak plus a stated headroom approved by the architecture lead. Until measured, the numbers in [TRD.md](TRD.md) section 8 are ESTIMATES only.
- SPK-08 MUST confirm the limits are enforced on the Docker version in use.
- PostgreSQL connection limits and the application connection pool size are configured together so that the sum of pools across api, relay, reconciler and worker stays below the database limit.

## 5. Health, readiness and restart policy

| Service | Liveness | Readiness | Restart policy | Depends on |
|---|---|---|---|---|
| postgres | Process check | Database accepts connections (the image's own readiness tool) | `unless-stopped` | none |
| migrate | none | Exits 0 | `no` | postgres healthy |
| temporal | Process check | Cluster health check using the pinned release's own tool (identify in SPK-02) | `unless-stopped` | postgres healthy, migration of Temporal schema complete |
| api | `GET /health/live` | `GET /health/ready`: Run Store reachable, schema version compatible, Temporal reachable, no secrets in output | `unless-stopped` | migrate completed successfully, postgres healthy |
| relay | Internal heartbeat or process check | Run Store and Temporal reachable | `unless-stopped` | migrate completed, temporal healthy |
| reconciler | As relay | As relay | `unless-stopped` | as relay |
| worker | Process check | Connected to Temporal and Run Store, privacy components loaded (fail closed) | `unless-stopped` | migrate completed, temporal healthy, reasoning-worker healthy |
| reasoning-worker | Process check | Model endpoint configured, schema loaded. A readiness check MUST NOT spend provider tokens | `unless-stopped` | none |
| proxy | Process check | Upstream api ready | `unless-stopped` | api healthy |
| otel-collector | Process check | Health endpoint if the image provides one | `unless-stopped` | none |
| example-tickets, example-db | Process check | Service ready | `no` in test, `unless-stopped` in demo | none |

Rules:

- Health checks use `depends_on` with health and completion conditions. Compose v5.7.0 on the host supports the Compose Specification, but support for each condition MUST be confirmed in SPK-08 step 1 before the file relies on it.
- A readiness failure MUST NOT be hidden by a restart loop. Repeated restarts MUST be visible in the Operations view and in `docker inspect` counts (SPK-08).
- Graceful shutdown: `stop_grace_period` is set so workers can finish or hand back work (NFR-38).
- `restart: always` MUST NOT be used for the migration job.

## 6. Migrations as a one-shot job

- Schema changes run only through the `migrate` service, with the migration role (owner). API and worker roles have no DDL rights (H§7, H§15).
- Start order: postgres healthy, then `migrate` completes successfully (`service_completed_successfully`), then api, relay, reconciler and worker start.
- Version compatibility: each application release declares the schema versions it supports. The API readiness check fails if the schema is outside that range. Rolling or mixed-version operation requires expand and contract migrations.
- Backup before destructive changes (DEP-RB-03 step set). Destructive migrations (drop, rewrite) need a recorded backup identifier in the release record.
- Roll forward is the default. Backout is a documented procedure per release: restore from backup (with reconciliation) or a prepared down migration that was tested (SPK-03 shows upgrade and downgrade on a sample).
- Temporal schema setup is a separate one-shot step for the Temporal databases, using the tool bundled with the pinned Temporal release (identify in SPK-02).
- A migration job failure leaves the application services unstarted. It MUST NOT be retried in a loop.

## 7. Containers and image build

| Requirement | Detail |
|---|---|
| Non-root | Each application image sets a non-root user. Official third-party images run as non-root where the image supports it. Where an image requires root for init, document the exception in the release notes ("where feasible", H§15) |
| Least privilege | `cap_drop: [ALL]`, `no-new-privileges`, read-only root filesystem with explicit writable paths. Add a capability only with a recorded reason |
| No runtime installs | No package installation at runtime. No arbitrary code from a workflow manifest (H§8) |
| Pinned images | Base and third-party images pinned by tag, with digests for release images (H§9, TRD-01) |
| Build contexts | One image per service. The backend, frontend and reasoning-worker contexts MUST exclude `tests/`, `evals/`, `examples/`, `docs/`, `spikes/`, `.git`, `.kiro`, `.env*` and local artifacts, enforced by `.dockerignore` files and checked in CI (T02) |
| Image content check | CI lists the image filesystem and fails if test, eval, example or fixture paths exist (T02) |
| Example image | Built from `examples/` in the demo and test profiles only. Never pushed under a production tag |
| Multi-stage builds | Build tools stay out of the final image |
| Supply chain | Lockfiles for the build, SBOM per image, image vulnerability scan, no secrets in layers (T28) |
| Frontend | Static build output is copied into the api image or served by the proxy. The decision follows SPK-06. The frontend build context contains no secrets |

## 8. Deployment diagrams per profile

### 8.1 dev

```mermaid
flowchart LR
  DEV["Developer browser, 127.0.0.1"] --> API["api"]
  API --> PG[("postgres")]
  WK["worker"] --> TS["temporal"]
  REL["relay + reconciler"] --> TS
  TS --> PG
  WK --> PG
  WK --> RW["reasoning-worker"]
  RW -->|"model endpoint"| MP["Model provider"]
  WK --> EX["example-tickets (optional)"]
  MIG["migrate, one-shot"] --> PG
```

### 8.2 test

```mermaid
flowchart LR
  CI["CI job or test runner"] --> API["api"]
  API --> PG[("ephemeral postgres")]
  WK["worker"] --> TS["temporal"]
  REL["relay + reconciler"] --> TS
  TS --> PG
  WK --> EX["example-tickets"]
  EX --> EDB[("example-db")]
  PW["Playwright"] --> API
  RW["reasoning-worker"]
  WK --> RW
  RW -. "live provider only in the separate gated job" .-> MP["Model provider"]
```

### 8.3 demo

```mermaid
flowchart LR
  USER["Public browser"] -->|"HTTPS, after owner approval"| PX["proxy"]
  subgraph edge["edge"]
    PX
  end
  subgraph app["app, internal"]
    API["api + static assets"]
    REL["relay + reconciler"]
    WK["worker"]
    RW["reasoning-worker"]
    EP["egress-proxy"]
  end
  subgraph data["data, internal"]
    PG[("postgres")]
    TS["temporal"]
  end
  subgraph demo["demo, internal"]
    EX["example-tickets"]
    EDB[("example-db")]
  end
  PX --> API
  API --> PG
  REL --> PG
  REL --> TS
  TS --> PG
  WK --> TS
  WK --> PG
  WK --> RW
  RW --> EP
  EP --> MP["Model provider"]
  WK --> EX
  EX --> EDB
  API -. "JWKS" .-> IDP["OIDC IdP"]
  MIG["migrate, one-shot"] --> PG
```

### 8.4 production (single-host Compose reference, not HA)

```mermaid
flowchart LR
  USER["Customer users"] -->|"HTTPS"| PX["TLS proxy or platform ingress"]
  PX --> API["api"]
  API --> PG[("postgres")]
  REL["relay + reconciler"] --> TS["temporal, supported config"]
  WK["worker"] --> TS
  TS --> PG
  WK --> PG
  WK --> RW["reasoning-worker"]
  RW --> EP["egress-proxy"]
  EP --> MP["Model provider"]
  WK -->|"customer-configured connectors"| ES["Enterprise systems"]
  API -.-> IDP["Customer OIDC IdP"]
  OT["otel-collector"] --> BE["Customer observability backend"]
  MIG["migrate, one-shot"] --> PG
```

The production diagram has no example services and no HA. A redundant topology (several instances of ingress, API, worker and model gateway, a supported Temporal multi-node deployment, HA PostgreSQL, failover drills) is LATER (H§2).

## 9. GitHub Actions workflow plan

The workflows are plans. No workflow file exists. Action versions are pinned by full commit SHA when written. No `gh` CLI is available on the planning host, so repository settings (branch protection, environments, secrets) are set through the GitHub web interface with owner approval.

### 9.1 Principles

- Default token permission: `contents: read` at workflow level. A job raises its own permission only when needed and names the reason (for example `security-events: write` to upload scan results, `packages: write` only in a release job on the protected branch).
- Pull requests from forks and any untrusted PR run with no secrets. The `pull_request` trigger is used. `pull_request_target` MUST NOT be used to check out or run PR code. Workflows run with untrusted PR code never receive repository, environment or provider secrets.
- The live provider evaluation runs in a separate workflow, triggered by `workflow_dispatch` and by pushes to the protected branch only, in a protected environment that requires approval. It uses a separately configured test key and a spending ceiling approved by the owner. If the key is missing the job reports SKIPPED, which is not a pass (H§14).
- No paid API is needed for ordinary deterministic CI (H§14).
- Concurrency groups cancel superseded runs on the same ref, except for the release workflow.
- Third-party actions are limited, pinned by SHA, and reviewed. Dependabot or an equivalent update process proposes pin updates for human review.

### 9.2 Workflows, triggers and jobs

| Workflow | Trigger | Jobs | Permissions | Secrets |
|---|---|---|---|---|
| `ci.yml` | `pull_request`, `push` to main | `lint-type` (ruff, mypy, frontend lint and typecheck), `architecture` (import-linter, T01), `unit-property` (pytest unit, Hypothesis), `contract`, `migrations` (upgrade, downgrade, RLS tests from SPK-03 pattern on a service container), `integration` (testcontainers: real Postgres, Temporal, example services), `security-tests` (T06, T07, T09, T21, T22 with real dependencies), `frontend` (typecheck, Vitest, production build, compressed bundle size report against NFR-03), `openapi-types` (regenerate and diff, TRD-13) | `contents: read` | none |
| `e2e.yml` | `pull_request`, `push` to main | `e2e` (Compose test profile, Playwright against real API, traces and screenshots), `a11y` (keyboard and axe-style checks, T27) | `contents: read` | none |
| `supply-chain.yml` | `pull_request`, `push` to main, weekly `schedule` | `secret-scan` (working tree and full history, fail on finding), `dependency-scan` (Python and npm audit), `licence-check` (against THIRD_PARTY_NOTICES, T28), `sbom` (CycloneDX or SPDX per image and per lockfile), `image-build` (build production images with the exclusion contexts), `image-content-check` (T02: no tests, evals, examples, fixtures, fake adapters), `image-scan` (vulnerability scan, upload report) | `contents: read`; `security-events: write` only in the upload step if SARIF is used | none |
| `smoke.yml` | `push` to main, `workflow_dispatch`, nightly | `clean-clone-smoke` (T26): fresh checkout on a clean runner with no caches for the application layers, `docker compose --profile demo up --build`, wait for health and readiness, run the scripted real-browser journey, check that internal ports are unreachable from outside the network, tear down and upload logs without secrets | `contents: read` | none (uses generated test credentials). No provider key, so model-dependent steps report SKIPPED |
| `provider-eval.yml` | `workflow_dispatch`, `push` to main | `live-provider` (T04 live, T08 outbound canary check, evaluation runs) | `contents: read` | Provider test key from a protected environment only. Approval required |
| `release.yml` | Tag push by an owner | Build, scan, SBOM, sign if signing is configured, publish after owner approval | `contents: read`; `packages: write` only if publishing images | Registry token from a protected environment. No spend without approval |

### 9.3 Caches

| Cache | Key | Notes |
|---|---|---|
| uv cache | Hash of `uv.lock` | Lockfile-keyed |
| npm cache | Hash of `package-lock.json` | Lockfile-keyed |
| Playwright browsers | Playwright version | Large. Restored only in e2e job |
| Docker layer cache | Dockerfile and lockfile hashes | The clean-clone smoke job MUST NOT trust cached application layers, so it builds without them |
| Rules | Cache writes from pull requests are scoped to the PR ref. Release builds do not restore caches written by untrusted PR runs |

### 9.4 Artifacts

| Artifact | Producer | Retention |
|---|---|---|
| Test reports (JUnit or equivalent) | ci, e2e | Short, set in the workflow |
| Playwright traces and screenshots | e2e, smoke | Short. Reviewed for secrets and PII before keeping |
| Coverage and bundle size report | ci | Short |
| SBOM files | supply-chain | Kept with the release |
| Scan reports (secret, dependency, image) | supply-chain | Kept with the release |
| Performance and evaluation reports | separate gated workflows | Kept as evidence under `docs/evidence/` after review |
| Clean-clone smoke logs | smoke | Short, scrubbed |

Evidence uploaded as artifacts MUST contain no secrets, no provider keys and no raw sensitive data.

### 9.5 Branch and review controls (settings, owner action)

- Protected main branch with required status checks: `ci`, `e2e`, `supply-chain` and `smoke` (as nightly status where it is not required per PR).
- Required review by someone other than the author for critical changes (H§16). An author cannot approve their own change.
- Workflow files are code-owned. Changes to `.github/workflows/` need independent review.

## 10. Requirements (DEP)

| ID | Requirement | Source H§ | Verification (T-ids) | Owner role |
|---|---|---|---|---|
| DEP-01 | The profiles `dev`, `test`, `demo` and `production` MUST exist and be documented with the properties in section 1. | H§15 | T26 | QA-SRE |
| DEP-02 | One documented command (`docker compose --profile demo up --build` or an equivalent verified command) MUST start the demo from a fresh clone with no manual hidden setup. | H§15, H§14 | T26 | QA-SRE |
| DEP-03 | The production profile MUST be documented separately, MUST contain no demo seed, no default credentials and no example services. | H§15, H§3 | T02, T26 | SECENG |
| DEP-04 | Only the proxy (or platform ingress) MAY be reachable from the public network. Temporal API and UI, PostgreSQL, the Pi reasoning worker, the collector and example services MUST NOT be exposed. | H§2, H§15 | T26, T28 | SECENG |
| DEP-05 | Internal services MUST authenticate with scoped credentials. A private network MUST NOT be the only control. | H§9 | T22 | SECENG |
| DEP-06 | The Pi reasoning worker MUST reach only its configured model endpoint, and MUST NOT reach the database, Temporal, connectors or arbitrary URLs. | H§9 | T07, T21 | SECENG |
| DEP-07 | Secrets MUST be injected by the deployment (secret files or store), scoped per service, and MUST NOT be in the repository, `.kiro`, images, logs or screenshots. `.env.example` has placeholders only. | H§0, H§14, H§15 | T28 | SECENG |
| DEP-08 | Official, supported Temporal and PostgreSQL images MUST be pinned. A development-only server configuration MUST NOT be described as production or HA. | H§15 | T26 | RUNTIME |
| DEP-09 | Migrations MUST run once through an explicit one-shot job, with a version-compatible application, and backup before destructive changes. A roll-forward and a backout strategy MUST be documented per release. | H§15 | T25, T26 | RUNTIME |
| DEP-10 | Persistent volumes, resource caps, readiness checks, health dependencies and restart policies MUST be set per service. Resource caps MUST come from SPK-08 measurement. | H§15 | T26 | RUNTIME |
| DEP-11 | Containers MUST be non-root where feasible, with minimal filesystem and capability privileges. Exceptions MUST be documented. | H§15 | T28 | SECENG |
| DEP-12 | Production image build contexts MUST exclude tests, eval datasets and examples. CI MUST scan image contents. | H§3, H§14 | T02 | SECENG |
| DEP-13 | Demo, dev and test environments MUST use distinct credentials, database names and networks. | H§3 | T02, T28 | SECENG |
| DEP-14 | Workers MUST be versioned. Replay tests MUST run before upgrades. Workers MUST drain gracefully for incompatible workflow definitions (DEP-RB-04). | H§7, H§15 | T05 | RUNTIME |
| DEP-15 | The demo MUST be isolated, MUST have restricted capabilities and quotas, MUST be protected from arbitrary writes and abuse, and MUST have a documented reset procedure. | H§15, H§12 | T26 | QA-SRE |
| DEP-16 | The CI plan in section 9 MUST be implemented with least-privilege permissions, no secrets for untrusted PRs, caches, artifacts, SBOM, secret scan, image scan and clean-clone smoke. | H§14, H§9 | T26, T28 | QA-SRE |
| DEP-17 | Live provider evaluation MUST be a separate gated job. A skipped live job MUST NOT count as pass. | H§14 | T26 | QA-SRE |
| DEP-18 | Full-stack RAM, CPU and disk MUST be measured (SPK-08) before the stack is claimed to run on a host or published. | H§15 | T26 | QA-SRE |
| DEP-19 | A live demo URL MUST NOT be a fake or placeholder. If no hosting option is feasible the documentation MUST say so. | H§15 | T26 | QA-SRE |
| DEP-20 | Any public exposure, account creation or spend MUST have recorded owner approval beforehand. | H§15, H§16 | review | ARCH |
| DEP-21 | Backups of the application database and the Temporal databases MUST exist, be encrypted, and be restored in a drill that includes reconciliation of external intents before resume. | H§13, H§15 | T25 | QA-SRE |
| DEP-22 | The operational guide MUST list capacity, alert thresholds, logs, health, backup retention and known limitations. Thresholds not measured MUST be marked "to be set after measurement". | H§15 | review | QA-SRE |
| DEP-23 | Graceful shutdown and a bounded stop grace period MUST be configured for api, relay, reconciler and worker. | H§15 | T05 | RUNTIME |
| DEP-24 | No document or UI MAY claim full failover before it is tested. | H§15 | T25 | ARCH |
| DEP-25 | Demo accounts for operator and reviewer MUST be distinct and created from environment or admin setup. Judge credentials stay in the private submission form. | H§9, H§15 | T22, T28 | SECENG |

## 11. Hosting feasibility (no paid spend)

No hosting option is chosen. The choice depends on SPK-08. Both options below need owner approval before anything is exposed. Kiro credits are not a model inference or hosting entitlement (H§15). There is no model provider key on the planning host (see [TRD.md](TRD.md) SPK-07).

| Option | Description | Strengths | Limits and risks | Checks before approval |
|---|---|---|---|---|
| A. Local self-host with safe public ingress | Run the demo profile on the owner's machine. Expose only the proxy through an outbound tunnel service or port forwarding with TLS | No hosting fee. Full control of memory and volumes | The host has 7.9 GB RAM with about 1.1 GB free at check time. The machine must stay on and awake through judging (H§18). Exposes a home or work network edge, which needs an explicit risk statement. Tunnel services have their own terms and may need an account. Dynamic address changes | SPK-08 result with headroom. Tunnel or ingress terms read and recorded (URL and date). Owner approval. Only the proxy exposed. Rate limits and demo quotas on. TLS valid. No Temporal, Postgres or gateway reachable (checked from outside) |
| B. Verified free tier of a hosting provider | Run the demo profile or a reduced one on a provider's free infrastructure | Always-on potential. No local exposure | Free tiers commonly limit memory, CPU, sleep after idle, ephemeral storage, outbound traffic and container counts. The stack may not fit (TRD section 8 estimate). Terms can change. Needs an account and possibly a payment method, which needs owner approval. This document does not assert any provider's current limits | The provider's current published limits and terms read at the time (URL, date). SPK-08 numbers compared to the limits. Check sleeping, ephemeral storage, TLS, demo lifetime through judging, data location. Owner approval. A dry run with synthetic data only |
| C. No live URL | Provide a recorded demo and reproducible setup | No exposure risk | Does not meet H§18's functional application URL expectation | Report the blocker to the owner. Never present a fake URL (H§15) |

Decision rule (proposal): select A or B only if SPK-08 passes on that platform with the demo profile and the owner approves in writing. Otherwise C, and report the blocker. Hosting trial MUST start in phase 0 and not on the last day (H§16).

Public demo protections (H§12, H§15): separate operator and reviewer accounts, prevalidated scoped resources only, no arbitrary external writes, no policy or destination configuration by a public user, strict quotas, rate limits at the proxy, a restricted detailed health endpoint, synthetic data only, a reset procedure (DEP-RB-02) and judges' credentials supplied only through the private submission form.

## 12. Runbooks

Runbooks are procedures to follow, written before any have been run. Each MUST be exercised at least once and its result recorded under `docs/evidence/` before it is called verified. Placeholders in angle brackets are filled from the deployment, never from this document. Commands are illustrative and MUST be confirmed with the installed tools' help output.

### DEP-RB-01 First-time setup

Purpose: bring up a profile from a fresh clone (DEP-02, T26).

1. Check the host: Docker running, enough free memory (SPK-08 step 1 commands), free disk.
   ```powershell
   docker version
   docker compose version
   Get-CimInstance Win32_OperatingSystem | Select-Object FreePhysicalMemory
   ```
2. Clone the repository. Do not copy `.env` files from another machine.
3. Create the secrets for the chosen profile outside the repository, one file per secret, readable only by the deploying user. Start from `.env.example` for names. Generate random values with the platform's secure generator. Never print them.
4. For the demo profile, create the separate operator and reviewer accounts through the documented admin setup (DEP-25).
5. Validate the configuration without starting it:
   ```powershell
   docker compose --profile demo config --quiet
   ```
6. Start the profile:
   ```powershell
   docker compose --profile demo up --build -d
   docker compose ps
   ```
7. Wait for readiness. Check `GET /health/ready` through the proxy and the container health states. Confirm the migration job exited with code 0.
8. From outside the Compose networks, confirm only the proxy answers (DEP-04).
9. Run the journey smoke test (T26). Record the result.

Failure: if any service is unhealthy, do not proceed. Read its log with `docker compose logs <service>`, which MUST NOT contain secrets. Stop and report.

### DEP-RB-02 Demo reset

Purpose: return the demo to a known state after judging or abuse (DEP-15).

1. Announce downtime. Put the proxy in maintenance mode or stop it first so no new work is accepted.
2. Revoke active demo activations and sessions (authenticated admin actions, audited).
3. Wait for or cancel in-flight runs through the normal commands. A run with an unknown outcome MUST be reconciled or recorded, not discarded silently. The demo example service has no real external effect, but the procedure is the same as in production.
4. Recreate the demo scope: either restore the clean demo baseline backup taken after first-time setup (DEP-RB-03 restore for the application database) or run the documented reset command that recreates scoped demo resources. The reset MUST NOT run in a profile other than demo and MUST check the profile.
5. Reset the example database and example ticket service from their known-good seed (demo only).
6. Rotate demo credentials if they were exposed (DEP-RB-06).
7. Restart services, verify health, run the smoke journey, reopen the proxy.
8. Record the reset in the operations log.

The reset command is application or script code that does not exist yet. It MUST live under the demo profile tooling and MUST NOT be included in production images (INV-20).

### DEP-RB-03 Backup and restore (application DB and Temporal DB)

Purpose: recover from data loss with a consistent state and reconcile with the outside world before resuming (DEP-21, T25, H§15 recovery runbook).

Facts: the application database and the Temporal databases are separate. A backup of one is not a point-in-time match of the other. External systems keep changing independently. After a restore, state in the three places can disagree, so reconciliation comes before resume.

Backup procedure:

1. Use the dedicated backup role (read-only plus what the dump tool needs). Do not use the owner or application role.
2. Quiesce for a consistent pair: stop admission at the proxy or put the API in a maintenance mode, stop the `relay`, and let in-flight activities finish or stop the `worker` after a bounded drain. This shortens, but does not remove, divergence from external systems.
3. Dump the application database, then the Temporal persistence and visibility databases, in a single window, and record the start and end times and the outbox and event sequence watermarks at that time:
   ```powershell
   docker compose exec postgres pg_dump --format=custom --username=<backup_role> --dbname=<app_db> --file=/backup/app_<timestamp>.dump
   docker compose exec postgres pg_dump --format=custom --username=<backup_role> --dbname=<temporal_db> --file=/backup/temporal_<timestamp>.dump
   docker compose exec postgres pg_dump --format=custom --username=<backup_role> --dbname=<temporal_visibility_db> --file=/backup/temporal_vis_<timestamp>.dump
   ```
   Credentials come from secret files, not from the command line history.
4. Record a checksum for each file, the application release version, the Temporal server version and the schema versions in a manifest next to the backups.
5. Encrypt the backups and copy them off the host to storage that is not on the same disk (DEP-21, RET-09). Record where.
6. Restart the services that were stopped. Reopen admission.
7. Backup retention and expiry follow the retention policy (RET-08). Document that erased data remains in backups until expiry.

Restore procedure:

1. Stop all application services (api, relay, reconciler, worker, reasoning-worker). Keep the proxy in maintenance mode. Keep the databases up.
2. Restore into fresh, empty databases (or after taking a fresh backup of the damaged state for forensics). Never restore over the only copy.
   ```powershell
   docker compose exec postgres pg_restore --clean --if-exists --username=<restore_role> --dbname=<app_db> /backup/app_<timestamp>.dump
   ```
   Do the same for the Temporal databases. Recreate roles and grants from the migration tooling, not from the dump alone, and check RLS is enabled and forced.
3. Check schema versions against the manifest and start only the `migrate` job if the release version requires it.
4. Do NOT start the worker, relay or API yet. Reconcile first:
   a. Replay the retention and erasure log so erased data is not re-introduced (RET-10).
   b. List every action intent in a non-final state (`INTENT_RECORDED`, `DISPATCHING`, `OUTCOME_UNKNOWN`) and every run in `NEEDS_RECONCILIATION` or with an open dispatch claim.
   c. For each, read the actual external state through the independent read capability and record verified success, verified no effect, or leave it unresolved and quarantined. Do not mark success without evidence (INV-12). Do not retry a non-idempotent unknown write automatically (INV-13).
   d. Compare application run state against Temporal workflow state. Runs that exist in the application database but not in Temporal, or the reverse, are listed for the reconciler to resolve under bounded supervision.
   e. Verify policy versions, activation fingerprints and revocation epoch are current. Revoke activations that no longer match. Check the event projection against persisted events and rebuild if needed.
   f. Check that outbox rows already delivered before the backup are not delivered a second time without dedupe (command ID dedupe is the protection, T15).
5. Start the services in this order: temporal, reasoning-worker, worker, relay and reconciler, api, proxy. Keep admission closed until health and a smoke journey pass.
6. Reopen admission. Record the restore time, the data loss window (between the backup time and the failure time), the reconciliation results and the unresolved items.

Verification: T25 exercises this on a disposable stack. The restore drill result is the only basis for any RTO or RPO statement (NFR-16). No RTO or RPO is claimed here.

### DEP-RB-04 Worker version drain

Purpose: upgrade workflow or activity code without breaking running workflows (DEP-14, H§7, H§15).

Mechanism choice: Temporal offers more than one way to route new and old workflow executions to matching code (for example a new task queue name per version, or SDK worker versioning features). The chosen mechanism and its exact configuration come from SPK-02 and may need an ADR.

1. Before the release: run the replay tests against stored histories from recent runs, including long waits and Continue-As-New cases. A failure blocks the release.
2. Classify the change: compatible (replay passes) or incompatible (replay fails or the change touches workflow ordering).
3. Compatible: rolling restart. Stop each worker with a graceful period so in-flight activities finish or fail back to Temporal, start the new version, check health.
4. Incompatible: start new-version workers on the new routing target (new task queue or new version designation). Route new workflow starts there. Keep old-version workers running until every workflow started on the old version has completed, been cancelled safely or moved by a tested migration. The count of open old-version workflows MUST be visible (query by version or routing target).
5. Do not terminate old workers while open workflows depend on them. Pause admission instead if the drain window is too long.
6. When the open count is zero, stop the old workers and remove the old routing target.
7. Record the version, replay evidence and drain timing in the release record.

### DEP-RB-05 Incident triage

Purpose: a first-response sequence. It does not diagnose causes by itself.

1. Contain first. If any sign of unauthorized access, data leak or runaway writes: pause admission, revoke affected activations and capabilities through the audited administrative commands, and stop the relevant worker. Safety before service.
2. Check the basics: container states and restart counts, `GET /health/ready`, Operations view (queue backlog, error rate, circuit states, active runs, approval wait).
   ```powershell
   docker compose ps
   docker stats --no-stream
   docker inspect --format "{{.Name}} OOMKilled={{.State.OOMKilled}} Restarts={{.RestartCount}}" (docker ps -q)
   ```
3. Classify by symptom:
   - API errors 503 or 429: database availability, connection pool, quotas, queue depth.
   - Runs not progressing: Temporal reachable, worker up, task queue backlog, outbox delivery lag, relay and reconciler running.
   - Model failures: provider status, rate limits, circuit breaker state, budget exhaustion.
   - Connector failures: adapter circuit state, credential or network change, schema drift (activation stale).
   - Unknown outcomes: list `NEEDS_RECONCILIATION` actions and their age.
   - Audit write failures: writes are blocked by design. Fix the database path, not the audit.
   - Telemetry gaps: collector status. This does not affect business truth.
4. Never force an unknown outcome to success. Use authenticated reconcile actions with evidence, or manual attestation recorded as such (H§9).
5. Do not paste secrets, prompts or raw data into incident notes. Use IDs.
6. Record timeline, actions, decision and follow-ups. Capture which runs were affected using IDs from the audit view.
7. After recovery, run the reconciler and check the count of unresolved effects returns to a known value.

Alert thresholds are "to be set after measurement" (DEP-22).

### DEP-RB-06 Secret rotation

Purpose: replace a credential with no secret value printed or committed (H§9, T28).

Applies to: database role passwords (application, migration, backup, Temporal, example), model provider key, IdP client secret, service-to-service credentials, session and CSRF signing keys, connector credentials (by secret reference version), TLS material.

1. Identify the secret and every consumer (the secret inventory is kept as names and consumers only, never values).
2. Create the new secret value in the deployment's secret store or secret file location with a new version. Generate with a secure generator. Do not display it.
3. Where the credential lives in a system (database role, IdP, provider), add the new credential first when the system allows two at once, or schedule a short restart window if it does not.
   - Database role: change the role password in the database with an administrative session, then update the secret file.
   - Connector: create a new secret reference version, update the connector configuration as a new revision. Reconfiguration creates a new revision and may invalidate the activation (H§8, H§12). Revalidate before enabling writes.
   - Signing keys: support overlap for validation of old tokens until they expire, where the design allows.
4. Roll the consuming services one at a time. Check readiness after each.
5. Verify: a successful authenticated operation with the new secret, and a failed authentication with the old one after revocation.
6. Revoke the old secret and remove it from the store. Record the rotation in the audit log with the secret name, version reference and operator, never the value.
7. If the secret may have leaked: rotate immediately, treat the exposure as an incident (DEP-RB-05), scan logs, Git history, `.kiro` and artifacts for the old value, and invalidate sessions.
8. Schedule the next rotation. The rotation period is a customer policy value that is not set here.

## 13. Open issues for review

1. H§15 names profiles `dev`, `test`, `demo` and `production`, and gives the command `docker compose --profile demo up --build`. It is not stated whether `test` and `dev` are Compose profiles, separate files, or whether `test` means Compose at all (H§14 uses testcontainers for integration). This document supports both. Needs a decision.
2. H§15 says "no root containers where feasible". Official Temporal, PostgreSQL and proxy images may need exceptions. Exceptions need recording. Not verified.
3. H§9 requires authenticated service-to-service requests, and H§9 requires the Pi gateway to reach only its model endpoint. Neither the mechanism nor the egress allowlist tool is named. Plain Compose networks cannot do per-host egress filtering by themselves. Needs ADRs.
4. H§13 requires encrypted, tested backups. A backup-encryption mechanism and key management (and who holds the key off-host) is not specified. H§9 permits an unencrypted demo at-rest with a label. DEP-21 requires encrypted backups in every profile.
5. H§15 requires a "documented demo reset procedure" but the demo's seed data and scoped resources are not defined. DEP-RB-02 assumes tooling that does not exist.
6. H§15 says to check hosting early and H§16 sets Dec 4 for hosted deployment. The planning host has a stopped Docker daemon, about 1.1 GB free RAM and no provider key. Hosting feasibility cannot be assessed until SPK-08 and SPK-07 run. No hosting option is recommended here.
7. H§15 expects "version workers and replay tests before upgrades". Which Temporal versioning mechanism to use is not decided. DEP-RB-04 defers it to SPK-02.
8. No handoff text defines RTO, RPO, backup frequency or backup retention. They are customer decisions (H§15). The demo defaults need an owner decision.
9. H§14 requires "image scan" and "SBOM" but names no tools. Tools are selected at implementation. Candidate tools are not verified here.
10. H§15 "Persisted approval waits release workers" and H§7 "no HA claim": the quiesce step in DEP-RB-03 shortens but does not remove divergence between the application database, Temporal and the outside world. No handoff text defines a stronger consistency method (for example a coordinated snapshot). Reconciliation is the only stated control.
11. TLS certificate source for the demo and production (issued by whom, renewal, HSTS preload decision) is not specified. H§9 requires TLS and HSTS.
12. The proxy product is not named in any ADR. The same applies to the egress proxy and the demo identity provider (see [TRD.md](TRD.md)).

## 14. Cross-references

- [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md): H§2 (topology), H§3 (layout, build contexts), H§7 (migrations, recovery), H§9 (secrets, isolation), H§12 (demo restrictions), H§13 (backups), H§14 (CI), H§15 (profiles, operations), H§16 (phase 0), H§18 (demo).
- [README.md](README.md): INV-11, INV-12, INV-13, INV-19, INV-20, SPK table.
- [SRD.md](SRD.md): NFR-14..17 (availability, RTO, RPO), NFR-19, NFR-38, RET-08..RET-10.
- [TRD.md](TRD.md): SPK-02, SPK-03, SPK-06, SPK-08, RAM estimate, reduction options.
- [HLD.md](HLD.md): components, trust boundaries, failure domains.
- [LLD.md](LLD.md): outbox, reconciler, recovery protocol.
- [DATA_MODEL.md](DATA_MODEL.md): roles and grants (migration, application, backup).
- [SECURITY.md](SECURITY.md): service authentication, egress, secret handling.
- [TEST_STRATEGY.md](TEST_STRATEGY.md): T02, T24, T25, T26, T28 and the CI gates.
- [ADR.md](ADR.md): ADR-10 and proposed new ADRs.
