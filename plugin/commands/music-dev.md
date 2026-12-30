---
description: "Make and play background music"
argument-hint: "on [--title ...] [style ...] | stop | next | prev | back | forward | pause | resume | shuffle [on|off] | repeat [on|off] | speed [1.25] | play [<name>] | list | status"
allowed-tools: ["mcp__plugin_vox-dev_mic__music", "mcp__plugin_vox-dev_mic__status", "Skill", "Read", "Glob", "AskUserQuestion"]
---

# /music command

Make albums of background music and play them. Making and playing are two
separate steps:

- **`on` makes an album.** It starts a creation of up to 12 tracks for the
  `(vibe, style)` album and returns at once. It plays nothing. Tracks are made
  three at a time by default (the `parts_at_once` setting, 3 to 5); each finished track is in the album the moment it is made.
  A track the provider refuses (a rejected prompt) is recorded as failed and is
  never made again. A track that fails three transient attempts (an outage) is
  left unmade, and a later `on` for the album makes it.
- **`play` plays an album.** Once `list` shows the album with a finished
  track, call `play <album_id>`. Tracks play in the album's order, and playback
  stops after the last one unless repeat is on; then the first plays again. With
  shuffle on the order is random. `part` starts at that track, counted from 1
  among the finished ones. Playback reads the album whenever a track ends, so a
  track finished after `play` started takes its place in the order without another
  command. Playback never starts, waits for, or stops a creation, and a
  creation never starts or stops playback.

A second `on` for an album resumes it and makes only the tracks it has not
recorded. When there is nothing left to make, `on` answers "no tracks to
make" and says why: every track is finished or failed, or another creation is
already making the rest.

While music is playing, a vibe change returns a `music_hint` from the `vibe`
tool. Follow it: author the new mood's prompts and call `on` to make a new
album; the album playing now keeps playing. When `list` shows a finished
track in the new album, `play <album_id>` switches to it. When music is off,
a vibe change only sets the speaking mood.

**You author the prompts, with the `music-create-dev` skill.** vox is a pipe to
ElevenLabs; it never decides what a genre sounds like. On `on` you pass the
`music` tool a `base_prompt` plus exactly 12 `variations` (one per track),
plus a `title` only when the user named one; voxd makes track `i` from
`base_prompt` + `variations[i]`. The `music-create-dev` skill writes those
strings: it holds the authoring rules and one template per genre, and asks
the user only for what the request and the session mood leave open. Always
write the prompts. Without the skill, two rules still hold:

- Vary *within* the genre (form, tempo, mode, lead instrument, mood) — never
  drift to genre-alien instruments.
- **Never name an artist, band, composer, or copyrighted work.** ElevenLabs
  rejects those (`bad_prompt`) — describe the music itself instead.

## Usage

