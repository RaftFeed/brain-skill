import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
sys.path.insert(0, str(SCRIPTS_DIR))


class TestSecretScan(unittest.TestCase):
    def test_detects_secrets_and_honors_allow(self):
        import secret_scan

        gh_tok = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
        aws_key = "AKIA" + "IOSFODNN7EXAMPLE"
        priv_hdr = "-----BEGIN " + "RSA PRIVATE KEY-----"
        cred_url = "https://admin:" + "s3cr3tpass@example.com/api"
        home_path = "C:\\Users\\" + "alice\\secret.txt"

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad = root / "leaky.md"
            bad.write_text(
                "\n".join(
                    [
                        f"token = {gh_tok}",
                        f"aws = {aws_key}",
                        priv_hdr,
                        f"url = {cred_url}",
                        f"path = {home_path}",
                        f"allowed = {gh_tok}  # brain:allow",
                    ]
                ),
                encoding="utf-8",
            )
            env_file = root / ".env"
            env_file.write_text("FOO=bar\n", encoding="utf-8")

            findings = secret_scan.scan_path(root)
            kinds = {f["kind"] for f in findings}
            self.assertIn("github_token", kinds)
            self.assertIn("aws_key", kinds)
            self.assertIn("private_key", kinds)
            self.assertIn("credential_url", kinds)
            self.assertIn("hardcoded_home_path", kinds)
            self.assertIn("env_file", kinds)
            # Only 1 github_token finding because second line has brain:allow
            gh_findings = [f for f in findings if f["kind"] == "github_token"]
            self.assertEqual(len(gh_findings), 1)

            res_bad = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "secret_scan.py"), str(root)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_bad.returncode, 1)

            clean_dir = root / "clean"
            clean_dir.mkdir()
            (clean_dir / "ok.md").write_text("# Clean Note\nJust normal text.\n", encoding="utf-8")
            res_ok = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "secret_scan.py"), str(clean_dir)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_ok.returncode, 0)

    def test_redact_text(self):
        import secret_scan

        sk_tok = "sk-" + "proj-1234567890abcdefghij1234567890"
        out = secret_scan.redact_text(f"use key {sk_tok} here")
        self.assertNotIn(sk_tok, out)
        self.assertIn("[REDACTED", out)


class TestBrainIndex(unittest.TestCase):
    def test_init_sync_search_dedupe_stats(self):
        import brain_index

        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "AI-Brain"
            db = Path(tmp) / "cache" / "brain.db"

            brain_index.cmd_init(vault)
            for sub in ("resources", "playbooks", "lessons", "decisions"):
                self.assertTrue((vault / sub).is_dir())
            self.assertTrue((vault / "INDEX.md").is_file())

            (vault / "playbooks" / "sqlite-fts5-fix.md").write_text(
                "---\n"
                "title: SQLite FTS5 Punctuation Sanitizer\n"
                "type: playbook\n"
                "tags: [sqlite, fts5, python]\n"
                "usefulness: high\n"
                "rarity: not-assessed\n"
                "status: active\n"
                "seen_count: 3\n"
                "---\n\n"
                "## Summary\nSanitize hyphens and colons before FTS5 MATCH.\n",
                encoding="utf-8",
            )
            (vault / "resources" / "cool-site.md").write_text(
                "---\n"
                "title: Cool Design Reference\n"
                "type: resource\n"
                "tags: [ui, css]\n"
                "usefulness: medium\n"
                "rarity: common\n"
                "status: active\n"
                "seen_count: 1\n"
                "---\n\n"
                "## Summary\nGreat typography examples.\n",
                encoding="utf-8",
            )

            count = brain_index.cmd_sync(vault, db)
            self.assertEqual(count, 2)
            index_text = (vault / "INDEX.md").read_text(encoding="utf-8")
            self.assertIn("SQLite FTS5 Punctuation Sanitizer", index_text)
            self.assertIn("Cool Design Reference", index_text)
            self.assertIn("rarity:common", index_text)

            # Punctuation in query should not crash FTS5
            hits = brain_index.cmd_search(db, "sqlite-fts5: sanitizer?", note_type="playbook", limit=5)
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["title"], "SQLite FTS5 Punctuation Sanitizer")

            dupes = brain_index.cmd_dedupe(db, "SQLite FTS5 Punctuation", limit=5)
            self.assertGreaterEqual(len(dupes), 1)
            self.assertEqual(dupes[0]["title"], "SQLite FTS5 Punctuation Sanitizer")

            stats = brain_index.cmd_stats(db)
            self.assertEqual(stats["total"], 2)
            self.assertEqual(stats["by_rarity"].get("common"), 1)
            self.assertEqual(stats["ship_candidates"], [])
            grad_titles = [g["title"] for g in stats["graduation_candidates"]]
            self.assertIn("SQLite FTS5 Punctuation Sanitizer", grad_titles)


