"""Fails if a production image contains tests, evals, examples or fixtures (INV-20, T02)."""
import subprocess
import sys

IMAGES = ["relayforge-api", "relayforge-worker", "relayforge-gateway"]  # names fixed by deploy/compose
FORBIDDEN = ("/tests", "/evals", "/examples", "/fixtures", "/app/tests", "/app/examples", "/app/evals")
bad = []
for img in IMAGES:
    cid = subprocess.run(["docker", "create", img], capture_output=True, text=True)
    if cid.returncode != 0:
        bad.append(f"{img}: image not found ({cid.stderr.strip()})")
        continue
    listing = subprocess.run(["docker", "export", cid.stdout.strip()], capture_output=True)
    tar = subprocess.run(["tar", "-t"], input=listing.stdout, capture_output=True, text=True).stdout
    subprocess.run(["docker", "rm", cid.stdout.strip()], capture_output=True)
    for line in tar.splitlines():
        if any(("/" + line.lstrip("./")).startswith(f) for f in FORBIDDEN):
            bad.append(f"{img}: contains {line}")
            break
print("\n".join(bad) or "ok")
sys.exit(1 if bad else 0)
