"""Worker runner: brief → git worktree → headless `claude -p` → structured result.

Each worker sees only its brief (node, ancestry, acceptance, allowed paths) plus
the context blocks attached to its node. It runs in its own worktree on branch
`dreamscope/<node>-<worker>`; the runner commits whatever it changed there.
Nothing is ever merged: merges are proposed by the orchestrator and approved
by the user.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import guardrails
from .models import CLI_EFFORT, Node, State, Worker

RESULT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "What you did, in 1-5 sentences."},
        "acceptance": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "The check you ran, or how you verified it."},
                "passed": {"type": "boolean"},
                "output": {"type": "string", "description": "The check's output (tail, at most ~40 lines)."},
            },
            "required": ["command", "passed", "output"],
        },
        "followups": {"type": "array", "items": {"type": "string"},
                      "description": "Work you noticed that is out of your scope."},
        "blockers": {"type": "array", "items": {"type": "string"},
                     "description": "What stopped you, if you could not finish."},
    },
    "required": ["summary", "acceptance"],
}

WORKER_RULES = """You are a dreamscope worker: one model instance assigned to one plan node.
- Do exactly the task in the brief. Nothing else; note other work under followups.
- Only create or edit files matching the allowed paths. Never touch anything else.
- Don't commit, push, or change git state: the runner commits your changes.
- Run the acceptance check yourself and report its real output. If it fails and you can't fix
  it within scope, set passed=false and explain under blockers. Never claim a pass you didn't see.
- Don't ask questions: no one will answer. Make the smallest reasonable assumption and state it in the summary."""

GIT_ID = ["-c", "user.name=dreamscope", "-c", "user.email=dreamscope@localhost"]
MAX_OUTPUT_CHARS = 4000
# Build/test byproducts that are never reported as out-of-scope changes.
IGNORED_SEGMENTS = ("__pycache__/", ".pytest_cache/", "node_modules/", ".mypy_cache/", ".ruff_cache/")


@dataclass
class Prepared:
    worktree: Path
    branch: str
    run_dir: Path
    argv: list[str]


def claude_argv() -> list[str]:
    """The claude command; DREAMSCOPE_CLAUDE overrides it (tests use a fake)."""
    return shlex.split(os.environ.get("DREAMSCOPE_CLAUDE", "claude"))


def git(cwd: Path, *args: str, check: bool = True) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip() or r.stdout.strip()}")
    return r.stdout


def repo_root(state_dir: Path) -> Path:
    root = state_dir.resolve().parent
    if git(root, "rev-parse", "--verify", "-q", "HEAD", check=False).strip() == "":
        raise RuntimeError(f"{root} needs to be a git repo with at least one commit (workers branch from HEAD)")
    return root


def build_brief(state: State, node: Node, blocks_dir: Path) -> str:
    chain, n = [], node
    while n.parentId:
        n = state.nodes[n.parentId]
        chain.append(n)
    lines = [f"# Task {node.id}: {node.label}", ""]
    if chain:
        lines += ["Where this sits in the plan: " + " › ".join(f"{a.id} {a.label}" for a in reversed(chain)), ""]
    if node.why:
        lines += [f"Why this was split off: {node.why}", ""]
    lines += ["## Acceptance check", node.acceptance or "(none given: describe how you verified the work)", ""]
    if node.check:
        lines += [f"Check command: `{node.check}`. The runner runs it in your working directory after "
                  "you finish, and its exit code decides pass/fail. Run it yourself first, exactly as "
                  "written: nothing before or after it (no `cd`, `;`, `&&`, `|`, `echo`). Other "
                  "commands may be refused.", ""]
    lines += ["## Allowed paths"]
    lines += [f"- `{p}`" for p in node.allowPaths] or ["- (none: don't edit files; report only)"]
    for bid in node.blockIds:
        b = state.blocks.get(bid)
        if not b:
            continue
        body = (blocks_dir / f"{bid}.md")
        text = body.read_text() if body.exists() else ""
        lines += ["", f"## Context: {b.label}", text or b.digest]
    if node.result and node.result.get("summary"):
        lines += ["", "## Previous attempt (failed)", node.result["summary"],
                  *(f"- blocker: {x}" for x in node.result.get("blockers", []))]
    return "\n".join(lines) + "\n"


