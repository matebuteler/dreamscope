# PLAN.md — Dreamscope: a Claude Code orchestrator plugin

## 1. Goal

I plan at a high level with Opus. A team of cheaper models (Sonnet, Haiku) does the scoped work in parallel, and Fable can step in as an opt-in advisor. A side pane shows the plan as a live phase tree. A context manager splits the work into labeled "context blocks" that I can inspect and delete.

**North star:** keep context rot as low as possible. Each agent sees only what it needs, and I decide what stays in context.

## 2. Core concepts

| Concept | Description |
|---|---|
| **Dream session** | Free-form brainstorming with Opus, which turns the ideas into a grounded plan. |
| **Plan tree** | Phases (`P1`), items (`I3`) and sub-items (`I3a`), each labeled in a few concrete words, e.g. `I3a: User-level utilities`. |
| **Worker** | A model instance (Sonnet or Haiku) at an effort level (low/med/high/xhigh), assigned to one node. |
| **Pool limits** | User-set concurrency caps per model, e.g. `sonnet=2, haiku=4`. |
| **Advisor** | Fable. Opt-in, consulted by Opus on decisions that matter most, with a usage budget. |
| **Context block** | A labeled bundle of context with a token count, e.g. `Slurm scheduling — 120k`. Blocks can be created, summarized, pinned and deleted. |

## 3. Model roles and guardrails

- **Opus is the orchestrator.** It talks to me, grounds the plan, splits nodes, names nodes, assigns workers and reviews results. It never does bulk implementation.
- **Sonnet** handles mid-complexity work: design-heavy items, multi-file changes, integration.
- **Haiku** only gets tightly scoped, testable, low-risk tasks. Each Haiku task must have:
  - a clear acceptance check (a test, lint rule or verifiable output);
  - a file/path allowlist;
  - no security-sensitive scope: no auth, secrets, IAM, network policy, CI credentials or prod config. A deny-list of paths and keywords is enforced before dispatch.
- **Fable** is off by default. When it's on, Opus may call it N times per phase (configurable), and every call is logged with its reason and cost.
- **Labeling rule:** every split must produce a child label that says *why* it was split off, e.g. "I4a: Disk inventory" is clearly a contained chunk that can safely go to a Haiku worker.

## 4. UX

### 4.1 Phase tree pane (right side)

```
P1: Proxmox cluster              ● ● ○ ◆ ◆ ◆
├─ I1: CPU/RAM sizing            ●
├─ I2: Network & VLAN layout
├─ I3: OS image building         ●
│  ├─ I3a: User-level utilities  ◆
│  └─ I3b: Kernel tuning
└─ I4: Storage (Ceph)            ○
   ├─ I4a: Disk inventory        ◆
   ├─ I4b: Pool config draft     ◆
   └─ I4c: Replication policy    ✓
```

