# Capture Rubric (`brain`)

## 1. What Counts as Worth Keeping
Save only items with concrete future value or observed impact. The table maps categories to legacy Markdown folders. For v3 tool arguments follow [local memory instructions](local-memory.md).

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

### Admission filter

Keep `medium` and `high` findings only. Skip `low` and `unknown` findings, routine edits, temporary workarounds, obvious framework usage and checkpoints already covered by `PROJECT_CONTEXT.md`. Usefulness guides selection and is not a tool argument.

Look for at least one of these signals.

- A non-obvious fix that would cost time to rediscover.
- An explicit correction or a durable preference.
- A reusable source, tool or workflow that avoids substantial research.
- A consequential design decision with evidence for the tradeoff.

Consider both failures and successes. Record why the finding matters and what evidence supports it.

## 2. Usefulness Rating (Separate from Rarity)
Usefulness measures practical value to this user's workflow:

- **`high`**: Substantial rework avoided, a recurring need, or a critical mistake prevented. Needs concrete session evidence (quote, error fixed, count, or measurement). Maximum **2 `high`** ratings per session unless explicitly justified.
- **`medium`**: Likely reuse or a clear mistake avoided; repeat impact not yet established.
- **`low`**: Minor detail with narrow carry-forward value.
- **`unknown`**: Insufficient context.

## 3. Silent capture in Brain v3

1. Pass the absolute workspace path. Keep workspace-specific knowledge local. Use a domain only for a preference that applies across projects in that domain. Keep one-off instructions in the session.
2. For `brain_capture`, reuse the canonical public URL or, without a URL, the same kind and title within the same scope. Preserve the strongest verified evidence. Use `brain_observe` for supported preferences with a stable session ID. Never infer authorization from observations.
3. Save qualifying items silently. When recall surfaces a new preference conflict or proposed global change, ask once for that decision. Do not ask again while the same review is pending.
4. If MCP is offline, use the equivalent CLI action. After an uncertain write, check the existing record before retrying.

## 4. Explicit legacy Markdown edits only

Use `scope: global` only for cross-project knowledge. Use `scope: <project-name>` for repository-specific notes. Only global notes qualify for `HOT_MEMORY.md`.

1. Run `python scripts/brain_index.py dedupe "<title or keywords>" [--scope <project>]` first:
   - If a matching note exists, **update** it (`seen_count: +1`, append new evidence/date) instead of creating a duplicate.
2. Redact any tokens/passwords (`secret_scan.redact_text` rules), set `scope:` accurately, and write using `assets/note-template.md`. Quote YAML values containing `: ` or leading special characters (`[`, `*`, `#`).
3. Run `python scripts/brain_index.py sync` (incremental by `mtime`/SHA-256) and `python scripts/brain_index.py link <note-path> --apply` (min-score gated; inserts bidirectional `[[wikilinks]]` without overwriting the target note's `updated:` date).
