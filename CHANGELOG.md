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

## P2: Orchestrator commands (2026-12-06)

- Skills: `/dreamscope:dream` (brainstorm; keeps a structured summary in `.dreamscope/dream.md`), `/dreamscope:ground` (dream → labelled tree; writes, lints, fixes, reports) and `/dreamscope:status [node]`. `dream` and `ground` are user-invoked only.
- Daemon: nodes gain `why` (the reason a sub-item was split off). New tools `plan_lint`, `dream_get`, `dream_save`.
- `plan_lint` turns the PLAN §3 rules into checks: vague or sequence labels, labels that echo the parent, duplicate siblings, sub-items without `why`, empty phases, leaves without acceptance (error) or allowPaths (warning), more than 7 children, and security-flavored scope left at risk=low. The tests check for false positives ("REST API", "Token count", "authoring").
- Tests: 52 passing (`cd daemon && ../.venv/bin/python -m pytest`).
- Demo: a scripted Proxmox homelab brainstorm with Opus (medium effort), then `/dreamscope:ground` in the same session, produced 5 phases, 14 items and 5 sub-items (5 high risk, 10 med). Lint came back clean, both from the tool and from an independent check against the state file. The lint loop caught three items that mentioned passwords or SSH at risk=low, and Opus raised their risk. Cost: $0.30 dream + $0.74 ground. `/dreamscope:status I7` on Haiku: $0.005.

## P3: Scheduler and workers (2026-12-06)

- `scheduler.py`: a single detached process per project (lock file). `dispatch` starts it, and it exits when idle. The state file is the queue. It never runs more than `pools[model]` workers at once. Within a dispatch, phases run in order; if an earlier phase fails, later leaves are marked `blocked`. On restart, workers a dead scheduler left behind are marked failed (full crash resume is P8).
- `runner.py`: each worker gets a brief (node, ancestry, why, acceptance, allowed paths, attached blocks, previous failure) and runs `claude -p --model … --effort … --json-schema … --permission-mode dontAsk --strict-mcp-config --setting-sources ""` in its own worktree on branch `dreamscope/<node>-<worker>`. The runner commits **only files matching `allowPaths`**; anything else changed is reported as `outOfScope` and left uncommitted. Nothing is merged.
- Results land on the node: summary, acceptance (command, pass/fail, output tail), follow-ups, blockers, branch, diff stat, cost and tokens. Parent statuses roll up automatically.
- MCP tools: `dispatch`, `worker_status`, `worker_result` (diff on request), `run_cancel`. `plan_upsert_node` takes `model`/`effort`.
- Skills: `/dreamscope:run [node]` (lint, assign workers, dispatch, review rules; asks before re-splitting a node that failed twice) and `/dreamscope:workers sonnet=N haiku=N`. `/ground` now assigns workers, and `/status` shows workers.
- Lint: Haiku leaves must be low-risk with both `allowPaths` and acceptance; model and effort must be set together.
- Tests: 66 passing. They use a fake `claude` in real git repos: pool limits measured from worker start/end times, phase ordering, failure → blocked → retry, crash, cancel, allowlist-only commits, a repo with no commits, and the MCP `dispatch` tool with the detached scheduler.
- Demo (real models): a sample tree of 5 Haiku and 3 Sonnet leaves with `sonnet=2 haiku=4` finished in 23 s for $0.30. Peak concurrency was exactly 2 Sonnet and 4 Haiku. All 8 passed their unittest acceptance checks, and results landed on the nodes. Then `/dreamscope:run` driven by Opus assigned haiku/low to the low-risk leaf and sonnet/med to the med-risk one, dispatched, and both finished on their own branches ($0.07 of workers).
- Found and fixed during the demo: workers' `__pycache__` files were being committed. Commits are now restricted to `allowPaths`, and workers run with `PYTHONDONTWRITEBYTECODE=1`.
- Not yet verified: whether `Edit(<glob>)` rules in `--allowedTools` actually confine edits. The workers stayed in scope, but nothing tried to break out. That check is P4's.

## P4: Guardrails (2026-12-06)

