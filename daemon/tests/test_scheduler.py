"""Scheduler and worker runner, with a fake `claude` in a real git repo."""

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from dreamscope import server
from dreamscope.scheduler import Scheduler
from dreamscope.store import Store

FAKE = Path(__file__).with_name("fake_claude.py")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    for cmd in (["git", "init", "-q", "-b", "main"],
                ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init"]):
        subprocess.run(cmd, cwd=root, check=True)
    monkeypatch.setenv("DREAMSCOPE_CLAUDE", f"{sys.executable} {FAKE}")
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "fake.log"))
    monkeypatch.setenv("FAKE_SLEEP", "0.25")
    return root


@pytest.fixture
def s(repo):
    return Store(repo / ".dreamscope")


def leaf(s, parent, label, model="haiku", effort="low", acceptance="true", paths=("out/**",), check="true"):
    return s.upsert_node(parent_id=parent, label=label, model=model, effort=effort,
                         acceptance=acceptance, allow_paths=list(paths), check=check).id


def run(s):
    Scheduler(s, poll=0.02).run()


def fake_log(repo):
    return [json.loads(l) for l in (repo.parent / "fake.log").read_text().splitlines()]


def max_concurrency(events, model):
    cur = best = 0
    for e in sorted(events, key=lambda e: (e["t"], e["ev"] == "start")):  # ends before starts on ties
        if e["model"] != model:
            continue
        cur += 1 if e["ev"] == "start" else -1
        best = max(best, cur)
    return best


def test_pool_limits_hold_and_results_land(s, repo):
    s.set_pools(sonnet=2, haiku=4)
    s.upsert_node(label="Sample")
    ids = [leaf(s, "P1", f"Sonnet task {chr(65 + i)}", model="sonnet", effort="med") for i in range(6)]
    ids += [leaf(s, "P1", f"Haiku task {chr(65 + i)}") for i in range(10)]
    queued = s.dispatch().queued
    assert len(queued) == 16
    run(s)

    ev = fake_log(repo)
    assert max_concurrency(ev, "sonnet") == 2
    assert max_concurrency(ev, "haiku") == 4
    # the scheduler's own log agrees
    for line in (s.dir / "runs" / "events.jsonl").read_text().splitlines():
        r = json.loads(line)["running"]
        assert r["sonnet"] <= 2 and r["haiku"] <= 4

    st = s.read()
    for nid in ids:
        n = st.nodes[nid]
        assert n.status == "done"
        assert n.result["summary"] == f"did {nid}" and n.result["acceptance"]["passed"]
        assert n.result["costUsd"] == 0.01 and n.result["tokensIn"] == 150
    assert st.nodes["P1"].status == "done"  # rolled up
    assert all(w.state == "done" for w in st.workers.values())


def test_worker_changes_land_on_own_branch(s, repo):
    s.upsert_node(label="Sample")
    nid = leaf(s, "P1", "Write a file")
    s.dispatch()
    run(s)
    r = s.read().nodes[nid].result
    assert r["branch"].startswith(f"dreamscope/{nid}-W")
    shown = subprocess.run(["git", "show", f"{r['branch']}:out/{nid}.txt"], cwd=repo,
                           capture_output=True, text=True, check=True).stdout
    assert shown == "made by haiku\n"
    assert not (repo / "out").exists()  # main checkout untouched
    assert not any((s.dir / "worktrees").iterdir())  # worktree cleaned up
    assert "out/I1.txt" in (s.dir / "runs" / r["workerId"] / "diff.patch").read_text()


def test_only_allowlisted_paths_are_committed(s, repo):
    s.upsert_node(label="Sample")
    nid = leaf(s, "P1", "Write a file", acceptance="true STRAY")
    s.dispatch()
    run(s)
    r = s.read().nodes[nid].result
    files = subprocess.run(["git", "show", "--name-only", "--format=", r["branch"]], cwd=repo,
                           capture_output=True, text=True).stdout.split()
    assert files == [f"out/{nid}.txt"]
    assert r["outOfScope"] == ["stray.txt"]  # reported; __pycache__ is ignored as noise


def test_no_changes_leave_no_branch(s, repo):
    s.upsert_node(label="Sample")
    nid = leaf(s, "P1", "Read only report", paths=())
    s.dispatch()
    run(s)
    assert "branch" not in s.read().nodes[nid].result
    branches = subprocess.run(["git", "branch", "--list", "dreamscope/*"], cwd=repo,
                              capture_output=True, text=True).stdout
    assert branches.strip() == ""


def test_phases_run_in_order(s, repo):
    s.upsert_node(label="First phase")
    s.upsert_node(label="Second phase")
    a = [leaf(s, "P1", f"First {c}") for c in "ABC"]
    b = [leaf(s, "P2", f"Second {c}") for c in "AB"]
    s.dispatch()
    run(s)
    ev = fake_log(repo)
    last_p1_end = max(e["t"] for e in ev if e["node"] in a and e["ev"] == "end")
    first_p2_start = min(e["t"] for e in ev if e["node"] in b and e["ev"] == "start")
    assert first_p2_start >= last_p1_end


