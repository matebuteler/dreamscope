"""Fable advisor (PLAN.md §3, P7): opt-in, budgeted, logged.

Off by default. When on, the orchestrator may consult it at most
`budgetPerPhase` times per phase. Every call is logged on the state (reason,
question, advice, cost) and in the cost ledger; a refused call starts no process.
"""

from __future__ import annotations

import os

from .llm import ask
from .models import AdvisorCall, StateError, now
from .store import Store

MODEL = os.environ.get("DREAMSCOPE_ADVISOR_MODEL", "fable")
BUDGET_USD = float(os.environ.get("DREAMSCOPE_BUDGET_ADVISOR", "1.0"))

SCHEMA = {
    "type": "object",
    "properties": {
        "advice": {"type": "string", "description": "Your recommendation and why, in at most 150 words."},
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
    },
    "required": ["advice", "confidence"],
}

SYSTEM = ("You are the advisor to a planning orchestrator. You are consulted rarely, on the decisions "
          "that matter most. Give one clear recommendation, the main reason, and the biggest risk. "
          "Say when the question lacks information you'd need.")


def set_advisor(store: Store, enabled: bool | None = None, budget_per_phase: int | None = None) -> tuple[bool, int]:
    if budget_per_phase is not None and not 0 <= budget_per_phase <= 50:
        raise StateError("budget per phase must be between 0 and 50")
    with store.tx() as state:
        if enabled is not None:
            state.advisor.enabled = enabled
        if budget_per_phase is not None:
            state.advisor.budgetPerPhase = budget_per_phase
        return state.advisor.enabled, state.advisor.budgetPerPhase


def used_in_phase(store: Store, phase_id: str) -> int:
    return sum(1 for c in store.read().advisor.calls if c.phaseId == phase_id)


def consult(store: Store, node_id: str, question: str, reason: str) -> AdvisorCall:
    """Ask the advisor about a node. Refuses (without calling anything) when the advisor
    is off or the node's phase has used its budget."""
    question, reason = question.strip(), reason.strip()
    if not question or not reason:
        raise StateError("give both a question and the reason this decision needs the advisor")
    state = store.read()
    if not state.advisor.enabled:
        raise StateError("the advisor is off (turn it on with /dreamscope:advisor on); decide without it")
    node = state.nodes.get(node_id)
    if node is None:
        raise StateError(f"unknown node '{node_id}'")
    phase = store.phase_of(state, node)
    used = used_in_phase(store, phase.id)
    if used >= state.advisor.budgetPerPhase:
        raise StateError(f"advisor budget for {phase.id} is spent ({used}/{state.advisor.budgetPerPhase}); "
                         "decide without it")

    chain, n = [], node
    while n.parentId:
        n = state.nodes[n.parentId]
        chain.append(f"{n.id} {n.label}")
    digests = [f"- {state.blocks[b].label}: {state.blocks[b].digest}" for b in node.blockIds
               if b in state.blocks and state.blocks[b].digest]
    prompt = "\n".join([
        f"Plan node {node.id}: {node.label} (risk {node.risk})",
        f"Path: {' › '.join(reversed(chain))}" if chain else "",
        f"Acceptance: {node.acceptance}" if node.acceptance else "",
        *(["Context digests:", *digests] if digests else []),
        "", f"Why the orchestrator is asking: {reason}", "", f"Question: {question}",
    ])
    a = ask(prompt, SCHEMA, model=MODEL, effort="high", role="advisor", budget_usd=BUDGET_USD, system=SYSTEM)
    advice = f"{a.data.get('advice', '').strip()} (confidence: {a.data.get('confidence', '?')})"
    call = AdvisorCall(nodeId=node_id, reason=reason, costUsd=round(a.usd, 6), at=now(),
                       phaseId=phase.id, question=question, advice=advice, model=MODEL)
    with store.tx() as st:
        st.advisor.calls.append(call)
        st.ledger.append({"t": call.at, "kind": "advisor", "model": MODEL, "usd": call.costUsd,
                          "tokensIn": a.tokens_in, "tokensOut": a.tokens_out, "ref": node_id})
    return call
