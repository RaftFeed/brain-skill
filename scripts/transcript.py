"""Past session transcript lister, digester, full-text scanner, and reader (Claude Code, Codex, Antigravity)."""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import secret_scan

URL_RE = re.compile(r"https?://[^\s\"'<>)\]\\`]+")
NOISY_HOSTS = (
    "localhost",
    "127.0.0.1",
    "0.0.0.0",
    "169.254.169.254",
    "w3.org",
    "googleapis.com",
    "gstatic.com",
    "googleusercontent.com",
    "fonts.googleapis.com",
    "fonts.gstatic.com",
    "cdn.jsdelivr.net",
    "unpkg.com",
    "registry.npmjs.org",
    "example.com",
    "api.github.com",
    "raw.githubusercontent.com",
    "pbs.twimg.com",
    "img.shields.io",
    "purl.org",
    "purl.oclc.org",
    "json-schema.org",
    "schema.org",
)
NOISY_SUBSTRINGS = (
    "schemas.",
    "githubusercontent.com/assets",
    "pypi.org/simple",
    "placeholder",
)
CORRECTION_RE = re.compile(
    r"^(?:"
    r"no(?!\s+(?:problem|worries))\b|nope\b|nah\b|stop\b|don'?t(?!\s+forget)\b|"
    r"wrong\b|actually\s+wrong\b|wait(?!\s+a\s+(?:sec|moment|minute))\b|"
    r"(?:eh\s+)?bukan\b|jangan\b|salah\b|ga[k]?\s+gitu\b|malah\b|seharusnya\b|bukannya\b|"
    r"kenapa\b(?=.*\b(?:salah|gagal|gak|tidak|hilang|kelewat|error|kok)\b)"
    r")",
    re.IGNORECASE,
)
ERROR_LINE_RE = re.compile(
    r"(?:"
    r"(?i:exit(?:ed with)? code) [1-9]\d*|"
    r"Traceback \(most recent|"
    r"(?:Type|Value|Key|Attribute|Runtime|FileNotFound|Import|ModuleNotFound|Permission|Syntax|Operational|Reference|Assertion|Timeout|Connection|OS|Name|Index|UnicodeDecode|JSONDecode)Error:|"
    r"\bFAILED\b|"
    r"(?<![A-Za-z])Error:"
    r")"
)


def default_session_roots() -> list[Path]:
    home = Path.home()
    return [
        home / ".claude" / "projects",
        home / ".codex" / "sessions",
        home / ".gemini" / "antigravity" / "brain",
    ]


def default_state_path() -> Path:
    return Path.home() / ".agents" / "cache" / "brain-scan-state.json"


