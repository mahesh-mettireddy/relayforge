# Zero-cost hosting feasibility (FEAT-003c)

Date: 2026-12-02. Extends [DEPLOYMENT_OPTIONS.md](DEPLOYMENT_OPTIONS.md), which compares Render, Fly.io, Google Cloud and Codespaces. This document adds the stack's measured limits, image architecture support and a criteria table for Oracle Always Free and a self-hosted machine.

**Honest status: no account capacity could be verified from the sandbox.** No cloud account exists or was created, no instance was requested, and the sandbox has no Docker or Podman. Every statement about Oracle capacity is from public documentation and says nothing about whether the owner's tenancy can obtain an instance. **Compose on a self-hosted machine is the fallback** and the only option whose requirements are fully known today.

## Stack requirements (from `deploy/compose/compose.yml`)

The limits are provisional caps, not measurements (SPK-08 in [PERFORMANCE_PLAN.md](PERFORMANCE_PLAN.md) measures real use).

| Item | Value |
|---|---|
| Long-running services | postgres 512m, temporal 768m, worker 768m, gateway 256m, api 256m, relay 256m, egress-proxy 128m, dex 128m, caddy 128m, frontend 64m. Sum 3264 MB |
| One-shot jobs | temporal-schema 128m, temporal-namespace 128m, migrate 256m (run before the others) |
| CPU caps | sum of `cpus` for long-running services is 5.75 (caps, not reservations) |
| Storage | PostgreSQL volume, Temporal state in PostgreSQL, backups, image layers (spaCy model and worker extras make the worker image large) |
| Other | Docker Engine with Compose v2, `depends_on: service_completed_successfully`, a private network, public exposure of Caddy only |

## Image architecture support

Checked on 2026-12-02 against the registry manifest lists (anonymous pull token, `GET /v2/<repo>/manifests/<tag>`, platforms of the index). Images pinned by tag in `deploy/`.

| Image | linux/amd64 | linux/arm64 |
|---|---|---|
| `caddy:2.9.1` | yes | yes |
| `ghcr.io/dexidp/dex:v2.41.1` | yes | yes |
| `nginxinc/nginx-unprivileged:1.27.3-alpine` | yes | yes |
| `node:22.19.0-alpine3.22` | yes | yes |
| `node:22.19.0-bookworm-slim` | yes | yes |
| `postgres:16.6-bookworm` | yes | yes |
| `postgres:16.9` (CI) | yes | yes |
| `python:3.12-slim-bookworm` | yes | yes |
| `temporalio/server:1.26.2` | yes | yes |
| `temporalio/admin-tools:1.26.2` | yes | yes |
| `ubuntu/squid:6.6-24.04_edge` | yes | yes |

Every pinned base image publishes arm64. Not verified: (1) the locally built images (`relayforge-api`, `-worker`, `-gateway`, `-relay`, `-caddy`, `-frontend`) have never been built for arm64, because CI runs on x86_64 and the sandbox cannot build; (2) arm64 wheels for the Python dependencies, notably the hash-pinned spaCy model and `--extra worker` packages. If a wheel is missing, pip falls back to a source build that may fail or take long; (3) any digest pins would need a manifest-list digest, not a per-platform one, to stay portable.

## Oracle Cloud Always Free

Source: [Always Free resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm), fetched 2026-12-02.

| Criterion | Evidence from the page | Fit |
|---|---|---|
| CPU | A1 Flex: first 1,500 OCPU hours and 9,000 GB hours per month, "equivalent to 2 OCPUs and 12 GB" for Always Free tenancies. Micro AMD: up to two VMs (the page does not give their size) | 2 OCPUs is below the 5.75 CPU sum of caps. Caps are ceilings, so it can run if real use is low. Unverified |
| RAM | 12 GB on A1 | 3264 MB of caps plus the OS fits on paper |
| Storage | 200 GB block volume total, 47 GB minimum boot volume per instance | Enough for the database and a local backup copy. A backup on the same volume is not a backup |
| Docker | Not stated. The user installs Docker Engine on an Ubuntu or Oracle Linux image | Possible. Not tested |
| arm64 or x86 | A1 is arm64, Micro is x86_64 | Base images support both. Built images untested on arm64 |
| HTTPS | A public IPv4 address is optional per instance. Certificate issuance by Caddy needs inbound 80 and 443 in the VCN security list and a DNS name | Possible. Needs a domain. Not tested |
| Isolation | A VM per tenancy. Only Caddy should be exposed (DEP-04) | Good if the security list allows only 80, 443 and a restricted SSH |
| Durability | Page states idle Always Free instances may be reclaimed (7 days at 95th percentile CPU below 20%, network below 20%, and memory below 20% for A1) | **Blocker risk.** A demo idle between sessions can match this. Memory use may exceed 20% with this stack, which would keep the instance, but that is unmeasured |
| Backup | Block volume backups are not covered by the page read | Needs a copy off the instance. See [BACKUP_OFFHOST_COPY.md](BACKUP_OFFHOST_COPY.md) |
| Capacity | Page warns of "out of host capacity" errors in the home region and that the home region cannot be changed | **Unknown for the owner.** Cannot be tested from the sandbox |
| Account | Sign-up verification, payment method for identity checks, and region choice | **Unknown.** Owner action |

## Other options (summary, detail in DEPLOYMENT_OPTIONS.md)

Render free, Fly.io, Google Cloud Run and Codespaces do not fit a continuously running Temporal plus worker plus PostgreSQL stack, per the pages cited there. Google's e2-micro memory was not stated on the page and is unknown. Fetched pages from 2026-12-02 were not re-read for this document except Oracle's.

## Self-hosted Compose (fallback)

| Criterion | Assessment |
|---|---|
| CPU, RAM | Any x86_64 or arm64 machine with 4 GB RAM free or more for the 3264 MB of caps plus the OS. 8 GB is safer until SPK-08 measures |
| Storage | 20 GB or more free plus space for backups |
| Docker | Docker Engine with Compose v2, same as CI |
| Images | All pinned bases support amd64. Local x86_64 is the architecture CI already exercises |
| HTTPS | Caddy with a tunnel (option A in `docs/DEPLOYMENT.md`) or the machine's own domain. A tunnel adds a third party and needs its own review |
| Isolation | Expose only Caddy. The machine should not hold other secrets |
| Durability | Depends on the machine staying on. Power and network loss stop the demo |
| Backup | `scripts/ops` backup tooling with a copy to a second device |

## Blockers and owner actions

1. Open an Oracle account in the intended home region and try to create an A1 instance. Record the result (success, "out of host capacity", verification failure) under `docs/evidence/operational-readiness/`.
2. Run SPK-08 on the target to get real memory and CPU use, then compare with the caps and with the 20% idle threshold.
3. Build all images for arm64 (`docker buildx build --platform linux/arm64`) on a machine or in CI with QEMU, and run the stack suite. This is the only proof for the arm64 wheels.
4. Decide on a domain name and HTTPS path, and where the off-host backup copy goes.
5. Keep the self-hosted Compose path ready as the fallback, and option C (recorded demo) if neither is available.
