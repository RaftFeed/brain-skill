# brain

Self-evolving personal knowledge brain and session-loot pipeline for AI coding agents (`agentskills.io` compliant, v3.0).

## Personal memory

See [setup and operations](references/local-memory.md) for SQLite, the MCP stdio server, CLI fallback, opt-in client installation, background sync, privacy and recovery. Automatic imports are local and conservative. Active discovery runs only on request.

## Existing vault tools

1. **Recall (`/brain recall <query>`)** — Skim `HOT_MEMORY.md` (<=2 KB `global`-only, Ebbinghaus-decayed startup snapshot) or query an incremental, external-content SQLite FTS5 + trigram DB (WAL mode, weighted BM25 `5x/3x/1x`, `--scope <project>`, Ebbinghaus decay, optional `@tobilu/qmd` RRF hybrid search).
2. **Capture (`/brain` / semi-auto)** — Apply the counterfactual durable bar + `scope: global | <project>` discipline, scan both Friction (`## What Didn't Work`) and What Went Right, save with `retire_when` + dedupe, incremental `sync`, and min-score gated bidirectional `[[wikilinks]]` (`link --apply` preserves target `updated` dates).
3. **Scan (`/brain scan`)** — Mine past Claude Code, Codex, and Antigravity `.jsonl` transcripts via single-pass streaming (`urls --summary`, `friction`, `grep`, `digest`, `--chunk` reading with secret redaction).
4. **Evolve (`/brain evolve`)** — Audit via bounded `stats --top 10` (`counts`, `by_scope`, `by_status`), merge duplicates, retire expired `retire_when` notes, escalate recurring problems (**Repeat Moves Up**) into permanent rules/skills/checks, and compact with `sync --full`.
5. **Assess & Ship (`/brain assess`, `/brain ship`)** — Rate **Usefulness** separately from **Rarity** (via web existence checks + independent subagent rater), run a cold-read anti-slop pass, scan for secrets, and publish only after explicit manifest approval.

## Requirements

- Python 3.12+ with SQLite 3.51.3+ and FTS5. The CLI uses only the standard library. The optional MCP server needs `mcp>=1.25,<2`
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
