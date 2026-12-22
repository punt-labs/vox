#!/usr/bin/env bash
# Format vox MCP tool output for the UI panel.
#
# Two-channel display (see punt-kit/patterns/two-channel-display.md):
#   updatedMCPToolOutput  → compact panel line (♪ prefix, max 80 cols)
#   additionalContext     → full JSON for the model to reference
#
# No `set -euo pipefail` — hooks must degrade gracefully on
# malformed input rather than failing the tool call.

INPUT=$(cat)
TOOL=$(printf '%s' "$INPUT" | jq -r '.tool_name')
TOOL_NAME="${TOOL##*__}"
# The single `music` tool routes on its subcommand argument (on/off/play/next/
# list/status/new/get/remove); read it from the tool input to pick the panel form.
SUBCOMMAND=$(printf '%s' "$INPUT" | jq -r '.tool_input.subcommand // empty')
RESULT=$(printf '%s' "$INPUT" | jq -r '
  def unpack: if type == "string" then (fromjson? // .) else . end;
  if (.tool_response | type) == "array" then
    (.tool_response[0].text // "" | unpack)
  else
    (.tool_response | unpack)
  end
  | if type == "object" and keys == ["result"] then (.result | unpack) else . end
')

# Extract voice name from single-result JSON.
# Falls back to "the voice" when missing or empty.
extract_voice() {
  local data="$1"
  VOICE=$(printf '%s' "$data" | jq -r '.[0].voice // .voice // empty' 2>/dev/null)
  [[ -z "$VOICE" ]] && VOICE="the voice"
}

# Infer possessive pronoun for a voice name.
voice_pronoun() {
  local name
  name=$(echo "$1" | tr '[:upper:]' '[:lower:]')
  case "$name" in
    matilda|joanna|jessica|rachel|emily|aria|lily|charlotte|alice|domi|elli|freya|gigi|serena|glinda|mimi|nicole)
      echo "her" ;;
    adam|josh|sam|matthew|daniel|james|clyde|ethan|fin|harry|liam|patrick|thomas|michael|george|callum)
      echo "his" ;;
    *)
      echo "their" ;;
  esac
}

