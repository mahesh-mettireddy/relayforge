# RelayForge DEPLOYMENT: Compose profiles, CI/CD, hosting and runbooks

Status: draft for independent review, corrected after Round A (decisions D-A01..D-A23 in [reviews/round-A/RESOLUTION.md](reviews/round-A/RESOLUTION.md)). Derived from H§15 (profiles and operations), H§13 (backups), H§2 (physical topology), H§3 (build contexts) and H§14 (CI gates) of [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md). No configuration in this document has been run. The Docker daemon on the planning host was not running on 2 Dec 2026.

Principles:

- The Pi gateway is the Compose service `gateway`, built from the `reasoning-worker/` directory of H§3.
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
| Identity | Dex OIDC provider with static users from an env-provided config file created by an admin script (D-A08, ADR-19) | Test accounts created by the test harness | Dex with separate operator, reviewer and admin accounts created by the admin script. No default privileged identity and no default passwords in the repository | Configured OIDC IdP required |
| Ingress | `127.0.0.1` only | Internal only (CI network) | Public ingress through Caddy with TLS, only after owner approval | TLS proxy or platform ingress |
| Example services and data | Optional | Yes (fixtures and examples) | Yes, isolated demo network, synthetic data only | Never. No examples in images |
| Seed data | Dev seed allowed in dev tooling, never in production images | Test fixtures | Documented demo reset creates scoped demo resources | No seed, no default credentials |
| Capabilities | Developer-chosen | Test-chosen | Restricted. Prevalidated resources only, no arbitrary external writes, no policy or destination changes by a public user (H§12) | Customer-configured connectors |
| Quotas | Loose | Test-defined | Tight per-tenant and per-user quotas | Customer-defined |
| Telemetry collector | Optional | Optional | Optional (TRD option D) | Required by operations policy (customer) |
| Temporal | `temporalio/server` with the one-shot `temporal-schema` job. No Temporal UI by default (D-A06) | Same as dev | Same as dev | Supported production configuration only. No `temporalio/auto-setup` in any profile unless an ADR approves it for a non-production profile |
| HA | None | None | None | Not provided by Compose. Future topology only |

Production images and production Compose files MUST NOT contain: the example services, example database, fixtures, eval datasets, test code, fake adapters, demo seed or default credentials (INV-20, T02).

### 1.1 Services

This is the constrained topology of D-A06 (ADR-15, Accepted). There is no reconciler container (D-A02) and no Temporal UI by default.

| Service | Image source | dev | test | demo | production | Notes |
|---|---|---|---|---|---|---|
| caddy | Official Caddy image, pinned (D-A09, ADR-20) | optional | no | yes | yes (or platform ingress) | Only public listener. TLS, HSTS, CSP headers, SSE buffering off, rate limits. Routes the Dex path in dev and demo |
| api | Image target `backend-api`, entry point `relayforge.entrypoints.api` | yes | yes | yes | yes | Serves static frontend assets (H§2, copied in by a multi-stage build). Never runs adapters, validation, Presidio or model calls, has no connector secrets, never calls Temporal (D-A03) |
| relay | Image target `backend-relay`, entry point `relayforge.entrypoints.relay` | yes | yes | yes | yes | Outbox delivery only (D-A02). Database role reads only `outbox` and a view of `commands` (D-A17) |
| worker | Image target `backend-worker`, entry point `relayforge.entrypoints.worker` | yes | yes | yes | yes | One Python process, separate Temporal workers for task queues `rf-workflow`, `rf-model`, `rf-read`, `rf-write`, `rf-privacy` with separate concurrency limits (D-A06). Hosts reconciliation and the periodic sweep workflows, validation, shadow and evaluation runs. Only service with Presidio, adapters and connector secrets |
| gateway | Node image from `reasoning-worker/` | yes | yes | yes | yes | Pi gateway, isolated, internal networks only, no connector credentials |
| egress-proxy | Squid, pinned (D-A01, ADR-16) | optional | optional | yes | yes | Hostname allowlist of the model endpoint, CONNECT to port 443 only. Only member of `model-egress` |
| dex | Official Dex image, pinned (D-A08, ADR-19) | yes | optional | yes | NO (customer IdP) | Static users, bcrypt hashes from an env-provided config file |
| migrate | Image target `backend-migrate`, entry point `relayforge.entrypoints.migrate` | yes | yes | yes | yes | One-shot job (section 6). No Temporal database credentials |
| temporal-schema | Official pinned `temporalio/admin-tools` image | yes | yes | yes | yes | One-shot job with its own Temporal-schema credentials. `temporal` starts only after it exits 0 |
| postgres | Official `postgres` image, major version 16, pinned | yes | yes | yes | yes | Three databases (`relayforge`, `temporal`, `temporal_visibility`) with separate roles and credentials (D-A06) |
| temporal | Official pinned `temporalio/server` image (not `auto-setup`) | yes | yes | yes | yes | Supported configuration. No UI by default |
| otel-collector | Official collector image (candidate) | optional | optional | optional | yes | Optional per H§2 for dev |
| example-tickets | Built from `examples/` | optional | yes | yes | NO | Never in production |
| example-postgres | Official `postgres` image | optional | yes | yes | NO | Separate small instance for the example enterprise database, on `demo` only, never on `data` |
| example-mcp | Built from `examples/`, official MCP Python SDK | optional | yes | yes | NO | One read-only tool over streamable HTTP (D-A12). Never in production |

An optional Temporal UI for local debugging, if an owner approves it, is internal only and never published. It is not part of any default profile.

## 2. Networks

| Network | Type | Members | Reachable from the public internet |
|---|---|---|---|
| `edge` | Published side. Only `caddy` publishes ports | caddy | Only caddy ports 80 and 443 (443 only where TLS is configured; port 80 only to redirect) |
| `app` | Internal (`internal: true`) | caddy, api, dex | No |
| `control` | Internal | temporal, worker, relay | No. Temporal is reachable only by the worker and the relay (D-A09) |
| `data` | Internal | postgres, api, relay, worker, migrate, temporal, temporal-schema | No |
| `model-internal` | Internal | gateway, worker, egress-proxy | No |
| `model-egress` | Non-internal. Outbound to the model provider only through the proxy | egress-proxy (the only member) | No inbound |
| `demo` | Internal | worker, example-tickets, example-postgres, example-mcp | No |
| `obs` | Internal | otel-collector (optional), api, relay, worker, gateway | No |

Rules:

