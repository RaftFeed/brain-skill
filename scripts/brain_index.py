"""Markdown vault indexer, incremental SQLite FTS5/trigram+QMD hybrid search, HOT_MEMORY, and retroactive linker."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

CATEGORIES = ("resources", "playbooks", "lessons", "decisions")
HOT_MEMORY_MAX_BYTES = 2048
DEFAULT_LINK_MIN_SCORE = 0.25
DEFAULT_STATS_TOP = 10
FOLDER_CONTEXT = {
    "resources": "Curated websites, repos, tools, papers, and references",
    "playbooks": "Reusable how-tos, fixes, workflows, and dead-ends",
    "lessons": "User corrections, preferences, and verified gotchas",
    "decisions": "Architecture tradeoffs and locked choices",
}
OR_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "do", "for", "from",
        "how", "in", "is", "it", "of", "on", "or", "that", "the", "this", "to",
        "use", "using", "with", "fix", "bug", "error", "issue", "guide", "note",
        "file", "code", "app", "run", "test", "config",
    }
)


def default_vault_dir() -> Path:
    env = os.environ.get("BRAIN_VAULT_DIR")
    if env:
        return Path(env).expanduser()
    cfg_path = Path.home() / ".agents" / "cache" / "brain-config.json"
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(cfg, dict) and cfg.get("vault"):
                return Path(str(cfg["vault"])).expanduser()
        except (OSError, json.JSONDecodeError):
            pass
    return Path.home() / ".agents" / "brain"


def default_db_path() -> Path:
    env = os.environ.get("BRAIN_DB_PATH")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".agents" / "cache" / "brain.db"


def _strip_quoted_or_comment(val: str) -> str:
    m_dq = re.match(r'^"([^"]*)"(?:\s+#.*)?$', val)
    if m_dq:
        return m_dq.group(1)
    m_sq = re.match(r"^'([^']*)'(?:\s+#.*)?$", val)
    if m_sq:
        return m_sq.group(1)
    if not val.startswith(("http://", "https://")):
        val = re.sub(r"\s+#.*$", "", val).strip()
    return val.strip("\"'")


def parse_frontmatter(text: str) -> tuple[dict[str, object], str]:
    """Parse simple YAML frontmatter (inline lists, block lists, quoted values, and inline comments)."""
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.DOTALL)
    if not m:
        return {}, text
    raw_fm, body = m.group(1), m.group(2)
    meta: dict[str, object] = {}
    current_list_key: str | None = None
    for raw_line in raw_fm.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if current_list_key is not None and re.match(r"^-\s+", stripped):
            item = _strip_quoted_or_comment(re.sub(r"^-\s+", "", stripped))
            if item:
                lst = meta.setdefault(current_list_key, [])
                if isinstance(lst, list):
                    lst.append(item)
            continue
        current_list_key = None
        if ":" not in stripped:
            continue
        key, val = stripped.split(":", 1)
        key = key.strip()
        val = val.strip()
        if val == "" or val.startswith("#"):
            meta[key] = []
            current_list_key = key
            continue
        val_list = re.sub(r"\s+#.*$", "", val).strip()
        if val_list.startswith("[") and val_list.endswith("]"):
            items = [_strip_quoted_or_comment(x.strip()) for x in val_list[1:-1].split(",") if x.strip()]
            meta[key] = items
            continue
        cleaned = _strip_quoted_or_comment(val)
        if cleaned.isdigit() and not (val.startswith('"') or val.startswith("'")):
            meta[key] = int(cleaned)
        else:
            meta[key] = cleaned
    return meta, body


def sanitize_fts_query(query: str, mode: str = "and", drop_stopwords: bool = False) -> str:
    """Convert raw user query into safe quoted FTS5 AND/OR tokens."""
    tokens = re.findall(r"[A-Za-z0-9_]+", query)
    if not tokens:
        return ""
    if drop_stopwords:
        filtered = [tok for tok in tokens if tok.lower() not in OR_STOPWORDS]
        if filtered:
            tokens = filtered
    joiner = " AND " if mode == "and" else " OR "
    return joiner.join(f'"{tok}"' for tok in tokens)


def _create_v3_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY,
            path TEXT UNIQUE NOT NULL,
            rel_path TEXT NOT NULL,
            folder TEXT NOT NULL,
            mtime_ns INTEGER NOT NULL DEFAULT 0,
            sha256 TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL,
            type TEXT NOT NULL,
            tags TEXT NOT NULL,
            usefulness TEXT NOT NULL,
            rarity TEXT NOT NULL,
            status TEXT NOT NULL,
            scope TEXT NOT NULL DEFAULT 'global',
            seen_count INTEGER NOT NULL DEFAULT 1,
            updated TEXT NOT NULL DEFAULT '',
            retire_when TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            body TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_notes_status_type ON notes(status, type);
        CREATE INDEX IF NOT EXISTS idx_notes_scope ON notes(scope);
        CREATE INDEX IF NOT EXISTS idx_notes_rel_path ON notes(rel_path);

        CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
            title,
            tags,
            body,
            content='notes',
            content_rowid='id',
            tokenize='porter unicode61'
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS notes_trigram USING fts5(
            title,
            tags,
            body,
            content='notes',
            content_rowid='id',
            tokenize='trigram'
        );

        CREATE TRIGGER IF NOT EXISTS notes_ai AFTER INSERT ON notes BEGIN
            INSERT INTO notes_fts(rowid, title, tags, body)
            VALUES (new.id, new.title, new.tags, new.body);
            INSERT INTO notes_trigram(rowid, title, tags, body)
            VALUES (new.id, new.title, new.tags, new.body);
        END;

        CREATE TRIGGER IF NOT EXISTS notes_ad AFTER DELETE ON notes BEGIN
            INSERT INTO notes_fts(notes_fts, rowid, title, tags, body)
            VALUES ('delete', old.id, old.title, old.tags, old.body);
            INSERT INTO notes_trigram(notes_trigram, rowid, title, tags, body)
            VALUES ('delete', old.id, old.title, old.tags, old.body);
        END;

        CREATE TRIGGER IF NOT EXISTS notes_au AFTER UPDATE OF title, tags, body ON notes BEGIN
            INSERT INTO notes_fts(notes_fts, rowid, title, tags, body)
            VALUES ('delete', old.id, old.title, old.tags, old.body);
            INSERT INTO notes_fts(rowid, title, tags, body)
            VALUES (new.id, new.title, new.tags, new.body);
            INSERT INTO notes_trigram(notes_trigram, rowid, title, tags, body)
            VALUES ('delete', old.id, old.title, old.tags, old.body);
            INSERT INTO notes_trigram(rowid, title, tags, body)
            VALUES (new.id, new.title, new.tags, new.body);
        END;
        """
    )