# Pick a random element from positional arguments (Bash 3.2 compatible).
pick_random() {
  local idx=$((RANDOM % $#))
  shift "$idx"
  echo "$1"
}

# First line of a tool's ♪-prefixed "message" field, or empty when absent.
# The music tools author their own concise panel line; the panel shows it
# verbatim (first line only, to stay within the compact channel).
message_line() {
  printf '%s' "$1" | jq -r 'if type == "object" and has("message")
    then (.message | split("\n")[0]) else empty end' 2>/dev/null
}

# $ctx carries the full tool RESULT, which for rec_get includes an arbitrarily
# large base64 recording. Feed it to jq via --rawfile from a process
# substitution, never --arg: an --arg value lands in jq's argv and a payload
# past ARG_MAX would make the whole hook fail exec, delivering neither the panel
# line nor the context. Read from a pipe and no size limit applies.
#
# A reply's "warning" names something the user must act on, so it outranks both
# the one-line panel and the stay-silent directive: it is appended to the panel,
# and the agent gets the RESULT that carries it instead of being told to say
# nothing. A context that is neither (the vibe music hint) gains it as a line.
emit() {
  local summary="$1" ctx="$2"
  if [[ -n "$WARNING" ]]; then
    summary+=$'\n'"  warning: ${WARNING}"
    if [[ "$ctx" == "$STOP_NARRATION" ]]; then
      ctx="$RESULT"
    elif [[ "$ctx" != "$RESULT" ]]; then
      ctx+=$'\n\n'"warning: ${WARNING}"
    fi
  fi
  jq -n --arg summary "$summary" --rawfile ctx <(printf '%s' "$ctx") '{
    hookSpecificOutput: {
      hookEventName: "PostToolUse",
      updatedMCPToolOutput: $summary,
      additionalContext: $ctx
    }
  }'
}

# The music playback controls (stop/play/next/prev/pause/resume) and vibe are
# pure fire-and-forget: EVERY slash-command flow that drives them documents "no
# text output — the panel confirms," so the panel line above is the entire
# response. `music on` is not one of them: it plays nothing, so its flow speaks.
# Handing the agent the result JSON reads as "here is data, describe it" and
# provokes redundant narration. On success their additionalContext carries this
# terminal stop-narration directive instead.
#
# The other mic tools each back at least one flow that REQUIRES an agent reply
# derived from the payload — record returns saved file paths, unmute drives
# /vox model|provider ("Switched … to X"), speak drives /mute (a phrase reply),
# notify drives /vox c (lists featured voices). Those keep the RESULT, exactly
# like the query tools (status/who/music_list), so the flow has the data.
STOP_NARRATION="The audio panel has already shown this to the user. This tool call is the complete response — reply with no text, no summary, no narration. Stop."

WARNING=$(printf '%s' "$RESULT" | jq -r 'objects | .warning // empty' 2>/dev/null)

# Error guard: if the result contains an error field, surface it directly.
ERROR_MSG=$(printf '%s' "$RESULT" | jq -r '.error // empty' 2>/dev/null)
if [[ -n "$ERROR_MSG" ]]; then
  emit "♪ error: ${ERROR_MSG}" "$RESULT"
  exit 0
fi

# Every legitimate success payload is a JSON object (control tools) or array
# (record/unmute). Anything else non-empty is a FastMCP uncaught-exception error
# string (e.g. "Error executing tool music: KeyError: 'style'"), which is bare
# text — not our {"error":...} contract. Surface it; never let a success branch
# turn it into a stay-silent directive.
if [[ -n "$RESULT" ]] && ! printf '%s' "$RESULT" | jq -e 'type == "object" or type == "array"' >/dev/null 2>&1; then
  emit "♪ error" "$RESULT"
  exit 0
fi

# provider/model/voice return a select_voice reply: the selection plus a
# `result` code. The panel names what is selected, and the code when it is not
# ok; the agent keeps the whole reply. A reply without `result` falls through.
if [[ "$TOOL_NAME" =~ ^(provider|model|voice)$ ]] \
  && printf '%s' "$RESULT" | jq -e 'type == "object" and has("result")' >/dev/null 2>&1; then
  SELECTION=$(printf '%s' "$RESULT" | jq -r '
    [.provider, .model, .voice | select(type == "string" and . != "")]
    | join(" · ")')
  CODE=$(printf '%s' "$RESULT" | jq -r '.result | select(. != "ok") // empty')
  MSG="♪"
  [[ -n "$SELECTION" ]] && MSG+=" ${SELECTION}"
  [[ -n "$CODE" ]] && MSG+=" (${CODE})"
  emit "$MSG" "$RESULT"
  exit 0
fi

if [[ "$TOOL_NAME" == "unmute" ]]; then
  extract_voice "$RESULT"
  PRONOUN=$(voice_pronoun "$VOICE")
  PHRASES=(
    "♪ ${VOICE} has spoken"
    "♪ ${VOICE} said ${PRONOUN} piece"
    "♪ ${VOICE} delivered"
    "♪ heard from ${VOICE}"
  )
  emit "$(pick_random "${PHRASES[@]}")" "$RESULT"
  exit 0
fi

# The single `rec` tool routes on its subcommand. Every rec verb keeps its
# RESULT for the agent to act on -- a bare store id, a base64 clip -- so none is
# a silent control action. rec get names the id and size only, NEVER the base64
# blob, so the compact channel is not flooded with an inline recording.
if [[ "$TOOL_NAME" == "rec" ]]; then
  case "$SUBCOMMAND" in
    new)
      # rec new returns a LIST of {id,bytes,cached}, one per synthesized segment.
      COUNT=$(printf '%s' "$RESULT" | jq -r 'length' 2>/dev/null || echo "?")
      extract_voice "$RESULT"
      PHRASES=(
        "♪ ${VOICE} recorded ${COUNT} track(s)"
        "♪ ${COUNT} track(s) saved"
      )
      emit "$(pick_random "${PHRASES[@]}")" "$RESULT"
      ;;
    list)
      COUNT=$(printf '%s' "$RESULT" | jq -r '.recordings | length' 2>/dev/null || echo "?")
      emit "♪ ${COUNT} recording(s) in the store" "$RESULT"
      ;;
    play)
      REF=$(printf '%s' "$RESULT" | jq -r '.played // "the recording"' 2>/dev/null)
      emit "♪ playing ${REF}" "$RESULT"
      ;;
    get)
      ID=$(printf '%s' "$RESULT" | jq -r '.id // "the recording"' 2>/dev/null)
      BYTES=$(printf '%s' "$RESULT" | jq -r '.bytes // "?"' 2>/dev/null)
      emit "♪ fetched ${ID} (${BYTES} bytes)" "$RESULT"
      ;;
    remove)
      REF=$(printf '%s' "$RESULT" | jq -r '.removed // "the recording"' 2>/dev/null)
      emit "♪ removed ${REF}" "$RESULT"
      ;;
    *)
      emit "$(message_line "$RESULT")" "$RESULT"
      ;;
  esac
  exit 0
