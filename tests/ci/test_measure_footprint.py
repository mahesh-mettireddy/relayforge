"""SPK-08: parsing and pass/fail evaluation of docker stats output (synthetic strings, no Docker)."""
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts" / "ci"))
from measure_footprint import (  # noqa: E402
    LABEL,
    aggregate,
    check_ready,
    evaluate,
    parse_percent,
    parse_size,
    parse_stats,
    parse_stats_line,
    refusal,
)


def line(name, cpu, mem, pids="5"):
    return json.dumps({"Name": name, "CPUPerc": cpu, "MemUsage": mem, "PIDs": pids})


class ParseTests(unittest.TestCase):
    def test_sizes(self):
        self.assertEqual(parse_size("0B"), 0)
        self.assertEqual(parse_size("1KiB"), 1024)
        self.assertEqual(parse_size("12.5MiB"), 13107200)
        self.assertEqual(parse_size("2GiB"), 2 * 1024**3)
        self.assertEqual(parse_size("1.5MB"), 1500000)
        self.assertEqual(parse_size("512kB"), 512000)

    def test_bad_sizes(self):
        for bad in ("", "--", "12", "12XB", None):
            with self.assertRaises(ValueError):
                parse_size(bad)

    def test_percent(self):
        self.assertEqual(parse_percent("0.50%"), 0.5)
        with self.assertRaises(ValueError):
            parse_percent("--")

    def test_stats_line(self):
        s = parse_stats_line(line("relayforge-postgres-1", "1.25%", "100MiB / 512MiB", "12"))
        self.assertEqual(s["name"], "relayforge-postgres-1")
        self.assertEqual(s["mem_bytes"], 100 * 1024**2)
        self.assertEqual(s["mem_limit_bytes"], 512 * 1024**2)
        self.assertEqual(s["cpu_percent"], 1.25)
        self.assertEqual(s["pids"], 12)

    def test_stats_multi_line_skips_blank(self):
        out = line("a", "0.00%", "1MiB / 2MiB") + "\n\n" + line("b", "0.10%", "3MiB / 4MiB") + "\n"
        self.assertEqual([s["name"] for s in parse_stats(out)], ["a", "b"])


class AggregateEvaluateTests(unittest.TestCase):
    def test_aggregate(self):
        a = parse_stats_line(line("a", "1.00%", "10MiB / 100MiB", "3"))
        b = parse_stats_line(line("a", "3.00%", "30MiB / 100MiB", "4"))
        r = aggregate({"a": [a, b]})["a"]
        self.assertEqual(r["mem_peak_bytes"], 30 * 1024**2)
        self.assertEqual(r["mem_mean_bytes"], 20 * 1024**2)
        self.assertEqual(r["cpu_peak_percent"], 3.0)
        self.assertEqual(r["cpu_mean_percent"], 2.0)
        self.assertEqual(r["pids_peak"], 4)

    def base(self, **kw):
        c = {"status": "running", "restart_count": 0, "oom_killed": False,
             "mem_peak_bytes": 50, "mem_limit_bytes": 100}
        c.update(kw)
        return {"x": c}

    def test_pass(self):
        self.assertEqual(evaluate(self.base()), [])

    def test_fails(self):
        self.assertTrue(evaluate(self.base(restart_count=1)))
        self.assertTrue(evaluate(self.base(oom_killed=True)))
        self.assertTrue(evaluate(self.base(status="exited")))
        self.assertTrue(evaluate(self.base(mem_peak_bytes=101)))

    def test_no_limit_does_not_fail(self):
        self.assertEqual(evaluate(self.base(mem_limit_bytes=None)), [])


class ReadyGateTests(unittest.TestCase):
    def stack(self, **over):
        c = {
            "api": {"service": "api", "status": "running", "health": "healthy", "restart_count": 0, "exit_code": 0},
            "worker": {"service": "worker", "status": "running", "health": None, "restart_count": 0, "exit_code": 0},
            "migrate": {"service": "migrate", "status": "exited", "health": None, "restart_count": 0, "exit_code": 0},
        }
        for k, v in over.items():
            c[k] = dict(c[k], **v)
        return c

    REQ = ["api", "worker", "migrate"]

    def test_healthy_stack_passes(self):
        self.assertEqual(check_ready(self.stack(), self.REQ), [])

    def test_restarting_service_refused(self):
        p = check_ready(self.stack(worker={"restart_count": 3}), self.REQ)
        self.assertTrue(any("worker" in x and "restarted 3" in x for x in p))

    def test_unhealthy_service_refused(self):
        p = check_ready(self.stack(api={"health": "starting"}), self.REQ)
        self.assertTrue(any("api" in x and "not healthy" in x for x in p))

    def test_not_running_refused(self):
        p = check_ready(self.stack(worker={"status": "restarting"}), self.REQ)
        self.assertTrue(any("worker" in x and "not running" in x for x in p))

    def test_failed_oneshot_refused(self):
        p = check_ready(self.stack(migrate={"exit_code": 1}), self.REQ)
        self.assertTrue(any("migrate" in x for x in p))

    def test_missing_required_service_refused(self):
        stack = self.stack()
        del stack["api"]
        self.assertTrue(any("api" in x and "no container" in x for x in check_ready(stack, self.REQ)))

    def test_refusal_artifact_has_no_numbers(self):
        stack = self.stack(worker={"restart_count": 1, "mem_peak_bytes": 999, "cpu_mean_percent": 5.0})
        problems = check_ready(stack, self.REQ)
        result, md = refusal({"label": LABEL, "candidate_sha": "abc"}, problems, stack)
        self.assertEqual(result["status"], "refused")
        dumped = json.dumps(result)
        self.assertNotIn("mem_peak", dumped)
        self.assertNotIn("cpu_mean", dumped)
        self.assertIn("REFUSED", md)

    def test_label_says_synthetic(self):
        self.assertIn("synthetic", LABEL)


if __name__ == "__main__":
    unittest.main()
