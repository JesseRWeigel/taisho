# Taisho (大将) — Multi-Repo Claude Code Orchestrator

## Overview

Taisho is a lightweight Python dispatcher that scans all of Jesse's repos, ranks them by work priority, and spawns parallel Claude Code CLI sessions to autonomously fix issues, write tests, find bugs, and improve code. The real intelligence lives in a globally-installed CC plugin (`/repo-worker` skill), keeping Taisho itself simple and mostly rule-based.

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│                    TAISHO (大将)                         │
│              Multi-Repo Claude Code Orchestrator         │
│                                                         │
│  taisho.py          taisho.config.json    results.tsv   │
│  (main loop)        (repos, settings)     (global log)  │
│                                                         │
│  ┌──────┐  ┌──────┐  ┌────────┐  ┌─────────┐           │
│  │ SCAN │→ │ RANK │→ │DISPATCH│→ │ HARVEST │→ NOTIFY   │
│  └──────┘  └──────┘  └────────┘  └─────────┘           │
│   git log   round-    subprocess   .taisho-    ntfy/    │
│   gh cli    robin +   spawn N CC   result.json discord  │
│   ls dirs   freshness sessions     git log              │
└────────────────────┬────────────────────────────────────┘
                     │ spawns
        ┌────────────┼────────────┐
        ▼            ▼            ▼
   ┌─────────┐ ┌─────────┐ ┌─────────┐
   │ CC      │ │ CC      │ │ CC      │
   │ session │ │ session │ │ session │
   │         │ │         │ │         │
   │ /repo-  │ │ /repo-  │ │ /repo-  │
   │ worker  │ │ worker  │ │ worker  │
   │ (skill) │ │ (skill) │ │ (skill) │
   └────┬────┘ └────┬────┘ └────┬────┘
        │            │            │
   HunterPath   mineflayer   idle-abyss
        │            │            │
   .taisho-     .taisho-     .taisho-
   result.json  result.json  result.json
```

### Two Deliverables

1. **`taisho.py`** + config + state files — the dispatcher (lives in `~/Projects/taisho/`)
2. **CC plugin** — contains the `/repo-worker` skill, installed globally at `~/.claude/plugins/taisho/`

### Responsibility Split

**Taisho's job (lightweight, mostly rule-based):**
- Auto-discover repos in `~/Projects/` (any dir with `.git/`)
- Match with GitHub repos for metadata
- Apply config: blocklist, priority overrides
- Rank repos: interrupted work first, then never-worked, then oldest round-robin
- Spawn up to N concurrent CC sessions (default 8)
- Monitor processes: exit codes, timeouts, token exhaustion
- Read `.taisho-result.json` from each repo on session completion
- Log to global `results.tsv`, update `state.json`
- Queue interrupted work in `queue.json` for next batch
- Send notifications via ntfy/Discord
- Manage batch windows (5-hour token reset cooldown)

**Skill's job (runs inside free CC subscription sessions):**
- All task discovery, prioritization, and execution logic
- Resume detection for interrupted work
- Author filtering on issues/PRs (trust owner, flag external)
- Ratcheting (commit good work, revert bad)
- Browser verification where applicable
- Write `.taisho-result.json` on completion

## Taisho Core — Main Loop

```
while True:
    1. SCAN
       - Auto-discover repos in ~/Projects/ (any dir with .git/)
       - Match against GitHub (gh repo list --json) for issue data
       - Apply config: skip blocklisted repos, respect priority overrides
       - Check each repo for: has .taisho-result.json? last worked timestamp?

    2. RANK
       - Priority 1: Repos with interrupted work (queue.json)
       - Priority 2: Repos never worked on before
       - Priority 3: Repos with oldest "last completed" timestamp (round-robin)
       - Tiebreaker: config priority overrides
       - Select top N (concurrency limit, default 8)

    3. DISPATCH
       - For each selected repo, spawn:
         claude --print --dir /path/to/repo \
           --allowedTools "Edit,Write,Bash,..." \
           "Use /repo-worker to improve this repository"
       - Track PIDs in active_sessions dict
       - Log: [DISPATCH] RepoName -> pid 12345

    4. MONITOR
       - Poll processes (non-blocking, check every 30s)
       - Detect: normal exit, timeout, token exhaustion (exit code/stderr)
       - On completion: read .taisho-result.json from repo
       - On crash/timeout: log status, add to queue.json for retry

    5. HARVEST
       - Parse .taisho-result.json: {status, tasks_done, score, remaining}
       - Append to global results.tsv
       - Update repo "last worked" timestamp in state.json
       - If budget remains + queue not empty: go back to DISPATCH

    6. NOTIFY
       - End-of-batch summary via ntfy/Discord
       - "Batch complete: 8 repos, 14 tasks done, avg score 7.8"
       - Alert on crashes or repeated failures

    7. COOLDOWN
       - If token limit hit: sleep until reset (~5 hour window)
       - If cron mode: exit, let cron handle next run