fi

if [[ "$TOOL_NAME" == "vibe" ]]; then
  VIBE_DATA=$(printf '%s' "$RESULT" | jq -r '.vibe // empty' 2>/dev/null)
  if [[ -n "$VIBE_DATA" ]]; then
    VIBE_TAGS=$(printf '%s' "$VIBE_DATA" | jq -r '.vibe_tags // empty' 2>/dev/null)
    if [[ -n "$VIBE_TAGS" ]]; then
      MSG="♪ vibe shifted to ${VIBE_TAGS}"
    else
      MOOD=$(printf '%s' "$VIBE_DATA" | jq -r '.vibe // empty' 2>/dev/null)
      if [[ -n "$MOOD" ]]; then
        MSG="♪ mood: ${MOOD}"
      else
        MSG="♪ vibe updated"
      fi
    fi
  else
    MSG="♪ vibe updated"
  fi
  # When music plays, the vibe reply carries an imperative music_hint: an
  # instruction to author 12 fresh prompts, make an album in the new mood and
  # play it once a track is finished. That directive IS the next action, so hand
  # it to the agent as additionalContext in place of the stop-narration
  # directive -- otherwise the silent set swallows it and nothing is made.
  # Music off: no hint, so the vibe change stays silent.
  MUSIC_HINT=$(printf '%s' "$RESULT" | jq -r '.music_hint // empty' 2>/dev/null)
  if [[ -n "$MUSIC_HINT" ]]; then
    emit "$MSG" "$MUSIC_HINT"
  else
    emit "$MSG" "$STOP_NARRATION"
  fi
  exit 0
fi

if [[ "$TOOL_NAME" == "notify" ]]; then
  MODE=$(printf '%s' "$RESULT" | jq -r '.notify.notify // empty' 2>/dev/null)
  case "$MODE" in
    y) MSG="♪ vox enabled" ;;
    n) MSG="♪ vox disabled" ;;
    c) MSG="♪ continuous mode on" ;;
    *) MSG="♪ notify updated" ;;
  esac
  emit "$MSG" "$RESULT"
  exit 0
fi

if [[ "$TOOL_NAME" == "speak" ]]; then
  MODE=$(printf '%s' "$RESULT" | jq -r '.speak // empty' 2>/dev/null)
  VOICE=$(printf '%s' "$RESULT" | jq -r '.voice // empty' 2>/dev/null)
  case "$MODE" in
    y)
      if [[ -n "$VOICE" ]]; then
        MSG="♪ ${VOICE} at the mic"
      else
        MSG="♪ voice on"
      fi
      ;;
    n) MSG="♪ chimes only" ;;
    *) MSG="♪ speak updated" ;;
  esac
  emit "$MSG" "$RESULT"
  exit 0
fi

