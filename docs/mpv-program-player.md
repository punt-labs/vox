# The mpv program player

**Scope:** the daemon's program audio tier (music; audiobooks and podcasts
later). The notification tier (`afplay`/`say`/`espeak`) is a separate tier and
is described only where the two meet (§5).

## Summary

The program tier plays every part through **one persistent `mpv` process**
driven over its JSON IPC socket. Playing a part is `loadfile`; a part ending is
an `end-file` event; pause is `set_property pause yes`, which mpv holds
internally with no teardown and no seek, so pause and resume are click-free:
mpv stops feeding the audio output and continues from the same decoder
position.

The player is the *mechanism* under the playback source. What plays is decided
elsewhere: the daemon holds one `PlaybackSource` at a time — `IdlePlayback`
when nothing plays, or a `SelectionPlayback` cursor over the finished tracks of
one or more catalog albums — and the transport modes (`idle`/`playing`/
`paused`) are modelled in `docs/vox-music-player-transport.tex`. The player
neither makes tracks nor reads creation; a creation writes finished tracks into
the catalog, and the selection reads them at each pick.

Three rules hold throughout:

- **Two audio tiers.** Notifications run on `afplay`/`say`/`espeak`
  (`voxd/playback.py`, the providers); programs run on mpv. The OS mixer sums
  them.
- **mpv is a hard dependency.** There is no fallback player. A missing or
  too-old mpv is a client-observable fault in status.
- **The daemon stays up without mpv.** An mpv fault stops music, never
  notifications.

---

## 1. mpv process lifecycle

### Spawned eagerly, at daemon bring-up

`ProgramService.run_player_supervisor` runs `MpvSupervisor.run` as a lifespan
task, so mpv starts with the daemon, not at the first `play`. An `--idle` mpv
with no file loaded costs almost nothing and holds no audio output, and an
eager spawn gives one place to detect "mpv missing" before any music command
runs.

A spawn failure does not crash the daemon. It stands a `PLAYER_UNAVAILABLE`
fault that `ProgramStatus.playback_error` reports, and `PLAYER_FAILED` once the
supervisor gives up.

### Reaping an orphan by socket, never by pid

mpv runs `start_new_session=True` with `--idle=yes`, so a daemon killed before
teardown leaves an idle mpv holding the IPC socket. Before the first spawn,
`OrphanReaper` (`programs/mpv/orphan_reaper.py`) connects to the socket path:
a listening socket can belong only to our mpv, so the reaper sends it `quit` and
unlinks the path; a path that no longer listens is simply unlinked.

There is no kill-by-pid. The socket lives under a run directory that survives
a reboot, and a recorded pid can be recycled onto an unrelated process. An mpv
that ignores `quit` is logged and left. Every socket operation tolerates
`OSError`, and the reap runs inside the supervisor's fault guard, so a probe
error stands a fault instead of hanging bring-up.

### Who owns what

- `MpvSupervisor` (`programs/mpv/mpv_supervisor.py`) owns the process and
  connection across restarts: spawn, connect, crash-detect, restart. It never
  issues `loadfile`.
- `MpvClient` (`programs/mpv/mpv_client.py`) owns one live connection: the
  socket, the reader task, request correlation and serialised sends.
- `MpvLauncher` (`programs/mpv/mpv_launcher.py`) builds the command line and
  spawns the process.
- `MpvOutage` (`programs/mpv/mpv_outage.py`) counts one outage, caps its
  restarts and logs it once.
- `MpvProgramPlayer` (`programs/mpv/mpv_program_player.py`) is the
  loop-facing `Player`: `await_ready`, `play(part, paused=..., speed=...)`, `pause`,
  `resume`, `skip`, `set_speed`, `stop`.
- `ProgramLoop` (`programs/loop.py`) issues every `loadfile`.

`ProgramService` builds the supervisor and the player and hands the player to
the loop.

### Teardown

When voxd starts to stop, `MpvSupervisor.begin_stop` ends all bring-ups (I8).
Cancelling the supervisor task on daemon shutdown runs its teardown: `quit`
over IPC for a graceful exit, then a kill if the process does not exit, then
the socket and reader are closed. `AlbumCreator.shutdown` cancels the running
creations; mpv's teardown belongs to the supervisor task.

