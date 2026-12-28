import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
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
            self.assertNotIn(gh_tok, res_bad.stdout)
            self.assertNotIn(aws_key, res_bad.stdout)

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

    def test_extended_secret_patterns_and_risky_files(self):
        import secret_scan

        slack_tok = "xoxb-" + "1234567890-abcdef123456"
        stripe_tok = "sk_live_" + "1234567890abcdefghij1234"
        bearer_tok = "Bearer " + "AbCdEfGhIjKlMnOpQrStUvWxYz012345"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config.yaml"
            cfg.write_text(
                "\n".join(
                    [
                        f"slack: {slack_tok}",
                        f"stripe: {stripe_tok}",
                        f"auth: {bearer_tok}",
                        "api_key: supersecretvalue12345",
                    ]
                ),
                encoding="utf-8",
            )
            (root / "id_rsa").write_text("dummy key material\n", encoding="utf-8")
            findings = secret_scan.scan_path(root)
            kinds = {f["kind"] for f in findings}
            self.assertIn("slack_token", kinds)
            self.assertIn("stripe_live_key", kinds)
            self.assertIn("bearer_token", kinds)
            self.assertIn("config_secret", kinds)
            self.assertIn("risky_file", kinds)

    def test_underscore_secrets_multidot_env_and_unquoted_redaction(self):
        import secret_scan

        db_pw = "SuperSecretPassword1234"
        hf_tok = "hf_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env.production.local").write_text("FOO=bar\n", encoding="utf-8")
            (root / "app.py").write_text(
                f'DB_PASSWORD = "{db_pw}"\nHF = "{hf_tok}"\n',
                encoding="utf-8",
            )
            findings = secret_scan.scan_path(root)
            kinds = {f["kind"] for f in findings}
            self.assertIn("env_file", kinds)
            self.assertIn("generic_secret", kinds)
            self.assertIn("hf_token", kinds)

            red = secret_scan.redact_text(f'DB_PASSWORD = "{db_pw}" and api_key=rawunquotedsecret123456')
            self.assertNotIn(db_pw, red)
            self.assertNotIn("rawunquotedsecret123456", red)
            self.assertIn(" and api_key=[REDACTED:config_secret]", red)


