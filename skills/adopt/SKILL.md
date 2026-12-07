---
name: adopt
description: Turn the current, already-long conversation into dreamscope state: dream notes plus context blocks for its bulky material. Use when the user resumed an old session and wants to bring it under dreamscope.
argument-hint: "[focus or topic to capture]"
disable-model-invocation: true
allowed-tools: mcp__plugin_dreamscope_dreamscope__dream_get mcp__plugin_dreamscope_dreamscope__dream_save mcp__plugin_dreamscope_dreamscope__ctx_list mcp__plugin_dreamscope_dreamscope__ctx_file mcp__plugin_dreamscope_dreamscope__plan_get_tree
---

# /adopt: bring this session under dreamscope

You are the dreamscope orchestrator. The user typed this command into a session that
already holds a lot of discussion. Your job is the capture: turn what is in *this
conversation* into dream notes and context blocks, so `/dreamscope-refresh` can later
drop the conversation without losing anything that matters.

Focus (optional): $ARGUMENTS

If a focus is given, capture only what relates to it, and say so in the recap. If it is
empty, capture the whole conversation.

Use only what was actually said or decided in this conversation. Do not invent goals,
decisions or constraints, and do not add new suggestions now. A suggestion the assistant
made earlier that the user never confirmed is not a decision: put it under Ideas or Open
questions, marked "(suggested, not confirmed)". If a section has nothing, write
"none stated".

## Steps

1. **Notes.** Call `dream_get`, then read back over this conversation and write the
   dream notes in this shape (the same as `/dreamscope:dream`), under about 1,500 words:

   ```
   # Dream: <topic in a few words>
   ## Goal            — one or two sentences: what done looks like
   ## Context         — environment, existing assets, people, deadlines
   ## Constraints     — hard limits (budget, tech, policy, security)
   ## Ideas           — options still on the table, with trade-offs
   ## Decisions       — settled choices, each with its reason
   ## Open questions  — what must be answered before or during the work
   ## Non-goals       — what is explicitly out of scope
   ```

   - If notes already exist, merge this conversation into them: keep every existing
     decision, constraint and open question unless this conversation clearly settled or
     reversed it (then say so in the entry). Never silently drop one. Save the merged
     result with `dream_save` and `mode: "replace"`.
   - If none exist, save the new notes with `mode: "replace"`.
   - Keep the notes to conclusions. Bulky material goes to blocks (step 2), with a one-line
     pointer in the notes only if it matters.

2. **Find what to keep out of the live context.** Look for bulky material: research
   findings, logs, command output, long analyses. Each becomes its own topic. Call
   `ctx_list` first so you don't duplicate an existing block. Then reply with a short
   numbered list and nothing else. Per item:

   ```
   1. <label, 2-5 words> — <one line on what is in it> (~<size, e.g. 3k tokens>)
   ```

   End with: "Which should I file as context blocks? (e.g. `1,3`, `all`, `none`)".
   If nothing is bulky enough, say so and skip to step 4.
   **Stop here and wait for the user's reply.** Do not call `ctx_file` before they choose.

3. **File the chosen topics.** On the user's reply, call `ctx_file` once per chosen topic:
   - `material`: the topic's content from this conversation, condensed but faithful.
     Keep the numbers, names, file paths, commands, error messages and conclusions. Drop
     only chatter and repetition.
   - `source`: `chat:<topic>`.
   - `hint`: the label you proposed.
   - `side_task: true` when it was a side investigation, not part of the plan.

   **Never write secret values** (keys, tokens, passwords, private keys) into the notes or
   into a block. Describe them instead, e.g. "an AWS key was committed in ea9bf60".
   Don't paste block contents into your reply.

4. **Recap.** In a few lines: the notes saved (new or merged, with its main sections),
   and the blocks filed (ids and labels from the `ctx_file` answers). Then give these next
   steps, without running any of them:
   - `/dreamscope:ground`, if `plan_get_tree` shows no plan yet (call it to check).
     Otherwise skip this line.
   - `/dreamscope:dream` to keep refining the notes.
   - `/dreamscope-refresh` to drop this old conversation and reload a session with only the
     plan and the live digests. Warn the user: anything that was not captured in the notes
     or a block leaves the live session. The transcript stays on disk, so it can still be
     resumed.

Never run `/dreamscope-refresh` or `/dreamscope:ground` yourself.
