"""`dreamscope` command line: what the pane's keys (and a person in a shell) call.

    dreamscope status [NODE]       the tree as text
    dreamscope dispatch [NODE]     lint, then queue workers (like /run, minus the assignment step)
    dreamscope pause [NODE]        cancel queued and running workers under NODE
    dreamscope details NODE        the node's last worker result
    dreamscope primer [--hook]     what a fresh main session loads (plan + pinned/active digests)
    dreamscope ctx-delete ID       delete a context block everywhere
    dreamscope ctx-pin ID | ctx-unpin ID
    dreamscope ctx-summarize ID    have the context manager write the digest
    dreamscope ctx-merge ID ID...  merge blocks into the first
    dreamscope resume              restart the scheduler after a crash (adopts or re-queues workers)
    dreamscope costs [--json]      cost and token dashboard per model, kind and phase
    dreamscope export              the plan (and dream notes) as JSON, without run state
    dreamscope import FILE         load an exported plan into a project with no plan yet
    dreamscope view                print view.json (debugging)

State is found as the MCP server finds it: $DREAMSCOPE_DIR, else ./.dreamscope.
"""

from __future__ import annotations

import json
import sys

from mcp.server.mcpserver.exceptions import ToolError

from . import server
from .models import StateError
from .store import Store, default_state_dir
from .view import build_view


PLAN_FIELDS = ("label", "risk", "acceptance", "check", "why", "allowPaths", "model", "effort")
UPSERT_NAMES = {"allowPaths": "allow_paths"}


def export_plan(store: Store) -> dict:
    def strip(n: dict) -> dict:
        out = {"id": n["id"], **{k: n[k] for k in PLAN_FIELDS if n.get(k) not in (None, "", [])}}
        if n["children"]:
            out["children"] = [strip(c) for c in n["children"]]
        return out
    return {"format": "dreamscope-plan-1", "dream": store.dream_get(),
            "nodes": [strip(n) for n in store.tree_json()]}


def import_plan(store: Store, data: dict) -> str:
    if data.get("format") != "dreamscope-plan-1":
        raise ToolError("not a dreamscope plan export (format dreamscope-plan-1)")
    if store.read().nodes:
        raise ToolError("this project already has a plan: import only into an empty one")
    count = 0

    def add(n: dict, parent: str | None) -> None:
        nonlocal count
        store.upsert_node(id=n["id"], parent_id=parent,
                          **{UPSERT_NAMES.get(k, k): n[k] for k in PLAN_FIELDS if k in n})
        count += 1
        for c in n.get("children", []):
            add(c, n["id"])

    for n in data["nodes"]:
        add(n, None)
    if data.get("dream"):
        store.dream_save(data["dream"])
    return f"imported {count} node(s){' and the dream notes' if data.get('dream') else ''}"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return 0
    cmd, rest = args[0], args[1:]
    node = rest[0] if rest else None
    if cmd == "primer":
        # a hook runs this in every project: never create .dreamscope where there is none
        state_dir = default_state_dir()
        if not (state_dir / "state.json").exists():
            return 0
        st = Store(state_dir)
        if "--hook" in rest:  # a new session after a crash: pick the work back up
            from .scheduler import resume
            resume(st)
        print(st.primer(), end="")
        return 0
    store = Store()
    server.use_store(store)
    try:
        if cmd == "status":
            print(server.plan_get_tree(root=node))
        elif cmd == "dispatch":
            lint = server.plan_lint(root=node)
            if lint != "clean" and " 0 error(s)" not in f" {lint}":
                print(f"not dispatched: lint errors\n{lint}")
                return 1
            print(server.dispatch(node_id=node))
        elif cmd == "pause":
            print(server.run_cancel(node_id=node))
        elif cmd == "details":
            if not node:
                print("details needs a node id")
                return 2
            print(server.worker_result(node_id=node))
        elif cmd == "ctx-delete" and node:
            print(server.ctx_delete(id=node))
        elif cmd in ("ctx-pin", "ctx-unpin") and node:
            print(server.ctx_pin(id=node, pinned=cmd == "ctx-pin"))
        elif cmd == "ctx-summarize" and node:
            print(server.ctx_summarize(id=node))
        elif cmd == "ctx-merge" and len(rest) >= 2:
            print(server.ctx_merge(ids=rest))
        elif cmd == "resume":
            from .scheduler import resume
            hit = resume(store)
            print(f"scheduler restarted for {', '.join(hit)}" if hit else "nothing to resume")
        elif cmd == "costs":
            from .costs import report, summary
            print(json.dumps(summary(store.read()), indent=1) if "--json" in rest else report(store.read()))
        elif cmd == "export":
            print(json.dumps(export_plan(store), ensure_ascii=False, indent=1))
        elif cmd == "import" and node:
            print(import_plan(store, json.loads(open(node).read())))
        elif cmd == "view":
            print(json.dumps(build_view(store.read()), ensure_ascii=False, indent=1))
        else:
            print(f"unknown command '{cmd}'\n\n{__doc__.strip()}")
            return 2
    except (ToolError, StateError) as e:
        print(str(e))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