- Gateway, workers and databases never join a network that has external connectivity. In Compose, any network that is not `internal: true` has external connectivity, and a network cannot be limited to one host by itself. Hence `egress-proxy` is the only service on `model-egress`, and the gateway reaches the provider only through `HTTPS_PROXY` (D-A01).
- `egress-proxy` allows only the configured model endpoint on port 443 (CONNECT) and denies everything else.
- A private network is not authentication (H§9). The worker calls the gateway with a short-lived HS256 service token (audience `pi-gateway`, 60 s expiry, operation claim, per-deployment secret, D-A09). Temporal in dev and demo is reachable only on `control`. Production mTLS is documented, not claimed.
- Dev binds published ports to `127.0.0.1` only.
- The `gateway` has no route to `data`, `control` or `demo`.
- `api` is not on `control`, `model-internal` or `demo`, and has no connector secret mounts.
- In the demo profile Dex is reached by the browser through `caddy` and by `api` (JWKS) over `app`. `api` compares the token `iss` with the configured public issuer string, which is the URL the browser uses through `caddy`. The internal JWKS location is a separate setting, so the issuer check is never relaxed (V1-07). In production the IdP is external. Allowlisted egress for the production JWKS fetch and for connector destinations needs its own proxy and is an open issue (section 13).
- A container needing outbound access gets it only through an allowlisting proxy that is the sole member of a non-internal network, never through a default route to the internet.
- Network test (T21, T28, SPK-08 step 7): `docker network inspect` shows `gateway`, `worker`, `relay`, `api` and `postgres` attached only to networks with `Internal: true`. From inside `gateway`, a connection to a public IP on port 443 and to a non-provider hostname fails, and DNS for a non-provider name does not resolve. A provider request through the proxy succeeds when a key is configured, or is refused by the proxy when it is not. The same checks pass for `worker` against a non-allowlisted host. A call to the gateway without the service token returns 401. A Temporal client in the `api` container cannot reach Temporal.
## 3. Never publicly exposed

These MUST NOT be reachable from outside the host in any profile (H§2, H§15):

| Service | Why |
|---|---|
| Temporal frontend (gRPC) | Control-flow authority. A Temporal namespace is not tenant authorization (H§9) |
| PostgreSQL (application, Temporal, example) | Business data |
| Pi gateway | Holds provider access. Accepts only trusted worker calls with a service token |
| egress-proxy | Outbound control point |
| relay, worker | Trusted runtime |
| Dex (except its login path through caddy in dev and demo) | Identity provider |
| OpenTelemetry collector | Telemetry endpoint |
| Example services and example MCP server | Demo-only, synthetic |
| Detailed health endpoint | Restricted. Public `/health/live` and `/health/ready` return no secrets or version detail |

For dev, any published port for these MUST bind `127.0.0.1`. The CI smoke job (section 9) MUST check from outside the Compose network that none of these ports answers.
## 4. Volumes, secrets and configuration

### 4.1 Volumes

| Volume | Service | Content | Backup | Profile |
|---|---|---|---|---|
| `pg-data` | postgres | Application and Temporal databases | Yes (DEP-RB-03) | all except test (ephemeral) |
| `backup` | postgres | Dump files written by DEP-RB-03, or a host path outside the repository. Encrypted copies go off-host | This is the backup location | demo, production |
| `example-postgres-data` | example-postgres | Example data | No. Reset instead (DEP-RB-02) | dev, demo |
| Secrets directory (read-only bind mount) | worker (connector secrets), others get only their own files | One file per secret reference and version (`secretref://<name>`), see section 4.2 | Held by the operator outside the repository | all |
| `proxy-certs` | caddy | TLS material from the deployment | Yes, separately from app data | demo, production |
| `otel-data` | otel-collector | Optional telemetry buffers | No | optional |
| Read-only configuration mounts | services | Non-secret config | In the repository | all |

Rules: volumes carry named, documented content. No volume stores secrets in plain text unless it is a deployment-managed secret file outside the repository. Containers use read-only root filesystems where feasible, with explicit writable tmpfs or volumes.

### 4.2 Secrets injection

| Rule | Detail |
|---|---|
| Source | Deployment-supplied secret files or platform secret store. Never the repository |
| Mechanism | Compose `secrets` (file-backed) mounted read-only in the container, and application configuration that reads secret file paths. Official images that support `_FILE` style variables (for example the PostgreSQL image) use them. Plain environment variables carrying secret values are for dev only |
| Scope | Each service receives only its own secrets: for example the `api` database role is not the `worker` role, neither is the migration role, the backup role or the Temporal role |
| Connectors | Stored as secret references (IDs). Resolved server-side just in time, in the worker only, through the `SecretResolver` port (D-A11). Never returned by an API, never in model context, browser, Temporal history, logs or traces (INV-11). The `api` container has no connector secret mounts |
| Secret provisioning | The dev and demo `SecretResolver` reads files from a read-only mounted secrets directory by reference name (`secretref://<name>`), on every resolution. To register a connector secret the operator adds a file to that directory, with no restart of the worker, and then registers the connector revision that references it. A missing file gives a typed failure and no partial dispatch. A vault-backed resolver is LATER. Connector revisions carry separate `read_secret_ref` and `write_secret_ref`. Validation, shadow and evaluation runs resolve only the read reference, which maps to a physically read-only database role or read-only token |
| Platform secrets | The gateway token signing secret, the Dex user config (bcrypt hashes) and the database role passwords are separate files, each mounted only into the services that need it. The admin script creates the Dex config and the demo accounts. No password is stored in the repository |
| Placeholders | `.env.example` lists names and placeholders only |
| Scanning | The secret scan runs on the working tree and on history in CI (section 9) |
| Rotation | DEP-RB-06 |
| Demo credentials | Judge credentials go in the private submission form only (H§15). Never in the repository, logs or screenshots |

### 4.3 Resource caps

- Every service has a memory limit and a CPU limit in the Compose file.
- Initial values are not set in this document. They MUST come from the SPK-08 measurement (the phase-0 partial run first): observed peak plus a stated headroom approved by the architecture lead. Until measured, the numbers in [TRD.md](TRD.md) section 8 are ESTIMATES only.
- Budgets are measured against the Docker VM allocation (about 3.9 GB by the WSL 2 default of 50% of host RAM, no `.wslconfig` on the planning host), not against host RAM. The sum of container memory limits MUST be at most the VM allocation minus a stated reserve (D-A06).
- SPK-08 MUST confirm the limits are enforced on the Docker version in use.
- PostgreSQL connection limits and the application connection pool size are configured together so that the sum of pools across api, relay and worker stays below the database limit. The API pool budget includes the SSE tail pollers (one shared poller per API process, fanning out to streams, so that 50 open streams do not take 50 connections; SPK-06 records the count).

