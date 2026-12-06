"""Guardrails (PLAN.md §3): risk classification and the Haiku gate.

Everything here is deterministic and runs before dispatch:

- `assess(node)` finds security-sensitive scope from keywords (label, why,
  acceptance, check, attached block labels) and from sensitive path patterns.
- `haiku_gate(node)` lists every reason a leaf may not go to Haiku.
- `decide(node)` turns that into a dispatch decision: run as assigned, escalate to
  Sonnet (contained problems), or hold for the orchestrator, i.e. Opus (sensitive or
  high-risk scope; it must reassign explicitly).

Extra keywords/paths can be added per project in `.dreamscope/guardrails.json`:
`{"keywords": ["payroll"], "paths": ["^billing/"]}` (regexes, case-insensitive).
"""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from .models import Node, State

KEYWORDS = re.compile(
    r"\b(auth|authn|authz|authenticat\w*|authoriz\w*|oauth\d?|secrets?|credentials?|iam|"
    r"passwords?|(access|auth|bearer|api|refresh) tokens?|api[ -]?keys?|ssh|tls|"
    r"certs?|certificates?|firewall|network polic(y|ies)|vpn|sudo|rbac|permissions?|"
    r"kms|vault|prod(uction)?(\s+config)?|ci credentials?)\b|(?<![\w.])\.env\b",
    re.I,
)

SENSITIVE_PATHS = re.compile(
    r"(^|/)\.env|(^|/)secrets?(/|$)|credential|\.pem$|\.key$|id_rsa|id_ed25519|"
    r"(^|/)\.github/workflows/|(^|/)\.gitlab-ci|(^|/)\.circleci/|jenkinsfile|"
    r"(^|/)iam(/|$)|(^|/)auth(/|$)|(^|/)prod(uction)?(/|$)|(^|/)\.aws(/|$)|(^|/)\.ssh(/|$)|"
    r"kubeconfig|networkpolic|(^|/)terraform/.*(iam|polic)",
    re.I,
)

BROAD = {"", "*", "**", "**/*", ".", "./", "/", "./**", "./*"}


@dataclass
class Rules:
    keywords: re.Pattern[str] = KEYWORDS
    extra_keywords: list[re.Pattern[str]] = field(default_factory=list)
    extra_paths: list[re.Pattern[str]] = field(default_factory=list)

    @classmethod
    def load(cls, state_dir: Path | None) -> "Rules":
        r = cls()
        f = state_dir / "guardrails.json" if state_dir else None
        if f and f.exists():
            raw = json.loads(f.read_text())
            r.extra_keywords = [re.compile(p, re.I) for p in raw.get("keywords", [])]
            r.extra_paths = [re.compile(p, re.I) for p in raw.get("paths", [])]
        return r


@dataclass
class Assessment:
    sensitive: list[str]          # why the scope is security-sensitive
    broad_paths: list[str]        # allowPaths too wide for a contained task


def assess(state: State, node: Node, rules: Rules | None = None) -> Assessment:
    rules = rules or Rules()
    text_parts = [node.label, node.why, node.acceptance, node.check]
    text_parts += [state.blocks[b].label for b in node.blockIds if b in state.blocks]
    text = " \n ".join(text_parts)
    hits: list[str] = []
    for pat in [rules.keywords, *rules.extra_keywords]:
        for m in pat.finditer(text):
            hits.append(f"mentions '{m.group(0)}'")
    for p in node.allowPaths:
        if SENSITIVE_PATHS.search(p) or any(x.search(p) for x in rules.extra_paths):
            hits.append(f"path '{p}' is security-sensitive")
    broad = [p for p in node.allowPaths
             if p.strip() in BROAD or p.startswith(("/", "~", "**/")) or ".." in p.split("/")]
    return Assessment(sensitive=list(dict.fromkeys(hits)), broad_paths=broad)


def haiku_gate(state: State, node: Node, rules: Rules | None = None) -> tuple[list[str], bool]:
    """Reasons this leaf can't go to Haiku, and whether any of them is serious
    (sensitive or high-risk scope), which means a hold for the orchestrator."""
    a = assess(state, node, rules)
    reasons = list(a.sensitive)
    serious = bool(a.sensitive) or node.risk == "high"
    if node.risk != "low":
        reasons.append(f"risk is {node.risk}")
    if not node.allowPaths:
        reasons.append("no allowPaths")
    reasons += [f"path '{p}' is too broad" for p in a.broad_paths]
    if not node.check:
        reasons.append("no check command (Haiku work must be machine-verifiable)")
    return reasons, serious


Action = Literal["run", "escalate", "hold"]


@dataclass
class Decision:
    action: Action
    model: str | None = None
    effort: str | None = None
    reasons: list[str] = field(default_factory=list)


def decide(state: State, node: Node, rules: Rules | None = None) -> Decision:
    if not node.acceptance and not node.check:
        return Decision("hold", reasons=["no acceptance check: every leaf needs one"])
    if node.model != "haiku":
        return Decision("run", node.model, node.effort)
    reasons, serious = haiku_gate(state, node, rules)
    if not reasons:
        return Decision("run", "haiku", node.effort)
    if serious:
        return Decision("hold", reasons=reasons)
    effort = node.effort if node.effort in ("med", "high", "xhigh") else "med"
    return Decision("escalate", "sonnet", effort, reasons)


def check_argv(check: str) -> list[str]:
    return shlex.split(check)


def bash_rules(check: str) -> list[str]:
    """Bash permission rules that let a worker run exactly its check command."""
    if not check.strip():
        return []
    cmd = " ".join(shlex.split(check))
    return [f"Bash({cmd})", f"Bash({cmd} *)"]