- **Glyph = model:** `●` Sonnet, `◆` Haiku, `★` Opus/Fable when active.
- **Color = effort:** dim for low, normal for medium, bright for high, bold/pulsing for xhigh. (Above, `○` stands in for a dim Sonnet, since code blocks can't show color.)
- **Parents roll up** every agent working beneath them. Idle nodes are plain, and finished nodes show `✓` and fade.
- **Keys:** navigate, expand/collapse, `enter` to focus a node, `r` to run, `p` to pause, `d` for details (worker logs, diffs, acceptance result).

### 4.2 Context manager pane

```
CONTEXT                       430k
 Slurm scheduling        120k  📌
 AWS architecture        180k
 Cadence environment      80k
 SOS version control      20k
 GH repo commit audit     10k  ✓  [x]
```

- A Haiku-run context manager keeps this list up to date.
- Actions: delete, summarize (shrink to a digest), pin (always load), merge.
- Side tasks, like a credentials audit, automatically get their own block.

### 4.3 Slash commands (in the main session)

- `/dream`: start or continue brainstorming with Opus.
- `/ground`: turn the dream into a plan tree and write it to state.
- `/run [node]`: dispatch workers to a node and its children.
- `/workers sonnet=2 haiku=4`: set pool limits.
- `/advisor on|off [budget]`: toggle Fable.
- `/ctx`: list, delete, pin or summarize blocks from the command line.
- `/status`: a text version of the tree, for when the pane isn't open.

## 5. Architecture

```
┌──────────────────────────┐     MCP tools     ┌─────────────────────────────┐
│ Claude Code main session │ ◄───────────────► │ dreamscope daemon           │
│ (Opus orchestrator,      │                   │ - state store (SQLite/JSON) │
│  /dream /ground /run)    │                   │ - scheduler + pool limits   │
└──────────────────────────┘                   │ - worker runner             │
                                               │ - context manager (Haiku)   │
┌──────────────────────────┐   reads state /   │ - guardrail checker         │
│ Side pane TUI            │ ◄───────────────► │                             │
│ (tree + context panes)   │   sends actions   └──────────────┬──────────────┘
└──────────────────────────┘                                  │ spawns
                                                ┌─────────────▼─────────────┐
                                                │ Workers: isolated sessions│
                                                │ (Sonnet / Haiku, set      │
                                                │  model + effort, own      │
                                                │  context, own worktree)   │
                                                └───────────────────────────┘
```

### Components

1. **Plugin package.** A standard Claude Code plugin containing:
   - a manifest;
   - slash commands;
   - an Opus orchestrator agent/skill prompt;
   - MCP server config pointing at the daemon;
   - hooks, e.g. on session start, to load only pinned and active context blocks.
2. **Daemon (MCP server and scheduler).** TypeScript or Python. Its MCP tools include `plan_upsert_node`, `plan_get_tree`, `dispatch`, `worker_status`, `worker_result`, `ctx_list`, `ctx_create`, `ctx_delete`, `ctx_summarize`, `ctx_pin`, `advisor_consult` and `set_pools`.
3. **Worker runner.** Starts each worker as an isolated, headless session with an explicit model and effort level, using the Claude Agent SDK or headless `claude -p`. Each worker:
   - gets only its task brief plus the context blocks attached to that node;
   - runs in its own git worktree so parallel edits don't collide;
   - returns a structured result: summary, diff, acceptance-check output and suggested follow-ups.
4. **Context manager.** A Haiku worker that runs after each result and on demand. It:
   - files new material into blocks, creating a new one when a topic doesn't fit;
   - keeps a rolling digest of each block;
   - estimates token counts with a tokenizer, or approximates and labels them as estimates.
5. **Side pane TUI.** Ink (TypeScript) or Textual (Python). It reads daemon state over a local socket or a watched file and sends actions back. It launches in a tmux/terminal split next to Claude Code (`dreamscope pane`). A later goal is a desktop-app side panel, if the plugin/mod system allows it.

### Making context deletion actually work

Claude Code can't surgically remove material from a running conversation, so the design gets the same effect another way:

- The Opus main session is kept **thin**: it holds only the plan tree plus the digests of pinned or active blocks, never raw worker output.
- The full material for each block lives in the daemon. Workers get blocks injected per task.
- **Deleting a block** removes it from the daemon and from every future brief. When the main session gets heavy, a `/refresh` command restarts or compacts it and reloads only the live block digests.

## 6. Data model (draft)

```ts
Node      { id: "I3a", parentId, label, status: todo|running|blocked|done|failed,
            risk: low|med|high, acceptance: string, allowPaths: string[],
            blockIds: string[] }
Worker    { id, model: "sonnet"|"haiku", effort: "low"|"med"|"high"|"xhigh",
            nodeId, state, startedAt, tokensIn, tokensOut, worktree }
Block     { id, label, tokens, pinned, digest, sources: string[], createdAt }
Pools     { sonnet: 2, haiku: 4 }
Advisor   { enabled: false, budgetPerPhase: 2, calls: AdvisorCall[] }
```

State is persisted in `.dreamscope/` at the repo root and gitignored by default.

## 7. Build phases

**P0: Spike and validate (do first, then report back).**
- Confirm the current Claude Code plugin format (manifest, commands, agents, hooks, MCP) against the official docs.
- Confirm how to start a headless worker with an explicit model and effort level, and how to capture structured output.
- Confirm the options for a persistent side pane: tmux split vs. a native panel.
- Output: a short `SPIKE.md` with findings and any changes to this plan.

**P1: Daemon and state.**
- Build the state store, data model and MCP server with the plan and context tools.
- Done when: unit tests pass, and from Claude Code I can create and read a tree via MCP.

**P2: Orchestrator commands.**
- Build `/dream`, `/ground` and `/status`, plus the Opus prompt that enforces the labeling and risk rules.
- Done when: a brainstorm produces a correctly labeled `P/I/Ia` tree in state.

**P3: Scheduler and workers.**
- Build pool limits, the dispatch queue, the worker runner, worktrees and structured results.
- Done when: with `sonnet=2 haiku=4`, a sample tree runs without ever exceeding the limits, and results land back on their nodes.

**P4: Guardrails.**
- Build risk classification, the Haiku deny-list and path allowlist checks, and mandatory acceptance checks.
- Done when: a security-flavored task is refused for Haiku and escalated to Sonnet or Opus.

**P5: Phase tree pane.**
- Build the TUI tree with live glyphs, effort colors, roll-ups and key bindings.
- Done when: the pane updates within about 1 second of a worker changing state.

**P6: Context manager.**
- Build the Haiku block filing, digests, token counts, the context pane and delete/pin/summarize, plus `/refresh`.
- Done when: a side task creates its own block, and deleting it keeps it out of later worker briefs and out of a refreshed main session.

**P7: Fable advisor.**
- Build the opt-in toggle, per-phase budget, `advisor_consult` and cost logging.
- Done when: with the advisor off, Fable is never called; with it on, calls stay within budget and are visible in the node details.

**P8: Polish.**
- Add cost/token dashboards per model, resume after a crash, README and an example project (the Proxmox cluster tree).

## 8. Non-goals (v1)

- No multi-user collaboration.
- No automatic merging to main: Opus proposes merges, and I approve them.
- No cloud execution. Everything runs locally.

## 9. Open questions

- Should worktrees be merged per node or per phase?
- Should token counts be exact (tokenizer) or estimated?
- Should Opus re-split a node automatically when a worker fails twice, or ask me first?
- Should the effort color scheme be configurable for different terminal themes?

## 10. Instructions for the implementing agent

- Start with **P0** and stop for my review before P1.
- Build one phase at a time. Each phase ends with passing tests and a short demo note in `CHANGELOG.md`.
- Where this plan conflicts with how Claude Code actually works, follow the docs, record the change in `SPIKE.md`, and adapt the design.