def _load_scan_state(state_path: Path | None) -> dict[str, float]:
    sp = state_path or default_state_path()
    if not sp.is_file():
        return {}
    try:
        data = json.loads(sp.read_text(encoding="utf-8"))
        return {str(k): float(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def _save_scan_state(state: dict[str, float], state_path: Path | None = None) -> Path:
    sp = state_path or default_state_path()
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    return sp


def list_sessions(
    roots: list[Path] | None = None,
    limit: int = 15,
    days: int | None = None,
    since_last: bool = False,
    state_path: Path | None = None,
) -> list[dict[str, object]]:
    """Find recent .jsonl session transcripts across supported AI agent directories."""
    search_roots = roots if roots is not None else default_session_roots()
    cutoff = (time.time() - days * 86400) if days is not None else None
    seen_state = _load_scan_state(state_path) if since_last else {}
    found: list[tuple[float, Path, int]] = []
    for root in search_roots:
        if not root.exists():
            continue
        for p in root.rglob("*.jsonl"):
            if (
                "chunks" in p.parts
                or "swarm" in p.parts
                or p.name in ("transcript_full.jsonl", "board.jsonl")
                or "transcript_full" in p.parts
            ):
                continue
            try:
                st = p.stat()
                mtime = st.st_mtime
                if cutoff is not None and mtime < cutoff:
                    continue
                if since_last and mtime <= seen_state.get(str(p), 0.0):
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
                "mtime": mtime,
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


def _is_noisy_url(url: str) -> bool:
    low = url.lower()
    if any(sub in low for sub in NOISY_SUBSTRINGS):
        return True
    try:
        host = (urlparse(low).hostname or "").strip(".")
    except ValueError:
        return True
    if not host or "." not in host:
        return True
    return any(host == h or host.endswith("." + h) for h in NOISY_HOSTS)


def extract_urls(
    roots: list[Path] | None = None,
    days: int = 30,
    limit: int = 300,
    filter_kw: str | None = None,
    since_last: bool = False,
    state_path: Path | None = None,
) -> list[dict[str, object]]:
    """Extract unique non-noise URLs across 100% of raw transcript lines (including tool outputs)."""
    sessions = list_sessions(
        roots=roots, limit=limit, days=days, since_last=since_last, state_path=state_path
    )
    kw = filter_kw.lower() if filter_kw else None
    agg: dict[str, dict[str, object]] = {}

    for item in sessions:
        path = Path(str(item["path"]))
        seen_in_session: set[str] = set()
        session_hits: list[tuple[str, str]] = []
        kw_matched = kw is None
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if not kw_matched and kw in line.lower():
                        kw_matched = True
                    if "http" not in line:
                        continue
                    for m in URL_RE.finditer(line):
                        url = m.group(0).rstrip(".,;:!?")
                        embed_idx = url.find("http", 8)
                        if embed_idx != -1:
                            url = url[:embed_idx].rstrip(".,;:!?")
                        if "${" in url or _is_noisy_url(url):
                            continue
                        if url in seen_in_session:
                            continue
                        seen_in_session.add(url)
                        start = max(0, m.start() - 60)
                        end = min(len(line), m.end() + 80)
                        ctx = secret_scan.redact_text(line[start:end]).replace("\n", " ").strip()[:180]
                        session_hits.append((url, ctx))
        except OSError:
            continue

        if not kw_matched:
            continue
        for url, ctx in session_hits:
            entry = agg.get(url)
            if entry is None:
                agg[url] = {
                    "url": url,
                    "count": 1,
                    "context": ctx,
                    "latest": item["modified"],
                    "sample_session": str(path),
                }
            else:
                entry["count"] = int(entry["count"]) + 1
                if str(item["modified"]) > str(entry["latest"]):
                    entry["latest"] = item["modified"]
                    entry["sample_session"] = str(path)

    results = list(agg.values())
    results.sort(key=lambda r: (int(r["count"]), str(r["latest"])), reverse=True)
    return results


def summarize_urls(urls: list[dict[str, object]], top: int = 30) -> dict[str, object]:
    """Aggregate extracted URLs into top external GitHub repos and non-GitHub domains."""
    gh_repos: dict[str, int] = {}
    domains: dict[str, dict[str, object]] = {}

    for item in urls:
        u = str(item["url"])
        cnt = int(item["count"])
        parsed = urlparse(u)
        host = (parsed.hostname or "").lower()
        if not host:
            continue
        if host == "github.com":
            parts = [p for p in parsed.path.split("/") if p]
            if len(parts) >= 2 and parts[0].lower() not in ("settings", "orgs", "features", "topics", "login", "notifications"):
                repo_url = f"https://github.com/{parts[0]}/{parts[1].removesuffix('.git')}"
                gh_repos[repo_url] = gh_repos.get(repo_url, 0) + cnt
        else:
            entry = domains.get(host)
            if entry is None:
                domains[host] = {"domain": host, "count": cnt, "sample_url": u}
            else:
                entry["count"] = int(entry["count"]) + cnt

    top_repos = [
        {"repo": k, "count": v}
        for k, v in sorted(gh_repos.items(), key=lambda kv: kv[1], reverse=True)[:top]
    ]
    top_domains = sorted(domains.values(), key=lambda d: int(d["count"]), reverse=True)[:top]
    return {
        "total_unique_urls": len(urls),
        "top_github_repos": top_repos,
        "top_domains": top_domains,
    }


def grep_sessions(
    query: str,
    roots: list[Path] | None = None,
    days: int = 30,
    limit: int = 300,
    max_hits: int = 100,
) -> list[dict[str, object]]:
    """Search 100% of parsed turns (and raw lines fallback) without truncation."""
    sessions = list_sessions(roots=roots, limit=limit, days=days)
    q_low = query.lower()
    hits: list[dict[str, object]] = []
    for item in sessions:
        path = Path(str(item["path"]))
        matched_in_file = False
        raw_fallback: dict[str, object] | None = None
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for raw in fh:
                    line = raw.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        obj = None
                    if isinstance(obj, dict):
                        for turn in _turns_from_obj(obj):
                            idx = turn.lower().find(q_low)
                            if idx == -1:
                                continue
                            matched_in_file = True
                            start = max(0, idx - 80)
                            end = min(len(turn), idx + len(query) + 120)
                            snippet = secret_scan.redact_text(turn[start:end]).replace("\n", " ").strip()
                            hits.append({"path": str(path), "modified": item["modified"], "snippet": snippet})
                            if len(hits) >= max_hits:
                                return hits
                    if not matched_in_file and raw_fallback is None:
                        idx = line.lower().find(q_low)
                        if idx != -1:
                            start = max(0, idx - 80)
                            end = min(len(line), idx + len(query) + 120)
                            snippet = secret_scan.redact_text(line[start:end]).replace("\n", " ").strip()
                            raw_fallback = {"path": str(path), "modified": item["modified"], "snippet": snippet}
        except OSError:
            continue
        if not matched_in_file and raw_fallback is not None:
            hits.append(raw_fallback)
        if len(hits) >= max_hits:
            return hits
    return hits


def _strip_user_wrapper(text: str) -> str:
    m = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", text, re.DOTALL)
    out = m.group(1) if m else text
    out = re.sub(r"<(?:ide_opened_file|system-reminder)>.*?</(?:ide_opened_file|system-reminder)>", "", out, flags=re.DOTALL)
    return out.strip()


def _extract_tool_output_from_obj(obj: dict[str, object]) -> str:
    otype = obj.get("type")
    if otype in ("GENERIC", "ERROR_MESSAGE"):
        return _extract_text(obj.get("content") or obj.get("text") or "")
    if otype == "response_item" and isinstance(obj.get("payload"), dict):
        payload = obj["payload"]
        if payload.get("type") in ("function_call_output", "custom_tool_call_output"):
            return str(payload.get("output") or "")
        return ""
    if otype == "user":
        msg = obj.get("message") if isinstance(obj.get("message"), dict) else obj
        content = msg.get("content")
        if isinstance(content, list):
            parts = [
                _extract_text(p.get("content") or "")
                for p in content
                if isinstance(p, dict) and p.get("type") == "tool_result"
            ]
            return "\n".join(parts)
    return ""


def _extract_tool_output_text(raw_line: str) -> str:
    raw_line = raw_line.strip()
    if not raw_line:
        return ""
    try:
        obj = json.loads(raw_line)
    except json.JSONDecodeError:
        return raw_line
    if not isinstance(obj, dict):
        return ""
    return _extract_tool_output_from_obj(obj)


def detect_friction(
    roots: list[Path] | None = None,
    days: int = 30,
    limit: int = 300,
    max_hits: int = 60,
    since_last: bool = False,
    state_path: Path | None = None,
) -> dict[str, object]:
    """Deterministically detect user corrections, tool error clusters, and repeated prompts (single-pass, 0-token)."""
    sessions = list_sessions(
        roots=roots, limit=limit, days=days, since_last=since_last, state_path=state_path
    )
    user_corrections: list[dict[str, object]] = []
    tool_error_clusters: list[dict[str, object]] = []
    repeated_prompts: list[dict[str, object]] = []

    for item in sessions:
        path = Path(str(item["path"]))
        prompt_counts: dict[str, tuple[int, str]] = {}
        total_errors = 0
        sample_errors: list[str] = []
        seen_err: set[str] = set()
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for raw_line in fh:
                    stripped = raw_line.strip()
                    if not stripped:
                        continue
                    try:
                        obj = json.loads(stripped)
                    except json.JSONDecodeError:
                        obj = None
                        tool_text = stripped
                    else:
                        if not isinstance(obj, dict):
                            continue
                        for t in _turns_from_obj(obj):
                            if not t.startswith("[user] "):
                                continue
                            body = _strip_user_wrapper(t[7:])
                            if not body or body.startswith(("<environment_context>", "<permissions", "# AGENTS.md", "<skill>", "Message Type:", "<codex_internal_context")):
                                continue
                            if len(user_corrections) < max_hits and CORRECTION_RE.match(body):
                                user_corrections.append(
                                    {
                                        "path": str(path),
                                        "modified": item["modified"],
                                        "snippet": secret_scan.redact_text(body).replace("\n", " ")[:200],
                                    }
                                )
                            norm = re.sub(r"\s+", " ", body).strip()
                            if len(norm) >= 20:
                                key_norm = norm.lower()
                                prev_cnt, orig = prompt_counts.get(key_norm, (0, norm))
                                prompt_counts[key_norm] = (prev_cnt + 1, orig)
                        tool_text = _extract_tool_output_from_obj(obj)

                    if not tool_text:
                        continue
                    for sub_line in tool_text.splitlines():
                        if "except " in sub_line:
                            continue
                        for m in ERROR_LINE_RE.finditer(sub_line):
                            total_errors += 1
                            snippet = secret_scan.redact_text(
                                sub_line[m.start():min(len(sub_line), m.end() + 60)].strip()
                            )[:160]
                            if snippet and snippet not in seen_err and len(sample_errors) < 3:
                                seen_err.add(snippet)
                                sample_errors.append(snippet)
        except OSError:
            continue

        for _, (cnt, orig) in prompt_counts.items():
            if cnt >= 2 and len(repeated_prompts) < max_hits:
                repeated_prompts.append(
                    {
                        "path": str(path),
                        "modified": item["modified"],
                        "count": cnt,
                        "prompt": secret_scan.redact_text(orig)[:200],
                    }
                )

        if total_errors >= 2:
            tool_error_clusters.append(
                {
                    "path": str(path),
                    "modified": item["modified"],
                    "error_count": total_errors,
                    "sample_error": sample_errors[0] if sample_errors else "",
                    "sample_errors": sample_errors,
                }
            )

    tool_error_clusters.sort(key=lambda r: int(r["error_count"]), reverse=True)
    return {
        "user_corrections": user_corrections[:max_hits],
        "tool_error_clusters": tool_error_clusters[:max_hits],
        "repeated_prompts": repeated_prompts[:max_hits],
    }


def _detect_agent(path: Path) -> str:
    parts_lower = [p.lower() for p in path.parts]
    if ".codex" in parts_lower:
        return "codex"
    if "antigravity" in parts_lower:
        return "antigravity"
    return "claude"


def digest_sessions(
    roots: list[Path] | None = None,
    days: int = 30,
    limit: int = 300,
    since_last: bool = False,
    state_path: Path | None = None,
) -> list[dict[str, object]]:
    """Summarize recent sessions with user turns (skipping subagent-only sessions)."""
    sessions = list_sessions(
        roots=roots, limit=limit, days=days, since_last=since_last, state_path=state_path
    )
    digests: list[dict[str, object]] = []
    for item in sessions:
        path = Path(str(item["path"]))
        turns = _parse_jsonl_turns(path)
        user_msgs = [t[7:].strip() for t in turns if t.startswith("[user] ")]
        if not user_msgs:
            continue
        real_users = [
            u for u in user_msgs
            if not u.startswith(("<environment_context>", "<permissions", "# AGENTS.md"))
        ]
        first_user = (real_users[0] if real_users else user_msgs[0])[:240]
        asst_msgs = [t[12:].strip() for t in turns if t.startswith("[assistant] ")]
        last_asst = asst_msgs[-1][:240] if asst_msgs else ""
        digests.append(
            {
                "path": str(path),
                "agent": _detect_agent(path),
                "modified": item["modified"],
                "user_turns": len(user_msgs),
                "first_user": secret_scan.redact_text(first_user).replace("\n", " "),
                "last_assistant": secret_scan.redact_text(last_asst).replace("\n", " "),
            }
        )
    return digests


def mark_scanned(
    roots: list[Path] | None = None,
    days: int = 30,
    limit: int = 300,
    state_path: Path | None = None,
) -> Path:
    state = _load_scan_state(state_path)
    for item in list_sessions(roots=roots, limit=limit, days=days):
        state[str(item["path"])] = float(item["mtime"])
    return _save_scan_state(state, state_path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="List, digest, grep, extract URLs, detect friction, and read AI agent transcripts.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list")
    p_list.add_argument("--limit", type=int, default=15)
    p_list.add_argument("--days", type=int, default=None)
    p_list.add_argument("--since-last", action="store_true")

    p_digest = sub.add_parser("digest")
    p_digest.add_argument("--days", type=int, default=30)
    p_digest.add_argument("--limit", type=int, default=300)
    p_digest.add_argument("--since-last", action="store_true")

    p_read = sub.add_parser("read")
    p_read.add_argument("file", type=Path)
    p_read.add_argument("--max-chars", type=int, default=80000)
    p_read.add_argument("--chunk", type=int, default=None)
    p_read.add_argument("--chunk-size", type=int, default=24000)

    p_urls = sub.add_parser("urls")
    p_urls.add_argument("--days", type=int, default=30)
    p_urls.add_argument("--limit", type=int, default=300)
    p_urls.add_argument("--filter", dest="filter_kw", default=None)
    p_urls.add_argument("--since-last", action="store_true")
    p_urls.add_argument("--summary", action="store_true")
    p_urls.add_argument("--top", type=int, default=30)

    p_grep = sub.add_parser("grep")
    p_grep.add_argument("query")
    p_grep.add_argument("--days", type=int, default=30)
    p_grep.add_argument("--limit", type=int, default=300)
    p_grep.add_argument("--max-hits", type=int, default=100)

    p_mark = sub.add_parser("mark-scanned")
    p_mark.add_argument("--days", type=int, default=30)
    p_mark.add_argument("--limit", type=int, default=300)

    p_fric = sub.add_parser("friction")
    p_fric.add_argument("--days", type=int, default=30)
    p_fric.add_argument("--limit", type=int, default=300)
    p_fric.add_argument("--max-hits", type=int, default=60)
    p_fric.add_argument("--since-last", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "list":
        print(json.dumps(list_sessions(limit=args.limit, days=args.days, since_last=args.since_last), indent=2))
        return 0
    if args.cmd == "digest":
        print(json.dumps(digest_sessions(days=args.days, limit=args.limit, since_last=args.since_last), indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "read":
        if not args.file.is_file():
            print(f"Transcript not found: {args.file}", file=sys.stderr)
            return 2
        print(read_transcript(args.file, max_chars=args.max_chars, chunk=args.chunk, chunk_size=args.chunk_size))
        return 0
    if args.cmd == "urls":
        extracted = extract_urls(days=args.days, limit=args.limit, filter_kw=args.filter_kw, since_last=args.since_last)
        out = summarize_urls(extracted, top=args.top) if args.summary else extracted
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "grep":
        print(json.dumps(grep_sessions(args.query, days=args.days, limit=args.limit, max_hits=args.max_hits), indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "mark-scanned":
        sp = mark_scanned(days=args.days, limit=args.limit)
        print(f"Updated scan state: {sp}")
        return 0
    if args.cmd == "friction":
        print(json.dumps(detect_friction(days=args.days, limit=args.limit, max_hits=args.max_hits, since_last=args.since_last), indent=2, ensure_ascii=False))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