# Never allowed, whatever the model: git state belongs to the runner, the network to no one.
DISALLOWED = ["Bash(git push *)", "Bash(git commit *)", "Bash(git reset *)", "Bash(git checkout *)",
              "Bash(git rebase *)", "Bash(curl *)", "Bash(wget *)", "WebFetch", "WebSearch"]


def tool_rules(node: Node, model: str) -> list[str]:
    """Allowed tools. Edits only inside allowPaths. Haiku may run only its check command;
    Sonnet gets Bash (anything it writes outside allowPaths is still never committed)."""
    edit = [f"Edit({p})" for p in node.allowPaths] + [f"Write({p})" for p in node.allowPaths]
    bash = guardrails.bash_rules(node.check) if model == "haiku" else ["Bash"]
    return ["Read", "Glob", "Grep", *edit, *bash]


def run_check(check: str, cwd: Path, timeout: int = 600) -> dict[str, Any]:
    """Run the node's check command ourselves; the worker's own claim isn't enough."""
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        r = subprocess.run(guardrails.check_argv(check), cwd=cwd, env=env, capture_output=True,
                           text=True, timeout=timeout)
        return {"command": check, "exitCode": r.returncode, "output": _tail(r.stdout + r.stderr, 2000)}
    except FileNotFoundError as e:
        return {"command": check, "exitCode": 127, "output": str(e)}
    except subprocess.TimeoutExpired:
        return {"command": check, "exitCode": 124, "output": f"timed out after {timeout}s"}


def prepare(state_dir: Path, state: State, w: Worker, budget_usd: float) -> Prepared:
    node = state.nodes[w.nodeId]
    root = repo_root(state_dir)
    run_dir = state_dir / "runs" / w.id
    run_dir.mkdir(parents=True, exist_ok=True)
    branch = f"dreamscope/{w.nodeId}-{w.id}"
    wt = state_dir / "worktrees" / w.id
    git(root, "worktree", "add", "-q", "-b", branch, str(wt), "HEAD")
    (run_dir / "brief.md").write_text(build_brief(state, node, state_dir / "blocks"))
    argv = [
        *claude_argv(), "-p",
        "--model", w.model, "--effort", CLI_EFFORT[w.effort],
        "--output-format", "json", "--json-schema", json.dumps(RESULT_SCHEMA),
        "--append-system-prompt", WORKER_RULES,
        "--allowedTools", *tool_rules(node, w.model),
        "--disallowedTools", *DISALLOWED,
        "--permission-mode", "dontAsk", "--permission-prompts", "none",
        "--strict-mcp-config", "--setting-sources", "",
        "--max-budget-usd", f"{budget_usd:.2f}",
    ]
    return Prepared(wt, branch, run_dir, argv)


# The worker runs under a tiny shell that writes its exit code to runs/<wid>/rc, so a
# scheduler that died while the worker ran can still finalize it correctly later.
RC_WRAPPER = '"$@"; rc=$?; echo "$rc" > "$DREAMSCOPE_RC"; exit "$rc"'


