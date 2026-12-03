# Session calls: the call agent continues the session's conversation by voice

Design. Status: proposed, awaiting ratification. It extends
[`voice-call-handoff.md`](voice-call-handoff.md) (the brief and the sealed
handoff) and the hook context store in `voxd/hook_*`.

## The problem

A call placed from a Claude Code session opens with "Hi, it's Vox. What are we
working on?", or on a briefed call with "I have the notes on ...". The agent
does not know what the session was doing. The person has to re-explain, and
the call feels like a different, uninformed assistant.

The wanted behavior: the call agent feels like the same agent continuing the
same conversation by voice. It opens in the middle of the thread, says "I" for
the session's work, and knows what is open.

Meanwhile every Claude Code event already flows to voxd through
`plugin/hooks/context-event.sh`, and voxd keeps a bounded per-session summary
(`vox call context --session ID` prints it). The call code does not read that
summary. This design wires it in.

## Facts this design rests on

Each was run or read in the code, not assumed.

1. **The session ID reaches `vox call`.** Claude Code sets
   `CLAUDE_CODE_SESSION_ID` in the environment of commands the Bash tool runs.
   Run in this repo's session, `echo $CLAUDE_CODE_SESSION_ID` printed the
   session's ID, the same key `vox call context --session` accepted. The
   documentation says it updates on `/clear`.
2. **An `AskUserQuestion` question is not stored today.** Redaction keeps its
   text (it blanks only credential-named keys), but the stored tool update
   (`ToolUpdate.from_payload`) keeps the tool name, a fingerprint of the
   input, a file path and a result, so the question and its options are
   dropped. `pending_decision` is filled only by permission and idle
   notifications.
3. **The store keeps one prompt and one assistant message.** `goal` is the
   latest nonempty prompt; `last_assistant_message` is the latest Stop text.
   There is no earlier exchange.
4. **The call prompt is built in voxd** (`CallOpening.options`, `CallSeed`)
   and is size-limited; a brief is added on top of the base budget.
5. **The gap report over-counts after a daemon restart.** A snapshot of this
   session reported 16,763 missing events, everything before the first event
   voxd saw after a restart. The cause is not confirmed; the fix starts from a
   failing test.

## Decisions

### 1. Two call modes, chosen by the session ID

- **Session call:** `CLAUDE_CODE_SESSION_ID` is set. `vox call` sends the ID
  to voxd in `call_start`. The call continues that session.
- **Fresh call:** the variable is unset (a plain terminal). The call keeps
  today's greeting: "Hi, it's Vox. What are we working on?"

No new flag. The mode is read from the environment, so `/vox:call` is
unchanged. `vox call` never guesses a session from the working directory: two
sessions in one repo would be ambiguous. A session ID with no usable context
(see failure cases) falls back to a fresh call.

### 2. voxd builds the context block

voxd reads its hook store for that session ID at call start. The client sends
only the ID. Alternatives:

- The client builds the block and sends it: rejected. Clients stay thin, voxd
  may be on another machine, and the store lives in voxd.
- The session writes the block as it does the brief today: rejected. It is the
  step the person is asking to remove, and it costs the session a model turn.

### 3. The block goes into the opening prompt, not a tool

The block is rendered into the call prompt with the role text, as the brief is.
The opening must sound continuous, and the agent must know the thread before it
speaks its first word. A "get context" tool would put a round trip before the
first sentence. A tool for mid-call lookups is out of scope for this change.

### 4. What the block holds

| Field | Source | Notes |
|---|---|---|
| Recent exchanges | new rolling window of the last N prompt and reply pairs | N is a named constant, default 10, set through a vox setting; prompt clipped to 600 characters, reply to 1,000 |
| Goal | latest nonempty prompt | already stored |
| Open decision | new: the question and options of an `AskUserQuestion` call, plus the existing permission and idle notices | sent with the last assistant message, which holds a plain-text question |
| Open failure | existing | newest tool failure no later success cleared |
| Running tool | existing | the tool name only |
| Active files | existing | the last 8 |

Not sent: tool output text (`last_results`), the gap report, and the ordering
fields (`session_started`, `prompt_epoch`, `turn_seq`, `last_event_at`). The
store keeps them for the worker code. The window is up to about 16 KB, plus the
summary. It gets its own budget added to the base, as the brief does, so a busy
worker list never refuses it. The first code step measures whether the agent
provider limits the prompt size, because the current 10,000-byte cap is
voxd's own (`CallSeed.LIMIT`) and the final window size depends on the answer.

