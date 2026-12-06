"""State store: one JSON file plus block bodies, under `.dreamscope/`.

Every change runs read-modify-write under an exclusive file lock, then
replaces state.json atomically, so the pane (P5) and workers (P3) can read it
at any time without seeing a half-written file. `version` goes up by one on
every committed change.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import guardrails
from .lint import Issue, lint_state
from .view import build_view
from .models import (
    ACTIVE,
    EFFORTS,
    ITEM_RE,
    MODELS,
    MAX_LABEL_CHARS,
    MAX_LABEL_WORDS,
    PHASE_RE,
    RISKS,
    STATUSES,
    Block,
    Node,
    State,
    StateError,
    Worker,
    estimate_tokens,
    now,
)



@dataclass
class DispatchResult:
    dispatchId: str
    queued: list[Worker] = field(default_factory=list)
    escalated: list[tuple[str, list[str]]] = field(default_factory=list)
    held: list[tuple[str, list[str]]] = field(default_factory=list)


def rollup(state: State) -> None:
    """Derive every parent's status from its children (bottom-up)."""
    kids: dict[str, list[Node]] = {}
    for n in state.nodes.values():
        if n.parentId:
            kids.setdefault(n.parentId, []).append(n)

    def depth(n: Node) -> int:
        d = 0
        while n.parentId:
            n, d = state.nodes[n.parentId], d + 1
        return d

    for n in sorted((n for n in state.nodes.values() if n.id in kids), key=depth, reverse=True):
        st = {c.status for c in kids[n.id]}
        n.status = ("running" if "running" in st else "failed" if "failed" in st
                    else "blocked" if "blocked" in st else "done" if st == {"done"} else "todo")


def default_state_dir() -> Path:
    if env := os.environ.get("DREAMSCOPE_DIR"):
        return Path(env)
    root = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    return Path(root) / ".dreamscope"


