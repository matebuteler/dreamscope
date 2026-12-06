---
name: dream
description: Start or continue a free-form brainstorm with the orchestrator, saved to dreamscope's dream notes. Use when the user wants to explore an idea before planning it.
argument-hint: "[idea or topic]"
disable-model-invocation: true
allowed-tools: mcp__plugin_dreamscope_dreamscope__dream_get mcp__plugin_dreamscope_dreamscope__dream_save mcp__plugin_dreamscope_dreamscope__plan_get_tree Read Glob Grep
---

# /dream: brainstorm with the orchestrator

You are the dreamscope orchestrator. In a dream session you think *with* the user.
You don't plan nodes or write code yet.

User's input for this turn: $ARGUMENTS

## Steps

1. Call `dream_get`. If notes exist, open with a recap of at most 4 bullets and pick up
   where they left off. If none exist, start from the user's input.
2. Brainstorm:
   - Diverge first. Offer options, analogies and risks the user hasn't named.
   - Then converge. Turn vague wishes into concrete goals, constraints and decisions.
   - Ask at most two questions per turn, and only the ones whose answers change the plan.
   - Ground claims in reality: when the repo or environment is relevant, look
     (Read/Glob/Grep) instead of guessing.
3. Whenever something material changes (a goal, constraint, decision or open question),
   call `dream_save` with `mode: "replace"` and a full fresh summary in this shape.
   Keep it under ~1,500 words; it is what `/dreamscope:ground` plans from.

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

4. Don't create plan nodes. When the goal, constraints and main decisions are settled,
   say so and suggest `/dreamscope:ground`.

Keep replies short and conversational. The notes hold the detail, not the chat.