- `guardrails.py`, a single classifier used by lint and dispatch:
  - **Keywords** (auth, secrets, credentials, IAM, passwords, API keys, SSH/TLS/certs, firewall, network policy, RBAC/permissions, KMS/vault, prod, `.env`) are matched in the label, why, acceptance, check and attached block labels.
  - **Sensitive paths:** `.env*`, `secrets/`, `*.pem`/`*.key`, SSH keys, CI configs (`.github/workflows/`, GitLab, CircleCI, Jenkins), `iam/`, `auth/`, `prod/`, `.aws/`, `.ssh/`, kubeconfig, network policies, Terraform IAM/policy.
  - **Per-project additions** go in `.dreamscope/guardrails.json`.
- **Haiku gate at dispatch:**
  - A leaf assigned to Haiku must be risk=low, have narrow `allowPaths` (no `**/…`, `*`, absolute or `..` paths) and a `check` command, and nothing sensitive.
  - Contained problems (risk med, broad or missing paths, no check) are **escalated to Sonnet**, with effort raised to at least med.
  - Sensitive or high-risk scope is **held for the orchestrator** (status blocked, `escalation.to = "opus"`). Opus must explain the hold and get the user's yes before reassigning.
  - Every escalation is recorded on the node. Every leaf needs an acceptance check, or it's held.
- **Mandatory acceptance:**
  - New node field `check`: a single command the daemon runs itself in the worker's tree after the worker finishes. When it's present, its exit code decides pass/fail, not the worker's claim.
  - Leaves without one are reported as "unverified".
  - Haiku workers that change files outside `allowPaths` fail; for Sonnet it's reported, not failed. Out-of-scope files are never committed.
- **Tool permissions:** Haiku gets `Edit`/`Write` only on its `allowPaths` and `Bash` only for its exact check command. Sonnet gets `Bash`. Both are denied `git push/commit/reset/checkout/rebase`, `curl`, `wget`, `WebFetch` and `WebSearch`.
- **Verified with real Haiku** using the runner's flags: Write outside the allowlist, Write to `../`, a Bash redirect and `git commit` were all **denied**. The allowed write and the check command ran. This closes the P3 open item.
- **Demo (done when):** a tree with a Haiku-assigned "Rotate CI deploy token" (risk high, `.github/workflows/ci.yml`) was refused by `/dreamscope:run`: lint flagged it as held for Opus. Opus explained the hold, recommended sonnet/high and waited. After "yes" it reassigned and dispatched. The Sonnet worker found nothing to rotate in the synthetic repo and reported blockers instead of inventing a secret name.
- **Found and fixed in the demo:** a Haiku worker ran `check; echo "exit=$?"`, the compound command was refused, and the worker self-reported a failure even though the daemon's check passed. Briefs now say to run the check exactly as written, and the daemon's check is authoritative. Re-run: no denials, done.
- Tests: 99 passing.
- Known conservative false positive: "production" in any label holds a Haiku leaf (e.g. "Production line chart"). Opus can reassign it with one call.

## P5: Phase tree pane (2026-12-06)

