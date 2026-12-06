"""One-shot, tool-less `claude -p` calls with structured output, for dreamscope's own
helpers (the Haiku context manager, the Fable advisor). Not for workers (runner.py)."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from typing import Any

from .runner import claude_argv


@dataclass
class Answer:
    data: dict[str, Any]
    usd: float
    tokens_in: int
    tokens_out: int


class LLMError(RuntimeError):
    pass


def ask(prompt: str, schema: dict[str, Any], *, model: str, effort: str = "low", role: str,
        budget_usd: float = 0.25, timeout: int = 300, system: str = "") -> Answer:
    argv = [*claude_argv(), "-p", "--model", model, "--effort", effort,
            "--output-format", "json", "--json-schema", json.dumps(schema),
            "--tools", "", "--strict-mcp-config", "--setting-sources", "",
            "--no-session-persistence", "--max-budget-usd", f"{budget_usd:.2f}"]
    if system:
        argv += ["--append-system-prompt", system]
    env = {**os.environ, "DREAMSCOPE_ROLE": role}
    env.pop("CLAUDECODE", None)
    try:
        r = subprocess.run(argv, input=prompt, capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired as e:
        raise LLMError(f"{role}: timed out after {timeout}s") from e
    try:
        out = json.loads(r.stdout)
    except json.JSONDecodeError as e:
        raise LLMError(f"{role}: no JSON result (exit {r.returncode}): {(r.stderr or r.stdout)[-500:]}") from e
    data = out.get("structured_output")
    if not isinstance(data, dict):
        raise LLMError(f"{role}: no structured output: {str(out.get('result'))[:300]}")
    usage = out.get("usage") or {}
    tin = sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    return Answer(data, float(out.get("total_cost_usd") or 0), tin, int(usage.get("output_tokens") or 0))
