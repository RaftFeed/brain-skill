"""Local transcript adapters. No network access or raw transcript persistence."""

import configparser
import hashlib
import json
import os
import re
import sqlite3
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def local_pointer(base, value):
    value = value.strip()
    if not value or value.replace(chr(92), "/").startswith("//"):
        raise ValueError("Expected local Git metadata")
    return (base / value).resolve(strict=True)


def git_common(folder):
    marker = folder / ".git"
    if marker.is_dir():
        return marker
    prefix, _, value = marker.read_text(encoding="utf8").partition(":")
    if prefix != "gitdir":
        raise ValueError("Invalid gitfile")
    gitdir = local_pointer(folder, value)
    common = gitdir / "commondir"
    if not common.exists():
        return gitdir
    backlink = (gitdir / "gitdir").read_text(encoding="utf8")
    if local_pointer(gitdir, backlink) != marker.resolve():
        raise ValueError("Unpaired Git worktree")
    shared = local_pointer(gitdir, common.read_text(encoding="utf8"))
    if gitdir.parent != shared / "worktrees":
        raise ValueError("Unexpected worktree layout")
    return shared


def workspace(path):
    if (
        not path
        or not isinstance(path, str)
        or path.startswith(("\\\\", "//"))
        or not Path(path).is_absolute()
    ):
        return ""
    p = Path(path).resolve()
    if p == Path.home() or p.parent == p:
        return ""
    for folder in (p, *p.parents):
        if (folder / ".git").exists():
            p = folder
            config = configparser.RawConfigParser(strict=False)
            try:
                shared = git_common(folder)
                if shared.name == ".git":
                    p = shared.parent
                config.read(shared / "config", encoding="utf8")
                remote = config.get('remote "origin"', "url", fallback="").strip()
                if re.match(r"^[^/@:]+@[^/:]+:", remote):
                    remote = "ssh://" + remote.replace(":", "/", 1)
                u = urlsplit(remote)
                if (
                    u.hostname
                    and u.path
                    and u.scheme in {"http", "https", "ssh", "git"}
                ):
                    name = u.path.strip("/").removesuffix(".git")
                    if u.hostname in ("github.com", "gitlab.com"):
                        name = name.lower()
                    if (
                        u.port is not None
                        and u.port
                        != {"https": 443, "http": 80, "git": 9418, "ssh": 22}[u.scheme]
                    ):
                        return digest("origin-port", u.hostname, u.port, name)[:24]
                    return digest("origin", u.hostname, name)[:24]
            except (OSError, UnicodeError, ValueError, configparser.Error):
                pass
            break
    return digest(os.path.normcase(str(p)))[:24]


def day(value):
    try:
        if isinstance(value, (float, int)):
            return (
                datetime.fromtimestamp(value / (1000 if value > 1e11 else 1), UTC)
                .date()
                .isoformat()
            )
        return datetime.fromisoformat(value).date().isoformat()
    except (AttributeError, ValueError, TypeError, OSError, OverflowError):
        return "unknown"


def injected(obj):
    if not isinstance(obj, dict):
        return False
    flags = (
        "is_visually_hidden_from_conversation",
        "is_hidden",
        "isHidden",
        "hidden",
        "synthetic",
        "isSynthetic",
        "is_synthetic",
        "ignored",
        "isMeta",
        "isCompactSummary",
        "isSidechain",
        "is_system_message",
        "is_user_system_message",
        "is_injected",
        "injected",
    )
    return any(
        meta.get(k)
        for meta in (obj, obj.get("metadata"), obj.get("_meta"))
        if isinstance(meta, dict)
        for k in flags
    )


def text(v):
    if isinstance(v, str):
        return v
    if not isinstance(v, list):
        return ""
    return "\n".join(
        str(x.get("text") or x.get("value") or "")
        for x in v
        if isinstance(x, dict)
        and x.get("type") in (None, "text", "input_text", "output_text")
        and not injected(x)
    )


def tool_text(value):
    if injected(value):
        return ""
    if isinstance(value, dict):
        return text(
            value.get("content")
            or value.get("output")
            or value.get("text")
            or value.get("detailedContent")
        )
    return text(value)


