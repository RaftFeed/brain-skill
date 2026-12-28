"""Index the AI-Brain Markdown vault into SQLite FTS5 for saved-library and visual-ref."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from pathlib import Path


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


def _sync_vault(vault_dir: Path, db_path: Path, full: bool = False) -> dict[str, int]:
    if not vault_dir.is_dir():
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
        if "Brain Local" in md_path.parts or md_path.name in ("LOOT.md", "INDEX.md", "HOT_MEMORY.md", "Discovery Inbox.md"):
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

    total = conn.execute("SELECT count(*) FROM notes").fetchone()[0]
    conn.close()

    return {
        "total": total,
        "added": added,
        "updated": updated_cnt,
        "deleted": deleted,
        "unchanged": unchanged,
    }


def cmd_sync(vault_dir: Path, db_path: Path, full: bool = False, *, summaries: bool = True) -> int:
    # summaries is ignored; saved-library still passes it.
    return _sync_vault(vault_dir, db_path, full=full)["total"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Index the AI-Brain vault for saved-library and visual-ref")
    parser.add_argument("--vault", type=Path, default=default_vault_dir())
    parser.add_argument("--db", type=Path, default=default_db_path())
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_sync = sub.add_parser("sync")
    p_sync.add_argument("--full", action="store_true", help="Force full rebuild and VACUUM")

    args = parser.parse_args(argv)
    res = _sync_vault(args.vault, args.db, full=args.full)
    print(
        f"Synced {res['total']} notes from {args.vault} -> {args.db} "
        f"(added={res['added']}, updated={res['updated']}, deleted={res['deleted']}, unchanged={res['unchanged']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