### A crash mid-playback: the supervisor restarts, the loop replays

The reader sees socket EOF, or the process exits. Then:

1. **The reader unblocks everyone.** It resolves the loop's in-flight
   ended-future with the synthetic reason `crashed` and fails every other
   pending command future (§2). A crash emits no `end-file`, so without this
   the loop would wait forever.
2. **The supervisor restarts the process.** It stands a `PLAYER_CRASH` fault,
   respawns mpv and reconnects, waiting `_SPAWN_BACKOFF_SECONDS` (2.0) between
   attempts, at most `_MAX_RESTARTS` (3) times in one outage. Past the cap it
   stands `PLAYER_FAILED` and stops restarting.
3. **The loop replays the current part.** `crashed` does not advance the
   cursor. The loop waits for mpv to be ready again and reloads the **current**
   part from offset 0, paused if playback is paused, at the chosen speed. A step, a switch or a stop given
   while mpv is away counts: the loop loads what is current when mpv is back.

Offset 0, not the pre-crash position: recovering the position would mean
polling `time-pos` continuously, and a crash is rare.

### Startup flags

```bash
mpv --idle=yes \
    --no-video --vo=null \
    --input-ipc-server=<run_dir>/mpv.sock \
    --no-config \
    --volume=60 \
    --gapless-audio=yes \
    --terminal=no --msg-level=all=warn
```

- `--idle=yes` — stay alive with no file loaded.
- `--no-video --vo=null` — audio only.
- `--input-ipc-server=<path>` — the JSON IPC socket under the run directory.
- `--no-config` — ignore `~/.config/mpv`, so no user keybindings, scripts or
  profiles change behaviour.
- `--volume=60` — `MUSIC_VOLUME`, so speech and chimes at 80 sit over the
  music (§5).
- `--gapless-audio=yes` — mpv's default, stated for intent.
- `--terminal=no --msg-level=all=warn` — quiet and non-interactive.

**Pinned version.** `MPV_MIN_VERSION` (0.35.0) is the lowest mpv whose IPC
command names, `end-file` reasons and per-file `pause` option this player relies
on. `vox doctor` checks it; a too-old mpv is a `PLAYER_UNAVAILABLE` fault.

---

## 2. The IPC protocol layer

### Transport and framing

A unix domain socket at `--input-ipc-server`, opened with
`asyncio.open_unix_connection`. Commands, responses and events are
newline-delimited JSON.

### Commands

| Command | JSON | Purpose |
|---------|------|---------|
| loadfile | `{"command": ["loadfile", <path>, "replace"], "request_id": N}` | Play a part, issued only by the loop. A per-file `{"pause": "yes"}` option loads it paused, for a step while paused and for a post-crash reload while paused. The response confirms the file was *queued*, not that it decodes: a bad file surfaces later as `end-file` reason `error`. |
| pause | `{"command": ["set_property", "pause", true], "request_id": N}` | Click-free suspend. |
| resume | `{"command": ["set_property", "pause", false], "request_id": N}` | Click-free continue. |
| skip | `{"command": ["seek", <seconds>, "absolute+exact"], "request_id": N}` | Go to the place ten seconds back or forward, which voxd works out from the position it shows. When mpv does not know the length, `["seek", 10, "relative+exact"]` or `-10` moves from where mpv is. |
| speed | `{"command": ["set_property", "speed", 1.25], "request_id": N}` | Play faster at the same pitch. Sent on a change, and before every `loadfile`. |
| stop | `{"command": ["stop"], "request_id": N}` | Unload the file and return mpv to idle. Emits `end-file` reason `stop`. |
| quit | `{"command": ["quit"], "request_id": N}` | Graceful shutdown. |
| read a property | `{"command": ["get_property", <name>], "request_id": N}` | `time-pos`, `duration`, `speed`, `core-idle` and `playlist-playing-pos`, for the position within the part. |
| watch a property | `{"command": ["observe_property", 1, "core-idle"], "request_id": N}` | An event each time mpv begins or stops sounding. |

