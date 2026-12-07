# dreamscope

A Claude Code plugin for planning with Opus while cheaper models do the work.

- **Opus orchestrates.** You brainstorm with it, it grounds the ideas into a phase tree
  (`P1` → `I3` → `I3a`), assigns each leaf a model and effort, and reviews the results.
  It doesn't implement anything itself.
- **Sonnet and Haiku work** in parallel under pool limits you set (`sonnet=2 haiku=4`).
  Each worker runs headless in its own git worktree and branch, with a file allowlist and an
  acceptance check that the daemon runs again itself. Haiku only gets narrow, checkable,
  low-risk work. Security-sensitive scope is escalated or held for you to decide.
- **Fable is an opt-in advisor:** off by default, then a few calls per phase, each logged
  with its reason and cost.
- **Context stays small.** Material lives in labeled *context blocks* with token counts.
  Workers get only the digests attached to their node. You pin, summarize, merge and
  delete blocks, and `/dreamscope-refresh` reloads a session with only the plan and the
  live digests.
- **Two side panes** show this live: the plan tree with a worker glyph per running model, and
  the context blocks.

```
● 2 running · 1 queued · pools 2/4 · fable 1 · $0.42      CONTEXT ~38k (estimated)
 P1: Hardware and network decisions          ✓            ›  Ceph sizing notes   ~12k 📌
 ├─ I1: Node hardware inventory              ✓               GH repo audit        ~3k
 ...                                                         Worker results       ~9k ·
›P3: Ceph shared storage                ● ◆                [k ↑][j ↓][t pin][s summarize]
 ├─ I7: Ceph deployment role            ● ◆                [v mark][m merge][x delete]
 │  ├─ I7a: MON and MGR setup           ◆
 │  └─ I7b: NVMe OSD creation           ●
[k ↑][j ↓][f fold][o focus][r run][p pause][d details][c costs]
```

## Requirements

- Claude Code, with mods for the panes. Everything else also works without them.
- Linux or WSL (also expected to work on macOS, but not tested), git, and Python ≥ 3.12.
- Node.js only for type-checking the mod while developing.

## Install

```sh
git clone https://github.com/matebuteler/dreamscope ~/dreamscope
python3 -m venv ~/dreamscope/.venv
~/dreamscope/.venv/bin/pip install -e "$HOME/dreamscope/daemon[dev]"

claude plugin marketplace add ~/dreamscope   # the repo is its own marketplace
claude plugin install dreamscope@dreamscope  # user scope: every project
```

Then run `claude` in any git repo with at least one commit. For a one-off session without
installing it, use `claude --plugin-dir ~/dreamscope`.

dreamscope keeps its state in `your-project/.dreamscope/` (it ignores itself in git).

## Workflow

| Step | Command | What happens |
|---|---|---|
| Brainstorm | `/dreamscope:dream <idea>` | Free-form talk. Opus keeps structured notes (goal, constraints, ideas, decisions, open questions). |
| Adopt | `/dreamscope:adopt [focus]` | Turn an existing long session into notes plus context blocks (you pick which topics become blocks). |
| Plan | `/dreamscope:ground` | Opus turns the notes into a phase tree. Every node gets a concrete label, a *why*, acceptance criteria, an allowlist, risk and a check. It lints the tree until it's clean. |
| Set pools | `/dreamscope:workers sonnet=2 haiku=4` | Concurrency caps per model. |
| Run | `/dreamscope:run [node]` | Lint, assign a model and effort to each leaf, then dispatch. Workers run in the background, and phases run in order. |
| Watch | the panes, or `/dreamscope:status` | Tree, lint, workers and context. |
| Review | `/dreamscope:run` again | Opus reads each result and proposes merges (it never merges itself) or a fix for each failure. |
| Context | `/dreamscope:ctx`, `/dreamscope-refresh` | List, pin, summarize, merge and delete blocks, then reload a clean session. |
| Advisor | `/dreamscope:advisor on 2` | Let Opus consult Fable up to 2 times per phase. |
| Costs | `/dreamscope:costs`, or `c` in the pane | Spend and tokens per model, kind, phase and top nodes. |

### Adopting an existing session

If you already have a long conversation, you don't need to start over:

1. `claude --resume` the old session.
2. `/dreamscope:adopt` writes the dream notes from the conversation (merging into any that
   exist) and proposes a numbered list of bulky topics (research, logs, long analyses). Reply
   `1,3`, `all` or `none`, and each chosen topic is filed as a context block. Add a focus
   (`/dreamscope:adopt only the storage discussion`) to capture less. Secrets are described,
   never copied.
3. `/dreamscope:ground` if there's no plan yet, and `/dreamscope:dream` to keep refining.
4. `/dreamscope-refresh` drops the old conversation. Anything not captured in step 2 leaves
   the live session (the transcript stays on disk).