- **The pane is a Claude Code mod** (`hooks/register.tsx`) inside the dreamscope plugin, not a tmux TUI (see SPIKE §4). It draws in the terminal, the desktop app's Code tab and VS Code. It opens by itself at session start when the project has a plan (terminal ≥144 columns), and `/dreamscope-pane` opens it at any width.
- **View model in Python** (`view.py`): the daemon writes `.dreamscope/view.json` on every state commit. It holds the tree prefixes, roll-up glyphs (`●` Sonnet, `◆` Haiku, `★` held for Opus), status marks (`✓ ✗ ⏸`), worker counts, cost and context blocks. The mod polls that one file every 500 ms and only adds the cursor, folding and focus.
- **Effort styling:** low is dim, med plain, high bold, and xhigh bold in the warning colour and pulsing. Finished rows fade.
- **Keys:** footer hotkey Buttons `k`/`j` move, `f` fold, `o` focus, `r` run, `p` pause, `d` details. They're also clickable on desktop and VS Code. In the terminal, ↑↓ ←→ Space and Enter work too. `r`, `p` and `d` call the new `bin/dreamscope` CLI. `dispatch` refuses when lint has errors, like `/run`.
- **Status line:** shows `dreamscope N running · M queued · $cost` while workers are active.
- **Tests:** 104 daemon tests and 4 mod tests (`claude plugin test .`): rendering on all 4 surfaces, roll-ups, following a `view.json` change within one poll, hotkeys and CLI calls. The mod type-checks under `strict` + `noUncheckedIndexedAccess`. `scripts/check.sh` runs everything (set `TSC=…` to include the type-check).
- **Demo (done when):** 6 real scheduler transitions (fake workers, pools 4) watched by a 500 ms poller, as the mod polls. All 12 start/end changes were visible within **≤0.50 s (mean 0.39 s)**, inside the ~1 s target.
- **Not verified here:** the live pane on a real screen. Mods don't run under `claude -p`, so the drawing was checked only through the mod test harness. To see it: `claude --plugin-dir /path/to/dreamscope` in a project with a plan.
- **Found and fixed:** the first ↓ press left the cursor on the first row. The initial cursor now steps from where it's drawn.

## P6: Context manager (2026-12-06)

- **`ctxmgr.py`, the context manager (Haiku, one-shot `claude -p` with structured output via `llm.py`):**
  - It files material into the block whose topic fits, or creates a new one, and updates that block's rolling digest.
  - **Side tasks always get their own block.**
  - Worker results are filed automatically after each run (background thread in the scheduler; off with `DREAMSCOPE_CTX_FILING=0`).
  - `ctx_summarize` with no digest asks Haiku to write it, and `ctx_merge` re-digests the result.
- **New MCP tools:** `ctx_file` (Opus hands material over instead of keeping it in the conversation; the answer names only the block) and `ctx_merge` (re-points nodes at the surviving block). `ctx_summarize`'s digest is now optional.
- **Cost ledger** in state: every worker and context-manager call, with model, USD and tokens (P7 and P8 build on it).
- **Primer and refresh:**
  - `dreamscope primer` prints the plan, the digests of pinned blocks and of blocks attached to unfinished nodes, and only the labels of the rest. Never block bodies.
  - A `SessionStart` hook (startup/resume/clear/compact) loads it, so `/clear` and compaction reload only live digests. In a project without dreamscope state it prints nothing and creates nothing.
  - `/dreamscope-refresh` (mod) clears the running conversation and leaves only the primer, via `$.session.load`, scheduled just after the command because a command's own hook can't swap the conversation.
- **Context pane** (`hooks/ctx.tsx`): `CONTEXT ~430k (estimated)`, rows with `~120k 📌` (`·` = no digest yet). Hotkeys `k`/`j` move, `t` pin, `s` summarize, `v` mark, `m` merge marked, `x` delete (press twice; moving away disarms).
- **`/dreamscope:ctx`** skill, and `ctx-*` CLI commands for the pane.
- **Token counts:** estimates (chars/4), always shown with `~` (open question 2). Workers' own `usage` is exact.
- **Tests:** 112 daemon tests and 8 mod tests. The mod type-checks.
- **Demo (done when), real models:** in a scratch repo where commit `ea9bf60` hardcoded an AWS key:
  - Opus did the side-task audit with `git log -p` and called `ctx_file`. Haiku filed it into a new block "GH repo commit audit" ($0.22 Opus, $0.001 Haiku), and neither Opus's reply nor the digest repeated the secret value.
  - With the block pinned and attached to I1, I1's worker brief contained the finding, and a fresh Haiku session listed "B1 Slurm scheduling, B2 GH repo commit audit".
  - After `dreamscope ctx-delete B2` ("detached from I1"), the brief no longer had it, a fresh session listed only B1, and the block file was gone.
- **Fixed during the build:**
  - The mod may register `session.start` only once, so the context pane's start-up became a function the main hook calls.
  - The state scanner only follows atoms declared in the reading file, so `view` is declared in both pane files with the same key.
  - `session.load` can't run inside a `command.run` hook (see refresh above).
