"""P7: the Fable advisor is opt-in, budgeted per phase, logged, and visible in node details."""

import asyncio
import json
import sys
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from dreamscope import server
from dreamscope.store import Store

FAKE = Path(__file__).with_name("fake_claude.py")


@pytest.fixture
def s(tmp_path, monkeypatch):
    monkeypatch.setenv("DREAMSCOPE_CLAUDE", f"{sys.executable} {FAKE}")
    monkeypatch.setenv("FAKE_CALLS", str(tmp_path / "calls.jsonl"))
    st = Store(tmp_path / ".dreamscope")
    server.use_store(st)
    st.upsert_node(label="Storage")
    st.upsert_node(parent_id="P1", label="Replication policy", risk="high", acceptance="ADR merged")
    st.upsert_node(parent_id="P1", label="Pool sizing", acceptance="numbers agreed")
    st.upsert_node(label="Backups")
    st.upsert_node(parent_id="P2", label="Retention policy", acceptance="ADR merged")
    return st


def call(name, **args) -> str:
    return asyncio.run(server.mcp.call_tool(name, args)).content[0].text


def model_calls(tmp_path) -> list[dict]:
    p = tmp_path / "calls.jsonl"
    return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []


def consult(node="I1", q="Replication 2 or 3 on 3 nodes?"):
    return call("advisor_consult", node_id=node, question=q, reason="data-loss trade-off")


def test_off_by_default_and_never_calls_the_model(s, tmp_path):
    assert s.read().advisor.enabled is False
    for _ in range(3):
        with pytest.raises(ToolError, match="advisor is off"):
            consult()
    assert model_calls(tmp_path) == []
    assert s.read().advisor.calls == [] and s.read().ledger == []


def test_on_stays_within_budget_per_phase(s, tmp_path):
    assert call("set_advisor", enabled=True, budget_per_phase=2) == "advisor on, budget 2 call(s) per phase"
    out = consult("I1")
    assert "Prefer the smaller change." in out and "P1 1/2 used" in out
    consult("I2", "How big should the pool be?")
    with pytest.raises(ToolError, match="budget for P1 is spent"):
        consult("I1", "One more?")
    assert "P2 1/2 used" in consult("I3", "How long to keep backups?")  # another phase, own budget
    assert [c["model"] for c in model_calls(tmp_path)] == ["fable"] * 3
    st = s.read()
    assert len(st.advisor.calls) == 3
    assert [e["kind"] for e in st.ledger] == ["advisor"] * 3


def test_turning_it_off_again_stops_calls(s, tmp_path):
    call("set_advisor", enabled=True)
    consult()
    call("set_advisor", enabled=False)
    with pytest.raises(ToolError, match="advisor is off"):
        consult("I2")
    assert len(model_calls(tmp_path)) == 1


def test_calls_are_visible_in_node_details(s):
    call("set_advisor", enabled=True, budget_per_phase=1)
    consult("I1")
    details = call("worker_result", node_id="I1")
    assert "advisor (fable, $0.002) — reason: data-loss trade-off" in details
    assert "Q: Replication 2 or 3 on 3 nodes?" in details and "A: Prefer the smaller change." in details
    assert "advisor" not in call("worker_result", node_id="I2")


def test_needs_question_and_reason_and_a_real_node(s):
    call("set_advisor", enabled=True)
    with pytest.raises(ToolError, match="question and the reason"):
        call("advisor_consult", node_id="I1", question="x", reason=" ")
    with pytest.raises(ToolError, match="unknown node"):
        call("advisor_consult", node_id="I9", question="x", reason="y")
    with pytest.raises(ToolError):
        call("set_advisor", budget_per_phase=-1)


def test_advisor_state_survives_reload(s, tmp_path):
    call("set_advisor", enabled=True, budget_per_phase=3)
    consult()
    again = Store(tmp_path / ".dreamscope").read().advisor
    assert again.enabled and again.budgetPerPhase == 3 and again.calls[0].phaseId == "P1"


def test_view_shows_the_advisor(s):
    from dreamscope.view import build_view
    assert build_view(s.read())["advisor"]["enabled"] is False
    call("set_advisor", enabled=True, budget_per_phase=1)
    consult()
    v = build_view(s.read())["advisor"]
    assert v == {"enabled": True, "budgetPerPhase": 1, "calls": 1, "costUsd": 0.002}


def test_a_failed_call_uses_no_budget(s, monkeypatch):
    call("set_advisor", enabled=True, budget_per_phase=1)
    monkeypatch.setenv("FAKE_ADVISOR_FAIL", "1")
    with pytest.raises(ToolError, match="advisor failed"):
        consult()
    assert s.read().advisor.calls == []
    monkeypatch.delenv("FAKE_ADVISOR_FAIL")
    assert "P1 1/1 used" in consult()
