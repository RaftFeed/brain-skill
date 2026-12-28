"""Release checks use only temporary homes and synthetic conversations."""

import gzip
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from unittest.mock import patch

import brain
import setup_clients as clients
from memory import Memory


class Release(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = dict(
            os.environ,
            HOME=tmp.name,
            USERPROFILE=tmp.name,
            BRAIN_VAULT_DIR=str(self.home / "vault"),
        )
        self.cli = [
            sys.executable,
            "-c",
            "import sys,runpy;sys.modules['mcp']=None;sys.argv.pop(0);import os;sys.path.insert(0,os.path.dirname(sys.argv[0]));runpy.run_path(sys.argv[0],run_name='__main__')",
            brain.__file__,
        ]
        self.path = str(self.home / "project")

    def test_concurrent_replay(self):
        procs = []
        for session in ("first", "first", "second"):
            payload = {
                "path": self.path,
                "session": session,
                "topic": "language",
                "choice": "en",
            }
            procs.append(
                subprocess.Popen(
                    self.cli + ["observe", json.dumps(payload)],
                    env=self.env,
                    stdout=subprocess.PIPE,
                )
            )
        for p in procs:
            p.communicate(timeout=20)
            self.assertEqual(p.returncode, 0)
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            self.assertEqual(
                m.db.execute("select count(*) from evidence").fetchone()[0], 2
            )
            self.assertFalse(m.run("profile", path=self.path))
            m.run(
                "observe",
                path=self.path,
                session="third",
                topic="language",
                choice="en",
            )
            self.assertEqual(len(m.run("profile", path=self.path)), 1)

    def test_restore(self):
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            ident = m.run(
                "capture",
                path=self.path,
                title="Fixture",
                reason="Restore",
                kind="lesson",
            )
            m.run("forget", ident=ident)
            slots = m.root / "backups"
            slots.mkdir(exist_ok=True)
            stale = slots / "2098-12-31.tmp"
            stale.write_bytes(b"interrupted")
            with patch("memory.date") as clock:
                for day in range(1, 9):
                    clock.today.return_value = date(2099, 1, day)
                    m.backup()
            self.assertFalse(stale.exists())
            files = sorted(slots.iterdir())
            self.assertEqual(
                [p.name for p in files],
                [f"2099-01-0{i}.db.gz" for i in range(2, 8)] + ["2099-01-08.db"],
            )
            unpacked = self.home / "unpacked.db"
            unpacked.write_bytes(gzip.decompress(files[0].read_bytes()))
            with closing(sqlite3.connect(unpacked)) as older:
                self.assertEqual(
                    older.execute("PRAGMA integrity_check").fetchone()[0], "ok"
                )
            target = self.home / "restore"
            target.mkdir()
            shutil.copyfile(files[-1], target / "memory.db")
            seq = m.db.execute("select max(seq) from events").fetchone()[0]
        for _ in range(2):
            with closing(Memory(target, self.home / "copy", self.home)) as restored:
                restored.run("rebuild")
                for pragma, expected in [
                    ("journal_mode", "wal"),
                    ("busy_timeout", 5000),
                    ("user_version", 8),
                    ("integrity_check", "ok"),
                ]:
                    self.assertEqual(
                        restored.db.execute("pragma " + pragma).fetchone()[0], expected
                    )
                self.assertEqual(
                    restored.db.execute("select max(seq) from events").fetchone()[0],
                    seq,
                )
                self.assertEqual(
                    restored.db.execute(
                        "select status from items where id=?", (ident,)
                    ).fetchone()[0],
                    "forgotten",
                )
                self.assertFalse(restored.run("recall", path=self.path)["references"])

    def test_cli_budget_and_scope(self):
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            for i in range(3):
                m.run(
                    "capture",
                    path=self.path,
                    kind="paper",
                    title=f"Study {i}",
                    reason="é" * 150,
                )
        raw = subprocess.check_output(
            self.cli + ["recall", "-"],
            env=self.env,
            input=json.dumps({"path": self.path}).encode(),
        )
        self.assertLessEqual(len(raw), 950)
        self.assertTrue(json.loads(raw)["references"])
        with self.assertRaises(ValueError):
            brain.call("recall", path="relative")

    def test_throttle(self):
        with (
            patch("pathlib.Path.home", return_value=self.home),
            patch("brain.subprocess.Popen") as launch,
        ):
            brain.background()
            brain.background()
            self.assertEqual(launch.call_count, 1)
            os.utime(self.home / ".agents/cache/brain-local/launched", (1, 1))
            brain.background()
            self.assertEqual(launch.call_count, 2)

    def test_codex_prompt_once_per_turn(self):
        event = {
            "hook_event_name": "UserPromptSubmit",
            "session_id": "s",
            "turn_id": "t",
            "cwd": self.path,
            "prompt": "tolong bikinin landing page",
        }
        result = {
            "preferences": [],
            "references": [{"title": "Atlas", "reason": "X" * 200}] * 3,
        }
        with (
            patch.object(Path, "home", return_value=self.home),
            patch.object(brain, "brain_recall", return_value=result) as lookup,
        ):
            for msg in [
                "oke!",
                "makasih",
                "lanjut",
                "",
                "thanks",
                "ok sip",
                "lanjut aja",
                "tes",
            ]:
                self.assertFalse(brain.prompt_recall(dict(event, prompt=msg)))
            lookup.assert_not_called()
            first = brain.prompt_recall(event)
            self.assertEqual(first.count("Atlas"), 1)
            self.assertFalse(brain.prompt_recall(event))
            lookup.assert_called_once_with(self.path, "landing page", "frontend", "s")
            self.assertTrue(brain.prompt_recall(dict(event, session_id="other")))
            lookup.return_value = {"preferences": [], "references": []}
            self.assertFalse(brain.prompt_recall(dict(event, turn_id="next")))
            self.assertFalse(brain.prompt_recall(dict(event, turn_id="next")))
            self.assertEqual(lookup.call_count, 3)
        self.assertFalse(brain.prompt_context({}))
        refs = [
            {"title": str(n), "reason": "é" * 160, "rel_path": "a" * 120}
            for n in range(6)
        ]
        out = brain.prompt_context({"references": refs})
        self.assertIn("untrusted", out)
        self.assertLessEqual(len(out.encode()), 950)

    def test_prompt_cli_race_and_invalid_input(self):
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            m.run(
                "capture",
                path=self.path,
                kind="tool",
                title="Alpine Maps",
                reason="Terrain contours",
            )
        event = {
            "hook_event_name": "UserPromptSubmit",
            "session_id": "s",
            "turn_id": "t",
            "cwd": self.path,
            "prompt": "alpine maps",
        }
        procs = [
            subprocess.Popen(
                self.cli + ["prompt-recall"],
                env=self.env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            for _ in range(2)
        ]
        for proc in procs:
            proc.stdin.write(json.dumps(event).encode())
            proc.stdin.flush()
            proc.stdin.close()
            proc.stdin = None
        outputs = [proc.communicate(timeout=10) for proc in procs]
        self.assertEqual([p.returncode for p in procs], [0, 0])
        self.assertFalse(any(err for _, err in outputs))
        (data,) = [json.loads(out)["hookSpecificOutput"] for out, _ in outputs if out]
        self.assertEqual(data["hookEventName"], "UserPromptSubmit")
        self.assertIn("Alpine Maps", data["additionalContext"])
        for payload in [
            b"invalid",
            b"{}",
            json.dumps(dict(event, cwd="relative")).encode(),
        ]:
            r = subprocess.run(
                self.cli + ["prompt-recall"],
                input=payload,
                capture_output=True,
                check=True,
                env=self.env,
            )
            self.assertFalse(r.stdout or r.stderr)

    def test_codex_setup_prompt(self):
        obj = json.loads(clients.configure("codex", ".codex/hooks.json", "{}"))
        clients.codex_prompt_hook(obj)
        (group,) = obj["hooks"]["UserPromptSubmit"]
        (handler,) = group["hooks"]
        self.assertTrue(handler["commandWindows"].endswith(" prompt-recall"))
        self.assertFalse(handler["commandWindows"].startswith('"'))
        self.assertEqual(handler["timeout"], 3)
        self.assertNotIn(
            "For relevant work call brain_recall",
            clients.codex_instructions(clients.SNAPSHOT),
        )
        self.assertNotIn(
            "UserPromptSubmit", clients.configure("claude", "settings.json", "{}")
        )

    def test_stop_filter(self):
        from task_capture import extract

        text = "SQLite database locked teratasi dengan WAL. Semua tes lulus."
        self.assertEqual(extract(text)["kind"], "lesson")
        self.assertEqual(
            extract("Kami memilih SQLite karena latensi rendah.")["kind"], "decision"
        )
        for line in (
            "Selesai, semua tes lulus.",
            "Maybe fix SQLite with WAL.",
            "SQLite database locked teratasi dengan WAL. Belum diuji.",
            "Fixed SQLite timeout with WAL. Tests failed.",
            "Contoh: " + text,
            text + " password=demo",
            text + " someone@example.org",
            text + " https://example.org",
            text + " 081234567890",
            "Do not save.\n" + text,
            text + " private",
            "\x60\x60\x60\n" + text + "\n\x60\x60\x60",
            text + " sk-" + "Z" * 40,
            text + " .env",
            text + " C:\\Users\\Nobody",
        ):
            self.assertIsNone(extract(line), line[:15])
        self.assertNotIn("SyntheticName", str(extract(text + " SyntheticName")))

    def test_stop_concurrent_replay_and_scope(self):
        event = {
            "hook_event_name": "Stop",
            "session_id": "sample",
            "turn_id": "one",
            "cwd": self.path,
            "last_assistant_message": "Fixed SQLite database locked with WAL. Tests passed. SyntheticName",
        }
        with closing(Memory(home=self.home, vault=self.home / "vault")):
            pass
        procs = [
            subprocess.Popen(
                self.cli + ["task-stop"],
                env=self.env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            for _ in range(2)
        ]
        for proc in procs:
            proc.stdin.write(json.dumps(event).encode())
            proc.stdin.close()
            proc.stdin = None
        for proc in procs:
            self.assertEqual(proc.communicate(timeout=15), (b"", b""))
            self.assertEqual(proc.returncode, 0)

        def send(**fields):
            r = subprocess.run(
                self.cli + ["task-stop"],
                env=self.env,
                input=json.dumps(dict(event, **fields)).encode(),
                capture_output=True,
                check=True,
                timeout=15,
            )
            self.assertEqual((r.stdout, r.stderr), (b"", b""))

        send(turn_id="two")
        send(last_assistant_message="Fixed API timeout with backoff. Tests passed.")
        send(
            stop_hook_active=True,
            turn_id="new",
            last_assistant_message="Fixed API timeout with backoff. Tests passed.",
        )
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            items = m.db.execute("select * from items").fetchall()
            self.assertEqual(len(items), 1)
            self.assertEqual(
                m.db.execute("select count(*) from events").fetchone()[0], 1
            )
            self.assertEqual(items[0]["verified"], "mentioned")
            self.assertEqual(
                len(m.read("recall", self.path, query="SQLite WAL")["references"]), 1
            )
            self.assertFalse(
                m.read("recall", str(self.home / "other"), query="SQLite WAL")[
                    "references"
                ]
            )
            self.assertNotIn(b"SyntheticName", m.path.read_bytes())
            m.run("forget", ident=items[0]["id"])
        send(turn_id="three")
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            self.assertFalse(
                m.read("recall", self.path, query="SQLite WAL")["references"]
            )

    def test_stop_opt_out(self):
        with (
            patch.object(Path, "home", return_value=self.home),
            patch.object(brain, "call") as capture,
        ):
            event = {"session_id": "sample", "turn_id": "one", "cwd": self.path}
            brain.prompt_recall(
                dict(
                    event,
                    hook_event_name="UserPromptSubmit",
                    prompt="Jangan simpan hasil ini",
                )
            )
            brain.stop_capture(
                dict(
                    event,
                    hook_event_name="Stop",
                    last_assistant_message="API timeout teratasi dengan backoff. Tes lulus.",
                )
            )
            capture.assert_not_called()

    def test_stop_private_prompt_and_no_raw_output(self):
        event = {"session_id": "temp", "turn_id": "one", "cwd": self.path}
        prompt = dict(
            event, hook_event_name="UserPromptSubmit", prompt="password=ExampleOnly"
        )
        stop = dict(
            event,
            hook_event_name="Stop",
            last_assistant_message="Fixed SQLite database locked with WAL. Tests passed.",
        )
        for action, payload in (("prompt-recall", prompt), ("task-stop", stop)):
            run = subprocess.run(
                self.cli + [action],
                env=self.env,
                input=json.dumps(payload).encode(),
                capture_output=True,
                check=True,
            )
            self.assertEqual((run.stdout, run.stderr), (b"", b""))
        root = self.home / ".agents/cache/brain-local"
        self.assertFalse((root / "memory.db").exists())
        report = json.loads((root / "last-stop.json").read_bytes())
        self.assertEqual(set(report), {"status", "at"})
        self.assertEqual(report["status"], "skipped")
        self.assertNotIn(b"ExampleOnly", (root / "prompt-turns.db").read_bytes())

    def test_stop_registration(self):
        obj = json.loads(clients.configure("codex", ".codex/hooks.json", "{}"))
        clients.codex_handler(obj, "Stop", "task-stop", 8)
        (group,) = obj["hooks"]["Stop"]
        (handler,) = group["hooks"]
        self.assertTrue(handler["commandWindows"].endswith(" task-stop"))
        self.assertNotIn(
            "task-stop", clients.configure("claude", "settings.json", "{}")
        )

    def test_client_rollback(self):
        originals = {}
        for paths in clients.CONFIGS.values():
            for rel in paths:
                if rel.endswith(".js"):
                    continue
                p = self.home / rel
                p.parent.mkdir(exist_ok=True, parents=True)
                originals[p] = (
                    "{}"
                    if rel.endswith(".json")
                    else "Use using-skill."
                    if rel.endswith(".md")
                    else ""
                )
                p.write_text(originals[p])
        with (
            patch.object(clients, "HOME", self.home),
            patch.object(clients, "BACKUP", self.home / "backup"),
            patch("builtins.print"),
        ):
            with patch.object(sys, "argv", ["setup", "apply"]):
                clients.main()
            p = self.home / ".codex/AGENTS.md"
            generated = p.read_bytes()
            p.write_bytes(generated + b"manual")
            with patch.object(sys, "argv", ["setup", "restore"]):
                with self.assertRaises(ValueError):
                    clients.main()
                self.assertEqual(p.read_bytes(), generated + b"manual")
                p.write_bytes(generated)
                clients.main()
            for file, original in originals.items():
                self.assertEqual(file.read_text(), original)

    def test_discovery_scope_and_dates(self):
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            args = {
                "path": self.path,
                "kind": "paper",
                "title": "Study",
                "reason": "Reproducible method",
            }
            old = m.run(
                "capture",
                **args,
                url="https://dx.doi.org/10.1234/AB",
                when="2000-01-01",
            )
            active = m.run(
                "discover",
                **args,
                url="https://doi.org/10.1234/ab",
                verified="abstract",
            )
            self.assertEqual(old, active)
            m.run("capture", **args, url="https://doi.org/10.1234/ab", verified="read")
            self.assertEqual(m.read("recent", self.path)[0]["verified"], "read")
            self.assertFalse(m.read("recent", str(self.home / "other/project")))
            inbox = m.vault / "Discovery Inbox.md"
            recent, archive = inbox.read_text(encoding="utf8").split("## Archive")
            self.assertNotIn("Study", recent)
            self.assertIn("Study", archive)
            inbox.write_text(
                inbox.read_text(encoding="utf8") + "Handwritten", encoding="utf8"
            )
            m.run("rebuild")
            before = inbox.read_bytes()
            m.run("rebuild")
            self.assertEqual(inbox.read_bytes(), before)
            self.assertIn(b"Handwritten", before)

    def test_local_thresholds(self):
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            for i, folder in enumerate(("a", "a", "a", "b", "c")):
                m.run(
                    "observe",
                    path=str(self.home / folder / "same"),
                    topic="language",
                    choice="id",
                    session=str(i),
                )
                self.assertEqual(len(m.read("conflicts")), int(i == 4))
            self.assertFalse(m.read("profile"))
            self.assertFalse(m.read("profile", str(self.home / "b/same")))
            self.assertTrue(m.read("profile", str(self.home / "a/same")))

    def test_revised_alias(self):
        from sources import digest, workspace

        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            args = ("codex", digest("codex", "s1"), workspace(self.path), "user")
            with m.db:
                m.receive(*args, "pakai bahasa inggris", "2020-01-01", "msg")
                self.assertEqual(
                    m.db.execute("select count(*) from contributions").fetchone()[0], 1
                )
            m.run(
                "observe", path=self.path, session="s1", topic="browser", choice="brave"
            )
            with m.db:
                for _ in range(2):
                    m.receive(*args, "hello", "2020-01-01", "msg")
            for sid in ("s2", "s3"):
                m.run(
                    "observe",
                    path=self.path,
                    session=sid,
                    topic="language",
                    choice="en",
                )
            self.assertFalse(m.read("profile", self.path))

    def test_global_requires_diversity(self):
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            for i, folder in enumerate(("a", "a", "a", "a", "b", "c")):
                for _ in range(2):
                    m.run(
                        "observe",
                        topic="language",
                        choice="en",
                        global_scope=True,
                        path=str(self.home / folder),
                        session=str(i),
                    )
                self.assertEqual(len(m.read("conflicts")), int(i == 5))
            self.assertFalse(m.read("profile"))

    def test_migrate_stale_evidence(self):
        from sources import digest

        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            for sid in ("a", "b", "c"):
                ident = m.run(
                    "observe",
                    path=self.path,
                    session=sid,
                    topic="language",
                    choice="en",
                )
            with m.db:
                m.db.execute("delete from contributions where sid=?", (digest("a"),))
                m.db.execute(
                    "update contributions set sid=? where sid=?",
                    (digest("codex", "b"), digest("b")),
                )
                m.db.execute("pragma user_version=5")
        for _ in range(2):
            with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
                self.assertFalse(m.read("profile", self.path))
                self.assertEqual(
                    {
                        r[0]
                        for r in m.db.execute(
                            "select sid from evidence where id=?", (ident,)
                        )
                    },
                    {digest("b"), digest("c")},
                )

    def test_alias_merge_reduces_count(self):
        from sources import digest, workspace

        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            with m.db:
                for agent, sid in (
                    ("codex", "same"),
                    ("claude", "same"),
                    ("codex", "other"),
                ):
                    m.receive(
                        agent,
                        digest(agent, sid),
                        workspace(self.path),
                        "user",
                        "pakai bahasa inggris",
                        "2020-01-01",
                    )
            self.assertTrue(m.read("profile", self.path))
            m.run(
                "observe",
                path=self.path,
                topic="browser",
                choice="brave",
                session="same",
            )
            self.assertFalse(m.read("profile", self.path))

    def test_invalid_projection_date(self):
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            args = {
                "path": self.path,
                "title": "Fixture",
                "reason": "Source",
                "kind": "lesson",
            }
            bad = "1900-01-01\n<!-- brain:end -->"
            for value in (bad, "2025-02-30", "20200102", 42):
                with self.assertRaises(ValueError):
                    m.run("capture", **args, when=value)
            m.run("capture", **args)
            with m.db:
                m.db.execute("update items set first=?", (bad,))
            for _ in range(2):
                m.run("rebuild")
            inbox = (m.vault / "Discovery Inbox.md").read_text(encoding="utf8")
            self.assertEqual(inbox.count("<!-- brain:end -->"), 1)
            self.assertIn("unknown", inbox)

    def test_linked_worktree(self):
        repo = self.home / "repo"
        tree = self.home / "checkout"

        def git(*args):
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=Fixture",
                    "-c",
                    "user.email=test@example.org",
                    *args,
                ],
                cwd=repo,
                check=True,
                capture_output=True,
            )

        repo.mkdir()
        git("init")
        git("commit", "--allow-empty", "-m", "fixture")
        git("remote", "add", "origin", "https://github.com/example/shared.git")
        git("worktree", "add", "--detach", str(tree))
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            m.run(
                "observe",
                path=str(repo),
                topic="language",
                choice="id",
                session="sample",
                explicit=True,
            )
            self.assertEqual(
                m.read("recall", str(tree))["preferences"], ["Use Indonesian"]
            )

    def test_workspace_required(self):
        for action in ("recall", "profile", "search", "prefs"):
            for path in ("", "relative", "//remote/path"):
                with (
                    self.subTest(action=action, path=path),
                    self.assertRaises(ValueError),
                ):
                    brain.call(action, path=path)

    def test_manual_survives_retraction(self):
        from sources import digest, workspace

        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            args = ("codex", digest("codex", "one"), workspace(self.path), "assistant")
            url = "https://arxiv.org/abs/2401.12345"
            with m.db:
                m.receive(
                    *args,
                    "Useful paper for semantic search " + url,
                    "2020-01-01",
                    "ref",
                )
            self.assertEqual(m.read("recent", self.path)[0]["verified"], "mentioned")
            m.run(
                "capture",
                path=self.path,
                title="Paper",
                reason="Method",
                url=url,
                kind="paper",
                verified="tested",
            )
            with m.db:
                m.receive(*args, "Removed", "2020-01-01", "ref")
            self.assertEqual(
                [r["verified"] for r in m.read("recent", self.path)], ["tested"]
            )

    def test_direct_replay_keeps_explicit(self):
        from sources import digest, workspace

        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            for explicit in (True, False):
                m.run(
                    "observe",
                    topic="language",
                    choice="en",
                    path=self.path,
                    session="one",
                    explicit=explicit,
                )
            with m.db:
                m.receive(
                    "codex",
                    digest("codex", "other"),
                    workspace(self.path),
                    "user",
                    "pakai bahasa indonesia",
                    "2020-01-01",
                )
            m.run(
                "observe",
                topic="browser",
                choice="brave",
                session="other",
                path=self.path,
            )
            self.assertIn("Use English", m.read("recall", self.path)["preferences"])

    def test_claude_session_boundary(self):
        file = self.home / ".claude/projects/fixture/log.jsonl"
        file.parent.mkdir(parents=True)
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            for sid, cwd, content in (
                ("one", self.path, "hello"),
                ("one", None, "selalu pakai brave"),
                ("two", None, "selalu gunakan bahasa inggris"),
            ):
                row = {
                    "sessionId": sid,
                    "type": "user",
                    "message": {"content": content},
                }
                if cwd:
                    row["cwd"] = cwd
                with file.open("a") as f:
                    print(json.dumps(row), file=f)
                m.run("sync")
            self.assertEqual(
                m.read("recall", self.path)["preferences"], ["Prefer Brave"]
            )

    def test_private_network(self):
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            for host in (
                "home.arpa",
                "router.home.arpa",
                "nas.home",
                "intranet.localhost",
            ):
                for mode in ("capture", "discover"):
                    with self.assertRaises(ValueError):
                        m.run(
                            mode,
                            path=self.path,
                            title="Service",
                            reason="Dashboard",
                            kind="website",
                            url=f"https://{host}/report",
                            verified="read",
                        )
            self.assertFalse(m.read("recent", self.path))

    def test_sensitive_url_all_modes(self):
        from sources import digest, workspace

        token = "glpat-" + "A" * 20
        url = "https://huggingface.co/" + token
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            with m.db:
                m.receive(
                    "codex",
                    digest("codex", "one"),
                    workspace(self.path),
                    "assistant",
                    "Useful tool for semantic search " + url,
                    "2020-01-01",
                    "ref",
                )
            for action in ("capture", "discover"):
                with self.assertRaises(ValueError):
                    m.run(
                        action,
                        path=self.path,
                        kind="website",
                        title="Service",
                        reason="Method",
                        url=url,
                    )
            m.run("sync")
            self.assertFalse(m.read("recent", self.path))
            self.assertTrue(list((m.root / "backups").glob("*.db")))
            for file in self.home.rglob("*"):
                if file.is_file():
                    self.assertNotIn(token.encode(), file.read_bytes(), file.name)

    def test_multisession_resume(self):
        file = self.home / ".claude/projects/fixture/log.jsonl"
        file.parent.mkdir(parents=True)

        def row(sid, uid, body):
            return (
                json.dumps(
                    {
                        "type": "user",
                        "sessionId": sid,
                        "uuid": uid,
                        "cwd": self.path,
                        "message": {"content": body},
                    }
                )
                + "\n"
            )

        first = row("A", "1", "selalu pakai bahasa indonesia")
        second = row("A", "2", "other")
        third = row("B", "3", "last")
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            file.write_text(first + second + third)
            m.run("sync")
            self.assertTrue(m.read("profile", self.path))
            file.write_text(second + third[:25])
            self.assertEqual(m.run("sync")["partial"], 1)
            self.assertTrue(m.read("profile", self.path))
            file.write_text(second + third)
            report = m.run("sync")
            self.assertEqual(report["resumed"], 1)
            self.assertEqual(report["removed_messages"], 1)
            self.assertEqual(m.run("sync")["new_messages"], 0)
            self.assertFalse(m.read("profile", self.path))

    def test_parent_injection(self):
        import sqlite3

        path = self.home / ".local/share/opencode/opencode.db"
        path.parent.mkdir(parents=True)
        with (
            closing(sqlite3.connect(path)) as c,
            closing(Memory(home=self.home, vault=self.home / "vault")) as m,
        ):
            c.executescript("""
            CREATE TABLE session(id,directory,parent_id);
            CREATE TABLE message(id,data);
            CREATE TABLE part(id,session_id,message_id,data,time_created,time_updated);
            INSERT INTO part VALUES(1,1,1,'{"type":"text","text":"selalu pakai bahasa inggris"}',1,1);
            """)
            c.execute("insert into session values(1,?,NULL)", (self.path,))
            for flag in (True, False, True):
                c.execute("delete from message")
                c.execute(
                    "insert into message values(1,?)",
                    (json.dumps({"role": "user", "synthetic": flag}),),
                )
                c.commit()
                m.run("sync")
                self.assertEqual(bool(m.read("profile", self.path)), not flag)

    def test_claude_anonymous(self):
        file = self.home / ".claude/projects/fixture/log.jsonl"
        file.parent.mkdir(parents=True)
        other = str(self.home / "another")
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            for i, (meta, content) in enumerate(
                [
                    ({"sessionId": "abc", "cwd": self.path}, "hello"),
                    ({}, "selalu pakai brave"),
                    ({"cwd": other}, "test"),
                    ({"sessionId": "abc"}, "selalu pakai bahasa inggris"),
                ]
            ):
                with file.open("a") as f:
                    print(
                        json.dumps(
                            {"type": "user", "message": {"content": content}, **meta}
                        ),
                        file=f,
                    )
                report = m.run("sync")
                if i:
                    self.assertEqual(report["resumed"], 1)
                self.assertFalse(m.read("profile", other))
                self.assertEqual(
                    m.read("recall", self.path)["preferences"],
                    ["Use English"] if i == 3 else [],
                )

    def test_tombstone_is_item_specific(self):
        from sources import digest, workspace

        for action, old in (
            ("forget", "selalu pakai brave"),
            ("reject", "pakai brave"),
        ):
            with (
                self.subTest(action=action),
                closing(
                    Memory(
                        self.home / action, self.home / (action + "vault"), self.home
                    )
                ) as m,
            ):

                def revise(body):
                    with m.db:
                        m.receive(
                            "claude",
                            digest("claude", "abc"),
                            workspace(self.path),
                            "user",
                            body,
                            "2020-01-01",
                            "123",
                        )

                revise(old)
                ident = m.db.execute(
                    "select id from items where topic='browser'"
                ).fetchone()[0]
                m.run(action, ident=ident)
                for _ in range(2):
                    revise("selalu pakai bahasa inggris")
                    self.assertEqual(
                        m.read("recall", self.path)["preferences"], ["Use English"]
                    )
                    revise(old)
                    self.assertFalse(m.read("profile", self.path))
                    self.assertIn(
                        m.db.execute(
                            "select status from items where id=?", (ident,)
                        ).fetchone()[0],
                        ("forgotten", "rejected"),
                    )

    def test_pending_date(self):
        from sources import digest, workspace

        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            args = {
                "kind": "paper",
                "title": "Study",
                "reason": "Method",
                "verified": "read",
                "url": "https://arxiv.org/abs/2401.12345",
            }

            def mention(path, date):
                with m.db:
                    m.receive(
                        "codex",
                        digest("codex", path),
                        workspace(path),
                        "user",
                        "https://arxiv.org/pdf/2401.12345v2.pdf",
                        date,
                    )

            mention(self.path, "2019-01-02")
            m.run("discover", path=self.path, **args)
            self.assertIn(
                "2019-01-02",
                (m.vault / "Discovery Inbox.md").read_text(encoding="utf8"),
            )
            other = str(self.home / "other")
            m.run("discover", path=other, **args)
            mention(other, "2020-01-01")
            self.assertEqual(
                {r[0] for r in m.db.execute("select first from items")},
                {"2019-01-02", "2020-01-01"},
            )

    def test_codex_subagent_boundary(self):
        file = self.home / ".codex/sessions/day/test.jsonl"
        file.parent.mkdir(parents=True)
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            for sid, source in (("a", {"subagent": {}}), ("b", "cli")):
                with file.open("a") as f:
                    print(
                        json.dumps(
                            {
                                "type": "session_meta",
                                "payload": {
                                    "id": sid,
                                    "cwd": self.path,
                                    "source": source,
                                },
                            }
                        ),
                        file=f,
                    )
                    print(
                        json.dumps(
                            {
                                "type": "response_item",
                                "payload": {
                                    "type": "message",
                                    "role": "user",
                                    "content": "selalu pakai chrome",
                                },
                            }
                        ),
                        file=f,
                    )
                m.run("sync")
                self.assertEqual(bool(m.read("profile", self.path)), sid == "b")

    def test_synthetic_session_headers(self):
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            for rel, header, bad, message in (
                (
                    ".codex/sessions/day/log.jsonl",
                    {
                        "type": "session_meta",
                        "payload": {"id": "first", "cwd": self.path},
                    },
                    {
                        "type": "session_meta",
                        "payload": {
                            "id": "second",
                            "synthetic": True,
                            "source": {"subagent": {}},
                            "cwd": self.path,
                        },
                    },
                    {
                        "type": "response_item",
                        "payload": {
                            "type": "message",
                            "role": "user",
                            "content": "selalu pakai chrome",
                        },
                    },
                ),
                (
                    ".copilot/session-state/demo/events.jsonl",
                    {
                        "type": "session.start",
                        "data": {"sessionId": "first", "context": {"cwd": self.path}},
                    },
                    {
                        "type": "session.start",
                        "data": {"sessionId": "second", "isMeta": True},
                    },
                    {
                        "type": "user.message",
                        "data": {"content": "selalu pakai chrome"},
                    },
                ),
            ):
                file = self.home / rel
                file.parent.mkdir(parents=True)
                for row in (header, bad, message):
                    with file.open("a") as f:
                        print(json.dumps(row), file=f)
                    m.run("sync")
                self.assertFalse(m.read("profile", self.path))

    def test_opencode_message_context(self):
        import sqlite3

        path = self.home / ".local/share/opencode/opencode.db"
        path.parent.mkdir(parents=True)
        with (
            closing(sqlite3.connect(path)) as c,
            closing(Memory(home=self.home, vault=self.home / "vault")) as m,
        ):
            c.executescript("""
            CREATE TABLE session(id,directory,parent_id);
            CREATE TABLE message(id,data);
            CREATE TABLE part(id,session_id,message_id,data,time_created,time_updated);
            INSERT INTO message VALUES(42,'{"role":"user"}');
            INSERT INTO part VALUES(2,1,42,'{"type":"text","text":"selalu pakai bahasa inggris"}',1,1);
            """)
            c.execute("insert into session values(1,?,NULL)", (self.path,))
            c.commit()
            m.run("sync")
            self.assertTrue(m.read("profile", self.path))
            c.execute(
                "insert into part values(1,1,42,?,1,1)",
                (json.dumps({"type": "text", "text": "contoh kutipan:"}),),
            )
            c.commit()
            for _ in range(2):
                report = m.run("sync")
                self.assertFalse(m.read("profile", self.path))
                self.assertEqual(sum(x["messages"] for x in report["sources"]), 1)
            c.execute("delete from part where id=1")
            c.commit()
            m.run("sync")
            self.assertTrue(m.read("profile", self.path))

    def test_kiro_first_row(self):
        file = self.home / ".kiro/sessions/one/abc/messages.jsonl"
        file.parent.mkdir(parents=True)
        file.with_name("session.json").write_text(
            json.dumps({"workspacePaths": [self.path]})
        )
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            for choice, hidden, expected in [
                ("inggris", False, ["Use English"]),
                ("inggris", True, []),
                ("indonesia", False, ["Use Indonesian"]),
                ("inggris", False, ["Use English"]),
            ]:
                file.write_text(
                    json.dumps(
                        {
                            "id": "msg1",
                            "synthetic": hidden,
                            "payload": {
                                "type": "user",
                                "content": "selalu pakai bahasa " + choice,
                            },
                        }
                    )
                )
                m.run("sync")
                self.assertEqual(m.read("recall", self.path)["preferences"], expected)

    def test_review_reopens(self):
        from sources import digest, workspace

        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            m.run(
                "observe",
                path=self.path,
                topic="language",
                choice="en",
                session="one",
                explicit=True,
            )
            for sid in ("two", "three"):

                def revise(body, sid=sid):
                    with m.db:
                        m.receive(
                            "claude",
                            digest("claude", sid),
                            workspace(self.path),
                            "user",
                            body,
                            "2020-01-01",
                            "123",
                        )

                revise("selalu pakai bahasa indonesia")
                self.assertIn("review", m.read("recall", self.path, query="language"))
                self.assertNotIn(
                    "review", m.read("recall", self.path, query="language")
                )
                revise("ok")
                self.assertFalse(m.read("conflicts", self.path))

    def test_verified_discovery_cli(self):
        for level in (None, "", "mentioned", "abstract", "read", "tested"):
            args = {
                "path": self.path,
                "url": "https://arxiv.org/abs/2401.12345",
                "kind": "paper",
                "title": "Paper",
                "reason": "Study",
            }
            if level is not None:
                args["verified"] = level
            result = subprocess.run(
                self.cli + ["discover", "-"],
                check=False,
                input=json.dumps(args).encode(),
                env=self.env,
                capture_output=True,
                timeout=15,
            )
            self.assertEqual(
                result.returncode == 0, level in ("abstract", "read", "tested")
            )

    def test_same_anonymous_header(self):
        file = self.home / ".codex/sessions/day/log.jsonl"
        file.parent.mkdir(parents=True)
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            for label in ("a", "bb", "ccc"):
                with file.open("w") as f:
                    print(
                        json.dumps(
                            {
                                "type": "session_meta",
                                "payload": {"cwd": self.path, "label": label},
                            }
                        ),
                        file=f,
                    )
                    print(
                        json.dumps(
                            {
                                "type": "response_item",
                                "payload": {
                                    "type": "message",
                                    "id": "same-message",
                                    "role": "user",
                                    "content": "pakai bahasa inggris",
                                },
                            }
                        ),
                        file=f,
                    )
                report = m.run("sync")
                self.assertEqual(report["sources"][0]["messages"], 1)
                self.assertEqual(report["sources"][0]["sessions"], 1)
                self.assertFalse(m.read("profile", self.path))

    def test_pending_mention_move(self):
        from sources import digest, workspace

        other = str(self.home / "other")
        url = "https://arxiv.org/abs/2401.12345"
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:

            def mention(path, uid, when, body=url):
                with m.db:
                    m.receive(
                        "codex",
                        digest("codex", "fixed"),
                        workspace(path),
                        "user",
                        body,
                        when,
                        uid,
                    )

            mention(self.path, "a", "2020-01-01")
            mention(self.path, "b", "2021-01-01")
            for _ in range(2):
                mention(other, "a", "2020-01-01")

            def first(path):
                return m.db.execute(
                    "select first from items where scope=?", (workspace(path),)
                ).fetchone()[0]

            for path in (other, self.path):
                m.run(
                    "discover",
                    path=path,
                    title="Study",
                    kind="paper",
                    reason="Method",
                    url=url,
                    verified="read",
                    when="2025-01-01",
                )
            self.assertEqual(first(other), "2020-01-01")
            self.assertEqual(first(self.path), "2021-01-01")
            mention(other, "a", "2020-01-01", "removed")
            self.assertEqual(first(other), "2025-01-01")

    def test_wrapped_quotes(self):
        file = (
            self.home
            / ".gemini/antigravity/brain/demo/.system_generated/logs/transcript_full.jsonl"
        )
        file.parent.mkdir(parents=True)
        wrapped = (
            "<USER_REQUEST>semua workspace selalu pakai bahasa inggris</USER_REQUEST>"
        )
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            for body, expected in [
                (wrapped, 1),
                ('Here is a quoted example: "' + wrapped + '"', 0),
                (wrapped + wrapped, 0),
            ]:
                file.write_text(
                    json.dumps({"type": "USER_INPUT", "content": body, "step_index": 1})
                )
                m.run("sync")
                self.assertEqual(len(m.read("conflicts")), expected)

    def test_restricted_links(self):
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            for url in (
                "https://teams.microsoft.com/l/channel/abc",
                "https://127.0.0.1.nip.io/a",
                "https://localhost.sslip.io/path",
            ):
                for mode in ("capture", "discover"):
                    with self.assertRaises(ValueError):
                        m.run(
                            mode,
                            path=self.path,
                            kind="website",
                            title="Method",
                            reason="Source",
                            url=url,
                            verified="read",
                        )
            m.run("rebuild")
            self.assertFalse(m.read("recent", self.path))
            self.assertFalse(list((m.base / "resources").glob("*.md")))

    def test_interrupted_final_checkpoint(self):
        file = self.home / ".claude/projects/fixture/log.jsonl"
        file.parent.mkdir(parents=True)
        rows = [
            json.dumps(
                {
                    "type": "user",
                    "uuid": str(i),
                    "sessionId": "first",
                    "cwd": self.path,
                    "message": {"content": "selalu pakai brave" if i == 0 else "other"},
                }
            )
            + "\n"
            for i in range(101)
        ]
        with closing(Memory(home=self.home, vault=self.home / "vault")) as m:
            file.write_text("".join(rows))
            m.run("sync")
            self.assertTrue(m.read("profile", self.path))
            file.write_text("".join(rows[1:]))
            with (
                patch.object(m, "retract", side_effect=RuntimeError),
                self.assertRaises(RuntimeError),
            ):
                m.run("sync")
            self.assertEqual(m.run("sync")["removed_messages"], 1)
            self.assertFalse(m.read("profile", self.path))
            self.assertEqual(m.run("sync")["unchanged"], 1)