def spawn(p: Prepared, w: Worker) -> subprocess.Popen[bytes]:
    env = {**os.environ, "DREAMSCOPE_WORKER": w.id, "DREAMSCOPE_NODE": w.nodeId,
           "DREAMSCOPE_RC": str(p.run_dir / "rc"), "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("CLAUDECODE", None)  # a worker is its own session, not a nested one
    (p.run_dir / "rc").unlink(missing_ok=True)
    return subprocess.Popen(
        ["/bin/sh", "-c", RC_WRAPPER, "dreamscope-worker", *p.argv], cwd=p.worktree, env=env,
        stdin=open(p.run_dir / "brief.md", "rb"),
        stdout=open(p.run_dir / "out.json", "wb"),
        stderr=open(p.run_dir / "err.log", "wb"),
        start_new_session=True,
    )


def exit_code(state_dir: Path, wid: str) -> int | None:
    """The exit code a finished worker left behind, or None if it never finished."""
    try:
        return int((state_dir / "runs" / wid / "rc").read_text().strip())
    except (OSError, ValueError):
        return None


def is_worker_alive(pid: int | None, wid: str) -> bool:
    """Is `pid` still this worker's process? (After a reboot the pid may belong to something else.)"""
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return False  # someone else's process: not ours
    environ = Path(f"/proc/{pid}/environ")
    if environ.exists():
        try:
            return f"DREAMSCOPE_WORKER={wid}".encode() in environ.read_bytes().split(b"\0")
        except OSError:
            return False
    return True


def discard(state_dir: Path, w: Worker) -> None:
    """Throw away a lost worker's half-done worktree and branch, so it can start clean."""
    root = state_dir.resolve().parent
    if w.worktree and Path(w.worktree).exists():
        git(root, "worktree", "remove", "--force", w.worktree, check=False)
    git(root, "worktree", "prune", check=False)
    if w.branch:
        git(root, "branch", "-q", "-D", w.branch, check=False)


def _tail(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    return text if len(text) <= limit else "…" + text[-limit:]


def finalize(state_dir: Path, w: Worker, returncode: int, node: Node | None = None) -> dict[str, Any]:
    """Commit the worktree's changes, parse the result, remove the worktree.

    Returns the node result dict; `ok` says whether the node is done.
    """
    run_dir = state_dir / "runs" / w.id
    wt = Path(w.worktree or "")
    root = state_dir.resolve().parent
    res: dict[str, Any] = {"workerId": w.id, "model": w.model, "effort": w.effort, "ok": False}

    raw = (run_dir / "out.json").read_text(errors="replace") if (run_dir / "out.json").exists() else ""
    try:
        out = json.loads(raw)
    except json.JSONDecodeError:
        out = {}
    so = out.get("structured_output") or {}
    usage = out.get("usage") or {}
    res["costUsd"] = float(out.get("total_cost_usd") or 0)
    res["tokensIn"] = sum(int(usage.get(k) or 0) for k in
                          ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    res["tokensOut"] = int(usage.get("output_tokens") or 0)
    res["sessionId"] = out.get("session_id")
    res["summary"] = so.get("summary", "")
    acc = so.get("acceptance") or {}
    res["acceptance"] = {"command": acc.get("command", ""), "passed": bool(acc.get("passed")),
                         "output": _tail(acc.get("output", ""))}
    res["followups"] = list(so.get("followups") or [])
    res["blockers"] = list(so.get("blockers") or [])

    if not so:
        err = (run_dir / "err.log").read_text(errors="replace") if (run_dir / "err.log").exists() else ""
        res["error"] = _tail(out.get("result") or err or raw or f"exit {returncode}", 1500)
    elif returncode != 0:
        res["error"] = f"worker exited {returncode}"

    if node is not None and node.check and wt.exists():
        res["check"] = run_check(node.check, wt)

    if wt.exists():
        node_paths = node.allowPaths if node else []
        if node_paths:  # commit only what the node may touch
            git(wt, "add", "-A", "--", *(f":(glob){p}" for p in node_paths), check=False)
        changed = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=wt).returncode != 0
        if changed:
            git(wt, *GIT_ID, "commit", "-q", "-m", f"dreamscope {w.nodeId}: {res['summary'][:60] or 'worker changes'}")
            res["diffStat"] = (git(wt, "diff", "--stat", "HEAD~1", "HEAD").strip().splitlines() or [""])[-1].strip()
            (run_dir / "diff.patch").write_text(git(wt, "diff", "HEAD~1", "HEAD"))
            res["branch"] = w.branch
        stray = [line[3:] for line in git(wt, "status", "--porcelain", "-uall").splitlines()
                 if not any(seg in line for seg in IGNORED_SEGMENTS)]
        if stray:  # changed but outside allowPaths: left uncommitted, reported
            res["outOfScope"] = stray[:20] + ([f"... {len(stray) - 20} more"] if len(stray) > 20 else [])
        git(root, "worktree", "remove", "--force", str(wt), check=False)
        if "branch" not in res and w.branch:  # nothing committed: drop the empty branch
            git(root, "branch", "-q", "-D", w.branch, check=False)

    if "check" in res:  # the daemon's own run is authoritative; the worker's claim is informational
        ok = bool(so) and returncode == 0 and res["check"]["exitCode"] == 0
        if res["check"]["exitCode"] != 0:
            res.setdefault("error", f"check failed (exit {res['check']['exitCode']})")
    else:
        ok = bool(so) and returncode == 0 and res["acceptance"]["passed"]
    if w.model == "haiku" and res.get("outOfScope"):
        ok = False
        res.setdefault("error", "haiku worker changed files outside allowPaths")
    res["verified"] = "check" in res
    res["ok"] = ok
    return res
