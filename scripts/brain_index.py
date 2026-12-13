"""Markdown vault indexer, Ebbinghaus+trigram+QMD hybrid search, HOT_MEMORY, and retroactive linker."""

from __future__ import annotations

import argparse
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
HOT_MEMORY_MAX_CHARS = 2000
FOLDER_CONTEXT = {
    "resources": "Curated websites, repos, tools, papers, and references",
    "playbooks": "Reusable how-tos, fixes, workflows, and dead-ends",
    "lessons": "User corrections, preferences, and verified gotchas",
    "decisions": "Architecture tradeoffs and locked choices",
}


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
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(notes_fts)").fetchall()}
    if cols and ("updated" not in cols or "retire_when" not in cols):
        conn.execute("DROP TABLE IF EXISTS notes_fts")
        conn.execute("DROP TABLE IF EXISTS notes_trigram")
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
            updated UNINDEXED,
            retire_when UNINDEXED,
            body,
            tokenize='porter unicode61'
        )
        """
    )
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS notes_trigram USING fts5(
            path UNINDEXED,
            title,
            tags,
            body,
            tokenize='trigram'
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
        return rel.parts[0].rstrip("s")
    return "note"


def _extract_summary_line(body: str) -> str:
    m = re.search(r"^##\s+Summary\s*\n+(.+?)(?:\n\n|\n##|\Z)", body, re.MULTILINE | re.DOTALL)
    raw = m.group(1) if m else body
    line = re.sub(r"\s+", " ", raw).strip()
    return line[:110] + ("..." if len(line) > 110 else "")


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


def _render_hot_memory(rows: list[dict[str, object]]) -> str:
    """Bounded <= 2,000-char startup snapshot of top active lessons, decisions, and repeat playbooks."""
    header = "# HOT_MEMORY (Bounded <= 2 KB Startup Recall)\n\n"
    active = [r for r in rows if r["status"] == "active"]
    active.sort(
        key=lambda r: (
            int(r["seen_count"]) >= 2,
            r["usefulness"] == "high",
            r["type"] in ("lesson", "decision"),
            int(r["seen_count"]),
            str(r["updated"]),
        ),
        reverse=True,
    )
    out = header
    for r in active:
        line = f"- [[{r['rel_path']}|{r['title']}]] (`{r['type']}`, seen={r['seen_count']}) — {r['summary']}\n"
        if len(out) + len(line) > HOT_MEMORY_MAX_CHARS:
            break
        out += line
    return out


def cmd_sync(vault_dir: Path, db_path: Path) -> int:
    cmd_init(vault_dir)
    conn = ensure_db(db_path)
    conn.execute("DELETE FROM notes_fts")
    conn.execute("DELETE FROM notes_trigram")

    indexed_rows: list[dict[str, object]] = []
    for md_path in sorted(vault_dir.rglob("*.md")):
        if md_path.name in ("INDEX.md", "HOT_MEMORY.md"):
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
        updated = str(meta.get("updated") or meta.get("created") or "")
        retire_when = str(meta.get("retire_when") or "")
        try:
            seen_count = int(meta.get("seen_count") or 1)
        except (TypeError, ValueError):
            seen_count = 1

        rel = md_path.relative_to(vault_dir).as_posix()
        folder = md_path.relative_to(vault_dir).parts[0] if len(md_path.relative_to(vault_dir).parts) > 1 else "other"
        body_clean = body.strip()

        conn.execute(
            """
            INSERT INTO notes_fts(path, title, type, tags, usefulness, rarity, status, seen_count, updated, retire_when, body)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (str(md_path), title, note_type, tags_str, usefulness, rarity, status, seen_count, updated, retire_when, body_clean),
        )
        conn.execute(
            "INSERT INTO notes_trigram(path, title, tags, body) VALUES (?, ?, ?, ?)",
            (str(md_path), title, tags_str, body_clean),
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
                "updated": updated,
                "retire_when": retire_when,
                "summary": _extract_summary_line(body_clean),
            }
        )

    conn.commit()
    conn.close()

    (vault_dir / "INDEX.md").write_text(_render_index(vault_dir, indexed_rows), encoding="utf-8")
    (vault_dir / "HOT_MEMORY.md").write_text(_render_hot_memory(indexed_rows), encoding="utf-8")
    return len(indexed_rows)


