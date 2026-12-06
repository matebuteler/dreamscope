---
name: status
description: Show the dreamscope plan tree as text, with lint and context-block totals. Use when the user asks for plan status or the side pane isn't open.
argument-hint: "[node id]"
allowed-tools: mcp__plugin_dreamscope_dreamscope__plan_get_tree mcp__plugin_dreamscope_dreamscope__plan_lint mcp__plugin_dreamscope_dreamscope__ctx_list
---

# /status

1. Call `plan_get_tree` (with `root: "$ARGUMENTS"` if a node id was given, otherwise no root).
2. Call `plan_lint` with the same root, and `ctx_list`.
3. Reply with the tree verbatim in a code block, then one line each:
   - `Lint:` "clean", or the error/warning counts plus the first two error lines;
   - `Context:` the CONTEXT total line from `ctx_list`.

Add nothing else.
