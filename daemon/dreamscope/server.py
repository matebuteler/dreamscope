"""dreamscope MCP server (stdio): plan-tree and context-block tools.

Tools answer in compact text, never raw block bodies unless asked, so the
Opus main session stays thin (PLAN.md §5, "Making context deletion actually work").
"""

from __future__ import annotations

import functools
import json
from collections.abc import Callable
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .models import Block, StateError
from . import advisor, ctxmgr
from .llm import LLMError
from .models import ACTIVE
from .scheduler import ensure_running, resume
from .store import Store

mcp = MCPServer(
    "dreamscope",
    instructions=(
        "dreamscope holds the plan tree (P1 phases, I3 items, I3a sub-items) and the "
        "labelled context blocks. Labels are a few concrete words that say why a node "
        "was split off. Read the tree with plan_get_tree before changing it."
    ),
)

_store: Store | None = None


def store() -> Store:
    global _store
    if _store is None:
        _store = Store()
    return _store


def use_store(s: Store) -> None:
    """Point the server at a given store (tests)."""
    global _store
    _store = s


def friendly(fn: Callable[..., str]) -> Callable[..., str]:
    """Turn store refusals into tool errors the model can read and correct."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> str:
        try:
            return fn(*args, **kwargs)
        except StateError as e:
            raise ToolError(str(e)) from None

    return wrapper


def _block_line(b: Block) -> str:
    flags = (" 📌" if b.pinned else "") + (" (digest)" if b.digest else "")
    return f"{b.id}  {b.label} — ~{b.tokens / 1000:.1f}k{flags}"


# ---- plan --------------------------------------------------------------


@mcp.tool(structured_output=False)
@friendly
def plan_upsert_node(
    label: str | None = None,
    id: str | None = None,
    parent_id: str | None = None,
    status: Literal["todo", "running", "blocked", "done", "failed"] | None = None,
    risk: Literal["low", "med", "high"] | None = None,
    acceptance: str | None = None,
    check: str | None = None,
    why: str | None = None,
    allow_paths: list[str] | None = None,
    block_ids: list[str] | None = None,
    model: Literal["sonnet", "haiku"] | None = None,
    effort: Literal["low", "med", "high", "xhigh"] | None = None,
) -> str:
    """Create or update a plan node.

    Create: give `label` and `parent_id` (omit parent_id for a new phase). The id is
    assigned (P2, I5, I3a, I3a1) unless you pass one that fits the parent.
    Update: give `id` and only the fields to change. Fields left out are kept.
    `why` (required for sub-items): one line on why this chunk was split off.
    `acceptance` (required for leaves): the test, lint rule or output that proves it done.
    `allow_paths`: globs a worker may touch; a leaf without them can't go to Haiku.
    `check`: one command (no shell operators) the runner executes in the worker's tree;
    exit 0 = pass. Required for Haiku leaves.
    `model` / `effort`: the worker for a leaf (required before /run). Setting `model`
    clears a guardrail hold.
    """
    n = store().upsert_node(id=id, parent_id=parent_id, label=label, status=status, risk=risk,
                            acceptance=acceptance, check=check, why=why, allow_paths=allow_paths,
                            block_ids=block_ids, model=model, effort=effort)
    who = f", {n.model}/{n.effort}" if n.model else ""
    return f"ok {n.id}: {n.label} (parent {n.parentId or '-'}, {n.status}, risk {n.risk}{who})"


@mcp.tool(structured_output=False)
@friendly
def plan_delete_node(id: str) -> str:
    """Delete a node and its whole subtree."""
    gone = store().delete_node(id)
    return f"deleted {', '.join(gone)}"


@mcp.tool(structured_output=False)
@friendly
def plan_get_tree(root: str | None = None, format: Literal["text", "json"] = "text") -> str:
    """Show the plan tree, or the subtree under `root`. `text` is compact; `json` has every field."""
    if format == "json":
        return json.dumps(store().tree_json(root), ensure_ascii=False)
    return store().tree_text(root)


@mcp.tool(structured_output=False)
@friendly
def plan_lint(root: str | None = None) -> str:
    """Check the tree (or the subtree under `root`) against the labeling and risk rules.
    Fix every ERROR; WARNs are advice."""
    issues = store().lint(root)
    if not issues:
        return "clean"
    errors = sum(i.level == "error" for i in issues)
    return f"{errors} error(s), {len(issues) - errors} warning(s)\n" + "\n".join(map(str, issues))


# ---- dream -------------------------------------------------------------


@mcp.tool(structured_output=False)
@friendly
def dream_get() -> str:
    """Read the saved dream notes (the running brainstorm summary)."""
    return store().dream_get() or "(no dream notes yet)"


@mcp.tool(structured_output=False)
@friendly
def dream_save(notes: str, mode: Literal["replace", "append"] = "replace") -> str:
    """Save the dream notes: `replace` with a fresh full summary (preferred), or `append`."""
    tokens = store().dream_save(notes, mode)
    return f"saved dream notes (~{tokens / 1000:.1f}k)"


# ---- context blocks ----------------------------------------------------


@mcp.tool(structured_output=False)
@friendly
def ctx_list() -> str:
    """List context blocks with estimated token counts (~), pinned first."""
    blocks = store().ctx_list()
    if not blocks:
        return "(no context blocks)"
    total = sum(b.tokens for b in blocks)
    return "\n".join([f"CONTEXT ~{total / 1000:.1f}k (estimated)"] + [_block_line(b) for b in blocks])


@mcp.tool(structured_output=False)
@friendly
def ctx_create(label: str, content: str = "", sources: list[str] | None = None,
               pinned: bool = False) -> str:
    """Create a labelled context block holding `content` (kept in the daemon, not in this chat)."""
    b = store().ctx_create(label, content, sources, pinned)
    return f"created {_block_line(b)}"


@mcp.tool(structured_output=False)
@friendly
def ctx_get(id: str, full: bool = False) -> str:
    """Show a block's digest, or its full content with full=true (can be large)."""
    b, body = store().ctx_get(id)
    if full:
        return body
    return f"{_block_line(b)}\n{b.digest or '(no digest yet — ctx_summarize to add one)'}"