- **Not verified live:** `/dreamscope-refresh` on a real screen (mods don't run under `claude -p`). It's covered by a mod test, and the hook-based refresh path is verified above.

## P7: Fable advisor (2026-12-06)

- **`advisor.py`:** the advisor is **off by default**. When the user turns it on, the orchestrator may call it through `advisor_consult(node_id, question, reason)`, up to `budgetPerPhase` times per phase (default 2). The advisor sees:
  - the node, its path and acceptance;
  - the digests of its context blocks;
  - the reason and the question.

  It answers with one recommendation, its reason, the main risk and a confidence (structured output, `--effort high`, $1 cap per call).
- **Refusals start no process:** advisor off, budget spent, unknown node, or a missing question or reason. A call that fails (for example, the model is unavailable) is not recorded and does not use up budget.
- **Logging:** each call is kept in state (reason, question, advice, model, cost, phase), added to the cost ledger as `kind: advisor`, shown in the node's details (`worker_result`, the pane's `d`), and counted in view.json. The tree pane header shows `· fable N` while the advisor is on.
- **`/dreamscope:advisor on|off [budget]`:** the user opts in here; the skill is never invoked by the model.
- **Guidance in `/run` and `/ground`:** consult only on hard-to-reverse, genuinely uncertain decisions (a held or high-risk reassignment, a node that failed twice, an undecidable design fork), and decide alone when the advisor refuses.
- **Tests:** 120 daemon tests and 8 mod tests. The mod type-checks. The advisor tests use a fake `claude` that logs every process it starts, to prove that while the advisor is off it is **never** called.
- **Demo (done when), real model:** a scratch plan with a high-risk node "Ceph replication policy".
  - Advisor off: the consult is refused.
  - On, budget 1: the consult went to Fable, which this account can't use yet ("requires usage credits"). It was reported cleanly, and 0 calls were recorded.
  - With `DREAMSCOPE_ADVISOR_MODEL=opus`: one call ($0.061, 4.1k tokens in, 1.4k out) advised size=3/min_size=2, with the risk of recovery space inside a host. A second call was refused ("budget for P1 is spent (1/1)"). The ledger got one `advisor` entry, and the call shows in I1's details.

## P8: Polish (2026-12-06)

- **Cost and token dashboard** (`costs.py`, built from the ledger): spend, tokens in/out and calls **per model**, per kind (worker / ctx / advisor), per phase and for the top 5 nodes, with share bars. Available as:
  - `dreamscope costs [--json]`;
  - the MCP tool `cost_report`;
  - `/dreamscope:costs`;
  - hotkey `c` in the tree pane, which toggles the dashboard in the details area.

  The main Opus session isn't included (it's Claude Code's own: `/cost`), and the report says so.
