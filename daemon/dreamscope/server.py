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
    why: str | None = None,
    allow_paths: list[str] | None = None,
    block_ids: list[str] | None = None,
) -> str:
    """Create or update a plan node.

    Create: give `label` and `parent_id` (omit parent_id for a new phase). The id is
    assigned (P2, I5, I3a, I3a1) unless you pass one that fits the parent.
    Update: give `id` and only the fields to change. Fields left out are kept.
    `why` (required for sub-items): one line on why this chunk was split off.
    `acceptance` (required for leaves): the test, lint rule or output that proves it done.
    `allow_paths`: globs a worker may touch; a leaf without them can't go to Haiku.
    """
    n = store().upsert_node(id=id, parent_id=parent_id, label=label, status=status, risk=risk,
                            acceptance=acceptance, why=why, allow_paths=allow_paths,
                            block_ids=block_ids)
    return f"ok {n.id}: {n.label} (parent {n.parentId or '-'}, {n.status}, risk {n.risk})"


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
def ctx_summarize(id: str, digest: str) -> str:
    """Set a block's digest: the short form used in briefs and the main session."""
    b = store().ctx_summarize(id, digest)
    return f"digest set for {_block_line(b)}"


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
