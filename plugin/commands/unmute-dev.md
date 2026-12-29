---
description: "Turn Voice on (spoken notifications)"
allowed-tools: ["mcp__plugin_vox-dev_mic__speak"]
---

# /unmute command

Turn Voice on: notifications are spoken. Does not change Notify, which decides
when notifications happen — use `mic:notify` / `vox notify` for that. To set the
session voice, use `/vox:voice`.

## Usage

- `/unmute` — Turn Voice on (spoken notifications)

## Implementation

Call the `speak` MCP tool with `mode="y"`. If the reply has an `error`, or the
call fails, Voice did not change: tell the user the error, and do not confirm.

Otherwise no text output — the panel confirms.
