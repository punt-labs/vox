# Read-only native Vox status (PL-803, PL-2864)

This is the first diagnostic in [native Vox](native-vox.md), not host parity.
`native/pi/index.ts` registers `vox_status` and `/vox:status` (a local UI
notification without inference). `native/opencode/index.ts` registers only
`vox_status`. The OpenCode directory comes from the invoking session, not the
location where the plugin was loaded. Neither binding uses tool input, command
arguments, model-supplied `_caller`, process cwd or an inherited Claude session.
No automatic work runs on load.

## What the reading means

- The client sends one `session_view` with the canonical invoking directory and
  `pi:<session>` or `opencode:<session>`. Invalid identity or directory means no
  request. The 256-character limit includes the prefix.
- `enabled` and `enablement_status` describe repository activation, not daemon
  availability. The TypeScript local helper checks marker metadata at the
  enclosing worktree, not settings contents. Its precedence is checked against
  `EnablementState.resolve_cwd` for all 16 combinations in tests. It does not
  invoke the general-purpose `vox status`, which probes other services. Outside
  a repository or on lookup failure, activation is unknown. A disabled repo can
  still request this diagnostic.
- `configured`, `notify`, `speak`, `vibe_mode`, `vibe` and `vibe_tags` come from
  the matched daemon reply only. `configured` is **not** `enabled`. A skipped
  settings file produces `settings_unreadable: true` and a warning, not the
  private path. Unknown settings have unknown modes and null mood/tags, with
  an explicit error. A refusal does not echo server text. No retries or polling.
- Remaining status work: provider, model, voice, selection and provider health,
  style, program/music state, vibe trace, log health and level, deciding file
  and shared-guide diagnostics. No setup, distribution, notifications, panel,
  calls, music controls or audio are part of this slice.

## Transport and tests

Only IPv4 loopback is supported here. Each request resolves the current user's
private `~/.punt-labs/vox/run` publication anew. Before using its token the
client requires an owned port and PID publication and `lsof` attribution of the
listening port to that PID and UID. Missing attribution (including unavailable
`lsof`) fails closed. This is a point-in-time check, not server authentication
against a malicious same-user process. A trusted launch environment may supply
`VOXD_PORT` **and** `VOXD_TOKEN` together; partial overrides and non-local
`VOXD_HOST` fail closed. Never put credentials in workspace settings. No proxy
agent, redirects, compression, connection URLs in diagnostics or remote hosts.
One text message, at most 64 KiB, must match the request ID and current wire
schema. Cancellation or the three-second client deadline ends the exchange.

Run `make native-deps` then `make test-native` with Node 24.12+ and `lsof`.
These separate targets leave the existing Python checks and offline handoff
unchanged. `make native-lock` is only for intentional dependency updates.
For the real-entry test on macOS, set `PI_MODULES` to the absolute Pi 1.12.0
release `node_modules` directory and `OC_BIN` to the absolute OpenCode 2.6.7
binary, then run `make test-native-hosts`. It exercises a Pi SDK session with
its faux provider and an OpenCode standalone session with scripted loopback
SSE. Both use disposable homes, repositories, synthetic WebSocket replies and
macOS sandbox profiles. No production install or live daemon is required.
The tests do not cover TUI presentation or installation/discovery in user homes.