def decode(agent, o, state):
    t = o.get("type")
    p = o.get("payload") or {}
    when = o.get("timestamp") or o.get("created_at")
    excluded = any(
        injected(o.get(k)) for k in ("data", "message", "payload")
    ) or injected(o)
    if (agent, t) in (("codex", "session_meta"), ("copilot", "session.start")):
        # Keep the header ID only for reconciling old membership at EOF.
        data = p if agent == "codex" else o.get("data") or {}
        context = data if agent == "codex" else data.get("context") or {}
        name = (
            (p.get("id") or p.get("session_id"))
            if agent == "codex"
            else data.get("sessionId")
        )
        source = data.get("source")
        child = isinstance(source, dict) and "subagent" in source
        skip = bool(excluded or injected(context) or child)
        state.pop("cwd", None)
        state.pop("child", None)
        state.update(
            skip=skip,
            sid=digest(agent, name) if name else None,
            scope="" if skip else workspace(context.get("cwd")),
        )
        return
    if excluded:
        yield "excluded", "", None
        return
    if agent == "codex":
        if t == "response_item" and p.get("type") == "message":
            yield p.get("role"), text(p.get("content")), when
        elif t == "response_item" and p.get("type") == "function_call_output":
            yield "tool", text(p.get("output")), when
    elif agent == "claude":
        if t in ("assistant", "user") and not any(
            o.get(k) for k in ("isMeta", "isCompactSummary", "isSidechain")
        ):
            if o.get("cwd"):
                state["cwd"] = o["cwd"]
            message = o.get("message") or {}
            content = message.get("content")
            if message.get("role", t) != t:
                return
            if text(content):
                yield t, text(content), when
            if isinstance(content, list):
                for block in content:
                    if (
                        isinstance(block, dict)
                        and block.get("type") == "tool_result"
                        and not injected(block)
                    ):
                        yield "tool", text(block.get("content")), when
    elif agent == "antigravity":
        role = {"USER_INPUT": "user", "PLANNER_RESPONSE": "assistant"}.get(t, "tool")
        if t != "SYSTEM_MESSAGE":
            yield role, text(o.get("content") or o.get("text")), when
    elif agent == "kiro":
        yield p.get("type"), text(p.get("content")), when
    elif agent == "copilot":
        data = o.get("data") or {}
        if t in (
            "tool.execution_complete",
            "tool.result",
            "tool_result",
            "tool.execution_completed",
        ):
            yield (
                "tool",
                tool_text(
                    data.get("result") or data.get("output") or data.get("content")
                ),
                when,
            )
        elif t in ("user.message", "assistant.message"):
            yield t.split(".")[0], text(data.get("content")), when
    elif agent == "vscode":
        v, keys = o.get("v"), o.get("k") or []
        if not keys and isinstance(v, dict):
            rows = v.get("requests") or []
        elif keys == ["requests"] or (
            len(keys) == 2 and keys[0] == "requests" and isinstance(keys[1], int)
        ):
            rows = v if isinstance(v, list) else [v]
        elif (
            len(keys) >= 3
            and keys[0] == "requests"
            and isinstance(keys[1], int)
            and keys[2] in ("response", "result", "contentReferences", "outputBuffer")
        ):
            for block in v if isinstance(v, list) else [v]:
                if isinstance(block, dict) and not injected(block):
                    yield "tool", text([block]) or text(block.get("message")), when
                elif isinstance(block, str):
                    yield "tool", block, when
            return
        else:
            return
        for row in rows:
            if (
                isinstance(row, dict)
                and not injected(row)
                and not injected(row.get("message"))
            ):
                msg = row.get("message")
                yield (
                    "user",
                    text(msg.get("text") if isinstance(msg, dict) else msg),
                    row.get("timestamp"),
                )
                yield "assistant", text(row.get("response")), row.get("timestamp")
                yield "tool", text([row]), row.get("timestamp")
    elif agent == "export":
        if "mapping" in o:
            for node in o["mapping"].values():
                msg = node.get("message") or {}
                if injected(node) or injected(msg) or injected(msg.get("content")):
                    yield "excluded", "", None
                    continue
                parts = msg.get("content", {}).get("parts", [])
                yield (
                    msg.get("author", {}).get("role"),
                    "\n".join(x for x in parts if isinstance(x, str)),
                    msg.get("create_time"),
                )
        else:
            for msg in o.get("chat_messages", o.get("messages", [])):
                if injected(msg):
                    yield "excluded", "", None
                    continue
                role = msg.get("role", msg.get("sender"))
                yield (
                    "user" if role == "human" else role,
                    text(msg.get("text") or msg.get("content")),
                    msg.get("created_at"),
                )