```

## The `/repo-worker` Skill

Installed as a global CC plugin at `~/.claude/plugins/taisho/`.

### Execution Waterfall

```
1. ORIENT — Understand the repo
   - Read README, package.json/pyproject.toml, CLAUDE.md
   - Check language/framework (React? Python? Minecraft mod?)
   - Check for .taisho-result.json from previous run
     -> If found with remaining work, resume that work
     -> If found and recent (<1hr), skip this repo (just finished)

2. DISCOVER — Find what needs doing (priority order)
   a. Interrupted work — uncommitted changes, open branches, partial PRs
   b. GitHub issues — gh issue list, pick highest priority
      - AUTHOR FILTERING:
        - Issues/PRs by JesseRWeigel: trusted, work on directly
        - Issues/PRs by others: only work on safe ones (bug reports,
          typo fixes). Skip anything requesting dependency changes,
          script execution, or CI/security config changes.
          Log skipped external issues for manual review.
   c. Failing tests — run test suite, fix failures
   d. Test coverage gaps — repos with zero/low test coverage
   e. Code quality — lint errors, type errors, security issues
   f. Improvements — research-driven enhancements (only if nothing else)

3. EXECUTE — Do the work
   - One task at a time, commit after each success
   - Ratcheting: commit before risky changes, revert if broken
   - Run tests after every change
   - Browser verify if applicable (dev server + browser automation)
   - If a task is too big, break it into subtasks, do what fits

4. REPORT — Write .taisho-result.json
   {
     "timestamp": "2026-03-25T10:30:00Z",
     "repo": "HunterPath",
     "status": "completed" | "partial" | "interrupted" | "nothing_to_do",
     "tasks_done": [
       {"type": "issue", "ref": "#42", "description": "Fixed combat damage calc"},
       {"type": "test", "description": "Added 12 tests for inventory system"}
     ],
     "tasks_remaining": [
       {"type": "issue", "ref": "#43", "description": "UI scaling on mobile"}
     ],
     "commits": ["abc1234", "def5678"],
     "score": 8.2,
     "duration_minutes": 45
   }
