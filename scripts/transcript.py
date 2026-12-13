"""Past session transcript lister and reader (Claude Code, Codex, Antigravity)."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import secret_scan


def default_session_roots() -> list[Path]:
    home = Path.home()
    return [
        home / ".claude" / "projects",
        home / ".codex" / "sessions",
        home / ".gemini" / "antigravity" / "brain",
    ]


def list_sessions(roots: list[Path] | None = None, limit: int = 15) -> list[dict[str, object]]:
    """Find recent .jsonl session transcripts across supported AI agent directories."""
    search_roots = roots if roots is not None else default_session_roots()
    found: list[tuple[float, Path]] = []
    for root in search_roots:
        if not root.exists():
            continue
        for p in root.rglob("*.jsonl"):
            if p.name == "transcript_full.jsonl" or "transcript_full" in p.parts:
                continue
            try:
                found.append((p.stat().st_mtime, p))
            except OSError:
                continue

    found.sort(key=lambda item: item[0], reverse=True)
    results: list[dict[str, object]] = []
    for mtime, path in found[:limit]:
        results.append(
            {
                "path": str(path),
                "modified": datetime.fromtimestamp(mtime).isoformat(timespec="seconds"),
                "size_bytes": path.stat().st_size,
            }
        )
    return results


def _extract_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if item.get("type") == "text" and isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif isinstance(item.get("content"), str):
                    parts.append(item["content"])
        return "\n".join(parts)
    if isinstance(content, dict) and isinstance(content.get("text"), str):
        return content["text"]
    return ""


def _parse_jsonl_turns(path: Path) -> list[str]:
    turns: list[str] = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        msg = obj.get("message") if isinstance(obj.get("message"), dict) else obj
        role = msg.get("role") or obj.get("type") or "event"
        text = _extract_text(msg.get("content") or obj.get("content") or obj.get("text") or "")
        text = text.strip()
        if text:
            turns.append(f"[{role}] {text}")
    return turns


def read_transcript(path: Path, max_chars: int = 24000) -> str:
    """Read a .jsonl or text/markdown transcript, redact secrets, and middle-truncate if oversized."""
    if path.suffix.lower() == ".jsonl":
        turns = _parse_jsonl_turns(path)
        text = "\n\n".join(turns)
    else:
        text = path.read_text(encoding="utf-8", errors="replace")

    text = secret_scan.redact_text(text)
    if len(text) > max_chars:
        keep = max(200, int(max_chars * 0.45))
        omitted = len(text) - (keep * 2)
        text = (
            text[:keep]
            + f"\n\n[TRUNCATED {omitted} chars from middle; start and end preserved]\n\n"
            + text[-keep:]
        )
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="List and read past AI agent transcripts.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list")
    p_list.add_argument("--limit", type=int, default=15)

    p_read = sub.add_parser("read")
    p_read.add_argument("file", type=Path)
    p_read.add_argument("--max-chars", type=int, default=24000)

    args = parser.parse_args(argv)
    if args.cmd == "list":
        print(json.dumps(list_sessions(limit=args.limit), indent=2))
        return 0
    if args.cmd == "read":
        if not args.file.is_file():
            print(f"Transcript not found: {args.file}", file=sys.stderr)
            return 2
        print(read_transcript(args.file, max_chars=args.max_chars))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
