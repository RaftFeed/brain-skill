# brain

An agent skill for saving things on purpose and finding them again. `/brain <topic>` searches your saved reels and your loot together. `/brain save` keeps a reel, a link or an important fact you picked. `/brain` reads the session, rates each finding, writes it to `LOOT.md` with a ready-to-paste draft, and stops.

Nothing runs in the background: no server, no hooks, no automatic recall. Lookups run only when you ask.

## Use

```
/brain                capture this session
/brain landing page animation   look it up in saved reels and loot
/brain save <reel url>    note why a reel matters in saved-library
/brain save "the ffmpeg fix"   save one fact or link
/brain --list         list past Claude Code, Codex and Antigravity sessions
/brain <file>         capture a past session
/brain review         refresh ratings, mark stale entries
/brain assess 3       research how rare finding 3 is
/brain ship 3         prepare finding 3 for publication, after your approval
```

Each finding names a `home:`, such as `AGENTS.md` or a test, and carries a draft for it. You decide which drafts are applied. High findings and facts you save yourself are also copied to a `LOOT.md` in your notes vault. Saving and finding reels needs the saved-library companion skill.

`LOOT.md` is kept out of commits through Git's local exclude file.

## Install

```bash
git clone https://github.com/RaftFeed/brain-skill ~/.agents/skills/brain
```

Link that folder into your agent's skills directory if it does not read `~/.agents/skills`. To enable vault copies, create `~/.agents/cache/brain-config.json`:

```json
{ "vault": "/path/to/vault/folder" }
```

## Scripts

Python 3.12+, standard library only.

| Script | Purpose |
|---|---|
| `transcript.py` | List and read past sessions with secrets redacted |
| `secret_scan.py` | Check a folder before publishing |
| `brain_index.py` | Index the vault for companion skills. Not used by `/brain` |

Test with `python -m unittest discover -s scripts`.

## Credits

The workflow is adapted from [hamgarian/loot-skill](https://github.com/hamgarian/loot-skill) (MIT). Version 3 was a background memory system and remains in the Git history.

## License

MIT