- `/music on` -- make an album in the session's mood
- `/music on style techno` -- make an album in a style
- `/music on --title "Focus Beats"` -- make an album named "Focus Beats"
- `/music play <album_id>` -- play an album once it has a finished track
- `/music play <name>` -- play a saved album by name
- `/music play <name> from track 3` -- start at the album's third finished track (`part=3`)
- `/music play` -- with no argument, play the last-played album (errors and lists the catalog if nothing has played yet)
- `/music stop` -- stop playback; a creation in progress carries on
- `/music next` -- step to the next finished track now; refused with "No next track." after the last one (playback also advances on its own)
- `/music prev` -- go to the previous track (with shuffle on, the one heard before), or start this one again if there is none
- `/music back` -- go back 10 seconds in the track
- `/music forward` -- go forward 10 seconds in the track
- `/music pause` -- suspend the playing album in place
- `/music resume` -- resume the suspended album in place
- `/music shuffle on` -- play tracks in random order (`off` for the album's order; no value shows the setting)
- `/music repeat on` -- start the album again after its last track (`off` to stop there; no value shows the setting)
- `/music speed 1.25` -- play faster at the same pitch, 1.0 to 1.5 in steps of 0.05 (no value shows the speed)
- `/music list` -- show saved albums: finished and total tracks, and failed tracks with the last failure reason
- `/music status` -- show what is playing (same as `/music` with no argument)
- `/music` -- show what is playing

## Album naming

Use `--title` on `on`/`new` to give the album a short, human name coherent with
the music (e.g. "Focus Beats"). The title becomes the album's `name` and rides
the ID3 `TALB`/`TIT2` frames. Absent a `--title`, voxd names the album with a
`{vibe}-{style}-{date}` slug (e.g. "happy-techno-20260412-1118"), where the
vibe is the `vibe` passed with `on` -- the album's own mood, never the
session's stored vibe, which the `music` tool does not read. With no `vibe`
the slug is `{style}-{date}`, and the `on` reply carries a `note` saying so.
`play <name>` plays that album later from disk,
with no generation and no credits.

## Implementation

Every music action is ONE call to the `music` MCP tool, whose first argument is
`subcommand`
(`on`/`stop`/`play`/`next`/`prev`/`back`/`forward`/`pause`/`resume`/`shuffle`/`repeat`/`speed`/`list`/`status`/`new`/`get`/`remove`)
-- uniform with `vox music <subcommand>` on the CLI.

`stop`, `next`, `prev`, `back`, `forward`, `pause`, `resume` and `play` are control actions: the
`suppress-output.sh` hook and the audio panel are the whole response, so write
no text after them unless the tool returns an `{"error": ...}` reply, which
you report. `on` is not one of them, because it plays nothing: tell the user
the album is being made and that it will play once a track is finished, then
play it.

Parse `$ARGUMENTS`:

### `on` (with optional `--title ...` and `style ...`)

1. Run the `music-create-dev` skill. It reads the style words after `on style`,
   the `--title` value and the session vibe, asks for anything missing in one
   round, and makes the single `music` call with `subcommand="on"`, `style`,
   `vibe` (the one or two words of mood this album is written for),
   `base_prompt` and the 12 `variations`, adding `title` only when the user
   named one.
2. Read the reply. `started` lists the tracks being made. When it is empty,
   the reply is refused with "no tracks to make" and the reason: report it.
3. Tell the user the album is being made and plays once a track is finished.
   The reply names it: `album` (the handle, auto-suffixed when the title was
   taken) and `album_id`. Play that one, not another album of the same style.
4. Call `music` with `subcommand="list"` until that `album_id` shows at least
   one finished track (each track takes a minute or more), then call
   `play <album_id>`. Each row carries `making` and the count of tracks `not
   made`; stop checking when `making` is false. When tracks are not made (an
   outage, a rejected key or an empty plan), report the reason. To retry, run
   `on` again with the exact same prompts, and pass as `title` the `album`
   handle the first reply returned (it can differ from the requested title when
   that was taken, and only that handle resumes the album; a changed variation
   mints a new album and pays again). When `list` shows every track failed or not recorded and none finished, report
   what it shows.

### `stop`

Call `music` with `subcommand="stop"`. Playback stops; a creation carries on.

### `next`

Call `music` with `subcommand="next"`. Steps to the next finished track: a
random one when shuffle is on. After the last track it is refused with "No next
track." unless repeat is on. It makes nothing.

### `prev`

Call `music` with `subcommand="prev"`. Goes to the previous track of the
album, or with shuffle on to the track heard before. If there is none, it starts
this one again.

### `back` and `forward`

Call `music` with `subcommand="back"` or `subcommand="forward"`. Moves 10
seconds within the track, stopping at its start or end. A paused track stays
paused. When nothing could move, the reply says why: "The audio player is not
ready; nothing moved." or "This track cannot be played; nothing moved."

### `pause`

Call `music` with `subcommand="pause"`. Suspends the playing album in place.

### `resume`

Call `music` with `subcommand="resume"`. Resumes the suspended album in place.

### `shuffle [on|off]`, `repeat [on|off]`, `speed [1.25]`

Call `music` with `subcommand="shuffle"` or `subcommand="repeat"` and `enabled`
true or false, or with `subcommand="speed"` and `speed`, a number from 1.0 to
1.5 in steps of 0.05. Leave the value out to read the setting. Say what the
setting now is in one short line.

The three work with nothing playing and never interrupt what plays. They last
until the user changes them, through other albums and a restart of voxd. A
`warning` in the reply means the change took effect but was not saved: tell the
user. Never change one the user did not ask to change.

### `play [<name>]`

Call `music` with `subcommand="play"` and the album id or name. With no
argument, `play` replays the last-played album; if nothing has played yet it
returns an error naming the saved albums, so pick one by id, name, or
style/vibe. An album with no finished track is refused, saying whether its
tracks are being made; a style or vibe that matches albums with no finished
track is refused, saying so.

### `list`

Call `music` with `subcommand="list"` and display the albums. Each line shows
finished and total tracks, whether the album is being made, the tracks not
made yet (`music on` with the same prompts retries them), and, when some failed, the failed tracks
and the reason of the last failure. Failed tracks are not made again. A track whose
outcome could not be written to the album (a full disk, for one) is listed
under its album with the error; it is not made again either. Report those
lines to the user.

### `status` (or no argument)

Call `music` with `subcommand="status"` and report what is playing. It returns
the daemon's `program` block, the coarse `music_mode` label, and a
`message`: the album, the format and the position, then one line with shuffle,
repeat and speed, then one line per album being made or holding failed, unmade or
unrecorded tracks (the same notes `list` details). When playback stopped because the playing
album's tracks are gone, the line says so. A daemon fault returns an
`{"error": ...}` envelope instead.

## Requirements

Music generation requires an ElevenLabs paid plan. Each track costs
approximately 2,000 credits (~3 minutes of audio), and an album is up to 12
tracks.