- **Crash resume:**
  - Workers now run under a small shell that writes `runs/<wid>/rc`.
  - A new scheduler adopts orphans:
    - **still alive** (pid checked against `DREAMSCOPE_WORKER` in `/proc/<pid>/environ`, so a reused pid isn't mistaken for the worker): watched and finalized when it ends;
    - **finished while nobody watched**: finalized from its rc and output;
    - **killed** (reboot): its worktree and branch are discarded and it is re-queued once (`attempts`). A second loss fails the node; a cancel requested before the crash is honoured.
  - The scheduler is restarted by the SessionStart hook, by `worker_status` (and so `/dreamscope:status`), and by `dreamscope resume`, whenever work is pending and no scheduler holds the lock.
- **Plan export/import:** `dreamscope export` / `dreamscope import FILE` (format `dreamscope-plan-1`: nodes and dream notes, no run state). Import only into an empty project.
- **Example project:** `examples/proxmox/plan.json` is the 24-node, 5-phase Proxmox + Ceph plan that Opus grounded in the P2 demo, with its dream notes. It imports, lints clean and round-trips.
- **README:** what it is, install, workflow, guardrails, crash resume, costs, example, CLI, settings, layout, known limits.
- **Plugin manifest:** author added. An icon (`.claude-plugin/icon.png`, drawn by `scripts/make_icon.py`).
- **Tests:** 132 daemon tests and 8 mod tests. The mod type-checks.
  - The resume tests SIGKILL a real scheduler process: the worker is adopted, finalized after finishing unwatched, re-queued after being killed with the scheduler, failed on a second loss, and a cancel is honoured.
  - A new session's hook restarts the scheduler.
- **Validator:** passes. The one warning left: claude.ai's plugin directory refuses files in `bin/`. That matters only if the plugin is published there (Claude Code itself loads it), and would mean moving the launchers.
- **Demo (done when), real models, scratch repo:**
  - **Adopt and finalize:** two Haiku workers were dispatched, then the scheduler was `kill -9`ed while both showed `running`. `dreamscope resume` restarted it ("resumed: watching W1, W2"), and both nodes finished `done` with check exit 0 on branches `dreamscope/I1-W1` and `I2-W2`. `dreamscope costs`: $0.005, 90k tokens in.
  - **Re-queue:** a third Haiku worker was killed together with the scheduler (process group and scheduler, `kill -9`). After `dreamscope resume` it was re-queued, ran again (`attempts 2`) and passed its check. Branch `dreamscope/I3-W3` has one clean commit (`lc.py`, +3).

## Post-P8: /dreamscope:adopt (2026-12-06)

- **`/dreamscope:adopt [focus]`** (`skills/adopt/SKILL.md`, user-invoked only) turns an existing, already-long session into dreamscope state:
  - writes the dream notes from the current conversation in the `/dreamscope:dream` template, merging into existing notes with `mode: "replace"` and never dropping an existing decision;
  - proposes a numbered list of bulky topics (label, one line, rough size) and **waits** for the pick (`1,3` / `all` / `none`);
  - files each chosen topic with `ctx_file` (`source: chat:<topic>`), never writing secret values;
  - recaps and suggests `/dreamscope:ground` (only if there's no plan), `/dreamscope:dream` and `/dreamscope-refresh`, with a warning that uncaptured material leaves the live session. It never runs ground or refresh itself.
  - No daemon changes. It uses `dream_get`, `dream_save`, `ctx_list`, `ctx_file` and `plan_get_tree`.
- **README:** a Workflow row and an "Adopting an existing session" subsection (resume, adopt, ground, refresh).
- **Demo (real Sonnet, scratch repo, $0.41 in total):**
  - Session 1 held a short brainstorm about a log-rotation script (goal, a Python 3.9 constraint, a gzip-over-zstd decision, a block of compression measurements) ($0.10).
  - `claude -p --resume <id> -- "/dreamscope:adopt"` ($0.14) saved the notes, then listed one candidate topic and stopped. It said that topic was small and that the notes already held its numbers.
  - A second resume replying `all` ($0.17) filed block B1 "tidy-logs compression measurements" with every figure intact, and recapped. `plan_get_tree` was empty, so it suggested `/dreamscope:ground`.
  - `.dreamscope/dream.md` has all seven sections, with the constraint, decision and open questions right. `-p` resume continues under a new session id, so the second resume used the id the first one returned.

## Fix: pane width and the context figure (2026-12-07)

The panes were first seen on a real screen (172×39 terminal), which showed two problems:
- **Too wide.** The panes left the dock at its default share (up to 45% of the terminal). Both now ask for 56 body columns (`PANE_COLUMNS` in `hooks/shared.ts`). A width the user drags the dock to still wins.
- **The context figure was misleading.** The context pane's header read `CONTEXT ~4k (estimated)` while `/context` showed 365.7k/400k: the header summed only the block sizes. It now shows the live session window from `$.session.usage()`, updated on every `session.measure`:
  - `SESSION 365.7k / 400k · 91% █████████░`, in warning colour from 75% and error colour from 90%;
  - then `blocks ~4k in 4 · kept outside the session`;
  - and, from 75%, a hint that `/dreamscope-refresh` keeps only the plan and live digests.
- Tests: 9 mod tests (new: the live update on `session.measure` and the 56-column request) and 132 daemon tests. The mod type-checks.
