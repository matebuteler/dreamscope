"""P8: resume after a crash. A real scheduler process is SIGKILLed mid-run."""

import json
import os
import signal
import subprocess
import sys
import time

import pytest

from dreamscope import cli
from dreamscope.runner import is_worker_alive
from dreamscope.scheduler import Scheduler, is_running, resume
from dreamscope.store import Store

from test_scheduler import fake_log, leaf, repo  # noqa: F401 - fixture

PKG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def s(repo):  # noqa: F811
    st = Store(repo / ".dreamscope")
    st.upsert_node(label="Sample")
    leaf(st, "P1", "Write the sample file")
    st.dispatch()
    return st


def wait(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("timed out")


def start_scheduler(s):
    env = {**os.environ, "PYTHONPATH": PKG}
    proc = subprocess.Popen([sys.executable, "-m", "dreamscope.scheduler", str(s.dir)], env=env)
    wait(lambda: (w := s.read().workers["W1"]).state == "running" and w.pid)
    return proc


def crash(proc):
    proc.send_signal(signal.SIGKILL)
    proc.wait()


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def finish(s):
    Scheduler(s, poll=0.02).run()
    return s.read()


def test_worker_outlives_the_scheduler_and_is_adopted(s, repo, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "1.0")
    crash(start_scheduler(s))
    pid = s.read().workers["W1"].pid
    assert alive(pid) and not is_running(s.dir)

    st = finish(s)
    w, n = st.workers["W1"], st.nodes["I1"]
    assert (w.state, n.status, w.attempts) == ("done", "done", 1)
    assert n.result["summary"] == "did I1" and n.result["branch"] == "dreamscope/I1-W1"
    assert [e["kind"] for e in st.ledger].count("worker") == 1
    assert [e["ev"] for e in fake_log(repo)] == ["start", "end"]  # never started twice
    assert "resumed: watching W1" in (s.dir / "scheduler.log").read_text()


def test_worker_that_finished_while_nobody_watched_is_finalized(s, repo, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "0.3")
    crash(start_scheduler(s))
    wait(lambda: (s.dir / "runs" / "W1" / "rc").exists())
    st = s.read()
    assert st.workers["W1"].state == "running"  # the state file still thinks so

    st = finish(s)
    assert st.workers["W1"].state == "done" and st.nodes["I1"].result["summary"] == "did I1"
    assert len(fake_log(repo)) == 2


def test_worker_killed_with_the_scheduler_is_requeued_once(s, repo, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "1.0")
    proc = start_scheduler(s)
    pid = s.read().workers["W1"].pid
    wait(lambda: (repo.parent / "fake.log").exists())  # the worker is under way
    os.killpg(pid, signal.SIGKILL)  # a reboot: everything dies at once
    crash(proc)
    wait(lambda: not is_worker_alive(pid, "W1"))

    monkeypatch.setenv("FAKE_SLEEP", "0.1")
    st = finish(s)
    w = st.workers["W1"]
    assert (w.state, w.attempts, st.nodes["I1"].status) == ("done", 2, "done")
    assert [e["ev"] for e in fake_log(repo)].count("start") == 2
    branches = subprocess.run(["git", "branch", "--list", "dreamscope/*"], cwd=repo,
                              capture_output=True, text=True).stdout.split()
    assert branches == ["dreamscope/I1-W1"]  # the half-done branch was replaced, not duplicated


def test_a_second_loss_fails_the_node(s):
    with s.tx() as state:
        w = state.workers["W1"]
        w.state, w.pid, w.attempts, w.startedAt = "running", None, 2, 1.0
    st = finish(s)
    assert st.workers["W1"].state == "failed" and st.workers["W1"].error == "lost twice in a crash"
    assert st.nodes["I1"].status == "failed"


def test_a_cancel_requested_before_the_crash_is_honoured(s):
    with s.tx() as state:
        w = state.workers["W1"]
        w.state, w.pid, w.error = "running", None, "cancel requested"
    st = finish(s)
    assert st.workers["W1"].state == "cancelled" and st.nodes["I1"].status == "todo"


def test_a_new_session_restarts_the_scheduler(s, repo, monkeypatch, capsys):
    assert not is_running(s.dir)
    monkeypatch.setenv("DREAMSCOPE_DIR", str(s.dir))
    assert cli.main(["primer", "--hook"]) == 0
    assert "Write the sample file" in capsys.readouterr().out
    wait(lambda: s.read().workers["W1"].state == "done")
    wait(lambda: not is_running(s.dir))
    assert resume(s) == []  # nothing left to resume
    assert cli.main(["resume"]) == 0 and "nothing to resume" in capsys.readouterr().out
