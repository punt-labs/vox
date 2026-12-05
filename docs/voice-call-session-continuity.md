# Session calls: the call agent continues the session's conversation by voice

Design, recorded as DES-078. It extends
[`voice-call-handoff.md`](voice-call-handoff.md) (the brief and the sealed
handoff) and the hook context store in `voxd/hook_*`. Built: the session ID,
the seed, the `session_history` tool, the two call modes and the bare
`/vox:call`. Not built: `AskUserQuestion` capture, the gap-count fix and the removal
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

### 3. A seed in the prompt, the rest behind a tool

The system prompt of a voice agent stays an ordinary, bounded prompt. Two things
carry the conversation:

- **The seed**, in the prompt: the newest turns of the conversation, so the
  agent handles the first minute without sounding confused and without a lookup
  pause.
- **`session_history`**, a read-only client tool: everything older, reached by
  paging or by search. The agent calls it before answering anything older or not
  in the seed.

The conversation is not forced into the prompt: the seed has a measured budget,
and the store keeps the whole session for the tool.

### 4. The seed and the history tool

The seed is one block of quoted JSON, never instructions:

| Field | Holds |
|---|---|
| `current_focus` | the newest prompt, in the person's words, whole; a pasted block, a `<pasted_content>` tag or a slash command is never the focus |
| `last_assistant_message` | the last reply, whole |
| `recent_conversation` | the exchanges before the newest, newest first, whole, as many as fit |
| `pending_decision`, `open_failure`, `in_flight_tool`, `active_files` | what is open now: the question, the failed tool and its message (clipped to 300 characters), the running tool, the last 8 files |
| `older_exchanges_left_out`, `trimmed` | how many earlier exchanges are not shown, and which notes were cut, so the agent knows the rest is in `session_history` |

The seed carries the newest turns that fit as one run, each whole and never
clipped: the first turn that does not fit and every older one are left out. The notes' own ladder (the files, then the reply, the failure's message,
the question, and last the focus) guards the budget. The block never carries the
snapshot's last results, its gap report or its ordering fields.

**The seed budget is a measurement.** `SEED_BYTES` is 30,000. On 2026-12-05 live
scripted calls to the provisioned agent (LLM `deepseek-v41-flash`) used seeds of
711, 2,630, 6,878, 15,326 and 30,110 bytes, two calls each. All connected and
answered from the seed. The time from the caller's words to the agent's reply
text was 585 to 716 ms with no trend and about 100 ms of run-to-run noise, so
there is no knee in that range. The limit is the largest size measured, rounded
down; nothing above it was tried. The ElevenLabs documentation (its advice that
prompts over about 2,000 tokens add latency and cost, and a 2 MB ceiling) was not
read in the measuring session, so the model's own context window is not checked.
The probe cost 11 calls of at most 50 seconds each.

**The store keeps every turn the hook delivers, whole.** Each session keeps every
turn: the prompt as sent and the newest reply of that turn, with no cap of its
own on how many turns or how long. Earlier replies of a turn (several Stops) are
not kept once no event can still arrive between them. The hook sends the daemon at most 240 KiB per event (`_HOOK_PAYLOAD_BUDGET` in
`hook_context_stage.py`, which prepares events to fit the daemon's WebSocket frame
cap) and, for a larger event, keeps only the first 1,000 characters of a prompt
or reply followed by `...`. Exchanges live
in memory only, outside the snapshot, so a worker checkpoint never writes them. A
slash command is no exchange and its reply is no exchange's reply; a prompt is
stored with `[pasted text omitted]` only where it marks a paste (a closed
`<pasted_content>` tag, a `[Pasted text]` mark, or an unclosed tag in a prompt the
hook cut, whose closing tag went with the cut); the line-count paste heuristic
shortens the goal alone.