Privacy: users place calls with their own ElevenLabs keys and choose to use
calls, so the block goes to ElevenLabs. Redaction runs before storage. The
block never carries raw tool output.

### 5. The opening and the persona

In a session call the first message is not a greeting. The agent opens in the
thread: what the session was doing and what is open, then the question that
needs the person. The persona text says the agent is the same agent as the
session, speaks as "I" for the session's work, and starts workers as something
it does, not as a separate service. A fresh call keeps the role text and
greeting it has today. The two are separate text blocks, selected by mode, not
one text with conditionals.

### 5a. Persona rewrite scope

Only the identity and opening lines change in session mode. The tool rules,
the worker policy, silence handling and the end-of-call rule are shared.

### 6. What the brief becomes

The call must start fast, so no step on the default path waits on a model.
A session summary written by the session's model would add seconds before
the call starts, and a slow start is how a feature goes unused. History older
than the window is covered by a larger N, which costs nothing, not by a
generated summary.

The brief keeps `topic` and `questions` (with ids and options): they are the
return path, and the handoff answers come back against those ids. It loses
`background`, which the hook context replaces. The session writes a brief only
when it already has open questions for the person. With none, `/vox:call`
places the call at once with no brief, no handoff, and the hook block. The
handoff wire format is unchanged. The `background` field is deleted in the same
change, with no compatibility handling.

### 7. Failure cases

| Case | Behavior |
|---|---|
| Variable unset | fresh call |
| Session ID set, store empty (daemon restarted, or `/clear` changed the ID) | fresh call. A call never opens "mid-thread" on nothing |
| Store has a goal but a gap report shows missing events | the block is sent as is. Gaps are not shown to the agent |
| Question text redacted or absent | the block omits the open decision; the last assistant message still carries a plain-text question |
| voxd remote | works: only the ID travels from the client |
| Block over budget | the oldest exchange is dropped first, then clipped files. Never refuse the call |

### 8. A bare `/vox:call` places the call

The person types only `/vox:call`, and the call starts. The command asks
nothing and waits on no model. The hook context is automatic, and the session
writes questions only when it already has some. Calls assume a headset, so no audio declaration
is typed or asked for. `--aec`, `--script` and `--no-brief` remain optional
overrides for a single call. Whether the audio path can be detected, so that
speakers without echo cancellation are handled without a question, is
investigated in the first code step; until it is, the call does not ask.

### 9. Fit with the other three convergence changes

- Session as a biff-reachable worker, and the shared ledger and return path:
  they change how the call returns results. This design changes only what the
  call knows at the start. The handoff format is untouched.
- Deleting the duplicate copies: unaffected.

## Changes required

1. `vox call` reads `CLAUDE_CODE_SESSION_ID` and sends it in `call_start`.
2. The hook store keeps the last 3 exchanges and the `AskUserQuestion`
   question and options.
3. voxd builds the context block from the store at call start, and renders it
   into the prompt with its own budget.
4. A session-mode opening and persona text. The fresh-call text stays.
5. `plugin/commands/call.md` places the call from a bare `/vox:call` at once,
   with no question, no required flag and no model step. It writes a brief
   only when the session has open questions, and the brief has no
   `background`. `CallBrief` drops the field.
6. The gap over-count is reproduced by a failing test, then fixed.

## Proof

- Unit tests for each change above, each written to fail first.
- The existing `call_e2e` tier gains a session-call case: scripted call with a
  stored session context, asserting the prompt sent to the (fake) agent holds
  the block and the opening is not the greeting.
- A new `live_call` expectation: the stored session has just discussed a
  specific thing. The scripted caller says, "What were we just doing, and what
  did you need from me?" It passes only if the agent answers from the block and
  was told nothing during the call. Run with `make verify-call`.
- A real session call placed by the person, judged by ear for continuity.

## For ratification

1. `background` is deleted and no model step runs on the default path, so the
   call starts at once (decision 6).
2. The window size N is a constant, default 10, configurable (decision 4),
   subject to the provider prompt limit the first code step measures.
