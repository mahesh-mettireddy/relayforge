# Judge testing guide

Time needed: about 10 minutes after the first build (the first `up.sh` builds images and takes several minutes).
All data is synthetic. The demo runs the Shadow tier only: it compares results and writes nothing to the legacy
systems. It makes no live model call. Details: [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).

## Prerequisites

- Linux on x86_64 or ARM64 with Docker Engine and the Compose v2 plugin, `python3` and `curl`.
- About 4 GiB RAM and 20 GiB disk (recommended, [HANDOVER.md](../HANDOVER.md) section 9). Port 8080 free on localhost.
- A browser on the same host, or an SSH tunnel: `ssh -L 8080:127.0.0.1:8080 user@host`.

## Start

```
git clone --branch integration/relayforge-candidate https://github.com/mahesh-mettireddy/relayforge.git
cd relayforge
scripts/demo/up.sh
scripts/demo/check.sh
```

`up.sh` prints the URL and the user names. `check.sh` must end with a successful operator login. If `up.sh` exits
with code 3, a provisioning step reported `NOT_AVAILABLE`; the stack still runs, and the output names the step.

## Log in

Open `http://localhost:8080`. Other addresses need HTTPS, because session cookies are Secure.
Users and passwords are in `.demo/demo-users.txt` (one line per role: role, email, user id, password). Use the
`operator` line. The `reviewer` and `auditor` lines show other roles. The file is mode 0600 and gitignored.

## Guided journey (about 5 minutes)

On **Overview** (`/`) find the card **Explore Financial Reconciliation**. Click its steps in order:

| Click | You land on | Look for |
|---|---|---|
| Open the connector | Forge Registry, `/connectors/<id>` | A read-only SQL connector, its validation result and a READ capability. No write capability exists |
| Open the contract | Workflow Studio, `/workflows/<id>` | The published reconciliation workflow |
| Open the run | Run Explorer, `/runs/<id>` | A completed Shadow run and its result against the legacy baseline, including the cases where they disagree (the legacy script ignores currency) |
| Open Mission Control | `/runs/<id>/mission` | The durable event timeline of the same run |
| Open Context Inspector | `/runs/<id>/context` | The context page of the run. The demo makes no model call, so expect little or no model input. Token counts are never shown as measured when they were not |
| Open Evaluation Lab | `/evaluations` | The evaluation run with verdict **INCONCLUSIVE** |
| Open Governance | `/governance` | No activation. The server refuses one: the demo evaluation is INCONCLUSIVE and the dataset has no recorded independent review |

## What to expect, and what is not there

- INCONCLUSIVE is the correct verdict here. Seven externally measured gates have no measurement attached in the demo,
  and an unmeasured gate never passes.
- No activation, no approval, no write to the ticket service and no model answer appear. Governed writes are behind
  the ADR-22 gate, which is closed in every profile of this release. A page that has nothing to show says so.
- Business-correctness figures come from a small synthetic dataset and measure the deterministic comparison only.

## Optional checks

- Tests and CI evidence: [HANDOVER.md](../HANDOVER.md) sections 4 and 5. The CI runs named there are public.
- Full walkthrough with API operations: [DEMO_WALKTHROUGH.md](DEMO_WALKTHROUGH.md).

## Stop and reset

```
scripts/demo/down.sh          # stop, keep data; up.sh resumes
scripts/demo/reset.sh --yes   # delete containers, volumes, secrets and users (irreversible)
```

Do not paste `.demo/demo-users.txt` into a form, a screenshot or a recording.
