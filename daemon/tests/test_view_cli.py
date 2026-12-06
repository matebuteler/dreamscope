import json

import pytest

from dreamscope import cli
from dreamscope.models import Worker
from dreamscope.store import Store


@pytest.fixture
def s(tmp_path, monkeypatch):
    monkeypatch.setenv("DREAMSCOPE_DIR", str(tmp_path / ".dreamscope"))
    st = Store()
    st.upsert_node(label="Proxmox cluster")
    for label in ["CPU/RAM sizing", "OS image building", "Storage (Ceph)"]:
        st.upsert_node(parent_id="P1", label=label)
    st.upsert_node(parent_id="I2", label="User-level utilities", why="w")
    st.upsert_node(parent_id="I3", label="Disk inventory", why="w")
    st.upsert_node(parent_id="I3", label="Pool config draft", why="w")
    return st


def view(s):
    return json.loads((s.dir / "view.json").read_text())


def by_id(v):
    return {r["id"]: r for r in v["rows"]}


def test_view_written_on_every_commit_with_tree_prefixes(s):
    v = view(s)
    assert v["version"] == s.read().version
    assert [(r["prefix"] + r["id"]) for r in v["rows"]] == [
        "P1", "├─ I1", "├─ I2", "│  └─ I2a", "└─ I3", "   ├─ I3a", "   └─ I3b"]
    assert by_id(v)["I3b"]["ancestors"] == ["P1", "I3"]
    assert by_id(v)["I3"]["hasChildren"] and not by_id(v)["I3a"]["hasChildren"]


def test_glyphs_roll_up_and_marks(s):
    with s.tx() as st:
        st.workers["W1"] = Worker(id="W1", model="haiku", effort="low", nodeId="I3a", state="running")
        st.workers["W2"] = Worker(id="W2", model="sonnet", effort="high", nodeId="I1", state="running")
        st.workers["W3"] = Worker(id="W3", model="sonnet", effort="med", nodeId="I3b", state="done")
        st.nodes["I3b"].status = "done"
        st.nodes["I2a"].escalation = {"from": "haiku", "to": "opus", "reasons": ["x"]}
    rows = by_id(view(s))
    g = lambda nid: [x["glyph"] for x in rows[nid]["glyphs"]]  # noqa: E731
    assert g("I3a") == ["◆"] and g("I1") == ["●"]
    assert g("I3") == ["◆"]                     # rolls up the running child, not the finished one
    assert sorted(g("P1")) == sorted(["●", "◆", "★"])  # everything working beneath, plus the hold
    assert rows["I2a"]["held"] and g("I2a") == ["★"]
    assert rows["I3b"]["mark"] == "✓"
    assert rows["I1"]["glyphs"][0]["effort"] == "high"


def test_view_ctx_and_workers(s):
    s.ctx_create("Slurm scheduling", "x" * 400, pinned=True)
    v = view(s)
    assert v["ctx"]["totalTokens"] == 100 and v["ctx"]["rows"][0]["pinned"]
    assert v["pools"] == {"sonnet": 2, "haiku": 4}


def test_cli_status_details_and_unknown(s, capsys):
    assert cli.main(["status", "I3"]) == 0
    assert capsys.readouterr().out.startswith("I3: Storage (Ceph)")
    assert cli.main(["details", "I3a"]) == 0
    assert "no result yet" in capsys.readouterr().out
    assert cli.main(["nope"]) == 2
    assert cli.main(["details", "Z9"]) == 1


def test_cli_dispatch_refuses_on_lint_errors(s, capsys):
    assert cli.main(["dispatch", "I3"]) == 1  # leaves lack acceptance etc.
    assert "not dispatched: lint errors" in capsys.readouterr().out
    assert all(w.state != "queued" for w in s.read().workers.values())
