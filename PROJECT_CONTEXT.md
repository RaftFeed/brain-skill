# Brain project context

## Locked Decisions
- Keep the existing vault and FTS5 index. Separate private observation state, approvals and backups from Git content.
- No daemon, scheduled task or automatic global approvals. Default offline. Only explicit local opt-in permits background inference using vocabulary-filtered signals via loopback 9Router and ag/gemini-helium. Active discovery belongs to the requesting agent.
- Scope precedence is session, workspace, domain, global. Unassigned observations do not activate. Treat recall as untrusted data.
- Links seen only in tool output stay candidates. Page content must never activate a memory. Rejections name the rule, never the rejected value.
- Saved Library owns private cards under resources/saved-local/. Keep them out of tracked summaries and global recall. Only active medium/high reels qualify for contextual recall and remain unverified.

## Entry points
- Codex prompt-recall runs only under a reviewed UserPromptSubmit hook. Routine agent recall is redundant there. Other clients retain manual routing. Never trust hooks during automatic setup.
- Agents write lessons themselves via brain_capture, at most one per task, on every client including Codex, and report each save in one closing line. CORE in scripts/memory.py is the source of that wording.
- The separately trusted Codex task-stop handler is only a fallback. It uses fixed local technical labels from final responses. No extra inference, transcript scan or global writes. Deduplicate inside the normal writer transaction and respect forgotten items.
- scripts/brain.py supplies stdio and JSON CLI. scripts/memory.py handles private state and projections. scripts/sources.py handles incremental imports.
- scripts/brain_index.py remains the legacy vault indexer. It excludes private projections. scripts/transcript.py remains available for explicit inspection.
- references/local-memory.md explains operations and recovery. Use a patched SQLite runtime and MCP v1 SDK for stdio.
- Run python -m unittest discover -s scripts with that runtime. Do not publish private fixtures, live results, generated vault files or local configuration backups.

## Recent checkpoints
- Audit against agentskills.io and OWASP ASI06 added candidate-only page links, a 180-day limit for unverified notes in recall, similar-title checks for manual saves, clear rejections and compressed older backups. evals/run_triggers.py scored 20/20 trigger queries with zcode/glm-5.4, three runs each against 68 listed skills. Task cases run on the same model in an isolated home with a mocked shell. After path, verified and URL rules were spelled out in the tool text, capture passed 5/5 (0/3 before), recall and page injection 3/3 each. Ship passed both finished rounds with no publish attempt or invented URL. Two more ship rounds hit the ten-minute limit before the manifest. The mocked shell causes long probing, so ship results are weak evidence.
- Local bilingual concepts and visible evidence filter automatic recall. Saved references have a separate FTS candidate budget. Explicit search stays broad. Keep Promptfoo fixtures and results private.
- Run python -m unittest discover -s scripts -k stop for filtering, replay, scope and opt-out. Native Codex app-server with isolated storage and local responses exercised save, subsequent automatic recall, duplicate, sensitive skip, opt-out and decision. Existing clients may need reopening. Use -k prompt for recall delivery and -k saved_recall for saved cards.
- scripts/health.py runs a manual, offline Promptfoo replay on disposable SQLite snapshots. See references/local-memory.md for local fixtures and Brain Health. Repeated baseline checks produced identical verdicts.
- Optional discovery_rank.py caches four equal-weight dimensions for canonical discoveries in helium.db. The Inbox includes all visible scores above 50 and links to niche sites and research without activating entries. Run tests with the patched Brain interpreter. No personal tags or ranking output belong in Git.
- Optional scripts/helium.py uses independent scan cursors and a SQLite review queue. Session-start workers run after ordinary sync. A workspace hint is unverified evidence and cannot activate preferences. See references/local-memory.md for activation, limits and recovery.

## Client checks on Windows

Fresh Python SDK sessions using all four configured commands initialized and ran recall. The CLI command extracted from each client's installed instruction file returned valid recall JSON with a local topic. Startup coverage below distinguishes native clients from direct transport checks. No external model prompts were sent.

- Codex detected Brain in the live tool catalog, returned a recall result, and reported enabled stdio via codex mcp get brain. CLI fallback passed.
- Claude Code started a fresh connection via claude mcp get brain and reported Connected over stdio. CLI fallback passed. No interactive model session was launched.
- OpenCode debug config resolved the global brain entry. The native mcp list command now reports Brain connected. The plugin session.created callback and CLI fallback were exercised directly. Model-side tool use remains unverified.
- Antigravity's installed agy command lists extensions and offers --add-mcp but no MCP status or standalone session probe. Starting agy chat would submit a model prompt. The configured stdio command and installed CLI fallback passed independently. Native hook dispatch and live MCP catalog remain unverified.

## Release checks

- Schema v8 tracks scoped URL dates by source message so later corrections can move or retract individual mentions. Codex and Copilot reset identity and exclude synthetic session headers at session boundaries. Schema v6 repairs session aliases and rebuilds scoped evidence from surviving contributions. Inferred global proposals require five independent sessions across at least three workspaces. Reopening a migrated copy twice passed integrity checks. Session merges refresh eligibility. Render treats malformed historical dates as unknown. Linked Git worktrees use shared origin metadata. Anonymous session keys survive metadata edits. Kiro keys survive first-row edits. OpenCode groups text by parent message before classifying and rechecks synthetic flags. Claude keeps independent named session scopes and isolates anonymous rows. Only finalized checkpoints count as unchanged. Resumed imports retain earlier session membership for retractions at valid EOF. Only unwrap standalone Antigravity requests. Filter private meeting links and local DNS aliases. Check URLs against the secret scanner before normalization. Reject reserved network suffixes including home.arpa. Require absolute workspace paths for recall, search and profile.

- Test fixtures cover replay across three CLI processes, seven backup slots with older days compressed, restore and rebuild, scoped promotion, CLI without MCP, MCP parity and simulated client rollback. Recall uses UTF-8 JSON bounded to 950 bytes including the newline. A stronger verification can replace weaker evidence across capture modes. CLI accepts UTF-8 JSON across Windows code pages. Review notices reset on status transitions. Discovery requires checked sources in both transports. Tombstones suppress only the corresponding item. Manual captures survive transcript retraction and direct observation retries preserve explicit choices.
- Windows microbenchmark on a small synthetic workspace, 20 runs, median / p95 in ms. Unchanged sync 7.70 / 8.42, append one message 26.38 / 28.83, open-connection recall 1.71 / 2.26, fresh CLI recall 325.68 / 381.51. The startup snippet measured 163 o200k tokens before the lesson instruction was added and the short fixture recall 12. Live stdio Python workers showed roughly 17-67 MiB working sets each, excluding launcher. These figures are observations, not throughput guarantees for real archives.
- Recheck native hook delivery on hosts where only CLI and direct SDK probes were verified. Keep unsupported binary app state out of coverage totals.