def inputs(home, stats):
    patterns = {
        "codex": [".codex/sessions/**/*.jsonl", ".codex/archived_sessions/**/*.jsonl"],
        "claude": [".claude/projects/**/*.jsonl"],
        "kiro": [".kiro/sessions/*/*/messages.jsonl"],
        "copilot": [".copilot/session-state/*/events.jsonl"],
        "vscode": ["AppData/Roaming/Code/User/workspaceStorage/*/chatSessions/*.jsonl"],
        "export": [
            "Downloads/conversations.json",
            "Downloads/*/conversations.json",
            ".agents/brain-import/*.json",
        ],
    }
    for agent, globs in patterns.items():
        for pattern in globs:
            for p in home.glob(pattern):
                if "subagents" not in p.parts and not p.is_symlink():
                    yield (
                        agent,
                        p,
                        digest(
                            agent,
                            p.stem[-36:]
                            if agent not in ("kiro", "copilot")
                            else p.parent.name,
                        ),
                    )
    roots = [home / ".gemini" / name for name in ("antigravity", "antigravity-ide")]
    logs = {}
    for root in roots:
        for folder in (root / "brain").glob("*"):
            prefix = folder / ".system_generated/logs"
            for name in ("transcript_full.jsonl", "transcript.jsonl"):
                p = prefix / name
                if p.exists() and p.stat().st_size:
                    if (
                        folder.name not in logs
                        or p.stat().st_size > logs[folder.name].stat().st_size
                    ):
                        logs[folder.name] = p
                    break
    for session, path in logs.items():
        yield "antigravity", path, digest("antigravity", session)
    stats["antigravity_binary_only"] = len(
        {p.stem for r in roots for p in (r / "conversations").glob("*.db")}
        - logs.keys()
    )
    for app in ("Cursor", "Kiro", "Code"):
        if (home / f"AppData/Roaming/{app}/User/globalStorage/state.vscdb").exists():
            stats["unparsed_" + app + "_app_state"] = 1


def exports(f, check):
    """Stream top-level JSON objects, retaining at most one exported conversation."""
    buf = b""
    while True:
        chunk = f.read(65536)
        buf += chunk
        while buf:
            start = len(buf) - len(buf.lstrip(b" \n\r\t[,\xef\xbb\xbf"))
            if start == len(buf) or buf[start:].strip() == b"]":
                check.update(buf)
                buf = b""
                break
            try:
                decoded = buf[start:].decode("utf8", errors="surrogateescape")
                obj, end = json.JSONDecoder().raw_decode(decoded)
            except ValueError:
                if not chunk or len(buf) > 64 * 1024**2:
                    raise ValueError("Invalid or oversized export record")
                break
            consumed = start + len(
                decoded[:end].encode("utf8", errors="surrogateescape")
            )
            check.update(buf[:consumed])
            buf = buf[consumed:]
            yield obj, f.tell() - len(buf)
        if not chunk:
            return


