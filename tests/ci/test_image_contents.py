"""INV-20: the image content scan parses a tar stream and fails on tests, evals, examples or fixtures."""
import io
import pathlib
import sys
import tarfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts" / "ci"))
import check_image_contents as cic  # noqa: E402


def make_tar(names: list[str]) -> io.BytesIO:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for name in names:
            data = b"x"
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    buf.seek(0)
    return buf


class ImageContents(unittest.TestCase):
    def test_clean_image_passes(self):
        stream = make_tar(["app/relayforge/main.py", "usr/lib/python3/site-packages/pkg/tests_helper.py", "etc/hosts"])
        self.assertIsNone(cic.scan_stream("relayforge-api", stream))

    def test_forbidden_paths_fail(self):
        for name in ("app/tests/test_x.py", "./app/evals/e.json", "examples/demo.py", "/fixtures/f.json",
                     "app/examples/a.py", "tests/unit/t.py", "evals/x"):
            with self.subTest(name=name):
                msg = cic.scan_stream("relayforge-worker", make_tar(["bin/sh", name]))
                self.assertEqual(msg, f"relayforge-worker: contains {name}")

    def test_streaming_non_seekable_input(self):
        class Pipe(io.RawIOBase):
            def __init__(self, data: bytes):
                self._b = io.BytesIO(data)

            def readable(self):
                return True

            def readinto(self, b):
                return self._b.readinto(b)

        raw = make_tar(["app/tests/t.py"]).getvalue()
        msg = cic.scan_stream("relayforge-gateway", io.BufferedReader(Pipe(raw)))
        self.assertEqual(msg, "relayforge-gateway: contains app/tests/t.py")

    def test_every_compose_built_image_is_named(self):
        self.assertEqual(
            set(cic.IMAGES),
            {"relayforge-api", "relayforge-worker", "relayforge-gateway", "relayforge-caddy"},
        )


if __name__ == "__main__":
    unittest.main()
