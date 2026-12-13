# brain

Self-evolving personal knowledge brain and session-loot pipeline for AI coding agents (`agentskills.io` compliant, v2.1).

Most session learnings die in chat logs. `brain` closes the loop:

1. **Recall (`/brain recall <query>`)** — Skim `HOT_MEMORY.md` (<=2 KB startup snapshot) or query SQLite FTS5 + trigram substring matching + Ebbinghaus recency decay + optional `@tobilu/qmd` RRF hybrid search (`--hybrid`).
2. **Capture (`/brain` / semi-auto)** — Apply the counterfactual durable bar, scan both Friction (`## What Didn't Work`) and What Went Right, save with `retire_when` + automatic deduplication, and add bidirectional `[[wikilinks]]` via `brain_index.py link --apply`.
3. **Scan (`/brain scan`)** — Mine past Claude Code, Codex, and Antigravity `.jsonl` transcripts with 0-token `urls --summary`, `friction` (EN+ID user corrections, tool error clusters, repeated prompts), `grep`, and `--chunk` reading with secret redaction.
4. **Evolve (`/brain evolve`)** — Merge duplicates, retire expired `retire_when` notes, and escalate recurring problems (**Repeat Moves Up**) into permanent rules, skills, or automated test/lint checks.
5. **Assess & Ship (`/brain assess`, `/brain ship`)** — Rate **Usefulness** separately from **Rarity** (via web existence checks + independent subagent rater), run a cold-read anti-slop pass, scan for secrets, and publish only after explicit manifest approval.

## Requirements

- Python 3.12+ (pure standard library — zero external pip dependencies)
- Optional: `@tobilu/qmd` (`--hybrid` semantic RRF), `gh` CLI (repo/gist shipping), `gitleaks` (git-history secret scan)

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

`brain` combines ideas from several open-source tools and memory papers:

- [`thedotmack/claude-mem`](https://github.com/thedotmack/claude-mem) — automatic background capture & progressive context injection.
- [`EveryInc/compound-engineering-plugin`](https://github.com/EveryInc/compound-engineering-plugin) — counterfactual durable bar, `retire_when`, and Repeat Moves Up.
- [`lufox-digital/retro-skill`](https://github.com/lufox-digital/retro-skill) — deterministic mechanical friction detector & dual friction/wins scan.
- [`hamgarian/loot-skill`](https://github.com/hamgarian/loot-skill) — past-transcript scanning, separate Usefulness/Rarity rating, secret scan, and gated public shipping.
- [`NousResearch/hermes-agent`](https://github.com/NousResearch/hermes-agent) & [`tobi/qmd`](https://github.com/tobi/qmd) — bounded `HOT_MEMORY.md`, trigram FTS5, and optional local RRF hybrid search.

## License

MIT
