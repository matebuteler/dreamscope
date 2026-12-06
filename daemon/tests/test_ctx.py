"""P6: the context manager, block lifecycle, the primer, and the 'done when' path."""

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

from dreamscope import cli, ctxmgr, server
from dreamscope.runner import build_brief
from dreamscope.scheduler import Scheduler
from dreamscope.store import Store

FAKE = Path(__file__).with_name("fake_claude.py")


@pytest.fixture
def s(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i"],
                   cwd=root, check=True)
    monkeypatch.setenv("DREAMSCOPE_CLAUDE", f"{sys.executable} {FAKE}")
    monkeypatch.setenv("FAKE_SLEEP", "0.05")
    monkeypatch.setenv("DREAMSCOPE_DIR", str(root / ".dreamscope"))
    st = Store()
    server.use_store(st)
    return st


def call(name, **args) -> str:
    return asyncio.run(server.mcp.call_tool(name, args)).content[0].text


def test_side_task_gets_its_own_block(s):
    s.ctx_create("Slurm scheduling", "partitions gpu,cpu")
    out = call("ctx_file", material="commit 3f2a: removed AWS key from config.py", source="side:audit",
               hint="GH repo commit audit", side_task=True)
    assert "GH repo commit audit" in out and "removed AWS key" not in out  # answer stays thin
    labels = [b.label for b in s.ctx_list()]
    assert labels == ["Slurm scheduling", "GH repo commit audit"]
    b, body = s.ctx_get("B2")
    assert "removed AWS key" in body and b.sources == ["side:audit"] and b.digest


def test_material_lands_in_existing_block_and_digest_rolls(s):
    s.ctx_create("Worker results")
    ctxmgr.file_material(s, "first finding", "I1/W1")
    ctxmgr.file_material(s, "second finding", "I2/W2")
    [b] = s.ctx_list()
    _, body = s.ctx_get(b.id)
    assert "first finding" in body and "second finding" in body
    assert b.sources == ["I1/W1", "I2/W2"] and b.digest.startswith("digest after")
    assert b.tokens > 0 and b.tokensEstimated


def test_summarize_merge_and_ledger(s):
    s.ctx_create("AWS architecture", "vpc layout " * 50)
    s.ctx_create("AWS costs", "reserved instances " * 50)
    s.upsert_node(label="Cloud")
    nid = s.upsert_node(parent_id="P1", label="Cost review", block_ids=["B2"]).id
    assert call("ctx_summarize", id="B1").splitlines()[1].startswith("summary of")
    out = call("ctx_merge", ids=["B1", "B2"], label="AWS notes")
    assert "B1  AWS notes" in out
    assert [b.id for b in s.ctx_list()] == ["B1"]
    assert s.read().nodes[nid].blockIds == ["B1"]  # re-pointed at the survivor
    _, body = s.ctx_get("B1")
    assert "vpc layout" in body and "reserved instances" in body
    kinds = [(e["kind"], e["model"]) for e in s.read().ledger]
    assert kinds == [("ctx", "haiku"), ("ctx", "haiku")]


def test_worker_results_are_filed_automatically(s):
    s.upsert_node(label="Sample")
    s.upsert_node(parent_id="P1", label="Disk inventory", model="haiku", effort="low", acceptance="ok",
                  check="true", allow_paths=["out/**"])
    s.dispatch()
    Scheduler(s, poll=0.02).run()
    [b] = s.ctx_list()
    _, body = s.ctx_get(b.id)
    assert "Worker result for I1" in body and "did I1" in body
    assert {e["kind"] for e in s.read().ledger} == {"worker", "ctx"}


def test_filing_can_be_turned_off(s, monkeypatch):
    monkeypatch.setenv("DREAMSCOPE_CTX_FILING", "0")
    s.upsert_node(label="Sample")
    s.upsert_node(parent_id="P1", label="Disk inventory", model="haiku", effort="low", acceptance="ok",
                  check="true", allow_paths=["out/**"])
    s.dispatch()
    Scheduler(s, poll=0.02).run()
    assert s.ctx_list() == []


def test_primer_loads_only_pinned_and_active_digests(s):
    s.upsert_node(label="Cluster")
    s.ctx_create("Slurm scheduling", "BODY-SLURM", pinned=True)
    s.ctx_create("Ceph notes", "BODY-CEPH")
    s.ctx_create("Old research", "BODY-OLD")
    s.ctx_summarize("B1", "slurm digest")
    s.ctx_summarize("B2", "ceph digest")
    s.ctx_summarize("B3", "old digest")
    s.upsert_node(parent_id="P1", label="Storage layout", block_ids=["B2"])
    p = s.primer()
    assert "P1: Cluster" in p
    assert "B1 Slurm scheduling" in p and "slurm digest" in p          # pinned
    assert "B2 Ceph notes" in p and "ceph digest" in p                  # attached to open work
    assert "B3 Old research" in p and "old digest" not in p             # listed, not loaded
    assert "BODY-" not in p                                             # never bodies


def test_primer_cli_creates_nothing_in_unplanned_projects(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DREAMSCOPE_DIR", str(tmp_path / "nowhere" / ".dreamscope"))
    assert cli.main(["primer", "--hook"]) == 0
    assert capsys.readouterr().out == ""
    assert not (tmp_path / "nowhere").exists()


def test_done_when_deleted_side_task_block_stays_out_of_briefs_and_refresh(s, capsys):
    """PLAN P6: a side task creates its own block; deleting it keeps it out of later
    worker briefs and out of a refreshed main session."""
    s.upsert_node(label="Repo hygiene")
    nid = s.upsert_node(parent_id="P1", label="Rotate leaked key", acceptance="ok").id
    call("ctx_file", material="AUDIT-FINDING: key in commit 3f2a", source="side:audit",
         hint="GH repo commit audit", side_task=True)
    [audit] = s.ctx_list()
    s.upsert_node(id=nid, block_ids=[audit.id])
    s.ctx_pin(audit.id)
    st = s.read()
    assert "AUDIT-FINDING" in build_brief(st, st.nodes[nid], s.dir / "blocks")
    assert "GH repo commit audit" in s.primer()

    assert cli.main(["ctx-delete", audit.id]) == 0
    assert "detached from I1" in capsys.readouterr().out
    st = s.read()
    assert "AUDIT-FINDING" not in build_brief(st, st.nodes[nid], s.dir / "blocks")
    assert "commit audit" not in s.primer() and audit.id not in s.primer()
    assert not (s.dir / "blocks" / f"{audit.id}.md").exists()
