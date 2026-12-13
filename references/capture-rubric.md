# Capture Rubric (`brain`)

## 1. What Counts as Worth Keeping
Save only items with concrete future value or observed impact:

| Folder | `type` | What goes here |
|---|---|---|
| `resources/` | `resource` | Good websites, docs, tools, repos, articles, benchmarks + why they are good |
| `playbooks/` | `playbook` | Non-obvious fixes, how-tos, debugging workflows, reusable components/scripts |
| `lessons/` | `lesson` | User corrections, mistake logs, preferences, "never do X again" |
| `decisions/` | `decision` | Architecture tradeoffs, tool A chosen over B and why |

Do **not** capture:
- Generic facts already obvious from reading the code.
- Unverified guesses without a working example, quote, or link.
- Private client/employer secrets, credentials, or `.env` values.

### Counterfactual Durable Bar & Dual Scan
- **Counterfactual bar:** Before saving, ask: *"Without this note, would a future session plausibly repeat this mistake or redo substantial research?"* If no, skip writing.
- **Dual scan:** Look for both **Friction** (user corrections, tool errors, dead ends — record `## What Didn't Work`) and **What Went Right** (reusable workflows/resources from smooth sessions).

## 2. Usefulness Rating (Separate from Rarity)
Usefulness measures practical value to this user's workflow:

- **`high`**: Substantial rework avoided, a recurring need, or a critical mistake prevented. Needs concrete session evidence (quote, error fixed, count, or measurement). Maximum **2 `high`** ratings per session unless explicitly justified.
- **`medium`**: Likely reuse or a clear mistake avoided; repeat impact not yet established.
- **`low`**: Minor detail with narrow carry-forward value.
- **`unknown`**: Insufficient context.

## 3. Semi-Automatic Capture Flow
1. During a session, watch for: a valuable URL/tool, a hard-won fix, an explicit user correction, or a key decision.
2. Ask a **single-line** confirmation before writing: *"Simpan ke Brain? (`<title>` -> `<folder>/`)"*. (If the user invoked `/brain capture`, save directly without extra prompting.)
3. Run `python scripts/brain_index.py dedupe "<title or keywords>"` first:
   - If a matching note exists, **update** it (`seen_count: +1`, append new evidence/date) instead of creating a duplicate.
4. Redact any tokens/passwords (`secret_scan.redact_text` rules) and write using `assets/note-template.md`. Quote YAML values containing `: ` or leading special characters (`[`, `*`, `#`).
5. Run `python scripts/brain_index.py sync` and `python scripts/brain_index.py link <note-path> --apply` to update `brain.db`, `HOT_MEMORY.md`, `INDEX.md`, and bidirectional `[[wikilinks]]`.
