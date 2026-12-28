import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import brain_index
import concepts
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

    def test_saved_recall_without_global_leakage(self):
        folder = self.m.vault / "resources/saved-local"
        folder.mkdir(parents=True)
        for name, scope, status, quality in (
            ("clip", "reels", "active", "medium"),
            ("expired", "reels", "stale", "high"),
            ("weak", "reels", "active", "low"),
            ("private", "project", "active", "high"),
        ):
            (folder / f"{name}.md").write_text(
                f"---\ntitle: {name}\nscope: {scope}\nstatus: {status}\n"
                f"usefulness: {quality}\ntags: [scroll, pixel-art]\ndomain: motion-design\n"
                f'library_id: "reel:{name}"\n'
                f"---\n## Summary\nAnimation on scroll.\n\n## Evidence\nBasis · reel:{name}\n",
                encoding="utf8",
            )
        brain_index.cmd_sync(
            self.m.vault, self.m.root.parent / "brain.db", summaries=False
        )
        self.assertFalse((self.m.vault / "INDEX.md").exists())
        for query in ("animasi gulir", "pixel art", "motion", "scroll animation"):
            refs = self.m.read("recall", self.path, query=query)["references"]
            self.assertEqual([r["title"] for r in refs], ["clip"], query)
            self.assertEqual(refs[0]["verified"], "unverified")
            self.assertEqual(refs[0]["library_id"], "reel:clip")
            self.assertNotIn("rel_path", refs[0])
        for query in (
            "",
            "design",
            "referensi video",
            "konfigurasi VLAN",
            "pixel routing",
        ):
            self.assertFalse(
                self.m.read("recall", self.path, query=query)["references"], query
            )
        found = self.m.read("search", self.path, query="pixel")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["library_id"], "reel:clip")
        self.assertEqual(found[0]["rel_path"], "resources/saved-local/clip.md")
        self.assertNotIn("body", found[0])
        brain_index.cmd_sync(self.m.vault, self.m.root.parent / "brain.db", full=True)
        for summary in ("INDEX.md", "HOT_MEMORY.md"):
            self.assertNotIn("saved-local", (self.m.vault / summary).read_text("utf8"))

    def saved_card(self, name, title, summary, evidence):
        folder = self.m.vault / "resources/saved-local"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.md").write_text(
            f"---\ntitle: {title}\nscope: reels\nstatus: active\nusefulness: high\n"
            f"tags: [scroll, pixel-art]\n---\n## Summary\n{summary}\n\n## Evidence\n{evidence}\n",
            encoding="utf8",
        )

    def sync_vault(self):
        brain_index.cmd_sync(
            self.m.vault, self.m.root.parent / "brain.db", summaries=False
        )

    def test_three_saved_references_fit(self):
        for n in range(3):
            self.saved_card(
                f"ig-Example-{n:02}",
                f"Pixel art scroll {n} ".ljust(85, "x"),
                "Pixel art on scroll ".ljust(120, "y"),
                f"Basis · reel:Example-{n:02}",
            )
        self.sync_vault()
        out = self.m.read("recall", self.path, query="pixel art scroll")
        self.assertEqual(
            {r["library_id"] for r in out["references"]},
            {f"reel:Example-{n:02}" for n in range(3)},
        )
        self.assertLess(len(json.dumps(out, ensure_ascii=False).encode()), 950)

    def test_saved_reference_ids(self):
        # The id closes the card, so an id quoted earlier must not win.
        self.saved_card("one", "Pixel art scroll", "Like reel:Other", "Basis · reel:Ab_cd-")
        self.sync_vault()
        ref = self.m.read("recall", self.path, query="pixel art")["references"][0]
        self.assertEqual(ref["library_id"], "reel:Ab_cd-")
        self.saved_card("one", "Pixel art scroll", "Animation on scroll", "No id here")
        self.sync_vault()
        ref = self.m.read("recall", self.path, query="pixel art")["references"][0]
        self.assertNotIn("library_id", ref)
        self.assertEqual(ref["rel_path"], "resources/saved-local/one.md")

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


class ConceptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.m = Memory(home / "cache", home / "vault", home)
        self.addCleanup(self.m.close)
        self.a, self.b = str(home / "one"), str(home / "two")

    def save(self, path, title, reason):
        return self.m.run("capture", path=path, kind="tool", title=title, reason=reason)

    def test_scoped_cross_language_and_forget(self):
        ident = self.save(
            self.a, "Layered exploration", "Compare vector textures and patterns"
        )
        self.save(self.b, "Other layers", "Compare vector textures and patterns")
        with patch(
            "urllib.request.build_opener", side_effect=AssertionError("offline")
        ):
            refs = self.m.read("recall", self.a, query="pola vektor dan tekstur")[
                "references"
            ]
        self.assertEqual([r["title"] for r in refs], ["Layered exploration"])
        self.m.run("forget", ident=ident)
        self.assertEqual(
            self.m.read("recall", self.a, query="pola vektor dan tekstur")[
                "references"
            ],
            [],
        )

    def test_mixed_query_and_exact_title(self):
        self.save(self.a, "Katalog", "Membandingkan komponen antarmuka")
        self.save(self.a, "Design system", "Design system")
        got = self.m.read("recall", self.a, query="compare elemen interface")[
            "references"
        ]
        self.assertEqual(got[0]["title"], "Katalog")
        exact = self.m.read("recall", self.a, query="Design system")["references"]
        self.assertEqual(exact[0]["title"], "Design system")

    def test_only_vocabulary_expands(self):
        self.assertEqual(concepts.expand("unlisted-phrase OR *"), "")
        query = concepts.expand(" ".join(concepts.GROUPS))
        self.assertLessEqual(len(query.split(" OR ")), 48)
        self.assertNotIn("unlisted", concepts.expand('unlisted " OR charts*'))
        self.assertEqual(
            concepts.strength({"reference", "site"}, "website referensi"), 0
        )
        self.assertEqual(concepts.strength({"retrieval", "quality"}, "memory"), 0)
        self.assertEqual(concepts.concepts("grafik chart charts"), {"chart"})
