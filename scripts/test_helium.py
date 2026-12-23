import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import helium as h


class HeliumTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        p = patch.object(h, "ROOT", self.root)
        p.start()
        self.addCleanup(p.stop)
        self.db = h.connect(self.root)
        self.addCleanup(self.db.close)

    def test_opt_in(self):
        with patch.object(h, "collect") as scan:
            h.run()
            (self.root / "helium.enabled").write_text("fallback")
            h.run()
            scan.assert_not_called()
        self.assertIsNone(h.Direct().redirect_request(None))

    def test_local_redaction_and_enrichment(self):
        for line in (
            "username@invalid.test test run",
            "cek data user password",
            "cek data 082113456789",
            r"C:\Users\someone\test",
            "cek api_key=dummy0123456789",
        ):
            self.assertFalse(h.signals(line))
        text = "Neural network paper by ExampleName\nhttps://doi.org/10.1234/example"
        _, links = h.extract("assistant", text)
        self.assertEqual(
            links["https://doi.org/10.1234/example"],
            (False, "neural network paper", "paper"),
        )
        self.assertEqual(h.extract("user", "private " + text), ([], {}))
        self.assertEqual(h.extract("user", "https://drive.google.com/a/b")[1], {})
        with self.assertRaises(ValueError):
            h.request(self.db, [["session", ["never unknownperson"], []]])

    def test_route_and_boundary(self):
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value.read.return_value = json.dumps(
            {
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(
                                {"rows": [[0, "kandidat", "tes dokumen"]]}
                            )
                        },
                    }
                ]
            }
        ).encode()
        with (
            patch.dict(os.environ, NINEROUTER_KEY="unused"),
            patch.object(h.urllib.request, "build_opener", return_value=opener),
        ):
            h.request(self.db, [["session", ["jangan hapus dokumen"], []]])
        req = opener.open.call_args.args[0]
        self.assertEqual(req.full_url, "http://127.0.0.1:20128/v1/chat/completions")
        self.assertEqual(json.loads(req.data)["model"], "ag/gemini-helium")

    def test_refuse_combo(self):
        with (
            patch.dict(os.environ, NINEROUTER_KEY="unused"),
            patch.object(h.urllib.request, "build_opener"),
            patch.object(
                h.json,
                "load",
                side_effect=[
                    {"data": [{"id": h.MODEL, "owned_by": "ag"}]},
                    [{"name": h.MODEL}],
                ],
            ),
            self.assertRaises(RuntimeError),
        ):
            h.preflight()

    def test_replay_revision_scope_and_removal(self):
        db = self.db

        def scan(db, home, receive, retract):
            receive(
                "codex", "one", "a", "user", "jangan hapus format dokumen", None, "1"
            )

        with patch.object(h, "scan", scan):
            h.collect(db, self.root)
        with (
            patch.object(h, "publish") as publish,
            patch.object(h, "preflight"),
            patch.object(
                h,
                "request",
                return_value=[[0, "kandidat", "pertahankan format dokumen"]],
            ) as send,
        ):
            for _ in range(2):
                h.process(db, h.jobs(db), lambda: True)
            send.assert_called_once()
            self.assertTrue(h.hint(self.root, "a", "format dokumen"))
            self.assertFalse(h.hint(self.root, "b", "format dokumen"))
            self.assertFalse(h.hint(self.root, "a", "dokumen"))
            db.execute(
                "UPDATE evidence SET signals=?", (json.dumps(["cek data lengkap"]),)
            )
            h.process(db, h.jobs(db), lambda: True)
            self.assertEqual(send.call_count, 2)
            db.execute("DELETE FROM evidence")
            h.process(db, h.jobs(db), lambda: True)
            self.assertEqual(
                db.execute("SELECT count(*) FROM results").fetchone()[0], 0
            )
            self.assertEqual(publish.call_count, 5)

    def test_tiers_and_failure(self):
        tasks = {"a": ["paper", True, "wrong paper"], "b": ["website", False, ""]}
        with (
            patch.object(h, "publish"),
            patch.object(h, "preflight"),
            patch.object(
                h,
                "request",
                side_effect=[
                    TimeoutError(),
                    [[0, "kandidat", "judul"], [1, "kandidat", "web"]],
                ],
            ),
        ):
            with self.assertRaises(TimeoutError):
                h.process(self.db, tasks, lambda: True)
            self.assertFalse(self.db.execute("SELECT * FROM results").fetchall())
            h.process(self.db, tasks, lambda: True)
            self.assertEqual(
                dict(self.db.execute("SELECT key,status FROM results")),
                {"a": "tolak", "b": "cek"},
            )
