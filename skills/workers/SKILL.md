---
name: workers
description: Set dreamscope worker pool limits per model, e.g. "sonnet=2 haiku=4", or show the current limits and workers.
argument-hint: "sonnet=N haiku=N"
allowed-tools: mcp__plugin_dreamscope_dreamscope__set_pools mcp__plugin_dreamscope_dreamscope__worker_status
---

# /workers

Arguments: $ARGUMENTS

- If they contain `sonnet=N` and/or `haiku=N`, call `set_pools` with those numbers
  (leave out a model that isn't mentioned).
- Otherwise call `set_pools` with no arguments to read the current limits.
- Then call `worker_status`.

Reply with the pools line and the workers summary line, nothing else.
