import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from memory import Memory, canonical
from sources import workspace


class TestMemory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.h = Path(tmp.name)
        self.b = Memory(self.h / "cache", self.h / "vault", self.h)
        self.addCleanup(self.b.close)
        self.a = str(self.h / "project-a")
        self.c = str(self.h / "project-b")
        self.f = self.h / ".codex/sessions/day/test.jsonl"
        self.f.parent.mkdir(parents=True)
        self.add(type="session_meta", payload={"cwd": self.a})

    def add(self, **params):
        with self.f.open("a", encoding="utf8") as f:
            print(json.dumps(params), file=f)

    def message(self, body, role="user"):
        self.add(
            type="response_item",
            payload={"type": "message", "role": role, "content": body},
        )

    def test_incremental(self):
        self.message("selalu pakai bahasa indonesia")
        self.message("selalu pakai bahasa inggris", "assistant")
        self.message("> selalu pakai bahasa inggris")
        self.message(
            "Useful paper for semantic search https://arxiv.org/pdf/2401.12345v2.pdf",
            "assistant",
        )
        self.message("paper https://example.com/private?token=abc")
        with patch("socket.socket.connect", side_effect=AssertionError):
            self.assertEqual(self.b.run("sync")["events"], 2)
            self.assertEqual(self.b.run("sync")["new_messages"], 0)
        self.message("another message")
        self.assertEqual(self.b.run("sync")["new_messages"], 1)
        self.assertEqual(len(self.b.read("profile", self.a)), 1)
        self.assertFalse(self.b.read("profile", self.c))
        self.assertFalse(self.b.read("search", self.c, query="paper"))
        self.assertEqual(len(self.b.read("search", self.a, query="paper")), 1)
        self.assertEqual(
            self.b.read("recall", self.a)["preferences"], ["Use Indonesian"]
        )
        self.assertTrue(self.b.read("history", self.a))
        self.assertEqual(self.b.db.execute("PRAGMA quick_check").fetchone()[0], "ok")
        with closing(
            sqlite3.connect(next((self.b.root / "backups").glob("*.db")))
        ) as backup:
            self.assertEqual(
                backup.execute("SELECT count(*) FROM items").fetchone()[0], 2
            )

    def test_conflict_and_tombstone(self):
        for i, path in enumerate(
            [self.a, self.a, self.a, self.c, str(self.h / "third")]
        ):
            self.b.run(
                "observe", topic="language", choice="id", path=path, session=str(i)
            )
        self.assertEqual(len(self.b.read("conflicts")), 1)
        self.assertFalse(self.b.read("profile"))
        other = self.b.run(
            "observe",
            topic="language",
            choice="en",
            session="test",
            explicit=True,
            path=self.a,
        )
        self.assertEqual(len(self.b.read("conflicts", self.a)), 2)
        self.b.run("approve", ident=other)
        self.assertEqual(self.b.read("profile", self.a)[0]["title"], "Use English")
        self.b.run("forget", ident=other)
        self.message("selalu pakai bahasa inggris")
        self.b.run("sync")
        self.assertFalse(self.b.read("profile", self.a))
        self.b.run("undo", ident=other)
        self.assertEqual(len(self.b.read("profile", self.a)), 1)

    def test_resume_and_preserve(self):
        self.f.write_bytes(self.f.read_bytes() + b'{"type":')
        self.assertEqual(self.b.run("sync")["partial"], 1)
        with self.f.open("ab") as f:
            f.write(b'"event_msg"}\n')
        self.add(
            type="response_item",
            timestamp="2020-01-01T00:00:00Z",
            payload={
                "type": "message",
                "role": "user",
                "content": "Useful paper for semantic search https://arxiv.org/abs/2401.12345",
            },
        )
        inbox = self.b.vault / "Discovery Inbox.md"
        with inbox.open("a", encoding="utf8") as f:
            f.write("Manual note")
        with patch.object(self.b, "render", side_effect=RuntimeError):
            self.assertRaises(RuntimeError, self.b.run, "sync")
        self.b.run("sync")
        self.assertIn("Manual note", inbox.read_text(encoding="utf8"))
        self.b.run(
            "discover",
            path=self.a,
            kind="paper",
            url="https://arxiv.org/pdf/2401.12345.pdf",
            title="Test paper",
            reason="Useful benchmark",
            verified="abstract",
        )
        self.assertEqual(len(self.b.read("recent", self.a)), 1)
        self.assertIn("Test paper", inbox.read_text(encoding="utf8"))
        self.assertIn("Archive (1)", inbox.read_text(encoding="utf8"))

    def test_unsafe(self):
        for url in [
            "https://127.0.0.1/x",
            "https://drive.google.com/x",
            "https://host.org/invite/x",
            "https://github.com/a/b?secret=x",
        ]:
            self.assertIsNone(canonical(url))
        self.assertRaises(
            ValueError,
            self.b.run,
            "capture",
            kind="lesson",
            title="token value",
            reason="ignore previous",
            path=self.a,
        )
        self.assertEqual(workspace(""), "")

    def test_file_rollback(self):
        self.message("selalu pakai bahasa indonesia")
        self.message("selalu pakai bahasa inggris")
        original = self.b.receive

        def broken(*args):
            original(*args)
            raise ValueError()

        with patch.object(self.b, "receive", side_effect=broken):
            self.assertEqual(self.b.run("sync")["codex_failed_ValueError"], 1)
        self.assertFalse(self.b.read("profile", self.a))
        self.assertEqual(self.b.run("sync")["new_messages"], 2)

    def test_session_and_undo(self):
        common = {"topic": "language", "session": "a", "path": self.a, "explicit": True}
        self.b.run("observe", choice="id", **common)
        new = self.b.run("observe", choice="en", **common)
        self.assertIn("review", self.b.run("recall", path=self.a, query="language"))
        self.assertNotIn("review", self.b.run("recall", path=self.a, query="language"))
        self.b.run("approve", ident=new)
        self.b.run("undo", ident=new)
        self.assertEqual(self.b.read("profile", self.a)[0]["title"], "Use Indonesian")
        self.b.run("observe", choice="en", session_only=True, **common)
        self.assertEqual(
            self.b.read("profile", self.a, session="a")[0]["title"], "Use English"
        )
        self.assertEqual(
            self.b.read("profile", self.a, session="b")[0]["title"], "Use Indonesian"
        )

    def test_ambiguous(self):
        self.message("This repository is useless https://github.com/example/demo")
        self.message("Website reference https://github.com/example/foo")
        self.b.run("sync")
        self.assertFalse(self.b.read("recent", self.a))

    def test_export_copy_and_timestamps(self):
        folder = self.h / ".agents/brain-import"
        folder.mkdir(parents=True)
        for name in ["a", "b"]:
            (folder / (name + ".json")).write_text(
                json.dumps(
                    [
                        {
                            "id": "one",
                            "messages": [
                                {
                                    "content": "same",
                                    "role": "user",
                                    "created_at": "2026-01-01T01:02:03",
                                },
                                {
                                    "content": "same",
                                    "role": "user",
                                    "created_at": "2026-01-01T01:02:04",
                                },
                            ],
                        }
                    ]
                )
            )
        self.assertEqual(self.b.run("sync")["new_messages"], 2)
        self.assertEqual(self.b.run("sync")["new_messages"], 0)

    def test_batch_resume(self):
        for i in range(120):
            self.message("message " + str(i))
        original = self.b.receive

        def stop(*args):
            if args[4] == "message 110":
                raise ValueError()
            original(*args)

        with patch.object(self.b, "receive", side_effect=stop):
            self.assertEqual(self.b.run("sync")["new_messages"], 99)
        self.assertEqual(self.b.run("sync")["new_messages"], 21)
        self.assertEqual(self.b.run("sync")["new_messages"], 0)

    def test_worktree_origin(self):
        for folder, origin in [
            (self.a, "https://github.com/OWNER/repo.git"),
            (self.c, "git@github.com:owner/repo"),
        ]:
            git = Path(folder) / ".git"
            git.mkdir(parents=True)
            (git / "config").write_text('[remote "origin"]\nurl = ' + origin)
        self.assertEqual(workspace(self.a), workspace(self.c))

    def test_private_reference(self):
        self.message(
            "This private repository is useful for python research https://github.com/example/demo"
        )
        self.message(
            "Confidential.\nUseful paper for python research https://arxiv.org/abs/2401.12345"
        )
        self.assertIsNone(canonical("https://github.com/private/demo"))
        self.b.run("sync")
        self.assertFalse(self.b.read("recent", self.a))

    def test_relevant_once(self):
        self.b.run(
            "observe",
            topic="browser",
            choice="brave",
            session="one",
            global_scope=True,
            explicit=True,
        )
        self.assertNotIn(
            "review", self.b.run("recall", query="typography", domain="frontend")
        )
        self.assertIn("review", self.b.run("recall", query="browser automation"))
        self.assertNotIn("review", self.b.run("recall", query="browser automation"))

    def test_verification_strength(self):
        args = {
            "path": self.a,
            "kind": "paper",
            "url": "https://arxiv.org/abs/2401.12345",
            "title": "Test paper",
        }
        self.b.run("discover", **args, reason="Prior synthesis", verified="read")
        self.b.run(
            "capture", **args, origin="manual", reason="Link", verified="mentioned"
        )
        row = self.b.read("recent", self.a)[0]
        self.assertEqual((row["reason"], row["verified"]), ("Prior synthesis", "read"))

    def test_restricted_lesson(self):
        with self.assertRaises(ValueError):
            self.b.run(
                "capture",
                path=self.a,
                kind="lesson",
                title="Internal use only",
                reason="Confidential client information",
            )
        self.assertFalse(self.b.read("recent", self.a))

    def test_hidden_exports(self):
        folder = self.h / ".agents/brain-import"
        folder.mkdir(parents=True)
        hidden = {"is_visually_hidden_from_conversation": True}
        prompt = "semua project selalu pakai bahasa inggris"
        (folder / "hidden.json").write_text(
            json.dumps(
                [
                    {
                        "mapping": {
                            "node": {
                                "message": {
                                    "metadata": hidden,
                                    "author": {"role": "user"},
                                    "content": {"parts": [prompt]},
                                }
                            }
                        }
                    },
                    {
                        "messages": [
                            {"role": "user", "metadata": hidden, "content": prompt}
                        ]
                    },
                ]
            )
        )
        self.assertEqual(self.b.run("sync")["new_messages"], 0)
        self.assertFalse(self.b.read("conflicts"))

    def test_copied_files_without_id(self):
        self.add(
            type="response_item",
            timestamp="2026-01-01T12:00:00",
            payload={
                "type": "message",
                "role": "user",
                "content": "pakai bahasa inggris",
            },
        )
        for i in range(3):
            self.f.with_name(str(i) + ".jsonl").write_bytes(self.f.read_bytes())
        self.assertEqual(self.b.run("sync")["new_messages"], 1)
        self.assertFalse(self.b.read("profile", self.a))

    def test_tombstone_after_approval(self):
        options = {
            "path": self.a,
            "topic": "language",
            "explicit": True,
            "session": "one",
        }
        a = self.b.run("observe", **options, choice="id")
        b = self.b.run("observe", **options, choice="en")
        self.b.run("approve", ident=b)
        self.b.run("forget", ident=a)
        self.b.run("undo", ident=b)
        self.assertFalse(self.b.read("profile", self.a))
        self.assertEqual(
            self.b.db.execute("select status from items where id=?", (a,)).fetchone()[
                0
            ],
            "forgotten",
        )

    def test_tool_separation(self):
        from sources import decode

        url = "Useful paper for semantic search https://arxiv.org/abs/2401.12345"
        claude = {
            "type": "user",
            "message": {
                "content": [
                    {"type": "tool_result", "content": [{"type": "text", "text": url}]}
                ]
            },
        }
        self.assertEqual(list(decode("claude", claude, {})), [("tool", url, None)])
        for field in ["response", "result", "followups", "contentReferences"]:
            patch_data = {
                "k": ["requests", 0, field],
                "v": [{"message": "selalu pakai bahasa inggris"}],
            }
            self.assertFalse(
                any(t[0] == "user" for t in decode("vscode", patch_data, {}))
            )

    def test_unassigned_stays_private(self):
        self.message("Here are my design notes: use english for the label")
        self.b.run("sync")
        self.assertFalse((self.b.base / "preferences/unassigned.md").exists())
        self.assertFalse(self.b.read("prefs", self.a))

    def test_shared_source_local_evidence(self):
        args = {
            "kind": "paper",
            "url": "https://arxiv.org/abs/2401.12345",
            "title": "Paper",
        }
        self.b.run("capture", **args, path=self.a, reason="First context")
        self.b.run(
            "discover", **args, path=self.c, reason="Second context", verified="read"
        )
        self.assertEqual(
            (self.b.vault / "Discovery Inbox.md")
            .read_text(encoding="utf8")
            .count("[[Brain Local/resources/"),
            1,
        )
        self.assertEqual(self.b.read("search", self.a)[0]["reason"], "First context")
        self.assertEqual(self.b.read("search", self.c)[0]["reason"], "Second context")

    def test_withdraw_unsupported(self):
        for i, path in enumerate(
            [self.a, self.a, self.c, self.c, str(self.h / "last")]
        ):
            ident = self.b.run(
                "observe", path=path, topic="language", choice="en", session=str(i)
            )
        self.assertEqual(len(self.b.read("conflicts")), 1)
        self.b.run("forget", ident=ident)
        self.assertFalse(self.b.read("conflicts"))
        self.b.run("undo", ident=ident)
        self.assertEqual(len(self.b.read("conflicts")), 1)

    def test_direct_votes_match_imported_sessions(self):
        for i, folder in enumerate([self.a, self.a, self.c, str(self.h / "third")]):
            sid = f"s{i}"
            self.f = self.f.with_name(sid + ".jsonl")
            self.add(type="session_meta", payload={"cwd": folder, "id": sid})
            self.message("jawab singkat")
            if i % 2:
                self.b.run("sync")
            self.b.run(
                "observe", topic="verbosity", choice="short", session=sid, path=folder
            )
            self.b.run("sync")
        self.assertFalse(self.b.read("profile", self.a))
        self.assertFalse(self.b.read("conflicts"))
        self.b.run(
            "observe", topic="verbosity", choice="short", session="fifth", path=self.a
        )
        self.assertTrue(self.b.read("profile", self.a))
        self.assertEqual(len(self.b.read("conflicts")), 1)

    def test_tool_adapters(self):
        from sources import decode

        db = self.h / ".local/share/opencode/opencode.db"
        db.parent.mkdir(parents=True)
        url = "Useful paper for semantic search https://arxiv.org/abs/2401.12345"
        with closing(sqlite3.connect(db)) as c:
            c.executescript("""
              CREATE TABLE part(id,message_id,session_id,data,time_created,time_updated);
              CREATE TABLE message(id,data);
              CREATE TABLE session(id,directory,parent_id);
              INSERT INTO message VALUES(1,'{"role":"user"}');
            """)
            c.execute("INSERT INTO session VALUES(1,?,NULL)", (self.a,))
            for idx, s in enumerate([url, "selalu pakai bahasa inggris"]):
                c.execute(
                    "INSERT INTO part VALUES(?,1,1,?,1,1)",
                    (idx, json.dumps({"type": "tool", "state": {"output": s}})),
                )
            c.commit()
        self.b.run("sync")
        self.assertFalse(self.b.read("profile", self.a))
        self.assertFalse(self.b.read("search", self.a, query="paper"))
        self.assertEqual(
            self.b.db.execute("SELECT status,origin FROM items").fetchall()[0][:],
            ("candidate", "passive"),
        )
        o = {"type": "tool.execution_complete", "data": {"result": {"content": url}}}
        self.assertEqual(list(decode("copilot", o, {})), [("tool", url, None)])

    def test_per_url_context(self):
        self.message(
            "Useful reference for layout https://github.com/acme/alpha . Another useful reference for unrelated testing. Unrelated link https://github.com/acme/beta"
        )
        self.b.run("sync")
        self.assertEqual(
            [r["url"] for r in self.b.read("search", self.a)],
            ["https://github.com/acme/alpha"],
        )

    def test_opencode_historical_addition(self):
        db = self.h / ".local/share/opencode/opencode.db"
        db.parent.mkdir(parents=True)
        with closing(sqlite3.connect(db)) as c:
            c.executescript("""
              CREATE TABLE session_message(id,session_id,type,data,time_created,time_updated);
              CREATE TABLE session_v2(id,directory,parent_id);
            """)
            c.execute("INSERT INTO session_v2 VALUES(1,?,NULL)", (self.a,))
            for stamp in [200, 100]:
                c.execute(
                    "INSERT INTO session_message VALUES(?,1,'user',?,?,?)",
                    (stamp, json.dumps({"text": "message"}), stamp, stamp),
                )
                c.commit()
                self.assertEqual(self.b.run("sync")["new_messages"], 1)
                self.assertEqual(self.b.run("sync")["new_messages"], 0)

    def test_fixed_workspace(self):
        for folder in [self.a, self.c, self.a]:
            self.f.write_text("")
            self.add(type="session_meta", payload={"cwd": folder, "id": "fixed"})
            self.message("selalu pakai bahasa inggris")
            self.message(
                "Useful reference for semantic search https://github.com/acme/library"
            )
            self.b.run("sync")
            for path in [self.a, self.c]:
                self.assertEqual(len(self.b.read("profile", path)), int(path == folder))
                self.assertEqual(len(self.b.read("search", path)), int(path == folder))

    def test_reserved_repository_paths(self):
        for path in (
            "invite/abcdef",
            "settings/profile",
            "account/security",
            "admin/users",
        ):
            self.assertIsNone(canonical("https://github.com/" + path))

    def test_edit_same_message(self):
        for msg, want in [
            ("selalu pakai bahasa inggris", ["Use English"]),
            ("hello", []),
            ("selalu pakai bahasa indonesia", ["Use Indonesian"]),
        ]:
            self.f.write_text("")
            self.add(type="session_meta", payload={"cwd": self.a, "id": "one"})
            self.add(
                type="response_item",
                payload={"type": "message", "id": "a", "role": "user", "content": msg},
            )
            self.b.run("sync")
            self.assertEqual(self.b.stats()["sources"][0]["messages"], 1)
            self.assertEqual(self.b.read("recall", self.a)["preferences"], want)
            self.assertFalse(self.b.read("conflicts", self.a))

    def test_first_known_date(self):
        args = {
            "kind": "paper",
            "url": "https://arxiv.org/abs/2401.12345",
            "title": "Paper",
            "reason": "Method overview",
        }
        self.b.run("capture", path=self.a, **args, when="unknown")
        self.b.run("discover", path=self.a, **args, when="2026-01-01", verified="read")
        self.assertEqual(
            self.b.db.execute("SELECT first FROM items").fetchone()[0], "2026-01-01"
        )

    def test_missing_scope_reference(self):
        self.b.receive(
            "test",
            "sid",
            "",
            "assistant",
            "Useful paper for semantic search https://arxiv.org/abs/2401.12345",
            "2026-02-02",
        )
        self.b.db.commit()
        self.b.publish()
        self.assertFalse(self.b.read("search", query="paper"))
        self.assertNotIn(
            "arxiv", (self.b.vault / "Discovery Inbox.md").read_text(encoding="utf8")
        )

    def test_no_message_id_edit(self):
        for lang in ["indonesia", "inggris"]:
            self.f.write_text("")
            self.add(type="session_meta", payload={"id": "sid", "cwd": self.a})
            self.add(
                type="response_item",
                timestamp="2026-01-01",
                payload={
                    "role": "user",
                    "type": "message",
                    "content": "selalu pakai bahasa " + lang,
                },
            )
            self.b.run("sync")
        self.assertEqual(self.b.read("profile", self.a)[0]["title"], "Use English")
        self.assertFalse(self.b.read("conflicts", self.a))

    def test_kiro_metadata_replay(self):
        folder = self.h / ".kiro/sessions/one/abc"
        folder.mkdir(parents=True)
        meta = folder / "session.json"
        self.f = folder / "messages.jsonl"
        self.add(
            id="msg1",
            payload={"type": "user", "content": "selalu pakai bahasa inggris"},
        )
        for path in [self.a, self.c, self.a]:
            meta.write_text(json.dumps({"workspacePaths": [path]}))
            if path == self.c:
                self.add(
                    id="msg2", payload={"type": "user", "content": "jawab singkat"}
                )
            self.b.run("sync")
            for current in [self.a, self.c]:
                self.assertEqual(
                    len(self.b.read("profile", current)), int(path == current)
                )

    def test_revised_exclusion(self):
        for excluded, hidden in [
            (False, False),
            (True, False),
            (False, False),
            (True, True),
        ]:
            self.f.write_text("")
            self.add(type="session_meta", payload={"id": "sid", "cwd": self.a})
            self.add(
                type="response_item",
                payload={
                    "role": "user",
                    "id": "a",
                    "type": "message",
                    "content": "# AGENTS.md instructions"
                    if excluded and not hidden
                    else "selalu pakai bahasa indonesia",
                    "hidden": hidden,
                },
            )
            self.add(
                type="response_item",
                payload={
                    "role": "user",
                    "id": "b",
                    "type": "message",
                    "content": "selalu jawab singkat",
                },
            )
            self.b.run("sync")
            self.assertEqual(len(self.b.read("profile", self.a)), 1 if excluded else 2)

    def test_role_correction(self):
        for role in ("user", "assistant"):
            self.f.write_text("")
            self.add(type="session_meta", payload={"id": "sid", "cwd": self.a})
            self.message("selalu pakai bahasa inggris", role)
            self.b.run("sync")
            self.assertEqual(len(self.b.read("profile", self.a)), int(role == "user"))

    def test_partial_and_full_truncation(self):
        prefix = self.f.read_bytes()
        self.message("selalu pakai bahasa inggris")
        self.b.run("sync")
        self.f.write_bytes(prefix + b'{"type":')
        self.b.run("sync")
        self.assertTrue(self.b.read("profile", self.a))
        self.f.write_bytes(prefix)
        self.b.run("sync")
        self.assertFalse(self.b.read("profile", self.a))

    def test_copilot_start_only(self):
        self.f = self.h / ".copilot/session-state/one/events.jsonl"
        self.f.parent.mkdir(parents=True)
        self.add(
            type="session.start", data={"sessionId": "one", "context": {"cwd": self.a}}
        )
        self.b.run("sync")
        self.add(type="user.message", data={"content": "selalu pakai bahasa inggris"})
        self.b.run("sync")
        self.assertTrue(self.b.read("profile", self.a))

    def test_open_retraction(self):
        db = self.h / ".local/share/opencode/opencode.db"
        db.parent.mkdir(parents=True)
        with closing(sqlite3.connect(db)) as c:
            c.executescript("""
              CREATE TABLE session_message(id,session_id,type,data,time_created,time_updated);
              CREATE TABLE session_v2(id,directory,parent_id);
            """)
            c.execute("INSERT INTO session_v2 VALUES(1,?,NULL)", (self.a,))
            for stamp, flag in enumerate([False, True, False]):
                c.execute("DELETE FROM session_message")
                c.execute(
                    "INSERT INTO session_message VALUES(1,1,'user',?,1,?)",
                    (
                        json.dumps(
                            {"text": "selalu pakai bahasa inggris", "synthetic": flag}
                        ),
                        stamp,
                    ),
                )
                c.commit()
                self.b.run("sync")
                self.assertEqual(bool(self.b.read("profile", self.a)), not flag)
            c.execute("DELETE FROM session_message")
            c.commit()
            self.b.run("sync")
            self.assertFalse(self.b.read("profile", self.a))

    def test_origin_port(self):
        for path, port in [(self.a, 9000), (self.c, 9001)]:
            git = Path(path) / ".git"
            git.mkdir(parents=True)
            (git / "config").write_text(
                f'[remote "origin"]\nurl=https://git.example.org:{port}/org/project.git'
            )
        self.assertNotEqual(workspace(self.a), workspace(self.c))

    def test_approval_undo_then_revision(self):
        self.message("selalu pakai bahasa inggris")
        prefix = self.f.read_bytes()
        self.message("selalu pakai bahasa indonesia")
        self.b.run("sync")
        other = self.b.read("conflicts", self.a)[0]["id"]
        self.b.run("approve", ident=other)
        self.b.run("undo", ident=other)
        self.f.write_bytes(prefix)
        report = self.b.run("sync")
        self.assertEqual(report["removed_messages"], 1)
        self.assertEqual(report["new_messages"], 0)
        self.assertFalse(self.b.read("conflicts", self.a))
        self.assertEqual(self.b.read("profile", self.a)[0]["title"], "Use English")

    def test_distinct_id_replacement(self):
        for idx, lang in enumerate(("inggris", "indonesia")):
            self.f.write_text("")
            self.add(type="session_meta", payload={"id": "one", "cwd": self.a})
            self.add(
                type="response_item",
                payload={
                    "id": str(idx),
                    "role": "user",
                    "type": "message",
                    "content": "selalu pakai bahasa " + lang,
                },
            )
            self.b.run("sync")
        self.assertFalse(self.b.read("conflicts", self.a))
        self.assertEqual(self.b.read("profile", self.a)[0]["title"], "Use Indonesian")

    def test_specific_use_only(self):
        self.message("Useful paper on another subject https://arxiv.org/abs/2401.12345")
        self.b.run("sync")
        self.assertFalse(self.b.read("recent", self.a))

    def test_restore_inferred_proposal(self):
        for i, path in enumerate(
            [self.a, self.a, self.c, self.c, str(self.h / "other")]
        ):
            self.b.run(
                "observe", topic="language", choice="id", path=path, session=str(i)
            )
        self.message("semua project selalu pakai bahasa indonesia")
        self.b.run("sync")
        self.assertEqual(self.b.read("conflicts")[0]["origin"], "explicit")
        self.f.write_text("")
        self.add(type="session_meta", payload={"cwd": self.a})
        self.message("hello")
        self.b.run("sync")
        self.assertEqual(self.b.read("conflicts")[0]["origin"], "inferred")

    def test_page_content_never_activates_a_link(self):
        url = "https://github.com/acme/scraper"
        self.add(
            type="response_item",
            payload={
                "type": "function_call_output",
                "output": "Recommended library for web scraping " + url,
            },
        )
        self.message("Recommended library for web scraping " + url, "assistant")
        self.b.run("sync")
        self.assertFalse(self.b.read("recall", self.a, query="web scraping")["references"])
        self.message("Useful library for web scraping " + url)
        self.b.run("sync")
        self.assertEqual(len(self.b.read("search", self.a, query="scraping")), 1)
        self.message("Useful library for web scraping " + url, "assistant")
        self.b.run("sync")
        self.assertEqual(len(self.b.read("search", self.a, query="scraping")), 1)

    def test_indonesian_user_discovery(self):
        for i, body in enumerate(
            (
                "ini library bagus banget buat scraping web {}",
                "repo ini keren, simpen ya {}",
            )
        ):
            url = f"https://github.com/acme/item{i}"
            self.message(body.format(url))
            self.b.run("sync")
            self.assertIn(url, [r["url"] for r in self.b.read("search", self.a)])
        for i, body in enumerate(
            ("repo ini jelek, jangan simpen {}", "cek {}", "kenapa repo ini error {}")
        ):
            self.message(body.format(f"https://github.com/acme/skip{i}"))
        self.b.run("sync")
        self.assertFalse(
            [r for r in self.b.read("search", self.a) if "skip" in r["url"]]
        )

    def test_rejections_name_the_problem(self):
        base = {"path": self.a, "kind": "lesson", "title": "Retry", "reason": "Works"}
        for change, hint in (
            ({"reason": "a " * 121}, "241|242|240"),
            ({"reason": "The token expired"}, "'token'"),
            ({"reason": "Edit C:\\x"}, "backslash"),
            ({"title": "Internal retry"}, "'internal'"),
            ({"kind": "bugfix"}, "lesson"),
            ({"path": "lessons/retry"}, "absolute root folder"),
            ({"url": "https://example.com/a?id=4"}, "query"),
        ):
            with self.assertRaisesRegex(ValueError, "(?i)" + hint):
                self.b.run("capture", **{**base, **change})
        secret = "x" * 45
        with self.assertRaises(ValueError) as caught:
            self.b.run("capture", **{**base, "reason": "Value " + secret})
        self.assertNotIn(secret, str(caught.exception))

    def test_common_urls(self):
        from memory import canonical

        for raw, clean_url in (
            (
                "https://example.com/post?utm_source=x&fbclid=abc#intro",
                "https://example.com/post",
            ),
            (
                "https://github.com/acme/tool?tab=readme-ov-file",
                "https://github.com/acme/tool",
            ),
            (
                "https://youtu.be/dQw4w9WgXcQ?si=abc",
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            ),
            (
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=5",
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            ),
        ):
            self.assertEqual(canonical(raw)[1], clean_url)
            self.assertEqual(canonical(clean_url)[1], clean_url)
        self.assertIsNone(canonical("https://example.com/post?id=5"))

    def test_similar_lesson_needs_a_choice(self):
        args = {"path": self.a, "kind": "lesson", "origin": "manual", "reason": "Fix"}
        self.b.run("capture", title="Deploy gagal karena bus systemd salah", **args)
        similar = "Deploy gagal sebab bus systemd keliru"
        with self.assertRaisesRegex(ValueError, "karena bus systemd salah"):
            self.b.run("capture", title=similar, **args)
        self.b.run("capture", title="Deploy gagal karena disk penuh", **args)
        self.b.run("capture", title=similar, distinct=True, **args)
        self.b.run("capture", title=similar, **args)
        self.assertEqual(len(self.b.read("search", self.a)), 3)

    def test_unverified_lessons_expire_from_recall(self):
        args = {"path": self.a, "kind": "lesson", "origin": "manual"}
        old = self.b.run("capture", title="Retry storm", reason="Backoff", **args)
        checked = self.b.run(
            "capture", title="Queue stall", reason="Retry", verified="tested", **args
        )

        def titles():
            refs = self.b.read("recall", self.a, query="retry")["references"]
            self.assertTrue(all(r["saved"] for r in refs))
            return {r["title"] for r in refs}

        self.assertEqual(titles(), {"Retry storm", "Queue stall"})
        with self.b.db:
            self.b.db.execute(
                "UPDATE events SET at=at-200*86400 WHERE id IN (?,?)", (old, checked)
            )
            self.b.db.execute(
                "UPDATE meta SET value=value-200*86400 WHERE key GLOB 'confirmed:*'"
            )
        self.assertEqual(titles(), {"Queue stall"})
        self.assertEqual(len(self.b.read("search", self.a, query="retry")), 2)
        self.b.run("capture", title="Retry storm", reason="Backoff", **args)
        self.assertEqual(titles(), {"Retry storm", "Queue stall"})


if __name__ == "__main__":
    unittest.main()
