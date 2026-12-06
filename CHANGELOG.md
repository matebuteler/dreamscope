# Changelog

## P0: Spike (2026-12-06)

- Added `SPIKE.md` with findings on the plugin format, headless workers, side-pane options and context deletion.
- Demo: a headless Haiku worker ran with `--effort low` and `--json-schema` and returned structured output plus cost ($0.001) and token usage.
- No code yet. Stopped for review before P1, as PLAN.md asks.

## P1: Daemon and state (2026-12-06)

- `daemon/dreamscope/`: data model (`models.py`), state store (`store.py`) and stdio MCP server (`server.py`).
- State lives in `.dreamscope/` under the project (`DREAMSCOPE_DIR` or `CLAUDE_PROJECT_DIR`), with its own `.gitignore` (`*`). Writes are locked and atomic, and every commit bumps `version`.
- MCP tools: `plan_upsert_node`, `plan_delete_node`, `plan_get_tree` (text/json), `ctx_list`, `ctx_create`, `ctx_get`, `ctx_delete`, `ctx_pin`, `ctx_summarize`, `set_pools`. Answers are compact text; block bodies are returned only with `ctx_get(full=true)`.
- Rules enforced: P/I/Ia/Ia1 ids that must fit their parent (auto-assigned when omitted), labels of ≤8 words, no reparenting, no deleting running subtrees, deleting a block detaches it from every node, block ids are never reused.
- Plugin packaging: `.claude-plugin/plugin.json`, `.mcp.json`, `bin/dreamscope-mcp` (`claude plugin validate .` passes).
- Tests: `cd daemon && ../.venv/bin/python -m pytest` runs 31 tests, including a 4-process concurrent-writer test and a real stdio MCP round trip.
- Demo: `claude -p --plugin-dir <repo> --model haiku` built and printed the tree below in a scratch repo through the plugin's MCP tools ($0.008):

  ```
  P1: Proxmox cluster
  ├─ I1: OS image building
  └─ I2: Storage (Ceph)
     └─ I2a: Disk inventory
  ```

- Not yet: `dispatch`, `worker_status`, `worker_result` (P3), `advisor_consult` (P7), automatic Haiku digests (P6).