mpv owns the position within a part. `PositionReader` asks for it every 10
seconds, and at once on a load, a pause, a resume, a change of speed, a step or an
empty buffer, and once more a second later, as sound that has just begun may stall. In
between, `PlaybackPosition.at` carries the last answer forward at the speed that plays.
A skip shows its new place at once, and the question waits a second, because until mpv
has moved it answers for where it was. An answer counts only for the load, pause,
resume, skip or change of speed it was asked after. While mpv holds no file, as
between a part that failed part way and the next load, there is no position. The rules are `P1`-`P6` of
`docs/vox-music-player-transport.tex`. The position is only shown: after a crash the
part starts again from its beginning.

### Request/response correlation

A monotonic `request_id` and a map of pending futures. A command registers a
future, writes its frame and awaits the future **with a timeout**, so a wedged
mpv surfaces as a fault instead of a hang. The reader resolves the future when
the response with that `request_id` arrives.

On socket EOF the reader fails *every* pending future, not only the loop's
ended-future, so a `pause` sent just before a crash fails at once instead of
waiting out its timeout. With the `crashed` reason (§1), this guarantees no
await is left hanging by a crash.

`MpvClient` serialises its writes, because the loop (`loadfile`), the
suspension (`pause`/`resume`), the transport (`skip`/`set_speed`) and shutdown
(`quit`) all send. The daemon runs
on one asyncio event loop in one thread; the lock keeps a framed command whole
across `await` points, it is not a thread mutex.

### Events

The reader classifies each line: a `request_id` resolves a pending future; an
`"event"` key goes to the event handler; anything else is logged and skipped,
so a malformed line never kills the reader.

`end-file` is the event that matters, discriminated by `reason`
(`EndFileReason`, `types_programs/end_file_reason.py`):

| `reason` | Meaning | Loop action |
|----------|---------|-------------|
| `eof` | the part ended | move on (post `Rotate`), unless playback is paused |
| `stop` / `redirect` / `quit` | deliberate teardown or replacement | do not advance |
| `error` | bad or corrupt file | record a `TRACK_ERROR` fault, advance past it; a paused album stays on it |
| `crashed` (synthetic) | the process died | do not advance; wait for ready, replay the current part |

`crashed` is not an mpv event; the reader injects it into the ended-future on
socket EOF, so the one future the loop awaits carries every way a part can
end. `TrackEnd` (`programs/track_end.py`) reads the reason for the loop.

### Connect and reconnect

After spawn the socket may not exist yet; the connect routine retries briefly
until it accepts or a timeout elapses (a `PLAYER_UNAVAILABLE` fault). A restart
reuses the same routine.

---

## 3. How the loop drives the player

### `loadfile`, then await `end-file`

`ProgramLoop._play(target)` waits for mpv to be ready, loads `target` (paused
if playback is paused), then races the load's ended-future against the
channel's `interrupt` event (`InterruptRace`). `_finish` reads the result:

- `crashed` — return; the next step replays the current part once mpv is up.
- paused — return; an `eof` mpv buffered in the instant before a pause must not
  advance the cursor.
- interrupted — return; the next step plays whatever the new source holds.
- `error` — record the fault, then advance. While playback is paused, wait for
  the pause to end first; a step, a switch or a stop leaves the part at once.
- `eof` — advance: post `Rotate` to the `ControlChannel` and wait for the
  writer to apply it.

The ready wait is a real wait. The loop parks on the supervisor's `ready` event
at startup and after a crash, instead of sending into a not-ready client and
retrying.

When nothing is playable — the idle source, or a selection whose tracks are
gone — the loop sends `stop` and blocks on `channel.changed` until a `play`
switches to a source with a part.

### Per-operation mapping

