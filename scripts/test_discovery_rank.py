import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import discovery_rank as r
import helium as h
from memory import Memory


class Ranking(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.root = home / "cache"
        self.m = Memory(self.root, home / "vault", home)
        self.addCleanup(self.m.close)
        self.db = h.connect(self.root)
        self.addCleanup(self.db.close)
        self.urls = [
            "https://github.com/example/sample",
            "https://doi.org/10.1234/example",
        ]
        self.tasks = {
            self.urls[0]: ["repository", False, "local search"],
            self.urls[1]: ["paper", False, "game automation"],
        }
        with self.db:
            for u in self.urls:
                self.db.execute(
                    "insert into results values(?,?,?,?)", (u, "unused", "cek", "test")
                )
        for name in ("enabled", "preflight", "_complete"):
            p = patch.object(h, name)
            self.addCleanup(p.stop)
            setattr(self, name, p.start())
        self.enabled.return_value = True
        self._complete.return_value = [
            [0, 5, 4, 3, 6, "Pencarian lokal"],
            [1, 8, 9, 9, 7, "Otomatisasi game"],
        ]

    def test_projection_order_replay_and_removal(self):
        self.assertEqual(r.rescore(self.db, self.root, self.tasks), 2)
        self.assertEqual(r.rescore(self.db, self.root, self.tasks), 0)
        self._complete.assert_called_once()
        self.preflight.assert_called_once()
        self.assertNotIn("https", str(self._complete.call_args.args[2]))
        self.m.render()
        body = (self.m.vault / "Discovery Inbox.md").read_text(encoding="utf8")
        self.assertLess(body.index(self.urls[1]), body.index(self.urls[0]))
        self.assertIn("**85**", body)
        self.assertIn(
            "Riset niche",
            (self.m.base / "Discovery Ranking.md").read_text(encoding="utf8"),
        )
        del self.tasks[self.urls[1]]
        self.assertEqual(r.rescore(self.db, self.root, self.tasks), 1)
        self.assertEqual(len(r.ordered(self.db, self.m.db)), 1)
        self._complete.assert_called_once()

    def test_inbox_threshold_and_niche_sites(self):
        r.rescore(self.db, self.root, self.tasks)
        with self.db:
            for i in range(13):
                url = f"https://example.org/topic/{i}"
                self.db.execute(
                    "INSERT INTO scores VALUES(?,?,?,?,?,?,?,?)",
                    (
                        url,
                        "sig",
                        "vault",
                        5,
                        5,
                        6,
                        4 if i == 0 else 5 if i == 1 else 6,
                        "Reference",
                    ),
                )
        self.m.render()
        inbox = (self.m.vault / "Discovery Inbox.md").read_text(encoding="utf8")
        ranking = (self.m.base / "Discovery Ranking.md").read_text(encoding="utf8")
        self.assertNotIn("topic/0)", inbox)
        self.assertIn("topic/0)", ranking)
        self.assertIn("topic/1)", inbox)
        self.assertEqual(inbox.count("https://example.org/topic/"), 12)
        niche = ranking.split("## Website niche dan berguna")[1].split("## ")[0]
        self.assertEqual(niche.count("https://example.org/topic/"), 11)
        self.assertNotIn("topic/1)", niche)
        self.assertNotIn("github.com", niche)

    def test_scope_and_status(self):
        r.rescore(self.db, self.root, self.tasks)
        with self.db:
            self.db.execute("UPDATE results SET status='tolak'")
            self.db.execute(
                "UPDATE scores SET relevance=0 WHERE url=?", (self.urls[0],)
            )
        self.m.render()
        inbox = (self.m.vault / "Discovery Inbox.md").read_text(encoding="utf8")
        self.assertIn(self.urls[1], inbox)
        self.assertIn("| cek ulang |", inbox)
        self.assertNotIn(
            self.urls[0],
            (self.m.vault / "Discovery Inbox.md").read_text(encoding="utf8"),
        )
        self.assertIn(
            "tolak", (self.m.base / "Discovery Ranking.md").read_text(encoding="utf8")
        )

    def test_invalid_scores_and_weak_evidence(self):
        row = ["paper", "research", "ai", 0, False]
        for invalid in (11, True, -1, 0.1):
            with self.assertRaises(ValueError):
                list(r.parse([[0, invalid, 8, 7, 9, "X"]], [row], [1]))
        self.assertEqual(
            next(iter(r.parse([[0, 9, 9, 9, 9, "X"]], [row], [1])))[:4], (3, 3, 3, 3)
        )
        with self.assertRaises(ValueError):
            r.validate([["website", "unknownperson", "", 5, False]])
        with self.assertRaises(ValueError):
            r.validate([["paper", "test", "https://example.org", 5, False]])

    def test_stop_and_resume(self):
        self.enabled.return_value = False
        self.assertEqual(r.rescore(self.db, self.root, self.tasks), 0)
        self._complete.assert_not_called()
        self.enabled.return_value = True
        self._complete.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            r.rescore(self.db, self.root, self.tasks)
        self.assertEqual(
            self.db.execute("select count(*) from scores").fetchone()[0], 0
        )
        self._complete.side_effect = None
        self.assertEqual(r.rescore(self.db, self.root, self.tasks), 2)
