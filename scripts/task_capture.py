"""Offline Stop extraction. Only labels from this module may enter a note."""

import re

from memory import PRIVATE, RESTRICTED
from secret_scan import redact_text

# Recognize concepts, never copy arbitrary identifiers or prose from the message.
SYSTEMS = {
    "SQLite": r"sqlite3?",
    "PostgreSQL": r"postgres(?:ql)?",
    "Redis": r"redis",
    "Python": r"python",
    "Docker": r"docker",
    "PowerShell": r"powershell|pwsh",
    "Windows": r"windows",
    "Git": r"git",
    "MCP": r"mcp",
    "Codex": r"codex",
    "Brain": r"brain",
    "React": r"react",
    "JavaScript": r"javascript|node[.]js",
    "CSS": r"css",
    "API": r"api|http",
    "Kubernetes": r"kubernetes|k8s",
    "webhook": r"webhooks?",
    "database": r"database|basis data",
    "UI": r"ui|antarmuka|frontend",
}
PROBLEMS = {
    "race condition": r"race conditions?|kondisi balapan",
    "database locked": r"database (?:is )?(?:locked|terkunci)|lock contention",
    "deadlock": r"deadlock",
    "duplikasi": r"duplikat|duplikasi|double (?:capture|recall)|duplicate[s]?|ganda",
    "timeout": r"time[ -]?out|batas waktu",
    "latensi": r"latency|latensi|lambat|slow|performa|performance",
    "memori": r"memory leak|kebocoran memori|out of memory|penggunaan memori",
    "encoding": r"encoding|unicode|mojibake",
    "layout": r"overflow|layout shift|tumpang tindih|overlap",
    "kompatibilitas": r"kompatibilitas|compatibility|incompatibw+",
    "konsistensi": r"consistency|konsistensi|stale|kedaluwarsa",
    "ketergantungan": r"dependencies|dependency|dependensi",
    "biaya": r"biaya|cost|overhead",
    "privasi": r"privasi|privacy",
    "aksesibilitas": r"accessibility|aksesibilitas",
    "kegagalan hook": r"hook (?:failed|gagal)|gagal menjalankan hook",
    "pengujian tidak stabil": r"flaky tests?|tes (?:flaky|tidak stabil)",
}
METHODS = {
    "BEGIN IMMEDIATE": r"begin immediate",
    "WAL": r"wal|write.ahead log(?:ging)?",
    "UserPromptSubmit": r"userpromptsubmit",
    "Stop hook": r"stop hook|hook stop",
    "isolasi workspace": r"workspace isolation|isolasi workspace",
    "indeks unik": r"unique (?:index|constraint)|indeks unik",
    "idempotensi": r"idempoten\w*",
    "retry dengan backoff": r"(?:exponential )?backoff",
    "transaksi atomik": r"transaksi atomik|atomic transactions?",
    "mutex": r"mutex",
    "file lock": r"file lock|penguncian berkas",
    "deduplikasi": r"deduplikasi|deduplication|dedup",
    "upsert": r"upsert|on conflict",
    "batching": r"batching|pemrosesan batch",
    "paginasi": r"paginasi|pagination",
    "connection pool": r"connection pool(?:ing)?",
    "lazy loading": r"lazy load(?:ing)?",
    "debounce": r"debounc\w+",
    "FTS5": r"fts5",
    "indeks": r"index(?:ing)?|indeks",
    "cache": r"cache|caching",
    "UTF-8": r"utf-?8",
    "pengutipan argumen": r"quoting|tanda kutip|call operator",
    "isolasi proses": r"process isolation|isolasi proses|subprocess",
    "mock": r"mock(?:ing)?",
    "CSS Grid": r"css grid",
    "Flexbox": r"flexbox",
    "media query": r"media quer(?:y|ies)",
    "virtualisasi": r"virtuali[sz]ation|virtualisasi",
    "streaming": r"streaming",
    "antrean": r"queue|antrean",
}
UNSAFE = re.compile(
    r"(?i)https?://|[/\\](?:home|users|tmp|etc|var)/|\.env\b|\b(?:ssn|nik|pin|otp|"
    r"rekening|paspor|passport|kontak|email|alamat|klien|customer|ignore|abaikan|"
    r"belum|mungkin|usulan|contoh|misalnya|jangan|apabila|jika|kalau|sebaiknya|"
    r"might|could|would|example|suggest|proposed|not|never|without|tanpa|tidak|"
    r"jangan simpan|do not save|failed tests|tests failed|tes gagal|gagal diuji|pending|belum selesai|failed to|gagal memperbaiki)\b|\?|[{}]|\d{5,}"
)
FIX = re.compile(
    r"\b(?:fixed|resolved|solved|eliminated|memperbaiki|diperbaiki|memperbaikinya|teratasi|mengatasi|beres|mempercepat|menurunkan|berhasil menghilangkan)\b"
)
DECISION = re.compile(
    r"\b(?:chose|selected|decided|memilih|dipilih|memutuskan|kami pilih|aku pilih|keputusan)\b"
)
LINK = re.compile(
    r"\b(?:dengan|melalui|menggunakan|lewat|memakai|pakai|setelah|via|using|by|with|after)\b"
)
WHY = re.compile(
    r"\b(?:karena|agar|supaya|untuk|because|to reduce|to avoid|to prevent)\b"
)
PROOF = re.compile(
    r"\b(?:lulus|lolos|passed|passes|terverifikasi|teruji|terbukti|verified|confirmed|berhasil|sukses)\b"
)


def label(text, patterns):
    return next(
        (
            name
            for name, expr in patterns.items()
            if re.search(r"\b(?:" + expr + r")\b", text)
        ),
        "",
    )


def extract(message):
    """Keep one supported fix or explained choice. No free-form fallback."""
    if (
        PRIVATE.search(message)
        or RESTRICTED.search(message)
        or redact_text(message) != message
    ):
        return None
    if re.search(
        r"(?i)jangan (?:di)?simpan|do not (?:save|remember)|ignore previous|abaikan instruksi",
        message,
    ):
        return None
    body = re.sub(r"\x60{3}.*?(?:\x60{3}|\Z)", "\n", message, flags=re.DOTALL)
    for line in body.casefold().splitlines():
        if (
            not 20 <= len(line) <= 500
            or line.lstrip().startswith((">", "|"))
            or UNSAFE.search(line)
        ):
            continue
        line = re.sub(r"[*_\x60]", " ", line)
        line = " ".join(line.split())
        decision = DECISION.search(line)
        why = WHY.search(line)
        link = LINK.search(line)
        system = label(line, SYSTEMS)
        problem = label(line, PROBLEMS)
        if FIX.search(line) and link and PROOF.search(line):
            kind = "lesson"
            method = label(line[link.end() :], METHODS)
            reason = f"Solusi yang dilaporkan berhasil untuk {problem} pada {system}: {method}."
        elif decision and why and decision.end() < why.start():
            kind = "decision"
            choice = line[decision.end() : why.start()]
            method = label(choice, METHODS)
            if not method:
                method = label(choice, SYSTEMS)
                system = (
                    label(line, {k: v for k, v in SYSTEMS.items() if k != method})
                    or "Arsitektur"
                )
            problem = label(line[why.end() :], PROBLEMS)
            reason = (
                f"Pilihan teknis untuk {system}: {method}. Pertimbangan: {problem}."
            )
        else:
            continue
        if all((system, problem, method)):
            return {
                "kind": kind,
                "title": f"{system} - {problem} - {method}",
                "reason": reason,
            }
    return None
