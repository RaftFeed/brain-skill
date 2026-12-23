import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import concepts
import health
from memory import Memory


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