@mcp.tool(structured_output=False)
@friendly
def ctx_delete(id: str) -> str:
    """Delete a block from the daemon and detach it from every node, so no later brief gets it."""
    detached = store().ctx_delete(id)
    return f"deleted {id}" + (f"; detached from {', '.join(detached)}" if detached else "")


@mcp.tool(structured_output=False)
@friendly
def ctx_pin(id: str, pinned: bool = True) -> str:
    """Pin a block (always loaded into the main session) or unpin it."""
    b = store().ctx_pin(id, pinned)
    return f"{'pinned' if b.pinned else 'unpinned'} {_block_line(b)}"


@mcp.tool(structured_output=False)
@friendly
def ctx_summarize(id: str, digest: str | None = None) -> str:
    """Set a block's digest (the short form loaded into this session), or leave `digest`
    out to have the context manager (Haiku) write it from the block's body."""
    if digest is None:
        b = _ctx_call(lambda: ctxmgr.summarize(store(), id))
    else:
        b = store().ctx_summarize(id, digest)
    return f"digest set for {_block_line(b)}\n{b.digest}"


@mcp.tool(structured_output=False)
@friendly
def ctx_file(material: str, source: str, hint: str = "", side_task: bool = False) -> str:
    """Hand material to the context manager, which files it into the block whose topic it
    fits (or a new one) and updates that block's digest. Use it for findings you'd otherwise
    keep in this conversation. `side_task=true` (e.g. a credentials audit) always gets its own
    block; `hint` suggests a label. Answers with the block, never the material."""
    b = _ctx_call(lambda: ctxmgr.file_material(store(), material, source, hint, side_task))
    return f"filed into {_block_line(b)}"


