#!/usr/bin/env python3
"""
Taisho (大将) — Multi-Repo Claude Code Orchestrator

Scans ~/Projects for repos, ranks them by priority, and dispatches
parallel Claude Code sessions to autonomously fix issues, write tests,
find bugs, and improve code.

Usage:
    python taisho.py              # Run one batch
    python taisho.py --loop       # Run continuously with cooldown
    python taisho.py --dry-run    # Show what would be dispatched
"""

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# ─── Colors ───────────────────────────────────────────────────────

RESET = "\033[0m"
BOLD = "\033[1m"
RED = "\033[31m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
BLUE = "\033[34m"
CYAN = "\033[36m"
DIM = "\033[2m"

PHASE_COLORS = {
    "SCAN": CYAN,
    "RANK": BLUE,
    "DISPATCH": GREEN,
    "MONITOR": DIM,
    "DONE": GREEN,
    "TIMEOUT": YELLOW,
    "CRASH": RED,
    "HARVEST": BLUE,
    "NOTIFY": CYAN,
    "COOLDOWN": YELLOW,
    "ERROR": RED,
    "SKIP": DIM,
    "QUEUE": YELLOW,
}


def log(phase: str, message: str):
    now = datetime.now().strftime("%H:%M:%S")
    color = PHASE_COLORS.get(phase, RESET)
    print(f"{DIM}[{now}]{RESET} {color}{phase:8s}{RESET} {message}", flush=True)


# ─── Config ───────────────────────────────────────────────────────

SCRIPT_DIR = Path(__file__).parent.resolve()
PLUGIN_DIR = Path.home() / ".claude" / "plugins" / "taisho"
HARDCODED_BLOCKLIST = {"taisho"}


def load_config() -> dict:
    config_path = SCRIPT_DIR / "taisho.config.json"
    if not config_path.exists():
        log("ERROR", f"Config not found: {config_path}")
        sys.exit(1)
    with open(config_path) as f:
        return json.load(f)


def resolve_path(p: str) -> Path:
    return Path(os.path.expanduser(p)).resolve()


# ─── State Management ────────────────────────────────────────────

def load_json(path: Path, default=None):
    if path.exists():
        with open(path) as f:
            return json.load(f)
    return default if default is not None else {}


def save_json(path: Path, data):
    with open(path, "w") as f:
        json.dump(data, f, indent=2, default=str)


def append_results_tsv(path: Path, row: dict):
    header = "timestamp\trepo\tstatus\ttasks_done\tscore\tduration_min\tnotes\n"
    if not path.exists():
        with open(path, "w") as f:
            f.write(header)
    with open(path, "a") as f:
        f.write(
            f"{row['timestamp']}\t{row['repo']}\t{row['status']}\t"
            f"{row['tasks_done']}\t{row['score']}\t{row['duration_min']}\t"
            f"{row['notes']}\n"
        )


# ─── Phase 1: SCAN ───────────────────────────────────────────────

def scan_repos(config: dict) -> list[Path]:
    scan_dir = resolve_path(config["scan_dir"])
    blocklist = set(config.get("blocklist", [])) | HARDCODED_BLOCKLIST

    if not scan_dir.is_dir():
        log("ERROR", f"Scan directory not found: {scan_dir}")
        return []

    repos = []
    for entry in sorted(scan_dir.iterdir()):
        if not entry.is_dir():
            continue
        if entry.name.startswith("."):
            continue
        if entry.name in blocklist:
            continue
        if (entry / ".git").is_dir():
            repos.append(entry)

    log("SCAN", f"Found {len(repos)} repos, {len(blocklist)} blocklisted, "
        f"{len(repos)} eligible")
    return repos


# ─── Phase 2: RANK ───────────────────────────────────────────────

def rank_repos(repos: list[Path], config: dict, state: dict, queue: list) -> list[Path]:
    priority_overrides = config.get("priority_overrides", {})
    concurrency = config.get("concurrency", 8)

    queued_names = {item["repo"] for item in queue}

    # Separate into tiers
    interrupted = [r for r in repos if r.name in queued_names]
    never_worked = [r for r in repos if r.name not in state and r.name not in queued_names]
    rest = [r for r in repos if r.name in state and r.name not in queued_names]

    # Sort rest by oldest last_completed (round-robin fairness)
    rest.sort(key=lambda r: state.get(r.name, {}).get("last_completed", ""))

    # Within each tier, apply priority overrides as tiebreaker (higher = first)
    def priority_key(r):
        return -priority_overrides.get(r.name, 0)

    interrupted.sort(key=priority_key)
    never_worked.sort(key=priority_key)
    rest.sort(key=lambda r: (state.get(r.name, {}).get("last_completed", ""), priority_key(r)))

    ranked = interrupted + never_worked + rest
    selected = ranked[:concurrency]

    names = ", ".join(r.name for r in selected)
    log("RANK", f"Selected {len(selected)}: {names}")
    return selected


# ─── Phase 3: DISPATCH ───────────────────────────────────────────

class Session:
    def __init__(self, repo: Path, process: subprocess.Popen, start_time: float,
                 log_path: Path):
        self.repo = repo
        self.process = process
        self.start_time = start_time
        self.log_path = log_path
        self.retries = 0