| Operation | Signal | Player effect |
|-----------|--------|---------------|
| **play** (`SwitchSelection`) | the channel retargets to a new `SelectionPlayback` and interrupts the loop | `loadfile` the selection's first track; the suspension is reset, so the new album does not inherit a pause |
| **advance at track end** (`Rotate`) | posted by the loop after `eof`, naming the start of the part that ended; refused when a step, a switch or a restart has replaced that start, or playback is paused | `loadfile` the part that follows. When none does, `Rotate` applies the `TurnOff` it carries, and mpv gets `stop`. An emptied selection stops the cursor instead, and the loop idles |
| **next / prev** (`StepForward` / `StepBack`) | the cursor moves; next goes where the end of the part would and is refused when no part follows, and prev with no part before starts the current one again | `loadfile` the part the cursor is on, paused when playback is paused |
| **pause / resume** | direct calls on `PlaybackSuspension` | `set_property pause`; the cursor does not move |
| **skip** | a direct call on `Player.skip` | `seek`; it stops at the start of the part and one second before its end, so a skip never ends a part. In that last second a skip forward does nothing. It is refused, with the reason, while mpv restarts and until it has opened the part, because mpv would ignore it: a skip is not made up for later, as a pause is. It is refused too on a part that cannot be played |
| **speed** | `Transport.change`, a direct call on `Player.set_speed` | `set_property speed`, and again before every `loadfile` |
| **shuffle / repeat** | `Transport.change`, which changes `PlaybackChoices` | none; `PlayOrder` reads them at the next move |
| **stop** (`TurnOff`) | the channel retargets to `IdlePlayback` | `stop`; mpv returns to idle |

### Which part follows

`PlayOrder` (`programs/play_order.py`) decides it, from the finished parts and the
settings as they are at that moment. In order, it is the next part. With shuffle on, it
is a random one that has not been heard, so every part plays once. When there is none,
playback stops; with repeat on it starts over instead, and shuffle does not begin with
the part just heard. A part finished while the last one plays is found here.

`PlaybackChoices` (`programs/playback_choices.py`) holds shuffle, repeat and speed for
each kind of program. `SettingsFile` saves them in `playback-settings.json`, next to
voxd's other settings. A change takes effect before it is saved. When saving fails, the
reply says that a restart may undo the change. A file that cannot be read at the start
leaves the defaults in force. voxd tries again to read and to save after 1 second, then
after twice as long each time, up to 60 seconds, until both work, and once more when it
stops. A change is itself a try.

Nothing is written over a file that has not been read. Until a read works, voxd keeps
only the settings the user named. It then applies them to what it read, so all the
others are kept, and one the user set back to its default stays there. A damaged file
counts as empty.

Settings that arrive late are in force at once: the program that plays goes on at its
saved speed. The change signal is fired when the read works, and when the save does, once
if both do in the same try, so a window shows the settings and removes the warning.

