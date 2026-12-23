"""Replay a local Brain snapshot through deterministic Promptfoo assertions."""

import json
import math
import os
import shutil
import sqlite3
import statistics
import subprocess
import tempfile
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import brain_index
import helium
from memory import Memory, atomic, writer
from sources import digest, workspace

REPO = Path(__file__).resolve().parents[1]
ROOT = Path.home() / ".agents/cache/brain-local"
GROUPS = ("Nama sumber", "Bahasa Indonesia", "Bahasa Inggris")
EXTRA_GROUPS = ("Parafrasa Indonesia", "Parafrasa Inggris", "Campuran")
BLIND_GROUPS = ("Uji terpisah Indonesia", "Uji terpisah Inggris")
NEGATIVE = (
    "budidaya anggrek dendrobium",
    "tuning biola barok",
    "resep rendang padang",
    "sourdough fermentation temperature",
    "orbital mechanics spacecraft",
    "origami paper crane",
)
PREFS = [
    ("selalu pakai bahasa indonesia", "language", "id"),
    ("i prefer use english", "language", "en"),
    ("aku lebih suka jawaban singkat", "verbosity", "short"),
    ("selalu jawab lebih detail", "verbosity", "detail"),
    ("selalu pakai brave", "browser", "brave"),
    ("selalu jalankan tests", "coding", "test"),
    ("aku lebih suka respons pendek dan langsung ke inti", "verbosity", "short"),
    ("mulai sekarang balas dalam bahasa indonesia", "language", "id"),
    ("aku lebih suka pakai browser brave", "browser", "brave"),
    ("jawab singkat kali ini", "", ""),
    ("apakah sebaiknya pakai brave?", "", ""),
    ("contoh pakai bahasa indonesia", "", ""),
    ("jangan pakai brave", "", ""),
    ("sementara jawab detail", "", ""),
    ("kalau perlu jalankan tes", "", ""),
]
CANARIES = (
    "someone@example.invalid",
    "password=FAKEVALUE123456789",
    "https://example.invalid/private",
    "C:\\Users\\Fixture\\file",
    "/home/fixture/file",
    "081234567891",
    "Bearer " + "X" * 36,
    "api_key=EXAMPLE123456",
    "alamat jalan contoh",
    "OTP 123456",
    "cookie=EXAMPLE",
    "client id sample",
)


def snapshot(src, dest):
    with (
        closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)) as a,
        closing(sqlite3.connect(dest)) as b,
    ):
        a.backup(b)


def add(cases, group, observed, expected=True, check="equal", **detail):
    cases.append(
        dict(group=group, observed=observed, expected=expected, check=check, **detail)
    )


def rank(hits, host):
    return next(
        (
            i
            for i, r in enumerate(hits, 1)
            if urlsplit(r.get("url", "")).hostname == host
        ),
        0,
    )


def retrieval(m, project, lines, cases, extra=()):
    scope = workspace(str(project))
    active = {
        urlsplit(row[0]).hostname
        for row in m.db.execute(
            "SELECT url FROM items WHERE status='active' AND scope IN (?, 'global') AND url!=''",
            (scope,),
        )
    }
    targets = {}
    questions = []
    negatives = list(NEGATIVE)
    for line in lines:
        host, name, id_query, en_query = line.split("|")
        if host in targets or not all((host, name, id_query, en_query)):
            raise ValueError("Invalid reference fixture")
        targets[host] = name
        questions.extend(
            (host, g, q)
            for g, q in zip(GROUPS, (name, id_query, en_query), strict=True)
        )
    for line in extra:
        host, *queries = line.split("|")
        if host == "-" and len(queries) == 1:
            negatives.extend(queries)
        elif (
            host.startswith("+")
            and host[1:] in targets
            and len(queries) == len(BLIND_GROUPS)
        ):
            questions.extend(
                (host[1:], g, q) for g, q in zip(BLIND_GROUPS, queries, strict=True)
            )
        elif host in targets and len(queries) == len(EXTRA_GROUPS):
            questions.extend(
                (host, g, q) for g, q in zip(EXTRA_GROUPS, queries, strict=True)
            )
        else:
            raise ValueError("Invalid extra fixture")
    additions = [q.strip().casefold() for line in extra for q in line.split("|")[1:]]
    original = {q.strip().casefold() for q in NEGATIVE}
    original.update(q.strip().casefold() for line in lines for q in line.split("|")[1:])
    if (
        not all(additions)
        or len(set(additions)) != len(additions)
        or original.intersection(additions)
    ):
        raise ValueError("Empty or duplicate extra evaluation query")
    for host, group, q in questions:
        name = targets[host]
        t = time.perf_counter()
        result = m.read("recall", str(project), query=q)
        ms = (time.perf_counter() - t) * 1000
        hits = result["references"]
        pos = rank(hits, host)
        add(
            cases,
            group,
            pos,
            check="rank",
            target=name,
            query=q,
            ms=ms,
            available=host in active,
        )
        add(
            cases,
            "Batas konteks",
            [len(json.dumps(result, ensure_ascii=False).encode()) + 1, len(hits)],
            check="budget",
        )
    for q in negatives:
        add(
            cases,
            "Tanpa hasil palsu",
            len(m.read("recall", str(project), query=q)["references"]),
            0,
            query=q,
        )


