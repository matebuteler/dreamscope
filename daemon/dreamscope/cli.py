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
    dreamscope view                print view.json (debugging)

State is found as the MCP server finds it: $DREAMSCOPE_DIR, else ./.dreamscope.
"""

from __future__ import annotations

import json
import sys

from mcp.server.mcpserver.exceptions import ToolError

from . import server
from .store import Store, default_state_dir
from .view import build_view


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
        print(Store(state_dir).primer(), end="")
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
        elif cmd == "view":
            print(json.dumps(build_view(store.read()), ensure_ascii=False, indent=1))
        else:
            print(f"unknown command '{cmd}'\n\n{__doc__.strip()}")
            return 2
    except ToolError as e:
        print(str(e))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