def _ebbinghaus_retention(updated_str: str, seen_count: int, today: date | None = None) -> float:
    """Ebbinghaus retention R = exp(-dt / S); stability S grows with seen_count."""
    if not updated_str:
        return 0.75
    try:
        dt_date = datetime.strptime(updated_str[:10], "%Y-%m-%d").date()
    except ValueError:
        return 0.75
    ref = today or datetime.now(timezone.utc).date()
    days_elapsed = max(0, (ref - dt_date).days)
    stability = 30.0 * (1.0 + 0.75 * max(0, seen_count - 1))
    return round(math.exp(-days_elapsed / stability), 4)


def _importance_boost(usefulness: str, seen_count: int) -> float:
    base = {"high": 0.25, "medium": 0.10}.get(usefulness, 0.0)
    repeat = min(0.20, 0.05 * max(0, seen_count - 1))
    return base + repeat


def _folder_context_for(path_str: str) -> str:
    parts = [p.lower() for p in Path(path_str).parts]
    for folder, desc in FOLDER_CONTEXT.items():
        if folder in parts:
            return f"{folder}: {desc}"
    return "vault: General AI-Brain note"


def _qmd_query(query: str, limit: int) -> list[str]:
    """Optional QMD hybrid semantic search; returns ordered file paths or [] on absence/failure."""
    if not shutil.which("qmd"):
        return []
    try:
        res = subprocess.run(
            ["qmd", "query", query, "-c", "ai-brain", "--json", "-n", str(limit * 2)],
            capture_output=True,
            text=True,
            timeout=8,
        )
        if res.returncode != 0 or not res.stdout.strip():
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