class TestBrainIndex(unittest.TestCase):
    """saved-library and visual-ref import or run brain_index, so this is their contract."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "b.db"
        self.vault = Path(tmp.name) / "vault"
        self.card = self.vault / "resources" / "saved-local" / "a.md"
        self.card.parent.mkdir(parents=True)
        self.card.write_text(
            "---\ntitle: GalleryTest\nscope: reels\nstatus: active\nusefulness: high\n---\nBody\n",
            encoding="utf-8",
        )

    def rows(self, sql):
        with closing(sqlite3.connect(self.db)) as db:
            return db.execute(sql).fetchall()

    def test_sync_contract(self):
        import brain_index

        (self.vault / "Brain Local").mkdir()
        for name in ("LOOT.md", "INDEX.md", "HOT_MEMORY.md", "Discovery Inbox.md", "Brain Local/x.md"):
            (self.vault / name).write_text("# skipped\n", encoding="utf-8")
        self.assertEqual(brain_index.cmd_sync(self.vault, self.db, summaries=False), 1)
        self.assertEqual(self.rows("SELECT count(*) FROM notes_fts WHERE notes_fts MATCH 'GalleryTest'"), [(1,)])
        digest = hashlib.sha256(self.card.read_bytes()).hexdigest()
        self.assertEqual(
            self.rows("SELECT rel_path, sha256, scope, status, usefulness FROM notes"),
            [("resources/saved-local/a.md", digest, "reels", "active", "high")],
        )
        self.card.write_text("---\ntitle: Renamed\n---\nBody\n", encoding="utf-8")
        self.assertEqual(brain_index.cmd_sync(self.vault, self.db, full=True), 1)
        self.assertEqual(self.rows("SELECT title FROM notes"), [("Renamed",)])
        self.card.unlink()
        self.assertEqual(brain_index.cmd_sync(self.vault, self.db, summaries=False), 0)

    def test_sync_never_writes_vault(self):
        import brain_index

        before = sorted(self.vault.rglob("*"))
        brain_index.cmd_sync(self.vault, self.db)
        brain_index.cmd_sync(self.vault, self.db, summaries=False)
        self.assertEqual(sorted(self.vault.rglob("*")), before)
        with self.assertRaises(FileNotFoundError):
            brain_index.cmd_sync(self.vault / "missing", self.db)

    def test_cli_vault_sync(self):
        cmd = [sys.executable, str(SCRIPTS_DIR / "brain_index.py"), "--vault", str(self.vault), "--db", str(self.db), "sync"]
        subprocess.run(cmd, check=True, capture_output=True)
        self.assertEqual(self.rows("SELECT count(*) FROM notes"), [(1,)])

    def test_parse_frontmatter(self):
        import brain_index

        meta, body = brain_index.parse_frontmatter(
            '---\ntitle: "A: b"\ntags:\n  - x\n  - y # note\nseen_count: 2\nlist: [p, "q"]\n---\nBody\n'
        )
        self.assertEqual(meta, {"title": "A: b", "tags": ["x", "y"], "seen_count": 2, "list": ["p", "q"]})
        self.assertEqual(body, "Body\n")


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

            sub = claude_dir / "session-1" / "subagents"
            sub.mkdir(parents=True)
            (sub / "agent-1.jsonl").write_text("{}\n", encoding="utf-8")

            found = transcript.list_sessions(roots=[root / "claude"], limit=10)
            self.assertEqual(len(found), 1)
            self.assertEqual(Path(found[0]["path"]).name, "session-1.jsonl")

            out = transcript.read_transcript(sess, max_chars=500)
            self.assertNotIn(gh_tok, out)
            self.assertIn("[REDACTED", out)
            self.assertIn("[TRUNCATED", out)
            self.assertIn("How do I fix X?", out)

    def test_cli_read_survives_legacy_console_encoding(self):
        with tempfile.TemporaryDirectory() as tmp:
            sess = Path(tmp) / "s.jsonl"
            line = {"type": "user", "message": {"role": "user", "content": "a \u2192 b \U0001f916 \ud83d"}}
            sess.write_text(json.dumps(line) + "\n", encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k != "PYTHONUTF8"} | {"PYTHONIOENCODING": "cp1252"}
            cmd = [sys.executable, str(SCRIPTS_DIR / "transcript.py"), "read", str(sess)]
            out = subprocess.run(cmd, env=env, capture_output=True)
            self.assertEqual(out.returncode, 0, out.stderr.decode("utf-8", "replace"))
            self.assertIn("a \u2192 b \U0001f916", out.stdout.decode("utf-8"))

    def test_codex_antigravity_chunks_and_days_filter(self):
        import time
        import transcript

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Chunked file should be skipped
            chunk_dir = root / "antigravity" / "s1" / ".system_generated" / "logs" / "chunks" / "transcript"
            chunk_dir.mkdir(parents=True)
            (chunk_dir / "00000000.jsonl").write_text("{}\n", encoding="utf-8")

            # Antigravity real transcript
            ag_file = root / "antigravity" / "s1" / ".system_generated" / "logs" / "transcript.jsonl"
            ag_file.write_text(
                "\n".join(
                    [
                        json.dumps({"type": "SYSTEM_MESSAGE", "content": "ignore system"}),
                        json.dumps({"type": "USER_INPUT", "content": "Build brain skill"}),
                        json.dumps({"type": "PLANNER_RESPONSE", "content": "Done building brain skill."}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            # Codex real transcript (old mtime > 40 days)
            codex_dir = root / ".codex" / "sessions"
            codex_dir.mkdir(parents=True)
            cx_file = codex_dir / "rollout-old.jsonl"
            cx_file.write_text(
                "\n".join(
                    [
                        json.dumps({"type": "response_item", "payload": {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "dev prompt"}]}}),
                        json.dumps({"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Fix SQLite bug"}]}}),
                        json.dumps({"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Sanitize FTS5 query."}]}}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            old_ts = time.time() - 40 * 86400
            os.utime(cx_file, (old_ts, old_ts))

            recent = transcript.list_sessions(roots=[root], limit=10, days=30)
            self.assertEqual(len(recent), 1)
            self.assertEqual(Path(recent[0]["path"]).name, "transcript.jsonl")

            ag_out = transcript.read_transcript(ag_file)
            self.assertNotIn("ignore system", ag_out)
            self.assertIn("[user] Build brain skill", ag_out)
            self.assertIn("[assistant] Done building brain skill.", ag_out)

            cx_out = transcript.read_transcript(cx_file)
            self.assertNotIn("dev prompt", cx_out)
            self.assertIn("[user] Fix SQLite bug", cx_out)
            self.assertIn("[assistant] Sanitize FTS5 query.", cx_out)

            chunk = transcript.read_transcript(cx_file, chunk=1, chunk_size=600)
            self.assertIn("[CHUNK 1/1", chunk)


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

        for gone in ("brain_recall", "brain_capture", "Helium", "HOT_MEMORY"):
            self.assertNotIn(gone.lower(), text.lower())

        # No placeholders
        for bad in ("TODO", "lorem ipsum", "<your-name>"):
            self.assertNotIn(bad.lower(), text.lower())


if __name__ == "__main__":
    unittest.main()
