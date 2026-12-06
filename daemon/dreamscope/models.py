"""Data model for dreamscope state (PLAN.md §6)."""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Status = Literal["todo", "running", "blocked", "done", "failed"]
Risk = Literal["low", "med", "high"]
Model = Literal["sonnet", "haiku"]
Effort = Literal["low", "med", "high", "xhigh"]

STATUSES: tuple[str, ...] = ("todo", "running", "blocked", "done", "failed")
RISKS: tuple[str, ...] = ("low", "med", "high")

# P1 / I3 / I3a / I3a1 / I3a1a ... : a phase, then items numbered across the
# whole tree, then sub-levels alternating lowercase letters and digits.
PHASE_RE = re.compile(r"^P[1-9]\d*$")
ITEM_RE = re.compile(r"^I[1-9]\d*(?:[a-z](?:[1-9]\d*)?)*$")

MAX_LABEL_WORDS = 8
MAX_LABEL_CHARS = 60


class StateError(ValueError):
    """A request the store refuses; the message is shown to the caller."""


def now() -> float:
    return round(time.time(), 3)


def estimate_tokens(text: str) -> int:
    """Rough token estimate (chars / 4). Shown with a '~' wherever it's displayed."""
    return (len(text) + 3) // 4


@dataclass
class Node:
    id: str
    label: str
    parentId: str | None = None
    status: Status = "todo"
    risk: Risk = "low"
    acceptance: str = ""
    check: str = ""  # command the runner executes to verify the work (exit 0 = pass)
    why: str = ""  # one line: why this was split off from its parent
    allowPaths: list[str] = field(default_factory=list)
    blockIds: list[str] = field(default_factory=list)
    model: Model | None = None    # worker model, assigned by the orchestrator
    effort: Effort | None = None
    result: dict[str, Any] | None = None  # last worker result (summary, acceptance, diff stat...)
    escalation: dict[str, Any] | None = None  # guardrail decision: {from, to, reasons, at}
    order: int = 0
    createdAt: float = field(default_factory=now)
    updatedAt: float = field(default_factory=now)

    @property
    def is_phase(self) -> bool:
        return bool(PHASE_RE.match(self.id))


WORKER_STATES: tuple[str, ...] = ("queued", "running", "done", "failed", "cancelled")
ACTIVE = ("queued", "running")
MODELS: tuple[str, ...] = ("sonnet", "haiku")
EFFORTS: tuple[str, ...] = ("low", "med", "high", "xhigh")
CLI_EFFORT = {"low": "low", "med": "medium", "high": "high", "xhigh": "xhigh"}


@dataclass
class Worker:
    id: str
    model: Model
    effort: Effort
    nodeId: str
    state: str = "queued"
    dispatchId: str = ""
    phaseOrder: int = 0        # position of the node's phase; earlier phases run first
    queuedAt: float = field(default_factory=now)
    startedAt: float | None = None
    finishedAt: float | None = None
    tokensIn: int = 0
    tokensOut: int = 0
    costUsd: float = 0.0
    worktree: str | None = None
    branch: str | None = None
    pid: int | None = None
    error: str = ""
    attempts: int = 1           # starts so far; a worker lost in a crash is re-queued once


@dataclass
class Block:
    id: str
    label: str
    tokens: int = 0
    tokensEstimated: bool = True
    pinned: bool = False
    digest: str = ""
    sources: list[str] = field(default_factory=list)
    createdAt: float = field(default_factory=now)


@dataclass
class Pools:
    sonnet: int = 2
    haiku: int = 4


@dataclass
class AdvisorCall:
    nodeId: str
    reason: str
    costUsd: float
    at: float = field(default_factory=now)
    phaseId: str = ""
    question: str = ""
    advice: str = ""
    model: str = "fable"


@dataclass
class Advisor:
    enabled: bool = False
    budgetPerPhase: int = 2
    calls: list[AdvisorCall] = field(default_factory=list)


@dataclass
class State:
    version: int = 0
    nodes: dict[str, Node] = field(default_factory=dict)
    workers: dict[str, Worker] = field(default_factory=dict)
    blocks: dict[str, Block] = field(default_factory=dict)
    pools: Pools = field(default_factory=Pools)
    advisor: Advisor = field(default_factory=Advisor)
    nextBlockSeq: int = 1
    nextWorkerSeq: int = 1
    # every model call dreamscope pays for: {t, kind: worker|ctx|advisor, model, usd, tokensIn, tokensOut, ref}
    ledger: list[dict[str, Any]] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> "State":
        adv = raw.get("advisor", {})
        return cls(
            version=raw.get("version", 0),
            nodes={k: Node(**v) for k, v in raw.get("nodes", {}).items()},
            workers={k: Worker(**v) for k, v in raw.get("workers", {}).items()},
            blocks={k: Block(**v) for k, v in raw.get("blocks", {}).items()},
            pools=Pools(**raw.get("pools", {})),
            advisor=Advisor(
                enabled=adv.get("enabled", False),
                budgetPerPhase=adv.get("budgetPerPhase", 2),
                calls=[AdvisorCall(**c) for c in adv.get("calls", [])],
            ),
            nextBlockSeq=raw.get("nextBlockSeq", 1),
            nextWorkerSeq=raw.get("nextWorkerSeq", 1),
            ledger=list(raw.get("ledger", [])),
        )
