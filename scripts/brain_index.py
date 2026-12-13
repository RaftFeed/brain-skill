"""Markdown vault indexer and SQLite FTS5 search engine for brain skill."""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

CATEGORIES = ("resources", "playbooks", "lessons", "decisions")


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


def parse_frontmatter(text: str) -> tuple[dict[str, object], str]:
    """Parse simple YAML frontmatter (inline lists, block lists, and inline comments) without external dependencies."""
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
            item = re.sub(r"^-\s+", "", stripped)
            if not item.startswith(("http://", "https://")):
                item = re.sub(r"\s+#.*$", "", item).strip()
            item = item.strip("\"'")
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
        if not val.startswith(("http://", "https://", "\"", "'")):
            val = re.sub(r"\s+#.*$", "", val).strip()
        if val.startswith("[") and val.endswith("]"):
            items = [x.strip().strip("\"'") for x in val[1:-1].split(",") if x.strip()]
            meta[key] = items
        elif val.isdigit():
            meta[key] = int(val)
        else:
            meta[key] = val.strip("\"'")
    return meta, body


def sanitize_fts_query(query: str, mode: str = "and") -> str:
    """Convert raw user query into safe quoted FTS5 AND/OR tokens."""
    tokens = re.findall(r"[A-Za-z0-9_]+", query)
    if not tokens:
        return ""
    joiner = " AND " if mode == "and" else " OR "
    return joiner.join(f'"{tok}"' for tok in tokens)


def ensure_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
            path UNINDEXED,
            title,
            type,
            tags,
            usefulness,
            rarity,
            status,
            seen_count UNINDEXED,
            body,
            tokenize='porter unicode61'
        )
        """
    )
    return conn


def cmd_init(vault_dir: Path) -> None:
    vault_dir.mkdir(parents=True, exist_ok=True)
    for sub in CATEGORIES:
        (vault_dir / sub).mkdir(parents=True, exist_ok=True)
    index_file = vault_dir / "INDEX.md"
    if not index_file.exists():
        index_file.write_text(
            "# AI-Brain Index\n\n_Empty. Run `brain_index.py sync` after adding notes._\n",
            encoding="utf-8",
        )


def _infer_type(note_path: Path, vault_dir: Path, meta: dict[str, object]) -> str:
    if meta.get("type"):
        return str(meta["type"]).lower()
    rel = note_path.relative_to(vault_dir)
    if rel.parts:
        singular = rel.parts[0].rstrip("s")
        return singular
    return "note"


def _render_index(vault_dir: Path, rows: list[dict[str, object]]) -> str:
    lines: list[str] = [
        "# AI-Brain Index",
        "",
        f"Total active/stale notes: **{len(rows)}**",
        "",
    ]
    grad = [
        r for r in rows
        if r["status"] == "active" and (int(r["seen_count"]) >= 2 or r["usefulness"] == "high")
    ]
    if grad:
        lines.append("## Graduation Candidates (`seen_count >= 2` or `usefulness: high`)")
        for r in grad[:15]:
            lines.append(f"- [[{r['rel_path']}|{r['title']}]] (`{r['type']}`, seen={r['seen_count']}, usefulness={r['usefulness']})")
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
            tags = f" [{r['tags']}]" if r["tags"] else ""
            stale = " *(stale)*" if r["status"] == "stale" else ""
            lines.append(f"- [[{r['rel_path']}|{r['title']}]] — `{r['usefulness']}{rarity_tag}`{tags}{stale}")
        if len(items) > 40:
            lines.append(f"- _...and {len(items) - 40} more (use `brain_index.py search`)_")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def cmd_sync(vault_dir: Path, db_path: Path) -> int:
    cmd_init(vault_dir)
    conn = ensure_db(db_path)
    conn.execute("DELETE FROM notes_fts")

    indexed_rows: list[dict[str, object]] = []
    for md_path in sorted(vault_dir.rglob("*.md")):
        if md_path.name == "INDEX.md":
            continue
        text = md_path.read_text(encoding="utf-8", errors="replace")
        meta, body = parse_frontmatter(text)
        title = str(meta.get("title") or md_path.stem.replace("-", " ").title())
        note_type = _infer_type(md_path, vault_dir, meta)
        raw_tags = meta.get("tags", [])
        tags_str = ", ".join(raw_tags) if isinstance(raw_tags, list) else str(raw_tags)
        usefulness = str(meta.get("usefulness") or "unknown").lower()
        rarity = str(meta.get("rarity") or "not-assessed").lower()
        status = str(meta.get("status") or "active").lower()
        try:
            seen_count = int(meta.get("seen_count") or 1)
        except (TypeError, ValueError):
            seen_count = 1

        rel = md_path.relative_to(vault_dir).as_posix()
        folder = md_path.relative_to(vault_dir).parts[0] if len(md_path.relative_to(vault_dir).parts) > 1 else "other"

        conn.execute(
            """
            INSERT INTO notes_fts(path, title, type, tags, usefulness, rarity, status, seen_count, body)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (str(md_path), title, note_type, tags_str, usefulness, rarity, status, seen_count, body.strip()),
        )
        indexed_rows.append(
            {
                "rel_path": rel,
                "folder": folder,
                "title": title,
                "type": note_type,
                "tags": tags_str,
                "usefulness": usefulness,
                "rarity": rarity,
                "status": status,
                "seen_count": seen_count,
            }
        )

    conn.commit()
    conn.close()

    (vault_dir / "INDEX.md").write_text(_render_index(vault_dir, indexed_rows), encoding="utf-8")
    return len(indexed_rows)


