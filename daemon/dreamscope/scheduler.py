"""Scheduler: a single background process that runs queued workers within pool limits.

The state file is the queue. `dispatch` adds queued workers, then calls
`ensure_running()`, which starts this process unless one already holds the lock.
It exits once nothing is queued or running. Rules:
- at most `pools[model]` workers of a model run at once;
- within one dispatch, a phase starts only when every earlier phase's workers
  have finished; if one of them failed, the later ones are marked blocked.
"""

from __future__ import annotations

import fcntl
import json
from concurrent.futures import Future, ThreadPoolExecutor
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import runner
from .models import Worker, now
from .store import Store

BUDGET_USD = {"sonnet": float(os.environ.get("DREAMSCOPE_BUDGET_SONNET", "2.0")),
              "haiku": float(os.environ.get("DREAMSCOPE_BUDGET_HAIKU", "0.5"))}


class Scheduler:
    def __init__(self, store: Store, poll: float = 0.2) -> None:
        self.store = store
        self.poll = poll
        self.procs: dict[str, subprocess.Popen[bytes]] = {}
        self.adopted: dict[str, int] = {}  # wid -> pid of workers a dead scheduler started
        self.lock_fh = open(store.dir / "scheduler.lock", "a")
        self.filing: list[Future[object]] = []
        self.filer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ctx-filer")
        self.events = store.dir / "runs" / "events.jsonl"
        self.events.parent.mkdir(parents=True, exist_ok=True)

    # ---- locking -----------------------------------------------------

    def try_lock(self) -> bool:
        try:
            fcntl.flock(self.lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False

    def unlock(self) -> None:
        fcntl.flock(self.lock_fh, fcntl.LOCK_UN)

    # ---- steps -------------------------------------------------------

    def log(self, event: str, w: Worker, running: dict[str, int]) -> None:
        with open(self.events, "a") as fh:
            fh.write(json.dumps({"t": now(), "event": event, "worker": w.id, "node": w.nodeId,
                                 "model": w.model, "running": running}) + "\n")

    def adopt_orphans(self) -> None:
        """Resume after a crash: pick up workers a dead scheduler left 'running'.

        - still alive: watch it, and finalize it when it ends;
        - finished while nobody watched (its exit code is on disk): finalize it now;
        - killed with it (a reboot, a killed process group): discard its worktree and re-queue
          it once; a second loss fails the node.
        """
        with self.store.tx() as state:
            for w in state.workers.values():
                if w.state != "running" or w.id in self.procs or w.id in self.adopted:
                    continue
                if runner.is_worker_alive(w.pid, w.id) or runner.exit_code(self.store.dir, w.id) is not None:
                    self.adopted[w.id] = w.pid or 0
                    continue
                runner.discard(self.store.dir, w)
                if w.error == "cancel requested":
                    w.state, w.finishedAt, w.error = "cancelled", now(), "cancelled"
                    state.nodes[w.nodeId].status = "todo"
                elif w.attempts < 2:
                    w.state, w.pid, w.startedAt, w.attempts = "queued", None, None, w.attempts + 1
                    w.error = "re-queued: lost in a crash"
                    state.nodes[w.nodeId].status = "todo"
                else:
                    w.state, w.finishedAt, w.error = "failed", now(), "lost twice in a crash"
                    state.nodes[w.nodeId].status = "failed"
                    state.nodes[w.nodeId].result = {"workerId": w.id, "ok": False, "error": w.error}
        with open(self.store.dir / "scheduler.log", "a") as fh:
            if self.adopted:
                fh.write(f"resumed: watching {', '.join(sorted(self.adopted))}\n")

    def _returncode(self, wid: str) -> int | None:
        """None while the worker runs; its exit code once it has ended."""
        if wid in self.procs:
            return self.procs[wid].poll()
        if runner.is_worker_alive(self.adopted[wid], wid):
            return None
        rc = runner.exit_code(self.store.dir, wid)
        return 1 if rc is None else rc  # ended without a word: a failure

    def reap(self) -> None:
        for wid in [*self.procs, *self.adopted]:
            rc = self._returncode(wid)
            if rc is None:
                continue
            self.procs.pop(wid, None)
            self.adopted.pop(wid, None)
            st = self.store.read()
            w = st.workers[wid]
            node = st.nodes.get(w.nodeId)
            try:
                res = runner.finalize(self.store.dir, w, rc, node)
            except Exception as e:  # noqa: BLE001 - a broken finalize must not kill the loop
                res = {"workerId": wid, "ok": False, "error": f"finalize: {e}"}
            with self.store.tx() as state:
                w = state.workers[wid]
                node = state.nodes.get(w.nodeId)
                cancelled = w.error == "cancel requested"
                w.state = "cancelled" if cancelled else ("done" if res["ok"] else "failed")
                w.finishedAt = now()
                w.costUsd = res.get("costUsd", 0.0)
                w.tokensIn, w.tokensOut = res.get("tokensIn", 0), res.get("tokensOut", 0)
                w.error = "cancelled" if cancelled else res.get("error", "")
                if node:
                    node.result = res
                    node.status = "todo" if cancelled else ("done" if res["ok"] else "failed")
                running = self._running(state)
                label = node.label if node else w.nodeId
            self.log("end", w, running)
            if res.get("costUsd"):
                self.store.record_cost("worker", w.model, res["costUsd"], res.get("tokensIn", 0),
                                       res.get("tokensOut", 0), ref=f"{w.nodeId}/{wid}")
            if not cancelled and os.environ.get("DREAMSCOPE_CTX_FILING", "1") != "0":
                self.filing.append(self.filer.submit(self._file_result, w.nodeId, wid, label, res))

    def _file_result(self, node_id: str, wid: str, label: str, res: dict) -> None:
        """Hand a worker's result to the context manager (Haiku), which files it into a block."""
        from . import ctxmgr
        parts = [f"Worker result for {node_id} \"{label}\" ({'done' if res.get('ok') else 'failed'}).",
                 res.get("summary") or res.get("error") or ""]
        parts += [f"Follow-up: {x}" for x in res.get("followups") or []]
        parts += [f"Blocker: {x}" for x in res.get("blockers") or []]
        try:
            ctxmgr.file_material(self.store, "\n".join(p for p in parts if p), source=f"{node_id}/{wid}")
        except Exception as e:  # noqa: BLE001 - filing is best effort; the result is on the node already
            with open(self.store.dir / "scheduler.log", "a") as fh:
                fh.write(f"ctx filing for {node_id}/{wid} failed: {e}\n")

    def kill_cancelled(self) -> None:
        for w in self.store.read().workers.values():
            if w.state == "running" and w.error == "cancel requested":
                pid = self.procs[w.id].pid if w.id in self.procs else self.adopted.get(w.id)
                if not pid:
                    continue
                try:
                    os.killpg(pid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    pass

    @staticmethod
    def _running(state) -> dict[str, int]:
        counts = {m: 0 for m in ("sonnet", "haiku")}
        for w in state.workers.values():
            if w.state == "running":
                counts[w.model] += 1
        return counts

    def start_eligible(self) -> None:
        to_start: list[Worker] = []
        with self.store.tx() as state:
            running = self._running(state)
            queued = sorted((w for w in state.workers.values() if w.state == "queued"),
                            key=lambda w: (w.phaseOrder, w.queuedAt, int(w.id[1:])))
            for w in queued:
                earlier = [o for o in state.workers.values()
                           if o.dispatchId == w.dispatchId and o.phaseOrder < w.phaseOrder]
                if any(o.state in ("failed", "cancelled") for o in earlier):
                    w.state, w.finishedAt, w.error = "cancelled", now(), "blocked: an earlier phase failed"
                    state.nodes[w.nodeId].status = "blocked"
                    continue
                if any(o.state in ("queued", "running") for o in earlier):
                    continue
                if running[w.model] >= getattr(state.pools, w.model):
                    continue
                running[w.model] += 1
                w.state, w.startedAt = "running", now()
                w.branch = f"dreamscope/{w.nodeId}-{w.id}"
                w.worktree = str(self.store.dir / "worktrees" / w.id)
                state.nodes[w.nodeId].status = "running"
                to_start.append(w)
            snapshot = state

        for w in to_start:
            self.log("start", w, self._running(snapshot))
            try:
                prepared = runner.prepare(self.store.dir, snapshot, w, BUDGET_USD[w.model])
                proc = runner.spawn(prepared, w)
            except Exception as e:  # noqa: BLE001
                with self.store.tx() as state:
                    sw = state.workers[w.id]
                    sw.state, sw.finishedAt, sw.error = "failed", now(), f"start: {e}"
                    state.nodes[w.nodeId].status = "failed"
                    state.nodes[w.nodeId].result = {"workerId": w.id, "ok": False, "error": sw.error}
                    running = self._running(state)
                self.log("end", w, running)
                continue
            self.procs[w.id] = proc
            with self.store.tx() as state:
                state.workers[w.id].pid = proc.pid

    def busy(self) -> bool:
        self.filing = [f for f in self.filing if not f.done()]
        return (bool(self.procs) or bool(self.adopted) or bool(self.filing)
                or any(w.state == "queued" for w in self.store.read().workers.values()))

    def run(self) -> int:
        if not self.try_lock():
            return 0  # another scheduler is running
        self.adopt_orphans()
        while True:
            self.reap()
            self.kill_cancelled()
            self.start_eligible()
            if not self.busy():
                # Release, then look again: a dispatch may have queued work while we were
                # deciding to exit, and its own scheduler gave up because we held the lock.
                self.unlock()
                if not self.busy() or not self.try_lock():
                    return 0
            time.sleep(self.poll)


def ensure_running(state_dir: Path) -> None:
    """Start a detached scheduler for `state_dir` (a no-op if one is already running)."""
    pkg_root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [str(pkg_root), os.environ.get("PYTHONPATH")]))}
    log = open(state_dir / "scheduler.log", "ab")
    subprocess.Popen([sys.executable, "-m", "dreamscope.scheduler", str(state_dir)],
                     env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)


def is_running(state_dir: Path) -> bool:
    """Does a scheduler hold the lock for `state_dir`?"""
    lock = state_dir / "scheduler.lock"
    if not lock.exists():
        return False
    with open(lock, "a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fh, fcntl.LOCK_UN)
        return False


def resume(store: Store) -> list[str]:
    """After a crash: if workers are queued or 'running' but no scheduler holds the lock,
    start one (it adopts, finalizes or re-queues the orphans). Returns the workers it covers."""
    pending = sorted((w.id for w in store.read().workers.values() if w.state in ("queued", "running")),
                     key=lambda x: int(x[1:]))
    if pending and not is_running(store.dir):
        ensure_running(store.dir)
        return pending
    return []


def main() -> None:
    state_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    sys.exit(Scheduler(Store(state_dir)).run())


if __name__ == "__main__":
    main()
