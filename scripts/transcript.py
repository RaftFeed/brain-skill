"""List and read past session transcripts (Claude Code, Codex, Antigravity)."""

from __future__ import annotations

import argparse
import json
import sys
import time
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


def list_sessions(
    roots: list[Path] | None = None,
    limit: int = 15,
    days: int | None = None,
) -> list[dict[str, object]]:
    """Find recent .jsonl session transcripts across supported AI agent directories."""
    search_roots = roots if roots is not None else default_session_roots()
    cutoff = (time.time() - days * 86400) if days is not None else None
    found: list[tuple[float, Path, int]] = []
    for root in search_roots:
        if not root.exists():
            continue
        for p in root.rglob("*.jsonl"):
            if (
                "chunks" in p.parts
                or "swarm" in p.parts
                or "subagents" in p.parts
                or p.name in ("transcript_full.jsonl", "board.jsonl")
                or "transcript_full" in p.parts
            ):
                continue
            try:
                st = p.stat()
                mtime = st.st_mtime
                if cutoff is not None and mtime < cutoff:
                    continue
                found.append((mtime, p, st.st_size))
            except OSError:
                continue

    found.sort(key=lambda item: item[0], reverse=True)
    results: list[dict[str, object]] = []
    for mtime, path, size_bytes in found[:limit]:
        results.append(
            {
                "path": str(path),
                "modified": datetime.fromtimestamp(mtime).isoformat(timespec="seconds"),
                "size_bytes": size_bytes,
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
                if item.get("type") in ("text", "input_text", "output_text") and isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif isinstance(item.get("content"), str):
                    parts.append(item["content"])
        return "\n".join(parts)
    if isinstance(content, dict) and isinstance(content.get("text"), str):
        return content["text"]
    return ""


def _turns_from_obj(obj: dict[str, object]) -> list[str]:
    turns: list[str] = []
    obj_type = obj.get("type")
    # Codex CLI rollout format
    if obj_type == "response_item" and isinstance(obj.get("payload"), dict):
        payload = obj["payload"]
        ptype = payload.get("type")
        if ptype == "message" and payload.get("role") in ("user", "assistant"):
            role = str(payload["role"])
            text = _extract_text(payload.get("content") or "")
        elif ptype == "agent_message":
            role = "user"
            text = _extract_text(payload.get("content") or "")
        elif ptype in ("function_call", "custom_tool_call") and payload.get("name"):
            return [f"[tool] {payload['name']}"]
        else:
            return []
    # Antigravity transcript format
    elif obj_type in ("USER_INPUT", "PLANNER_RESPONSE"):
        role = "user" if obj_type == "USER_INPUT" else "assistant"
        text = _extract_text(obj.get("content") or obj.get("text") or "")
    elif obj_type in ("SYSTEM_MESSAGE", "GENERIC", "ERROR_MESSAGE", "session_meta", "event_msg", "turn_context"):
        return []
    # Claude Code / generic format
    else:
        if obj.get("isMeta"):
            return []
        msg = obj.get("message") if isinstance(obj.get("message"), dict) else obj
        if obj.get("isCompactSummary"):
            role = "summary"
            text = _extract_text(msg.get("content") or obj.get("content") or "")
        else:
            role = str(msg.get("role") or obj_type or "event")
            if role in ("developer", "system"):
                return []
            content = msg.get("content") or obj.get("content") or obj.get("text") or ""
            if isinstance(content, list):
                text_parts: list[str] = []
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "tool_use" and part.get("name"):
                        if text_parts:
                            turns.append(f"[{role}] " + "\n".join(text_parts).strip())
                            text_parts.clear()
                        turns.append(f"[tool] {part['name']}")
                    else:
                        t = _extract_text(part)
                        if t:
                            text_parts.append(t)
                text = "\n".join(text_parts)
            else:
                text = _extract_text(content)

    text = text.strip()
    if text:
        turns.append(f"[{role}] {text}")
    return turns


def _parse_jsonl_turns(path: Path) -> list[str]:
    turns: list[str] = []
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                turns.extend(_turns_from_obj(obj))
    return turns


def _collapse_tools(turns: list[str]) -> list[str]:
    out: list[str] = []
    tool_buf: list[str] = []
    for t in turns:
        if t.startswith("[tool] "):
            tool_buf.append(t[7:].strip())
        else:
            if tool_buf:
                out.append("· tools: " + ", ".join(tool_buf))
                tool_buf.clear()
            out.append(t)
    if tool_buf:
        out.append("· tools: " + ", ".join(tool_buf))
    return out


def read_transcript(
    path: Path,
    max_chars: int = 80000,
    chunk: int | None = None,
    chunk_size: int = 24000,
) -> str:
    """Read a .jsonl or text/markdown transcript, redact secrets, and slice or middle-truncate."""
    if path.suffix.lower() == ".jsonl":
        turns = _collapse_tools(_parse_jsonl_turns(path))
        text = "\n\n".join(turns)
    else:
        text = path.read_text(encoding="utf-8", errors="replace")

    text = secret_scan.redact_text(text)
    if chunk is not None:
        size = max(500, chunk_size)
        total_len = len(text)
        total_chunks = max(1, (total_len + size - 1) // size)
        idx = max(1, min(chunk, total_chunks))
        start = (idx - 1) * size
        end = min(total_len, start + size)
        header = f"[CHUNK {idx}/{total_chunks} | chars {start}-{end} of {total_len}]\n\n"
        return header + text[start:end]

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
    parser = argparse.ArgumentParser(description="List and read past AI agent sessions.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list")
    p_list.add_argument("--limit", type=int, default=15)
    p_list.add_argument("--days", type=int, default=None)

    p_read = sub.add_parser("read")
    p_read.add_argument("file", type=Path)
    p_read.add_argument("--max-chars", type=int, default=80000)
    p_read.add_argument("--chunk", type=int, default=None)
    p_read.add_argument("--chunk-size", type=int, default=24000)

    args = parser.parse_args(argv)
    # Windows pipes default to a legacy code page that cannot print arrows or emoji.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.cmd == "list":
        print(json.dumps(list_sessions(limit=args.limit, days=args.days), indent=2))
        return 0
    if not args.file.is_file():
        print(f"Transcript not found: {args.file}", file=sys.stderr)
        return 2
    print(read_transcript(args.file, max_chars=args.max_chars, chunk=args.chunk, chunk_size=args.chunk_size))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
