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
MAX_BYTES = 1_000_000

CONFIG_FILE_RE = re.compile(
    r"^(\.env.*|Dockerfile.*|.*\.(sh|bash|zsh|ini|cfg|conf|toml|properties|ya?ml))$",
    re.IGNORECASE,
)
RISKY_FILE_RE = re.compile(
    r"^(\.env(\.(?!example$|sample$|template$).+)?|id_rsa|id_ed25519|id_ecdsa|credentials(\.json)?|.*\.(pem|p12|pfx|key|keystore|tfstate))$",
    re.IGNORECASE,
)
CONFIG_SECRET_RE = re.compile(
    r"(?:^|[^A-Za-z0-9])([\w.-]*(?:api[_-]?key|apikey|secret|token|passw(?:or)?d)[\w.-]*\s*[:=]\s*)(?!\$|\{\{)(?![^\s]*(?:your|xxx|example|changeme|placeholder|<))[^\s\"'#]{12,}",
    re.IGNORECASE,
)

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("openai_anthropic_key", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("aws_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("stripe_live_key", re.compile(r"\b[rs]k_live_[A-Za-z0-9]{20,}\b")),
    ("npm_token", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b")),
    ("hf_token", re.compile(r"\bhf_[A-Za-z0-9]{20,}\b")),
    ("supabase_token", re.compile(r"\bsbp_[A-Za-z0-9]{20,}\b")),
    ("gitlab_token", re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}\b")),
    ("pypi_token", re.compile(r"\bpypi-[A-Za-z0-9_-]{20,}\b")),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._+/=-]{20,}")),
    ("private_key", re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----")),
    ("credential_url", re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://[^/\s:@]+:[^/\s@]+@[^\s]+")),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    (
        "generic_secret",
        re.compile(
            r"(?:^|[^A-Za-z0-9])[\w.-]*(?:api[_-]?key|apikey|secret|token|passw(?:or)?d|client[_-]?secret)[\"']?\s*[:=]\s*[\"'][^\"'\s]{12,}[\"']",
            re.IGNORECASE,
        ),
    ),
    ("hardcoded_home_path", re.compile(r"(?:[A-Za-z]:\\Users\\|/Users/|/home/)[A-Za-z0-9._-]+")),
]


def redact_text(text: str) -> str:
    """Replace sensitive tokens, credential URLs, and unquoted key/secret assignments."""
    out = text
    for kind, pattern in SECRET_PATTERNS:
        if kind == "hardcoded_home_path":
            continue
        out = pattern.sub(f"[REDACTED:{kind}]", out)
    out = CONFIG_SECRET_RE.sub(r"\1[REDACTED:config_secret]", out)
    return out


def scan_path(target: Path) -> list[dict[str, object]]:
    """Scan a file or directory for secrets, risky files, and hardcoded home paths."""
    findings: list[dict[str, object]] = []
    is_dir = target.is_dir()
    files = [target] if target.is_file() else sorted(target.rglob("*"))

    for path in files:
        if path.is_symlink():
            continue
        rel_parts = path.relative_to(target).parts if is_dir else (path.name,)
        if any(part in TEXT_SKIP_DIRS for part in rel_parts):
            continue
        if path.is_dir():
            continue
        if RISKY_FILE_RE.match(path.name):
            kind = "env_file" if path.name.startswith(".env") else "risky_file"
            findings.append({"kind": kind, "file": str(path), "line": 0})
            if path.name.startswith(".env"):
                continue
        if path.suffix.lower() in BINARY_EXTS:
            continue
        try:
            if path.stat().st_size > MAX_BYTES:
                findings.append({"kind": "large_file_skipped", "file": str(path), "line": 0, "warn": True})
                continue
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "\0" in content:
            continue

        is_config = bool(CONFIG_FILE_RE.match(path.name))
        for lineno, line in enumerate(content.splitlines(), start=1):
            if "brain:allow" in line:
                continue
            matched = False
            for kind, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    findings.append({"kind": kind, "file": str(path), "line": lineno})
                    matched = True
            if not matched and is_config and CONFIG_SECRET_RE.search(line):
                findings.append({"kind": "config_secret", "file": str(path), "line": lineno})
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan a folder or file for leaked secrets and PII.")
    parser.add_argument("target", type=Path, help="File or directory to scan")
    args = parser.parse_args(argv)

    if not args.target.exists():
        print(f"Target not found: {args.target}", file=sys.stderr)
        return 2

    findings = scan_path(args.target)
    failures = [f for f in findings if not f.get("warn")]
    warnings = [f for f in findings if f.get("warn")]

    for item in warnings:
        print(f"WARN [{item['kind']}] {item['file']}")
    for item in failures:
        loc = f":{item['line']}" if item.get("line") else ""
        print(f"FAIL [{item['kind']}] {item['file']}{loc}")

    if not failures:
        print(f"OK: no secrets or PII found in {args.target}")
        return 0

    print(f"Total findings: {len(failures)}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
