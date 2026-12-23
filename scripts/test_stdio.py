"""Exercise a real MCP handshake with isolated storage."""

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path


@unittest.skipUnless(
    sqlite3.sqlite_version_info >= (3, 51, 3)
    and find_spec("mcp")
    and find_spec("mcp.server.fastmcp"),
    "optional MCP v1 SDK",
)
class Stdio(unittest.IsolatedAsyncioTestCase):
    async def test_protocol(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        with tempfile.TemporaryDirectory() as root:
            home = Path(root)
            env = {
                "HOME": root,
                "USERPROFILE": root,
                "BRAIN_VAULT_DIR": str(home / "vault"),
                "BRAIN_TEST_NO_SYNC": "1",
            }
            if os.name == "nt":
                env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
            params = StdioServerParameters(
                command=sys.executable,
                args=[str(Path(__file__).with_name("brain.py")), "serve"],
                env=env,
            )
            async with (
                stdio_client(params) as (reader, writer),
                ClientSession(reader, writer) as client,
            ):
                await client.initialize()
                self.assertEqual(len((await client.list_tools()).tools), 7)
                for tool in ("brain_recall", "brain_search", "brain_profile"):
                    args = {"query": "ocean"} if tool == "brain_search" else {}
                    for invalid in (
                        args,
                        dict(args, path="relative"),
                        dict(args, path=""),
                    ):
                        self.assertTrue((await client.call_tool(tool, invalid)).isError)
                path = str(home / "r\u00e9sum\u00e9")
                for name, arguments in [
                    (
                        "capture",
                        {
                            "kind": "lesson",
                            "title": "Blue ocean",
                            "reason": "Fixture",
                        },
                    ),
                    (
                        "observe",
                        {
                            "topic": "language",
                            "choice": "en",
                            "session": "first",
                            "explicit": True,
                        },
                    ),
                    (
                        "discover",
                        {
                            "kind": "paper",
                            "title": "Ocean study",
                            "reason": "Fixture",
                            "url": "https://arxiv.org/abs/2301.12345",
                            "verified": "abstract",
                        },
                    ),
                    ("profile", {}),
                    ("manage", {"action": "history"}),
                    ("search", {"query": "ocean"}),
                    ("recall", {"query": "ocean"}),
                ]:
                    out = await client.call_tool(
                        "brain_" + name, dict(path=path, **arguments)
                    )
                    self.assertFalse(out.isError, out.content)
                raw = await asyncio.to_thread(
                    subprocess.check_output,
                    [sys.executable, params.args[0], "recall", "-"],
                    input=json.dumps({"path": path, "query": "ocean"}).encode(),
                    env={**os.environ, **env},
                    timeout=15,
                )
                literal = await asyncio.to_thread(
                    subprocess.check_output,
                    [sys.executable, params.args[0], "recall", "-"],
                    input=json.dumps(
                        {"path": path, "query": "ocean"}, ensure_ascii=False
                    ).encode(),
                    env={**os.environ, **env, "PYTHONIOENCODING": "cp1252"},
                    timeout=15,
                )
                self.assertEqual(json.loads(literal), json.loads(raw))
                self.assertEqual(json.loads(raw), json.loads(out.content[0].text))
                for forbidden in ("approve", "reject", "undo", "forget"):
                    denied = await client.call_tool(
                        "brain_manage", {"action": forbidden}
                    )
                    self.assertTrue(denied.isError)
                self.assertIn("Blue ocean", str(out.content))
                self.assertIn("Use English", str(out.content))
            self.assertTrue((home / "vault/Discovery Inbox.md").exists())
