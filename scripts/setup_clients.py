"""Opt-in local activation for existing Windows clients. Never starts a model or sends messages."""

import argparse
import json
import sys
import tomllib
from pathlib import Path

from memory import CORE, atomic
from sources import digest

HOME = Path.home()
BACKUP = HOME / ".agents/cache/brain-client-backup"
PY = Path(sys.executable).as_posix()
SCRIPT = Path(__file__).with_name("brain.py").resolve().as_posix()
COMMAND = f'"{PY}" "{SCRIPT}" background'
SNAPSHOT = (
    CORE
    + f'\nCLI fallback: "{PY}" "{SCRIPT}" recall - (JSON stdin). Use background once at session start if MCP is offline.'
)
AUTO = "For Git repository edits use auto-commit-github as authorized, preserving unrelated changes and project restrictions."
CONFIGS = {
    "codex": (".codex/AGENTS.md", ".codex/config.toml", ".codex/hooks.json"),
    "claude": (".claude/CLAUDE.md", ".claude.json", ".claude/settings.json"),
    "opencode": (
        ".config/opencode/AGENTS.md",
        ".config/opencode/opencode.json",
        ".config/opencode/plugins/brain-local.js",
    ),
    "antigravity": (
        ".gemini/GEMINI.md",
        ".gemini/config/mcp_config.json",
        ".gemini/config/hooks.json",
        ".gemini/config/rules/universal-engineering-pipeline.md",
    ),
}


def codex_prompt_hook(data, script=SCRIPT):
    codex_handler(data, "UserPromptSubmit", "prompt-recall", 3, script)


def codex_handler(data, event, action, timeout, script=SCRIPT):
    handlers = data.setdefault("hooks", {}).setdefault(event, [])
    if any(
        action in h.get("commandWindows", h.get("command", ""))
        for group in handlers
        for h in group.get("hooks", [])
    ):
        return
    command = f'"{PY}" "{script}" {action}'
    # Codex runs commandWindows through PowerShell. Quoted paths require its call operator.
    windows = f"{PY} {script} {action}"
    if any(ch in PY + script for ch in " &'()`;#$|{}[]<>"):
        windows = ("& '{}' '{}' " + action).format(
            PY.replace("'", "''"), script.replace("'", "''")
        )
    handlers.append(
        {
            "hooks": [
                {
                    "type": "command",
                    "command": command,
                    "commandWindows": windows,
                    "timeout": timeout,
                }
            ]
        }
    )


def codex_instructions(text):
    return (
        text.replace(
            "For relevant work call brain_recall with absolute workspace and topic. Use the Brain CLI if MCP is unavailable.",
            "Codex UserPromptSubmit handles Brain recall automatically. Empty context is normal. Do not repeat via MCP or CLI unless explicitly requested or diagnosing hook failure.",
        )
        .replace("CLI fallback:", "Manual lookup only:")
        .replace(
            "Silently capture useful lessons and public discoveries.",
            "Brain Stop handles routine technical capture. Do not duplicate it manually. Explicit saves and curated public discoveries remain available.",
        )
    )


