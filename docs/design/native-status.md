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
  `EnablementState.resolve_cwd` for all 16 combinations and a non-directory
  `.punt-labs` (absent). There is no standalone structured activation command;
  running Python from a workspace or scraping `vox status` would introduce
  untrusted code or probe unrelated services. The diagnostic distinguishes
  `no_repo` from an unexpected filesystem failure (unknown with a warning)
  rather than claiming an inaccessible marker means disabled. A disabled repo
  can still request this diagnostic.
- `configured`, `notify`, `speak`, `vibe_mode`, `vibe` and `vibe_tags` come from
  the matched daemon reply only. `configured` is **not** `enabled`. A skipped
  settings file produces `settings_unreadable: true` and a warning, not the
  private path. Unknown settings have unknown modes and null mood/tags, with
  an explicit error. `voxd_error` covers both refusals and internal faults
  without echoing server text. No RPC retries or status polling.
- Only after a valid session view **and** positive activation, `select_voice`
  reads the enclosing canonical worktree root, not the invoking subdirectory.
  It names no provider, model or voice. As in `mcp/held_provider.py`, voxd
  owns defaulting and reselection. Its read can resolve a roster and update
  its own computed choice. The client sends no selection changes. Disabled,
  opted-out, absent or unknown activation leaves `provider`, `model`, `voice`
  and `provider_status` null (not queried), without suppressing settings.
- `nothingUsable` means a null choice and `provider_status.reason` of
  `unconfigured`, **not** a daemon outage. Otherwise `provider_status` asks
  only for the held provider, never `preferred`, and never requests live
  verification. An empty model is meaningful, and `say` uses `voice: ""` for
  its default speaker. A held choice can be unusable even with ready credentials.
  `selection_error` reports `noCredentials`, `emptyRoster`, `unknownModel` or
  `unknownVoice` without the daemon message, even if readiness later fails.
  Neither `ok` nor `reselected` is a refusal. The single matched row reports
  `name`, `ready`, `reason` (`ok`, `no_credentials` or `unknown_provider`)
  and a locally rendered `detail`, not arbitrary daemon messages. An RPC error,
  invalid reply, disconnect or interruption reports an error and unavailable
  readiness (`voxd_unavailable`) while retaining validated settings, warnings
  and any already confirmed choice. Check `error` for the cause, including
  `cancelled` or `voxd_timeout`; unavailable is not a credential verdict.
- Remaining status work: style, program/music state, vibe trace, log health and level, deciding file
  and shared-guide diagnostics. No setup, distribution, notifications, panel,
  calls, music controls or audio are part of this slice.

## Transport and tests

Only IPv4 loopback is supported here. Each explicit invocation resolves the current user's
private `~/.punt-labs/vox/run` publication anew. Before using its token the
client requires owned port and PID files, a `ps` command matching the service's
`ProcessIdentity.is_voxd` (direct console script or Python running that script),
and `lsof` attribution of the **established server socket** to that PID and UID.
It connects without credentials, rechecks process identity and matches the exact
reversed IPv4 address/port pair at both ends before reading the token. The HTTP
upgrade adds the token only on assignment of that same client socket. There is
no second dial. Failure, cancellation or timeout disposes of the connection;
a later explicit status request discovers the publication again. Missing or
ambiguous evidence fails closed. TCP connect can finish before voxd accepts.
While the established server tuple is absent, the client waits 100 ms between
identity and socket checks on that same unauthenticated connection, subject
to cancellation and the original three-second deadline.
This trusts OS process and socket reporting, not a cryptographic server identity;
it does not defend against a malicious same-user process. A trusted launch environment may supply
`VOXD_PORT` **and** `VOXD_TOKEN` together; partial overrides and non-local
`VOXD_HOST` fail closed. Never put credentials in workspace settings. No proxy
agent, redirects, compression, connection URLs in diagnostics or remote hosts.
Up to three sequential reads share that socket. Each reply is one text message,
at most 64 KiB, matching a fresh request ID and the current wire schema.
The TypeScript client uses `ws` for a receive limit before buffering an entire
message, without a Python transport subprocess. One three-second budget covers
directory, activation, daemon lookup and all replies. Timeouts name the phase
(`directory_timeout`, `activation_timeout`, `voxd_timeout`); a daemon timeout
does not discard completed activation. A cold voice lookup may exceed the
budget. There is no automatic retry or guarantee a later request will succeed.

Publication discovery requires executable `/bin/ps` and `/usr/sbin/lsof`
(macOS) or `/usr/bin/lsof` (Linux). The client uses `lsof -w` to suppress
unrelated mount warnings. `voxd_unverified` means the client could not verify
the daemon, not that it is down. A utility was missing, could not run, hit
its per-invocation timeout (`ps`: 500 ms; `lsof`: 1200 ms), or exceeded
4096 bytes on stdout or stderr. The client keeps activation, reports unknown
daemon settings and neither reads nor sends the token. Caller cancellation
(`cancelled`) and the overall deadline (`voxd_timeout` during verification)
take precedence. Check system load and utility output for limit failures.
Restore missing system utilities (on Ubuntu, packages `procps`
and `lsof`) or allow the host to execute them at those exact paths, then
rerun status. Changing `PATH` has no effect. Missing publication files,
connection failures and mismatched identities still give `voxd_unavailable`.

Run `make native-deps` then `make test-native` with Node 24.12+ and both utilities.
The publication test starts only a disposable loopback `.venv/bin/voxd` with
silent output outside the workspace, ignoring `TMPDIR`. A synthetic ancestor
control demonstrates why a nested `.git` alone does not isolate settings. Both
origins must report an unconfigured clean checkout, fail after shutdown and
recover on a new PID. On macOS the published daemon runs under `sandbox-exec`
with outbound traffic denied, an empty provider search path and AWS metadata
lookup disabled. A separate enabled checkout checks `nothingUsable` on both
origins. Synthetic success peers require the explicit endpoint
pair. Refusal tests measure raw bytes on substitute connections, not just
completed upgrades. Established-socket verification was exercised on macOS;
Linux verification is separate. Host tests use explicit pairs and do not prove
file discovery under each host runtime.
These separate targets leave the existing Python checks and offline handoff
unchanged. `make native-lock` is only for intentional dependency updates.
For the real-entry test on macOS, set `PI_MODULES` to the absolute Pi 1.12.0
release `node_modules` directory and `OC_BIN` to the absolute OpenCode 2.6.7
binary, then run `make test-native-hosts`. It exercises a Pi SDK session with
its faux provider and an OpenCode standalone session with scripted loopback
SSE. Both use disposable homes, repositories, synthetic WebSocket replies and
macOS sandbox profiles. No production install or live daemon is required.
The tests do not cover TUI presentation or installation/discovery in user homes.
