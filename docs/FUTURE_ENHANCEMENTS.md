# Taisho — Future Enhancements

Decided during design brainstorming (2026-03-25). These are validated ideas to implement when the need arises.

---

## Enhancement 1: Task Hints from Taisho to Skill (Option C)

**What:** Taisho provides task hints to the `/repo-worker` skill based on its scan results, rather than the skill discovering everything itself.

**Why:** When Taisho has already run `gh issue list` and `npm test` during scanning, it can pass that context to the skill to save it from re-discovering the same information. Taisho makes the strategic cross-repo call ("HunterPath has 5 critical issues, percy-jackson-mod has 1 — weight HunterPath higher"), skill has final say since it has deeper codebase understanding.

**How:** Taisho writes a `.taisho-hint.json` alongside the dispatch, or passes context via the CLI prompt. Skill reads hint but can override.

**When:** When cross-repo prioritization becomes important (many repos competing for limited sessions).

---

## Enhancement 2: Tenshu Dashboard Integration

**What:** Taisho writes to the same `results.tsv` format that Tenshu already displays, giving free dashboard integration.

**How:** Point Tenshu's file watcher at Taisho's `results.tsv` and `state.json`. May need minor format alignment.

**When:** When visual monitoring across repos becomes more valuable than terminal output.

---

## Enhancement 3: Dedicated TUI (`taisho watch`)

**What:** A live-updating terminal UI using Python's `rich` or `textual` library showing active sessions, scores, queue, and history.

**How:** Add a `--watch` flag to taisho.py that renders a live table instead of scrolling log output.

**When:** When running Taisho in a dedicated terminal and wanting a more polished monitoring experience.

---

## Enhancement 4: Toryo as Pluggable Executor

**What:** Replace direct `claude --print` calls with `toryo run --task <spec> --cycles 1` for repos that have Toryo configured.

**Why:** Toryo provides ratcheting, Ralph Loop, delegation, and QA scoring out of the box. This moves quality control from the skill into a proven framework.

**How:** The executor interface is already pluggable. Add a `ToryoExecutor` that generates a spec YAML, drops it in the repo, and calls `toryo run`. Taisho config gets a per-repo `executor` field: `"claude"` (default) or `"toryo"`.

**When:** After Toryo has been tested and validated as working well.

---

## Enhancement 5: Modular Python Package (Approach 2)

**What:** Refactor taisho.py into a proper Python package with separate modules:
- `taisho/scanner.py` — Repo discovery + GitHub issue checking
- `taisho/dispatcher.py` — Process spawning + session management
- `taisho/monitor.py` — Process watching, result collection
- `taisho/notifier.py` — ntfy/Discord notifications
- `taisho/config.py` — Config loading + validation

**Why:** Cleaner to maintain, easier to add features, testable modules.

**When:** When taisho.py grows past ~500 lines or when adding complex features like the TUI or Toryo integration.

---

## Enhancement 6: LLM-Based Prioritization

**What:** Use a local model (qwen3.5:27b via Ollama) to score and rank tasks when there are multiple competing repos with work available.

**How:** After rule-based scan finds candidates, send a summary to the local LLM: "Here are 15 repos with work. Rank them by impact and urgency." Use the response to reorder the dispatch queue.

**When:** When rule-based ranking (round-robin + priority overrides) isn't smart enough — likely when managing 20+ active repos.

---

## Enhancement 7: Auto-Push with PR Creation

**What:** After a session completes with score >= threshold, automatically push the branch and create a draft PR.

**How:** Add a `auto_push` config option (default false). When enabled, the skill creates a branch, pushes, and runs `gh pr create --draft`. Taisho logs the PR URL.

**When:** When Jesse trusts the system enough to have it create PRs for review rather than just local commits.

---

## Enhancement 8: Cross-Repo Knowledge Sharing

**What:** Lessons learned in one repo (e.g., "this project uses Vitest not Jest") are shared so the skill doesn't re-discover them each session.

**How:** A shared knowledge file (`~/.taisho/repo-knowledge.json`) with per-repo facts. The skill reads it during ORIENT and writes new discoveries during REPORT.

**When:** When the same repos are being worked on repeatedly and the skill keeps re-learning the same things.

---

## Enhancement 9: Systemd Service

**What:** Run Taisho as a systemd user service so it survives terminal closure and auto-starts on boot.

**How:** Create `~/.config/systemd/user/taisho.service` pointing to taisho.py. Enable with `systemctl --user enable taisho`.

**When:** When Taisho is stable enough to run fully unattended.

---

## Enhancement 10: Discord Notifications (Rich)

**What:** Instead of simple text notifications via ntfy, send rich Discord embeds with repo name, tasks completed, scores, and links to commits/PRs.

**How:** Use Discord webhook API with embedded message format. Borrow from the discord-cc-bridge project patterns.

**When:** When monitoring from phone/Discord is preferred over ntfy.

---

## Enhancement 11: Cross-Repo Knowledge Sharing via Repo Profiles

**What:** A shared knowledge file (`~/.taisho/repo-profiles.json`) where the skill records per-repo facts (test framework, language, build tool, common patterns) so it doesn't re-discover them each session.

**How:** Skill reads profiles during ORIENT, writes new discoveries during REPORT.

**When:** When the same repos are being worked on repeatedly and startup time matters.

---

## Enhancement 12: GitHub Issue Scanning in Taisho SCAN Phase

**What:** Have Taisho run `gh issue list` and `gh repo list --json` during SCAN to provide issue counts and metadata for smarter cross-repo ranking.

**Why:** Currently Taisho only knows about repo existence and timestamps. With issue data, it could prioritize repos with many open issues over repos with none.

**How:** Add GitHub API calls to SCAN phase. Pass issue summary to skill via `.taisho-hint.json` (combines with Enhancement 1).

**When:** When rule-based ranking (round-robin + priority overrides) isn't producing good enough dispatch decisions.
