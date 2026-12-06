"""The pane's view model: `.dreamscope/view.json`, rewritten on every state commit.

The mod (hooks/register.tsx) only draws this file. Everything a pane needs to
decide (tree prefixes, roll-up glyphs, marks) is computed here, where it is
tested; the mod adds only cursor, collapse and focus.
"""

from __future__ import annotations

from typing import Any

from .models import ACTIVE, Node, State

GLYPH = {"sonnet": "●", "haiku": "◆", "opus": "★", "fable": "★"}
MARK = {"todo": "", "running": "", "blocked": "⏸", "done": "✓", "failed": "✗"}


def _children(state: State, parent_id: str | None) -> list[Node]:
    kids = [n for n in state.nodes.values() if n.parentId == parent_id]
    return sorted(kids, key=lambda n: (n.order, n.id))


def build_view(state: State) -> dict[str, Any]:
    active: dict[str, list[dict[str, str]]] = {}
    for w in sorted(state.workers.values(), key=lambda w: int(w.id[1:])):
        if w.state in ACTIVE:
            active.setdefault(w.nodeId, []).append(
                {"glyph": GLYPH[w.model], "model": w.model, "effort": w.effort, "state": w.state})

    rows: list[dict[str, Any]] = []

    def walk(n: Node, prefix: str, ancestors: list[str]) -> list[dict[str, str]]:
        """Append n's row and its subtree's; return every active glyph at or below n."""
        row: dict[str, Any] = {
            "id": n.id, "label": n.label, "status": n.status, "risk": n.risk,
            "model": n.model, "effort": n.effort, "prefix": prefix,
            "depth": len(ancestors), "ancestors": list(ancestors),
            "mark": MARK[n.status], "held": bool(n.escalation and n.escalation.get("to") == "opus"),
            "escalated": bool(n.escalation and n.escalation.get("to") == "sonnet"),
        }
        rows.append(row)
        kids = _children(state, n.id)
        row["hasChildren"] = bool(kids)
        glyphs = list(active.get(n.id, []))
        if row["held"]:
            glyphs.append({"glyph": GLYPH["opus"], "model": "opus", "effort": "high", "state": "held"})
        # the prefix drawn for a child: this node's continuation + the child's own branch
        cont = prefix.replace("├─ ", "│  ").replace("└─ ", "   ")
        for i, c in enumerate(kids):
            last = i == len(kids) - 1
            glyphs += walk(c, cont + ("└─ " if last else "├─ "), ancestors + [n.id])
        row["glyphs"] = glyphs
        return glyphs

    for top in _children(state, None):
        walk(top, "", [])

    counts: dict[str, int] = {}
    for w in state.workers.values():
        counts[w.state] = counts.get(w.state, 0) + 1
    blocks = sorted(state.blocks.values(), key=lambda b: (not b.pinned, b.createdAt))
    return {
        "version": state.version,
        "rows": rows,
        "workers": {"counts": counts, "costUsd": round(sum(w.costUsd for w in state.workers.values()), 4)},
        "pools": {"sonnet": state.pools.sonnet, "haiku": state.pools.haiku},
        "advisor": {"enabled": state.advisor.enabled, "budgetPerPhase": state.advisor.budgetPerPhase,
                    "calls": len(state.advisor.calls),
                    "costUsd": round(sum(c.costUsd for c in state.advisor.calls), 4)},
        "ctx": {
            "totalTokens": sum(b.tokens for b in blocks),
            "rows": [{"id": b.id, "label": b.label, "tokens": b.tokens, "estimated": b.tokensEstimated,
                      "pinned": b.pinned, "hasDigest": bool(b.digest)} for b in blocks],
        },
    }
