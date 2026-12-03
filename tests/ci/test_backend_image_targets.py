"""The worker image carries the worker extra and a hash-pinned spaCy model; the api image carries neither."""
import fnmatch
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "deploy/docker/backend.Dockerfile").read_text()
MODEL = (ROOT / "deploy/docker/spacy-model.txt").read_text()
COMPOSE = (ROOT / "deploy/compose/compose.yml").read_text()
FILTER = (ROOT / "backend/src/relayforge/infrastructure/privacy/presidio_filter.py").read_text()


def stage(name: str) -> str:
    """Text of one Dockerfile stage, from its FROM line to the next FROM."""
    parts = re.split(r"(?m)^FROM ", DOCKERFILE)
    for part in parts[1:]:
        if re.match(rf"\S+ AS {re.escape(name)}\n", part):
            return part
    raise AssertionError(f"no stage {name}")


class BackendImageTargets(unittest.TestCase):
    def test_worker_extra_only_in_worker_build(self):
        self.assertIn("--extra worker", stage("build-worker"))
        self.assertNotIn("--extra", stage("build"))
        self.assertIn("build-worker", stage("worker"))
        self.assertNotIn("build-worker", stage("api"))

    def test_api_is_the_last_stage(self):
        stages = re.findall(r"(?m)^FROM \S+ AS (\S+)", DOCKERFILE)
        self.assertEqual(stages[-1], "api")

    def test_model_is_pinned_and_hash_verified(self):
        self.assertIn("--require-hashes", stage("build-worker"))
        entries = [ln for ln in MODEL.splitlines() if ln and not ln.startswith("#")]
        self.assertEqual(len(entries), 1)
        self.assertRegex(entries[0], r"-\d+\.\d+\.\d+-py3-none-any\.whl --hash=sha256:[0-9a-f]{64}$")

    def test_model_matches_the_privacy_filter(self):
        default = re.search(r'DEFAULT_MODEL = "(\w+)"', FILTER).group(1)
        self.assertTrue(MODEL.split("#")[-1].lstrip().startswith(default) or f"\n{default} @" in MODEL)

    def test_images_run_as_non_root(self):
        for name in ("worker", "api"):
            self.assertIn("USER 10001", stage(name))

    def test_compose_targets(self):
        for name, target in (("migrate", "api"), ("api", "api"), ("relay", "api"), ("worker", "worker")):
            block = re.search(rf"(?ms)^  {name}:\n(.*?)(?=^  \S|\Z)", COMPOSE).group(1)
            if name in ("migrate", "worker"):  # the anchor and the worker spell the build out
                self.assertRegex(block, rf"target: {target}\n", name)
            else:
                self.assertIn("build: *backend_build", block, name)


def dockerignored(path: str) -> bool:
    """Docker semantics: last matching pattern wins; a pattern also matches everything under a matched directory."""
    ignored = False
    for raw in (ROOT / ".dockerignore").read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        negate = line.startswith("!")
        pattern = line.lstrip("!").rstrip("/")
        parts = path.split("/")
        prefixes = ["/".join(parts[: i + 1]) for i in range(len(parts))]
        if any(fnmatch.fnmatchcase(pre, pattern) for pre in prefixes):
            ignored = not negate
    return ignored


class DockerignoreVsDockerfile(unittest.TestCase):
    def test_no_context_copy_source_is_excluded(self):
        sources = []
        for line in DOCKERFILE.splitlines():
            m = re.match(r"(?:COPY|ADD)\s+(.*)", line.strip())
            if m and "--from=" not in m.group(1):
                sources += [t for t in m.group(1).split()[:-1] if not t.startswith("--")]
        self.assertIn("deploy/docker/spacy-model.txt", sources)
        for src in sources:
            self.assertFalse(dockerignored(src), f"{src} is excluded by .dockerignore")

    def test_tests_and_deploy_stay_out_of_the_context(self):
        for path in ("tests/ci/x.py", "deploy/compose/compose.yml", "scripts/ci/x.py", "docs/a.md"):
            self.assertTrue(dockerignored(path), path)


if __name__ == "__main__":
    unittest.main()
