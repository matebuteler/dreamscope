"""P4 guardrails: classification, the Haiku gate, escalation, checks run by the daemon."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from dreamscope import guardrails, runner
from dreamscope.models import Node, State
from dreamscope.scheduler import Scheduler
from dreamscope.store import Store

FAKE = Path(__file__).with_name("fake_claude.py")


def node(**kw) -> Node:
    base = dict(id="I1", label="Slugify helper", risk="low", acceptance="tests pass",
                check="python3 -m unittest tests.test_slug", allowPaths=["src/slug.py"],
                model="haiku", effort="low")
    base.update(kw)
    return Node(**base)


def decide(**kw):
    return guardrails.decide(State(), node(**kw))


def test_contained_task_runs_on_haiku():
    d = decide()
    assert (d.action, d.model, d.effort) == ("run", "haiku", "low")


@pytest.mark.parametrize("kw", [
    {"label": "Rotate API keys"},
    {"label": "CI credentials refresh"},
    {"label": "Update IAM role"},
    {"label": "Load config from .env"},
    {"label": "Deploy script", "allowPaths": [".github/workflows/deploy.yml"]},
    {"label": "Login form", "allowPaths": ["src/auth/login.py"]},
    {"label": "Key loader", "allowPaths": ["certs/server.pem"]},
    {"label": "Config tweak", "allowPaths": ["deploy/prod/values.yaml"]},
    {"label": "Cache tuning", "risk": "high"},
    {"label": "Cache tuning", "why": "touches the vault client"},
])
def test_sensitive_or_high_risk_is_held_for_opus(kw):
    d = decide(**kw)
    assert d.action == "hold" and d.reasons


@pytest.mark.parametrize("kw,reason", [
    ({"risk": "med"}, "risk is med"),
    ({"allowPaths": []}, "no allowPaths"),
    ({"allowPaths": ["**/*.py"]}, "too broad"),
    ({"allowPaths": ["../other/x.py"]}, "too broad"),
    ({"allowPaths": ["*"]}, "too broad"),
    ({"check": ""}, "no check command"),
])
def test_contained_problems_escalate_to_sonnet(kw, reason):
    d = decide(**kw)
    assert (d.action, d.model) == ("escalate", "sonnet")
    assert d.effort == "med"  # escalation raises low effort to med
    assert any(reason in r for r in d.reasons)


@pytest.mark.parametrize("label", ["Token count estimates", "REST API client", "Plugin authoring docs",
                                   "Environment variables doc"])
def test_benign_labels_pass(label):
    d = decide(label=label)
    assert d.action == "run", d.reasons


def test_known_false_positive_is_conservative():
    # "production" always counts as sensitive, even in "Production line chart": the gate errs
    # toward holding, and the orchestrator can reassign to Sonnet with one call.
    assert decide(label="Production line chart").action == "hold"


def test_sonnet_is_not_gated_but_acceptance_is_mandatory():
    assert decide(model="sonnet", label="Rotate API keys", risk="high").action == "run"
    d = decide(model="sonnet", acceptance="", check="")
    assert d.action == "hold" and "no acceptance" in d.reasons[0]


def test_project_extra_rules(tmp_path):
    (tmp_path / "guardrails.json").write_text(json.dumps({"keywords": [r"\bpayroll\b"], "paths": [r"^billing/"]}))
    rules = guardrails.Rules.load(tmp_path)
    assert guardrails.decide(State(), node(label="Payroll export"), rules).action == "hold"
    assert guardrails.decide(State(), node(allowPaths=["billing/x.py"]), rules).action == "hold"
    assert guardrails.decide(State(), node(), rules).action == "run"


def test_block_labels_count_toward_sensitivity():
    state = State()
    from dreamscope.models import Block
    state.blocks["B1"] = Block(id="B1", label="Prod credentials notes")
    assert guardrails.decide(state, node(blockIds=["B1"])).action == "hold"


def test_haiku_tool_rules_are_narrow():
    rules = runner.tool_rules(node(), "haiku")
    assert "Bash" not in rules
    assert "Bash(python3 -m unittest tests.test_slug)" in rules
    assert "Edit(src/slug.py)" in rules and "Write(src/slug.py)" in rules
    assert "Bash" in runner.tool_rules(node(), "sonnet")
    assert "Bash(git push *)" in runner.DISALLOWED and "WebFetch" in runner.DISALLOWED


def test_check_must_parse():
    with pytest.raises(ValueError):
        guardrails.check_argv('pytest "unclosed')


# ---- through the store and scheduler ----------------------------------

@pytest.fixture
def s(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i"],
                   cwd=root, check=True)
    monkeypatch.setenv("DREAMSCOPE_CLAUDE", f"{sys.executable} {FAKE}")
    monkeypatch.setenv("FAKE_SLEEP", "0.05")
    st = Store(root / ".dreamscope")
    st.upsert_node(label="Security chores")
    return st


def test_security_task_refused_for_haiku_and_escalated(s):
    """PLAN P4 'done when': a security-flavored task is refused for Haiku and escalated."""
    held = s.upsert_node(parent_id="P1", label="Rotate CI credentials", acceptance="new secret works",
                         check="true", allow_paths=[".github/workflows/ci.yml"], model="haiku", effort="low",
                         risk="high").id
    esc = s.upsert_node(parent_id="P1", label="Retry helper", acceptance="tests pass", check="true",
                        allow_paths=["out/**"], model="haiku", effort="low", risk="med").id
    ok = s.upsert_node(parent_id="P1", label="Slug helper", acceptance="tests pass", check="true",
                       allow_paths=["out/**"], model="haiku", effort="low").id
    res = s.dispatch()
    assert [h[0] for h in res.held] == [held]
    assert [e[0] for e in res.escalated] == [esc]
    assert {w.nodeId: w.model for w in res.queued} == {esc: "sonnet", ok: "haiku"}

    st = s.read()
    assert st.nodes[held].status == "blocked" and st.nodes[held].escalation["to"] == "opus"
    assert st.nodes[esc].model == "sonnet" and st.nodes[esc].escalation["from"] == "haiku"
    Scheduler(s, poll=0.02).run()
    assert s.read().nodes[esc].status == "done"

    # the orchestrator resolves the hold by reassigning explicitly; then it runs
    s.upsert_node(id=held, model="sonnet", effort="high")
    assert s.read().nodes[held].escalation is None
    res = s.dispatch(held)
    assert [w.model for w in res.queued] == ["sonnet"] and not res.held


def test_daemon_runs_the_check_and_overrides_the_worker(s):
    nid = s.upsert_node(parent_id="P1", label="Claims success", acceptance="tests pass",
                        check="false", allow_paths=["out/**"], model="haiku", effort="low").id
    s.dispatch()
    Scheduler(s, poll=0.02).run()
    n = s.read().nodes[nid]
    assert n.result["acceptance"]["passed"] is True  # the worker said so...
    assert n.result["check"]["exitCode"] == 1        # ...the daemon's own run disagreed
    assert n.status == "failed" and "check failed" in n.result["error"]


def test_check_runs_inside_the_worker_tree(s):
    nid = s.upsert_node(parent_id="P1", label="Writes a file", acceptance="file exists",
                        check="test -f out/I1.txt", allow_paths=["out/**"], model="haiku", effort="low").id
    s.dispatch()
    Scheduler(s, poll=0.02).run()
    n = s.read().nodes[nid]
    assert n.result["check"]["exitCode"] == 0 and n.status == "done" and n.result["verified"]


def test_haiku_out_of_scope_write_fails_the_node(s):
    nid = s.upsert_node(parent_id="P1", label="Strays outside", acceptance="STRAY", check="true",
                        allow_paths=["out/**"], model="haiku", effort="low").id
    s.dispatch()
    Scheduler(s, poll=0.02).run()
    n = s.read().nodes[nid]
    assert n.status == "failed" and n.result["outOfScope"] == ["stray.txt"]


def test_sonnet_out_of_scope_write_is_reported_not_failed(s):
    nid = s.upsert_node(parent_id="P1", label="Strays outside", acceptance="STRAY", check="true",
                        allow_paths=["out/**"], model="sonnet", effort="med").id
    s.dispatch()
    Scheduler(s, poll=0.02).run()
    n = s.read().nodes[nid]
    assert n.status == "done" and n.result["outOfScope"] == ["stray.txt"]


def test_passing_check_overrides_a_worker_that_could_not_verify(s):
    nid = s.upsert_node(parent_id="P1", label="Self-doubting worker", acceptance="FAIL (could not run)",
                        check="true", allow_paths=["out/**"], model="haiku", effort="low").id
    s.dispatch()
    Scheduler(s, poll=0.02).run()
    n = s.read().nodes[nid]
    assert n.result["acceptance"]["passed"] is False and n.result["check"]["exitCode"] == 0
    assert n.status == "done"
