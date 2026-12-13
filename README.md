# brain

Self-evolving personal knowledge brain and session-loot pipeline for AI coding agents (`agentskills.io` compliant).

Most session learnings die in chat logs. `brain` closes the loop:

1. **Recall (`/brain recall <query>`)** — Search your local Markdown vault via SQLite FTS5 *before* starting research or debugging.
2. **Capture (`/brain` / semi-auto)** — Save high-signal websites, tools, playbooks, user corrections, and architecture decisions with evidence and automatic deduplication.
3. **Scan (`/brain scan`)** — Parse past Claude Code, Codex, and Antigravity `.jsonl` transcripts with automatic secret redaction.
4. **Evolve (`/brain evolve`)** — Merge duplicates, mark stale notes, and graduate repeated lessons (`seen_count >= 2` or `high`) into permanent rules or skills.
5. **Assess & Ship (`/brain assess`, `/brain ship`)** — Rate **Usefulness** separately from **Rarity** (via web existence checks + independent subagent rater), run a cold-read anti-slop pass, scan for secrets, and publish only after explicit manifest approval.

## Requirements

- Python 3.12+ (pure standard library — zero external pip dependencies)
- Optional: `gh` CLI (for repo/gist shipping), `gitleaks` (extra git-history secret scan)

## Install

Clone into your global skills directory (or symlink/junction to `.claude/skills` and `.kiro/skills`):

```bash
git clone https://github.com/RaftFeed/brain-skill ~/.agents/skills/brain
python ~/.agents/skills/brain/scripts/brain_index.py init
python ~/.agents/skills/brain/scripts/brain_index.py sync
```

### Pointing to an Obsidian Vault

By default, `brain_index.py` stores notes in `~/.agents/brain` and the FTS5 cache in `~/.agents/cache/brain.db` (outside your vault so Git repos stay free of binary `.db` files).

To use an Obsidian vault folder (e.g. `MyVault/AI-Brain`), either set `BRAIN_VAULT_DIR` or create `~/.agents/cache/brain-config.json`:

```json
{
  "vault": "/path/to/your/ObsidianVault/AI-Brain"
}
```

## How It Compares

`brain` combines ideas from several open-source tools (none of which cover the full loop alone):

- [`thedotmack/claude-mem`](https://github.com/thedotmack/claude-mem) — automatic background capture & context injection.
- [`EveryInc/compound-engineering-plugin`](https://github.com/EveryInc/compound-engineering-plugin) — disciplined `docs/solutions/` compounding inside a repo.
- [`hamgarian/loot-skill`](https://github.com/hamgarian/loot-skill) — past-transcript scanning, separate Usefulness/Rarity rating, secret scan, and gated public shipping.
- [`NousResearch/hermes-agent`](https://github.com/NousResearch/hermes-agent) — self-evolving memory loop.

## License

MIT