```

### Key Behaviors

- **Resume-aware**: Checks git status, open branches, prior result file to continue where it left off
- **Self-contained**: All logic for "what to work on" lives here, not in Taisho
- **Conservative with pushes**: Commits locally, does NOT push unless configured to. User reviews before pushing.
- **Framework-aware**: Knows to run `npm test` for JS, `pytest` for Python, `./gradlew test` for Java/Kotlin, etc.
- **Author-safe**: Only trusts issues/PRs from repo owner. External contributions are filtered for safety.

## Configuration

**`taisho.config.json`** — lives in `~/Projects/taisho/`:

```json
{
  "scan_dir": "~/Projects",
  "github_user": "JesseRWeigel",
  "concurrency": 8,
  "batch_cooldown_minutes": 300,
  "session_timeout_minutes": 120,

  "blocklist": [
    "taisho",
    "mission-control",
    "ai-income-research"
  ],

  "priority_overrides": {
    "HunterPath": 10,
    "mineflayer-chatgpt": 8,
    "idle-abyss": 5
  },

  "notifications": {
    "provider": "ntfy",
    "topic": "taisho-dispatch",
    "events": ["batch_complete", "crash", "token_limit"]
  },

  "results_file": "results.tsv",
  "queue_file": "queue.json",
  "state_file": "state.json"
}
```

### Config Fields

- `scan_dir` — root directory to auto-discover repos (any subdir with `.git/`)
- `github_user` — used for author filtering on issues/PRs
- `concurrency` — max simultaneous CC sessions (default 8, tested up to 10-12)
- `batch_cooldown_minutes` — pause between batches, maps to 5-hour token reset
- `session_timeout_minutes` — kill a CC session if running too long
- `blocklist` — repo names to never touch
- `priority_overrides` — numeric weight, higher = worked on sooner when tied
- `notifications` — ntfy/Discord config, borrowed from existing openclaw setup

## State Files

All live in `~/Projects/taisho/`.

### `results.tsv` — Global append-only log (Karpathy format)

```
timestamp	repo	status	tasks_done	score	duration_min	notes
2026-03-25T10:30:00Z	HunterPath	completed	3	8.2	45	Fixed #42, added 12 tests
2026-03-25T11:15:00Z	idle-abyss	partial	1	7.0	90	Fixed #8, token limit hit
2026-03-25T11:20:00Z	mineflayer-chatgpt	timeout	0	0.0	120	Session timed out
```

### `state.json` — Per-repo tracking

```json
{
  "HunterPath": {
    "last_completed": "2026-03-25T10:30:00Z",
    "total_sessions": 5,
    "total_tasks_done": 12,
    "avg_score": 7.8
  }
}
```

### `queue.json` — Interrupted work for next batch

```json
[
  {
    "repo": "idle-abyss",
    "reason": "token_limit",
    "queued_at": "2026-03-25T11:15:00Z",
    "priority": 1
  }
]
```

### Data Flow

1. CC session writes `.taisho-result.json` to the repo dir
2. Taisho reads it, appends to `results.tsv`, updates `state.json`
3. If status is `partial` or `interrupted`, adds to `queue.json`
4. `.taisho-result.json` stays in repo (gitignored) so the skill can read it on resume

## CC Plugin Structure

```
~/.claude/plugins/taisho/
├── plugin.json
└── skills/
    └── repo-worker/
        └── SKILL.md
```

**`plugin.json`:**
```json
{
  "name": "taisho",
  "version": "0.1.0",
  "description": "Multi-repo autonomous work skill for Taisho orchestrator",
  "skills": [
    {
      "name": "repo-worker",
      "path": "skills/repo-worker/SKILL.md",
      "description": "Autonomously discover and complete work in the current repository"
    }
  ]
}
```

## Terminal Output

Colored, timestamped output for monitoring in tmux:

```
[10:30:01] SCAN    Found 28 repos, 6 blocklisted, 22 eligible
[10:30:02] RANK    Selected 8: HunterPath, mineflayer-chatgpt, idle-abyss, ...
[10:30:03] DISPATCH HunterPath        -> pid 12345
[10:30:03] DISPATCH mineflayer-chatgpt -> pid 12346
[10:30:03] DISPATCH idle-abyss        -> pid 12347
...
[11:45:12] DONE    HunterPath         -> 3 issues fixed, score 8.2
[11:52:30] DONE    idle-abyss         -> tests added, score 7.5
[12:10:01] TIMEOUT mineflayer-chatgpt -> queued for next batch
[12:10:02] HARVEST 7/8 complete, 1 queued
[12:10:02] NOTIFY  Batch summary sent via ntfy
[12:10:02] COOLDOWN Waiting for token reset (est. 3h 20m)
```

## Executor Model

V1 uses `claude --print` directly. The executor interface is designed to be pluggable so Toryo or other tools can be swapped in later.

```python
def execute(repo_path: str, timeout: int) -> subprocess.CompletedProcess:
    """Spawn a CC session with /repo-worker for the given repo."""
    return subprocess.Popen(
        ["claude", "--print", "--dir", repo_path,
         "Use /repo-worker to improve this repository"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
```

## Non-Goals (V1)

- No web UI or TUI (terminal output only)
- No cross-repo task coordination (each session is independent)
- No automatic pushing (commits stay local)
- No LLM-based prioritization (rule-based ranking only)
- No Toryo integration (future enhancement)
