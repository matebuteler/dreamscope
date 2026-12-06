# SPIKE.md: P0 findings

Date: 2026-12-06. Claude Code 2.1.337, on WSL2 (Linux 6.18), Python 3.14.
Sources: `claude --help`, a live headless test, the mod API types bundled with this
build, and the docs at code.claude.com (plugins, hooks, CLI reference, headless,
Agent SDK, sub-agents, statusline, mcp, context-window).

## TL;DR

| Question | Answer | Effect on PLAN |
|---|---|---|
| Plugin format | `.claude-plugin/plugin.json` + `skills/`, `agents/`, `hooks/hooks.json`, `.mcp.json`, `bin/` | Use `skills/` instead of `commands/` |
| Headless worker with model + effort | Yes. `claude -p --model haiku --effort low --json-schema … --output-format json` (verified live) | Works as planned |
| Structured result + cost | Yes. `structured_output`, `total_cost_usd`, `usage`, `modelUsage` | The cost dashboard (P8) is cheap to build |
| Native side pane | Yes, through a **mod** (a TS hooks module in the plugin) that draws a `Pane` in the terminal, Desktop Code tab and VS Code | Replaces tmux/Ink/Textual, but see the **WSL blocker** |
| Real context deletion | A mod can rewrite the running conversation (`$.session.load`) | `/refresh` can become a real "drop block" |

## 1. Plugin format

```
dreamscope/
├─ .claude-plugin/plugin.json      # name (required), version, description, author, types
├─ skills/<name>/SKILL.md          # slash commands: /dreamscope:dream, :ground, :run …
├─ agents/*.md                     # orchestrator + worker agent definitions
├─ hooks/hooks.json                # command hooks ("hooks": {...}) and/or mod modules ("modules": [...])
├─ hooks/register.tsx              # mod: pane, status, /commands, key handling
├─ .mcp.json                       # daemon as a stdio MCP server, ${CLAUDE_PLUGIN_ROOT} in args
└─ bin/                            # added to Bash PATH (e.g. `dreamscope` CLI)
```

- `commands/` is legacy. Skills under `skills/` are invoked as `/<plugin>:<skill>`, so the
  plan's `/dream` becomes `/dreamscope:dream`. A mod can also register bare `/dream`
  through `$.command.register`.
- `${CLAUDE_PLUGIN_ROOT}` changes on every version. Keep persistent data in
  `${CLAUDE_PLUGIN_DATA}` or, as planned, in `.dreamscope/` at the repo root.
- MCP tools appear as `mcp__plugin_dreamscope_<server>__<tool>`. Output is capped by
  `MAX_MCP_OUTPUT_TOKENS` (25k by default), so tools must return digests and never
  raw worker output. That fits the thin-session design.
- Dev loop: `claude --plugin-dir ./dreamscope`, `claude plugin validate`, `/reload-plugins`.

## 2. Hooks

- `SessionStart` stdout / `additionalContext` injects context. Use it to load pinned and
  active block digests. Matchers `clear|compact` let it reload digests after a reset.
- `PreCompact` stdout sets the compaction instructions ("keep only plan tree + live
  block digests"). Command hooks can't trigger compaction or `/clear`; a mod can (§5).
- `PreToolUse` on the `Agent` tool / `SubagentStart` is a second enforcement point for
  the Haiku guardrails, alongside the daemon's pre-dispatch check.

## 3. Workers

Verified live:

```
claude -p "<brief>" --model haiku --effort low --output-format json \
  --json-schema '<schema>' --tools "" --strict-mcp-config \
  --no-session-persistence --max-budget-usd 0.05
→ total_cost_usd 0.00103, usage{…}, modelUsage{"claude-haiku-5-5":{…}}, session_id
```

Flags that map directly onto the plan:

| Plan need | Flag |
|---|---|
| model / effort | `--model sonnet\|haiku`, `--effort low\|medium\|high\|xhigh\|max` |
| structured result | `--json-schema` → `structured_output` |
| path allowlist | `--tools`, `--allowedTools "Edit(src/disk/**)"`, `--disallowedTools`, `--add-dir` |
| only attached context | `--bare` (no CLAUDE.md, hooks or user MCP) + `--append-system-prompt-file` |
| no permission prompts | `--permission-mode dontAsk` or `--permission-prompts none` |
| cost cap | `--max-budget-usd`, `--max-turns` |
| worktree | `-w/--worktree <name>` |

**Recommendation: run workers through `claude -p` (or the Agent SDK) from the daemon,
not as in-session subagents.** In-session subagents (`isolation: worktree`, `model`,
`effort` frontmatter) would also work, but their output goes back into the Opus
session's context, which works against the north star. Headless workers keep raw
output in the daemon. The Agent SDK (`query({ model, effort, outputFormat, canUseTool,
abortController })`) is the better runner if the daemon is TS or Python, because
`canUseTool` lets the guardrail checker veto each tool call at runtime.

Note: `--bare` reads auth only from `ANTHROPIC_API_KEY` or an `apiKeyHelper`, not
from OAuth. If you're on a subscription login, use explicit
`--setting-sources ""` + `--strict-mcp-config` instead of `--bare`.

## 4. Side pane: the plan changes here

The plan assumed tmux + Ink/Textual. Claude Code now has **mods**: a plugin's TS hooks
module that runs inside Claude Code and can:

- open a persistent **Pane** beside the chat (`$.ui.open` + `ui.render`), drawn in the
  terminal, Desktop Code tab and VS Code. In a terminal a pane opens by itself only at
  ≥144 columns (≥110 in some cases); opened by the user it seats at any width;
- poll or stream the daemon: `$.clock.every`, `$.fs.read`, `$.http.fetch`,
  `$.process.spawn` (a long-lived `dreamscope watch` child streaming JSON lines);
- take input: `Button` with hotkeys, `ui.key` (navigate, `r`/`p`/`d`), `Input`, `Select`;
- use `$.ui.status(text)` for a status-line summary, and `$.ui.toast` for worker done/failed;
- define colours and spinners (`Progress` with no value), which covers the effort colours.

One mod can draw both the phase tree and the context list (two panes, or tabs in one).
The ~1 s update target is easy with `$.clock.every(500ms)` on `.dreamscope/state.json`,
or with a streaming child process.

### ⚠ Blocker to verify: WSL

The mods overview page says mods are **not available in WSL sessions** (also not in
`claude -p` or the Agent SDK). This machine is WSL2, and Node isn't installed inside
WSL either (only the Windows `node`). Options:

1. **Run Claude Code natively on Windows, or use the Desktop app's Code tab,** for the main
   session; the mod pane works there. The daemon can stay in WSL or move to Windows.
2. **Fall back to the plan's original TUI** (Textual, since Python 3.14 is available and
   Node isn't) in a Windows Terminal split pane (tmux isn't installed). It reads
   `.dreamscope/state.json`.
