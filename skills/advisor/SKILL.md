---
name: advisor
description: Turn the dreamscope Fable advisor on or off and set its per-phase call budget, e.g. "on 2", "off", or show its state and calls.
argument-hint: "on|off [budget per phase]"
disable-model-invocation: true
allowed-tools: mcp__plugin_dreamscope_dreamscope__set_advisor
---

# /advisor

Arguments: $ARGUMENTS

- `on` → `set_advisor` with `enabled: true`; a number after it is `budget_per_phase`.
- `off` → `set_advisor` with `enabled: false`.
- a number alone → `set_advisor` with only `budget_per_phase`.
- nothing → `set_advisor` with no arguments, to read the current state.

Reply with the tool's answer and nothing else. The advisor is opt-in: never turn it on
unless the user's own arguments say `on`.
