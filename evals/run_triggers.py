"""Measure how often a model picks this skill from a real skill list.

Each request offers one skill-loading tool plus every installed name and description.
Nothing is executed or saved. Uses the loopback 9Router endpoint and NINEROUTER_KEY.
"""

import argparse
import json
import os
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENDPOINT = "http://127.0.0.1:20128/v1/chat/completions"
TOOL = {
    "type": "function",
    "function": {
        "name": "load_skill",
        "description": "Load the instructions of one listed skill before doing the task.",
        "parameters": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    },
}


def describe(folder):
    head = re.match(
        r"---\r?\n(.*?)\r?\n---", (folder / "SKILL.md").read_text("utf-8-sig"), re.DOTALL
    )
    found = head and re.search(
        r"^description:[ \t]*(?:[>|][+-]?[ \t]*\r?\n)?(.*?)(?=^\S|\Z)",
        head[1],
        re.DOTALL | re.MULTILINE,
    )
    return " ".join(found[1].split()).strip("\"'") if found else ""


def ask(model, system, query, timeout):
    body = {
        "model": model,
        "stream": False,
        "max_tokens": 1500,
        "tools": [TOOL],
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": query},
        ],
    }
    request = urllib.request.Request(
        ENDPOINT,
        json.dumps(body).encode(),
        {
            "Content-Type": "application/json",
            "Authorization": "Bearer " + os.environ["NINEROUTER_KEY"],
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=timeout) as response:
        message = json.load(response)["choices"][0]["message"]
    names = []
    for call in message.get("tool_calls") or []:
        try:
            name = json.loads(call["function"]["arguments"]).get("name", "")
            names.append(name.split(":")[0].strip("- "))
        except (ValueError, AttributeError):
            names.append("?")
    return names


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument(
        "--skills-dir", type=Path, default=Path.home() / ".agents/skills"
    )
    parser.add_argument("--description", help="Try another description for this skill")
    args = parser.parse_args()
    if not os.environ.get("NINEROUTER_KEY"):
        parser.error("Set NINEROUTER_KEY first.")
    skill = HERE.parent
    listed = {
        p.parent.name: describe(p.parent) for p in args.skills_dir.glob("*/SKILL.md")
    }
    if len(listed) < 5:
        parser.error("Too few skills in --skills-dir for a realistic choice.")
    print(f"{len(listed)} skills listed", flush=True)
    listed["brain"] = args.description or describe(skill)
    system = (
        "You are a coding agent. When a listed skill covers the request, call load_skill "
        "with its name first. Otherwise answer normally without the tool.\n\nSkills:\n"
        + "\n".join(f"- {name}: {text}" for name, text in sorted(listed.items()))
    )
    cases = json.loads((HERE / "trigger_queries.json").read_text("utf8"))

    def one(case):
        try:
            return ask(args.model, system, case["query"], args.timeout)
        except Exception as exc:  # noqa: BLE001 - a failed call must not count as a miss
            return f"{type(exc).__name__}: {str(exc)[:80]}"

    jobs = [case for case in cases for _ in range(args.runs)]
    with ThreadPoolExecutor(args.workers) as pool:
        answers = list(pool.map(one, jobs))
    passed = errors = 0
    for i, case in enumerate(cases):
        batch = answers[i * args.runs : (i + 1) * args.runs]
        good = [a for a in batch if isinstance(a, list)]
        errors += len(batch) - len(good)
        for reason in sorted({a for a in batch if isinstance(a, str)}):
            print("  call failed:", reason)
        hits = sum("brain" in names for names in good)
        ok = bool(good) and (hits / len(good) >= 0.5) == case["should_trigger"]
        passed += ok
        others = sorted({n for names in good for n in names} - {"brain"})
        print(
            f"{'PASS' if ok else 'FAIL'} {hits}/{len(good)} "
            f"want={case['should_trigger']} {case['query'][:70]} {others or ''}",
            flush=True,
        )
    print(f"{passed}/{len(cases)} queries passed, {errors} failed calls, {args.model}")
    sys.exit(passed != len(cases) or errors > 0)


if __name__ == "__main__":
    main()
