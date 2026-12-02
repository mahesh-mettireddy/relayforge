# Deployment options research: zero-budget hosting (TASK-50)

Date of research: 2026-12-02. Method: each official page below was fetched on that date with `web_fetch` and read. Nothing was provisioned, no account was created and no payment method was used. Terms change, so every row must be read again before a decision. Entitlements that depend on the owner's account (region availability, eligibility, card verification, quota already used) are marked **unknown**.

Context: `docs/DEPLOYMENT.md` section 11 defines options A (local self-host with tunnel), B (verified free tier) and C (no live URL). This document only supplies the missing evidence for B.

## What the stack needs

The compose file lists these always-on services with provisional memory limits (`deploy/compose/compose.yml`, placeholders until TASK-13, so they are not measurements):

| Service | `mem_limit` |
|---|---|
| postgres | 512m |
| temporal | 768m |
| worker | 768m |
| gateway | 256m |
| api | 256m |
| relay | 256m |
| egress-proxy | 128m |
| dex | 128m |
| caddy | 128m |

Arithmetic: 3200 MB across 9 long-running containers, plus one-shot `temporal-schema` (128m) and `migrate` (256m). The stack also needs persistent storage for PostgreSQL, a private network between services, and the ability to run a one-shot job before the others (`depends_on` with `service_completed_successfully`). The `api`, `relay` and `worker` processes are not implemented yet, so the real footprint is unknown.

## Findings per provider

| Provider | Source (fetched 2026-12-02) | What the page states | Fit for the full stack |
|---|---|---|---|
| Render free tier | [render.com/docs/free](https://render.com/docs/free) | Free web services spin down after 15 minutes without inbound traffic, wake in about one minute, have an ephemeral filesystem, no persistent disks, no private network receiving, 750 free instance hours per workspace per month, no shell access, no one-off jobs. Free Postgres: one per workspace, 1 GB, expires 30 days after creation, no backups. | No. A Temporal server, a worker and a relay cannot be web services that sleep, and Temporal cannot receive private traffic. Postgres expires after 30 days. |
| Fly.io | [docs.fly.io/about/pricing](https://docs.fly.io/about/pricing) | The Free plan gives USD 1 of credit with no card and USD 5 of usage per month once a card is added, with limits such as up to 3 Machines. Smallest always-on Machine is listed at USD 2.19 per 30 days (256 MB). Volumes USD 0.15 per GB per month. Managed Postgres Developer plan USD 4 per month, up to 5 GB and 20 connections. Every organization except linked ones requires a card on file. | Not at zero cost. The page's own price list for 9 always-on Machines exceeds a USD 5 monthly credit (arithmetic: 9 x USD 2.19 = USD 19.71 at the smallest size, which is too small for Temporal or the worker). Needs a card, so owner approval. |
| Oracle Cloud Always Free | [docs.oracle.com Always Free resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm) | Up to two AMD micro VMs, plus Ampere A1 capacity equal to 2 OCPUs and 12 GB memory per Always Free tenancy, 200 GB block volume total, minimum boot volume 47 GB. Capacity errors ("out of host capacity") can occur. Idle Always Free instances may be reclaimed (7-day 95th percentile CPU, network and, for A1, memory below 20%). | Possible on paper: 12 GB is above the 3200 MB limit sum. Unknown: whether the owner can get a tenancy and A1 capacity in the home region, sign-up verification requirements, and whether a demo that is idle between judging sessions is reclaimed. The stack images must also be built for arm64, which is not tested (CI runs on x86_64). |
| Google Cloud Free Tier | [docs.cloud.google.com free-cloud-features](https://docs.cloud.google.com/free/docs/free-cloud-features) | One non-preemptible e2-micro VM per month in us-west1, us-central1 or us-east1, 30 GB-months standard persistent disk, 1 GB outbound per month from North America. Cloud Run: 2 million requests, 360,000 GB-seconds memory, 180,000 vCPU-seconds per month. Google may change the offering with 30 days notice. | No for the full stack. The e2-micro size is not stated on that page, so memory is **unknown** from this source. Cloud Run is request-based and does not fit Temporal. Needs a billing account. |
| GitHub Codespaces | [docs.github.com Codespaces billing](https://docs.github.com/en/billing/managing-billing-for-your-products/about-billing-for-github-codespaces) | Personal accounts on GitHub Free include 120 compute hours and 15 GB-month storage per month. Organization plans have no free quota. Usage stops when the quota is used and no payment method exists. | Not a public demo host. A Codespace is a development environment and stops when idle. It can serve a short, supervised dry run only. |

## Conclusion

No free tier read here can host the full stack as a continuously available public demo:

- Render and Google Cloud Run are request or sleep based and cannot run Temporal and a polling worker.
- Fly.io's free allowance is smaller than the price of the stack's own always-on machines, and it requires a card.
- Oracle Always Free has enough stated memory but its availability, reclamation of idle instances and arm64 support are unknown and unverified.
- GitHub Codespaces is not a hosting service.

Honest result: option B is **unproven** and, from the evidence above, only Oracle Always Free is a candidate worth a dry run. Option A (local self-host with a tunnel) is described in `docs/DEPLOYMENT.md` and has the host constraints recorded there. Option C (no live URL, recorded demo and reproducible setup) remains the fallback. The owner must decide. No claim is made that any option will carry any particular load or stay up for any period.

## Before any provider is used

1. Read the provider's page again and record URL and date.
2. Run the SPK-08 measurement ([PERFORMANCE_PLAN.md](PERFORMANCE_PLAN.md)) on the target and compare it with the limits.
3. Owner approval in writing, including any payment method.
4. Dry run with synthetic data only. Expose only the proxy (DEP-04).
5. Record the result under `docs/evidence/operational-readiness/`.

Runbooks that depend on the platform: [INSTALL](../runbooks/INSTALL.md), [STARTUP_HEALTH](../runbooks/STARTUP_HEALTH.md), [CAPACITY_LIMITS](../runbooks/CAPACITY_LIMITS.md).
