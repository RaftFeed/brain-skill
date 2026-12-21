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

    def test_yaml_block_list_comments_and_and_first_search(self):
        import brain_index

        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "AI-Brain"
            db = Path(tmp) / "cache" / "brain.db"
            brain_index.cmd_init(vault)
            (vault / "resources" / "a.md").write_text(
                "---\n"
                "title: Alpha Guide # inline comment\n"
                "type: resource\n"
                "tags:\n"
                "  - design\n"
                "  - oklch\n"
                "source: https://example.org/page#sec\n"
                "status: active\n"
                "---\n\n"
                "## Summary\nAlpha guide on oklch colors.\n",
                encoding="utf-8",
            )
            (vault / "resources" / "b.md").write_text(
                "---\n"
                "title: Beta Guide\n"
                "type: resource\n"
                "tags: [design]\n"
                "status: active\n"
                "---\n\n"
                "## Summary\nBeta design only.\n",
                encoding="utf-8",
            )
            brain_index.cmd_sync(vault, db)
            # AND-first should narrow to Alpha only
            and_hits = brain_index.cmd_search(db, "design oklch", limit=5)
            self.assertEqual(len(and_hits), 1)
            self.assertEqual(and_hits[0]["title"], "Alpha Guide")
            # OR fallback when AND has 0 matches
            or_hits = brain_index.cmd_search(db, "oklch beta", limit=5)
            self.assertEqual(len(or_hits), 2)
            # URL fragment preserved while inline comment stripped
            meta, _ = brain_index.parse_frontmatter((vault / "resources" / "a.md").read_text(encoding="utf-8"))
            self.assertEqual(meta["source"], "https://example.org/page#sec")
            self.assertEqual(meta["tags"], ["design", "oklch"])

    def test_v2_trigram_ebbinghaus_hot_memory_link_and_stats(self):
        import brain_index

        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "AI-Brain"
            db = Path(tmp) / "cache" / "brain.db"
            brain_index.cmd_init(vault)
            (vault / "playbooks" / "recent-port-fix.md").write_text(
                "---\n"
                "title: Recent Port Fix\n"
                "type: playbook\n"
                "tags: [cdp, windows]\n"
                "usefulness: high\n"
                "status: active\n"
                "seen_count: 2\n"
                "updated: 2026-12-13\n"
                "retire_when: Windows fixes WinNAT range\n"
                "---\n\n"
                "## Summary\nUse port 19225 when E_QUOTA_4021 or 9225 fails.\n\n"
                "## Links\n",
                encoding="utf-8",
            )
            (vault / "playbooks" / "old-port-fix.md").write_text(
                "---\n"
                "title: Old Port Fix\n"
                "type: playbook\n"
                "tags: [cdp, windows]\n"
                "usefulness: medium\n"
                "status: active\n"
                "seen_count: 1\n"
                "updated: 2024-01-01\n"
                "---\n\n"
                "## Summary\nOld note about cdp windows port 9225.\n",
                encoding="utf-8",
            )
            brain_index.cmd_sync(vault, db)

            hot = (vault / "HOT_MEMORY.md").read_bytes()
            self.assertLessEqual(len(hot), brain_index.HOT_MEMORY_MAX_BYTES)
            self.assertIn(b"Recent Port Fix", hot)

            # Trigram substring match on QUOTA inside E_QUOTA_4021
            tri_hits = brain_index.cmd_search(db, "QUOTA", limit=5)
            self.assertEqual(len(tri_hits), 1)
            self.assertEqual(tri_hits[0]["title"], "Recent Port Fix")
            self.assertIn("folder_context", tri_hits[0])
            self.assertIn("retention", tri_hits[0])

            # Ebbinghaus decay + importance ranks recent high-usefulness note above old note
            ranked = brain_index.cmd_search(db, "cdp windows", limit=5, hybrid=True)
            self.assertEqual(ranked[0]["title"], "Recent Port Fix")
            self.assertGreater(ranked[0]["retention"], ranked[1]["retention"])

            # Retroactive bidirectional wikilinks
            link_res = brain_index.cmd_link(vault, db, Path("playbooks/recent-port-fix.md"), limit=2, apply=True)
            self.assertIn("playbooks/old-port-fix.md", link_res["related"])
            self.assertIn("[[playbooks/old-port-fix.md]]", (vault / "playbooks" / "recent-port-fix.md").read_text(encoding="utf-8"))
            self.assertIn("[[playbooks/recent-port-fix.md]]", (vault / "playbooks" / "old-port-fix.md").read_text(encoding="utf-8"))

            stats = brain_index.cmd_stats(db)
            self.assertEqual(len(stats["repeat_moves_up"]), 1)
            self.assertEqual(len(stats["retire_check"]), 1)

    def test_v21_regressions_bm25_template_link_qmd_legacy_and_hot_bytes(self):
        import sqlite3
        from unittest import mock
        import brain_index

        # 1. note-template.md retire_when must parse as empty string
        tmpl_meta, _ = brain_index.parse_frontmatter(
            (SKILL_DIR / "assets" / "note-template.md").read_text(encoding="utf-8")
        )
        self.assertEqual(tmpl_meta.get("retire_when"), "")

        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "AI-Brain"
            db = Path(tmp) / "cache" / "brain.db"
            brain_index.cmd_init(vault)

            # 2. Isolated BM25 monotonicity (same date, same usefulness, same seen_count)
            (vault / "playbooks" / "strong.md").write_text(
                "---\ntitle: Redstring Broadsheet Layout\ntype: playbook\ntags: [redstring]\n"
                "usefulness: medium\nstatus: active\nupdated: 2026-12-13\n---\n\n"
                "## Summary\nRedstring broadsheet redstring layout guide.\n\n## Links\n\n## Appendix\nupdated: 2020-01-01\n",
                encoding="utf-8",
            )
            (vault / "playbooks" / "weak.md").write_text(
                "---\ntitle: General Guide\ntype: playbook\ntags: [redstring, css, typography]\n"
                "usefulness: medium\nstatus: active\nupdated: 2026-12-13\n---\n\n"
                "## Summary\nLong unrelated intro " + ("word " * 120) + "redstring.\n",
                encoding="utf-8",
            )
            # Same basename in lessons/ to test no basename collision in QMD
            (vault / "lessons" / "strong.md").write_text(
                "---\ntitle: Lesson Strong\ntype: lesson\ntags: [other]\nusefulness: high\nstatus: active\nupdated: 2026-12-13\n---\n\n"
                "## Summary\nUnrelated lesson.\n",
                encoding="utf-8",
            )
            # 25 extra long Unicode notes to test HOT_MEMORY <= 2048 bytes on disk
            for i in range(25):
                (vault / "resources" / f"extra-{i}.md").write_text(
                    f"---\ntitle: Extra Resource {i} — Unicode Title {'X' * 60}\ntype: resource\n"
                    "usefulness: low\nstatus: active\nupdated: 2026-12-13\n---\n\n"
                    f"## Summary\nExtra summary {i} — {'Y' * 90}.\n",
                    encoding="utf-8",
                )
            brain_index.cmd_sync(vault, db)

            hot_bytes = (vault / "HOT_MEMORY.md").read_bytes()
            self.assertLessEqual(len(hot_bytes), brain_index.HOT_MEMORY_MAX_BYTES)
            self.assertNotIn(b"\r\n", hot_bytes)

            bm_hits = brain_index.cmd_search(db, "redstring", note_type="playbook", limit=5)
            self.assertEqual(bm_hits[0]["title"], "Redstring Broadsheet Layout")

            # 3. cmd_link with partial tag overlap + mid-file ## Links + frontmatter-only updated:
            link_res = brain_index.cmd_link(vault, db, Path("playbooks/weak.md"), limit=2, apply=True)
            self.assertIn("playbooks/strong.md", link_res["related"])
            strong_txt = (vault / "playbooks" / "strong.md").read_text(encoding="utf-8")
            self.assertIn("- [[playbooks/weak.md]]\n\n## Appendix", strong_txt)
            self.assertIn("updated: 2020-01-01", strong_txt)

            # 4. QMD hybrid respects --type, relative path, and deduplicates duplicate chunk paths
            with mock.patch.object(
                brain_index,
                "_qmd_query",
                return_value=[
                    "qmd://ai-brain/lessons/strong.md",
                    "qmd://ai-brain/playbooks/strong.md",
                    "qmd://ai-brain/playbooks/weak.md",
                    "qmd://ai-brain/playbooks/weak.md",
                ],
            ):
                hyb = brain_index.cmd_search(db, "redstring", note_type="playbook", limit=5, hybrid=True)
                self.assertTrue(all(h["type"] == "playbook" for h in hyb))
                self.assertEqual(hyb[0]["title"], "Redstring Broadsheet Layout")
                # weak.md rank 2 + duplicate rank 3 must NOT stack above strong.md rank 1+4
                weak_hyb = next(h for h in hyb if h["title"] == "General Guide")
                self.assertLess(weak_hyb["score"], hyb[0]["score"])

            # 4b. Porter FTS5 AND hit must not be polluted by trigram OR fallback; inline list comments work
            meta_inline, _ = brain_index.parse_frontmatter("---\ntags: [a, b] # inline note\n---\nbody\n")
            self.assertEqual(meta_inline["tags"], ["a", "b"])
            (vault / "resources" / "porter-a.md").write_text(
                "---\ntitle: Configure sqlite\ntype: resource\nstatus: active\nupdated: 2026-12-13\n---\n## Summary\nConfigure sqlite database.\n",
                encoding="utf-8",
            )
            (vault / "resources" / "porter-b.md").write_text(
                "---\ntitle: Backup sqlite\ntype: resource\nstatus: active\nupdated: 2026-12-13\n---\n## Summary\nBackup sqlite database.\n",
                encoding="utf-8",
            )
            brain_index.cmd_sync(vault, db)
            porter_hits = brain_index.cmd_search(db, "configuring sqlite", note_type="resource", limit=5)
            self.assertEqual([h["title"] for h in porter_hits], ["Configure sqlite"])

            # 5. Legacy v1 DB read-only query does not wipe rows
            legacy_db = Path(tmp) / "cache" / "legacy.db"
            lconn = sqlite3.connect(str(legacy_db))
            lconn.execute(
                "CREATE VIRTUAL TABLE notes_fts USING fts5(path UNINDEXED, title, type, tags, usefulness, rarity, status, seen_count UNINDEXED, body)"
            )
            lconn.execute(
                "INSERT INTO notes_fts VALUES ('x.md', 'Legacy Note', 'lesson', 'sql', 'high', 'common', 'active', 1, 'Legacy sql fix')"
            )
            lconn.commit()
            lconn.close()
            self.assertEqual(len(brain_index.cmd_search(legacy_db, "sql", limit=5)), 1)
            self.assertEqual(brain_index.cmd_stats(legacy_db)["total"], 1)

    def test_v22_incremental_sync_scope_weighted_bm25_link_date_and_bounded_stats(self):
        import sqlite3
        import time
        import brain_index

        tmpl_meta, _ = brain_index.parse_frontmatter(
            (SKILL_DIR / "assets" / "note-template.md").read_text(encoding="utf-8")
        )
        self.assertEqual(tmpl_meta.get("scope"), "global")

        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "AI-Brain"
            db = Path(tmp) / "cache" / "brain.db"
            brain_index.cmd_init(vault)

            p_global_fresh = vault / "lessons" / "fresh-global.md"
            p_global_fresh.write_text(
                "---\ntitle: Fresh Global Rule\ntype: lesson\ntags: [sqlite, wal]\n"
                "usefulness: high\nstatus: active\nscope: global\nseen_count: 1\nupdated: 2026-12-20\n---\n\n"
                "## Summary\nEnable WAL mode for sqlite concurrency.\n",
                encoding="utf-8",
            )
            p_global_ancient = vault / "lessons" / "ancient-global.md"
            p_global_ancient.write_text(
                "---\ntitle: Ancient Global Note\ntype: lesson\ntags: [legacy]\n"
                "usefulness: high\nstatus: active\nscope: global\nseen_count: 2\nupdated: 2022-01-01\n---\n\n"
                "## Summary\nVery old note that should decay below fresh global notes.\n",
                encoding="utf-8",
            )
            p_proj_a = vault / "playbooks" / "alpha-retry.md"
            p_proj_a.write_text(
                "---\ntitle: Alpha Retry Policy\ntype: playbook\ntags: [retry, queue]\n"
                "usefulness: high\nstatus: active\nscope: proj-alpha\nseen_count: 5\nupdated: 2026-12-20\n---\n\n"
                "## Summary\nBackoff retry policy for proj-alpha worker queue.\n",
                encoding="utf-8",
            )
            p_proj_b = vault / "playbooks" / "beta-retry.md"
            p_proj_b.write_text(
                "---\ntitle: Beta Retry Policy\ntype: playbook\ntags: [retry, queue]\n"
                "usefulness: high\nstatus: active\nscope: proj-beta\nseen_count: 5\nupdated: 2026-12-20\n---\n\n"
                "## Summary\nBackoff retry policy for proj-beta worker queue.\n",
                encoding="utf-8",
            )
            p_stopword_noise = vault / "playbooks" / "generic-fix.md"
            p_stopword_noise.write_text(
                "---\ntitle: Generic Fix Guide\ntype: playbook\ntags: [misc]\n"
                "usefulness: medium\nstatus: active\nscope: global\nseen_count: 1\nupdated: 2026-12-20\n---\n\n"
                "## Summary\nHow to fix generic errors in any app.\n",
                encoding="utf-8",
            )

            # 1. Incremental sync: initial add -> no-op -> single edit -> delete
            s1 = brain_index._sync_vault(vault, db)
            self.assertEqual((s1["added"], s1["updated"], s1["deleted"]), (5, 0, 0))
            s2 = brain_index._sync_vault(vault, db)
            self.assertEqual((s2["added"], s2["updated"], s2["deleted"], s2["unchanged"]), (0, 0, 0, 5))

            # Verify WAL mode & normalized table
            conn = sqlite3.connect(str(db))
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            conn.close()

            # Touch content of 1 note -> only 1 updated
            time.sleep(0.02)
            p_proj_a.write_text(
                p_proj_a.read_text(encoding="utf-8") + "\nUnique token: XQ_ALPHA_9981.\n",
                encoding="utf-8",
            )
            s3 = brain_index._sync_vault(vault, db)
            self.assertEqual((s3["added"], s3["updated"], s3["deleted"], s3["unchanged"]), (0, 1, 0, 4))
            self.assertEqual(len(brain_index.cmd_search(db, "ALPHA_9981", limit=5)), 1)

            # Delete proj-beta -> trigger cleans FTS5 & trigram
            p_proj_b.unlink()
            s4 = brain_index._sync_vault(vault, db)
            self.assertEqual((s4["deleted"], s4["total"]), (1, 4))
            self.assertEqual(brain_index.cmd_search(db, "Beta", limit=5), [])

            # 2. HOT_MEMORY excludes project-scoped notes and decays ancient notes below fresh notes
            hot_text = (vault / "HOT_MEMORY.md").read_text(encoding="utf-8")
            self.assertNotIn("Alpha Retry Policy", hot_text)
            self.assertIn("Fresh Global Rule", hot_text)
            self.assertLess(hot_text.index("Fresh Global Rule"), hot_text.index("Ancient Global Note"))

            # 3. Scope search includes matching project + global, boosts project scope
            p_global_retry = vault / "playbooks" / "global-retry.md"
            p_global_retry.write_text(
                "---\ntitle: Global Retry Policy\ntype: playbook\ntags: [retry, queue]\n"
                "usefulness: high\nstatus: active\nscope: global\nseen_count: 1\nupdated: 2026-12-20\n---\n\n"
                "## Summary\nBackoff retry policy for worker queue.\n",
                encoding="utf-8",
            )
            p_other = vault / "playbooks" / "other-retry.md"
            p_other.write_text(
                "---\ntitle: Other Retry Policy\ntype: playbook\ntags: [retry, queue]\n"
                "usefulness: high\nstatus: active\nscope: proj-gamma\nseen_count: 5\nupdated: 2026-12-20\n---\n\n"
                "## Summary\nBackoff retry policy for proj-gamma worker queue.\n",
                encoding="utf-8",
            )
            brain_index.cmd_sync(vault, db)
            scoped = brain_index.cmd_search(db, "retry queue", scope="proj-alpha", limit=5)
            scoped_titles = [h["title"] for h in scoped]
            self.assertEqual(scoped_titles[0], "Alpha Retry Policy")
            self.assertIn("Global Retry Policy", scoped_titles)
            self.assertNotIn("Other Retry Policy", scoped_titles)

            # 4. OR fallback drops noisy stopwords ("how", "to", "fix")
            sw_hits = brain_index.cmd_search(db, "how to fix sqlite nonexistentterm", limit=5)
            self.assertEqual([h["title"] for h in sw_hits], ["Fresh Global Rule"])

            # 5. cmd_link preserves target note frontmatter `updated:` and honors min_score
            p_target_old = vault / "playbooks" / "target-old.md"
            p_target_old.write_text(
                "---\ntitle: Target Old Retry\ntype: playbook\ntags: [retry, queue]\n"
                "usefulness: medium\nstatus: active\nscope: global\nseen_count: 1\nupdated: 2024-05-01\n---\n\n"
                "## Summary\nOld retry queue notes.\n",
                encoding="utf-8",
            )
            brain_index.cmd_sync(vault, db)
            gated = brain_index.cmd_link(vault, db, Path("playbooks/global-retry.md"), limit=3, apply=False, min_score=0.99)
            self.assertEqual(gated["related"], [])
            linked = brain_index.cmd_link(vault, db, Path("playbooks/global-retry.md"), limit=5, apply=True)
            self.assertIn("playbooks/target-old.md", linked["related"])
            target_meta, _ = brain_index.parse_frontmatter(p_target_old.read_text(encoding="utf-8"))
            self.assertEqual(target_meta.get("updated"), "2024-05-01")

            # 6. Bounded stats returns exact counts while capping candidate lists
            for i in range(12):
                (vault / "resources" / f"hi-{i}.md").write_text(
                    f"---\ntitle: High Resource {i}\ntype: resource\nusefulness: high\n"
                    "status: active\nscope: global\nseen_count: 1\nupdated: 2026-12-20\n---\n\n"
                    f"## Summary\nHigh value resource {i}.\n",
                    encoding="utf-8",
                )
            brain_index.cmd_sync(vault, db)
            st_capped = brain_index.cmd_stats(db, top=3)
            self.assertGreaterEqual(st_capped["counts"]["graduation_candidates"], 15)
            self.assertEqual(len(st_capped["graduation_candidates"]), 3)
            st_all = brain_index.cmd_stats(db, top=0)
            self.assertEqual(len(st_all["graduation_candidates"]), st_capped["counts"]["graduation_candidates"])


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

            dig = transcript.digest_sessions(roots=[root], days=60, limit=10)
            self.assertEqual(len(dig), 2)

    def test_extract_urls_grep_and_chunk_read(self):
        import transcript

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ag_dir = root / "antigravity" / "s2" / ".system_generated" / "logs"
            ag_dir.mkdir(parents=True)
            ag_file = ag_dir / "transcript.jsonl"
            middle_pad = " filler " * 300
            ag_file.write_text(
                "\n".join(
                    [
                        json.dumps({"type": "USER_INPUT", "content": "Build redstring landing page"}),
                        json.dumps({"type": "GENERIC", "content": "tool output https://typewolf.com/guides and http://localhost:3000"}),
                        json.dumps({"type": "PLANNER_RESPONSE", "content": f"Check https://www.awwwards.com/sites/redstring {middle_pad} end."}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            # Swarm board.jsonl must be ignored
            swarm_dir = root / "antigravity" / "s2" / ".system_generated" / "swarm"
            swarm_dir.mkdir(parents=True)
            (swarm_dir / "board.jsonl").write_text(json.dumps({"type": "USER_INPUT", "content": "https://ignored-swarm.example.org"}) + "\n", encoding="utf-8")

            urls = transcript.extract_urls(roots=[root], days=30, filter_kw="redstring")
            url_set = {u["url"] for u in urls}
            self.assertIn("https://typewolf.com/guides", url_set)
            self.assertIn("https://www.awwwards.com/sites/redstring", url_set)
            self.assertNotIn("http://localhost:3000", url_set)
            self.assertNotIn("https://ignored-swarm.example.org", url_set)

            greps = transcript.grep_sessions("redstring", roots=[root], days=30)
            self.assertGreaterEqual(len(greps), 1)

            c2 = transcript.read_transcript(ag_file, chunk=2, chunk_size=600)
            self.assertIn("[CHUNK 2/", c2)

    def test_url_cleanup_noise_filter_and_summary(self):
        import transcript

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ag_dir = root / "antigravity" / "s3" / ".system_generated" / "logs"
            ag_dir.mkdir(parents=True)
            ag_file = ag_dir / "transcript.jsonl"
            ag_file.write_text(
                "\n".join(
                    [
                        json.dumps({"type": "USER_INPUT", "content": "Check https://styles.refero.design` and https://a.example.orghttps://b.example.org"}),
                        json.dumps({"type": "GENERIC", "content": "http://169.254.169.254/latest https://github.com/tobi/qmd/blob/main/README.md"}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            urls = transcript.extract_urls(roots=[root], days=30)
            url_set = {u["url"] for u in urls}
            self.assertIn("https://styles.refero.design", url_set)
            self.assertIn("https://a.example.org", url_set)
            self.assertIn("https://github.com/tobi/qmd/blob/main/README.md", url_set)
            self.assertNotIn("http://169.254.169.254/latest", url_set)

            summary = transcript.summarize_urls(urls, top=10)
            self.assertEqual(summary["top_github_repos"][0]["repo"], "https://github.com/tobi/qmd")
            domain_names = {d["domain"] for d in summary["top_domains"]}
            self.assertIn("styles.refero.design", domain_names)

    def test_detect_friction_corrections_errors_and_repeats(self):
        import transcript

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ag_dir = root / "antigravity" / "s4" / ".system_generated" / "logs"
            ag_dir.mkdir(parents=True)
            ag_file = ag_dir / "transcript.jsonl"
            ag_file.write_text(
                "\n".join(
                    [
                        json.dumps({"type": "USER_INPUT", "content": "<USER_REQUEST>\nbukan gitu, jangan pakai FTS5 OR terus\n</USER_REQUEST>"}),
                        json.dumps({"type": "USER_INPUT", "content": "Please run the migration script again now"}),
                        json.dumps({"type": "USER_INPUT", "content": "Please run the migration script again now"}),
                        json.dumps({"type": "GENERIC", "content": "Command exited with code 1\nModuleNotFoundError: No module named 'foo'"}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            fric = transcript.detect_friction(roots=[root], days=30)
            self.assertEqual(len(fric["user_corrections"]), 1)
            self.assertIn("bukan gitu", fric["user_corrections"][0]["snippet"])
            self.assertEqual(len(fric["repeated_prompts"]), 1)
            self.assertEqual(fric["repeated_prompts"][0]["count"], 2)
            self.assertEqual(len(fric["tool_error_clusters"]), 1)

    def test_friction_repeats_identical_crashes_and_ignores_assistant_prose(self):
        import transcript

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ag_dir = root / "antigravity" / "s5" / ".system_generated" / "logs"
            ag_dir.mkdir(parents=True)
            ag_file = ag_dir / "transcript.jsonl"
            lines = [
                json.dumps({"type": "USER_INPUT", "content": "No problem, please check logs"}),
                json.dumps({"type": "PLANNER_RESPONSE", "content": "In Python, catch PermissionError: and SyntaxError: cleanly."}),
                json.dumps({"type": "GENERIC", "content": "Exit code 1\nOSError: disk full"}),
            ] + [
                json.dumps({"type": "GENERIC", "content": "ValueError: bad column\nTypeError: expected int"})
                for _ in range(3)
            ]
            ag_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

            fric = transcript.detect_friction(roots=[root], days=30)
            self.assertEqual(len(fric["user_corrections"]), 0)
            self.assertEqual(len(fric["tool_error_clusters"]), 1)
            self.assertEqual(fric["tool_error_clusters"][0]["error_count"], 8)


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