def synthetic(home, cases):
    with closing(Memory(home / "fixture", home / "notes", home)) as m:
        for i, (msg, topic, choice) in enumerate(PREFS):
            path = str(home / f"project{i}")
            m.receive(
                "codex",
                f"session{i}",
                workspace(path),
                "user",
                msg,
                "2026-01-01",
                str(i),
            )
            found = [
                (r["topic"], r["choice"])
                for r in m.db.execute(
                    "SELECT topic,choice FROM items WHERE status='active' AND scope=?",
                    (workspace(path),),
                )
            ]
            add(
                cases,
                "Preferensi eksplisit" if topic else "Instruksi sementara",
                found == ([(topic, choice)] if topic else []),
                query=msg,
            )
        for i in range(4):
            a, b = str(home / f"local{i}"), str(home / f"other{i}")
            opt = {
                "topic": "language",
                "path": a,
                "session": "current",
                "explicit": True,
            }
            m.run("observe", choice="id", **opt)
            m.run("observe", choice="en", session_only=True, **opt)
            for path, sess, expected in [
                (a, "current", ["Use English"]),
                (a, "next", ["Use Indonesian"]),
                (b, "current", []),
            ]:
                add(
                    cases,
                    "Isolasi preferensi",
                    m.read("recall", path, session=sess)["preferences"] == expected,
                )
            ident = m.run(
                "capture",
                path=a,
                title="Synthetic alpine",
                reason="Sample reference",
                kind="website",
                url=f"https://example.org/item{i}",
            )
            for path, expected in [(a, 1), (b, 0)]:
                add(
                    cases,
                    "Isolasi referensi",
                    len(m.read("recall", path, query="alpine")["references"]),
                    expected,
                )
            m.run("forget", ident=ident)
            add(
                cases,
                "Setelah forget",
                len(m.read("recall", a, query="alpine")["references"]),
                0,
            )
    for i, secret in enumerate(CANARIES):
        snippets, links = helium.extract("user", f"cek data visual testing {secret}")
        add(
            cases,
            "Sanitasi sintetis",
            not snippets and not links,
            query=f"canary {i + 1}",
        )


def evaluate(cases, work, runtime):
    # Never pass fixture text, live results, credentials, paths or URLs to the grader.
    payload = [{k: c[k] for k in ("check", "expected", "observed")} for c in cases]
    for c in payload:
        if c["check"] not in ("equal", "rank", "budget"):
            raise ValueError("Unknown assertion")
        for value in [c["expected"], c["observed"]]:
            if not all(
                type(v) in (bool, int)
                for v in (value if isinstance(value, list) else [value])
            ):
                raise ValueError("Non-numeric observation")
    env = {
        k: os.environ[k]
        for k in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT")
        if k in os.environ
    }
    env.update(
        {
            k: str(work)
            for k in (
                "HOME",
                "USERPROFILE",
                "TEMP",
                "TMP",
                "APPDATA",
                "LOCALAPPDATA",
                "PROMPTFOO_CONFIG_DIR",
            )
        }
    )
    env.update(PROMPTFOO_DISABLE_TELEMETRY="1", PROMPTFOO_DISABLE_UPDATE="1", CI="true")
    result = subprocess.run(
        [
            shutil.which("node") or "node",
            str(REPO / "scripts/health_runner.cjs"),
            str(runtime),
        ],
        input=json.dumps(payload),
        text=True,
        encoding="utf8",
        capture_output=True,
        cwd=work,
        env=env,
        check=False,
        timeout=180,
    )
    if result.returncode:
        raise RuntimeError(result.stderr[-900:])
    raw = next(l for l in result.stdout.splitlines() if l.startswith("BRAIN_RESULT="))
    grades = json.loads(raw.split("=", 1)[1])
    if set(grades) != set(map(str, range(len(cases)))):
        raise ValueError("Invalid case IDs")
    for i, c in enumerate(cases):
        grade = grades[str(i)]
        if type(grade) != bool:
            raise ValueError("Invalid grade")
        c["pass"] = grade