def cmd_search(
    db_path: Path,
    query: str,
    note_type: str | None = None,
    limit: int = 5,
    include_stale: bool = False,
    hybrid: bool = False,
) -> list[dict[str, object]]:
    if not db_path.exists():
        return []
    fts_and = sanitize_fts_query(query, mode="and")
    if not fts_and:
        return []
    conn = ensure_db(db_path)

    def _run_fts(fts_q: str) -> list[dict[str, object]]:
        sql = """
            SELECT path, title, type, tags, usefulness, rarity, status, seen_count, updated, retire_when,
                   snippet(notes_fts, 10, '[', ']', '...', 18) AS snippet,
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
        params.append(limit * 3)
        return [dict(r) for r in conn.execute(sql, params).fetchall()]

    fts_rows = _run_fts(fts_and)
    if not fts_rows:
        fts_or = sanitize_fts_query(query, mode="or")
        if fts_or != fts_and:
            fts_rows = _run_fts(fts_or)

    by_path: dict[str, dict[str, object]] = {}
    for r in fts_rows:
        lex_norm = 1.0 / (1.0 + abs(float(r["bm25_rank"])))
        r["lex_norm"] = lex_norm
        by_path[str(r["path"])] = r

    # Trigram companion lookup for substring / code / port tokens (>= 3 chars)
    tri_tokens = [tok for tok in re.findall(r"[A-Za-z0-9_]+", query) if len(tok) >= 3]
    if tri_tokens:
        tri_q = " AND ".join(f'"{t}"' for t in tri_tokens)
        try:
            tri_rows = conn.execute(
                "SELECT path, snippet(notes_trigram, 3, '[', ']', '...', 18) AS snippet FROM notes_trigram WHERE notes_trigram MATCH ? LIMIT ?",
                (tri_q, limit * 2),
            ).fetchall()
        except sqlite3.OperationalError:
            tri_rows = []
        for tr in tri_rows:
            p = str(tr["path"])
            if p in by_path:
                continue
            meta_row = conn.execute(
                "SELECT path, title, type, tags, usefulness, rarity, status, seen_count, updated, retire_when FROM notes_fts WHERE path = ?",
                (p,),
            ).fetchone()
            if not meta_row:
                continue
            d = dict(meta_row)
            if note_type and str(d["type"]) != note_type.lower():
                continue
            if not include_stale and str(d["status"]) == "stale":
                continue
            d["snippet"] = tr["snippet"]
            d["bm25_rank"] = 0.0
            d["lex_norm"] = 0.60
            by_path[p] = d

    ranked: list[dict[str, object]] = []
    for r in by_path.values():
        ret = _ebbinghaus_retention(str(r.get("updated") or ""), int(r.get("seen_count") or 1))
        imp = _importance_boost(str(r.get("usefulness") or ""), int(r.get("seen_count") or 1))
        score = round(0.55 * float(r["lex_norm"]) + 0.20 * ret + imp, 4)
        ranked.append(
            {
                "path": r["path"],
                "title": r["title"],
                "type": r["type"],
                "tags": r["tags"],
                "usefulness": r["usefulness"],
                "rarity": r["rarity"],
                "status": r["status"],
                "seen_count": r["seen_count"],
                "updated": r.get("updated") or "",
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
            for idx, item in enumerate(ranked, start=1):
                p = str(item["path"])
                rrf[p] = rrf.get(p, 0.0) + 0.45 / (60 + idx)
            for idx, qp in enumerate(qmd_paths, start=1):
                matched = next((p for p in rrf if Path(p).name == Path(qp).name or qp in p), None)
                if matched:
                    rrf[matched] += 0.55 / (60 + idx)
                else:
                    meta_row = conn.execute(
                        "SELECT path, title, type, tags, usefulness, rarity, status, seen_count, updated FROM notes_fts WHERE path LIKE ?",
                        (f"%{Path(qp).name}",),
                    ).fetchone()
                    if meta_row and (include_stale or str(meta_row["status"]) != "stale"):
                        d = dict(meta_row)
                        p = str(d["path"])
                        rrf[p] = 0.55 / (60 + idx)
                        ranked.append(
                            {
                                **d,
                                "folder_context": _folder_context_for(p),
                                "retention": _ebbinghaus_retention(str(d.get("updated") or ""), int(d.get("seen_count") or 1)),
                                "score": round(rrf[p], 4),
                                "snippet": "(matched via QMD semantic search)",
                                "rank": 0.0,
                            }
                        )
            for item in ranked:
                item["score"] = round(rrf.get(str(item["path"]), float(item["score"])), 5)
            ranked.sort(key=lambda x: float(x["score"]), reverse=True)

    conn.close()
    return ranked[:limit]


def cmd_dedupe(db_path: Path, query: str, limit: int = 5) -> list[dict[str, object]]:
    return cmd_search(db_path, query, limit=limit, include_stale=True)


def _append_wikilink(note_file: Path, rel_target: str, today_str: str) -> bool:
    text = note_file.read_text(encoding="utf-8", errors="replace")
    link_token = f"[[{rel_target}]]"
    if link_token in text or rel_target in text:
        return False
    if re.search(r"^##\s+Links\s*$", text, re.MULTILINE):
        text = text.rstrip() + f"\n- {link_token}\n"
    else:
        text = text.rstrip() + f"\n\n## Links\n- {link_token}\n"
    text = re.sub(r"^updated:\s*.*$", f"updated: {today_str}", text, count=1, flags=re.MULTILINE)
    note_file.write_text(text, encoding="utf-8")
    return True


def cmd_link(
    vault_dir: Path,
    db_path: Path,
    note_path: Path,
    limit: int = 3,
    apply: bool = False,
) -> dict[str, object]:
    """Find related notes for `note_path` and optionally insert bidirectional [[wikilinks]]."""
    target = note_path if note_path.is_file() else (vault_dir / note_path)
    if not target.is_file():
        raise FileNotFoundError(f"Note not found: {note_path}")
    if not db_path.exists():
        cmd_sync(vault_dir, db_path)

    meta, _ = parse_frontmatter(target.read_text(encoding="utf-8", errors="replace"))
    tags = meta.get("tags", [])
    tag_str = " ".join(tags) if isinstance(tags, list) else str(tags)
    query = f"{meta.get('title', target.stem)} {tag_str}".strip()

    hits = cmd_search(db_path, query, limit=limit + 3)
    target_resolved = target.resolve()
    related: list[Path] = []
    for h in hits:
        hp = Path(str(h["path"])).resolve()
        if hp == target_resolved:
            continue
        related.append(hp)
        if len(related) >= limit:
            break
    if not related and tag_str.strip():
        for h in cmd_search(db_path, tag_str.strip(), limit=limit + 3):
            hp = Path(str(h["path"])).resolve()
            if hp == target_resolved or hp in related:
                continue
            related.append(hp)
            if len(related) >= limit:
                break

    rel_source = target_resolved.relative_to(vault_dir.resolve()).as_posix()
    rel_targets = [rp.relative_to(vault_dir.resolve()).as_posix() for rp in related]
    updated_files: list[str] = []

    if apply and related:
        today_str = datetime.now(timezone.utc).date().isoformat()
        for rp, rel_t in zip(related, rel_targets):
            if _append_wikilink(target_resolved, rel_t, today_str):
                if rel_source not in updated_files:
                    updated_files.append(rel_source)
            if _append_wikilink(rp, rel_source, today_str):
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


def cmd_stats(db_path: Path) -> dict[str, object]:
    if not db_path.exists():
        return {
            "total": 0,
            "by_type": {},
            "by_rarity": {},
            "graduation_candidates": [],
            "repeat_moves_up": [],
            "retire_check": [],
            "ship_candidates": [],
        }
    conn = ensure_db(db_path)
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT path, title, type, usefulness, rarity, status, seen_count, updated, retire_when FROM notes_fts"
        ).fetchall()
    ]
    conn.close()
    by_type: dict[str, int] = {}
    by_rarity: dict[str, int] = {}
    grad: list[dict[str, object]] = []
    repeat_up: list[dict[str, object]] = []
    retire_check: list[dict[str, object]] = []
    ship: list[dict[str, object]] = []
    for r in rows:
        t = str(r["type"])
        by_type[t] = by_type.get(t, 0) + 1
        rar = str(r["rarity"])
        by_rarity[rar] = by_rarity.get(rar, 0) + 1
        if r["status"] == "active":
            if int(r["seen_count"]) >= 2 or r["usefulness"] == "high":
                grad.append(r)
            if int(r["seen_count"]) >= 2:
                repeat_up.append(r)
            if r.get("retire_when"):
                retire_check.append(r)
            if rar in ("rare", "epic"):
                ship.append(r)
    return {
        "total": len(rows),
        "by_type": by_type,
        "by_rarity": by_rarity,
        "graduation_candidates": grad,
        "repeat_moves_up": repeat_up,
        "retire_check": retire_check,
        "ship_candidates": ship,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI-Brain Markdown indexer & hybrid FTS5 search")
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
    p_search.add_argument("--hybrid", action="store_true")

    p_dedupe = sub.add_parser("dedupe")
    p_dedupe.add_argument("query")
    p_dedupe.add_argument("--limit", type=int, default=5)

    p_link = sub.add_parser("link")
    p_link.add_argument("note", type=Path)
    p_link.add_argument("--limit", type=int, default=3)
    p_link.add_argument("--apply", action="store_true")

    sub.add_parser("stats")
    sub.add_parser("qmd-status")

    args = parser.parse_args(argv)
    if args.cmd == "init":
        cmd_init(args.vault)
        print(f"Initialized AI-Brain at {args.vault}")
    elif args.cmd == "sync":
        count = cmd_sync(args.vault, args.db)
        print(f"Synced {count} notes from {args.vault} -> {args.db}")
    elif args.cmd == "search":
        hits = cmd_search(args.db, args.query, args.note_type, args.limit, args.include_stale, args.hybrid)
        print(json.dumps(hits, indent=2, ensure_ascii=False))
    elif args.cmd == "dedupe":
        hits = cmd_dedupe(args.db, args.query, args.limit)
        print(json.dumps(hits, indent=2, ensure_ascii=False))
    elif args.cmd == "link":
        res = cmd_link(args.vault, args.db, args.note, limit=args.limit, apply=args.apply)
        print(json.dumps(res, indent=2, ensure_ascii=False))
    elif args.cmd == "stats":
        print(json.dumps(cmd_stats(args.db), indent=2, ensure_ascii=False))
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