def configure(name, rel, old):
    if rel.endswith(".md"):
        lines = old.splitlines()
        result = []
        for line in lines:
            if "using-skill" in line and (
                "For actionable tasks," in line or line.startswith("Use ")
            ):
                if ".gemini/config/rules/" in rel:
                    result.append(
                        "Use native skill discovery and the Brain preferences in GEMINI.md."
                    )
                    continue
                result.append(
                    "<!-- brain-core -->\n" + SNAPSHOT + "\n<!-- /brain-core -->"
                )
                if "For tasks modifying" in line:
                    result.append(
                        "For tasks modifying" + line.split("For tasks modifying", 1)[1]
                    )
                elif "auto-commit-github" not in old:
                    result.append(AUTO)
            else:
                result.append(line)
        if not any("brain-core" in l for l in result) and "rules/" not in rel:
            raise ValueError("Unexpected instruction format")
        text = "\n".join(result) + "\n"
        return codex_instructions(text) if name == "codex" else text
    if rel.endswith(".js"):
        if old and "BrainLocal" not in old:
            raise ValueError("Existing plugin")
        return f"""import {{ spawn }} from 'node:child_process'
export const BrainLocal = async () => ({{
  event: async ({{ event }}) => {{
    if (['session.created', 'session.idle'].includes(event.type)) {{
      const child = spawn({json.dumps(PY)}, [{json.dumps(SCRIPT)}, 'background'], {{ windowsHide: true, stdio: 'ignore' }})
      child.on('error', () => console.warn('Brain background unavailable'))
      child.unref()
    }}
  }}
}})
"""
    if rel.endswith(".toml"):
        if "brain" in tomllib.loads(old).get("mcp_servers", {}):
            raise ValueError("Existing Codex Brain entry")
        return (
            old.rstrip()
            + f'\n\n[mcp_servers.brain]\ncommand = "{PY}"\nargs = ["{SCRIPT}", "serve"]\nstartup_timeout_sec = 30\n'
        )
    data = json.loads(old)
    if rel.endswith(("hooks.json", "settings.json")):
        if name == "antigravity":
            data["brain-local"] = {
                "Stop": [{"type": "command", "command": COMMAND, "timeout": 10}]
            }
        else:
            if name == "codex":
                codex_prompt_hook(data)
                codex_handler(data, "Stop", "task-stop", 8)
            for key in (
                ("SessionStart",) if name == "codex" else ("SessionStart", "Stop")
            ):
                cmd = {"type": "command", "command": COMMAND, "timeout": 10}
                if name == "codex":
                    cmd["commandWindows"] = COMMAND
                data.setdefault("hooks", {}).setdefault(key, []).append(
                    {"hooks": [cmd]}
                )
    else:
        entries = data.setdefault("mcp" if name == "opencode" else "mcpServers", {})
        if "brain" in entries:
            raise ValueError("Existing Brain entry")
        entries["brain"] = (
            {
                "type": "local",
                "command": [PY, SCRIPT, "serve"],
                "enabled": True,
                "timeout": 30000,
            }
            if name == "opencode"
            else {"command": PY, "args": [SCRIPT, "serve"]}
        )
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("check", "apply", "restore"))
    action = parser.parse_args().action
    manifest = BACKUP / "manifest.json"
    if action == "restore":
        files = json.loads(manifest.read_text(encoding="utf8"))
        for rel, row in files.items():
            p = HOME / rel
            if digest(p.read_text(encoding="utf-8-sig")) != row["after"]:
                raise ValueError(
                    "New client changes. Restore only Brain fields manually in " + rel
                )
        for rel, row in files.items():
            if row["created"]:
                (HOME / rel).unlink()
            else:
                atomic(HOME / rel, (BACKUP / rel).read_text(encoding="utf8"))
        return
    if manifest.exists():
        raise ValueError("Already installed. Preserve existing backups.")
    plan = {}
    for name, paths in CONFIGS.items():
        for rel in paths:
            path = HOME / rel
            if path.is_symlink():
                raise ValueError("Refusing symlink")
            old = path.read_text(encoding="utf-8-sig") if path.exists() else ""
            new = configure(name, rel, old)
            if rel.endswith(".json"):
                json.loads(new)
            if rel.endswith(".toml"):
                tomllib.loads(new)
            plan[rel] = (old, new)
            print(name, rel)
    if action == "apply":
        files = {}
        for rel, (old, new) in plan.items():
            if (HOME / rel).exists():
                atomic(BACKUP / rel, old)
            files[rel] = {"created": not (HOME / rel).exists(), "after": digest(new)}
        atomic(manifest, json.dumps(files))
        for rel, (old, new) in plan.items():
            if (HOME / rel).exists() and (HOME / rel).read_text(
                encoding="utf-8-sig"
            ) != old:
                raise ValueError("Concurrent client write: " + rel)
            atomic(HOME / rel, new)


if __name__ == "__main__":
    main()
