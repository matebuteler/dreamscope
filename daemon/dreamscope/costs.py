"""Cost and token dashboard (P8), built from the ledger.

Every model call dreamscope makes is in the ledger: workers (Sonnet/Haiku), the context
manager (Haiku) and the advisor. The main Opus session is Claude Code's own and
isn't in it: `/cost` there shows its cost.
"""

from __future__ import annotations

from typing import Any

from .models import State

BAR = 24


def _node_of(ref: str) -> str:
    return ref.split("/", 1)[0] if ref and ":" not in ref else ""


def _phase_of(state: State, node_id: str) -> str:
    n = state.nodes.get(node_id)
    if n is None:
        return "(deleted)"
    while n.parentId and n.parentId in state.nodes:
        n = state.nodes[n.parentId]
    return n.id


def _add(acc: dict[str, dict[str, float]], key: str, e: dict[str, Any]) -> None:
    a = acc.setdefault(key, {"usd": 0.0, "tokensIn": 0, "tokensOut": 0, "calls": 0})
    a["usd"] += float(e.get("usd") or 0)
    a["tokensIn"] += int(e.get("tokensIn") or 0)
    a["tokensOut"] += int(e.get("tokensOut") or 0)
    a["calls"] += 1


def summary(state: State) -> dict[str, Any]:
    by_model: dict[str, dict[str, float]] = {}
    by_kind: dict[str, dict[str, float]] = {}
    by_phase: dict[str, dict[str, float]] = {}
    by_node: dict[str, dict[str, float]] = {}
    for e in state.ledger:
        _add(by_model, e.get("model") or "?", e)
        _add(by_kind, e.get("kind") or "?", e)
        node = _node_of(e.get("ref", ""))
        _add(by_phase, _phase_of(state, node) if node else "(context)", e)
        if node:
            _add(by_node, node, e)
    total = {"usd": 0.0, "tokensIn": 0, "tokensOut": 0, "calls": 0}
    for a in by_model.values():
        for k in total:
            total[k] += a[k]
    rnd = lambda d: {k: {**v, "usd": round(v["usd"], 4)} for k, v in d.items()}  # noqa: E731
    top = sorted(by_node.items(), key=lambda kv: -kv[1]["usd"])[:5]
    return {"total": {**total, "usd": round(total["usd"], 4)}, "byModel": rnd(by_model),
            "byKind": rnd(by_kind), "byPhase": rnd(by_phase), "topNodes": rnd(dict(top))}


def _tok(n: float) -> str:
    n = int(n)
    return f"{n / 1_000_000:.1f}M" if n >= 1_000_000 else f"{n / 1000:.1f}k" if n >= 1000 else str(n)


def _table(title: str, rows: dict[str, dict[str, float]], total: float, label=lambda k: k) -> list[str]:
    out = [title]
    for k, a in sorted(rows.items(), key=lambda kv: -kv[1]["usd"]):
        share = a["usd"] / total if total else 0
        bar = "█" * round(share * BAR)
        out.append(f"  {label(k):<22.22} ${a['usd']:>7.3f} {share:>4.0%} {bar:<{BAR}} "
                   f"{_tok(a['tokensIn']):>6} in {_tok(a['tokensOut']):>6} out · {int(a['calls'])} call(s)")
    return out


def report(state: State) -> str:
    s = summary(state)
    t = s["total"]
    if not t["calls"]:
        return "No model calls recorded yet."
    name = lambda nid: f"{nid} {state.nodes[nid].label}" if nid in state.nodes else nid  # noqa: E731
    lines = [f"dreamscope spend ${t['usd']:.3f} · {_tok(t['tokensIn'])} tokens in · "
             f"{_tok(t['tokensOut'])} out · {int(t['calls'])} call(s)", ""]
    lines += _table("by model", s["byModel"], t["usd"])
    lines += [""] + _table("by kind", s["byKind"], t["usd"])
    lines += [""] + _table("by phase", s["byPhase"], t["usd"], name)
    lines += [""] + _table("top nodes", s["topNodes"], t["usd"], name)
    lines += ["", "(the main Opus session isn't included: /cost shows it)"]
    return "\n".join(lines)