### Guardrails

Before dispatch, the daemon decides for each leaf whether to run it, **escalate** it
(Haiku → Sonnet) or **hold** it for you. It looks at the allowlist and labels against a
deny-list of sensitive paths and keywords (auth, secrets, IAM, network policy, CI
credentials, prod config) and at the node's risk. You can add rules in
`.dreamscope/guardrails.json`. Each worker is then limited per tool call by
`--allowedTools` patterns: Write/Edit only inside its allowlist, Bash only for its own
check (Haiku), and never `git commit`/`push`. Only allowlisted files are committed; anything
else the worker changed is reported as "out of scope".

### Crash resume

All state is on disk, so nothing is lost if Claude Code, the scheduler or the machine dies:

- **A worker still running** is adopted by the next scheduler and finalized when it ends.
- **A worker that finished while nothing watched** is finalized from the exit code and
  output it left behind.
- **A worker killed with the scheduler** (a reboot) gets its half-done worktree discarded
  and is re-queued once. If it's lost a second time, its node fails.

The next session start, `/dreamscope:status` or `dreamscope resume` restarts the
scheduler if work is pending.

### Costs

Every model call dreamscope makes is recorded in a ledger: workers, the context manager
(Haiku) and the advisor. `dreamscope costs` shows it:

```
dreamscope spend $0.381 · 29.8k tokens in · 4.0k out · 4 call(s)

by model
  sonnet                 $  0.300  79% ███████████████████       20.0k in   2.0k out · 1 call(s)
  opus                   $  0.060  16% ████                       4.0k in   1.4k out · 1 call(s)
  haiku                  $  0.021   6% █                          5.8k in    600 out · 2 call(s)
...
```

The main Opus session is Claude Code's own: `/cost` shows its cost.

## Example: a 3-node Proxmox cluster

`examples/proxmox/plan.json` is the plan Opus grounded from a short brainstorm about a
homelab Proxmox + Ceph cluster: 5 phases and 24 nodes, with dream notes. To explore it:

```sh
mkdir proxmox-lab && cd proxmox-lab && git init -q && git commit -q --allow-empty -m init
~/dreamscope/bin/dreamscope import ~/dreamscope/examples/proxmox/plan.json
~/dreamscope/bin/dreamscope status
claude --plugin-dir ~/dreamscope      # the panes open; try /dreamscope:run P1
```

`dreamscope export` writes any project's plan in the same format.

## CLI

`bin/dreamscope` is what the pane's keys call. You can also use it in a shell:

```
dreamscope status [NODE]       dreamscope pause [NODE]          dreamscope resume
dreamscope dispatch [NODE]     dreamscope details NODE          dreamscope costs [--json]
dreamscope primer              dreamscope ctx-delete|ctx-pin|ctx-unpin|ctx-summarize ID
dreamscope export              dreamscope ctx-merge ID ID...    dreamscope import FILE
```

## Settings (environment)

| Variable | Default | Meaning |
|---|---|---|
| `DREAMSCOPE_BUDGET_SONNET` / `_HAIKU` | `2.0` / `0.5` | Maximum USD per worker run (`--max-budget-usd`) |
| `DREAMSCOPE_BUDGET_ADVISOR` | `1.0` | Maximum USD per advisor call |
| `DREAMSCOPE_ADVISOR_MODEL` | `fable` | Advisor model (e.g. `opus` where Fable isn't available) |
| `DREAMSCOPE_CTX_FILING` | `1` | `0` turns off automatic filing of worker results into blocks |
| `DREAMSCOPE_DIR` | `./.dreamscope` | State directory |

## Layout

```
.claude-plugin/plugin.json   manifest     hooks/register.tsx, ctx.tsx   the two panes (a mod)
.mcp.json                    MCP server   hooks/hooks.json              SessionStart primer + mod
skills/*/SKILL.md            /dreamscope:* commands
daemon/dreamscope/           Python: state store, MCP server, scheduler, runner, guardrails,
                             lint, context manager, advisor, costs, view, CLI
```

## Development

```sh
scripts/check.sh   # daemon tests (pytest), plugin validate, mod tests (claude plugin test)
```

The daemon tests use a fake `claude` (`daemon/tests/fake_claude.py`), so they spend nothing.
`PLAN.md` is the design. `SPIKE.md` records where Claude Code works differently from the plan
and what was decided. `CHANGELOG.md` has each phase's demo.

### Known limits

- Fable needs usage credits on the account. Until then the advisor refuses cleanly, or you
  can point it at another model with `DREAMSCOPE_ADVISOR_MODEL`.
- The panes are tested with the mod test harness, but not yet watched on a real screen
  (mods don't run under `claude -p`).
- Token counts for blocks are estimates (chars/4, shown with `~`). Worker counts are exact.