def cmd_search(
    db_path: Path,
    query: str,
    note_type: str | None = None,
    limit: int = 5,
    include_stale: bool = False,
) -> list[dict[str, object]]:
    if not db_path.exists():
        return []
    fts_and = sanitize_fts_query(query, mode="and")
    if not fts_and:
        return []
    conn = ensure_db(db_path)

    def _run(fts_q: str) -> list[dict[str, object]]:
        sql = """
            SELECT path, title, type, tags, usefulness, rarity, status, seen_count,
                   snippet(notes_fts, 8, '[', ']', '...', 18) AS snippet,
                   bm25(notes_fts) AS rank
            FROM notes_fts
            WHERE notes_fts MATCH ?
        """
        params: list[object] = [fts_q]
        if note_type:
            sql += " AND type = ?"
            params.append(note_type.lower())
        if not include_stale:
            sql += " AND status != 'stale'"
        sql += " ORDER BY rank LIMIT ?"
        params.append(limit)
        return [dict(r) for r in conn.execute(sql, params).fetchall()]

    rows = _run(fts_and)
    if not rows:
        fts_or = sanitize_fts_query(query, mode="or")
        if fts_or != fts_and:
            rows = _run(fts_or)
    conn.close()
    return rows


def cmd_dedupe(db_path: Path, query: str, limit: int = 5) -> list[dict[str, object]]:
    return cmd_search(db_path, query, limit=limit, include_stale=True)


def cmd_stats(db_path: Path) -> dict[str, object]:
    if not db_path.exists():
        return {"total": 0, "by_type": {}, "by_rarity": {}, "graduation_candidates": [], "ship_candidates": []}
    conn = ensure_db(db_path)
    rows = [dict(r) for r in conn.execute("SELECT path, title, type, usefulness, rarity, status, seen_count FROM notes_fts").fetchall()]
    conn.close()
    by_type: dict[str, int] = {}
    by_rarity: dict[str, int] = {}
    grad: list[dict[str, object]] = []
    ship: list[dict[str, object]] = []
    for r in rows:
        t = str(r["type"])
        by_type[t] = by_type.get(t, 0) + 1
        rar = str(r["rarity"])
        by_rarity[rar] = by_rarity.get(rar, 0) + 1
        if r["status"] == "active" and (int(r["seen_count"]) >= 2 or r["usefulness"] == "high"):
            grad.append(r)
        if r["status"] == "active" and rar in ("rare", "epic"):
            ship.append(r)
    return {
        "total": len(rows),
        "by_type": by_type,
        "by_rarity": by_rarity,
        "graduation_candidates": grad,
        "ship_candidates": ship,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI-Brain Markdown indexer & FTS5 search")
    parser.add_argument("--vault", type=Path, default=default_vault_dir())
    parser.add_argument("--db", type=Path, default=default_db_path())
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init")
    sub.add_parser("sync")

    p_search = sub.add_parser("search")
    p_search.add_argument("query")
    p_search.add_argument("--type", dest="note_type", default=None)
    p_search.add_argument("--limit", type=int, default=5)
    p_search.add_argument("--include-stale", action="store_true")

    p_dedupe = sub.add_parser("dedupe")
    p_dedupe.add_argument("query")
    p_dedupe.add_argument("--limit", type=int, default=5)

    sub.add_parser("stats")

    args = parser.parse_args(argv)
    if args.cmd == "init":
        cmd_init(args.vault)
        print(f"Initialized AI-Brain at {args.vault}")
    elif args.cmd == "sync":
        count = cmd_sync(args.vault, args.db)
        print(f"Synced {count} notes from {args.vault} -> {args.db}")
    elif args.cmd == "search":
        hits = cmd_search(args.db, args.query, args.note_type, args.limit, args.include_stale)
        print(json.dumps(hits, indent=2, ensure_ascii=False))
    elif args.cmd == "dedupe":
        hits = cmd_dedupe(args.db, args.query, args.limit)
        print(json.dumps(hits, indent=2, ensure_ascii=False))
    elif args.cmd == "stats":
        print(json.dumps(cmd_stats(args.db), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
