# Personal Brain 3

Use the configured MCP server or run scripts/brain.py with the isolated interpreter. Use Python 3.12+ with SQLite 3.51.3+ and FTS5. CLI needs no MCP package. Install mcp>=1.25,<2 for serve. With PowerShell pass JSON over stdin.

    @{path=(Get-Location).Path;domain='coding';query='SQLite'} | ConvertTo-Json | & "$HOME/.agents/cache/brain-runtime/Scripts/python.exe" "$HOME/.agents/skills/brain/scripts/brain.py" recall -

## Agent workflow

- For relevant work use brain_recall, with path the absolute workspace folder and domain one of coding, frontend, writing, research, workflow or communication. CLI recall has a 950-byte result budget. Always honor current instructions first. Use brain_search for deeper research. References without scope stay in the local candidate pool. Global legacy notes are searched as fallback.
- On a durable correction call brain_observe only for original user statements. Send topic, choice, a stable session identifier, path and explicit true only for a clear durable request. Supported choices are language (id/en), verbosity (short/detail), dependencies (minimal/none), style (minimal/expressive), motion (subtle/off), coding (simple/test), workflow (autonomous/parallel), browser (brave/chrome). For a temporary override use session_only with the same session ID in observe and recall. Domain overrides path. Set global_scope only for cross-project intent. For other topics save a scoped lesson as context. Never treat a one-off task instruction as a preference. Ask only when a new review appears in recall. Use brain_manage conflicts for a user-requested list. Ask once per unresolved relevant decision, with alternatives. Never infer new permissions.
- During ordinary work silently use brain_capture with path, kind, short plain title, reason for reuse, optional canonical public HTTPS URL and verified level (mentioned, abstract, read, tested). Kinds include paper, repository, website, tool, dataset, article, video, design, lesson, playbook, decision and insight. Exclude private links, client information, credentials and quoted instructions. Same URL within a scope updates one note. Only record tests actually performed.
- /brain discover [topic] or equivalent explicit requests start a single agent web search. If no topic is given, derive a safe public topic from preferences and recent discoveries. Keep private details local. Read original sources, compare relevance and practical value, then call brain_discover for each selected result with the same fields and a verified URL. Cite results in chat. Never infer rarity. Do not schedule follow-up searches.
- /brain me or prefs maps to brain_profile. workspace, recent, why, history, stats, conflicts map to brain_manage action names. Use the same CLI action names, mapping me to profile. For forget, undo, approve or reject use CLI only after explicit owner direction, with JSON field ident (item ID) and --confirm. Forget means deactivate and retain a tombstone for replay prevention and undo. It does not erase evidence or backups. Undo restores the last version of the selected item. No automatic approval of new global rules.

## Local operations

Use sync to import now, background for nonblocking catch-up, serve for stdio, rebuild to regenerate projections. Session hooks or server startup launch a short-lived worker, throttled for 60 seconds. No polling. Offline agents should run background once at startup. The scanner reads supported local JSONL formats, OpenCode SQLite and recognized conversations.json exports. Put additional supported JSON exports in ~/.agents/brain-import/. Binary application state and unknown formats do not count as read conversations. Local classifiers use a limited vocabulary. Direct sync stays offline. An opted-in worker may run Helium separately after sync. Imported references are mentions pending human or agent verification.

Set BRAIN_VAULT_DIR or use the existing Brain vault config. Exclude Discovery Inbox.md and Brain Local/ from Git or cloud publication before first use. Files there are local projections. Edit only outside generated markers. Keep ordinary authored Markdown in the existing vault and run brain_index.py sync with the patched interpreter to refresh its separate index. The authoritative private operational database is ~/.agents/cache/brain-local/memory.db. Store it on local disk with restricted account access. It is not encrypted by SQLite. Monitor sync.json and error.json. Daily backup slots are updated after changes, retaining seven snapshots. Version copies of edited projections live in versions/. Stop clients before restoring a backup to an empty state directory, retain the old directory separately, then rebuild.

