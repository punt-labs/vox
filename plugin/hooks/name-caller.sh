#!/usr/bin/env bash
# PreToolUse (mic tools): write the calling session and its directory into
# the call's arguments.
# Business logic lives in src/punt_vox/plugins/claude_code/caller_stamp.py.
# This runs whether or not vox is on in the repo: the server decides that.
# A failure denies the call, since sent on it would name no session.
if _answer=$(vox hook name-caller 2>/dev/null) && [[ -n "$_answer" ]]; then
  printf '%s\n' "$_answer"
  exit 0
fi
printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"vox could not tell which session is making this call, because the command \"vox hook name-caller\" failed. Nothing was changed. The installed vox may be older than the plugin: update vox, then run \"vox doctor\"."}}'
