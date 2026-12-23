import json
import tempfile
import unittest
from pathlib import Path

from memory import Memory, relevant_hits
from sources import workspace


class RecallQuality(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.m = Memory(self.home / "cache", self.home / "notes", self.home)
        self.addCleanup(self.m.close)
        self.path = str(self.home / "project")

    def ingest(self, message, index=0):
        self.m.receive(
            "codex",
            str(index),
            workspace(self.path),
            "user",
            message,
            "2026-01-01",
            str(index),
        )

    def test_vary_phrasing_without_crossing_scopes(self):
        for i, msg in enumerate(
            [
                "Saya lebih suka balasan yang lebih padat dan langsung ke intinya.",
                "Ke depannya, tolong balas dengan bahasa Inggris!",
                "Always use Chrome browser.",
            ]
        ):
            self.ingest(msg, i)
        self.assertCountEqual(
            self.m.read("recall", self.path)["preferences"],
            ["Keep explanations concise", "Use English", "Prefer Chrome"],
        )
        self.assertFalse(self.m.read("profile", str(self.home / "other")))
        self.ingest("Mulai sekarang, gunakan browser Brave", 4)
        self.assertTrue(self.m.read("conflicts", self.path))
        self.assertIn("Prefer Chrome", self.m.read("recall", self.path)["preferences"])

    def test_global_review_only(self):
        self.ingest("untuk semua workspace, saya suka respon yang terperinci")
        self.assertFalse(self.m.read("profile", self.path))
        self.assertEqual(self.m.read("conflicts", self.path)[0]["status"], "approval")

    def test_no_activation_from_non_preferences(self):
        for i, msg in enumerate(
            [
                "Saya suka balasan yang pendek?",
                "mulai sekarang jangan gunakan browser Brave",
                "contoh saya lebih suka balas dalam bahasa inggris",
                "balas dengan bahasa Inggris kali ini",
                "i prefer detailed answers this time",
                "kalau perlu pakai browser chrome",
                "aku suka langsung eksekusi",
                "saya suka gunakan browser Brave untuk demo ini",
            ]
        ):
            self.ingest(msg, i)
        self.assertFalse(self.m.read("profile", self.path))

    def test_weak_overlap_is_searchable_but_not_recalled(self):
        self.m.run(
            "capture",
            path=self.path,
            title="Field notebook",
            reason="Compare research data samples",
            kind="website",
            url="https://example.org/field",
        )
        for query in ("traffic data signals", "research rocket", "???"):
            self.assertFalse(
                self.m.read("recall", self.path, query=query)["references"]
            )
        self.assertTrue(self.m.read("search", self.path, query="traffic data signals"))
        for query in ("field notebook", "research samples", "samples"):
            self.assertTrue(self.m.read("recall", self.path, query=query)["references"])

    def test_tag_evidence_requires_a_scoped_candidate(self):
        a = {"title": "Atlas", "reason": "Coastal data", "url": "https://example.org"}
        b = {"title": "Atlas", "reason": "Coastal data", "url": "https://example.com"}
        path = self.m.root / "discovery-tags.json"
        path.write_text("{", encoding="utf8")
        self.assertEqual(relevant_hits("coastal erosion", [a, b], self.m.root), [])
        path.write_text(json.dumps({a["url"]: "erosion"}), encoding="utf8")
        self.assertEqual(relevant_hits("coastal erosion", [a, b], self.m.root), [a])
        self.assertFalse(
            self.m.read("recall", self.path, query="coastal erosion")["references"]
        )
