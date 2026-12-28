# Assess & Public Shipping Pipeline (`brain`)

Usefulness and Rarity are independent: a common technique can be `high` usefulness, and an `epic` discovery might be niche. Never conflate them.

## 1. Assess Rarity (`/brain assess <note>`)
1. **Existence check:** Run real web searches for the closest public alternatives. Record the exact queries and top URLs found.
2. **Independent rater:** Launch a fresh subagent that has **never seen the original session**, passing only the note and search results. Ask it to rate Rarity and argue the strongest case for `common` first.
   - *Fallback (no subagents):* Explicitly write the strongest case for `common` before considering `rare` or `epic`.
3. **Rarity scale:**
   - **`common`**: Equivalent exists publicly, or not checked / no working proof.
   - **`rare`**: Real search found no equivalent (with links), OR a measured edge over the closest result, AND working proof.
   - **`epic`**: `rare` + measured edge over a named alternative + runs cleanly from a fresh clone.
4. Update the note's `rarity:` field and `## Evidence` with links and date.

## 2. Forge & Cold-Read (`/brain ship <note>`)
- **Skill:** If shipping as an Agent Skill, hand the note + search evidence to `/skill-factory` and let it handle testing, review, and release gating.
- **Repo / Gist / Post / Demo:**
  - If `common` is chosen anyway, frame it honestly as a **guide** (no "new/first/only" claims) and link the closest alternatives found.
  - **Cold-read pass:** Have a fresh agent (or reread as a stranger) strip AI slop, filler, and unverified claims. Match the user's natural voice.
  - Optional demo: screenshots or Remotion/GIF if visual.

## 3. Mandatory Security Check & Manifest Gate
1. Always run `python scripts/secret_scan.py <publish_folder>`.
2. If `gitleaks` is installed, also run `gitleaks dir <publish_folder>` (and `gitleaks git <publish_folder>` if git history exists). Without `gitleaks`, publish from a fresh `git init`.
3. Manually inspect for client names, private hostnames, personal data, or third-party license conflicts.
4. Present an **exact release manifest** (destination repo/platform, public/private visibility, file list, tagline) and wait for an explicit **`yes`**.
5. Do not save the destination URL to memory until publishing succeeded and the page opens.

## 4. Ship Channels (Use Available Tools, Never Auto-Post Socials)
- **GitHub Repo / Gist:** `gh repo create` / `gh gist create` with description and topics.
- **Blog Post:** dev.to / Hashnode as **draft** if token configured; otherwise export clean Markdown + import notes.
- **Launch Drafts (Show HN, X, Reddit):** For `epic` (or `rare` if asked), save drafts to a gitignored `launch/` folder. **Never auto-post.**
