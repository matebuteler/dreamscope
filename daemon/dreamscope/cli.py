"""`dreamscope` command line: what the pane's keys (and a person in a shell) call.

    dreamscope status [NODE]       the tree as text
    dreamscope dispatch [NODE]     lint, then queue workers (like /run, minus the assignment step)
    dreamscope pause [NODE]        cancel queued and running workers under NODE
    dreamscope details NODE        the node's last worker result
    dreamscope view                print view.json (debugging)

State is found as the MCP server finds it: $DREAMSCOPE_DIR, else ./.dreamscope.
"""

from __future__ import annotations

import json
import sys

from mcp.server.mcpserver.exceptions import ToolError

from . import server
from .store import Store
from .view import build_view


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return 0
    cmd, rest = args[0], args[1:]
    node = rest[0] if rest else None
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
