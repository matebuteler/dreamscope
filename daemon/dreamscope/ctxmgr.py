"""Context manager (PLAN.md §5.4): a Haiku that files material into labelled blocks.

- `file_material`: new material (a worker result, or something the orchestrator hands
  over with ctx_file) goes into the block whose topic it fits, or a new block when none
  does. A side task always gets its own block. The block's rolling digest is updated.
- `summarize`: write a block's digest from its whole body.
- `merge`: merge blocks and write one digest for the result.

Token counts are estimates (chars/4), shown with "~" (SPIKE §5).
"""

from __future__ import annotations

import os

from .llm import ask
from .models import Block, StateError
from .store import Store

MODEL = os.environ.get("DREAMSCOPE_CTX_MODEL", "haiku")
MAX_INPUT_CHARS = 120_000  # what one call is shown of a body; the rest is cut from the middle

FILE_SCHEMA = {
    "type": "object",
    "properties": {
        "block_id": {"type": "string", "description": "An existing block's id to file into, or \"\" for a new block."},
        "new_label": {"type": "string", "description": "For a new block: 2-5 concrete words naming the topic. Else \"\"."},
        "digest": {"type": "string", "description": "The chosen block's updated digest: what it holds, <=120 words, "
                                                    "facts and decisions first."},
        "reason": {"type": "string", "description": "One line: why this block."},
    },
    "required": ["block_id", "new_label", "digest", "reason"],
}

DIGEST_SCHEMA = {
    "type": "object",
    "properties": {"digest": {"type": "string", "description": "<=120 words, facts and decisions first."}},
    "required": ["digest"],
}

SYSTEM = ("You are dreamscope's context manager. You keep labelled context blocks tidy: one topic per "
          "block, concrete labels, short digests that let an orchestrator decide whether it needs the "
          "full block. Never invent facts; digest only what the material says.")


def _clip(text: str, limit: int = MAX_INPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return text[:half] + "\n\n[… cut …]\n\n" + text[-half:]


def file_material(store: Store, material: str, source: str, hint: str = "", side_task: bool = False) -> Block:
    material = material.strip()
    if not material:
        raise StateError("nothing to file: material is empty")
    blocks = store.ctx_list()
    listing = "\n".join(f"- {b.id} \"{b.label}\": {b.digest or '(no digest)'}" for b in blocks) or "(none yet)"
    rules = ["File the material into the existing block whose topic it fits; if none fits, choose a new block."]
    if side_task:
        rules.append("This material comes from a SIDE TASK: it gets a NEW block of its own, unless a block "
                     "with the same side task already exists.")
    if hint:
        rules.append(f"The sender suggests the topic: \"{hint}\".")
    prompt = "\n".join([
        *rules, "",
        "Existing blocks:", listing, "",
        f"Material (source: {source}):", "<<<", _clip(material, 40_000), ">>>", "",
        "Answer with the block id (\"\" for new), the new label if new, and the chosen block's updated digest "
        "(merge its old digest with what this material adds).",
    ])
    a = ask(prompt, FILE_SCHEMA, model=MODEL, role="ctx-file", system=SYSTEM)
    store.record_cost("ctx", MODEL, a.usd, a.tokens_in, a.tokens_out, ref=f"file:{source}")
    known = {b.id for b in blocks}
    bid = a.data.get("block_id", "").strip()
    if side_task and bid in known and not hint:
        bid = ""  # a side task never lands in an unrelated block
    if bid not in known:
        label = (a.data.get("new_label") or hint or "Unfiled notes").strip()
        try:
            block = store.ctx_create(label)
        except StateError:
            # same label exists (or the label broke the rules): reuse or fall back
            existing = next((b for b in store.ctx_list() if b.label.lower() == label.lower()), None)
            block = existing or store.ctx_create(hint or f"Notes from {source}"[:60])
        bid = block.id
    return store.ctx_append(bid, material, source=source, digest=a.data.get("digest", ""))


def summarize(store: Store, block_id: str) -> Block:
    block, body = store.ctx_get(block_id)
    if not body.strip():
        raise StateError(f"{block_id} is empty: nothing to summarize")
    prompt = f"Write the digest of this context block \"{block.label}\".\n<<<\n{_clip(body)}\n>>>"
    a = ask(prompt, DIGEST_SCHEMA, model=MODEL, role="ctx-summarize", system=SYSTEM)
    store.record_cost("ctx", MODEL, a.usd, a.tokens_in, a.tokens_out, ref=f"summarize:{block_id}")
    return store.ctx_summarize(block_id, a.data["digest"])


def merge(store: Store, block_ids: list[str], label: str | None = None) -> Block:
    block = store.ctx_merge(block_ids, label)
    try:
        return summarize(store, block.id)
    except Exception:  # noqa: BLE001 - the merge stands; the concatenated digests remain
        return block