`ProgramStatus.settings_warning` says what is still to be done, whatever plays:
"Settings not saved; a restart may undo the change." or, with nothing to save, "Saved
settings could not be read; trying again." It is absent once both work. `vox music
status` and the `music` tool show it on a line under the settings, and in their JSON.

### Pause and resume are direct calls

`ProgramService.pause()`/`resume()` call `PlaybackSuspension` directly; they
are not posted to the `ControlChannel`. They change no source state — only
mpv's pause and the one `is_paused` flag — so there is nothing for the single
writer to serialise. A pause can land after the loop posts a `Rotate` and before
the writer applies it; the `Rotate` is then dropped. A part that ended is loaded
again, paused, and a part that cannot play is held with its fault shown.

`PlaybackSuspension` holds the paused flag (the one place status reads it), a
separate hold for a voice call, and `pause`/`resume`/`reset` that call the
player. The loop reads `is_paused` at the advance decision, at `loadfile` time,
and before it moves past a part that cannot play, where it waits for playback to
be released.

### Change notification

The `ControlChannel` single writer serialises source mutations, and the loop's
`eof` reaches the source only through the `Rotate` it posts. mpv events flow to
the loop (the ended-future) or the supervisor (a crash), never to the lux
display; the scene re-push rides `ChangeSignal.emit()` after each applied
command.

---

## 4. Failure surfacing

Every failure is client-observable through `ProgramStatus.playback_error`.
Absolute paths and exception text go to `vox.log`; the wire reason is
`SafeText`-sanitised.

| Situation | Detection | Surfaced as |
|-----------|-----------|-------------|
| mpv missing or too old | spawn, version check or connect fails | `PLAYER_UNAVAILABLE` while it is tried again, then `PLAYER_FAILED`; the daemon and notifications stay up |
| mpv crash mid-playback | socket EOF or process exit | `PLAYER_CRASH` while restarting; `PLAYER_FAILED` past the cap; the loop replays the current part |
| IPC write failure | a send raises `BrokenPipeError` | treated as a crash |
| wedged mpv | a command future times out | `PLAYER_UNAVAILABLE` for the load, then a bounded backoff, never a hang |
| bad part file | `end-file` reason `error` | `TRACK_ERROR` for that part, with mpv's own error in the log; the loop advances past it, once playback is not paused |
| refused part file | the player finds it absent, a symlink, outside its album or not readable, before `loadfile` | `TRACK_ERROR` with that reason; the loop advances past it, once playback is not paused |
| the selection's tracks are gone | `SelectionPlayback.rotate` finds an empty pool | `NOTHING_TO_PLAY`; the status line reads "stopped: no finished tracks are left to play" |

After a failed load the loop waits 2 seconds before the next one. A step, a
switch or a stop ends that wait. Status shows a `TRACK_ERROR` only while the
cursor is on the track it is about. When that track was the last one, playback ends
and the idle status keeps the fault until the next play or stop: "Nothing playing.
The last track could not be played: the track's file could not be played".

A supervisor fault outranks a per-part fault in status, and both outrank
`NOTHING_TO_PLAY`.

---

## 5. The two-tier boundary

| Tier | Backend | Code | Volume |
|------|---------|------|--------|
| **Programs** (music; later audiobooks and podcasts) | one persistent **mpv** over JSON IPC | `programs/` — the loop and `programs/mpv/` | 60 (`--volume=60`) |
| **Notifications** (speech and chimes) | **afplay** (macOS) / **ffplay** (Linux), `say`/`espeak` | `voxd/playback.py`, `providers/say.py`, `providers/espeak.py` | 80 |

A chime over music is two processes writing to the system output: mpv at
volume 60 and afplay at `-v 0.8`. The scales differ — mpv's volume curve is not
linear — so the music sits further below the chime than 60 against 80
suggests. The OS mixer (CoreAudio, PulseAudio or PipeWire) sums them; the tiers
share no handle and need no coordination. The music level is constant.
mpv's `set_property volume` would allow lowering music while speech plays; the
player does not do that.

---

## 6. The formal model

The process and connection lifecycle is a state machine with invariants that
must hold across transitions, modelled in `docs/mpv-program-player.tex`
(`fuzz -t` clean). Its states:

```text
MpvState ::= down | starting | ready | crashed | restarting | failed
```

- `down` — no process (before spawn, after shutdown).
- `starting` — process spawned, socket not yet connected.
- `ready` — process alive, socket connected, commands accepted.
- `crashed` — process or socket died; every pending future is resolved.
- `restarting` — respawning within the cap.
- `failed` — the cap is spent; a standing fault.

The invariants it proves, which the tests assert by name:

- **I1** — a `loadfile`, `pause` or `stop` is sent only in `ready`, and the
  loop reaches `loadfile` by waiting for `ready`.
- **I2** — at most one mpv process.
- **I3** — a standing fault exactly in `crashed`, `restarting` and `failed`.
- **I4** — restarts are bounded; reaching the cap means `failed` and no
  further spawn.
- **I5** — one reader, alive exactly in `ready`.
- **I6** — a crash leaves the cursor untouched, and the reload of the current
  part honours the paused flag.
- **I7** — a crash resolves every pending command future and the loop's
  ended-future; no await is left hanging.
- **I8** — once the daemon starts to stop, no mpv is started, becomes ready or
  is reported lost.
  voxd finishes its open requests first, which can take many seconds, and the
  service manager has ended mpv by then.
- **single-loadfile-ownership** — only the loop issues `loadfile`.

## 7. Testing

Unit tests never spawn mpv. The seam is the `Player`/`MpvClient` boundary: a
fake client records commands and lets a test inject `end-file` events and
crashes (`tests/programs/_mpv_fakes.py`). Event dispatch, the malformed-line
path, the timeout path and the crash/restart path run against the fake, and
the crash tests assert I6, I7, I8 and single-loadfile-ownership.