def get_push_mode(repo_name: str, config: dict) -> str:
    overrides = config.get("push_mode_overrides", {})
    return overrides.get(repo_name, config.get("push_mode", "local"))


def dispatch_session(repo: Path, config: dict) -> Session:
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = SCRIPT_DIR / "logs" / f"{repo.name}-{timestamp}.log"

    log_file = open(log_path, "w")

    push_mode = get_push_mode(repo.name, config)
    prompt = f"PUSH_MODE={push_mode}\n\nUse /repo-worker to improve this repository"

    cmd = [
        "claude", "--print",
        "--permission-mode", "bypassPermissions",
        "--plugin-dir", str(PLUGIN_DIR),
        prompt,
    ]

    process = subprocess.Popen(
        cmd,
        cwd=str(repo),
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )

    log("DISPATCH", f"{repo.name:25s} -> pid {process.pid}")
    return Session(repo=repo, process=process, start_time=time.time(),
                   log_path=log_path)


# ─── Phase 4: MONITOR ────────────────────────────────────────────

TOKEN_LIMIT_PATTERNS = ["rate limit", "token limit", "rate_limit", "overloaded"]


def check_session(session: Session, timeout_seconds: int) -> str | None:
    """Check if session is done. Returns status string or None if still running."""
    retcode = session.process.poll()
    elapsed = time.time() - session.start_time

    if retcode is not None:
        # Process exited
        if retcode == 0:
            return "exited_ok"
        # Check log for token limit indicators
        try:
            log_content = session.log_path.read_text(errors="replace")[-2000:]
            for pattern in TOKEN_LIMIT_PATTERNS:
                if pattern in log_content.lower():
                    return "token_limit"
        except OSError:
            pass
        return "crashed"

    if elapsed > timeout_seconds:
        session.process.terminate()
        try:
            session.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            session.process.kill()
        return "timeout"

    return None


# ─── Phase 5: HARVEST ────────────────────────────────────────────

def harvest_result(session: Session, status: str, config: dict,
                   state: dict, results_path: Path) -> dict:
    repo_name = session.repo.name
    elapsed_min = round((time.time() - session.start_time) / 60, 1)

    # Try to read .taisho-result.json from the repo
    result_file = session.repo / ".taisho-result.json"
    result_data = {}
    if result_file.exists():
        try:
            with open(result_file) as f:
                result_data = json.load(f)
        except (json.JSONDecodeError, OSError):
            pass

    tasks_done = len(result_data.get("tasks_done", []))
    score = result_data.get("score", 0.0)
    result_status = result_data.get("status", status)
    notes = ""

    if result_data.get("tasks_done"):
        descriptions = [t.get("description", "") for t in result_data["tasks_done"]]
        notes = "; ".join(descriptions[:3])
    elif status == "timeout":
        notes = "Session timed out"
    elif status == "crashed":
        notes = "Session crashed"
    elif status == "token_limit":
        notes = "Token limit hit"

    # Update state
    state[repo_name] = {
        "last_completed": datetime.now(timezone.utc).isoformat(),
        "total_sessions": state.get(repo_name, {}).get("total_sessions", 0) + 1,
        "total_tasks_done": state.get(repo_name, {}).get("total_tasks_done", 0) + tasks_done,
        "avg_score": _running_avg(
            state.get(repo_name, {}).get("avg_score", 0),
            state.get(repo_name, {}).get("total_sessions", 0),
            score,
        ),
    }

    # Append to results.tsv
    row = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "repo": repo_name,
        "status": result_status,
        "tasks_done": tasks_done,
        "score": score,
        "duration_min": elapsed_min,
        "notes": notes,
    }
    append_results_tsv(results_path, row)

    if status == "exited_ok":
        log("DONE", f"{repo_name:25s} -> {tasks_done} tasks, score {score}")
    elif status == "timeout":
        log("TIMEOUT", f"{repo_name:25s} -> queued for next batch")
    elif status == "token_limit":
        log("QUEUE", f"{repo_name:25s} -> token limit, queued")
    elif status == "crashed":
        log("CRASH", f"{repo_name:25s} -> check {session.log_path}")

    return {
        "repo": repo_name,
        "status": status,
        "result_status": result_status,
        "tasks_done": tasks_done,
        "score": score,
        "remaining": result_data.get("tasks_remaining", []),
    }


def _running_avg(old_avg: float, old_count: int, new_value: float) -> float:
    if old_count == 0:
        return new_value
    return round((old_avg * old_count + new_value) / (old_count + 1), 2)


# ─── Phase 6: NOTIFY ─────────────────────────────────────────────