@mcp.tool(structured_output=False)
@friendly
def ctx_merge(ids: list[str], label: str | None = None) -> str:
    """Merge blocks into the first one (optionally relabelled); nodes that used any of them
    now use the merged block. The context manager rewrites the digest."""
    b = _ctx_call(lambda: ctxmgr.merge(store(), ids, label))
    return f"merged into {_block_line(b)}"


def _ctx_call(fn):
    try:
        return fn()
    except LLMError as e:
        raise ToolError(f"context manager failed: {e}") from None


# ---- workers -----------------------------------------------------------


@mcp.tool(structured_output=False)
@friendly
def dispatch(node_id: str | None = None) -> str:
    """Queue workers for every todo/failed leaf under `node_id` (the whole tree if omitted)
    and start the scheduler. Phases run in order; leaves within a phase run in parallel
    up to the pool limits. Returns at once; follow with worker_status."""
    res = store().dispatch(node_id)
    if res.queued:
        ensure_running(store().dir)
    by_model: dict[str, int] = {}
    for w in res.queued:
        by_model[w.model] = by_model.get(w.model, 0) + 1
    pools = store().read().pools
    lines = [f"{res.dispatchId}: queued {len(res.queued)} worker(s) "
             f"({', '.join(f'{m}={c}' for m, c in sorted(by_model.items())) or 'none'}); "
             f"pools sonnet={pools.sonnet} haiku={pools.haiku}"]
    for nid, reasons in res.escalated:
        lines.append(f"escalated {nid} haiku→sonnet: {'; '.join(reasons)}")
    for nid, reasons in res.held:
        lines.append(f"HELD {nid} for the orchestrator: {'; '.join(reasons)} "
                     "(reassign with plan_upsert_node model=…, or split the node)")
    return "\n".join(lines)


