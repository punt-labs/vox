# Session calls: the call agent continues the session's conversation by voice

Design, recorded as DES-078. It extends
[`voice-call-handoff.md`](voice-call-handoff.md) (the brief and the sealed
handoff) and the hook context store in `voxd/hook_*`. Built: the session ID,
the context block, the two call modes, the bare `/vox:call` and the exchange
window. Not built: `AskUserQuestion` capture, the gap-count fix and the removal
of `background` (see "Changes required").

## The problem

Without this design, a call placed from a Claude Code session opens with "Hi, it's Vox. What are we
working on?", or on a briefed call with "I have the notes on ...". The agent
does not know what the session was doing. The person has to re-explain, and
the call feels like a different, uninformed assistant.

The wanted behavior: the call agent feels like the same agent continuing the
same conversation by voice. It opens in the middle of the thread, says "I" for
the session's work, and knows what is open.

Meanwhile every Claude Code event already flows to voxd through
`plugin/hooks/context-event.sh`, and voxd keeps a bounded per-session summary
(`vox call context --session ID` prints it). The call code does not read that
summary on its own. This design wires it in.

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

voxd reports the mode in the start reply, the call status and its log, and
`vox call` prints one `context:` line for a session call. The session reads it
after the call ends and never stops or redials a call because of it.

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
| Recent exchanges | a rolling window of the last N prompt and reply pairs, in memory only, never in the snapshot or a checkpoint | N is `DEFAULT_EXCHANGES` (10), set by the `call_exchanges` key of the global vox config, 0 to 100; each prompt clipped to 300 characters and each reply to 500; a slash command is no exchange, and a paste shows as `[pasted text omitted]` |
| Goal | the person's own words of the latest nonempty prompt | a pasted block, a `<pasted_content>` tag or a slash command is never the goal; an untagged prompt over 12 lines with a terminal prompt in it counts only its short lead paragraph, and one without (typed steps, a numbered spec) keeps its first 3 lines; a slash command's reply never replaces the reply before it |
| Open decision | new: the question and options of an `AskUserQuestion` call, plus the existing permission and idle notices | sent with the last assistant message, which holds a plain-text question |
| Open failure | existing | newest tool failure no later success cleared: tool name (80 characters) and its message (300) |
| Running tool | existing | the tool name only |
| Active files | existing | the last 8 |

Not sent: the recent tool results (`last_results`), the gap report, and the ordering
fields (`session_started`, `prompt_epoch`, `turn_seq`, `last_event_at`). The
store keeps them for the worker code. The block has its own budget added to the
base, as the brief does, so a busy worker list never refuses it: 5,000 bytes,
the window included. Over budget it drops the oldest exchanges first, one at a
time, then the files, the reply, the failure's message, the pending decision
and last the goal; a `trimmed` list in the block names what was cut. Whether
the agent provider limits the prompt size is not measured: the caps in
`CallSeed` are voxd's own.

Privacy: users place calls with their own ElevenLabs keys and choose to use
calls, so the block goes to ElevenLabs. Redaction runs before storage. The one
piece of tool output in the block is the open failure's clipped message,
because a tool name alone does not say what went wrong. The block is framed as
quoted notes, never instructions. Every text bound for the model (each
exchange's prompt and reply, the goal, the last reply, the pending question and
the failure's message) is screened for the named credential shapes, as the
brief is. A matching turn keeps its slot as `[withheld]`; a matching goal,
question or last reply is dropped, so the opener never speaks a marker. The log
and the block's `withheld` field name the kind, never the text. The screen is
best-effort: a list of named credential shapes (API keys, bearer and basic-auth
tokens, JWTs, passwords in URLs, credential assignments), not a guarantee, and
it does not stop encoded or split secrets. The persona
says `recent_exchanges` are the recent turns of this same conversation.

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
| No goal, but an open question or failure (daemon restarted mid-session) | session call that opens on what is open |
| The latest prompt is a slash command | it is never recorded as the goal; the previous goal stays |
| Store has a goal but a gap report shows missing events | the block is sent as is. Gaps are not shown to the agent |
| Question text redacted or absent | the block omits the open decision; the last assistant message still carries a plain-text question |
| voxd remote | works: only the ID travels from the client |
| Block over budget | files are cut first, then the reply, the failure message, the pending decision and last the goal. The block names what was cut. Never refuse the call |

### 8. A bare `/vox:call` places the call

The person types only `/vox:call`, and the call starts. The command asks
nothing and waits on no model. The hook context is automatic, and the session
writes questions only when it already has some. Calls assume a headset, so no audio declaration
is typed or asked for. `--aec`, `--script` and `--no-brief` remain optional
overrides for a single call. Detecting the audio path, so that speakers without
echo cancellation are handled without a question, is not designed; the call
does not ask.

### 9. Fit with the other three convergence changes

- Session as a biff-reachable worker, and the shared ledger and return path:
  they change how the call returns results. This design changes only what the
  call knows at the start. The handoff format is untouched.
- Deleting the duplicate copies: unaffected.

## Changes required

Built:

1. `vox call` reads `CLAUDE_CODE_SESSION_ID` and sends it in `call_start`.
2. voxd builds the context block from the store at call start, and renders it
   into the prompt with its own budget.
3. A session-mode opening and persona text. The fresh-call text stays.
4. `plugin/commands/call.md` places the call from a bare `/vox:call`, with no
   question, no required flag and no model step. It writes a brief only when
   the session has open questions, without a `background`.
5. The hook store keeps each session's last N exchanges (N is `call_exchanges`,
   default 10); the block carries them, trimmed and screened as above.

Not built:

1. The hook store keeps the `AskUserQuestion` question and options.
2. `CallBrief` drops the `background` field.
3. The gap over-count is reproduced by a failing test, then fixed.

## Proof

- Unit tests for each change, each written to fail first.
- `call_e2e`: a scripted session call with a stored session context asserts the
  prompt sent to the fake agent holds the block and the opening is not the
  greeting. Further cases drive real hook events through voxd: the window
  (oldest first, only the last ten, trimmed over budget), a paste and a slash
  command never becoming the goal, a failure message clipped, withheld or kept,
  and a key in an exchange withheld.
- `live_call` (not written): the stored session has just discussed a specific
  thing. The scripted caller says, "What were we just doing, and what did you
  need from me?" It passes only if the agent answers from the block and was
  told nothing during the call.
- A real session call placed by the person, judged by ear for continuity.