def test_failure_blocks_later_phases_and_can_be_retried(s, repo):
    s.upsert_node(label="First phase")
    s.upsert_node(label="Second phase")
    bad = leaf(s, "P1", "Flaky step", acceptance="FAIL on purpose", check="false")
    ok = leaf(s, "P1", "Fine step")
    later = leaf(s, "P2", "Depends on first")
    s.dispatch()
    run(s)
    st = s.read()
    assert st.nodes[bad].status == "failed"
    assert st.nodes[bad].result["blockers"] == ["it failed"]
    assert st.nodes[bad].result["check"]["exitCode"] == 1
    assert st.nodes[ok].status == "done"
    assert st.nodes[later].status == "blocked"
    assert st.nodes["P1"].status == "failed" and st.nodes["P2"].status == "blocked"

    s.upsert_node(id=bad, acceptance="true", check="true")  # fix it, then rerun everything not done
    queued = s.dispatch().queued
    assert {w.nodeId for w in queued} == {bad, later}
    run(s)
    assert {n.status for n in s.read().nodes.values()} == {"done"}


def test_crash_is_reported(s):
    s.upsert_node(label="Sample")
    nid = leaf(s, "P1", "Crashing task", acceptance="CRASH")
    s.dispatch()
    run(s)
    n = s.read().nodes[nid]
    assert n.status == "failed" and n.result["error"]


def test_previous_failure_goes_into_retry_brief(s):
    from dreamscope.runner import build_brief
    s.upsert_node(label="Sample")
    nid = leaf(s, "P1", "Flaky step", acceptance="FAIL")
    s.dispatch()
    run(s)
    st = s.read()
    brief = build_brief(st, st.nodes[nid], s.dir / "blocks")
    assert "Previous attempt (failed)" in brief and "blocker: it failed" in brief


def test_brief_has_context_and_ancestry(s):
    from dreamscope.runner import build_brief
    s.upsert_node(label="Proxmox cluster")
    s.upsert_node(parent_id="P1", label="Storage (Ceph)")
    b = s.ctx_create("Ceph notes", "replication 3 on NVMe")
    s.ctx_create("Unrelated block", "SHOULD NOT APPEAR")
    nid = s.upsert_node(parent_id="I1", label="Disk inventory", why="read-only discovery",
                        acceptance="pytest", allow_paths=["infra/disks/**"], block_ids=[b.id]).id
    st = s.read()
    brief = build_brief(st, st.nodes[nid], s.dir / "blocks")
    assert "P1 Proxmox cluster › I1 Storage (Ceph)" in brief
    assert "replication 3 on NVMe" in brief and "SHOULD NOT APPEAR" not in brief
    assert "`infra/disks/**`" in brief and "read-only discovery" in brief


def test_dispatch_rules(s):
    s.upsert_node(label="Sample")
    nid = s.upsert_node(parent_id="P1", label="Unassigned", acceptance="true").id
    with pytest.raises(Exception, match="assign model and effort"):
        s.dispatch()
    s.upsert_node(id=nid, model="sonnet", effort="high")
    s.dispatch()
    with pytest.raises(Exception, match="nothing to run"):
        s.dispatch()  # already queued


def test_cancel_queued(s):
    s.set_pools(haiku=1)
    s.upsert_node(label="Sample")
    leaf(s, "P1", "Task A")
    leaf(s, "P1", "Task B")
    s.dispatch()
    assert len(s.cancel()) == 2
    run(s)
    assert {w.state for w in s.read().workers.values()} == {"cancelled"}


def test_no_commit_repo_fails_cleanly(tmp_path, monkeypatch):
    root = tmp_path / "bare"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    monkeypatch.setenv("DREAMSCOPE_CLAUDE", f"{sys.executable} {FAKE}")
    st = Store(root / ".dreamscope")
    st.upsert_node(label="Sample")
    nid = leaf(st, "P1", "Task A")
    st.dispatch()
    run(st)
    assert "at least one commit" in st.read().nodes[nid].result["error"]


def test_dispatch_tool_starts_detached_scheduler(s):
    server.use_store(s)
    s.upsert_node(label="Sample")
    ids = [leaf(s, "P1", f"Task {c}") for c in "ABC"]
    out = asyncio.run(server.mcp.call_tool("dispatch", {})).content[0].text
    assert "queued 3 worker(s) (haiku=3)" in out
    deadline = time.time() + 20
    while time.time() < deadline and s.read().nodes["P1"].status != "done":
        time.sleep(0.1)
    assert s.read().nodes["P1"].status == "done", (s.dir / "scheduler.log").read_text()
    status = asyncio.run(server.mcp.call_tool("worker_status", {"all": True})).content[0].text
    assert "done=3" in status
    res = asyncio.run(server.mcp.call_tool("worker_result", {"node_id": ids[0]})).content[0].text
    assert "acceptance: PASS" in res and "branch: dreamscope/I1-W1" in res