@mcp.tool(structured_output=False)
@friendly
def worker_status(all: bool = False) -> str:
    """Active workers (and, with all=true, finished ones) with node, model, state, cost."""
    resumed = resume(store())  # a crashed scheduler is restarted by the first look
    st = store().read()
    ws = sorted(st.workers.values(), key=lambda w: int(w.id[1:]))
    shown = ws if all else [w for w in ws if w.state in ACTIVE]
    counts: dict[str, int] = {}
    for w in ws:
        counts[w.state] = counts.get(w.state, 0) + 1
    head = "workers: " + (", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "none")
    cost = sum(w.costUsd for w in ws)
    lines = [f"{head}; spent ${cost:.2f}"]
    if resumed:
        lines.append(f"(scheduler was not running: restarted it for {', '.join(resumed)})")
    for w in shown:
        n = st.nodes.get(w.nodeId)
        label = n.label if n else "(deleted)"
        extra = f" — {w.error}" if w.error else ""
        lines.append(f"{w.id} {w.nodeId} {label} | {w.model}/{w.effort} {w.state} ${w.costUsd:.2f}{extra}")
    return "\n".join(lines)


@mcp.tool(structured_output=False)
@friendly
def worker_result(node_id: str, diff: bool = False) -> str:
    """The last worker result on a node: summary, acceptance, follow-ups, branch.
    diff=true adds the patch (truncated to 20k chars)."""
    st = store().read()
    n = st.nodes.get(node_id)
    if n is None:
        raise ToolError(f"unknown node '{node_id}'")
    r = n.result
    calls = [c for c in st.advisor.calls if c.nodeId == node_id]
    adv = [f"advisor ({c.model}, ${c.costUsd:.3f}) — reason: {c.reason}\n  Q: {c.question}\n  A: {c.advice}"
           for c in calls]
    if not r:
        held = (f"; held: {'; '.join(n.escalation['reasons'])}"
                if n.escalation and n.escalation.get("to") == "opus" else "")
        return "\n".join([f"{node_id}: no result yet ({n.status}{held})", *adv])
    acc = r.get("acceptance") or {}
    lines = [f"{node_id}: {n.label} — {n.status} ({r.get('model')}/{r.get('effort')}, ${r.get('costUsd', 0):.2f})",
             f"summary: {r.get('summary') or '-'}",
             f"acceptance: {'PASS' if acc.get('passed') else 'FAIL'} `{acc.get('command', '')}`"]
    if acc.get("output"):
        lines.append("  " + "\n  ".join(acc["output"].splitlines()[-15:]))
    for key in ("blockers", "followups"):
        lines += [f"{key[:-1]}: {x}" for x in r.get(key) or []]
    if r.get("check"):
        c = r["check"]
        lines.append(f"check (run by dreamscope): {'PASS' if c['exitCode'] == 0 else 'FAIL'} "
                     f"`{c['command']}` exit {c['exitCode']}")
        if c["exitCode"] != 0 and c.get("output"):
            lines.append("  " + "\n  ".join(c["output"].splitlines()[-10:]))
    elif r.get("summary"):
        lines.append("check: none (unverified: the worker's own claim)")
    if n.escalation:
        e = n.escalation
        lines.append(f"escalated {e['from']}→{e['to']}: {'; '.join(e['reasons'])}")
    if r.get("error"):
        lines.append(f"error: {r['error']}")
    if r.get("branch"):
        lines.append(f"branch: {r['branch']} ({r.get('diffStat', '')})")
    if r.get("outOfScope"):
        lines.append("changed outside allowPaths (not committed): " + ", ".join(r["outOfScope"]))
    lines += adv
    if diff and r.get("workerId"):
        p = store().dir / "runs" / r["workerId"] / "diff.patch"
        if p.exists():
            lines += ["", p.read_text()[:20000]]
    return "\n".join(lines)


@mcp.tool(structured_output=False)
@friendly
def run_cancel(node_id: str | None = None) -> str:
    """Cancel queued and running workers under `node_id` (all if omitted)."""
    hit = store().cancel(node_id)
    return f"cancelling {', '.join(hit)}" if hit else "nothing to cancel"


@mcp.tool(structured_output=False)
@friendly
def cost_report() -> str:
    """Cost and token dashboard: dreamscope's spend per model, kind (worker, ctx, advisor),
    phase and top nodes, from the ledger. The main session's own cost is not included."""
    from .costs import report
    return report(store().read())


# ---- advisor -----------------------------------------------------------


@mcp.tool(structured_output=False)
@friendly
def set_advisor(enabled: bool | None = None, budget_per_phase: int | None = None) -> str:
    """Turn the Fable advisor on or off, or set how many consultations each phase may use."""
    on, budget = advisor.set_advisor(store(), enabled, budget_per_phase)
    return f"advisor {'on' if on else 'off'}, budget {budget} call(s) per phase"


@mcp.tool(structured_output=False)
@friendly
def advisor_consult(node_id: str, question: str, reason: str) -> str:
    """Consult the Fable advisor on one of the decisions that matter most for a node
    (an architecture choice, how to split a high-risk node, a failure you can't explain).
    Only works when the user turned the advisor on, and within its per-phase budget;
    otherwise it refuses and you decide yourself. `reason` is logged: say why this
    decision needs a second opinion."""
    try:
        call = advisor.consult(store(), node_id, question, reason)
    except LLMError as e:
        raise ToolError(f"advisor failed: {e}") from None
    st = store().read()
    used = advisor.used_in_phase(store(), call.phaseId)
    return (f"advisor ({call.model}, ${call.costUsd:.3f}; {call.phaseId} {used}/{st.advisor.budgetPerPhase} used):\n"
            f"{call.advice}")


# ---- pools -------------------------------------------------------------


@mcp.tool(structured_output=False)
@friendly
def set_pools(sonnet: int | None = None, haiku: int | None = None) -> str:
    """Set worker concurrency caps per model, e.g. sonnet=2, haiku=4."""
    p = store().set_pools(sonnet, haiku)
    return f"pools sonnet={p['sonnet']} haiku={p['haiku']}"


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