def scan_file(db, agent, path, sid, receive, counts, retract):
    stat = path.stat()
    key = digest("adapter2", str(path))
    old = db.execute("SELECT * FROM cursors WHERE key=?", (key,)).fetchone()
    state = {}
    # Persist anonymous identity across rewrites. A named header always takes
    # precedence, so ordinary session rotation still retains distinct sessions.
    if old and agent in ("codex", "copilot", "claude", "vscode"):
        state["fallback"] = json.loads(old["state"]).get("fallback")
    errors = counts["partial"] + counts["invalid_rows"]
    if agent == "antigravity":
        if old and not json.loads(old["state"]).get("strict_wrapper"):
            old = None
        state["strict_wrapper"] = True
    if agent in ("codex", "copilot"):
        if old and not json.loads(old["state"]).get("safe_header"):
            old = None
        state["safe_header"] = True
    if agent == "claude":
        # Replay only pre-boundary checkpoints, keeping the same membership key.
        if old and json.loads(old["state"]).get("isolated_sessions") != 2:
            old = None
        state["isolated_sessions"] = 2
    if agent == "kiro":
        meta = path.with_name("session.json")
        metadata = (
            json.loads(meta.read_text(encoding="utf-8-sig")) if meta.exists() else {}
        )
        paths = metadata.get("workspacePaths", [])
        stable = metadata.get("sessionId") or metadata.get("id") or path.parent.name
        state["sid"] = digest(agent, stable)
        if old and json.loads(old["state"]).get("sid") != state["sid"]:
            old = None
        state["scope"] = (
            workspace(paths[0]) if len(paths) == 1 and isinstance(paths[0], str) else ""
        )
        if old and json.loads(old["state"]).get("scope") != state["scope"]:
            old = None
    if (
        old
        and json.loads(old["state"]).get("finalized")
        and (stat.st_size, stat.st_mtime_ns) == (old["size"], old["stamp"])
    ):
        counts["unchanged"] += 1
        return
    with path.open("rb") as f:
        if (
            old
            and "record_number" in json.loads(old["state"])
            and stat.st_size > old["size"]
            and old["size"]
        ):
            # Detect replacement/truncation before resuming, including rewritten prefixes.
            remaining = old["size"]
            check = hashlib.sha256()
            while remaining:
                block = f.read(min(remaining, 1048576))
                if not block:
                    break
                remaining -= len(block)
                check.update(block)
            if check.hexdigest() == old["checksum"]:
                state = json.loads(old["state"])
                counts["resumed"] += 1
            else:
                f.seek(0)
        if not f.tell():
            check = hashlib.sha256()
            state["generation"] = digest(key, stat.st_mtime_ns, stat.st_size)
        generation = state.setdefault("generation", digest(key, stat.st_mtime_ns))
        sessions = set()
        if f.tell() and not state.get("finalized"):
            sessions.add(state.get("sid") or state.get("fallback") or sid)
            sessions.update(
                row[0]
                for row in db.execute(
                    "SELECT DISTINCT sid FROM members WHERE source=? AND generation=?",
                    (key, generation),
                )
            )
        state["finalized"] = False

        def checkpoint(offset):
            if "cwd" in state:
                state["scope"] = workspace(state.pop("cwd"))
            db.execute(
                "INSERT OR REPLACE INTO cursors VALUES(?,?,?,?,?)",
                (key, offset, stat.st_mtime_ns, check.hexdigest(), json.dumps(state)),
            )
            db.commit()

        def lines():
            while True:
                pos = f.tell()
                line = f.readline()
                if not line:
                    return
                try:
                    obj = json.loads(line) if line.strip() else {}
                except (ValueError, UnicodeError):
                    if not line.endswith(b"\n"):
                        f.seek(pos)
                        counts["partial"] += 1
                        return
                    counts["invalid_rows"] += 1
                    state["damaged"] = True
                    check.update(line)
                    continue
                check.update(line)
                yield obj, f.tell()

        records = exports(f, check) if agent == "export" else lines()
        for idx, (o, offset) in enumerate(records):
            state["record_number"] = state.get("record_number", 0) + 1
            if agent in (
                "codex",
                "claude",
                "copilot",
                "vscode",
            ) and not state.get("fallback"):
                # Missing session identifiers must not turn renamed copies into independent votes.
                state["fallback"] = digest(agent, o)
            session = (
                digest("export", o.get("id") or o.get("uuid") or digest(o))
                if agent == "export"
                else state.get("fallback", sid)
            )
            # Anonymous Claude rows never inherit or mutate named session state.
            record = state
            if agent == "claude":
                named = o.get("sessionId")
                if isinstance(named, str) and named.strip():
                    incoming = digest(agent, named)
                    record = state.setdefault("claude_sessions", {}).setdefault(
                        incoming, {"sid": incoming}
                    )
                else:
                    record = {}
            if (
                agent == "copilot"
                and str(o.get("type")).startswith("tool.")
                and o["type"]
                not in (
                    "tool.execution_complete",
                    "tool.execution_completed",
                    "tool.result",
                    "tool.execution_start",
                )
            ):
                counts["copilot_unhandled_tool_events"] += 1
            for part, (role, body, when) in enumerate(decode(agent, o, record)):
                if agent == "copilot" and role == "tool" and not body:
                    counts["copilot_unreadable_outputs"] += 1
                if record.get("skip"):
                    continue
                if "cwd" in record:
                    record["scope"] = workspace(record.pop("cwd"))
                event_id = (
                    o.get("uuid") or o.get("id") or (o.get("payload") or {}).get("id")
                )
                if event_id is None:
                    event_id = o.get("step_index")
                if agent == "export":
                    event_id = digest("export", session, part)
                elif event_id is None:
                    event_id = digest("position", state["record_number"])
                owner = record.get("sid") or session
                sessions.add(owner)
                fingerprint = digest(owner, role, digest(event_id, part))
                db.execute(
                    "INSERT OR REPLACE INTO members VALUES(?,?,?,?)",
                    (key, owner, fingerprint, generation),
                )
                receive(
                    agent,
                    owner,
                    record.get("scope", ""),
                    role,
                    body,
                    day(when),
                    digest(event_id, part),
                )
            sessions.add(record.get("sid") or session)
            if (idx + 1) % 100 == 0 or agent == "export":
                checkpoint(offset)
        # A complete rewrite can retract removed records. Preserve other sessions on
        # rotation and do not infer deletions from damaged or incomplete sources.
        if (
            not state.get("damaged")
            and errors == counts["partial"] + counts["invalid_rows"]
            and f.tell() == stat.st_size
            and path.stat().st_mtime_ns == stat.st_mtime_ns
        ):
            # Kiro has one session per file. Retire pre-migration first-row
            # identities only after a complete read, respecting other copies.
            if agent == "kiro":
                sessions.update(
                    row[0]
                    for row in db.execute(
                        "SELECT DISTINCT sid FROM members WHERE source=?", (key,)
                    )
                )
            for owner in sessions:
                lost = db.execute(
                    "SELECT message FROM members WHERE source=? AND sid=? AND generation!=?",
                    (key, owner, generation),
                ).fetchall()
                db.execute(
                    "DELETE FROM members WHERE source=? AND sid=? AND generation!=?",
                    (key, owner, generation),
                )
                for (message,) in lost:
                    if not db.execute(
                        "SELECT 1 FROM members WHERE message=?", (message,)
                    ).fetchone():
                        retract(message)
            state["finalized"] = True
        checkpoint(f.tell())


