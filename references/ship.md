# Assess and ship

Usefulness and rarity are separate. A common technique can be highly useful, and a rare one can be useless here.

## Assess

1. Search the web for what the finding does, as a stranger would phrase it. Record the queries and the closest results with links.
2. Give a fresh subagent only the finding and the search results. Ask it to argue for `common` first, then rate. Without subagents, write the strongest case for `common` yourself before rating.
3. Append `- assessed #<n>: <rarity>, <reason>, <links>` under today's date in `LOOT.md`.

| Rarity | Needs |
|---|---|
| common | An equivalent exists, or nothing was checked, or there is no proof it works |
| rare | A real search found no equivalent, or a measured edge over the closest result, plus proof it works |
| epic | Rare, a measured edge over a named alternative, and it runs from a clean clone |

Ties round down. Expect nearly everything to be common.

## Prepare

Build in a new folder outside the current repository's history.

- Remove project names, hardcoded paths, client details and dead code. Run it from a clean copy using its own README.
- Hand skills to `/skill-factory`.
- Present a common finding as a guide. Link the closest alternatives and make no "new" or "first" claims.
- Let a fresh reader check the text for filler and unsupported claims.

## Check

1. Run `python scripts/secret_scan.py <folder>`, plus `gitleaks dir <folder>` when installed. Fix every finding.
2. Never push existing Git history that gitleaks has not scanned. Otherwise start from a fresh `git init`.
3. Read every file for client names, private hosts, personal data and third-party licenses.
4. Show the exact manifest: destination, public or private, file list and tagline. Wait for a clear yes. It covers that manifest only.

## Publish

- Repository or gist: `gh repo create` or `gh gist create`, with description and topics.
- Blog post: a draft on dev.to or Hashnode when a token is already configured, otherwise a Markdown file.
- Social posts: drafts only. Never post them.

Never ask for or store credentials. If a tool is not signed in, give the user the command. Finish with the links and whatever is left for the user.
