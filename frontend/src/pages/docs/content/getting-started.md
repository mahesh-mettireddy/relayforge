## RelayForge engineering documentation map

Source of truth: [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md)
(SHA-256 `785D17F0926BC66D470D9FAE3B4794B3696A919D5CD645C4D98410913E24C7EB`, cited
below as "H§n"). Every document here derives from it. When a document and the handoff
disagree, the handoff wins until an ADR in [ADR.md](ADR.md) records an approved change.

### 12. Runbooks

Runbooks are procedures to follow, written before any have been run. Each MUST be exercised at least once and its result recorded under `docs/evidence/` before it is called verified. Placeholders in angle brackets are filled from the deployment, never from this document. Commands are illustrative and MUST be confirmed with the installed tools' help output.

#### DEP-RB-01 First-time setup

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


_Source: docs/DEPLOYMENT.md, docs/README.md._
