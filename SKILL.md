---
name: brain
description: >
  Harvest what is worth keeping from an AI session: fixes, decisions,
  corrections and techniques. Rates each finding, writes it to LOOT.md with a
  ready-to-paste draft, then stops. Also reads past Claude Code, Codex and
  Antigravity sessions and prepares a finding for publication. Use for /brain,
  "loot this session", "what did we learn", or "what from this is worth
  shipping". Runs only when asked.
license: MIT
compatibility: Requires Python 3.12+ for the bundled scripts.
metadata:
  standard: agentskills.io/specification
  version: "4.0"
---

# brain

Turn one session into a few findings the user can act on. Nothing runs in the background. The value is in the drafts: a lesson helps only once it sits in a file an agent already reads.

| Command | Does |
|---|---|
| `/brain` | Scan this session, rate findings, write `LOOT.md`, stop |
| `/brain "<topic>"` | Capture that one thing only |
| `/brain --list` | List past sessions to pick from |
| `/brain <file>` | Capture a past session |
| `/brain review` | Refresh ratings and mark stale entries |
| `/brain assess [number]` | Research how rare a finding is, with sources |
| `/brain ship <number>` | Prepare a finding for publication and wait for approval |

For `assess` and `ship`, read [references/ship.md](references/ship.md). Capture never searches the web, reruns tests, applies drafts, commits or publishes.

## 1. Scan

Read the whole conversation and the files it touched. For a past session, or when earlier parts were summarized, read the transcript. Secrets are redacted:

```
python scripts/transcript.py list --days 30
python scripts/transcript.py read <file> [--chunk 1]
```

When the output says `[TRUNCATED ...]`, read the rest by chunk. If something stayed unread, say so in the reply.

Look for non-obvious fixes, user corrections, decisions with a reason, reusable techniques, measurements and the main build. Look at what worked as well as what failed.

Leave out routine edits, standard advice the session did not test, guesses, one-time inventories, and state that `PROJECT_CONTEXT.md` already holds.

## 2. Rate usefulness

| Rating | Evidence it needs |
|---|---|
| High | A quote or count from the session that shows a recurring need, substantial rework avoided, or an important failure prevented |
| Medium | Likely reuse, or one real mistake avoided. Also the ceiling when there is nothing to quote or count |
| Low | A one-off detail. One `noted` line, and only if a future session would act differently |

You helped do the work, so you lean toward High. More than two in one session needs a stated reason. Copy numbers, names and commands exactly. Never invent evidence.

## 3. Write LOOT.md

`LOOT.md` lives in the root of the main checkout: the first path in `git worktree list --porcelain`, even when working in another worktree. Outside Git, use the current project folder.

Keep it out of commits before the first write:

1. Find the exclude file with `git -C <root> rev-parse --git-path info/exclude`. A relative result is relative to `<root>`.
2. Add `/LOOT.md` if it is missing.
3. Check that `git -C <root> check-ignore -q LOOT.md` succeeds.

If `LOOT.md` is already tracked, the user chose that. Write to it and mention it.

Read the existing file first. Append under today's date:

````markdown
## 2026-12-28

1. [High] Title that names the problem
   fix: what to do
   evidence: quote, count, or command and its result
   home: AGENTS.md
   draft:
   ```
   Text that is ready to paste
   ```
- noted: one line for a Low finding
- seen again #1: only what is new
````

- **Numbers** rise across the whole file. They never restart per date and are never reused.
- **Repeats** get a `seen again` line under the new date. Do not edit the old entry or raise its rating.
- **`home:`** names the narrowest place that prevents the problem. A rule the agent keeps breaking goes to `AGENTS.md` or `CLAUDE.md`, an invariant to a test, the reason behind odd code to a comment.
- **`draft:`** is required for High and Medium findings, using only facts from the session. Skip it when the home already says it.

Never write secrets, personal data or client details.

## 4. Copy High findings to the vault

Read the vault path from `vault` in `~/.agents/cache/brain-config.json`. If the file is missing, skip this step and say so. Append one line per High finding to `<vault>/LOOT.md`, under the repository folder name. Use `Umum` for work outside a repository or a lesson not tied to one project:

```markdown
# Loot

## Umum
- 2026-12-28 [High] Title. fix: ... evidence: ...

## my-repo
- 2026-12-28 [High] Title. fix: ... evidence: ...
```

Leave out the number and draft. Write UTF-8 without Instagram links, reel codes or `reel:` ids, because saved-library scans vault notes for duplicates. Never write to `resources/saved-local/` or `visual-ref/`.

The vault copy may be tracked by Git, so do not add it to the exclude file. `/brain` leaves it uncommitted. The vault repository's normal commit flow picks it up, so mention the change in the report.

## 5. Report and stop

Show a short table with number, rating, title and `home:`. Offer the drafts. Apply a draft only after the user approves that item.

## Review

`/brain review` works on the project's `LOOT.md` only. Append a section and leave older entries and vault copies unchanged:

```markdown
## Review 2026-12-28
- #7 Medium -> High: came up in three sessions
- stale #4: fixed upstream
```

Copy a finding that rises to High to the vault as in step 4.

## Shared index

`scripts/brain_index.py` is not part of this workflow. saved-library and visual-ref use it to index the vault.