def ensure_db(db_path: Path, migrate: bool = False) -> tuple[sqlite3.Connection, str]:
    """Open brain.db with WAL mode and return (conn, schema_mode) where schema_mode is 'v3' or 'legacy'."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
    except sqlite3.OperationalError:
        pass

    note_cols = {r["name"] for r in conn.execute("PRAGMA table_info(notes)").fetchall()}
    fts_cols = {r["name"] for r in conn.execute("PRAGMA table_info(notes_fts)").fetchall()}

    has_v3 = {"path", "rel_path", "mtime_ns", "sha256", "scope", "summary", "body"}.issubset(note_cols)
    if has_v3:
        _create_v3_schema(conn)
        return conn, "v3"

    if fts_cols or note_cols:
        if migrate:
            conn.executescript(
                """
                DROP TRIGGER IF EXISTS notes_ai;
                DROP TRIGGER IF EXISTS notes_ad;
                DROP TRIGGER IF EXISTS notes_au;
                DROP TABLE IF EXISTS notes_fts;
                DROP TABLE IF EXISTS notes_trigram;
                DROP TABLE IF EXISTS notes;
                """
            )
            _create_v3_schema(conn)
            return conn, "v3"
        print(
            "Warning: brain.db uses legacy schema; run `brain_index.py sync` to upgrade to v2.2 incremental external-content schema.",
            file=sys.stderr,
        )
        return conn, "legacy"

    _create_v3_schema(conn)
    return conn, "v3"


def cmd_init(vault_dir: Path) -> None:
    vault_dir.mkdir(parents=True, exist_ok=True)
    for sub in CATEGORIES:
        (vault_dir / sub).mkdir(parents=True, exist_ok=True)
    index_file = vault_dir / "INDEX.md"
    if not index_file.exists():
        index_file.write_text(
            "# AI-Brain Index\n\n_Empty. Run `brain_index.py sync` after adding notes._\n",
            encoding="utf-8",
            newline="\n",
        )
    hot_file = vault_dir / "HOT_MEMORY.md"
    if not hot_file.exists():
        hot_file.write_text(
            "# HOT_MEMORY (Bounded <= 2 KB Startup Recall)\n\n_Empty. Run `brain_index.py sync` after adding notes._\n",
            encoding="utf-8",
            newline="\n",
        )


def _infer_type(note_path: Path, vault_dir: Path, meta: dict[str, object]) -> str:
    if meta.get("type"):
        return str(meta["type"]).lower()
    rel = note_path.relative_to(vault_dir)
    if rel.parts:
        return rel.parts[0].rstrip("s")
    return "note"


def _normalize_scope(raw_scope: object) -> str:
    s = str(raw_scope or "global").strip().lower()
    return s or "global"


def _extract_summary_line(body: str) -> str:
    m = re.search(r"^##\s+Summary\s*\n+(.+?)(?:\n\n|\n##|\Z)", body, re.MULTILINE | re.DOTALL)
    raw = m.group(1) if m else body
    line = re.sub(r"\s+", " ", raw).strip()
    return line[:100] + ("..." if len(line) > 100 else "")


def _ebbinghaus_retention(updated_str: str, seen_count: int, today: date | None = None) -> float:
    """Ebbinghaus retention R = exp(-dt / S); stability S grows with seen_count."""
    if not updated_str:
        return 0.50
    try:
        dt_date = datetime.strptime(updated_str[:10], "%Y-%m-%d").date()
    except ValueError:
        return 0.50
    ref = today or datetime.now(timezone.utc).date()
    days_elapsed = max(0, (ref - dt_date).days)
    stability = 30.0 * (1.0 + 0.75 * max(0, seen_count - 1))
    return round(math.exp(-days_elapsed / stability), 4)


def _importance_norm(usefulness: str, seen_count: int) -> float:
    base = {"high": 0.60, "medium": 0.30}.get(usefulness, 0.0)
    repeat = min(0.40, 0.10 * max(0, seen_count - 1))
    return base + repeat


def _folder_context_for(path_str: str) -> str:
    parent = Path(path_str).parent.name.lower()
    if parent in FOLDER_CONTEXT:
        return f"{parent}: {FOLDER_CONTEXT[parent]}"
    return "vault: General AI-Brain note"


def _render_index(vault_dir: Path, rows: list[dict[str, object]]) -> str:
    lines: list[str] = [
        "# AI-Brain Index",
        "",
        f"Total notes: **{len(rows)}**",
        "",
    ]
    grad = [
        r for r in rows
        if r["status"] == "active" and (int(r["seen_count"]) >= 2 or r["usefulness"] == "high")
    ]
    grad.sort(key=lambda r: (int(r["seen_count"]), str(r["updated"])), reverse=True)
    if grad:
        lines.append("## Graduation Candidates (`seen_count >= 2` or `usefulness: high`)")
        for r in grad[:15]:
            scope_note = f", scope={r['scope']}" if r.get("scope", "global") != "global" else ""
            lines.append(
                f"- [[{r['rel_path']}|{r['title']}]] (`{r['type']}`, seen={r['seen_count']}, usefulness={r['usefulness']}{scope_note})"
            )
        if len(grad) > 15:
            lines.append(f"- _...and {len(grad) - 15} more (run `brain_index.py stats`)_")
        lines.append("")

    retire = [r for r in rows if r["status"] == "active" and str(r.get("retire_when") or "").strip()]
    if retire:
        lines.append("## Retire Check (`retire_when` set)")
        for r in retire[:15]:
            lines.append(f"- [[{r['rel_path']}|{r['title']}]] — `{r['retire_when']}`")
        lines.append("")

    ship = [
        r for r in rows
        if r["status"] == "active" and r["rarity"] in ("rare", "epic")
    ]
    if ship:
        lines.append("## Ship Candidates (`rarity: rare/epic`)")
        for r in ship[:15]:
            lines.append(f"- [[{r['rel_path']}|{r['title']}]] (`{r['type']}`, rarity={r['rarity']}, usefulness={r['usefulness']})")
        lines.append("")

    grouped: dict[str, list[dict[str, object]]] = {}
    for r in rows:
        grouped.setdefault(str(r["folder"]), []).append(r)

    for folder in (*CATEGORIES, "other"):
        items = grouped.get(folder, [])
        if not items:
            continue
        lines.append(f"## {folder.capitalize()}")
        for r in items[:40]:
            rarity_tag = f" | rarity:{r['rarity']}" if r["rarity"] != "not-assessed" else ""
            scope_tag = f" | scope:{r['scope']}" if r.get("scope", "global") != "global" else ""
            tags = f" [{r['tags']}]" if r["tags"] else ""
            status_tag = ""
            if r["status"] == "stale":
                status_tag = " *(stale)*"
            elif r["status"] == "graduated":
                status_tag = " *(graduated)*"
            lines.append(f"- [[{r['rel_path']}|{r['title']}]] — `{r['usefulness']}{rarity_tag}{scope_tag}`{tags}{status_tag}")
        if len(items) > 40:
            lines.append(f"- _...and {len(items) - 40} more (use `brain_index.py search`)_")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _render_hot_memory(rows: list[dict[str, object]], today: date | None = None) -> str:
    """Bounded <= 2,048-byte UTF-8 startup snapshot of top global active notes ranked with Ebbinghaus decay."""
    header = "# HOT_MEMORY (Bounded <= 2 KB Startup Recall)\n\n"
    usefulness_norm = {"high": 1.0, "medium": 0.55, "low": 0.20}
    type_norm = {"lesson": 1.0, "decision": 1.0, "playbook": 0.70, "resource": 0.35}
    active = [r for r in rows if r["status"] == "active" and _normalize_scope(r.get("scope")) == "global"]

    def _hot_key(r: dict[str, object]) -> tuple[float, int, str]:
        seen = int(r["seen_count"])
        ret = _ebbinghaus_retention(str(r.get("updated") or ""), seen, today=today)
        u = usefulness_norm.get(str(r["usefulness"]), 0.10)
        t = type_norm.get(str(r["type"]), 0.25)
        repeat = min(1.0, max(0, seen - 1) / 2.0)
        # Decayed priority prevents stale old-project notes from camping forever.
        score = round(0.32 * u + 0.18 * t + 0.30 * ret + 0.20 * (repeat * (0.25 + 0.75 * ret)), 5)
        return (score, seen, str(r.get("updated") or ""))

    active.sort(key=_hot_key, reverse=True)
    out = header
    for r in active:
        title = str(r["title"])[:80]
        summary = str(r["summary"])[:100]
        line = f"- [[{r['rel_path']}|{title}]] (`{r['type']}`, seen={r['seen_count']}) — {summary}\n"
        if len((out + line).encode("utf-8")) > HOT_MEMORY_MAX_BYTES:
            continue
        out += line
    return out


def _parse_note_record(md_path: Path, vault_dir: Path, raw_bytes: bytes, mtime_ns: int) -> dict[str, object]:
    text = raw_bytes.decode("utf-8", errors="replace")
    meta, body = parse_frontmatter(text)
    title = str(meta.get("title") or md_path.stem.replace("-", " ").title())
    note_type = _infer_type(md_path, vault_dir, meta)
    raw_tags = meta.get("tags", [])
    tags_str = ", ".join(raw_tags) if isinstance(raw_tags, list) else str(raw_tags)
    usefulness = str(meta.get("usefulness") or "unknown").lower()
    rarity = str(meta.get("rarity") or "not-assessed").lower()
    status = str(meta.get("status") or "active").lower()
    scope = _normalize_scope(meta.get("scope"))
    if scope == "reels" and meta.get("domain"):
        tags_str = f"{tags_str}, {meta['domain']}"
    updated = str(meta.get("updated") or meta.get("created") or "")
    retire_when = str(meta.get("retire_when") or "")
    try:
        seen_count = int(meta.get("seen_count") or 1)
    except (TypeError, ValueError):
        seen_count = 1

    rel_parts = md_path.relative_to(vault_dir).parts
    rel = md_path.relative_to(vault_dir).as_posix()
    folder = rel_parts[0] if len(rel_parts) > 1 else "other"
    body_clean = body.strip()
    return {
        "path": str(md_path),
        "rel_path": rel,
        "folder": folder,
        "mtime_ns": mtime_ns,
        "sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "title": title,
        "type": note_type,
        "tags": tags_str,
        "usefulness": usefulness,
        "rarity": rarity,
        "status": status,
        "scope": scope,
        "seen_count": seen_count,
        "updated": updated,
        "retire_when": retire_when,
        "summary": _extract_summary_line(body_clean),
        "body": body_clean,
    }


def _sync_vault(vault_dir: Path, db_path: Path, full: bool = False, *, summaries: bool = True) -> dict[str, int]:
    if summaries:
        cmd_init(vault_dir)
    elif not vault_dir.is_dir():
        raise FileNotFoundError(vault_dir)
    conn, _ = ensure_db(db_path, migrate=True)

    if full:
        conn.execute("DELETE FROM notes")

    existing: dict[str, tuple[int, int, str]] = {
        str(r["path"]): (int(r["id"]), int(r["mtime_ns"]), str(r["sha256"]))
        for r in conn.execute("SELECT id, path, mtime_ns, sha256 FROM notes").fetchall()
    }

    added = 0
    updated_cnt = 0
    unchanged = 0
    seen_paths: set[str] = set()

    for md_path in sorted(vault_dir.rglob("*.md")):
        if "Brain Local" in md_path.parts or md_path.name in ("INDEX.md", "HOT_MEMORY.md", "Discovery Inbox.md"):
            continue
        p_str = str(md_path)
        seen_paths.add(p_str)
        try:
            mtime_ns = md_path.stat().st_mtime_ns
        except OSError:
            continue

        prev = existing.get(p_str)
        if not full and prev is not None and prev[1] == mtime_ns:
            unchanged += 1
            continue

        raw_bytes = md_path.read_bytes()
        digest = hashlib.sha256(raw_bytes).hexdigest()
        if not full and prev is not None and prev[2] == digest:
            conn.execute("UPDATE notes SET mtime_ns = ? WHERE id = ?", (mtime_ns, prev[0]))
            unchanged += 1
            continue

        rec = _parse_note_record(md_path, vault_dir, raw_bytes, mtime_ns)
        if prev is None:
            conn.execute(
                """
                INSERT INTO notes(
                    path, rel_path, folder, mtime_ns, sha256, title, type, tags,
                    usefulness, rarity, status, scope, seen_count, updated, retire_when, summary, body
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec["path"], rec["rel_path"], rec["folder"], rec["mtime_ns"], rec["sha256"],
                    rec["title"], rec["type"], rec["tags"], rec["usefulness"], rec["rarity"],
                    rec["status"], rec["scope"], rec["seen_count"], rec["updated"],
                    rec["retire_when"], rec["summary"], rec["body"],
                ),
            )
            added += 1
        else:
            conn.execute(
                """
                UPDATE notes
                SET rel_path=?, folder=?, mtime_ns=?, sha256=?, title=?, type=?, tags=?,
                    usefulness=?, rarity=?, status=?, scope=?, seen_count=?, updated=?,
                    retire_when=?, summary=?, body=?
                WHERE id=?
                """,
                (
                    rec["rel_path"], rec["folder"], rec["mtime_ns"], rec["sha256"],
                    rec["title"], rec["type"], rec["tags"], rec["usefulness"], rec["rarity"],
                    rec["status"], rec["scope"], rec["seen_count"], rec["updated"],
                    rec["retire_when"], rec["summary"], rec["body"], prev[0],
                ),
            )
            updated_cnt += 1

    deleted = 0
    for old_path, (row_id, _, _) in existing.items():
        if old_path not in seen_paths:
            conn.execute("DELETE FROM notes WHERE id = ?", (row_id,))
            deleted += 1

    conn.commit()
    if full:
        conn.execute("VACUUM")

    all_rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT rel_path, folder, title, type, tags, usefulness, rarity, status, scope,
                   seen_count, updated, retire_when, summary
            FROM notes
            ORDER BY rel_path
            """
        ).fetchall()
    ]
    conn.close()

    index_file = vault_dir / "INDEX.md"
    hot_file = vault_dir / "HOT_MEMORY.md"
    if summaries and (full or added or updated_cnt or deleted or not index_file.exists() or not hot_file.exists()):
        # These Markdown summaries may be tracked even when private cards are ignored.
        public_rows = [
            row for row in all_rows
            if row["scope"] != "reels" and not row["rel_path"].startswith("resources/saved-local/")
        ]
        index_file.write_text(_render_index(vault_dir, public_rows), encoding="utf-8", newline="\n")
        hot_file.write_text(_render_hot_memory(public_rows), encoding="utf-8", newline="\n")

    return {
        "total": len(all_rows),
        "added": added,
        "updated": updated_cnt,
        "deleted": deleted,
        "unchanged": unchanged,
    }


def cmd_sync(vault_dir: Path, db_path: Path, full: bool = False, *, summaries: bool = True) -> int:
    return _sync_vault(vault_dir, db_path, full=full, summaries=summaries)["total"]


def _qmd_query(query: str, limit: int) -> list[str]:
    """Optional QMD hybrid semantic search; returns ordered file paths or [] on absence/failure."""
    qmd_bin = shutil.which("qmd")
    if not qmd_bin:
        return []
    try:
        res = subprocess.run(
            [qmd_bin, "query", query, "-c", "ai-brain", "--json", "-n", str(limit * 2)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        if res.returncode != 0 or not res.stdout or not res.stdout.strip():
            return []
        data = json.loads(res.stdout)
        items = data if isinstance(data, list) else data.get("results", [])
        paths: list[str] = []
        for it in items:
            if isinstance(it, dict):
                p = it.get("file") or it.get("path") or it.get("filepath")
                if p:
                    paths.append(str(p))
        return paths
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return []


def _norm_rel_suffix(p: str) -> str:
    s = p.replace("\\", "/")
    s = re.sub(r"^qmd://[^/]+/", "", s)
    return s.lstrip("/").lower()


def _lookup_qmd_row_v3(conn: sqlite3.Connection, qp: str) -> dict[str, object] | None:
    q_norm = _norm_rel_suffix(qp)
    if not q_norm:
        return None
    sel = (
        "path, rel_path, title, type, tags, usefulness, rarity, status, scope, "
        "seen_count, updated, retire_when"
    )
    row = conn.execute(f"SELECT {sel} FROM notes WHERE lower(rel_path) = ? LIMIT 1", (q_norm,)).fetchone()
    if row:
        return dict(row)
    # Handle absolute OS paths returned by QMD by checking suffix against rel_path
    escaped = q_norm.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    row = conn.execute(
        f"SELECT {sel} FROM notes WHERE lower(replace(path, '\\', '/')) LIKE ? ESCAPE '\\' LIMIT 1",
        (f"%/{escaped}",),
    ).fetchone()
    if row:
        return dict(row)
    row = conn.execute(
        f"SELECT {sel} FROM notes WHERE lower(replace(path, '\\', '/')) = ? LIMIT 1",
        (q_norm,),
    ).fetchone()
    return dict(row) if row else None


def _cmd_search_legacy(
    conn: sqlite3.Connection,
    query: str,
    note_type: str | None,
    limit: int,
    include_stale: bool,
    force_or: bool,
    excl_resolved: Path | None,
) -> list[dict[str, object]]:
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(notes_fts)").fetchall()}
    has_v2 = "updated" in cols and "retire_when" in cols
    body_col_idx = 10 if has_v2 else 8
    sel_cols = (
        "path, title, type, tags, usefulness, rarity, status, seen_count, updated, retire_when"
        if has_v2
        else "path, title, type, tags, usefulness, rarity, status, seen_count, '' AS updated, '' AS retire_when"
    )

    def _run_fts(fts_q: str) -> list[dict[str, object]]:
        sql = f"""
            SELECT {sel_cols},
                   snippet(notes_fts, {body_col_idx}, '[', ']', '...', 18) AS snippet,
                   bm25(notes_fts) AS bm25_rank
            FROM notes_fts
            WHERE notes_fts MATCH ?
        """
        params: list[object] = [fts_q]
        if note_type:
            sql += " AND type = ?"
            params.append(note_type.lower())
        if not include_stale:
            sql += " AND status != 'stale'"
        sql += " ORDER BY bm25_rank LIMIT ?"
        params.append(max(limit * 4, 20))
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        if excl_resolved is not None:
            rows = [r for r in rows if Path(str(r["path"])).resolve() != excl_resolved]
        return rows

    fts_rows: list[dict[str, object]] = []
    fts_and = sanitize_fts_query(query, mode="and")
    if fts_and:
        if force_or:
            fts_rows = _run_fts(sanitize_fts_query(query, mode="or", drop_stopwords=True))
        else:
            fts_rows = _run_fts(fts_and)
            if not fts_rows:
                fts_or = sanitize_fts_query(query, mode="or", drop_stopwords=True)
                if fts_or != fts_and:
                    fts_rows = _run_fts(fts_or)

    ranked: list[dict[str, object]] = []
    for r in fts_rows:
        mag = abs(float(r["bm25_rank"]))
        lex_norm = mag / (1.0 + mag)
        ret = _ebbinghaus_retention(str(r.get("updated") or ""), int(r.get("seen_count") or 1))
        imp = _importance_norm(str(r.get("usefulness") or ""), int(r.get("seen_count") or 1))
        score = round(0.55 * lex_norm + 0.20 * ret + 0.25 * imp, 4)
        ranked.append(
            {
                "path": r["path"],
                "title": r["title"],
                "type": r["type"],
                "tags": r["tags"],
                "usefulness": r["usefulness"],
                "rarity": r["rarity"],
                "status": r["status"],
                "scope": "global",
                "seen_count": r["seen_count"],
                "updated": r.get("updated") or "",
                "retire_when": r.get("retire_when") or "",
                "folder_context": _folder_context_for(str(r["path"])),
                "retention": ret,
                "score": score,
                "snippet": r["snippet"],
                "rank": r.get("bm25_rank", 0.0),
            }
        )
    ranked.sort(key=lambda x: float(x["score"]), reverse=True)
    return ranked[:limit]


def cmd_search(
    db_path: Path,
    query: str,
    note_type: str | None = None,
    limit: int = 5,
    include_stale: bool = False,
    hybrid: bool = False,
    force_or: bool = False,
    exclude_path: str | None = None,
    scope: str | None = None,
) -> list[dict[str, object]]:
    if not db_path.exists():
        return []
    conn, schema_mode = ensure_db(db_path, migrate=False)
    excl_resolved = Path(exclude_path).resolve() if exclude_path else None
    scope_norm = scope.strip().lower() if scope and scope.strip() else None

    if schema_mode == "legacy":
        res = _cmd_search_legacy(conn, query, note_type, limit, include_stale, force_or, excl_resolved)
        conn.close()
        return res

    sel_cols = (
        "n.path, n.rel_path, n.title, n.type, n.tags, n.usefulness, n.rarity, "
        "n.status, n.scope, n.seen_count, n.updated, n.retire_when"
    )
    fts_pool = max(limit * 10, 50)
    tri_pool = max(limit * 6, 30)

    def _where_filters() -> tuple[str, list[object]]:
        clauses: list[str] = []
        params: list[object] = []
        if note_type:
            clauses.append("n.type = ?")
            params.append(note_type.lower())
        if not include_stale:
            clauses.append("n.status != 'stale'")
        if scope_norm:
            clauses.append("(n.scope = ? OR n.scope = 'global')")
            params.append(scope_norm)
        return (" AND " + " AND ".join(clauses)) if clauses else "", params

    def _run_fts(fts_q: str) -> list[dict[str, object]]:
        extra_sql, extra_params = _where_filters()
        sql = f"""
            SELECT {sel_cols},
                   snippet(notes_fts, 2, '[', ']', '...', 18) AS snippet,
                   bm25(notes_fts, 5.0, 3.0, 1.0) AS bm25_rank
            FROM notes_fts
            JOIN notes n ON n.id = notes_fts.rowid
            WHERE notes_fts MATCH ?{extra_sql}
            ORDER BY bm25_rank
            LIMIT ?
        """
        rows = [dict(r) for r in conn.execute(sql, [fts_q, *extra_params, fts_pool]).fetchall()]
        if excl_resolved is not None:
            rows = [r for r in rows if Path(str(r["path"])).resolve() != excl_resolved]
        return rows

    fts_rows: list[dict[str, object]] = []
    fts_and_matched = False
    fts_and = sanitize_fts_query(query, mode="and")
    if fts_and:
        if force_or:
            fts_rows = _run_fts(sanitize_fts_query(query, mode="or", drop_stopwords=True))
        else:
            fts_rows = _run_fts(fts_and)
            fts_and_matched = bool(fts_rows)
            if not fts_rows:
                fts_or = sanitize_fts_query(query, mode="or", drop_stopwords=True)
                if fts_or != fts_and:
                    fts_rows = _run_fts(fts_or)

    by_path: dict[str, dict[str, object]] = {}
    for r in fts_rows:
        mag = abs(float(r["bm25_rank"]))
        r["lex_norm"] = mag / (1.0 + mag)
        by_path[str(r["path"])] = r

    # Trigram companion lookup via indexed JOIN + BM25 ordering (zero N+1 scans)
    tri_tokens = [tok for tok in re.findall(r"[A-Za-z0-9_]+", query) if len(tok) >= 3]
    if tri_tokens:
        def _run_tri(joiner: str, drop_sw: bool = False) -> list[dict[str, object]]:
            toks = tri_tokens
            if drop_sw:
                filtered = [t for t in toks if t.lower() not in OR_STOPWORDS]
                if filtered:
                    toks = filtered
            tri_q = joiner.join(f'"{t}"' for t in toks)
            extra_sql, extra_params = _where_filters()
            sql = f"""
                SELECT {sel_cols},
                       snippet(notes_trigram, 2, '[', ']', '...', 18) AS snippet,
                       bm25(notes_trigram, 5.0, 3.0, 1.0) AS bm25_rank
                FROM notes_trigram
                JOIN notes n ON n.id = notes_trigram.rowid
                WHERE notes_trigram MATCH ?{extra_sql}
                ORDER BY bm25_rank
                LIMIT ?
            """
            try:
                return [dict(r) for r in conn.execute(sql, [tri_q, *extra_params, tri_pool]).fetchall()]
            except sqlite3.OperationalError:
                return []

        tri_rows = _run_tri(" OR ", drop_sw=True) if force_or else _run_tri(" AND ")
        if not tri_rows and len(tri_tokens) > 1 and not force_or and not fts_and_matched:
            tri_rows = _run_tri(" OR ", drop_sw=True)

        for d in tri_rows:
            p = str(d["path"])
            if p in by_path:
                continue
            if excl_resolved is not None and Path(p).resolve() == excl_resolved:
                continue
            mag = abs(float(d.get("bm25_rank") or 0.0))
            d["lex_norm"] = round(0.85 * (mag / (1.0 + mag)), 4) if mag > 0 else 0.40
            by_path[p] = d

    ranked: list[dict[str, object]] = []
    for r in by_path.values():
        ret = _ebbinghaus_retention(str(r.get("updated") or ""), int(r.get("seen_count") or 1))
        imp = _importance_norm(str(r.get("usefulness") or ""), int(r.get("seen_count") or 1))
        scope_boost = 0.08 if (scope_norm and str(r.get("scope") or "global") == scope_norm) else 0.0
        score = round(0.55 * float(r["lex_norm"]) + 0.20 * ret + 0.25 * imp + scope_boost, 4)
        ranked.append(
            {
                "path": r["path"],
                "title": r["title"],
                "type": r["type"],
                "tags": r["tags"],
                "usefulness": r["usefulness"],
                "rarity": r["rarity"],
                "status": r["status"],
                "scope": r.get("scope") or "global",
                "seen_count": r["seen_count"],
                "updated": r.get("updated") or "",
                "retire_when": r.get("retire_when") or "",
                "folder_context": _folder_context_for(str(r["path"])),
                "retention": ret,
                "score": score,
                "snippet": r["snippet"],
                "rank": r.get("bm25_rank", 0.0),
            }
        )

    ranked.sort(key=lambda x: float(x["score"]), reverse=True)

    if hybrid:
        qmd_paths = _qmd_query(query, limit)
        if qmd_paths:
            rrf: dict[str, float] = {}
            seen_qmd_paths: set[str] = set()
            for idx, item in enumerate(ranked, start=1):
                p = str(item["path"])
                ret = float(item["retention"])
                imp = _importance_norm(str(item["usefulness"]), int(item["seen_count"]))
                sb = 0.002 if (scope_norm and str(item.get("scope") or "global") == scope_norm) else 0.0
                rrf[p] = 0.45 / (60 + idx) + 0.002 * ret + 0.002 * imp + sb
            for idx, qp in enumerate(qmd_paths, start=1):
                matched_row = _lookup_qmd_row_v3(conn, qp)
                if not matched_row:
                    continue
                p = str(matched_row["path"])
                if p in seen_qmd_paths:
                    continue
                seen_qmd_paths.add(p)
                if excl_resolved is not None and Path(p).resolve() == excl_resolved:
                    continue
                if note_type and str(matched_row["type"]) != note_type.lower():
                    continue
                if not include_stale and str(matched_row["status"]) == "stale":
                    continue
                if scope_norm and str(matched_row.get("scope") or "global") not in (scope_norm, "global"):
                    continue
                if p in rrf:
                    rrf[p] += 0.55 / (60 + idx)
                else:
                    ret = _ebbinghaus_retention(str(matched_row.get("updated") or ""), int(matched_row.get("seen_count") or 1))
                    imp = _importance_norm(str(matched_row.get("usefulness") or ""), int(matched_row.get("seen_count") or 1))
                    sb = 0.002 if (scope_norm and str(matched_row.get("scope") or "global") == scope_norm) else 0.0
                    rrf[p] = 0.55 / (60 + idx) + 0.002 * ret + 0.002 * imp + sb
                    ranked.append(
                        {
                            "path": p,
                            "title": matched_row["title"],
                            "type": matched_row["type"],
                            "tags": matched_row["tags"],
                            "usefulness": matched_row["usefulness"],
                            "rarity": matched_row["rarity"],
                            "status": matched_row["status"],
                            "scope": matched_row.get("scope") or "global",
                            "seen_count": matched_row["seen_count"],
                            "updated": matched_row.get("updated") or "",
                            "retire_when": matched_row.get("retire_when") or "",
                            "folder_context": _folder_context_for(p),
                            "retention": ret,
                            "score": round(rrf[p], 5),
                            "snippet": "(matched via QMD semantic search)",
                            "rank": 0.0,
                        }
                    )
            for item in ranked:
                item["score"] = round(rrf.get(str(item["path"]), float(item["score"])), 5)
            ranked.sort(key=lambda x: float(x["score"]), reverse=True)

    conn.close()
    return ranked[:limit]


def cmd_dedupe(db_path: Path, query: str, limit: int = 5, scope: str | None = None) -> list[dict[str, object]]:
    return cmd_search(db_path, query, limit=limit, include_stale=True, scope=scope)


def _has_wikilink(text: str, rel_target: str) -> bool:
    stem = rel_target.removesuffix(".md")
    pat = re.compile(
        rf"(?:\[\[{re.escape(rel_target)}(?:\|[^\]]*)?\]\]|\[\[{re.escape(stem)}(?:\|[^\]]*)?\]\]|(?<![A-Za-z0-9_/-]){re.escape(rel_target)}(?![A-Za-z0-9_/-]))"
    )
    return bool(pat.search(text))


def _update_frontmatter_date(text: str, today_str: str) -> str:
    m = re.match(r"^(---\s*\n)(.*?)(\n---\s*\n?)(.*)$", text, re.DOTALL)
    if not m:
        return text
    prefix, fm_body, suffix, rest = m.group(1), m.group(2), m.group(3), m.group(4)
    if re.search(r"^updated:\s*.*$", fm_body, re.MULTILINE):
        fm_body = re.sub(r"^updated:\s*.*$", f"updated: {today_str}", fm_body, count=1, flags=re.MULTILINE)
    else:
        fm_body = fm_body.rstrip() + f"\nupdated: {today_str}"
    return prefix + fm_body + suffix + rest


def _append_wikilink(note_file: Path, rel_target: str, today_str: str, touch_updated: bool = True) -> bool:
    text = note_file.read_text(encoding="utf-8", errors="replace")
    if _has_wikilink(text, rel_target):
        return False
    link_line = f"- [[{rel_target}]]"
    m = re.search(r"^##\s+Links\s*$", text, re.MULTILINE)
    if m:
        after_header = m.end()
        next_h = re.search(r"^##\s+", text[after_header:], re.MULTILINE)
        if next_h:
            insert_at = after_header + next_h.start()
            before = text[:insert_at].rstrip()
            after = text[insert_at:]
            text = f"{before}\n{link_line}\n\n{after}"
        else:
            text = text.rstrip() + f"\n{link_line}\n"
    else:
        text = text.rstrip() + f"\n\n## Links\n{link_line}\n"
    if touch_updated:
        text = _update_frontmatter_date(text, today_str)
    note_file.write_text(text, encoding="utf-8", newline="\n")
    return True


def cmd_link(
    vault_dir: Path,
    db_path: Path,
    note_path: Path,
    limit: int = 3,
    apply: bool = False,
    min_score: float = DEFAULT_LINK_MIN_SCORE,
) -> dict[str, object]:
    """Find related notes above `min_score` (excluding self) and optionally insert bidirectional [[wikilinks]]."""
    vault_resolved = vault_dir.resolve()
    candidate = vault_resolved / note_path if not note_path.is_absolute() else note_path
    if not candidate.is_file() and note_path.is_file():
        candidate = note_path
    if not candidate.is_file():
        raise FileNotFoundError(f"Note not found: {note_path}")
    target_resolved = candidate.resolve()
    rel_source = target_resolved.relative_to(vault_resolved).as_posix()

    if not db_path.exists():
        cmd_sync(vault_dir, db_path)

    meta, _ = parse_frontmatter(target_resolved.read_text(encoding="utf-8", errors="replace"))
    tags = meta.get("tags", [])
    tag_str = " ".join(tags) if isinstance(tags, list) else str(tags)
    title_str = str(meta.get("title") or target_resolved.stem)
    query = f"{tag_str} {title_str}".strip()
    query_tokens = {
        tok.lower()
        for tok in re.findall(r"[A-Za-z0-9_]+", query)
        if len(tok) >= 2 and tok.lower() not in OR_STOPWORDS
    }

    hits = cmd_search(
        db_path,
        query,
        limit=limit + 5,
        force_or=True,
        exclude_path=str(target_resolved),
    )
    related: list[tuple[Path, str]] = []
    for h in hits:
        cand_tokens = {
            tok.lower()
            for tok in re.findall(r"[A-Za-z0-9_]+", f"{h.get('tags', '')} {h.get('title', '')}")
            if len(tok) >= 2 and tok.lower() not in OR_STOPWORDS
        }
        overlap_score = (
            len(query_tokens & cand_tokens) / max(1, min(len(query_tokens), 4))
            if query_tokens
            else 0.0
        )
        # Combine search score with non-decayed tag/title overlap so old notes and small vaults still link cleanly.
        if max(float(h.get("score") or 0.0), overlap_score) < min_score:
            continue
        hp = Path(str(h["path"])).resolve()
        if not hp.is_file() or hp == target_resolved:
            continue
        try:
            rel_t = hp.relative_to(vault_resolved).as_posix()
        except ValueError:
            continue
        related.append((hp, rel_t))
        if len(related) >= limit:
            break

    rel_targets = [rel_t for _, rel_t in related]
    updated_files: list[str] = []

    if apply and related:
        today_str = datetime.now(timezone.utc).date().isoformat()
        for rp, rel_t in related:
            # Never overwrite `updated:` on wikilink bookkeeping so Ebbinghaus recency stays accurate.
            if _append_wikilink(target_resolved, rel_t, today_str, touch_updated=False):
                if rel_source not in updated_files:
                    updated_files.append(rel_source)
            if _append_wikilink(rp, rel_source, today_str, touch_updated=False):
                if rel_t not in updated_files:
                    updated_files.append(rel_t)
        if updated_files:
            cmd_sync(vault_dir, db_path)

    return {
        "source": rel_source,
        "related": rel_targets,
        "applied": apply,
        "updated_files": updated_files,
    }


def cmd_stats(db_path: Path, top: int = DEFAULT_STATS_TOP) -> dict[str, object]:
    if not db_path.exists():
        return {
            "total": 0,
            "by_type": {},
            "by_status": {},
            "by_scope": {},
            "by_rarity": {},
            "counts": {
                "graduation_candidates": 0,
                "repeat_moves_up": 0,
                "retire_check": 0,
                "ship_candidates": 0,
            },
            "graduation_candidates": [],
            "repeat_moves_up": [],
            "retire_check": [],
            "ship_candidates": [],
        }
    conn, schema_mode = ensure_db(db_path, migrate=False)
    if schema_mode == "v3":
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT path, title, type, usefulness, rarity, status, scope, seen_count, updated, retire_when FROM notes"
            ).fetchall()
        ]
    else:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(notes_fts)").fetchall()}
        has_v2 = "updated" in cols and "retire_when" in cols
        sel_cols = (
            "path, title, type, usefulness, rarity, status, 'global' AS scope, seen_count, updated, retire_when"
            if has_v2
            else "path, title, type, usefulness, rarity, status, 'global' AS scope, seen_count, '' AS updated, '' AS retire_when"
        )
        rows = [dict(r) for r in conn.execute(f"SELECT {sel_cols} FROM notes_fts").fetchall()]
    conn.close()

    by_type: dict[str, int] = {}
    by_status: dict[str, int] = {}
    by_scope: dict[str, int] = {}
    by_rarity: dict[str, int] = {}
    grad: list[dict[str, object]] = []
    repeat_up: list[dict[str, object]] = []
    retire_check: list[dict[str, object]] = []
    ship: list[dict[str, object]] = []

    for r in rows:
        t = str(r["type"])
        by_type[t] = by_type.get(t, 0) + 1
        st = str(r["status"])
        by_status[st] = by_status.get(st, 0) + 1
        sc = _normalize_scope(r.get("scope"))
        by_scope[sc] = by_scope.get(sc, 0) + 1
        rar = str(r["rarity"])
        by_rarity[rar] = by_rarity.get(rar, 0) + 1
        if st == "active":
            if int(r["seen_count"]) >= 2 or r["usefulness"] == "high":
                grad.append(r)
            if int(r["seen_count"]) >= 2:
                repeat_up.append(r)
            if str(r.get("retire_when") or "").strip():
                retire_check.append(r)
            if rar in ("rare", "epic"):
                ship.append(r)

    priority_key = lambda r: (int(r["seen_count"]), str(r.get("updated") or ""), str(r["title"]))
    grad.sort(key=priority_key, reverse=True)
    repeat_up.sort(key=priority_key, reverse=True)
    retire_check.sort(key=priority_key, reverse=True)
    ship.sort(key=priority_key, reverse=True)

    cap = None if top <= 0 else top
    return {
        "total": len(rows),
        "by_type": by_type,
        "by_status": by_status,
        "by_scope": by_scope,
        "by_rarity": by_rarity,
        "counts": {
            "graduation_candidates": len(grad),
            "repeat_moves_up": len(repeat_up),
            "retire_check": len(retire_check),
            "ship_candidates": len(ship),
        },
        "graduation_candidates": grad[:cap],
        "repeat_moves_up": repeat_up[:cap],
        "retire_check": retire_check[:cap],
        "ship_candidates": ship[:cap],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI-Brain Markdown indexer & hybrid FTS5 search")
    parser.add_argument("--vault", type=Path, default=default_vault_dir())
    parser.add_argument("--db", type=Path, default=default_db_path())
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init")

    p_sync = sub.add_parser("sync")
    p_sync.add_argument("--full", action="store_true", help="Force full rebuild and VACUUM")

    p_search = sub.add_parser("search")
    p_search.add_argument("query")
    p_search.add_argument("--type", dest="note_type", default=None)
    p_search.add_argument("--scope", default=None, help="Match this project scope plus global notes")
    p_search.add_argument("--limit", type=int, default=5)
    p_search.add_argument("--include-stale", action="store_true")
    p_search.add_argument("--hybrid", action="store_true")

    p_dedupe = sub.add_parser("dedupe")
    p_dedupe.add_argument("query")
    p_dedupe.add_argument("--scope", default=None)
    p_dedupe.add_argument("--limit", type=int, default=5)

    p_link = sub.add_parser("link")
    p_link.add_argument("note", type=Path)
    p_link.add_argument("--limit", type=int, default=3)
    p_link.add_argument("--min-score", type=float, default=DEFAULT_LINK_MIN_SCORE)
    p_link.add_argument("--apply", action="store_true")

    p_stats = sub.add_parser("stats")
    p_stats.add_argument("--top", type=int, default=DEFAULT_STATS_TOP, help="Max items per candidate list (0 = all)")

    sub.add_parser("qmd-status")

    args = parser.parse_args(argv)
    if args.cmd == "init":
        cmd_init(args.vault)
        print(f"Initialized AI-Brain at {args.vault}")
    elif args.cmd == "sync":
        res = _sync_vault(args.vault, args.db, full=args.full)
        print(
            f"Synced {res['total']} notes from {args.vault} -> {args.db} "
            f"(added={res['added']}, updated={res['updated']}, deleted={res['deleted']}, unchanged={res['unchanged']})"
        )
    elif args.cmd == "search":
        hits = cmd_search(
            args.db,
            args.query,
            note_type=args.note_type,
            limit=args.limit,
            include_stale=args.include_stale,
            hybrid=args.hybrid,
            scope=args.scope,
        )
        print(json.dumps(hits, indent=2, ensure_ascii=False))
    elif args.cmd == "dedupe":
        hits = cmd_dedupe(args.db, args.query, limit=args.limit, scope=args.scope)
        print(json.dumps(hits, indent=2, ensure_ascii=False))
    elif args.cmd == "link":
        res = cmd_link(args.vault, args.db, args.note, limit=args.limit, apply=args.apply, min_score=args.min_score)
        print(json.dumps(res, indent=2, ensure_ascii=False))
    elif args.cmd == "stats":
        print(json.dumps(cmd_stats(args.db, top=args.top), indent=2, ensure_ascii=False))
    elif args.cmd == "qmd-status":
        qmd_bin = shutil.which("qmd")
        if qmd_bin:
            print(json.dumps({"installed": True, "path": qmd_bin, "collection": "ai-brain"}, indent=2))
        else:
            print(
                json.dumps(
                    {
                        "installed": False,
                        "install": "npm install -g @tobilu/qmd",
                        "setup": [
                            f'qmd collection add "{args.vault}" --name ai-brain',
                            'qmd context add qmd://ai-brain "Personal AI-Brain Obsidian vault"',
                            "qmd embed",
                        ],
                    },
                    indent=2,
                )
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