## 5. Health, readiness and restart policy

Health follows D-A10. Liveness checks only the process. Each readiness check covers only the dependencies that service cannot work without, so that one failed dependency does not stop unrelated work.

| Service | Liveness | Readiness | Restart policy | Depends on |
|---|---|---|---|---|
| postgres | Process check | Database accepts connections (the image's own readiness tool) | `unless-stopped` | none |
| migrate | none | Exits 0 | `no` | postgres healthy |
| temporal-schema | none | Exits 0 | `no` | postgres healthy |
| temporal | Process check | Cluster health check using the pinned release's own tool (identify in SPK-02) | `unless-stopped` | postgres healthy, `temporal-schema` completed successfully |
| api | `GET /health/live` (process only) | `GET /health/ready`: application database reachable and schema version compatible. Nothing else. No secrets in output. The API never calls Temporal, so Temporal state is not part of its readiness | `unless-stopped` | migrate completed successfully, postgres healthy |
| relay | Internal heartbeat or process check | Application database reachable (outbox) and Temporal reachable | `unless-stopped` | migrate completed, temporal healthy |
| worker | Process check | Connected to Temporal and the application database, privacy components loaded: the configured spaCy model is an installed package, otherwise not ready (fail closed, D-A05) | `unless-stopped` | migrate completed, temporal healthy. NOT gateway (D-A10) |
| gateway | Process check | Schema loaded and configuration parsed. Reports `model_available=false` when no provider key is configured and stays live and ready. A readiness check MUST NOT spend provider tokens | `unless-stopped` | none |
| egress-proxy | Process check | Accepts proxy connections | `unless-stopped` | none |
| dex | Process check | Serves its discovery document and key set | `unless-stopped` | none |
| caddy | Process check | Upstream api ready | `unless-stopped` | api healthy |
| otel-collector | Process check | Health endpoint if the image provides one | `unless-stopped` | none |
| example-tickets, example-postgres, example-mcp | Process check | Service ready | `no` in test, `unless-stopped` in demo | none |

Rules:

- Health checks use `depends_on` with health and completion conditions. Compose v5.7.0 on the host supports the Compose Specification, but support for each condition MUST be confirmed in SPK-08 step 1 before the file relies on it.
- A readiness failure MUST NOT be hidden by a restart loop. Repeated restarts MUST be visible in the Operations view and in `docker inspect` counts (SPK-08).
- The worker treats the gateway as a runtime dependency with a circuit breaker. When no provider key is configured, model activities fail with the typed failure `MODEL_UNAVAILABLE`, never with fake output, and deterministic steps keep running. The clean-clone smoke job (T26) has no provider key and MUST still reach all services ready, run the deterministic steps and report the model steps as SKIPPED with that typed reason.
- When Temporal is down the API stays ready and run reads, the approvals inbox and SSE keep working from the Run Store, while the outbox accumulates commands (HLD section 9).
- Graceful shutdown: `stop_grace_period` is set so workers can finish or hand back work (NFR-38).
- `restart: always` MUST NOT be used for the migration or the schema job.
## 6. Migrations as a one-shot job

- Schema changes run only through the `migrate` service, with the migration role (owner). API and worker roles have no DDL rights (H§7, H§15).
- Start order: postgres healthy, then `migrate` and `temporal-schema` complete successfully (`service_completed_successfully`), then temporal starts, then api, relay and worker start.
- Version compatibility: each application release declares the schema versions it supports. The API readiness check fails if the schema is outside that range. Rolling or mixed-version operation requires expand and contract migrations.
- Backup before destructive changes (DEP-RB-03 step set). Destructive migrations (drop, rewrite) need a recorded backup identifier in the release record.
- Roll forward is the default. Backout is a documented procedure per release: restore from backup (with reconciliation) or a prepared down migration that was tested (SPK-03 shows upgrade and downgrade on a sample).
- Temporal schema setup is the separate one-shot `temporal-schema` service, using the pinned `temporalio/admin-tools` image with its own credentials for the `temporal` and `temporal_visibility` databases (identify the exact tool invocation in SPK-02). The application `migrate` job has no Temporal database credentials, and `docker compose config` MUST show none mounted into it.
- A migration job failure leaves the application services unstarted. It MUST NOT be retried in a loop.

## 7. Containers and image build

| Requirement | Detail |
|---|---|
| Non-root | Each application image sets a non-root user. Official third-party images run as non-root where the image supports it. Where an image requires root for init, document the exception in the release notes ("where feasible", H§15) |
| Least privilege | `cap_drop: [ALL]`, `no-new-privileges`, read-only root filesystem with explicit writable paths. Add a capability only with a recorded reason |
| No runtime installs | No package installation at runtime and no model download at runtime. The configured spaCy model is installed at image build as a pinned package, and the worker fails readiness if it is absent (TRD-16, D-A05). No arbitrary code from a workflow manifest (H§8). T02 checks that no unchosen spaCy model is in the image and that the worker makes no outbound connection to package hosts at startup |
| Pinned images | Base and third-party images pinned by tag, with digests for release images (H§9, TRD-01) |
| Build contexts | One image per service. The backend services are separate build targets (`backend-api`, `backend-relay`, `backend-worker`, `backend-migrate`) of one Dockerfile, each installing only its own dependency group (V1-05).  The backend (including its frontend build stage) and reasoning-worker contexts MUST exclude `tests/`, `evals/`, `examples/`, `docs/`, `spikes/`, `.git`, `.kiro`, `.env*` and local artifacts, enforced by `.dockerignore` files and checked in CI (T02) |
| Image content check | CI lists the image filesystem and fails if test, eval, example or fixture paths exist (T02) |
| Example image | Built from `examples/` in the demo and test profiles only. Never pushed under a production tag |
| Multi-stage builds | Build tools stay out of the final image |
| Supply chain | Lockfiles for the build, SBOM per image, image vulnerability scan, no secrets in layers (T28) |
| Frontend | The api image serves the static assets (H§2, A1-21). A multi-stage build (or a Compose additional build context) copies `frontend/dist` into the api image. The frontend build stage contains no secrets. T02 lists the api image filesystem and finds `dist` assets and no `frontend/src`, tests or `node_modules` |
| Image contents by service | `presidio_analyzer` and `spacy` are present only in the `backend-worker` image and are not importable from the API entry point (T01, T02). The example MCP server binary and the example services are not in any production image (INV-20, T02) |
| Base images | The gateway image uses a Node base image at 22.19.0 or later (the `@earendil-works/pi-ai` 1.7.0 engines bound, see [TRD.md](TRD.md)) |
| Line endings | A `.gitattributes` rule forces LF for shell scripts and Dockerfiles (TRD-17), so a Windows checkout does not break Linux containers. File-adapter symlink and traversal tests run inside Linux containers or on CI, not against Windows bind mounts |

## 8. Deployment diagrams per profile

### 8.1 dev

```mermaid
flowchart LR
  DEV["Developer browser, 127.0.0.1"] --> API["api"]
  DEV -. "OIDC" .-> DEX["dex"]
  API --> PG[("postgres: 3 databases")]
  API -. "JWKS" .-> DEX
  WK["worker: 5 task queues"] --> TS["temporal"]
  REL["relay"] --> TS
  TS --> PG
  TSC["temporal-schema, one-shot"] --> PG
  REL --> PG
  WK --> PG
  WK --> RW["gateway"]
  RW --> EP["egress-proxy"]
  EP -->|"model endpoint only"| MP["Model provider"]
  WK --> EX["example-tickets (optional)"]
  MIG["migrate, one-shot"] --> PG
```

### 8.2 test

```mermaid
flowchart LR
  CI["CI job or test runner"] --> API["api"]
  API --> PG[("ephemeral postgres")]
  WK["worker"] --> TS["temporal"]
  REL["relay"] --> TS
  TS --> PG
  TSC["temporal-schema, one-shot"] --> PG
  WK --> PG
  WK --> EX["example-tickets"]
  WK --> EMCP["example-mcp"]
  EX --> EDB[("example-postgres")]
  PW["Playwright"] --> API
  RW["gateway"]
  WK --> RW
  RW -. "live provider only in the separate gated job, via egress-proxy" .-> MP["Model provider"]
```

### 8.3 demo

```mermaid
flowchart LR
  USER["Public browser"] -->|"HTTPS, after owner approval"| PX["caddy"]
  subgraph edge["edge"]
    PX
  end
  subgraph app["app, internal"]
    API["api + static assets"]
    DEX["dex"]
  end
  subgraph control["control, internal"]
    TS["temporal"]
    REL["relay"]
    WK["worker"]
  end
  subgraph data["data, internal"]
    PG[("postgres: 3 databases")]
  end
  subgraph minternal["model-internal, internal"]
    RW["gateway"]
    EP["egress-proxy"]
  end
  subgraph demo["demo, internal"]
    EX["example-tickets"]
    EDB[("example-postgres")]
    EMCP["example-mcp"]
  end
  PX --> API
  PX -->|"OIDC path"| DEX
  API --> PG
  API -. "JWKS" .-> DEX
  REL --> PG
  REL --> TS
  TS --> PG
  WK --> TS
  WK --> PG
  WK -->|"service token"| RW
  RW -->|"HTTPS_PROXY"| EP
  EP -->|"model-egress, only member"| MP["Model provider"]
  WK --> EX
  WK --> EDB
  WK --> EMCP
  EX --> EDB
  MIG["migrate and temporal-schema, one-shot"] --> PG
```

### 8.4 production (single-host Compose reference, not HA)

```mermaid
flowchart LR
  USER["Customer users"] -->|"HTTPS"| PX["TLS proxy or platform ingress"]
  PX --> API["api"]
  API --> PG[("postgres: 3 databases")]
  REL["relay"] --> TS["temporal, supported config"]
  WK["worker"] --> TS
  TS --> PG
  WK --> PG
  WK -->|"service token"| RW["gateway"]
  RW --> EP["egress-proxy"]
  EP --> MP["Model provider"]
  WK -->|"customer-configured connectors, allowlisting proxy is an open issue"| ES["Enterprise systems"]
  API -.-> IDP["Customer OIDC IdP"]
  OT["otel-collector"] --> BE["Customer observability backend"]
  MIG["migrate and temporal-schema, one-shot"] --> PG
```

The production diagram has no example services and no HA. A redundant topology (several instances of ingress, API, worker and model gateway, a supported Temporal multi-node deployment, HA PostgreSQL, failover drills) is LATER (H§2).
## 9. GitHub Actions workflow plan

The workflows are plans. No workflow file exists. Action versions are pinned by full commit SHA when written. No `gh` CLI is available on the planning host, so repository settings (branch protection, environments, secrets) are set through the GitHub web interface with owner approval.

### 9.1 Principles

- Default token permission: `contents: read` at workflow level. A job raises its own permission only when needed and names the reason (for example `security-events: write` to upload scan results, `packages: write` only in a release job on the protected branch).
- Pull requests from forks and any untrusted PR run with no secrets. The `pull_request` trigger is used. `pull_request_target` MUST NOT be used to check out or run PR code. Workflows run with untrusted PR code never receive repository, environment or provider secrets.
- The live provider evaluation runs in a separate workflow, triggered by `workflow_dispatch` and by pushes to the protected branch only, in a protected environment that requires approval. It uses a separately configured test key and a spending ceiling approved by the owner. If the key is missing the job reports SKIPPED, which is not a pass (H§14).
- No paid API is needed for ordinary deterministic CI (H§14).
- Full-stack CI (`e2e.yml`, `smoke.yml`) runs on GitHub-hosted runners once the owner authorises the repository. Public repositories get 4 vCPU and 16 GB RAM on `ubuntu-latest` (reviewer lookup of the GitHub Actions documentation, 2 Dec 2026), which fits the stack that the 7.9 GB planning host cannot run next to other applications (D-A07). Local development uses a staged profile.
- The demo build MUST fail when the profile registers a write capability while any L2 gate test (T09, T12, T13, T14, T16, T17, T22) is not VERIFIED (D-A15, ADR-22). The check reads the traceability status and the profile configuration.
- Concurrency groups cancel superseded runs on the same ref, except for the release workflow.
- Third-party actions are limited, pinned by SHA, and reviewed. Dependabot or an equivalent update process proposes pin updates for human review.

### 9.2 Workflows, triggers and jobs

| Workflow | Trigger | Jobs | Permissions | Secrets |
|---|---|---|---|---|
| `ci.yml` | `pull_request`, `push` to main | `lint-type` (ruff, mypy, frontend lint and typecheck), `architecture` (import-linter, T01), `unit-property` (pytest unit, Hypothesis), `contract`, `migrations` (upgrade, downgrade, RLS tests from SPK-03 pattern on a service container), `integration` (testcontainers: real Postgres, Temporal, example services), `security-tests` (T06, T07, T09, T21, T22 with real dependencies, including the network checks of section 2 and an unauthenticated call to the gateway that must return 401), `frontend` (typecheck, Vitest, production build, compressed bundle size report against NFR-03), `openapi-types` (regenerate and diff, TRD-13) | `contents: read` | none |
| `e2e.yml` | `pull_request`, `push` to main | `e2e` (Compose test profile, Playwright against real API, traces and screenshots), `a11y` (keyboard and axe-style checks, T27) | `contents: read` | none |
| `supply-chain.yml` | `pull_request`, `push` to main, weekly `schedule` | `secret-scan` (working tree and full history, fail on finding), `dependency-scan` (Python and npm audit), `licence-check` (against THIRD_PARTY_NOTICES, T28), `sbom` (CycloneDX or SPDX per image and per lockfile), `image-build` (build production images with the exclusion contexts), `image-content-check` (T02: no tests, evals, examples, fixtures, fake adapters), `image-scan` (vulnerability scan, upload report) | `contents: read`; `security-events: write` only in the upload step if SARIF is used | none |
| `smoke.yml` | `push` to main, `workflow_dispatch`, nightly | `clean-clone-smoke` (T26): fresh checkout on a clean runner with no caches for the application layers, `docker compose --profile demo up --build`, wait for health and readiness, run the scripted real-browser journey, check that internal ports are unreachable from outside the network, run the network checks of section 2, tear down and upload logs without secrets | `contents: read` | none (uses generated test credentials). No provider key, so all services still reach ready and model-dependent steps report SKIPPED with the typed reason `MODEL_UNAVAILABLE` |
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

Tier (D-A15, ADR-22): `L1` Shadow, `L2` Governed write, `L3` Breadth, `P1`, `P2`. See [SRD.md](SRD.md) section 1.

| ID | Requirement | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| DEP-01 | The profiles `dev`, `test`, `demo` and `production` MUST exist and be documented with the properties in section 1. | H§15 | T26 | QA-SRE | L1 |
| DEP-02 | One documented command (`docker compose --profile demo up --build` or an equivalent verified command) MUST start the demo from a fresh clone with no manual hidden setup. | H§15, H§14 | T26 | QA-SRE | L1 |
| DEP-03 | The production profile MUST be documented separately, MUST contain no demo seed, no default credentials and no example services. | H§15, H§3 | T02, T26 | SECENG | L1 |
| DEP-04 | Only the proxy (or platform ingress) MAY be reachable from the public network. Temporal, PostgreSQL, the Pi gateway, the egress proxy, the collector, the example services and the example MCP server MUST NOT be exposed. | H§2, H§15 | T26, T28 | SECENG | L1 |
| DEP-05 | Internal services MUST authenticate with scoped credentials. A private network MUST NOT be the only control. The worker MUST call the gateway with a short-lived service token (HS256, audience `pi-gateway`, 60 s expiry, operation claim), and a call without it MUST return 401. Temporal MUST be reachable only on the internal `control` network by the worker and relay (D-A09). | H§9 | T22 | SECENG | L1 |
| DEP-06 | The Pi gateway MUST reach only its configured model endpoint, through the egress proxy, and MUST NOT reach the database, Temporal, connectors or arbitrary URLs. The gateway, workers and databases MUST NOT join any network with external connectivity. Only the egress proxy joins `model-egress` (D-A01). | H§9 | T07, T21 | SECENG | L1 |
| DEP-07 | Secrets MUST be injected by the deployment (secret files or store), scoped per service, and MUST NOT be in the repository, `.kiro`, images, logs or screenshots. `.env.example` has placeholders only. | H§0, H§14, H§15 | T28 | SECENG | L1 |
| DEP-08 | Official, supported Temporal and PostgreSQL images MUST be pinned. A development-only server configuration MUST NOT be described as production or HA. | H§15 | T26 | RUNTIME | L1 |
| DEP-09 | Migrations MUST run once through an explicit one-shot job, with a version-compatible application, and backup before destructive changes. A roll-forward and a backout strategy MUST be documented per release. | H§15 | T25, T26 | RUNTIME | L1 |
| DEP-10 | Persistent volumes, resource caps, readiness checks, health dependencies and restart policies MUST be set per service. Resource caps MUST come from SPK-08 measurement, and the sum of memory limits MUST fit the Docker VM allocation minus a stated reserve. | H§15 | T26 | RUNTIME | L1 |
| DEP-11 | Containers MUST be non-root where feasible, with minimal filesystem and capability privileges. Exceptions MUST be documented. | H§15 | T28 | SECENG | L3 |
| DEP-12 | Production image build contexts MUST exclude tests, eval datasets and examples. CI MUST scan image contents. | H§3, H§14 | T02 | SECENG | L1 |
| DEP-13 | Demo, dev and test environments MUST use distinct credentials, database names and networks. | H§3 | T02, T28 | SECENG | L1 |
| DEP-14 | Workers MUST be versioned. Replay tests MUST run before upgrades. Workers MUST drain gracefully for incompatible workflow definitions (DEP-RB-04). | H§7, H§15 | T05 | RUNTIME | L2 |
| DEP-15 | The demo MUST be isolated, MUST have restricted capabilities and quotas, MUST be protected from arbitrary writes and abuse, and MUST have a documented reset procedure. | H§15, H§12 | T26 | QA-SRE | L3 |
| DEP-16 | The CI plan in section 9 MUST be implemented with least-privilege permissions, no secrets for untrusted PRs, caches, artifacts, SBOM, secret scan, image scan and clean-clone smoke. | H§14, H§9 | T26, T28 | QA-SRE | L1 |
| DEP-17 | Live provider evaluation MUST be a separate gated job. A skipped live job MUST NOT count as pass. | H§14 | T26 | QA-SRE | L1 |
| DEP-18 | Full-stack RAM, CPU and disk MUST be measured (SPK-08) before the stack is claimed to run on a host or published. A partial run MUST be made in phase 0 (D-A07). | H§15 | T26 | QA-SRE | L1 |
| DEP-19 | A live demo URL MUST NOT be a fake or placeholder. If no hosting option is feasible the documentation MUST say so. | H§15 | T26 | QA-SRE | L3 |
| DEP-20 | Any public exposure, account creation or spend MUST have recorded owner approval beforehand. | H§15, H§16 | review | ARCH | L1 |
| DEP-21 | Backups of the application database and the Temporal databases MUST exist, be encrypted, and be restored in a drill that includes reconciliation of external intents, in reconcile-only mode with write dispatch disabled, before resume. | H§13, H§15 | T25 | QA-SRE | L2 |
| DEP-22 | The operational guide MUST list capacity, alert thresholds, logs, health, backup retention and known limitations. Thresholds not measured MUST be marked "to be set after measurement". | H§15 | review | QA-SRE | L3 |
| DEP-23 | Graceful shutdown and a bounded stop grace period MUST be configured for api, relay and worker. | H§15 | T05 | RUNTIME | L1 |
| DEP-24 | No document or UI MAY claim full failover before it is tested. | H§15 | T25 | ARCH | L3 |
| DEP-25 | Demo accounts for operator, reviewer and admin MUST be distinct and created through the admin script from an env-provided Dex config (bcrypt hashes, no default passwords in the repository). Judge credentials stay in the private submission form. | H§9, H§15 | T22, T28 | SECENG | L1 |
| DEP-26 | Liveness MUST check only the process. API readiness MUST check only the application database. Worker readiness MUST check Temporal and the database and fail closed when the spaCy model is absent. The gateway MUST stay live with `model_available=false` when no provider key is configured, and the worker MUST NOT depend on gateway readiness to start. A missing key MUST surface as `MODEL_UNAVAILABLE` and never as fake output (D-A10). | H§14, H§15 | T19, T26 | RUNTIME | L1 |
| DEP-27 | There MUST be no reconciler container. Reconciliation and the periodic sweep run as Temporal workflows on the worker, the relay is delivery only, and the API never calls Temporal, runs adapters or holds connector credentials (D-A02, D-A03). | H§7, H§9 | T01, T15, T21 | ARCH | L1 |
| DEP-28 | Connector secrets MUST be provisioned as files in a read-only mounted secrets directory resolved just in time through the `SecretResolver` port, with separate read and write references. A new reference MUST work without a worker restart, and a missing reference MUST fail with a typed error and no partial dispatch (D-A11). | H§9 | T08, T28 | SECENG | L1 |
| DEP-29 | Temporal schema setup MUST be a separate one-shot `temporal-schema` job with its own credentials. The application `migrate` job MUST NOT hold Temporal database credentials, and `temporal` MUST start only after the job exits 0. | H§15, H§9 | T26, T28 | RUNTIME | L1 |
| DEP-30 | A deployment profile MUST NOT register a write capability descriptor until the L2 gate tests (T09, T12, T13, T14, T16, T17, T22) are VERIFIED. The demo build MUST fail if it does (D-A15, ADR-22). | H§1, H§0 | T26 | ARCH | L1 |

## 11. Hosting feasibility (no paid spend)

No hosting option is chosen. The choice depends on SPK-08. Both options below need owner approval before anything is exposed. Kiro credits are not a model inference or hosting entitlement (H§15). There is no model provider key on the planning host (see [TRD.md](TRD.md) SPK-07).

| Option | Description | Strengths | Limits and risks | Checks before approval |
|---|---|---|---|---|
| A. Local self-host with safe public ingress | Run the demo profile on the owner's machine. Expose only the proxy through an outbound tunnel service or port forwarding with TLS | No hosting fee. Full control of memory and volumes | The host has 7.9 GB RAM, about 0.37 GB free at the Round A re-check and a Docker VM allocation of about 3.9 GB. The machine must stay on and awake through judging (H§18). Exposes a home or work network edge, which needs an explicit risk statement. Tunnel services have their own terms and may need an account. Dynamic address changes | SPK-08 partial and full results with headroom against the Docker VM allocation. Tunnel or ingress terms read and recorded (URL and date). Owner approval. Only the proxy exposed. Rate limits and demo quotas on. TLS valid. No Temporal, Postgres or gateway reachable (checked from outside) |
| B. Verified free tier of a hosting provider | Run the demo profile or a reduced one on a provider's free infrastructure | Always-on potential. No local exposure | Free tiers commonly limit memory, CPU, sleep after idle, ephemeral storage, outbound traffic and container counts. The stack may not fit (TRD section 8 estimate). Terms can change. Needs an account and possibly a payment method, which needs owner approval. This document does not assert any provider's current limits | The provider's current published limits and terms read at the time (URL, date). SPK-08 numbers compared to the limits. Check sleeping, ephemeral storage, TLS, demo lifetime through judging, data location. Owner approval. A dry run with synthetic data only |
| C. No live URL | Provide a recorded demo and reproducible setup | No exposure risk | Does not meet H§18's functional application URL expectation | Report the blocker to the owner. Never present a fake URL (H§15) |

Decision rule (proposal): select A or B only if SPK-08 passes on that platform with the demo profile and the owner approves in writing. The phase-0 SPK-08 partial run (Postgres, Temporal, API, worker with Presidio, gateway, idle) drives the first decision, and the full run confirms it. Otherwise C, and report the blocker. Hosting trial MUST start in phase 0 and not on the last day (H§16). Full-stack CI runs on GitHub-hosted runners (16 GB RAM for public repositories) once the owner authorises the repository (D-A07). That is a CI option, not a demo host.

Public demo protections (H§12, H§15): separate operator and reviewer accounts, prevalidated scoped resources only, no arbitrary external writes, no policy or destination configuration by a public user, strict quotas, rate limits at the proxy, a restricted detailed health endpoint, synthetic data only, a reset procedure (DEP-RB-02) and judges' credentials supplied only through the private submission form.

## 12. Runbooks

Runbooks are procedures to follow, written before any have been run. Each MUST be exercised at least once and its result recorded under `docs/evidence/` before it is called verified. Placeholders in angle brackets are filled from the deployment, never from this document. Commands are illustrative and MUST be confirmed with the installed tools' help output.

### DEP-RB-01 First-time setup

Purpose: bring up a profile from a fresh clone (DEP-02, T26).

1. Check the host: Docker running, enough free memory (SPK-08 step 1 commands), free disk.
   ```powershell
   docker version
   docker compose version
   docker info
   Get-CimInstance Win32_OperatingSystem | Select-Object FreePhysicalMemory
   ```
   Record the Docker VM memory allocation from `docker info`. Container memory limits are set against it, not against host RAM.
2. Clone the repository. Do not copy `.env` files from another machine. Confirm the checkout keeps LF line endings for shell scripts and Dockerfiles (`.gitattributes`, TRD-17).
3. Create the secrets for the chosen profile outside the repository, one file per secret, readable only by the deploying user. Start from `.env.example` for names. Generate random values with the platform's secure generator. Never print them.
4. For the dev and demo profiles, run the admin script that creates the Dex user config with separate operator, reviewer and admin accounts (DEP-25). The script writes bcrypt hashes to a file outside the repository. No password is stored in the repository.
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

1. Use the dedicated backup role (`rf_backup`, DATA-ROL-01 in [DATA_MODEL.md](DATA_MODEL.md)): read-only plus `BYPASSRLS`. `pg_dump` sets row security off by default and errors on tables with forced row-level security for a role that cannot bypass it. Adding `--enable-row-security` would instead dump zero rows, because no tenant is set, so a dump MUST be followed by the per-tenant row-count check in step 4. Do not use the owner or application role.
2. Quiesce for a consistent pair: stop admission at the proxy or put the API in a maintenance mode, stop the `relay`, and let in-flight activities finish or stop the `worker` after a bounded drain. This shortens, but does not remove, divergence from external systems.
3. Dump the application database, then the Temporal persistence and visibility databases, in a single window, and record the start and end times and the outbox and event sequence watermarks at that time:
   ```powershell
   docker compose exec postgres pg_dump --format=custom --username=<backup_role> --dbname=<app_db> --file=/backup/app_<timestamp>.dump
   docker compose exec postgres pg_dump --format=custom --username=<backup_role> --dbname=<temporal_db> --file=/backup/temporal_<timestamp>.dump
   docker compose exec postgres pg_dump --format=custom --username=<backup_role> --dbname=<temporal_visibility_db> --file=/backup/temporal_vis_<timestamp>.dump
   ```
   Credentials come from secret files, not from the command line history.
4. Record a checksum for each file, the application release version, the Temporal server version, the schema versions and the per-tenant row counts of the application dump in a manifest next to the backups. Write the dump files to the `backup` volume (or a host path outside the repository), not to the container filesystem.
5. Encrypt the backups and copy them off the host to storage that is not on the same disk (DEP-21, RET-09). Record where.
6. Restart the services that were stopped. Reopen admission.
7. Backup retention and expiry follow the retention policy (RET-08). Document that erased data remains in backups until expiry.

Restore procedure:

1. Stop all application services (api, relay, worker, gateway). Keep the proxy in maintenance mode. Keep the databases up.
2. Restore into fresh, empty databases (or after taking a fresh backup of the damaged state for forensics). Never restore over the only copy.
   ```powershell
   docker compose exec postgres pg_restore --clean --if-exists --username=<restore_role> --dbname=<app_db> /backup/app_<timestamp>.dump
   ```
   Do the same for the Temporal databases. Recreate roles and grants from the migration tooling, not from the dump alone, and check RLS is enabled and forced. Compare the per-tenant row counts with the manifest.
3. Check schema versions against the manifest and start only the `migrate` job (and `temporal-schema` if the Temporal release requires it) if the release version requires it.
4. Do NOT start the relay, the API or a full worker yet. Reconcile first, in reconcile-only mode:
   - Start `temporal`, then one `worker` configured to serve only the `rf-workflow` and `rf-read` task queues. The `rf-write` and `rf-model` queues have no worker, so no write or model activity can run. A restored workflow that reaches one waits there. `relay` and `api` stay stopped and admission stays closed. The `ReconciliationWorkflow` runs on this worker and uses only read capabilities and read secret references. The configuration switch is defined in the LLD, and SPK-02 and T25 confirm that no write adapter call is possible in this mode.
   - a. Erasure (RET-10): replaying the erasure log automatically is P1. For P0, re-run the documented erasure procedure manually for erasure requests recorded after the backup time, and record this. Until then data erased after the backup can reappear. This is a documented limitation.
   - b. List every action intent in a non-final state (`INTENT_RECORDED`, `DISPATCHING`, `OUTCOME_UNKNOWN`) and every run in `NEEDS_RECONCILIATION` or with an open dispatch claim.
   - c. For each, read the actual external state through the independent read capability (the verification capability declared in the write capability descriptor) and record verified success, verified no effect, or leave it unresolved and quarantined. Do not mark success without evidence (INV-12). Do not retry a non-idempotent unknown write automatically (INV-13). A manual attestation never completes a run (D-A23).
   - d. Compare application run state against Temporal workflow state. Runs that exist in the application database but not in Temporal, or the reverse, are listed for the reconciliation workflow to resolve under bounded supervision.
   - e. Verify policy versions, activation fingerprints and revocation epoch are current. Revoke activations that no longer match. Check the event projection against persisted events and rebuild if needed.
   - f. Check that outbox rows already delivered before the backup are not delivered a second time without dedupe (command ID dedupe is the protection, T15).
   - g. Record the reconciliation report. Do not continue before it exists.
5. Start the remaining services in this order: relay, then the worker with all five task queues (writes and model calls enabled), then gateway, then api, then caddy. Keep admission closed until health and a smoke journey pass.
6. Reopen admission. Record the restore time, the data loss window (between the backup time and the failure time), the reconciliation results and the unresolved items.
Verification: T25 exercises this on a disposable stack. It restores a backup taken with an intent in DISPATCHING and asserts that the write adapter call counter stays zero until the reconciliation report is recorded and step 5 starts the full worker. The restore drill result is the only basis for any RTO or RPO statement (NFR-16). No RTO or RPO is claimed here.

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
   - Runs not progressing: Temporal reachable, worker up, task queue backlog, outbox delivery lag, relay running and the reconciliation Schedule firing on time.
   - Model failures: provider status, rate limits, circuit breaker state, budget exhaustion.
   - Connector failures: adapter circuit state, credential or network change, schema drift (activation stale).
   - Unknown outcomes: list `NEEDS_RECONCILIATION` actions and their age.
   - Audit write failures: writes are blocked by design. Fix the database path, not the audit.
   - Telemetry gaps: collector status. This does not affect business truth.
4. Never force an unknown outcome to success. Use authenticated reconcile actions with evidence, or manual attestation recorded as such (H§9).
5. Do not paste secrets, prompts or raw data into incident notes. Use IDs.
6. Record timeline, actions, decision and follow-ups. Capture which runs were affected using IDs from the audit view.
7. After recovery, trigger one reconciliation sweep (the `ReconciliationWorkflow` through its Temporal Schedule) and check the count of unresolved effects returns to a known value.

Alert thresholds are "to be set after measurement" (DEP-22).

### DEP-RB-06 Secret rotation

Purpose: replace a credential with no secret value printed or committed (H§9, T28).

Applies to: database role passwords (application, migration, backup, Temporal, example), model provider key, IdP client secret and the Dex user config, the gateway service token signing secret, other service-to-service credentials, session and CSRF signing keys, connector credentials (by secret reference version), TLS material.

1. Identify the secret and every consumer (the secret inventory is kept as names and consumers only, never values).
2. Create the new secret value in the deployment's secret store or secret file location with a new version. Generate with a secure generator. Do not display it.
3. Where the credential lives in a system (database role, IdP, provider), add the new credential first when the system allows two at once, or schedule a short restart window if it does not.
   - Database role: change the role password in the database with an administrative session, then update the secret file.
   - Connector: add a new secret file version to the secrets directory, update the connector configuration as a new revision (read and write references are separate, D-A11). Reconfiguration creates a new revision and may invalidate the activation (H§8, H§12). Revalidate before enabling writes.
   - Signing keys: support overlap for validation of old tokens until they expire, where the design allows.
4. Roll the consuming services one at a time. Check readiness after each.
5. Verify: a successful authenticated operation with the new secret, and a failed authentication with the old one after revocation.
6. Revoke the old secret and remove it from the store. Record the rotation in the audit log with the secret name, version reference and operator, never the value.
7. If the secret may have leaked: rotate immediately, treat the exposure as an incident (DEP-RB-05), scan logs, Git history, `.kiro` and artifacts for the old value, and invalidate sessions.
8. Schedule the next rotation. The rotation period is a customer policy value that is not set here.

## 13. Open issues for review

Closed in Round A (kept for traceability):

- Service-to-service authentication mechanism and Pi gateway egress allowlisting: closed by D-A09 (service token, internal `control` network, ADR-20) and D-A01 (Squid egress proxy, ADR-16) for the model path.
- The proxy product, the egress proxy and the demo identity provider were not named in any ADR: closed by D-A09 (Caddy), D-A01 (Squid) and D-A08 (Dex, ADR-19).
- Hosting feasibility could not be assessed before SPK-08 ran: narrowed by D-A07. SPK-08 partial runs in phase 0 and drives the first decision. Final hosting choice still needs the owner.
- Whether the Temporal schema setup step exists: closed by A1-11 (`temporal-schema` job).
- Who serves static assets: closed by A1-21 (the api image).
- Restore runbook ordering: closed by A1-16 (reconcile-only mode in DEP-RB-03).

Open:

1. H§15 names profiles `dev`, `test`, `demo` and `production`, and gives the command `docker compose --profile demo up --build`. It is not stated whether `test` and `dev` are Compose profiles, separate files, or whether `test` means Compose at all (H§14 uses testcontainers for integration). This document supports both. Needs a decision.
2. H§15 says "no root containers where feasible". Official Temporal, PostgreSQL, Caddy, Squid and Dex images may need exceptions. Exceptions need recording. Not verified.
3. Allowlisted egress for production connector destinations and for the production IdP JWKS fetch has no mechanism yet (A1-01 item 3). D-A01 covers the model path only. Needs an ADR before a production profile is claimed. Production mTLS for Temporal is documented, not claimed (D-A09).
4. H§13 requires encrypted, tested backups. A backup-encryption mechanism and key management (and who holds the key off-host) is not specified. H§9 permits an unencrypted demo at-rest with a label. DEP-21 requires encrypted backups in every profile.
5. H§15 requires a "documented demo reset procedure" but the demo's seed data and scoped resources are not defined. DEP-RB-02 assumes tooling that does not exist.
6. The planning host has a stopped Docker daemon, a Docker VM allocation of about 3.9 GB, 0.37 GB free RAM at the re-check and no provider key. The model provider key is escalated to the owner (A3-04, A1-10) and blocks SPK-01, SPK-07 and the live T04 and T08. Raising the WSL 2 memory limit is an optional owner decision (A1-06). No hosting option is recommended here.
7. H§15 expects "version workers and replay tests before upgrades". Which Temporal versioning mechanism to use is not decided. DEP-RB-04 defers it to SPK-02.
8. No handoff text defines RTO, RPO, backup frequency or backup retention. They are customer decisions (H§15). The demo defaults need an owner decision.
9. H§14 requires "image scan" and "SBOM" but names no tools. Tools are selected at implementation. Candidate tools are not verified here.
10. H§15 "Persisted approval waits release workers" and H§7 "no HA claim": the quiesce step in DEP-RB-03 shortens but does not remove divergence between the application database, Temporal and the outside world. No handoff text defines a stronger consistency method (for example a coordinated snapshot). Reconciliation is the only stated control.
11. TLS certificate source for the demo and production (issued by whom, renewal, HSTS preload decision) is not specified. H§9 requires TLS and HSTS. Caddy is chosen (D-A09), the certificate source is not.
## 14. Cross-references

- [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md): H§2 (topology), H§3 (layout, build contexts), H§7 (migrations, recovery), H§9 (secrets, isolation), H§12 (demo restrictions), H§13 (backups), H§14 (CI), H§15 (profiles, operations), H§16 (phase 0), H§18 (demo).
- [README.md](README.md): INV-11, INV-12, INV-13, INV-19, INV-20, SPK table.
- [SRD.md](SRD.md): NFR-14..17 (availability, RTO, RPO), NFR-19, NFR-38, RET-08..RET-10.
- [TRD.md](TRD.md): SPK-02, SPK-03, SPK-06, SPK-08, RAM estimate, reduction options.
- [HLD.md](HLD.md): components, trust boundaries, failure domains.
- [LLD.md](LLD.md): outbox, reconciliation workflows, recovery protocol.
- [DATA_MODEL.md](DATA_MODEL.md): roles and grants (migration, application, backup).
- [SECURITY.md](SECURITY.md): service authentication, egress, secret handling.
- [TEST_STRATEGY.md](TEST_STRATEGY.md): T02, T24, T25, T26, T28 and the CI gates.
- [ADR.md](ADR.md): ADR-10, ADR-15 (constrained topology), ADR-16 (egress proxy), ADR-17 (Temporal-only control flow), ADR-18 (Presidio model), ADR-19 (Dex), ADR-20 (service authentication, Caddy).
- [reviews/round-A/RESOLUTION.md](reviews/round-A/RESOLUTION.md): D-A01..D-A23.
