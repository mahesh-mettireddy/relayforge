"""Negative tests for the release verifier: download, zip, redirect, run binding, identities, modes. No network."""
import io
import json
import pathlib
import struct
import sys
import unittest
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts" / "ci"))
import verify_release_gate as v  # noqa: E402
from release_gate import (  # noqa: E402
    Policy,
    apply_manifest,
    check_junit,
    check_run,
    parse_junit,
    refs_for_mode,
    select_artifact,
)

HEAD = "a" * 40


def make_zip(entries, symlink=None, raw_names=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
        if symlink:
            zi = zipfile.ZipInfo(symlink)
            zi.external_attr = (0o120777 << 16)
            z.writestr(zi, "target")
    return buf.getvalue()


class Body:
    def __init__(self, data):
        self.data = data

    def read(self, n=-1):
        return self.data if n < 0 else self.data[:n]


class FakeOpen:
    """Maps url -> (status, headers, body). Records the headers each request carried."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        status, hdrs, body = self.routes[url]
        return status, hdrs, Body(body)


class Download(unittest.TestCase):
    def test_content_length_over_cap_rejected(self):
        f = FakeOpen({"https://api.github.com/a": (200, {"Content-Length": "999999"}, b"x")})
        with self.assertRaisesRegex(v.ArtifactError, "Content-Length"):
            v.fetch_archive("https://api.github.com/a", "t", f, max_bytes=1000)

    def test_streamed_body_over_cap_rejected_even_without_content_length(self):
        f = FakeOpen({"https://api.github.com/a": (200, {}, b"x" * 2000)})
        with self.assertRaisesRegex(v.ArtifactError, "byte limit"):
            v.fetch_archive("https://api.github.com/a", "t", f, max_bytes=1000)

    def test_cross_origin_redirect_drops_authorization(self):
        f = FakeOpen({
            "https://api.github.com/a": (302, {"Location": "https://blob.example.net/z"}, b""),
            "https://blob.example.net/z": (200, {}, b"ok"),
        })
        self.assertEqual(v.fetch_archive("https://api.github.com/a", "secret", f), b"ok")
        self.assertIn("Authorization", f.calls[0][1])
        self.assertNotIn("Authorization", f.calls[1][1])

    def test_same_origin_redirect_keeps_authorization_and_http_is_refused(self):
        f = FakeOpen({
            "https://api.github.com/a": (302, {"Location": "/b"}, b""),
            "https://api.github.com/b": (302, {"Location": "http://api.github.com/c"}, b""),
        })
        with self.assertRaisesRegex(v.ArtifactError, "non-https"):
            v.fetch_archive("https://api.github.com/a", "t", f)
        self.assertIn("Authorization", f.calls[1][1])

    def test_redirect_loop_is_bounded(self):
        f = FakeOpen({"https://h.example/a": (302, {"Location": "https://h.example/a"}, b"")})
        with self.assertRaisesRegex(v.ArtifactError, "redirects"):
            v.fetch_archive("https://h.example/a", "t", f)

    def test_non_200_rejected(self):
        f = FakeOpen({"https://h.example/a": (500, {}, b"")})
        with self.assertRaises(v.ArtifactError):
            v.fetch_archive("https://h.example/a", "t", f)


class NetworkErrors(unittest.TestCase):
    def test_url_error_during_download_is_a_finding(self):
        import urllib.error
        from unittest import mock

        def boom(url, headers):
            raise urllib.error.URLError("timed out")

        arts = [{"name": "ev", "expired": False, "created_at": "2026-01-02T00:05:00Z", "workflow_run": {"id": 7},
                 "archive_download_url": "https://api.github.com/a"}]
        r = {"id": 7, "wf": "ci-fast", "run_started_at": "2026-01-02T00:00:00Z"}
        with mock.patch.object(v, "paged", return_value=arts):
            files, findings = v.download_artifact("o/r", "t", r, "ev", open_fn=boom)
        self.assertIsNone(files)
        self.assertTrue(any("timed out" in f for f in findings))


class Zip(unittest.TestCase):
    def test_good_zip_reads(self):
        self.assertEqual(v.read_zip_safely(make_zip({"a.xml": b"<x/>"})), {"a.xml": b"<x/>"})

    def test_zip_bomb_ratio_rejected(self):
        with self.assertRaisesRegex(v.ArtifactError, "ratio"):
            v.read_zip_safely(make_zip({"a": b"\0" * 5_000_000}))

    def test_entry_and_total_size_limits(self):
        data = make_zip({"a": b"abc" * 100})
        with self.assertRaisesRegex(v.ArtifactError, "limit"):
            v.read_zip_safely(data, max_entry_bytes=10)
        data = make_zip({"a": bytes(range(256)) * 4, "b": bytes(range(256)) * 4})
        with self.assertRaisesRegex(v.ArtifactError, "total"):
            v.read_zip_safely(data, max_total_bytes=1500, max_ratio=10_000)

    def test_lying_header_is_caught_by_bounded_read(self):
        data = bytearray(make_zip({"a": bytes(range(256)) * 8}))
        # shrink the declared uncompressed size in the central directory and the local header
        for sig, off in ((b"PK\x01\x02", 24), (b"PK\x03\x04", 22)):
            i = data.index(sig)
            struct.pack_into("<I", data, i + off, 10)
        with self.assertRaises(v.ArtifactError):
            v.read_zip_safely(bytes(data), max_entry_bytes=100, max_ratio=10_000)

    def test_entry_count(self):
        with self.assertRaisesRegex(v.ArtifactError, "entries"):
            v.read_zip_safely(make_zip({f"f{i}": b"x" for i in range(5)}), max_entries=4)

    def test_unsafe_names(self):
        for name in ("/abs.xml", "../up.xml", "a/../../b.xml", "a\\b.xml", "C:evil.xml", "c:/evil.xml"):
            with self.subTest(name=name), self.assertRaisesRegex(v.ArtifactError, "unsafe"):
                v.read_zip_safely(make_zip({name: b"x"}))

    def test_symlink_entry(self):
        with self.assertRaisesRegex(v.ArtifactError, "symlink"):
            v.read_zip_safely(make_zip({"a": b"x"}, symlink="link"))

    def test_duplicate_names(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("a.xml", b"1")
            with self.assertWarns(UserWarning):
                z.writestr("a.xml", b"2")
        with self.assertRaisesRegex(v.ArtifactError, "duplicate"):
            v.read_zip_safely(buf.getvalue())

    def test_not_a_zip(self):
        with self.assertRaises(v.ArtifactError):
            v.read_zip_safely(b"not a zip")


def run(**kw):
    r = {"id": 7, "path": ".github/workflows/ci-fast.yml@refs/heads/main", "head_sha": HEAD, "status": "completed",
         "run_attempt": 2, "run_started_at": "2026-01-02T00:00:00Z"}
    r.update(kw)
    return r


def art(**kw):
    a = {"name": "ev", "expired": False, "created_at": "2026-01-02T00:05:00Z", "workflow_run": {"id": 7}}
    a.update(kw)
    return a


class Binding(unittest.TestCase):
    def test_latest_attempt_passes(self):
        self.assertEqual(check_run("ci-fast", run(), HEAD), [])

    def test_artifact_of_older_run_rejected(self):
        got, findings = select_artifact("ci-fast", run(), [art(workflow_run={"id": 3})], "ev")
        self.assertIsNone(got)
        self.assertTrue(findings)

    def test_artifact_of_older_attempt_rejected(self):
        got, findings = select_artifact("ci-fast", run(), [art(created_at="2026-01-01T23:00:00Z")], "ev")
        self.assertIsNone(got)
        self.assertIn("older attempt", findings[0])

    def test_name_must_be_exact_and_unexpired(self):
        self.assertIsNone(select_artifact("w", run(), [art(name="ev2"), art(expired=True)], "ev")[0])

    def test_current_artifact_selected(self):
        self.assertIsNotNone(select_artifact("w", run(), [art()], "ev")[0])

    def test_wrong_sha_and_untrusted_ref(self):
        self.assertTrue(check_run("ci-fast", run(head_sha="b" * 40), HEAD))
        self.assertTrue(check_run("ci-fast", run(path=".github/workflows/ci-fast.yml@refs/heads/evil"), HEAD))
        self.assertTrue(check_run("ci-fast", run(path=".github/workflows/other.yml@refs/heads/main"), HEAD))


def xml(names, skip=()):
    body = "".join(
        f'<testcase classname="tests.operations.m" name="{n}">{"<skipped/>" if n in skip else ""}</testcase>' for n in names
    )
    return parse_junit(f"<testsuite>{body}</testsuite>".encode())


SPEC = {"min_tests": 2, "classname_prefix": "tests.operations", "required_identities": ["tests.operations.m::must"]}


class Identities(unittest.TestCase):
    def test_present_passes(self):
        self.assertEqual(check_junit("s", xml(["must", "other"]), SPEC), [])

    def test_missing_identity(self):
        self.assertTrue(any("missing" in f for f in check_junit("s", xml(["a", "b"]), SPEC)))

    def test_skipped_identity(self):
        self.assertTrue(any("skipped" in f for f in check_junit("s", xml(["must", "a", "b"], skip=("must",)), SPEC)))

    def test_zero_tests(self):
        self.assertTrue(check_junit("s", xml([]), SPEC))

    def test_below_min_tests(self):
        self.assertTrue(any("need 2" in f for f in check_junit("s", xml(["must"]), SPEC)))

    def test_malformed_evidence_is_reported_as_malformed(self):
        for bad in (b"<testsuite>", b"<html/>", b"<!DOCTYPE x><testsuite/>", b"\xff\xfe<"):
            with self.subTest(bad=bad):
                try:
                    summary = parse_junit(bad)
                except ValueError as exc:
                    summary = {"cases": [], "error": str(exc)}
                self.assertTrue(any("malformed" in f for f in check_junit("s", summary, SPEC)))

    def test_manifest_identities_reach_the_policy_stage(self):
        pol = Policy({"ci-fast/operations": {"mandatory": True, "deferrable": False, "junit": {"file": "o.xml", "min_tests": 1}}})
        manifest = {"suites": [{"name": "o", "junit": "o.xml", "min_tests": 5, "required_identities": ["a::b"]}]}
        out, findings = apply_manifest(pol, manifest)
        self.assertEqual(findings, [])
        j = out.stages["ci-fast/operations"]["junit"]
        self.assertEqual((j["required_identities"], j["min_tests"]), (["a::b"], 5))
        self.assertTrue(apply_manifest(pol, {"suites": [{"name": "x", "junit": "none.xml"}]})[1])
        self.assertTrue(apply_manifest(pol, {"suites": []})[1])

    def test_committed_manifest_matches_committed_policy(self):
        root = pathlib.Path(__file__).resolve().parents[2]
        pol = Policy.load((root / "docs/evidence/release_policy.json").read_text(encoding="utf-8"))
        manifest = json.loads((root / "docs/operations/mandatory_suites.json").read_text(encoding="utf-8"))
        out, findings = apply_manifest(pol, manifest)
        self.assertEqual(findings, [])
        self.assertTrue(out.stages["ci-fast/operations"]["junit"]["required_identities"])


class Modes(unittest.TestCase):
    def test_release_needs_main_or_tag_and_other_modes_accept_pre_merge_refs(self):
        self.assertEqual(refs_for_mode("release"), ("refs/heads/main", "refs/tags/v*"))
        for m in ("dev-integration", "promotion"):
            self.assertIn("refs/pull/*/merge", refs_for_mode(m))
        self.assertTrue(check_run("w", run(path=".github/workflows/w.yml@refs/heads/feat/x"), HEAD, refs_for_mode("promotion")) == [])
        self.assertTrue(check_run("w", run(path=".github/workflows/w.yml@refs/heads/feat/x"), HEAD, refs_for_mode("release")))

    def test_unknown_mode_rejected(self):
        with self.assertRaises(ValueError):
            refs_for_mode("yolo")


if __name__ == "__main__":
    unittest.main()