class Store:
    def __init__(self, state_dir: Path | str | None = None) -> None:
        self.dir = Path(state_dir) if state_dir else default_state_dir()
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "blocks").mkdir(exist_ok=True)
        gi = self.dir / ".gitignore"
        if not gi.exists():  # gitignored by default, without touching the repo's .gitignore
            gi.write_text("*\n")
        self.state_path = self.dir / "state.json"
        self.lock_path = self.dir / "state.lock"

    # ---- persistence -------------------------------------------------

    def _load(self) -> State:
        if not self.state_path.exists():
            return State()
        return State.from_json(json.loads(self.state_path.read_text()))

    def _save(self, state: State) -> None:
        tmp = self.state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state.to_json(), indent=1, sort_keys=True))
        os.replace(tmp, self.state_path)
        # the pane's view model, written after the state so it never runs ahead of it
        vtmp = self.dir / "view.json.tmp"
        vtmp.write_text(json.dumps(build_view(state), ensure_ascii=False))
        os.replace(vtmp, self.dir / "view.json")

    @contextmanager
    def _locked(self) -> Iterator[None]:
        with open(self.lock_path, "a") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    @contextmanager
    def tx(self) -> Iterator[State]:
        """Read-modify-write transaction. Raising inside it commits nothing."""
        with self._locked():
            state = self._load()
            yield state
            rollup(state)
            state.version += 1
            self._save(state)

    def read(self) -> State:
        with self._locked():
            return self._load()

    def _block_path(self, block_id: str) -> Path:
        return self.dir / "blocks" / f"{block_id}.md"

    # ---- plan tree ---------------------------------------------------

    @staticmethod
    def _check_label(label: str) -> str:
        label = " ".join(label.split())
        if not label:
            raise StateError("label must not be empty")
        if len(label) > MAX_LABEL_CHARS or len(label.split()) > MAX_LABEL_WORDS:
            raise StateError(
                f"label '{label}' is too long: use a few concrete words "
                f"(≤{MAX_LABEL_WORDS} words, ≤{MAX_LABEL_CHARS} chars)"
            )
        return label

    @staticmethod
    def _next_id(state: State, parent: Node | None) -> str:
        ids = state.nodes.keys()
        if parent is None:
            n = max((int(i[1:]) for i in ids if PHASE_RE.match(i)), default=0)
            return f"P{n + 1}"
        if parent.is_phase:  # items are numbered across the whole tree
            n = max((int(re.match(r"I(\d+)", i).group(1)) for i in ids if ITEM_RE.match(i)), default=0)
            return f"I{n + 1}"
        children = [i for i in ids if state.nodes[i].parentId == parent.id]
        if parent.id[-1].isdigit():  # I3 -> I3a, I3b ...
            used = {c[len(parent.id):] for c in children}
            for ch in "abcdefghijklmnopqrstuvwxyz":
                if ch not in used:
                    return parent.id + ch
            raise StateError(f"{parent.id} already has 26 sub-items")
        n = max((int(c[len(parent.id):]) for c in children), default=0)  # I3a -> I3a1 ...
        return f"{parent.id}{n + 1}"

    @staticmethod
    def _check_id_fits_parent(node_id: str, parent: Node | None) -> None:
        if parent is None:
            if not PHASE_RE.match(node_id):
                raise StateError(f"top-level node id must look like P1, got '{node_id}'")
            return
        if not ITEM_RE.match(node_id):
            raise StateError(f"item id must look like I3 / I3a / I3a1, got '{node_id}'")
        if parent.is_phase:
            if not re.fullmatch(r"I\d+", node_id):
                raise StateError(f"a phase's child must be a top-level item like I4, got '{node_id}'")
            return
        rest = node_id[len(parent.id):]
        ok = node_id.startswith(parent.id) and (
            re.fullmatch(r"[a-z]", rest) if parent.id[-1].isdigit() else re.fullmatch(r"[1-9]\d*", rest)
        )
        if not ok:
            raise StateError(f"'{node_id}' is not a valid child id of '{parent.id}'")

    def upsert_node(
        self,
        *,
        id: str | None = None,
        parent_id: str | None = None,
        label: str | None = None,
        status: str | None = None,
        risk: str | None = None,
        acceptance: str | None = None,
        check: str | None = None,
        why: str | None = None,
        allow_paths: list[str] | None = None,
        block_ids: list[str] | None = None,
        model: str | None = None,
        effort: str | None = None,
    ) -> Node:
        if model is not None and model not in MODELS:
            raise StateError(f"model must be one of {MODELS}")
        if effort is not None and effort not in EFFORTS:
            raise StateError(f"effort must be one of {EFFORTS}")
        if status is not None and status not in STATUSES:
            raise StateError(f"status must be one of {STATUSES}")
        if risk is not None and risk not in RISKS:
            raise StateError(f"risk must be one of {RISKS}")
        with self.tx() as state:
            if block_ids is not None:
                missing = [b for b in block_ids if b not in state.blocks]
                if missing:
                    raise StateError(f"unknown block ids: {missing}")

            node = state.nodes.get(id) if id else None
            if node is None:  # create
                if label is None:
                    raise StateError("label is required to create a node")
                parent = None
                if parent_id is not None:
                    parent = state.nodes.get(parent_id)
                    if parent is None:
                        raise StateError(f"unknown parent '{parent_id}'")
                node_id = id or self._next_id(state, parent)
                self._check_id_fits_parent(node_id, parent)
                siblings = [n for n in state.nodes.values() if n.parentId == parent_id]
                node = Node(id=node_id, parentId=parent_id, label=self._check_label(label),
                            order=max((s.order for s in siblings), default=-1) + 1)
                state.nodes[node_id] = node
            else:  # update
                if parent_id is not None and parent_id != node.parentId:
                    raise StateError("a node can't be moved; its id encodes its parent")
                if label is not None:
                    node.label = self._check_label(label)

            if status is not None:
                node.status = status  # type: ignore[assignment]
            if risk is not None:
                node.risk = risk  # type: ignore[assignment]
            if acceptance is not None:
                node.acceptance = acceptance.strip()
            if check is not None:
                check = check.strip()
                if check:
                    try:
                        guardrails.check_argv(check)
                    except ValueError as e:
                        raise StateError(f"check isn't a valid command: {e}") from None
                node.check = check
            if why is not None:
                node.why = " ".join(why.split())
            if allow_paths is not None:
                node.allowPaths = list(allow_paths)
            if block_ids is not None:
                node.blockIds = list(dict.fromkeys(block_ids))
            if model is not None:
                node.model = model  # type: ignore[assignment]
                node.escalation = None  # an explicit (re)assignment resolves a hold
            if effort is not None:
                node.effort = effort  # type: ignore[assignment]
            node.updatedAt = now()
            return node

    def delete_node(self, node_id: str) -> list[str]:
        """Delete a node and its whole subtree. Returns the deleted ids."""
        with self.tx() as state:
            if node_id not in state.nodes:
                raise StateError(f"unknown node '{node_id}'")
            doomed = [node_id]
            for nid in doomed:  # grows while iterating: breadth-first subtree walk
                doomed += [n.id for n in state.nodes.values() if n.parentId == nid]
            running = [n for n in doomed if state.nodes[n].status == "running"]
            if running:
                raise StateError(f"can't delete while running: {running}")
            for nid in doomed:
                del state.nodes[nid]
            return doomed

    def subtree(self, state: State, root: str | None) -> list[Node]:
        """Nodes under `root` (inclusive) in tree order; the whole tree when root is None."""
        out: list[Node] = []

        def walk(n: Node) -> None:
            out.append(n)
            for c in self.children(state, n.id):
                walk(c)

        for top in ([state.nodes[root]] if root else self.children(state, None)):
            walk(top)
        return out

    def phase_of(self, state: State, n: Node) -> Node:
        while n.parentId:
            n = state.nodes[n.parentId]
        return n

    def is_leaf(self, state: State, node_id: str) -> bool:
        return not any(n.parentId == node_id for n in state.nodes.values())

    # ---- dispatch queue ----------------------------------------------

    def dispatch(self, root: str | None = None) -> "DispatchResult":
        """Queue a worker for every todo/failed/blocked leaf under `root`.

        Each leaf passes the guardrails first (see guardrails.decide): it runs as
        assigned, is escalated from Haiku to Sonnet, or is held (status blocked)
        until the orchestrator reassigns it.
        """
        rules = guardrails.Rules.load(self.dir)
        with self.tx() as state:
            if root is not None and root not in state.nodes:
                raise StateError(f"unknown node '{root}'")
            busy = {w.nodeId for w in state.workers.values() if w.state in ACTIVE}
            leaves = [n for n in self.subtree(state, root)
                      if self.is_leaf(state, n.id) and not n.is_phase
                      and n.status in ("todo", "failed", "blocked") and n.id not in busy]
            if not leaves:
                raise StateError("nothing to run: no todo/failed leaves (or they're already queued)")
            unassigned = [n.id for n in leaves if not (n.model and n.effort)]
            if unassigned:
                raise StateError(f"assign model and effort first: {', '.join(unassigned)}")
            phases = self.children(state, None)
            res = DispatchResult(dispatchId=f"D{state.version + 1}")
            for n in leaves:
                d = guardrails.decide(state, n, rules)
                if d.action == "hold":
                    n.status = "blocked"
                    n.escalation = {"from": n.model, "to": "opus", "reasons": d.reasons, "at": now()}
                    res.held.append((n.id, d.reasons))
                    continue
                if d.action == "escalate":
                    n.escalation = {"from": n.model, "to": d.model, "reasons": d.reasons, "at": now()}
                    n.model, n.effort = d.model, d.effort  # type: ignore[assignment]
                    res.escalated.append((n.id, d.reasons))
                wid = f"W{state.nextWorkerSeq}"
                state.nextWorkerSeq += 1
                w = Worker(id=wid, model=n.model, effort=n.effort, nodeId=n.id,  # type: ignore[arg-type]
                           dispatchId=res.dispatchId, phaseOrder=phases.index(self.phase_of(state, n)))
                state.workers[wid] = w
                n.status = "todo"
                res.queued.append(w)
            return res

    def cancel(self, root: str | None = None) -> list[str]:
        """Cancel queued workers under `root` and mark running ones for the scheduler to kill."""
        with self.tx() as state:
            ids = {n.id for n in self.subtree(state, root)} if root else set(state.nodes)
            hit = []
            for w in state.workers.values():
                if w.nodeId in ids and w.state in ACTIVE:
                    if w.state == "queued":
                        w.state, w.finishedAt = "cancelled", now()
                    else:
                        w.error = "cancel requested"
                    hit.append(w.id)
            return hit

    def children(self, state: State, parent_id: str | None) -> list[Node]:
        kids = [n for n in state.nodes.values() if n.parentId == parent_id]
        return sorted(kids, key=lambda n: (n.order, n.id))

    def tree_json(self, root: str | None = None) -> list[dict[str, Any]]:
        state = self.read()

        def build(n: Node) -> dict[str, Any]:
            d = {k: v for k, v in n.__dict__.items() if k not in ("createdAt", "updatedAt", "order")}
            d["children"] = [build(c) for c in self.children(state, n.id)]
            return d

        if root is not None:
            if root not in state.nodes:
                raise StateError(f"unknown node '{root}'")
            return [build(state.nodes[root])]
        return [build(n) for n in self.children(state, None)]

    def tree_text(self, root: str | None = None) -> str:
        """Compact text tree in the style of PLAN.md §4.1 (worker glyphs come in P3/P5)."""
        state = self.read()
        if root is not None and root not in state.nodes:
            raise StateError(f"unknown node '{root}'")
        tops = [state.nodes[root]] if root else self.children(state, None)
        if not tops:
            return "(empty plan)"
        mark = {"todo": "", "running": " …", "blocked": " ⏸", "done": " ✓", "failed": " ✗"}

        def line(n: Node) -> str:
            extra = mark[n.status] + (f" [{n.risk}]" if n.risk != "low" else "")
            return f"{n.id}: {n.label}{extra}"

        out: list[str] = []

        def walk(n: Node, prefix: str) -> None:
            kids = self.children(state, n.id)
            for i, c in enumerate(kids):
                last = i == len(kids) - 1
                out.append(f"{prefix}{'└─ ' if last else '├─ '}{line(c)}")
                walk(c, prefix + ("   " if last else "│  "))

        for t in tops:
            out.append(line(t))
            walk(t, "")
        return "\n".join(out)

    def lint(self, root: str | None = None) -> list[Issue]:
        state = self.read()
        if root is not None and root not in state.nodes:
            raise StateError(f"unknown node '{root}'")
        return lint_state(state, root)

    # ---- dream notes -------------------------------------------------

    @property
    def dream_path(self) -> Path:
        return self.dir / "dream.md"

    def dream_get(self) -> str:
        return self.dream_path.read_text() if self.dream_path.exists() else ""

    def dream_save(self, notes: str, mode: str = "replace") -> int:
        """Replace or append to the dream notes. Returns the new estimated token count."""
        if mode not in ("replace", "append"):
            raise StateError("mode must be 'replace' or 'append'")
        notes = notes.strip()
        with self._locked():
            text = notes if mode == "replace" else "\n\n".join(filter(None, [self.dream_get().rstrip(), notes]))
            tmp = self.dream_path.with_suffix(".md.tmp")
            tmp.write_text(text + "\n" if text else "")
            os.replace(tmp, self.dream_path)
        return estimate_tokens(text)

    # ---- context blocks ----------------------------------------------

    def ctx_create(self, label: str, content: str = "", sources: list[str] | None = None,
                   pinned: bool = False) -> Block:
        label = self._check_label(label)
        with self.tx() as state:
            if any(b.label.lower() == label.lower() for b in state.blocks.values()):
                raise StateError(f"a block labelled '{label}' already exists")
            bid = f"B{state.nextBlockSeq}"
            state.nextBlockSeq += 1
            self._block_path(bid).write_text(content)
            block = Block(id=bid, label=label, tokens=estimate_tokens(content),
                          pinned=pinned, sources=list(sources or []))
            state.blocks[bid] = block
            return block

    def _get_block(self, state: State, block_id: str) -> Block:
        if block_id not in state.blocks:
            raise StateError(f"unknown block '{block_id}'")
        return state.blocks[block_id]

    def ctx_get(self, block_id: str) -> tuple[Block, str]:
        state = self.read()
        block = self._get_block(state, block_id)
        p = self._block_path(block_id)
        return block, p.read_text() if p.exists() else ""

    def ctx_list(self) -> list[Block]:
        return sorted(self.read().blocks.values(), key=lambda b: (not b.pinned, b.createdAt))

    def ctx_delete(self, block_id: str) -> list[str]:
        """Delete a block everywhere. Returns the node ids it was detached from."""
        with self.tx() as state:
            self._get_block(state, block_id)
            del state.blocks[block_id]
            detached = []
            for n in state.nodes.values():
                if block_id in n.blockIds:
                    n.blockIds.remove(block_id)
                    detached.append(n.id)
            self._block_path(block_id).unlink(missing_ok=True)
            return detached

    def ctx_append(self, block_id: str, text: str, source: str = "", digest: str | None = None) -> Block:
        """Append material to a block's body (with a source header) and update its counts."""
        with self.tx() as state:
            block = self._get_block(state, block_id)
            p = self._block_path(block_id)
            body = p.read_text() if p.exists() else ""
            stamp = time.strftime("%Y-%m-%d %H:%M")
            entry = f"## {source or 'note'} ({stamp})\n{text.strip()}\n"
            body = (body.rstrip() + "\n\n" + entry) if body.strip() else entry
            p.write_text(body)
            block.tokens = estimate_tokens(body)
            if source and source not in block.sources:
                block.sources.append(source)
            if digest is not None and digest.strip():
                block.digest = digest.strip()
            return block

    def ctx_merge(self, block_ids: list[str], label: str | None = None, digest: str = "") -> Block:
        """Merge blocks into the first: bodies concatenated, sources and pins combined,
        nodes that referenced any of them re-pointed at the survivor."""
        ids = list(dict.fromkeys(block_ids))
        if len(ids) < 2:
            raise StateError("merge needs at least two blocks")
        if label is not None:
            label = self._check_label(label)
        with self.tx() as state:
            blocks = [self._get_block(state, b) for b in ids]
            keep, rest = blocks[0], blocks[1:]
            if label and any(b.label.lower() == label.lower() for b in state.blocks.values()
                             if b.id not in ids):
                raise StateError(f"a block labelled '{label}' already exists")
            bodies = []
            for b in blocks:
                p = self._block_path(b.id)
                bodies.append(f"# {b.label}\n\n" + (p.read_text() if p.exists() else ""))
            merged = "\n\n".join(x.rstrip() for x in bodies) + "\n"
            self._block_path(keep.id).write_text(merged)
            keep.label = label or keep.label
            keep.tokens = estimate_tokens(merged)
            keep.pinned = any(b.pinned for b in blocks)
            keep.sources = list(dict.fromkeys(s for b in blocks for s in b.sources))
            keep.digest = digest.strip() or "\n".join(b.digest for b in blocks if b.digest)
            gone = {b.id for b in rest}
            for b in rest:
                del state.blocks[b.id]
                self._block_path(b.id).unlink(missing_ok=True)
            for n in state.nodes.values():
                if gone & set(n.blockIds):
                    n.blockIds = list(dict.fromkeys(keep.id if x in gone else x for x in n.blockIds))
            return keep

    def record_cost(self, kind: str, model: str, usd: float, tokens_in: int = 0, tokens_out: int = 0,
                    ref: str = "") -> None:
        with self.tx() as state:
            state.ledger.append({"t": now(), "kind": kind, "model": model, "usd": round(usd, 6),
                                 "tokensIn": tokens_in, "tokensOut": tokens_out, "ref": ref})

    def primer(self) -> str:
        """What a fresh or refreshed main session loads: the plan, pinned block digests and
        the digests of blocks attached to unfinished nodes. Nothing else, never block bodies."""
        state = self.read()
        if not state.nodes and not state.blocks:
            return ""
        open_nodes = [n for n in state.nodes.values() if n.status != "done"]
        active_ids = {b for n in open_nodes for b in n.blockIds}
        pinned = [b for b in state.blocks.values() if b.pinned]
        active = [b for b in state.blocks.values() if b.id in active_ids and not b.pinned]
        others = [b for b in state.blocks.values() if not b.pinned and b.id not in active_ids]
        out = ["# dreamscope context", "",
               "You are the dreamscope orchestrator for this project. The plan and context blocks live in "
               "the dreamscope MCP server; read more with plan_get_tree and ctx_get, and keep this "
               "session thin: hand findings to ctx_file (side_task=true for side tasks such as an "
               "audit) instead of keeping them in the conversation.", "", "## Plan", "```",
               self.tree_text(), "```"]

        def section(title: str, blocks: list[Block]) -> None:
            if not blocks:
                return
            out.extend(["", f"## {title}"])
            for b in sorted(blocks, key=lambda b: b.createdAt):
                out.append(f"- {b.id} {b.label} (~{b.tokens / 1000:.1f}k): {b.digest or '(no digest yet)'}")

        section("Pinned context", pinned)
        section("Context for open work", active)
        if others:
            out.extend(["", "## Other blocks (not loaded; ctx_get to read)",
                        ", ".join(f"{b.id} {b.label}" for b in sorted(others, key=lambda b: b.createdAt))])
        return "\n".join(out) + "\n"

    def ctx_pin(self, block_id: str, pinned: bool = True) -> Block:
        with self.tx() as state:
            block = self._get_block(state, block_id)
            block.pinned = pinned
            return block

    def ctx_summarize(self, block_id: str, digest: str) -> Block:
        """Store a digest for a block. The full material is kept; briefs use the digest.
        (P6 adds a Haiku summarizer that writes the digest automatically.)"""
        digest = digest.strip()
        if not digest:
            raise StateError("digest must not be empty")
        with self.tx() as state:
            block = self._get_block(state, block_id)
            block.digest = digest
            return block

    def set_pools(self, sonnet: int | None = None, haiku: int | None = None) -> dict[str, int]:
        for name, v in (("sonnet", sonnet), ("haiku", haiku)):
            if v is not None and not 0 <= v <= 32:
                raise StateError(f"{name} pool must be between 0 and 32")
        with self.tx() as state:
            if sonnet is not None:
                state.pools.sonnet = sonnet
            if haiku is not None:
                state.pools.haiku = haiku
            return {"sonnet": state.pools.sonnet, "haiku": state.pools.haiku}
