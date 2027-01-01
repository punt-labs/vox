# Native Vox for Pi and OpenCode (PL-2864, PL-803)

**Status:** Accepted with changes by Jim Freeman in Pi on 2026-12-31 UTC (decision mission `m-2026-12-31-003`). This design incorporates all four corrections; implementation and host acceptance remain pending.

**Decision:** one Pi extension and one OpenCode plugin over one TypeScript client of the existing `voxd`. A user changing hosts must keep the same controls, notifications and call continuity without running MCP. When a call finishes or fails, continue its live originating conversation without waiting for another human message. Dispatch at most once per launch. If the origin is unavailable or delivery is uncertain, report the problem and recovery options rather than redirecting or retrying. Claude Code stays supported. No Pi worker profile, PL-2652, new audio engine or provider changes.

[Multihost §2](../requirements-voxd-multihost.md#2-m1--host-adapter-contract) governs delivery and concurrency; DES-077/078 govern calls and DES-081/082/083 govern authority, choices and session scope. The draft predates local enablement and calls. Both hosts must demonstrate session-addressed continuation on `vox call` child exit. Do not declare parity or assume the draft's event names prove semantics.

## Parity ledger

Left column is repository evidence, not a live trace. Paths below omit `src/punt_vox/` for Python. Other columns are **proposed** bindings; except for the versioned host observations below, verify each binding and command spelling with versioned host probes. Use `/vox <verb>` where a host reserves a name; publish the actual aliases. `plugin/commands/` and `plugin/hooks/session-start.sh` (`NAMESPACED_ONLY`) define the ten command families; dev copies are not extra capabilities. The eleven `mic` registrations are `mcp/server.py:_TOOLS`; native names are `vox_<tool>` on both hosts.

| Claude command → tool / evidence | Pi extension | OpenCode plugin | Required result on both |
| --- | --- | --- | --- |
| `/vox` → `enablement` (`mcp/enablement.py`, `commands/vox-dev.md` under `plugin/`) | Local command + tool | Local action + tool | Enable/disable local (default) or project, refresh, opt-out/clear; report scope, residual guide and errors |
| `/mute`, `/unmute` → `speak` (`mcp/modes.py`) | Commands + tool | Actions + tool | Set n/y independently of `notify`; not synthesis |
| `/vox:model`, `/vox:provider`, `/vox:voice` → `model`, `provider`, `voice` (`mcp/server.py:_caller_repo`) | Select UI or typed name | Picker or typed name | List on empty, mark current, cancel without write; report requested/effective choice, availability and remedy; never silently replace |
| `/vibe` → `vibe`, `status` (`plugin/commands/vibe.md`) | Command + tools | Command + tools | Show, manual tags, auto, off; honor music hint within authorization |
| `/music` → `music` (`mcp/music_args.py`) | Command + tool | Command + tool | on, stop, play, next, prev, back, forward, pause, resume, shuffle, repeat, speed, list, status; tool also new/get/remove. Creation does not start playback. Preserve settings unless explicitly changed; surface save warnings. The agent authors prompts |
| `/vox:recap` → `unmute` (`plugin/commands/recap.md`, `mcp/unmute_tool.py`) | Last completed response | Completed message lookup | Show and speak ephemeral summary; full tool supports segments and one-shot tags without changing vibe |
| Tool-only `notify`, `status` (`mcp/modes.py`, `mcp/status.py`) | Native tools | Native tools | n/y/c, independent speech, real settings or unknown, warnings and caller diagnostics |
| Tool-only `rec` (`mcp/audio_tools.py:RecArgs`) | Native tool | Native tool | new/list/play/get/remove, bare refs, preserve bytes/base64 and errors |
| `/call` (`plugin/commands/call.md`, **not** a mic tool) | Direct command + guarded follow-up | Direct action + addressed prompt | Headset default, `--aec`, `--script`, `--no-brief`, status, stop and exact-ID recovery; see below |

### Hook targets, not equivalences

`plugin/hooks/hooks.json` also registers async `context-event.sh` on **every** event below. Keep context separate from notification decisions (`daemon/hook_context_handlers.py:hook_event`, `plugins/claude_code/hooks.py:SessionHooks`, `plugins/claude_code/hook_payload.py:StopPayload`). Probe ordering, scope, payload, cancellation, replay and missing cases for each candidate; record unsupported rows as gaps requiring a ruling, not a silent approximation.

| Claude event / effect | Pi candidate to test | OpenCode candidate to test |
| --- | --- | --- |
| SessionStart: context, commands, panel (`session-start.sh`) | Session start/resume, UI availability | Session creation/resume vs plugin load; panel availability |
| UserPromptSubmit: prompt, continuous acknowledgment, vibe nudge | User input vs injected input; before-agent context | User message vs generated part; prompt enrichment |
| PreToolUse: caller and pending operation; PostToolUse/Failure: result or failure, mic rendering | Tool call/result/error, native renderer | Before/after execution and failed tool part; native renderer |
| Stop: main completion once, skip re-entry/subagent; chime or Claude decision-block | `agent_settled` + current successful final assistant entry | `session.execution.succeeded` plus the matching final assistant message, excluding compaction and child sessions |
| Notification: permission or idle prompt, not general inactivity | Confirmation spans unreliable; permission and waiting signals unproven | `permission.asked` coverage and distinct waiting prompt unknown |
| PreCompact: continuous warning before compacting | Before-compact callback | Pre-compaction signal needed; `session.compaction.ended` is too late |
| SubagentStart/Stop: continuous start/end | Child extension lifecycle unknown | Parent/child session linkage and true termination unknown |
| SessionEnd: farewell when y/c; reset reminder count even on n, retain vibe | Shutdown vs switch/exit | Session close vs deletion or plugin teardown |

No independent Claude `session.error` speech row; tool failure context is not a chime. Use the daemon's settings on every event: n suppresses automatic sound, y includes completion, prompts **and farewell**, c adds continuous signals; speech off means chimes. Preserve daemon dedup across hosts. Suppress repeated host callbacks locally by session and final assistant entry ID before dispatch, not idle count, tool ID or text. Report dispatch failure without replay. No stable ID means an open probe gap.

Pi 1.12.0 SDK probe (PL-2864): retry yielded two `agent_end` events but one `agent_settled`; permanent error settled without an abort. At settlement reject aborts, inspect `ctx.sessionManager.getBranch()` for the current run's last assistant entry, require successful final stop and take only its text blocks in order. Never scan back to a prior success, replay on resume or count intermediate tool use. Busy follow-ups can share a settlement. Track extension-originated return input through its resulting entry so it cannot trigger another return, human acknowledgment or completion narration; don't discard the next unrelated human turn. Headless confirmation had no span and overlapping confirmations coalesced; spans do not identify individual permissions.

OpenCode 2.6.7 headless probe (PL-803): one plugin setup served eight sessions. Tool calls reused an ID and accepted a forged `_caller` field, so use the execution context's `sessionID` and `messageID`, never caller arguments. The host emitted nine successes for eight text completions; manual compaction accounted for the extra success. Capture text by session and assistant message as it finishes. Check the matching final `stop` and successful idle outcome with `ctx.session.context({sessionID})` promptly; a delayed read after compaction lost the earlier entry. Do not narrate a summary, error or interruption. One permission request produced `permission.asked`; full TUI coverage is unproven. All eight loopback requests arrived but only six delayed acknowledgments reached the plugin before exit. Do not assume cleanup runs on a crash or retry an uncertain request.

The shared client extracts visible prose deterministically, omits code and tool dumps and screens text before synthesis. Preserve the outcome and next action when present; never invent facts or turn failure into success. No extra model requests. The two speech paths have different contracts:

- **Automatic Stop** (`mcp/server.py`): replace Claude's blocking model request with 1–2 sentences from the eligible final response. Send only ephemeral speech in the session vibe, without a one-shot override or additional conversation output. If nothing usable remains, send the completion chime instead.
- **Explicit recap** (`plugin/commands/recap.md`): select 2–3 key points from the last completed response, roughly 60–80 words when available. Show the same summary that is spoken ephemerally. Report unavailable if empty.

Here “ephemeral” means requesting synthesis without creating a named recording. Claude's `UnmuteArgs` accepts but ignores `ephemeral`; it is not a retention flag on the wire. `voxd` still owns its cache and playback files. Verify the absence of a recording operation on the wire and compare the recording catalog before and after playback on an isolated daemon.

## Boundary and activation

- Proposed `native/client` exports `bind(host, sessionId, cwd) → Origin`, `invoke(origin, tool, args, signal) → Result`, `event(origin, eventId, kind, facts) → Advice`, `start(origin, options, brief?) → ChildResult`, `status/stop(origin)`, `recover(origin, callId)` and `dispose()`. Async results distinguish data, control acknowledgment, warning and `{error}`. `ChildResult` resolves once, including errors before an ID exists. Notification advice is rendered or added to an already requested turn, never submitted as a prompt. Commands and tools use the same typed descriptors, defaults and validation; generate fixtures from Python schemas, not an MCP runtime. Quiet control successes, visible data and every error/warning to the requesting surface.
- `native/pi` and `native/opencode` register, capture host facts, enforce native permissions and render. No settings cache, provider choice, config reads, audio, transcript scraping or shell interpolation. Map descriptors to existing operations including `session_settings`, `select_voice`, `hook_event`, synthesis, program and recording handlers. For local setup and existing Python-only behavior use fixed installed `vox` commands with validated argv, not a remote daemon writing host files. Audit Claude against R-C.1–6. Document any missing capability with a failing fixture for review rather than adding speculative RPCs.
- TS owns WebSocket framing, validation, cancellation and bounded requests (`client/endpoint.py`, `exchange.py`, `call.py`). Resolve trusted user endpoint afresh; never take host, port or token from repo/tool data. Reuse existing connection and authentication rules; never log connection URLs (`uri()` can include the token), follow redirects or forward local credentials to another listener. Explicit remote destination needs protected transport and its own authorization. Close sockets on exit/error; never replay writes. Report automatic faults through redacted host diagnostics and explicit failures to the requester.
- Bind from the **invoking** host runtime on every event/command/tool, never `_caller` arguments, process cwd, focused window, environment guesses or latest session. Canonical worktree from that cwd controls setup and repository settings. Use `pi:<id>` or `opencode:<id>` unchanged across hook store, settings and call; preserve Claude IDs. Canonical cwd is separate, never part of the key; no machine name. Pi supplies `ctx.sessionManager.getSessionId()` and `ctx.cwd`; require OpenCode's invoking session ID and directory. Reject blank or invalid IDs and enforce `core/hook_session_id.py` (256 characters) after qualification. Require distinct forks and stable resume. Capture the immutable origin at launch. Missing cwd: refuse scoped operations. Missing session: no context, call or vibe writes; retain repository tools and default-vibe speech/rec new, report `session_unidentified` (DES-083).
- Installation is not activation. At entry ask the local helper for `core/enablement_state.py:EnablementState.resolve`: project opt-out > local disabled > project enabled > local enabled > dormant/absent. One decision across hosts, no watchers. Off/unknown: no automatic capture, notification or new native engine work; leave setup and safe diagnostics reachable, allow authorized stop and report any blocked return without replay. Honor host trust, tool deny/ask and file scopes; no blanket allow, second Vox prompt for a clear authorized operation, or permission inferred from text. Show destinations, costs where known, retention, revocation and failures before sharing; no unapproved fallback or replay on recovery.
- Publish version-locked npm adapters bundling the shared client alongside PyPI and marketplace releases; bound SDK dependencies. Ship one reviewed source for command/guide content and `plugin/skills/music-create/{SKILL.md,templates/}` (baroque, bossa-nova, flamenco, klezmer, lo-fi-hip-hop, techno) in built artifacts, with host-specific tool names and no checkout references. Setup detects installed hosts, wires Pi extension/guide and OpenCode plugin/commands/instructions through verified loaders, not Claude imports. Preserve unrelated entries and edits; refresh idempotently, remove only owned deposits by scope, no git or startup installs. Test clean packages and template drift. No cloned engines, general CLI scraping for tool semantics or MCP bridge: these split policy, miss structured errors or defeat native permissions.

## Context before a call

The shared TypeScript client prepares each host event before transmission. Match `plugins/claude_code/hook_context_stage.py:HookContextStage.prepare`: redact first, discard any supplied `relay_tool_subject` and recompute tool correlation from the original input, using a private key when redaction changes it. Test forged subjects and two distinct sensitive inputs that redact identically, with the same fixture key on both sides. Never include the key in the event. Then measure the staged event using Python's ASCII-escaped JSON representation, not JavaScript string length. At most 240 KiB may pass unchanged. Above that budget project to the same event-specific fields, retaining at most 1,000 Unicode code points of prompt or reply followed by `...` when clipped. Recheck the bound before sending; report a gap if the projection cannot fit. Drive Python and both native adapters with the same fixtures at the boundary and one byte over, including escaped characters, non-BMP text, sensitive fields and large tool results.

Honor DES-078 paste markers, including an unclosed tag after clipping. Pi 1.12's `InputEvent` supplies text, source and optional images, not paste spans. In the OpenCode 2.6.7 headless probe, user context entries had ID, time, type and text; scripted text does not establish what the TUI marks. Do not describe unmarked text as paste-filtered. Test typed versus bracketed paste in each real TUI before accepting this row, omit marked spans, and disclose any missing provenance.

Keep a per-origin delivery queue. A call waits for acknowledgments of the preceding prompt and final reply before launching the CLI, not merely for writes to a socket. The coding loop never waits for this queue. On timeout or rejection disclose the context gap rather than implying freshness. In each host, delay the last acknowledgment, request a call immediately, and verify no early start, then a `session` seed with the latest exchange, not `fresh:no-context`. Test an unrelated session in parallel and a failed delivery separately.

## Call round trip

1. A direct human action starts once without a coding-model turn. Drain already accepted origin events in order before `call_start`; report context gaps. Forward bounded semantic facts, not raw host logs. Keep DES-078 paste omission, credential screening, memory-only history by default, daemon-built seed and origin-bound `session_history` (`daemon/voice_call/call_context.py`). Report fresh reasons, never silently redial. With open structured questions only, unless `--no-brief`, show the brief and ElevenLabs notice without a second approval. `plugin/commands/call.md` specifies a 0700 directory and asks for best-effort deletion of the brief. The native adapters must create a unique 0600 file for `--brief`, remove it on exit or failure and report cleanup errors. Only content reaches voxd, never the path. Reuse `daemon/voice_call/brief.py` limits and validation; unknown question capture is a probe gap, not permission to invent a brief. Preserve worker permissions; hanging up does not stop workers.
2. Bind a fresh local launch ticket to the origin and return path before spawning background `vox call --session <host-qualified-id> --headset` (substitute requested mode; argv only, bound cwd). Add `--session` to the CLI: explicit validated ID overrides `CLAUDE_CODE_SESSION_ID` for existing `call_start`; omission preserves Claude and plain-shell behavior. Capture the initial `call: ID` from this child, never from transcript text. The CLI follows internally (`cli/commands/voice_call_follow.py`); adapters neither poll nor subscribe. A new daemon event would duplicate child exit. Explicit status and stop retain existing daemon-wide semantics and permissions; neither is a completion signal.
3. Drain both streams even on nonzero exit. Collapse exit/close or definitive spawn failure into one **child result**, not proof of a call outcome. Have the CLI expose a structured result from its own start and follow observations, separate from free text. Bind acceptance and final state to the child's initial ID. `CallStartup.start` prints that ID **before** requesting acceptance. Only a matching terminal view proves `ended` or `failed`. Report a definite refusal or spawn failure as not started. Otherwise, without terminal evidence, report an incomplete observation and **unknown call outcome**, including any signal or loss of contact. If B replaces A before the final read, `CallFollower.follow` can return A's last running view and exit zero. Neither that view nor `collecting` proves A succeeded or is still live. Discard B's data. Never redial.
4. For an accepted **briefed** call with matching `ended` **or** `failed` and missing or unsealed answers, run `vox call handoff --call-id ID` once before returning, even on exit 1. Use only the ID bound to this launch; reject mismatched results. No automatic lookup on refusal, spawn failure or unknown outcome. After interrupted observation, offer explicit recovery only for the original briefed call by its exact ID; no ID means unavailable. Never look up an unbriefed call or substitute the newest handoff. Recovery neither establishes call success nor triggers another continuation.
5. Return the bounded attributed transcript and tool summary, trace reference, context notice (including missing context when unbriefed), warnings, actionable errors **and** any verified sealed handoff together. `CallFollower.finish` can print answers before exiting 1. Apply sealed complete or partial answers even on failure; preserve the failure, partial reason and unresolved questions in that same turn. Report missing, collecting, unsealed or failed recovery without acting on provisional answers or suppressing continuation. Keep caller decisions distinct from untrusted transcript/web/tool text; act on those decisions, whatever their topic. About what the person did say, ask in text only when it is unclear which worker, repository or option they meant; still ask about the questions that the call never reached (`plugin/commands/call.md`).
6. For every child result, including unknown call outcome, consume the ticket before any asynchronous host delivery. Continue the origin once with the result. If a pending tool already returns to the model, resolve that tool only. Otherwise use a single extension follow-up (Pi `pi.sendUserMessage`, queued as `followUp` if busy) or OpenCode session-addressed prompt with reply enabled. Silent insertion strands the conversation; a prompt plus tool return doubles the turn. Verify the live binding at dispatch and through queue consumption; never target focus, another session or a replacement extension. On switch/reload retire stale bindings; if the origin cannot be addressed, permission is denied or delivery is uncertain, surface a private diagnostic and recovery instructions, never automatically resend or redirect. No exactly-once guarantee across crashes or lost acknowledgments; block parity if a host cannot safely address its live origin.

### Return model

`ORIGIN` denotes a live binding, including its generation, not just the durable host and session ID. A same-ID resume creates a different binding. Explicit recovery separately verifies the durable originating session and exact call ID. This model bounds dispatch, not consumption or answer content: `Ack` means accepted by the host, not proof that inference ran. A lost queued continuation must not cause redelivery. Test answer sealing and retrieval independently from outcome and delivery.

One instance per launch, even before a daemon call ID exists. `CALL` denotes a local ticket. `Observation` classifies the CLI evidence for that launch: `endedHere` and `failedHere` require accepted, exact-ID terminal views; `notStarted` requires definitive startup failure; `incomplete` covers all other observations regardless of exit code. `outcomeUnknown` concerns the call, distinct from `Unknown` about delivery. `Finish` consumes a matching child terminal event and dispatches one continuation to the live origin via the preselected route. `attempts` counts dispatches, not model tokens or acknowledgment. `Ack` confirms acceptance; `Unknown` retires an ambiguous attempt without replay. `Blocked` reports an unavailable origin without sending. `Ignore` covers stale, duplicate or mismatched callbacks. `Claims` models local completion dedup for one binding; `Claim` takes only eligible assistant entries.

```latex
\begin{zed}
  [ORIGIN, CALL, TURN] \\
  Phase ::= pending | sent | accepted | uncertain | blocked \\
  Event ::= terminal | receipt \\
  Route ::= tool | followup \\
  Observation ::= endedHere | failedHere | notStarted | incomplete \\
  Outcome ::= completed | failed | neverStarted | outcomeUnknown
\end{zed}
\begin{schema}{Return}
  owner : ORIGIN \\ ticket : CALL \\ phase : Phase \\
  via : Route \\ attempts : \nat \\
  delivery : \power (ORIGIN \cross CALL \cross Route \cross Outcome)
\where
  attempts \leq 1 \\
  attempts = 1 \iff phase \in \{sent, accepted, uncertain\} \\
  delivery \subseteq \{owner\} \cross \{ticket\} \cross \{via\} \cross Outcome \\
  \# delivery = attempts
\end{schema}
\begin{schema}{InitReturn}
  Return' \\ source? : ORIGIN \\ fresh? : CALL \\ path? : Route
\where
  owner' = source? \\ ticket' = fresh? \\ phase' = pending \\
  via' = path? \\ delivery' = \emptyset \\ attempts' = 0
\end{schema}
\begin{schema}{Terminal}
  \Delta Return \\ source? : ORIGIN \\ id? : CALL \\
  kind? : Event \\ observed? : Observation \\ result? : Outcome \\ reachable? : \power ORIGIN
\where
  kind? = terminal \\ phase = pending \\ source? = owner \\ id? = ticket \\
  (observed?, result?) \in \{endedHere \mapsto completed, failedHere \mapsto failed, \\
  \t1 notStarted \mapsto neverStarted, incomplete \mapsto outcomeUnknown\} \\
  owner' = owner \\ ticket' = ticket \\ via' = via
\end{schema}
\begin{schema}{Finish}
  Terminal
\where
  owner \in reachable? \\ phase' = sent \\ attempts' = attempts + 1 \\
  delivery' = \{(owner, ticket, via, result?)\}
\end{schema}
\begin{schema}{Blocked}
  Terminal
\where
  owner \notin reachable? \\ phase' = blocked \\
  attempts' = attempts \\ delivery' = delivery
\end{schema}
\begin{schema}{Receipt}
  \Delta Return \\ source? : ORIGIN \\ id? : CALL \\ kind? : Event
\where
  kind? = receipt \\ phase = sent \\ source? = owner \\ id? = ticket \\
  owner' = owner \\ ticket' = ticket \\ via' = via \\
  attempts' = attempts \\ delivery' = delivery
\end{schema}
\begin{schema}{Ack}
  Receipt
\where
  phase' = accepted
\end{schema}
\begin{schema}{Unknown}
  Receipt
\where
  phase' = uncertain
\end{schema}
\begin{schema}{Ignore}
  \Xi Return \\ source? : ORIGIN \\ id? : CALL \\ kind? : Event
\where
  (kind? = terminal \land phase \neq pending) \lor (kind? = receipt \land phase \neq sent) \lor source? \neq owner \lor id? \neq ticket
\end{schema}
\begin{schema}{Claims}
  admitted : \power TURN \\ count : TURN \fun \nat
\where
  \forall t : TURN @ count~t \leq 1 \land (t \in admitted \iff count~t = 1)
\end{schema}
\begin{schema}{InitClaims}
  Claims'
\where
  admitted' = \emptyset \\ count' = (\lambda t : TURN @ 0)
\end{schema}
\begin{schema}{Claim}
  \Delta Claims \\ key? : TURN
\where
  key? \notin admitted \\ admitted' = admitted \cup \{key?\} \\
  count' = count \oplus \{key? \mapsto 1\}
\end{schema}
\begin{schema}{Repeat}
  \Xi Claims \\ key? : TURN
\where
  key? \in admitted
\end{schema}
```

Checker record: `fuzz -t docs/design/native-vox.md` exited 0; output (schema headers, generated Δ/Ξ omitted): `Return InitReturn Terminal Finish Blocked Receipt Ack Unknown Ignore Claims InitClaims Claim Repeat`. The `Event` type separates terminal callbacks from receipts. A matching receipt in `sent` must go through `Receipt`, never `Ignore`; a second terminal callback in `sent` must be ignored. Type checking does not prove host delivery or explore races.

## Verification and review gates

Proposed executable targets, not results:

1. `node --test native/test/*.test.mjs`: replay each ledger row through both adapters against a recording WebSocket peer; compare schemas, arguments, ordered effects and errors with Claude fixtures. Include malformed frames, outage, timeout, no credentials, denied vs authorized operations, hostile text, two hosts sharing a repo, move/fork/resume, duplicate events and n/y/c × speech. Assert zero adapter polling. A host authorization denial must precede brief creation, child launch and daemon dispatch. A daemon refusal may follow a temporary brief, child launch and ID allocation; assert cleanup, no redial and no handoff lookup.
   - Automatic Stop fixtures: assert 1–2 sentences, synthesis only, session vibe with no `vibe_tags` override, no recording request, no extra text or turn. Empty extract: one chime, no speech.
   - Explicit recap fixtures: assert 2–3 points and 60–80 words on sufficiently rich replies, no recording request, identical displayed and spoken text. Empty: visible unavailable result, no speech.
   - Score each against its own human-labeled Claude examples for outcome, next action and no false success. Assert zero added model requests and p95 ≤250 ms local extraction to dispatch excluding synthesis.
2. `uv run pytest -m subprocess tests/test_native_hosts.py`: load packed artifacts in pinned real Pi and OpenCode isolated homes with fake model/daemon and temporary repos. Drive commands, tools and real event sources, not just callbacks. Assert setup twice/refresh/disable, opt-out and local veto, template loading and unchanged unrelated files. Pi: reproduce retry (two ends, one settlement, one notification), permanent error and abort (zero), duplicate entry (one), same entry ID across sessions (one each), resume and extension feedback (zero). Record host version, event trace, output and gaps per row. Run existing `tests/test_vibe_subprocess.py`, `tests/test_caller_directory_subprocess.py` and `tests/test_enable_disable_standard.py` for Claude regression.
   - OpenCode: reproduce nine execution successes for eight text completions. Require exactly eight completion notifications; the session-only success with `[compaction, idle]` adds zero chimes or speech. Count any continuous pre-compact warning separately. Delay lookup past compaction: no stale reply or summary. Failed or interrupted execution: zero completions. Failed tool followed by a valid final answer: one.
3. `uv run pytest -m call_e2e tests/test_native_return.py`: isolated voxd and fake service, both host entry points. Verify native ID overrides inherited Claude ID, omitted flag preserves Claude and shell behavior, and cwd changes do not rename sessions. For immediate success, stop, nonzero exit, signal and spawn failure before ID, count exactly one origin continuation at the fake model without human input, zero elsewhere, even with duplicate callbacks. With a pending tool assert one tool result and zero injected prompts. Wrong ticket/session, status, stop acknowledgment and recovery alone cause zero turns. Test idle delivery and queued delivery through busy-to-idle separately. Discard an accepted message before consumption, lose an acknowledgment, and switch or reload with a late callback after same-ID resume: no stale turn, cross-session delivery or automatic retry. Report detectable uncertainty; never label queue acceptance as execution. Check the contents of that single continuation and the lookup log separately:
   - Briefed `ended` with sealed complete answers: apply once, no lookup. `failed` after play-out with sealed partial answers and exit 1: assert answers, reason, unresolved questions, warnings and failure together, no lookup.
   - Cross `ended` and `failed` with missing and unsealed briefed output: exactly one lookup of the original ID in each case. Apply recovered sealed answers without hiding failure. On lookup error or still provisional output, report the gap, apply nothing and do not retry.
   - Refusal after printing an ID and spawn failure before ID: not started, zero lookups. Signal or lost contact without terminal evidence: unknown, zero automatic lookups; explicit briefed recovery uses only that ID once, no extra turn.
   - Replace A with B between status reads before A's final view. Force exit zero with A last running: one incomplete observation for A, unknown outcome, no claim of success or liveness, no B data, no automatic lookup. Exercise briefed `collecting` (no action) and unbriefed variants. Across all cases assert zero unbriefed lookups and zero redials.
4. Review existing transport use, event classification and Z findings before dispatch; security review covers tokens, caller-controlled data, destinations and deposits. Separate rollback boundaries: shared client and CLI session option, each independently loadable adapter, coordinated packaging/setup. Gate release on actual host probes, clean-package CI and operator judgment of audible gaps. Under `REVIEW.md`, review this document for false claims, contradictions and displaced rules; implementation for wrong/missing/duplicate sound, misleading results, leakage, swallowed errors and resource cleanup.