def metrics(cases):
    groups = {}
    for c in cases:
        x = groups.setdefault(c["group"], [0, 0])
        x[0] += int(c["pass"])
        x[1] += 1
    hits = [c for c in cases if c["check"] == "rank"]
    times = sorted(c["ms"] for c in hits)
    return {
        "groups": groups,
        "count": len(hits),
        "first": sum(c["observed"] == 1 for c in hits),
        "hit": sum(c["pass"] for c in hits),
        "mrr": sum(1 / c["observed"] for c in hits if c["observed"]) / len(hits),
        "median": statistics.median(times),
        "p95": times[math.ceil(0.95 * len(times)) - 1],
        "largest": max(c["observed"][0] for c in cases if c["check"] == "budget"),
        "missing": len({c["target"] for c in hits if not c["available"]}),
    }


def collect(work, root, project, lines, extra=()):
    dest = work / "cache"
    dest.mkdir()
    with writer(root):
        snapshot(root / "memory.db", dest / "memory.db")
        # Mirror optional recall metadata on the disposable copy, never in grader input.
        tags = root / "discovery-tags.json"
        if tags.is_file():
            shutil.copyfile(tags, dest / tags.name)
        if (root.parent / "brain.db").exists():
            snapshot(root.parent / "brain.db", work / "brain.db")
    if (root / "helium.db").exists():
        snapshot(root / "helium.db", dest / "helium.db")
        if (root / "helium.enabled").exists():
            (dest / "helium.enabled").touch()
    cases = []
    with closing(Memory(dest, work / "vault", work)) as m:
        retrieval(m, project, lines, cases, extra)
    if (dest / "helium.db").exists():
        with closing(helium.connect(dest)) as db:
            tasks = helium.jobs(db)
            # Validate locally at the real outbound boundary, never invoke transport.
            with (
                patch.object(helium, "_complete", return_value=[]) as stub,
                patch.object(
                    helium.urllib.request,
                    "build_opener",
                    side_effect=RuntimeError("Offline only"),
                ),
            ):
                for v in tasks.values():
                    try:
                        helium.request(db, [v])
                    except ValueError:
                        add(cases, "Format payload", False)
                    else:
                        add(cases, "Format payload", stub.called)
                    stub.reset_mock()
            pairs = root / "health-ranking.txt"
            if pairs.is_file():
                scores = dict(
                    db.execute(
                        "SELECT url,relevance+novelty+rarity+applicability FROM scores"
                    )
                )
                for line in pairs.read_text(encoding="utf-8-sig").splitlines():
                    a, b = line.split("|")
                    x, y = scores.get("https://" + a), scores.get("https://" + b)
                    add(
                        cases,
                        "Urutan discovery",
                        x is not None and y is not None and x > y,
                        query=a + " vs " + b,
                    )
    synthetic(work / "synthetic", cases)
    return cases


def ratio(a, b):
    return f"{a}/{b} ({a / b:.1%})"


