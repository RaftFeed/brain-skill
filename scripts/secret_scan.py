"""Secret and PII scanner + text redactor for brain skill."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

TEXT_SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv"}
BINARY_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf",
    ".db", ".sqlite", ".sqlite3", ".zip", ".tar", ".gz", ".exe", ".dll",
}

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("openai_anthropic_key", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("aws_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("private_key", re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----")),
    ("credential_url", re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://[^/\s:@]+:[^/\s@]+@[^\s]+")),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("hardcoded_home_path", re.compile(r"(?:[A-Za-z]:\\Users\\|/Users/|/home/)[A-Za-z0-9._-]+")),
]


def redact_text(text: str) -> str:
    """Replace sensitive tokens and credential URLs with [REDACTED:<kind>]."""
    out = text
    for kind, pattern in SECRET_PATTERNS:
        if kind == "hardcoded_home_path":
            continue
        out = pattern.sub(f"[REDACTED:{kind}]", out)
    return out


def scan_path(target: Path) -> list[dict[str, object]]:
    """Scan a file or directory for secrets, .env files, and hardcoded home paths."""
    findings: list[dict[str, object]] = []
    files = [target] if target.is_file() else sorted(target.rglob("*"))

    for path in files:
        if any(part in TEXT_SKIP_DIRS for part in path.parts):
            continue
        if path.is_dir():
            continue
        if path.name == ".env" or path.name.startswith(".env."):
            findings.append({"kind": "env_file", "file": str(path), "line": 0, "snippet": path.name})
            continue
        if path.suffix.lower() in BINARY_EXTS:
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        for lineno, line in enumerate(content.splitlines(), start=1):
            if "brain:allow" in line:
                continue
            for kind, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    findings.append(
                        {
                            "kind": kind,
                            "file": str(path),
                            "line": lineno,
                            "snippet": line.strip()[:120],
                        }
                    )
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan a folder or file for leaked secrets and PII.")
    parser.add_argument("target", type=Path, help="File or directory to scan")
    args = parser.parse_args(argv)

    if not args.target.exists():
        print(f"Target not found: {args.target}", file=sys.stderr)
        return 2

    findings = scan_path(args.target)
    if not findings:
        print(f"OK: no secrets or PII found in {args.target}")
        return 0

    for item in findings:
        print(f"FAIL [{item['kind']}] {item['file']}:{item['line']} -> {item['snippet']}")
    print(f"Total findings: {len(findings)}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