def send_notification(config: dict, message: str):
    notif = config.get("notifications", {})
    provider = notif.get("provider", "none")

    if provider == "ntfy":
        topic = notif.get("topic", "taisho-dispatch")
        try:
            subprocess.run(
                ["curl", "-s", "-d", message, f"https://ntfy.sh/{topic}"],
                capture_output=True, timeout=10,
            )
            log("NOTIFY", f"Sent via ntfy ({topic})")
        except (subprocess.TimeoutExpired, FileNotFoundError):
            log("ERROR", "Failed to send ntfy notification")

    elif provider == "discord":
        webhook_url = notif.get("webhook_url", "")
        if webhook_url:
            try:
                payload = json.dumps({"content": message})
                subprocess.run(
                    ["curl", "-s", "-H", "Content-Type: application/json",
                     "-d", payload, webhook_url],
                    capture_output=True, timeout=10,
                )
                log("NOTIFY", "Sent via Discord webhook")
            except (subprocess.TimeoutExpired, FileNotFoundError):
                log("ERROR", "Failed to send Discord notification")


# ─── Main Loop ────────────────────────────────────────────────────

MAX_RETRIES_PER_REPO = 3
POLL_INTERVAL = 30


def run_batch(config: dict) -> bool:
    """Run one batch of dispatches. Returns True if token limit was hit."""
    state_path = SCRIPT_DIR / config.get("state_file", "state.json")
    queue_path = SCRIPT_DIR / config.get("queue_file", "queue.json")
    results_path = SCRIPT_DIR / config.get("results_file", "results.tsv")
    timeout_seconds = config.get("session_timeout_minutes", 120) * 60

    state = load_json(state_path, {})
    queue = load_json(queue_path, [])

    # Scan and rank
    repos = scan_repos(config)
    if not repos:
        log("SCAN", "No eligible repos found")
        return False

    selected = rank_repos(repos, config, state, queue)
    if not selected:
        log("RANK", "No repos to dispatch")
        return False

    # Clear queue entries for repos we're about to work on
    selected_names = {r.name for r in selected}
    queue = [q for q in queue if q["repo"] not in selected_names]

    # Dispatch all sessions
    sessions: list[Session] = []
    for repo in selected:
        sessions.append(dispatch_session(repo, config))

    # Monitor until all complete
    token_limit_hit = False
    completed = 0
    total = len(sessions)

    while sessions:
        time.sleep(POLL_INTERVAL)
        still_running = []

        for session in sessions:
            status = check_session(session, timeout_seconds)
            if status is None:
                still_running.append(session)
                continue

            result = harvest_result(session, status, config, state, results_path)
            completed += 1

            # Queue for retry if needed
            if status in ("timeout", "token_limit", "crashed"):
                repo_name = session.repo.name
                existing = next((q for q in queue if q["repo"] == repo_name), None)
                retry_count = (existing["retries"] if existing else 0) + 1

                if retry_count <= MAX_RETRIES_PER_REPO:
                    queue.append({
                        "repo": repo_name,
                        "reason": status,
                        "queued_at": datetime.now(timezone.utc).isoformat(),
                        "priority": 1,
                        "retries": retry_count,
                    })
                else:
                    log("SKIP", f"{repo_name} hit max retries ({MAX_RETRIES_PER_REPO}), skipping")

            # Also queue if result says there's remaining work
            if result.get("remaining") and status == "exited_ok":
                queue.append({
                    "repo": session.repo.name,
                    "reason": "partial",
                    "queued_at": datetime.now(timezone.utc).isoformat(),
                    "priority": 2,
                    "retries": 0,
                })

            if status == "token_limit":
                token_limit_hit = True

        sessions = still_running

        running_names = ", ".join(s.repo.name for s in sessions)
        if sessions:
            log("MONITOR", f"{completed}/{total} done, running: {running_names}")

    # Save state
    save_json(state_path, state)
    save_json(queue_path, queue)

    # Summary
    log("HARVEST", f"{completed}/{total} complete, {len(queue)} queued")

    # Notify
    events = config.get("notifications", {}).get("events", [])
    if "batch_complete" in events:
        send_notification(
            config,
            f"Taisho batch complete: {completed} repos processed, "
            f"{len(queue)} queued for next run",
        )
    if token_limit_hit and "token_limit" in events:
        send_notification(config, "Taisho: token limit hit, entering cooldown")

    return token_limit_hit


def main():
    print(f"\n{BOLD}  大将 TAISHO — Multi-Repo Claude Code Orchestrator{RESET}\n")

    loop_mode = "--loop" in sys.argv
    dry_run = "--dry-run" in sys.argv

    config = load_config()

    if dry_run:
        state = load_json(SCRIPT_DIR / config.get("state_file", "state.json"), {})
        queue = load_json(SCRIPT_DIR / config.get("queue_file", "queue.json"), [])
        repos = scan_repos(config)
        selected = rank_repos(repos, config, state, queue)
        print(f"\n{BOLD}Would dispatch to:{RESET}")
        for r in selected:
            status = "queued" if r.name in {q["repo"] for q in queue} else "fresh"
            print(f"  {r.name:30s} ({status})")
        return

    while True:
        token_limit_hit = run_batch(config)

        if not loop_mode:
            break

        if token_limit_hit:
            cooldown = config.get("batch_cooldown_minutes", 300)
            log("COOLDOWN", f"Token limit hit. Waiting {cooldown} minutes for reset...")
            time.sleep(cooldown * 60)
        else:
            log("COOLDOWN", "Batch complete without token limit. Starting next batch...")


if __name__ == "__main__":
    main()
