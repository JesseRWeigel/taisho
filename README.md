# Taisho (大将)

A lightweight multi-repo orchestrator for [Claude Code](https://docs.anthropic.com/en/docs/claude-code). Taisho scans your projects, ranks them by priority, and dispatches parallel Claude Code sessions to autonomously fix issues, write tests, find bugs, and improve code.

In feudal Japan, the Taisho was the general who read the battlefield and decided where to deploy forces — never swinging a sword themselves. That's what this tool does: survey your repos, pick the most valuable work, dispatch agents, and track results.

## How It Works

```
┌─────────────────────────────────────────────────────────┐
│                    TAISHO (大将)                         │
│                                                         │
│  ┌──────┐  ┌──────┐  ┌────────┐  ┌─────────┐           │
│  │ SCAN │→ │ RANK │→ │DISPATCH│→ │ HARVEST │→ NOTIFY   │
│  └──────┘  └──────┘  └────────┘  └─────────┘           │
└────────────────────┬────────────────────────────────────┘
                     │ spawns
        ┌────────────┼────────────┐
        ▼            ▼            ▼
   ┌─────────┐ ┌─────────┐ ┌─────────┐
   │ CC      │ │ CC      │ │ CC      │
   │ session │ │ session │ │ session │
   │ /repo-  │ │ /repo-  │ │ /repo-  │
   │ worker  │ │ worker  │ │ worker  │
   └─────────┘ └─────────┘ └─────────┘
```

**Taisho is intentionally simple.** It's a ~300-line Python script that handles scheduling and process management. All the intelligence lives in the `/repo-worker` skill, which runs inside each Claude Code session (covered by your subscription — no extra API costs).

### What the `/repo-worker` Skill Does

When dispatched to a repo, the skill autonomously:

1. **Orients** — reads README, package.json, detects framework/language
2. **Discovers** work in priority order:
   - Interrupted work from a previous session
   - Open GitHub issues (with author safety filtering)
   - Failing tests
   - Test coverage gaps
   - Code quality issues (lint, types)
   - Research-driven improvements (only if nothing else)
3. **Executes** — fixes issues, writes tests, commits after each change
4. **Ships** — pushes, creates PRs, or leaves local based on config
5. **Reports** — writes `.taisho-result.json` for Taisho to harvest

## Quick Start

### Prerequisites

- [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code) installed and authenticated
- Python 3.10+
- `gh` CLI authenticated (`gh auth login`)

### Install

```bash
git clone https://github.com/JesseRWeigel/taisho.git ~/Projects/taisho

# Install the CC plugin (one-time)
cp -r plugin ~/.claude/plugins/taisho
```

### Configure

Edit `taisho.config.json`:

```json
{
  "scan_dir": "~/Projects",
  "github_user": "YourGitHubUsername",
  "concurrency": 8,
  "push_mode": "auto",
  "blocklist": ["taisho"]
}
```

### Run

```bash
# Preview what would be dispatched
python3 taisho.py --dry-run

# Run one batch
python3 taisho.py

# Run continuously (loops with cooldown on token limit)
python3 taisho.py --loop
```

## Configuration

| Field | Default | Description |
|-------|---------|-------------|
| `scan_dir` | `~/Projects` | Root directory to scan for git repos |
| `github_user` | — | Your GitHub username (for issue author filtering) |
| `concurrency` | `8` | Max parallel CC sessions |
| `batch_cooldown_minutes` | `300` | Cooldown after token limit hit (5hr reset) |
| `session_timeout_minutes` | `120` | Kill session if running too long |
| `push_mode` | `local` | Default push behavior: `auto`, `pr`, or `local` |
| `push_mode_overrides` | `{}` | Per-repo push mode overrides |
| `blocklist` | `[]` | Repo names to skip (taisho always excluded) |
| `priority_overrides` | `{}` | Numeric weights (higher = dispatched sooner) |

### Push Modes

| Mode | Behavior | Use For |
|------|----------|---------|
| `auto` | Merge to main, push, close issues | Personal repos where you're the only contributor |
| `pr` | Push branch, create draft PR | Repos with external users/contributors |
| `local` | Commit only, no push | Maximum safety, manual review |

```json
{
  "push_mode": "auto",
  "push_mode_overrides": {
    "popular-open-source-repo": "pr"
  }
}
```

## State Files

Taisho maintains three state files (gitignored):

| File | Purpose |
|------|---------|
| `results.tsv` | Append-only log of every session (Karpathy autoresearch format) |
| `state.json` | Per-repo tracking: last worked, total sessions, avg score |
| `queue.json` | Interrupted/failed repos queued for retry |

## Safety

- **Author filtering**: Only trusts issues from your `github_user`. External issues that request dependency changes, script execution, or CI modifications are skipped.
- **Retry limits**: Max 3 retries per repo per batch before marking as failed.
- **Self-exclusion**: Taisho never dispatches to its own repo.
- **Session logs**: All stdout/stderr saved to `logs/` for debugging.
- **Ratcheting**: The skill commits before risky changes and reverts if tests break.

## Architecture

Taisho follows a deliberate separation of concerns:

- **Taisho** (the dispatcher) is dumb — rule-based scanning, round-robin ranking, process management. No LLM needed.
- **repo-worker** (the skill) is smart — runs inside Claude Code sessions on your subscription. Handles all code understanding, issue resolution, and quality control.

This means Taisho costs nothing to run beyond your existing Claude Code subscription.

## License

MIT