def opencode(db, path, receive, counts, retract):
    from contextlib import closing

    def file_key(p):
        if not p.exists():
            return None
        stat = p.stat()
        return stat.st_ino, stat.st_mtime_ns, stat.st_size

    # Include the WAL, since a committed transaction may not yet touch the main file.
    file_inode = path.stat().st_ino
    signature = digest(
        "parent-context-v2",
        file_key(path),
        file_key(path.with_name(path.name + "-wal")),
    )
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as src:
        src.execute("BEGIN")
        tables = {
            x[0]
            for x in src.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        for table, query in (
            (
                "part",
                """SELECT json_array('message',p.message_id),p.session_id,s.directory,m.data,
                          json_group_array(json(p.data) ORDER BY p.time_created,p.id),
                          min(p.time_created),max(p.time_updated)
                   FROM part p JOIN message m ON p.message_id=m.id JOIN session s ON s.id=p.session_id
                   WHERE s.parent_id IS NULL AND json_extract(p.data,'$.type')='text'
                   GROUP BY p.session_id,p.message_id
                   UNION ALL
                   SELECT p.id,p.session_id,s.directory,m.data,p.data,p.time_created,p.time_updated
                   FROM part p JOIN message m ON p.message_id=m.id JOIN session s ON s.id=p.session_id
                   WHERE s.parent_id IS NULL AND json_extract(p.data,'$.type') IN ('tool','tool_result','tool-result')""",
            ),
            (
                "session_message",
                """SELECT p.id,p.session_id,s.directory,p.type,p.data,p.time_created,p.time_updated
                        FROM session_message p JOIN session_v2 s ON s.id=p.session_id
                        WHERE s.parent_id IS NULL AND p.type IN ('user','assistant','tool','tool_result','tool-result')""",
            ),
        ):
            if table not in tables:
                counts["absent_" + table] += 1
                continue
            key = digest("tools5", str(path), table)
            prev = db.execute(
                "SELECT checksum FROM cursors WHERE key=?", (key,)
            ).fetchone()
            if prev and prev[0] == signature:
                counts["opencode_unchanged_tables"] += 1
                continue
            # Reconcile row identities independently of the timestamp high-water mark.
            # A restored database may have older timestamps and reuse row identifiers.
            db.execute(
                "CREATE TABLE IF NOT EXISTS source_rows(source TEXT, rowkey TEXT, fingerprint TEXT, PRIMARY KEY(source,rowkey))"
            )
            prior = dict(
                db.execute(
                    "SELECT rowkey,fingerprint FROM source_rows WHERE source=?", (key,)
                )
            )

            def prune(rowkey, current, key=key):
                old = db.execute(
                    "SELECT message FROM members WHERE source=? AND sid=?",
                    (key, rowkey),
                ).fetchall()
                for (message,) in old:
                    if message in current:
                        continue
                    db.execute(
                        "DELETE FROM members WHERE source=? AND sid=? AND message=?",
                        (key, rowkey, message),
                    )
                    if not db.execute(
                        "SELECT 1 FROM members WHERE message=?", (message,)
                    ).fetchone():
                        retract(message)

            scopes = {}
            for idx, (message_id, sid, folder, role, data, when, stamp) in enumerate(
                src.execute(query)
            ):
                hidden = False
                if table == "part":
                    parent = json.loads(role)
                    hidden = injected(parent)
                    role = parent.get("role")
                record_key = digest(message_id)
                checksum = digest(
                    hidden,
                    sid,
                    stamp,
                    when,
                    file_inode,
                    folder,
                    role,
                    hashlib.sha256(
                        data.encode() if isinstance(data, str) else data
                    ).hexdigest(),
                )
                if prior.pop(record_key, None) == checksum:
                    continue
                current = set()
                obj = json.loads(data)
                grouped = table == "part" and isinstance(obj, list)
                if grouped:
                    # Preserve boundaries so an isolated quote cannot become a command.
                    obj = {
                        "text": "\n".join(
                            text(x.get("text") or x.get("content"))
                            for x in obj
                            if not injected(x)
                        )
                    }
                    hidden = hidden or not obj["text"].strip()
                if not hidden and not injected(obj):
                    if folder not in scopes:
                        scopes[folder] = workspace(folder)

                    def emit(
                        speaker,
                        content,
                        part_id,
                        sid=sid,
                        folder=folder,
                        scopes=scopes,
                        when=when,
                        current=current,
                        record_key=record_key,
                        key=key,
                    ):
                        ref = digest(digest("opencode", sid), speaker, part_id)
                        current.add(ref)
                        db.execute(
                            "INSERT OR REPLACE INTO members VALUES(?,?,?,?)",
                            (key, record_key, ref, signature),
                        )
                        receive(
                            "opencode",
                            digest("opencode", sid),
                            scopes[folder],
                            speaker,
                            content,
                            day(when),
                            part_id,
                        )

                    kinds = {"tool", "tool_result", "tool-result"}
                    if role in kinds or obj.get("type") in kinds:
                        blocks = [obj]
                    else:
                        emit(
                            role,
                            text(obj.get("text") or obj.get("content")),
                            digest(message_id) if grouped else digest(message_id, when),
                        )
                        blocks = (
                            obj.get("content")
                            if isinstance(obj.get("content"), list)
                            else []
                        )
                    for i, block in enumerate(blocks):
                        if not isinstance(block, dict) or injected(block):
                            continue
                        if block is not obj and block.get("type") not in kinds:
                            if "tool" in str(block.get("type", "")):
                                counts["opencode_unhandled_tool_parts"] += 1
                            continue
                        state = block.get("state") or block
                        if not isinstance(state, dict) or state.get("status") in (
                            "pending",
                            "running",
                        ):
                            continue
                        content = tool_text(
                            state.get("output")
                            or state.get("content")
                            or state.get("result")
                        )
                        if content and not injected(state):
                            emit("tool", content, digest(message_id, when, i))
                        else:
                            counts["opencode_unreadable_outputs"] += 1
                prune(record_key, current)
                db.execute(
                    "INSERT OR REPLACE INTO source_rows VALUES(?,?,?)",
                    (key, record_key, checksum),
                )
                if (idx + 1) % 100 == 0:
                    db.commit()
            for record_key in prior:
                prune(record_key, set())
                db.execute(
                    "DELETE FROM source_rows WHERE source=? AND rowkey=?",
                    (key, record_key),
                )
            db.execute(
                "INSERT OR REPLACE INTO cursors VALUES(?,0,0,?,'{}')", (key, signature)
            )
            db.commit()


def scan(db, home, receive, retract):
    db.execute(
        "CREATE TABLE IF NOT EXISTS members(source TEXT,sid TEXT,message TEXT,generation TEXT,PRIMARY KEY(source,sid,message))"
    )
    db.execute("CREATE INDEX IF NOT EXISTS members_msg ON members(message)")
    counts = Counter()
    sources = list(inputs(home, counts))
    oc = home / ".local/share/opencode/opencode.db"
    if oc.exists():
        sources.append(("opencode", oc, None))
    for agent, path, sid in sources:
        counts[agent + "_files"] += 1
        try:
            with db:
                if agent == "opencode":
                    opencode(db, path, receive, counts, retract)
                else:
                    scan_file(db, agent, path, sid, receive, counts, retract)
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            sqlite3.Error,
        ) as exc:
            counts[agent + "_failed_" + type(exc).__name__] += 1
    return dict(counts)