class TestTranscript(unittest.TestCase):
    def test_list_and_read_jsonl_with_redaction_and_truncation(self):
        import transcript

        gh_tok = "ghp_" + "Z9y8X7w6V5u4T3s2R1q0P9o8N7m6L5k4J3i2"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            claude_dir = root / "claude" / "projA"
            claude_dir.mkdir(parents=True)
            sess = claude_dir / "session-1.jsonl"
            lines = [
                json.dumps({"type": "user", "message": {"role": "user", "content": "How do I fix X?"}}),
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {
                            "role": "assistant",
                            "content": f"Use token {gh_tok} " + ("padding " * 400),
                        },
                    }
                ),
            ]
            sess.write_text("\n".join(lines) + "\n", encoding="utf-8")

            found = transcript.list_sessions(roots=[root / "claude"], limit=10)
            self.assertEqual(len(found), 1)
            self.assertEqual(Path(found[0]["path"]).name, "session-1.jsonl")

            out = transcript.read_transcript(sess, max_chars=500)
            self.assertNotIn(gh_tok, out)
            self.assertIn("[REDACTED", out)
            self.assertIn("[TRUNCATED", out)
            self.assertIn("How do I fix X?", out)


class TestAgentSkillsSpec(unittest.TestCase):
    def test_skill_spec_compliance(self):
        skill_md = SKILL_DIR / "SKILL.md"
        self.assertTrue(skill_md.is_file(), "SKILL.md must exist")
        text = skill_md.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertLess(len(lines), 500, "SKILL.md must be < 500 lines")

        m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.DOTALL)
        self.assertIsNotNone(m, "YAML frontmatter required")
        fm = m.group(1)

        name_m = re.search(r"^name:\s*(.+)$", fm, re.MULTILINE)
        self.assertIsNotNone(name_m, "name required in frontmatter")
        name = name_m.group(1).strip().strip("\"'")
        self.assertEqual(name, SKILL_DIR.name)
        self.assertRegex(name, r"^[a-z0-9]+(-[a-z0-9]+)*$")
        self.assertLessEqual(len(name), 64)

        desc_m = re.search(r"^description:\s*(.+)$", fm, re.MULTILINE)
        self.assertIsNotNone(desc_m, "description required in frontmatter")

        # Check 1-level relative links resolve
        for link in re.findall(r"\[[^\]]+\]\(([^)]+)\)", text):
            if link.startswith(("http://", "https://", "#")):
                continue
            target = (SKILL_DIR / link).resolve()
            self.assertTrue(target.exists(), f"Broken relative link: {link}")
            rel_parts = Path(link).parts
            self.assertLessEqual(len(rel_parts), 2, f"Link deeper than 1 level: {link}")

        # No placeholders
        for bad in ("TODO", "lorem ipsum", "<your-name>"):
            self.assertNotIn(bad.lower(), text.lower())


if __name__ == "__main__":
    unittest.main()