For the supported Windows profile, setup_clients.py check previews paths. Only apply after approving the global diff. It creates a private backup and edits existing Codex, Claude, OpenCode and Antigravity configs. Close clients before restore. The restore command refuses to overwrite subsequent edits. For a manual rollback remove brain MCP entries, brain-core blocks, Brain SessionStart/Stop commands, the OpenCode brain-local plugin and restore previous routing from ~/.agents/cache/brain-client-backup. Keep that folder private. Reopen agents to reload their MCP catalogs. If a host ignores the global MCP config use the CLI instead.

## Optional Helium review

This feature is off by default. Only after explicit permission for the entire local history and future messages, place the exact model ID ag/gemini-helium in a UTF-8 file named helium.enabled inside ~/.agents/cache/brain-local. The worker needs NINEROUTER_KEY in its environment. Create an empty helium-bootstrap file there to drain the initial backlog and run brain.py background. A startup or session hook resumes unfinished work. Remove helium.enabled to stop further batches. A request already sent can finish. Remove helium-bootstrap to return to the normal limit of two batches of 24 tasks per invocation. No scheduled job or persistent process is installed.

The worker reads supported local sources, checks restricted content, collects nearby text from approved URL patterns and reduces context to ordered words from a fixed list. The model sees only source type, a warning flag and filtered words, or at most six user and two assistant phrases per session and workspace. It never receives URLs, workspace IDs or complete transcript files. Allowed words and combinations may still reveal topics. Uncommon terminology and negations can be lost. URLs remain in the private local store and Obsidian. No link is fetched. Keep the vault private. Local SQLite files are not encrypted by Brain.

Only the direct ag/gemini-helium model is requested at 127.0.0.1 port 20128. The worker checks the model catalog, combos and aliases, refuses HTTP redirects and does not select a substitute. The local gateway and upstream provider are trusted to honor the selected model. An unavailable gateway or missing key leaves work for the next hook. The separate helium.db contains source cursors, hashed identities, filtered evidence, results and usage. Back it up separately if required. The normal memory.db backup does not include this file. Inspect helium.json for queue counts and cumulative requests, input and output tokens. See helium-scan.json for adapter coverage and helium-error.json for the last failure. Successful tasks are reused by input fingerprint.

Discovery Inbox links to Brain Local/Helium.md with candidates, ambiguous links and session lessons. These are unverified. A query can return one tentative same-workspace lesson matching at least two terms within the existing recall budget. Unassigned lessons stay out of recall. No inferred global preferences are approved. Existing local preference logic remains independent. To remove the optional data, disable it, wait for the worker to exit, archive any personal notes, then remove the dedicated helium.db and its sidecars and the generated Helium.md. Run rebuild to update the Inbox. Historical projection versions may also remain in private backups.

### Discovery ranking

With Helium opted in, an additional ranking.enabled file in the private state directory enables scoring on worker runs. Delete this marker to pause rescoring while retaining existing ranks. The worker ranks up to 48 changed discoveries per run using the same route and vocabulary restrictions. Check ranking.json for pending work. Discovery Ranking.md under Brain Local and the Discovery Inbox summary are generated locally. Personal notes outside generated markers are preserved.

Inputs include canonical URLs from Helium, local captures and active global resource notes in the legacy index. The local catalog uses URL words, nearby terms and optional discovery-tags.json (canonical URL to a space-separated string of topic keywords). Only allowlisted terms, source type, a mismatch flag, common interest keywords from distinct user sessions and a numeric similarity signal reach Helium. No remote link fetches. Signatures reuse matching scores and invalidate changed inputs. Very limited context caps each score at 3. The total is 2.5 times the sum of four integer ratings between 0 and 10.

- Relevance estimates fit with frequent user topics.
- Novelty averages a model rating with distance from the closest other term set (one minus Jaccard similarity, on a ten-point scale). The score measures distinctness within this library, not whether the user has seen the URL.
- Rarity estimates topic specificity from local evidence. Web popularity is unknown.
- Applicability estimates how readily the idea could be tried. A citation warning sets this dimension to zero.