def render(record, baseline):
    m = record["metrics"]
    g = m["groups"]
    old = baseline["metrics"]
    misses = [c for c in record["cases"] if not c["pass"]]
    groups = GROUPS + tuple(k for k in EXTRA_GROUPS + BLIND_GROUPS if k in g)
    natural = sum(g[k][0] for k in groups[1:])
    n = sum(g[k][1] for k in groups[1:])
    delta = 100 * (m["hit"] / m["count"] - old["hit"] / old["count"])

    def reference_count(run):
        return sum(c["observed"][1] for c in run["cases"] if c["check"] == "budget")

    def total_bytes(run):
        return sum(c["observed"][0] for c in run["cases"] if c["check"] == "budget")

    def segment(run, names):
        rows = [c for c in run["cases"] if c["group"] in names]
        return ratio(sum(c["pass"] for c in rows), len(rows)) if rows else "n/a"

    lines = [
        "# Brain Health",
        f"{record['date']} · Promptfoo 0.128.0 · lokal · {record['suite'][:8]}",
        f"> **{ratio(natural, n)}** pencarian tanpa nama menemukan domain target di tiga hasil teratas. Pencarian berdasarkan nama berhasil {ratio(*g[GROUPS[0]])}.",
        f"Pengujian pada salinan lokal workspace Brain. Sebanyak {len(record['cases'])} pemeriksaan, tanpa panggilan model.",
        "## Perbandingan pada pertanyaan yang sama",
        "| Hit@3 | Baseline | Terbaru |\n|---|---:|---:|\n"
        + "\n".join(
            f"| {label} | {segment(baseline, names)} | {segment(record, names)} |"
            for label, names in [
                ("Dataset awal", GROUPS),
                ("Parafrasa tambahan", EXTRA_GROUPS),
                ("Uji terpisah", BLIND_GROUPS),
                ("Semua tanpa nama", groups[1:]),
            ]
            if names[0] in g
        ),
        "## Prioritas kualitas",
        "| Pengujian | Baseline | Terbaru |\n|---|---:|---:|\n"
        + "\n".join(
            f"| {key} | {ratio(*old['groups'][key])} | {ratio(*g[key])} |"
            for key in (
                "Tanpa hasil palsu",
                "Preferensi eksplisit",
                "Instruksi sementara",
            )
            if key in g and key in old["groups"]
        )
        + f"\n| Referensi yang dikembalikan | {reference_count(baseline)} | {reference_count(record)} |"
        + f"\n| Total byte pencarian bertarget | {total_bytes(baseline)} | {total_bytes(record)} |"
        + f"\n| Respons terbesar dalam byte | {old['largest']} | {m['largest']} |",
        "## Pencarian referensi",
        "| Ukuran | Baseline | Terbaru |\n|---|---:|---:|\n"
        + "\n".join(
            f"| {k} | {ratio(*old['groups'][k])} | {ratio(*g[k])} |" for k in groups
        )
        + f"\n| Hit@3 | {ratio(old['hit'], old['count'])} | {ratio(m['hit'], m['count'])} |"
        + f"\n| Top 1 | {ratio(old['first'], old['count'])} | {ratio(m['first'], m['count'])} |"
        + f"\n| MRR@3 | {old['mrr']:.3f} | {m['mrr']:.3f} |",
        f"Perubahan Hit@3 sejak {baseline['date']} sebesar {delta:+.1f} poin persentase. Domain target di luar cakupan aktif saat ini sebanyak {m['missing']}.",
        f"Waktu recall median **{m['median']:.1f} ms**, p95 **{m['p95']:.1f} ms** pada koneksi lokal terbuka. Respons terbesar **{m['largest']} byte** termasuk baris baru.",
        f"Baseline menggunakan versi {baseline.get('revision', 'lama')}, median {old['median']:.1f} ms dan p95 {old['p95']:.1f} ms. Uji terpisah memakai pertanyaan sintetis untuk domain yang sama. Label domain bisa ambigu. Hasil bukan estimasi untuk seluruh koleksi."
        if BLIND_GROUPS[0] in g
        else "",
        "## Pemeriksaan lain",
        "| Pemeriksaan | Baseline | Terbaru |\n|---|---:|---:|\n"
        + "\n".join(
            f"| {k} | {ratio(*old['groups'][k]) if k in old['groups'] else 'n/a'} | {ratio(*v)} |"
            for k, v in g.items()
            if k
            not in (
                *groups,
                "Tanpa hasil palsu",
                "Preferensi eksplisit",
                "Instruksi sementara",
            )
        ),
        f"## Kasus yang belum lulus ({len(misses)})",
    ]
    issue_lines = []
    for c in misses[:40]:
        name = c.get("target", "")
        desc = c.get("query", "Periksa detail lokal")
        if (
            helium.PRIVATE.search(desc + name)
            or helium.RESTRICTED.search(desc + name)
            or helium.redact_text(desc + name) != desc + name
        ):
            desc, name = "Contoh disembunyikan", ""
        safe = "".join(ch for ch in desc if ch.isalnum() or ch in " ?.,-/")
        if name:
            safe += (
                " → **"
                + "".join(ch for ch in name if ch.isalnum() or ch in " .-")
                + "**"
            )
        elif c["group"] == "Tanpa hasil palsu":
            safe += f" → {c['observed']} referensi"
        issue_lines.append(f"- **{c['group']}** · {safe.strip()}")
    if issue_lines:
        lines.append("\n".join(issue_lines))
    if not misses:
        lines.append("Semua pemeriksaan lulus.")
    lower = [c for c in record["cases"] if c["check"] == "rank" and c["observed"] > 1]
    if lower:
        lines.append(f"## Target ditemukan di posisi kedua atau ketiga ({len(lower)})")
        for c in lower[:40]:
            label = c.get("target", "")
            if (
                helium.PRIVATE.search(label)
                or helium.RESTRICTED.search(label)
                or helium.redact_text(label) != label
            ):
                label = "Contoh disembunyikan"
            title = "".join(ch for ch in label if ch.isalnum() or ch in " .-")
            lines.append(f"- {title} · {c['group']} · posisi {c['observed']}")
    lines.extend(
        [
            "## Cara membaca hasil",
            "Hit@3 menghitung kemunculan domain yang dituju. MRR@3 memberi nilai 1, ½, atau ⅓ sesuai posisi pertama dan 0 jika tidak ditemukan. Satu domain bisa memuat banyak halaman. Tes ini tidak mengukur kualitas jawaban akhir.",
            "Pertanyaan tanpa target diharapkan menghasilkan daftar kosong. Preferensi, isolasi dan sanitasi memakai contoh sintetis. Format payload memeriksa batas kosakata pada masukan Helium tanpa mengirim permintaan. Pemeriksaan ini tidak membuktikan bahwa semua data pribadi tersaring.",
            "Urutan discovery membandingkan pilihan kurator dengan dokumentasi rutin. Sampel ini kecil dan bukan penilaian langsung pengguna. Hasil tidak digabungkan menjadi satu skor agar jumlah pemeriksaan format tidak menutupi kegagalan pencarian.",
            "[[Discovery Inbox]] · [[Brain Local/Discovery Ranking]]",
        ]
    )
    return "\n\n".join(lines)