3. Build the pane both ways: the mod is primary and the TUI is the fallback. Both read the
   same state file, so the extra cost is mostly in P5.

**Recommendation:** start with a 10-minute check, loading a hello-world pane mod with
`--plugin-dir` in this WSL session. If it loads, there's no blocker. If not, choose
option 1 or 2.

## 5. Context deletion: a better mechanism exists

The plan's workaround (thin session + restart on `/refresh`) still holds, but mods add:

- `$.session.load({ messages })`: rewind or branch the **running** conversation between
  turns (keep the first N rows, drop the rest, add a note). With a mod, "delete block"
  can remove the turns that brought the block in, not only keep it out of future briefs.
- `$.session.usage({ breakdown })` gives the same breakdown as `/context`, so the context
  pane can show true main-session usage next to the daemon's block sizes.
- `$.model.complete({ model: "haiku", effort: "low" })` runs one-shot Haiku calls from
  the mod (e.g. a digest) without spawning a process.

Without a mod (WSL fallback), `/refresh` = `/compact <instructions>` driven by a
`PreCompact` hook, plus a `SessionStart(compact|clear)` hook that reloads live digests.

Token counts: `POST /v1/messages/count_tokens` gives exact counts but needs an API key.
Resolves open question 2: **estimate (chars/4, labelled "~")** by default, and use the
exact count when `ANTHROPIC_API_KEY` is set. The worker's `usage` from each result is
exact for what it actually consumed.

## 6. Plan changes

1. Commands become skills: `/dreamscope:dream` etc. (or bare names registered by the mod).
2. P5's TUI becomes a **mod pane**, with a Textual fallback if the WSL check fails.
3. P6 `/refresh` uses `$.session.load` where a mod is available, and compact + hooks
   otherwise.
4. Workers: headless `claude -p` / Agent SDK, not in-session subagents (keeps output out
   of Opus context). The guardrail runs twice: pre-dispatch in the daemon, and per tool call
   via `--allowedTools` patterns (or SDK `canUseTool`).
5. Daemon language: **Python** (3.14 present, Node missing in WSL; `claude-agent-sdk`
   for Python has `effort`, `output_format`, `can_use_tool`). The mod is TS but runs inside
   Claude Code and needs no local Node.
6. The project folder is **not a git repo**. P3 worktrees need `git init` first.

## 7. Decisions (2026-12-06, after review)

1. The main Opus session runs in this WSL terminal. Treat it as standard Linux. The docs'
   "mods not in WSL" wording is unconfirmed; if the pane fails to load in P5, fall back to
   Textual.
2. The daemon is Python (venv at `.venv`, `mcp` 2.3, where `FastMCP` became `MCPServer`).
3. The folder is now a git repo.
4. State is a single JSON file (`.dreamscope/state.json`, atomic replace + `flock`), not
   SQLite: the pane can watch one file, and a `version` counter tells it when to redraw.
   Block bodies live in `.dreamscope/blocks/<id>.md`.
5. Merges are per node (open question 1): each worker gets branch `dreamscope/<node>-<worker>`.
   The orchestrator proposes merges and the user approves them. Per-phase merging can be
   layered on later by merging a phase's node branches together.

## 8. Fable advisor (P7, 2026-12-06)

1. On this account `claude -p --model fable` is refused: "Fable 5.2 requires usage credits".
   The advisor reports that as a ToolError, records nothing and uses up no budget, and
   the orchestrator decides without it. `DREAMSCOPE_ADVISOR_MODEL` (default `fable`)
   overrides the model. The live path was demoed with `opus`.
2. The advisor is called by the orchestrator through the `advisor_consult` MCP tool, not by
   workers. A worker can't spend advisor budget. The plan's "orchestrator consults Fable"
   stays as written.