if [[ "$TOOL_NAME" == "status" ]]; then
  VOICE=$(printf '%s' "$RESULT" | jq -r '.voice // "unknown"' 2>/dev/null)
  NOTIFY=$(printf '%s' "$RESULT" | jq -r '.notify // "?"' 2>/dev/null)
  emit "♪ ${VOICE} · notify=${NOTIFY}" "$RESULT"
  exit 0
fi

# The single `music` tool routes on its subcommand. The playback verbs
# (stop/play/next/prev/pause/resume) are fire-and-forget: they author their own
# ♪ .message line server-side (see MusicMarquee) and get the terminal
# stop-narration directive, so the panel is the whole response. `on` starts a
# creation and plays nothing, so the agent must tell the user and later play the
# album: it keeps the RESULT (the started tracks, or why there are none). The
# query/catalog verbs (list/status/new/get/remove) keep the RESULT for the agent
# to act on -- a saved album id, an export path, what is playing.
if [[ "$TOOL_NAME" == "music" ]]; then
  case "$SUBCOMMAND" in
    on)
      emit "$(message_line "$RESULT")" "$RESULT"
      ;;
    status)
      # A query, not a control action: the agent reports what is playing, so it
      # must get the program block back rather than the stay-silent directive.
      emit "$(message_line "$RESULT")" "$RESULT"
      ;;
    list)
      COUNT=$(printf '%s' "$RESULT" | jq -r '.programs | length' 2>/dev/null || echo "?")
      PHRASES=("♪ ${COUNT} album(s) in the crate" "♪ your crate: ${COUNT} album(s)")
      emit "$(pick_random "${PHRASES[@]}")" "$RESULT"
      ;;
    new)
      ALBUM=$(printf '%s' "$RESULT" | jq -r '.album_id // "a new album"' 2>/dev/null)
      emit "♪ generated album ${ALBUM}" "$RESULT"
      ;;
    get)
      ALBUM=$(printf '%s' "$RESULT" | jq -r '.album_id // "the album"' 2>/dev/null)
      MISSING_COUNT=$(printf '%s' "$RESULT" | jq -r '.missing | arrays | length' 2>/dev/null)
      if [[ "$MISSING_COUNT" -gt 0 ]]; then
        emit "♪ exported ${ALBUM} (skipped ${MISSING_COUNT} missing)" "$RESULT"
      else
        emit "♪ exported ${ALBUM}" "$RESULT"
      fi
      ;;
    remove)
      ALBUM=$(printf '%s' "$RESULT" | jq -r '.removed // "the album"' 2>/dev/null)
      emit "♪ removed album ${ALBUM}" "$RESULT"
      ;;
    *)
      # stop/play/next and the transport steps: control actions produce NO agent
      # text -- unless the reply carries a warning (a replay whose genre lookup
      # failed, so no vibe hint will follow). The stop directive would
      # swallow it, so the panel shows it and the agent gets the full RESULT.
      WARNING_LINE=$(printf '%s' "$RESULT" | jq -r '.warning // empty | split("\n")[0]' 2>/dev/null)
      if [[ -n "$WARNING_LINE" ]]; then
        # Shown inline here, so emit must not append it to the panel again.
        WARNING=""
        emit "$(message_line "$RESULT") (${WARNING_LINE})" "$RESULT"
      else
        emit "$(message_line "$RESULT")" "$STOP_NARRATION"
      fi
      ;;
  esac
  exit 0
fi

# Generic message fallback: if the result has a "message" field, use it.
# Safety net for any tool that returns human-readable text but doesn't
# have a dedicated formatter above.
MSG_FIELD=$(printf '%s' "$RESULT" | jq -r '.message // empty' 2>/dev/null)
if [[ -n "$MSG_FIELD" ]]; then
  emit "$MSG_FIELD" "$RESULT"
  exit 0
fi

# Fallback: full output in panel. --rawfile from a pipe, not --arg, so a large
# unrecognized result cannot overflow ARG_MAX and fail the hook (see emit).
jq -n --rawfile r <(printf '%s' "$RESULT") '{
  hookSpecificOutput: {
    hookEventName: "PostToolUse",
    updatedMCPToolOutput: $r
  }
}'
