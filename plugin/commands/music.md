---
description: "Control background music generation"
argument-hint: "on [--title ...] [style ...] | stop | next | prev | pause | resume | play [<name>] | list | status"
allowed-tools: ["mcp__plugin_vox_mic__music", "mcp__plugin_vox_mic__status", "Skill", "Read", "Glob", "AskUserQuestion"]
---

# /music command

Control vibe-driven background music generation. `/music on` plays the first
track as soon as it is ready and then, with no further commands, generates the
rest of the `(vibe, style)` pool (up to 12 distinct tracks) in the background
and **auto-advances** to a different track as each one ends. Once the pool has
12, generation stops and playback **rotates** the pool (shuffled, never the
just-played track) at zero credits.

While music is playing, a vibe or style change re-pools the music: the current
song finishes, then playback switches to that mood's pool — rotating it in for
free if those tracks already exist, or generating them if the pool is new. When
music is **off**, a vibe change updates the session mood only; it does not start
or generate music. There is no confirmation and no credit prompt — the re-pool
is the intended effect of the mood change. (The `/vibe` skill drives this: a
vibe change while music plays returns a `music_hint`, and the agent authors the
new pool and calls this tool.)

**You author the prompts, with the `music-create` skill.** vox is a pipe to
ElevenLabs; it never decides what a genre sounds like. When you turn music on
(and on any style/vibe change) you pass the `music` tool a `base_prompt` plus
exactly 12 `variations` (one per pool slot), plus a `title` only when the user
named one; voxd generates track
`i` from `base_prompt` + `variations[i]`. The `music-create` skill
(`vox:music-create`) writes those strings: it holds the authoring rules and one
template per genre, and asks the user only for what the request and the session
mood leave open. Always write the prompts. Without the skill, two rules still
hold:

- Vary *within* the genre (form, tempo, mode, lead instrument, mood) — never
  drift to genre-alien instruments.
- **Never name an artist, band, composer, or copyrighted work.** ElevenLabs
  rejects those (`bad_prompt`) — describe the music itself instead.

## Usage

- `/music on` -- start music with current vibe
- `/music on style techno` -- start music with a style modifier
- `/music on --title "Focus Beats"` -- start music and name the album "Focus Beats"
- `/music stop` -- stop music
- `/music next` -- optional manual skip (playback auto-advances on its own): jump to the next track now — rotate the pool if it holds 12+ (zero credits), else generate a fresh one
- `/music prev` -- step back to the previous part of the now-playing album
- `/music pause` -- suspend the current album in place
- `/music resume` -- resume the suspended album in place
- `/music play <name>` -- replay a saved album by name
- `/music play` -- with no argument, replay the last-played album (errors and lists the catalog if nothing has played yet)
- `/music list` -- show saved albums with metadata
- `/music status` -- show current music state (same as `/music` with no argument)
- `/music` -- show current music state

## Album naming

Use `--title` on `on`/`new` to give the album a short, human name coherent with
the music (e.g. "Focus Beats"). The title becomes the album's `name` and rides
the ID3 `TALB`/`TIT2` frames. Absent a `--title`, voxd falls back to a
`{vibe}-{style}-{date}` slug (e.g. "happy-techno-20260412-1118"). To replay a
saved album by that name later, use `play <name>` -- it plays the existing album
without generation (zero credits).

## Style modifier

The style parameter persists in voxd. `/music on style techno` sets the
style; subsequent `/music on` (without style) reuses it. `/music on
style jazz` changes it.

## Implementation

> **Control actions produce NO agent text.** `on`, `stop`, `next`, `prev`,
> `pause`, `resume`, and `play` are fire-and-forget: the `suppress-output.sh`
> hook and the audio panel are the whole response. After calling their tool,
> stop -- write no summary, no confirmation, no narration. Only the query
> actions (`list` and the no-arg/`status` state) return data for you to report.
> The hook enforces this; this line is the reminder behind it.

Parse `$ARGUMENTS`:

Every music action is ONE call to the `music` MCP tool, whose first argument is
`subcommand`
(`on`/`stop`/`play`/`next`/`prev`/`pause`/`resume`/`list`/`status`/`new`/`get`/`remove`)
-- uniform with `vox music <subcommand>` on the CLI.

### `on` (with optional `--title ...` and `style ...`)

Run the `music-create` skill. It reads the style words after `on style`, the
`--title` value and the session vibe, asks for anything missing in one round,
and makes the single `music` call with `subcommand="on"`, `style`,
`base_prompt` and the 12 `variations`, adding `title` only when the user named
one. Run it again whenever the style or vibe
changes.

### `stop`

Call `music` with `subcommand="stop"`.

### `next`

Call `music` with `subcommand="next"`. Triggers regeneration while the current
track keeps playing (gapless).

### `prev`

Call `music` with `subcommand="prev"`. Steps back to the previous part of the
now-playing album.

### `pause`

Call `music` with `subcommand="pause"`. Suspends the current album in place.

### `resume`

Call `music` with `subcommand="resume"`. Resumes the suspended album in place.

### `play [<name>]`

Call `music` with `subcommand="play"` and the album name. With no argument,
`play` replays the last-played album; if nothing has played yet it returns an
error naming the saved albums, so pick one by id, name, or style/vibe.

### `list`

Call `music` with `subcommand="list"` and display the album library.

### `status` (or no argument)

Call `music` with `subcommand="status"` and report current music state. It
returns the daemon's authoritative `program` block, the coarse `music_mode`
label, and a human `message` summary — the same music state the `status` tool
reports inside its wider session payload. The `message` is a headline line
(name, format, transport position), and it grows extra lines when there is
something wrong: an indented `error:` line when generation failed, plus one
line per permanently failed part while the Program plays on. The panel shows
only the first line, but the whole `message` reaches you in the tool result —
report the failure lines when they are there. A daemon fault returns an
`{"error": ...}` envelope instead, with no `message` or `program` block.

## Requirements

Music generation requires an ElevenLabs paid plan. Each track costs
approximately 2,000 credits (~3 minutes of audio). A typical session
generates 1-3 tracks (one per vibe change).
