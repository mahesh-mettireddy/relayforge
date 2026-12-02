"""Fails if a production image contains tests, evals, examples or fixtures (INV-20, T02).

Inspects the filesystem of every image built by deploy/compose/compose.yml by exporting a
throwaway container (`docker export`) and reading the tar stream in Python (binary, no text decoding).
"""
import subprocess
import sys
import tarfile
from collections.abc import Iterable, Iterator
from typing import IO

# Image names fixed by deploy/compose/compose.yml (api and worker share one backend build).
IMAGES = ["relayforge-api", "relayforge-worker", "relayforge-gateway", "relayforge-caddy"]
FORBIDDEN = ("/tests", "/evals", "/examples", "/fixtures", "/app/tests", "/app/examples", "/app/evals")


def normalize(name: str) -> str:
    """Return an absolute path for a tar member name such as './app/tests/x' or 'app/tests/x'."""
    stripped = name
    while stripped.startswith("./"):
        stripped = stripped[2:]
    return "/" + stripped.lstrip("/")


def find_forbidden(names: Iterable[str]) -> str | None:
    """Return the first member name that lies under a forbidden path, else None."""
    for name in names:
        path = normalize(name)
        if any(path.startswith(f) for f in FORBIDDEN):
            return name
    return None


def tar_member_names(stream: IO[bytes]) -> Iterator[str]:
    """Yield member names from a (possibly non-seekable) tar stream."""
    with tarfile.open(fileobj=stream, mode="r|*") as tf:
        for member in tf:
            yield member.name


def scan_stream(img: str, stream: IO[bytes]) -> str | None:
    """Return a failure message for the image if its tar stream holds a forbidden path."""
    hit = find_forbidden(tar_member_names(stream))
    return f"{img}: contains {hit}" if hit else None


def scan_image(img: str) -> str | None:
    created = subprocess.run(["docker", "create", img], capture_output=True, text=True, check=False)
    if created.returncode != 0:
        return f"{img}: image not found ({created.stderr.strip()})"
    cid = created.stdout.strip()
    try:
        with subprocess.Popen(["docker", "export", cid], stdout=subprocess.PIPE) as export:
            assert export.stdout is not None  # noqa: S101
            try:
                result = scan_stream(img, export.stdout)
                while export.stdout.read(1 << 20):  # drain so docker export can exit
                    pass
            except tarfile.TarError as exc:
                return f"{img}: cannot read exported filesystem ({exc})"
            if export.wait() != 0:
                return f"{img}: docker export failed"
            return result
    finally:
        subprocess.run(["docker", "rm", cid], capture_output=True, check=False)


def main() -> int:
    bad = []
    for img in IMAGES:
        print(f"scanning {img}")
        problem = scan_image(img)
        if problem:
            bad.append(problem)
    print("\n".join(bad) or "ok")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