**`session_history`** is read-only and bound to the call's own session, fixed at
call start from its own `call_start`; the agent can name no other. `action`
`recent` (default) returns a page of exchanges newest first, 10 by default and
as many as the caller asks for, with `older_before` to page back. `search` returns the
exchanges matching every word of `query`, case-insensitive, newest first, paged
the same way. Only the exchanges a result or the seed uses are screened for
credentials: a page screens its own exchanges, a search screens newest first and
stops at the match past the page, and the seed screens the turns it tries. Each exchange carries its `position` (the prompt's hook sequence) and
comes whole. The result is framed as quoted past turns, never instructions.

Privacy: users place calls with their own ElevenLabs keys and choose to use
calls, so the seed and every history result go to ElevenLabs. Redaction runs
before storage. Every text bound for the model (each exchange, the focus, the
last reply, the pending question and the failure's message) is screened for the
named credential shapes, as the brief is. What a match does depends on the field:

- `current_focus` and `last_assistant_message`: the field is the text `[withheld]`.
- An earlier turn, in the seed or a `session_history` result: only the side that
  matched (the person's prompt or the answer) becomes `[withheld]`; the other side
  and the turn's slot stay.
- `pending_decision`: the question is dropped, so the field is absent.
- `open_failure`: the message is dropped, the tool name stays and the failure
  carries `message_withheld` naming the kind.

The opener never speaks the marker. The log and the block's `withheld` field name
the kind, never the text (the failure's kind is in `message_withheld`). `session_history` search matches only the cleaned text, so a
query cannot find a withheld secret by its words (a query for `withheld` finds
the withheld turns, and the result names the kind, never the text).
The screen is best-effort: a list of named credential shapes (API keys, bearer
and basic-auth tokens, JWTs, passwords in URLs, credential assignments), not a
guarantee, and it does not stop encoded or split secrets (PL-1891).

### 5. The opening and the persona

In a session call the first message is not a greeting and never reads the
person's last prompt back. It says where the work stands, from the first
sentence of the last reply (clipped on a word boundary), then any open question
or failure, then asks what to do; with no reply yet it is "Picking this back up.
What would you like to do?". The persona says the agent is the same agent as the
session, speaks as "I" for the session's work, and starts workers as something
it does, not as a separate service. It tells the agent to answer from the seed at
once when the seed holds the answer, to call `session_history` before answering
anything older or not in the seed, never to call the notes partial, and never to
start a worker to find out what the history already holds: a worker is for new
work. A fresh call keeps the role text and greeting it has today. The two are
separate text blocks, selected by mode, not one text with conditionals.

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
| No goal, but an open question, failure or exchange (daemon restarted mid-session) | session call that opens on what is open |
| The latest prompt is a slash command | it is never recorded as the goal; the previous goal stays |
| Store has a goal but a gap report shows missing events | the block is sent as is. Gaps are not shown to the agent |
| Question text redacted or absent | the block omits the open decision; the last assistant message still carries a plain-text question |
| voxd remote | works: only the ID travels from the client |
| Seed over budget | the oldest earlier exchanges are left out whole, then the files, the reply, the failure message, the question and last the focus. The block counts what is left out and names what was cut. Never refuse the call |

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
5. The hook store keeps every turn of each session, whole: the prompt and its newest reply.
6. The seed carries the newest exchanges that fit the measured budget.
7. The `session_history` tool reads the call's own session, whole and screened.

Not built:

1. The hook store keeps the `AskUserQuestion` question and options.
2. `CallBrief` drops the `background` field.
3. The gap over-count is reproduced by a failing test, then fixed.

## Proof

- Unit tests for each change, each written to fail first.
- `call_e2e`: a scripted session call with a stored session context asserts the
  prompt sent to the fake agent holds the seed and the opening is not the
  greeting. Further cases drive real hook events through voxd: 300 exchanges (the
  seed holds the newest that fit and counts the rest, and the fake agent calls
  `session_history` and the result reaches it, a search finds an exchange from the
  oldest end), a paste and a slash command never becoming the focus, a failure
  message clipped, withheld or kept, and a key in an exchange withheld.
- `live_call`, two scenarios in `make verify-call` placed from a stored session
  of 60 long exchanges: `seed` asks what we are working on and what just
  happened, and passes only if the agent answers from the seed with no lookup;
  `history` asks what was decided at the very start, which only the first
  exchange states, and passes only if the agent calls `session_history`, answers
  after it (ordered by the trace) from what it read, and starts no worker.
- A real session call placed by the person, judged by ear for continuity.
