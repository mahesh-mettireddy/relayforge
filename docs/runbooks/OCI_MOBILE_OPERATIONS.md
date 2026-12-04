# Oracle ARM64 demo operations

This handoff targets the L1 Shadow demo. The host is private by default. An image
manifest with ARM64 entries establishes availability, and a successful native
ARM64 demo job establishes build and runtime compatibility at its tested SHA.
Public hosting also requires the applicable security and release checks.
Keep ports 80 and 443 closed while a HIGH finding remains unresolved.

Native ARM64 CI first passed on `d958272` and covered build, workspace
initialization, completed Shadow execution, authenticated health checks, backup
image build and reset. Use the corresponding native check for the exact SHA
you plan to deploy. [Native ARM64 CI](https://github.com/mahesh-mettireddy/relayforge/actions/runs/47331579610)

## Create and connect

In OCI, select an Always Free eligible `VM.Standard.A1.Flex` in an eligible
region. Select the Canonical Ubuntu 24.04 ARM64 image, **2 OCPUs, 12 GB RAM
and a 100 GB boot volume**. Confirm the console estimates zero cost before
creating the instance. If the shape is unavailable, leave the instance
uncreated and check capacity again later. Set ingress TCP 22 to the narrow
source CIDR you control. Use a key generated in OCI Cloud Shell or your mobile
SSH client, and give OCI only the public key. Keep the SSH private key on the
client. Verify the VM's SSH host fingerprint through the OCI console before
accepting it. Use the unprivileged Ubuntu login.

From OCI Cloud Shell or the mobile client, substitute the instance address:

```sh
ssh -o StrictHostKeyChecking=yes ubuntu@VM_ADDRESS
```

For first connection, add the independently verified host key to the client's
known-hosts file using the client's supported host-key setup.

## Bootstrap the private demo

Install the distribution packages. Use a dedicated demo VM. Membership of the
Docker group confers host-admin-equivalent access, so grant it only to the
dedicated deployment login. Sign out and reconnect after changing groups.

```sh
sudo apt-get update
sudo apt-get install -y docker.io docker-compose-v2 git curl python3
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"
```

Use the SHA from the successful native ARM and reviewed candidate checks. A
bootstrap that refuses the SHA is a stop condition. Review a newer candidate
and its checks before replacing the SHA.

```sh
git clone --branch integration/relayforge-candidate --single-branch \
  https://github.com/mahesh-mettireddy/relayforge.git
cd relayforge
sha=REPLACE_WITH_40_CHARACTER_REVIEWED_SHA
git checkout --detach "$sha"
bash scripts/deploy/oci/bootstrap.sh --sha "$sha" --check-only
bash scripts/deploy/oci/bootstrap.sh --sha "$sha"
```

Use local port forwarding in the mobile SSH client from device port 8080 to
the VM's `127.0.0.1:8080`. With OpenSSH the equivalent is:

```sh
ssh -N -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:8080:127.0.0.1:8080 ubuntu@VM_ADDRESS
```

Open `http://localhost:8080` on the device while the tunnel is connected.
Retrieve operator credentials inside the SSH session using
`less .demo/demo-users.txt`. Share only the approved scoped account through a
private password-sharing channel. Keep the provisioning identities private.
Cloud Shell can run commands when your phone has no local forwarding client.
A port bound inside Cloud Shell is not bound on the phone.

## Public HTTPS and hosted CI

Public hosting remains gated by security checks and owner approval of the exact
SHA. The host requires a stable DNS name you control, with an A record pointing
to the approved public address. No zero-cost DNS name or judge-accessible URL
has been verified for this deployment. Use an existing domain you control or
verify a provider's terms and ownership before relying on its hostname.

After approval, prepare a fresh install at the approved candidate SHA on
the dedicated demo VM. Install Caddy from the distribution and keep it
stopped until the approved config is in place. Set the DNS name you verified
in the console and validate the rendered TLS edge before using it:

```sh
(
set -eu
hostname=demo.your-domain.example
[[ "$hostname" =~ ^([a-z0-9]{1}([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$ ]]
rendered=$(mktemp)
trap 'rm -f "$rendered"' EXIT
sed "s/relayforge\.example\.invalid/$hostname/g" deploy/caddy/OCI.Caddyfile > "$rendered"
caddy validate --config "$rendered" --adapter caddyfile
sudo install -m 0644 "$rendered" /etc/caddy/Caddyfile
umask 077
printf 'DEMO_BIND=127.0.0.1\nDEMO_PUBLIC_URL=https://%s\n' "$hostname" > deploy/demo/.env
)
```

That origin configures the Dex issuer, callback and allowed origin. Open
ports 80 and 443 on the approved TLS edge only, then start it with
`sudo systemctl enable --now caddy`. Confirm the name has a publicly trusted
certificate before running `COMPOSE_PROJECT_NAME=relayforge-oci bash scripts/demo/up.sh`.
The application health and initial login checks use that HTTPS origin.
Verify the TLS certificate, same-origin callback, login and SSE replay from
an external device. Retain exact-host Caddy routing and leave
PostgreSQL, Temporal, Dex, the worker, gateway and example service ports private.
Changing the public origin of an existing demo requires a reviewed migration,
because Dex identity subjects are scoped by issuer.

The private bootstrap is owner-operated. A hosted deployment workflow must
have a separate protected environment restricted to
`integration/relayforge-candidate`, owner approval, immutable SSH host
verification, a host-restricted deployment credential and a reviewed fixed
entry point. Approve only the exact SHA with matching CI evidence. Do not add
SSH credentials until a protected workflow and its rollback procedure have
been validated. Do not install a general-purpose runner on the application VM.

For hosted browser acceptance, create the `oci-browser` GitHub environment
with a required owner reviewer, administrator bypass disabled, and an exact
deployment restriction to `integration/relayforge-candidate`. Set these
environment values for a separately provisioned synthetic test workspace:

| Type | Name | Value |
|---|---|---|
| Variable | `OCI_DEMO_TEST_URL` | Approved HTTPS origin with a valid certificate and no path |
| Variable | `OCI_TEST_SHADOW_RUN_ID` | Completed deterministic shadow run in the test workspace |
| Secret | `OCI_TEST_USER` | Scoped test account |
| Secret | `OCI_TEST_PASSWORD` | Password for that account |
| Secret | `OCI_TEST_AUDITOR_USER` | Separate synthetic auditor, in the disposable test workspace |
| Secret | `OCI_TEST_AUDITOR_PASSWORD` | Password for the auditor |

After reviewing the exact deployed SHA, open [Hosted browser acceptance](https://github.com/mahesh-mettireddy/relayforge/actions/workflows/ci-oci-browser.yml),
select the candidate branch and enter that SHA as `reviewed_sha`. A new
manual workflow may need an owner-reviewed dispatch stub on the default branch
before GitHub exposes the button. Review the SHA and target origin on the
approval screen. The job uses Chromium with desktop, Android and iPhone-sized
settings, requires valid TLS, and uploads scrubbed JUnit. It reads existing
synthetic resources without running connector or workflow mutations. Its tests
are separate from the complete browser release gate. Screenshots, traces and
video stay disabled for the authenticated run.

## Diagnose, restart and recover

From the exact checkout, keep the bootstrap's project name:

```sh
export COMPOSE_PROJECT_NAME=relayforge-oci
bash scripts/demo/check.sh
docker ps --filter label=com.docker.compose.project=relayforge-oci
docker stats --no-stream $(docker ps -q --filter label=com.docker.compose.project=relayforge-oci)
df -h /
bash scripts/demo/down.sh
bash scripts/demo/up.sh
```

The native ARM64 workflow attaches idle and Shadow-browser footprint samples.
Those samples describe the GitHub runner. Repeat the checks on the VM and
keep at least 2 GiB available under load and 25 GiB free on the Docker and
checkout filesystems. The Compose local log driver keeps three 10 MB files per
container. Review Docker image and volume usage with `docker system df -v`.
Clean only explicitly identified unused images after confirming the rollback
release is still available. Keep persistent volumes and retained encrypted
backups through normal cleanup.

Inspect logs locally. Use the repository redactor before transmitting a
diagnostic file and review the result for sensitive fields. See
[Backup and restore](BACKUP_RESTORE.md) for encryption, verification and restore
procedures. The demo backup is application-database-only. Preserve encrypted
copies and key material separately and practice recovery on an isolated
disposable VM. Never attach a prior binary to a migrated database without
verifying schema compatibility. Rollback requires tested data recovery and the
reviewed last-known-good SHA. Do not use reset as a rollback.

The protected [Gemini probe](https://github.com/mahesh-mettireddy/relayforge/actions/workflows/gemini-probe.yml)
is a separate owner-approved action. Follow [Model provider configuration](MODEL_PROVIDER.md).
Deterministic settlement evidence does not establish live model availability.