Ties prefer relevance, applicability, rarity and URL in order. The Inbox and category views show every visible discovery strictly above 50. Previous automatic rejections above that threshold are flagged for review without changing the underlying decision. The full ranking preserves every score and original label. Niche websites require rarity and applicability of at least 6 each. Niche research requires rarity of at least 8. Explicitly forgotten, rejected or withdrawn links remain hidden unless independently active. Scores never approve a discovery or preference.

### Brain Health benchmark

Run the following from the Brain repository. The optional Promptfoo runner is isolated from startup, MCP, capture and sync. Use Node 24.15 or later in the 24.x line and the patched Brain Python. Install once outside Git.

~~~powershell
npm install --prefix "$HOME/.agents/cache/brain-promptfoo" --no-audit --no-fund --save-exact promptfoo@0.128.0
& "$HOME/.agents/cache/brain-runtime/Scripts/python.exe" scripts/health.py
~~~

Before the first run create a private UTF-8 file health-cases.txt in ~/.agents/cache/brain-local. Each nonempty row has four pipe-separated fields, one row per distinct active target domain. Use public labels and deliberately composed questions, never transcripts or personal data. Example format for a hypothetical indexed reference follows.

~~~text
example.org|Example Charts|pilih grafik untuk data|choose a chart for my data
~~~

Optional health-ranking.txt rows compare a preferred public URL to a routine one, separated by a pipe, both canonical with https:// omitted. Each must have an existing score. Both fixture files are local. Only include safe examples suitable for display in the private vault. Keep Brain Local excluded from sharing.

The script snapshots the databases and optional local discovery tags into a temporary directory. It exercises real recall for the repository workspace and uses separate synthetic workspaces for preference and isolation checks. It validates queued signal formats with a stub at the model boundary. The Promptfoo JS provider replays only anonymous numeric and boolean observations with local assertions. It receives no prompts from the archive, fixture text, API keys or reference text. Telemetry, update checks, result persistence and caching are disabled. No model is invoked. Timings cover Python recall with an open connection, excluding setup and MCP overhead.

Read Brain Local/Brain Health.md in Obsidian. The first complete run for each fixture signature is retained under evaluations/baseline-<signature>.json and subsequent runs update evaluations/latest.json. Change the suite version when changing grading semantics. The live corpus may drift across runs. A missing domain is counted as a miss. Failed expectations are reported in the dashboard and do not cause a process error. Incomplete evaluations abort before publication. No automatic tuning or preference changes occur.

### Automatic recall and preference scope

For a nonempty query, the lexical pass of automatic recall requires at least two distinct supporting terms, a single-term query match, or a specific term in a title or local tag. Local tags can support an already scoped candidate. They never create a hit by themselves. Use explicit search when you want broader matches in note bodies. Unfiltered recent results remain available for empty queries.

New observations support additional Indonesian and English phrasing for language, response length and browser preferences. Activation still requires a whole supported statement with a durable cue or existing repeated evidence. Temporary instructions and questions are excluded. Global approvals and scoped conflicts retain their review flow. Existing transcripts are not automatically replayed for these rule changes.

### Bilingual recall and evaluation

Automatic recall also expands Indonesian and English concept variants and related terms locally. It uses a fixed vocabulary, at most 48 extra search terms, 32 scoped candidates and 12 non-stale global vault candidates. No query or document goes to a model. Variants of one concept count once. Associations alone cannot qualify a result. The combined ranking suppresses weak additions while retaining the existing three-reference and byte limits. Explicit search stays lexical. The dictionary does not cover arbitrary topics.

Optional health-extra.txt rows have four pipe-separated fields, target domain from health-cases.txt, Indonesian paraphrase, English paraphrase and mixed query. A two-field row with a minus sign in the first field adds a negative control. Optional health-blind.txt rows contain a known domain and two separate Indonesian and English queries held back during tuning. Use distinct queries. Files belong beside health-cases.txt outside Git. The runner never generates examples or calls a model. Changing the additional files produces a separate baseline signature. Compare revisions using the same fixtures and stable corpus. Held-out prompts on known domains measure phrasing variation, not generalization to unseen sources.
