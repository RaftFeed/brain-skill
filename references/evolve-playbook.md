# Evolve & Graduate Playbook (`brain`)

Notes should not rot in a graveyard. `/brain evolve` (or `/brain review`) turns repeated lessons into permanent agent capabilities.

## 1. Audit, Scope & Deduplicate
1. Run `python scripts/brain_index.py sync` and `python scripts/brain_index.py stats --top 10` (use `--top 0` only when auditing the full backlog).
2. Inspect `counts` and `by_scope`: re-tag project-specific notes from `scope: global` to `scope: <project-name>` so `HOT_MEMORY.md` stays high-signal across sessions.
3. Merge near-duplicate notes into one canonical note and sum their `seen_count`.
4. Check `retire_when` items from `brain_index.py stats`: mark outdated notes (upstream bug fixed, tool replaced, superseded decision) with `status: stale` and a 1-line reason in `## Limits`. Never silently delete history.
5. After bulk edits or deletions, run `python scripts/brain_index.py sync --full` to compact/VACUUM `brain.db`.

## 2. Graduation Thresholds & "Repeat Moves Up"
A note is ready to **graduate** when any of these holds:
- `seen_count >= 2` (**Repeat Moves Up:** the problem recurred despite already having a note, meaning passive lookup failed — escalate to an always-loaded Rule, a Skill, or an automated test/lint check).
- `usefulness: high` and it represents a repeatable procedure or behavioral rule.

## 3. Graduation Targets (Always Ask User Before Modifying Global Config)
- **Behavioral / Style Preference / Mistake Prevention** (`lessons/`, `decisions/`):
  - Propose adding a concise rule to the user's global rules or project `CLAUDE.md` / `AGENTS.md`.
  - Show the exact 1–3 line rule diff and wait for confirmation.
- **Repeatable Multi-Step Procedure** (`playbooks/`, `resources/`):
  - Propose turning it into a dedicated Agent Skill (or updating an existing skill) by handing the note's evidence and workflow to `/skill-factory`.
- **Automated Test / Lint Check** (recurring code/config regression):
  - Propose adding a deterministic unit test, pre-commit hook, or linter rule inside the target repository so future runs catch the bug automatically without memory lookup.
- After graduation, update the source note's frontmatter to `status: graduated` and link the target rule, skill, or check under `## Links`.
