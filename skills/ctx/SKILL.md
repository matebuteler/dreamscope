---
name: ctx
description: List, file, pin, summarize, merge or delete dreamscope context blocks. Use for "/ctx" requests, or when the user wants material kept out of the main conversation.
argument-hint: "[list | delete B3 | pin B1 | unpin B1 | summarize B2 | merge B2 B3 [label] | file <what>]"
allowed-tools: mcp__plugin_dreamscope_dreamscope__ctx_list mcp__plugin_dreamscope_dreamscope__ctx_get mcp__plugin_dreamscope_dreamscope__ctx_delete mcp__plugin_dreamscope_dreamscope__ctx_pin mcp__plugin_dreamscope_dreamscope__ctx_summarize mcp__plugin_dreamscope_dreamscope__ctx_merge mcp__plugin_dreamscope_dreamscope__ctx_file
---

# /ctx: context blocks

Request: $ARGUMENTS

- Empty or `list`: call `ctx_list` and show its output as is.
- `delete ID…`: call `ctx_delete` for each block, then say which nodes each was detached from.
  Deleted blocks stay out of every later worker brief and every refreshed session.
- `pin ID` / `unpin ID`: call `ctx_pin` (pinned blocks load into every fresh or refreshed
  session).
- `summarize ID`: call `ctx_summarize` without a digest; the context manager writes it.
- `merge ID ID… [label]`: call `ctx_merge`.
- `file …`: hand the material (or what this conversation found about it) to `ctx_file`.
  Use a `source` like `chat:<topic>`. Set `side_task: true` when it's a side task, not part
  of the plan (an audit, a one-off investigation). Then drop the detail from your reply and
  only say which block it went to.

Reply in one or two lines per action. Never paste block bodies unless the user asks.
