# Brain project context

## Locked Decisions
- `/brain` runs only when asked. No MCP server, hooks, recall, automatic capture, background work or generated summaries. An audit of real sessions found almost no reuse from the automatic version, so do not bring it back without new evidence.
- The skill is instructions first. Add a script only when an agent cannot do the step reliably itself.
- Findings go to `LOOT.md` in the main checkout. High findings are also copied to `LOOT.md` in the vault. Drafts are applied only after per-item approval.
- `LOOT.md` never enters this public repository.

## Contract with companion skills
saved-library imports `scripts/brain_index.py` from the installed path, and visual-ref runs its CLI. Keep these stable:
- `parse_frontmatter(text)`, `default_vault_dir()`, `default_db_path()`
- `cmd_sync(vault, db, summaries=False)`. The keyword is ignored but still passed.
- `brain_index.py --vault DIR sync`
- The `brain.db` schema, including `notes_fts`. saved-library reads both.
- Sync never writes into the vault. It skips `LOOT.md`, older generated summaries and private projections.

The shared interpreter, `brain.db` and `brain-config.json` in `~/.agents/cache/` belong to this contract too.

## Setup & Verification
- Unit tests: `python -m unittest discover -s scripts`. The folder must be named `brain`, because the spec test compares it with the skill name.
- After changing `brain_index.py`, also run the saved-library and visual-ref tests.
- Before deleting or renaming a script, search saved-library and visual-ref for imports of it, tests included. Saved-library tests can import modules that its running code does not.
- Before a release: `python scripts/secret_scan.py .` in a clean worktree.

## Recent checkpoints
- 4.0 turned the background memory system into an on-demand harvest skill adapted from hamgarian/loot-skill.
