"""Plan lint: the labeling and risk rules (PLAN.md §3) as deterministic checks.

/ground runs this after writing a tree and fixes every error before it
reports back. P4 adds the full guardrail classifier; the security keywords
here only make sure nothing security-flavored is left at risk=low.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from .models import Node, State

# Labels that name a leftover instead of a contained chunk of work.
VAGUE = re.compile(
    r"\b(misc|miscellaneous|stuff|things|other|others|various|etc|remaining|leftovers?|"
    r"tbd|todo|extras?)\b|\b(part|step|phase|item|task)\s*\d+\b",
    re.I,
)

# Scope the plan forbids for low-risk / Haiku work.
SECURITY = re.compile(
    r"\b(auth|authn|authz|authenticat\w*|authoriz\w*|oauth\d?|secrets?|credentials?|iam|passwords?|(access|auth|bearer|api|refresh) tokens?|api[ -]?keys?|ssh|tls|"
    r"certs?|certificates?|firewall|network polic(y|ies)|vpn|sudo|rbac|permissions?|"
    r"kms|vault|prod(uction)?(\s+config)?|ci credentials?)\b",
    re.I,
)

MAX_CHILDREN = 7


@dataclass(frozen=True)
class Issue:
    level: Literal["error", "warn"]
    node: str
    code: str
    msg: str

    def __str__(self) -> str:
        return f"{self.level.upper():5} {self.node:6} {self.code}: {self.msg}"


def _norm(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", label.lower()).strip()


def lint_state(state: State, root: str | None = None) -> list[Issue]:
    nodes = state.nodes
    kids: dict[str | None, list[Node]] = {}
    for n in nodes.values():
        kids.setdefault(n.parentId, []).append(n)

    scope: list[Node]
    if root is None:
        scope = list(nodes.values())
    else:
        scope, todo = [], [nodes[root]]
        while todo:
            n = todo.pop()
            scope.append(n)
            todo += kids.get(n.id, [])

    out: list[Issue] = []
    for n in sorted(scope, key=lambda x: x.id):
        children = kids.get(n.id, [])
        parent = nodes.get(n.parentId) if n.parentId else None

        if m := VAGUE.search(n.label):
            out.append(Issue("error", n.id, "label-vague",
                             f"'{m.group(0)}' names a leftover, not a contained chunk: say what the work is"))
        if parent and _norm(n.label) == _norm(parent.label):
            out.append(Issue("error", n.id, "label-echoes-parent", "label repeats its parent's"))
        if parent and not parent.is_phase and not n.why:
            out.append(Issue("error", n.id, "why-missing",
                             f"sub-item of {parent.id} needs `why`: one line on why it was split off"))

        if n.is_phase:
            if not children:
                out.append(Issue("error", n.id, "phase-empty", "a phase needs at least one item"))
        elif not children:  # a leaf item: something a worker will be handed
            if not n.acceptance:
                out.append(Issue("error", n.id, "acceptance-missing",
                                 "leaf needs an acceptance check (test, lint rule or verifiable output)"))
            if not n.allowPaths:
                out.append(Issue("warn", n.id, "paths-missing",
                                 "no allowPaths: the leaf can't go to a Haiku worker"))

        if n.model == "haiku" and not children:
            if n.risk != "low":
                out.append(Issue("error", n.id, "haiku-risk", f"risk {n.risk}: Haiku only takes low-risk work"))
            if not n.allowPaths or not n.acceptance:
                out.append(Issue("error", n.id, "haiku-unscoped",
                                 "Haiku needs both allowPaths and an acceptance check"))
        if not children and not n.is_phase and (n.model is None) != (n.effort is None):
            out.append(Issue("error", n.id, "worker-partial", "set both model and effort, or neither"))

        if len(children) > MAX_CHILDREN:
            out.append(Issue("warn", n.id, "too-many-children",
                             f"{len(children)} children: group them under fewer, named items"))
        seen: dict[str, str] = {}
        for c in children:
            key = _norm(c.label)
            if key in seen:
                out.append(Issue("error", c.id, "label-duplicate", f"same label as sibling {seen[key]}"))
            seen.setdefault(key, c.id)

        text = " ".join([n.label, n.acceptance, *n.allowPaths])
        if n.risk == "low" and (m := SECURITY.search(text)):
            out.append(Issue("error", n.id, "risk-understated",
                             f"mentions '{m.group(0)}' (security-sensitive) but risk is low: set med or high"))
    return out