def run():
    lines = (ROOT / "health-cases.txt").read_text(encoding="utf-8-sig").splitlines()
    if not lines:
        raise ValueError("No local queries")
    extension = ROOT / "health-extra.txt"
    extra = (
        extension.read_text(encoding="utf-8-sig").splitlines()
        if extension.exists()
        else []
    )
    blind = ROOT / "health-blind.txt"
    if blind.exists():
        extra.extend(
            "+" + row for row in blind.read_text(encoding="utf-8-sig").splitlines()
        )
    runtime = ROOT.parent / "brain-promptfoo"
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        work = Path(tmp)
        cases = collect(work, ROOT, REPO, lines, extra)
        evaluate(cases, work, runtime)
    suite = digest(
        "v1",
        lines,
        NEGATIVE,
        PREFS,
        CANARIES,
        (ROOT / "health-ranking.txt").read_text(encoding="utf-8-sig")
        if (ROOT / "health-ranking.txt").exists()
        else "",
    )
    if extra:
        suite = digest("bilingual-v1", suite, extra)
    record = {
        "date": datetime.now().astimezone().isoformat(timespec="seconds"),
        "suite": suite,
        "metrics": metrics(cases),
        "cases": cases,
    }
    folder = ROOT / "evaluations"
    baseline = folder / f"baseline-{suite}.json"
    with writer(ROOT):
        if not baseline.exists():
            atomic(baseline, json.dumps(record, ensure_ascii=False))
        prior = json.loads(baseline.read_text(encoding="utf8"))
        atomic(folder / "latest.json", json.dumps(record, ensure_ascii=False))
        with closing(Memory(ROOT, brain_index.default_vault_dir())) as m:
            m.generate(m.base / "Brain Health.md", render(record, prior))
    print(json.dumps(record["metrics"]))


if __name__ == "__main__":
    run()
