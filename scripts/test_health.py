import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import health
from memory import Memory


class HealthTests(unittest.TestCase):
    def test_snapshot_and_domain_match(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            root = home / "original"
            work = home / "tmp"
            work.mkdir()
            with closing(Memory(root, home / "vault", home)) as m:
                m.run(
                    "capture",
                    path=str(home),
                    title="Example chart",
                    reason="Example chart",
                    kind="website",
                    url="https://example.org/plot",
                )
                before = m.db.execute("SELECT count(*) FROM events").fetchone()[0]
                cases = health.collect(
                    work, root, home, ["example.org|Example chart|chart|chart"]
                )
                self.assertEqual(
                    before, m.db.execute("SELECT count(*) FROM events").fetchone()[0]
                )
                self.assertEqual(
                    [x["observed"] for x in cases if x["check"] == "rank"], [1, 1, 1]
                )
                self.assertEqual(
                    health.rank([{"url": "https://notexample.org"}], "example.org"), 0
                )

    def test_numbers_only_and_environment(self):
        cases = []
        health.add(cases, "sample", False, query="not for grading")
        with (
            patch.dict(health.os.environ, NINEROUTER_KEY="sentinel"),
            patch.object(health.subprocess, "run") as run,
        ):
            run.return_value.returncode = 0
            run.return_value.stdout = 'BRAIN_RESULT={"0":false}'
            health.evaluate(cases, Path("temp"), Path("runtime"))
            opts = run.call_args.kwargs
            self.assertNotIn("sentinel", str(opts))
            self.assertNotIn("not for grading", opts["input"])
            self.assertEqual(opts["env"]["PROMPTFOO_DISABLE_TELEMETRY"], "1")
            self.assertFalse(cases[0]["pass"])
            run.return_value.stdout = "BRAIN_RESULT={}"
            with self.assertRaises(ValueError):
                health.evaluate(cases, Path("tmp"), Path("runtime"))
            cases[0]["observed"] = "unsafe"
            with self.assertRaises(ValueError):
                health.evaluate(cases, Path("tmp"), Path("runtime"))
            self.assertEqual(run.call_count, 2)

    def test_reciprocal_rank_and_report(self):
        cases = []
        for group, n in zip(health.GROUPS, [1, 2, 0], strict=True):
            health.add(
                cases,
                group,
                n,
                check="rank",
                ms=2,
                available=True,
                query="dummy@example.org",
            )
            cases[-1]["pass"] = bool(n)
        health.add(cases, "Batas konteks", [912, 3], check="budget")
        cases[-1]["pass"] = True
        m = health.metrics(cases)
        self.assertEqual(m["mrr"], 0.5)
        self.assertEqual(m["hit"], 2)
        record = {"suite": "test", "date": "test", "cases": cases, "metrics": m}
        report = health.render(record, record)
        self.assertNotIn("dummy", report)
        self.assertIn("66.7%", report)


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.m = Memory(home / "cache", home / "vault", home)
        self.addCleanup(self.m.close)
        self.a = str(home / "one")

    def test_extension_integrity(self):
        base = ["example.org|Sample|arsip|collection"]
        for bad in [
            "unknown.org|aa|bb|cc",
            "example.org|aa|bb|arsip",
            "-|collection",
            "+example.org|aa|aa",
        ]:
            with self.assertRaises(ValueError):
                health.retrieval(self.m, self.a, base, [], [bad])
        cases = []
        health.retrieval(
            self.m,
            self.a,
            base,
            cases,
            ["example.org|satu|two|ketiga", "+example.org|empat|five", "-|six"],
        )
        self.assertEqual(sum(c["check"] == "rank" for c in cases), 8)
        self.assertEqual(
            sum(c["group"] == "Tanpa hasil palsu" for c in cases),
            len(health.NEGATIVE) + 1,
        )
