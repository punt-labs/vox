# Design: spoken programs (audiobooks and podcasts)

**Status:** Draft (design only)
**Scope:** the audiobook and podcast kinds of program, and the creation,
playback and catalog code they share with each other and with music. The
design describes the end state. It contains no plan and no order of work.
**Governing decisions:** DES-076 (binding), DES-041, DES-047, DES-051, and
DES-079, which holds Jim's rulings of 2026-11-29.
**Product direction:** `prfaq-audio-programs.tex`.
**Command map:** section 10 follows the punt-kit CLI standard. CLI-4 requires
Jim's approval of the map before any change to the code.

## 1. Summary

Three kinds of program, music, book and podcast, share one catalog on disk
and two independent models.

**The creation model** makes parts. A **creation** is what one `create`
command starts: the making of the parts in its script, for a new program or
as more parts of an existing one. It finishes. Creations run in parallel, as
many as are started, with no queue and no order between them. Inside one
creation up to `parts_at_once` parts are made at a time. Each part gets three
attempts. A finished part is written to the catalog at once; a failed part
never appears in it.

**The playback model** plays what is in the catalog. One program plays at a
time, and only when asked. There is one playback path for every kind: parts
play in order from the program's saved place, and playback stops after the
last finished part, keeping the place. Shuffle, repeat and speed are the
listener's controls for any kind. `voxd` saves them for each kind separately, so
they last until the listener changes them. Playback reads the program's
finished parts from the catalog each time it picks the next part, so a part
finished while an earlier one played is there to be picked. It never knows
that more parts are coming, never waits for one, and never reacts to
creation. Creation never checks or changes playback. Any creation, of any
kind, runs while anything plays.

A **program** is a music album, an audiobook or a podcast series. Its
**parts** are tracks, chapters or episodes.

| | music | book | podcast |
|---|-------|------|---------|
| Part | track | chapter | episode |
| Voices in a part | none | one narrator by default, or a cast | two or more hosts |
| Made from | a music request with its prompt | a text-to-speech or text-to-dialogue request | a text-to-dialogue request |

The script of a part comes with the request, as the body of the ElevenLabs
request that makes it. vox has no script format of its own. The person, the
agent or both may write it; vox does not know or care which. The calling
agent writes a script by following the skill for the kind, a `SKILL.md` in
`plugin/skills/`; the prompt text it draws on lives in Markdown template
files next to the skills, one per style, never in code. The agent is the only writer of
scripts: vox runs no language model.

Each finished part keeps, in its catalog entry, the request that made it.
The listener can `flag` the part playing as defective: playback skips to
the next part, the flagged part leaves the catalog's finished parts at once, and a
remake of the part starts from the request kept in its metadata. When the
remake is finished the new file replaces the old one and the part is back. The engine
follows from the request: a music request goes to the music API, a part with
one voice to text-to-speech, a part with two or more to text-to-dialogue.

There are no cost estimates, no confirmation step and no credit guards.

## 2. Terms

These are the names the code uses: Program, Part and Catalog. "Program"
here means a catalog entry; the class `Program` that holds the music state
machine today is removed (section 11).

| Term | Meaning |
|------|---------|
| Catalog | Every saved program and its finished parts, under the catalog root, `~/Music/vox/`. `Catalog` (`voxd/programs/catalog.py`) reads it. |
| Program | One directory in the catalog with a `manifest.json`: a music album, an audiobook or a podcast series. The existing catalog class for one program is `Album`. |
| Kind | `music`, `book` or `podcast`. The code's `Format` names them `PLAYLIST`, `AUDIOBOOK` and `PODCAST`. |
| Part | One playable unit with one audio file: a track, a chapter or an episode. It exists in the catalog only once its audio file is finished. The class is `Part` (`voxd/programs/part.py`). |
| Part request | What a part is made from, stored as given: the ElevenLabs request body, with the part's title. |
| Segment | One request sent to a speech engine. A part within the engine's limit is one segment; a longer part is several, joined into one file. |
| Creation | What one `create` command starts: the making of the parts in its script. It is `running`, then `ended`; a remake is `pending` before it is `running` (section 8.6). Each of its parts is `queued`, `making`, `finished` or `failed`. |
| Creation record | A program's saved creations: which parts each finished, which failed and why, and what each cost. |
| Place | The saved position in a program: the part, the offset inside it, and which parts were started and finished. Every kind has one. |
| Flag | The listener's mark that the part playing is defective. It takes the part out of the finished parts and starts its remake. |
| Remake | A creation of one part from the request kept in the part's metadata, under the same attempt rule. |
| Skill | A `SKILL.md` in `plugin/skills/<kind>/` that the calling agent follows to write a script of that kind. |
| Template | A Markdown file of prompt text next to a skill, one per style, chosen by name. |
| Shuffle | A playback control: the next part is picked at random from the finished parts. Each plays once, and none twice in a row when there are two or more. Off by default. |
| Repeat | A playback control: after the last part, the whole program starts again instead of stopping. Off by default. |
| Speed | A playback control: 1.00 to 1.50 times the recorded speed, at the same pitch. 1.00 by default. |
| Held | Playback silenced while the agent speaks or a voice call runs, and for the pause after. |
| Heartbeat | The periodic report of the playing part and the offset inside it. |

## 3. Shared and Kind-Specific

Each row names one component and says who uses it. "Reused" means the class
exists and is used as it is. "Changed" means the class exists and this design
modifies it. "New" means this design adds it. A kind-specific row carries the
reason the other kinds cannot use it. What this design removes is in section
11.

### 3.1 Shared by music, book and podcast

| Component | State | Class or module |
|-----------|-------|-----------------|
| A creation and its state | New | `Creation`, `CreationState`, `PartState` (`voxd/programs/creation/creation.py`) |
| The record of a program's creations | New | `CreationRecord`, `CreationFile` (`voxd/programs/creation/creation_record.py`) |
| The running creations, each its own task | New | `Creations` (`voxd/programs/creation/creations.py`) |
| Running one creation: parts at once up to the setting, attempts, record | New | `CreationRunner`, and the `PartTask` and `PartSource` protocols (`voxd/programs/creation/creation_runner.py`, `ports.py`) |
| The part request, in the ElevenLabs form | New | `MusicRequest`, `SpeechRequest`, `DialogueRequest`, `DialogueInput`, `PartRequest` (`types_programs/part_request.py`) |
| The files of one program, and the read-only view playback holds | New | `ProgramLedger` (it records, withdraws and reads parts), `FinishedParts` (`voxd/programs/program_ledger.py`) |
| The stored request of each part | New | `PartRequestFile` (`voxd/programs/part_request_file.py`) |
| One provider request in flight, shielded, its file deleted if abandoned | New | `InflightGeneration` (`voxd/programs/creation/inflight_generation.py`), built from the code of `Filler._protected_produce` and `_abandon_inflight` |
| The generation error classes | Reused, one New | `ProducerBadInputError`, `ProducerTransientError`; new `ProducerTimeoutError`, a subclass of `ProducerTransientError` (`generation_fault.py`) |
| Sorting an engine failure into permanent or transient | Changed | `GenerationFault` (`voxd/programs/creation/generation_fault.py`), built from `MusicProducer._classify` |
| The daemon settings | New | `DaemonSettings` (`voxd/daemon_settings.py`): `parts_at_once` and `resume_delay_s` |
| Playback of a program: in order, shuffle, repeat, speed, saved place | New | `ProgramPlayback`, `PlaybackState`, `NextPick` (`voxd/programs/playback/`) |
| The random pick with no immediate repeat | New | `RotatePolicy` (`rotate_policy.py`), used by `NextPick` when shuffle is on; it returns a `ShufflePick` |
| Starting playback, and switching programs | New | `SwitchPlayback`, `ActivePlayback`, `PlaybackStarter` (`voxd/programs/playback/`) |
| The source when nothing plays | New | `IdlePlayback` (`voxd/programs/idle_playback.py`) |
| The saved place | New | `ListeningRecord`, `ListeningFile` (`voxd/programs/playback/listening.py`) |
| Flagging a part: record its remake, take it out, skip off it | New | `FlagCommand` (`voxd/programs/flag_command.py`), the signal `FlagPart`, `Creations.remake` |
| The skills and templates the agent writes scripts from | New | `plugin/skills/music/`, `plugin/skills/book/`, `plugin/skills/podcast/`: each a `SKILL.md` and a `templates/` directory |
| User pause, call hold, speech hold | Changed | `PlaybackSuspension` (`suspension.py`): holds `user_paused`, `talkers` and `linger` |
| Hold for agent speech and calls with a timed resume | New | `SpeechYield` (`voxd/programs/speech_yield.py`) |
| One mpv process, its supervisor and its IPC client | Reused | `MpvSupervisor`, `MpvClient`, `MpvLauncher`, `OrphanReaper` (`voxd/programs/mpv/`) |
| Loading a part and waiting for it to end | Changed | `MpvProgramPlayer`, `Player` protocol, new `PartLoad` (`player.py`): a load carries a start offset |
| The playback loop | Changed | `ProgramLoop` (`loop.py`): asks the source for the start offset; reports an unplayable part to the source, which moves on |
| Racing a part's end against a control command | Reused | `InterruptRace`, `TrackEnd`, `EndFileReason` |
| The single writer for every playback state change | Changed | `ControlChannel`: gains `request(signal)`, which returns the outcome to the caller; loses the fill reconciler. `ControlQueue`, `ControlSignal` reused |
| The source protocol the loop and channel drive | Changed | `PlaybackSource` (`playback_source.py`), implemented by `ProgramPlayback` and `IdlePlayback` |
| Transport signals | Changed | `StepForward`, `StepBack`, `Rotate` (`playback_signal.py`), `TurnOff` (`lifecycle_signal.py`), new `PartUnplayable`, `FlagPart`; `ControlQueue.is_off` calls the protocol and holds no type test |
| Catalog root, program directories, manifests | Changed | `FilesystemProgramStore`, `FilesystemPartStore`, `ProgramStore`, `PartStore` (gains `withdraw`), `AlbumManifest`, `PartEntry`, `ManifestDraft`, `AlbumManifestFile` |
| Program identity and naming | Reused | `AlbumId`, `AlbumTags`, `NameReservations`, `AlbumReservation` |
| The catalog | Reused | `Catalog`, `Album`, `TagQuery` |
| ID3 tags on every part file | Changed | `PartTags` (`part_tags.py`), written by `write_tags` (`mp3_file.py`): a spoken part writes a track number with no track total |
| Playback state in `vox status` | Changed | `ProgramStatus` becomes `PlaybackView`; `NowPlaying`, `StatusProjection`; new `PartView` |
| A program and its running creations for `show` | New | `ProgramView`, `CreationView` (`types_programs/`) |
| Change notification to the Lux player | Reused | `ChangeSignal`, `ChangeListener` |
| The Lux player | Changed | `MusicPlayer`, `AlbumTable`, `AlbumRoster`, `NowPlayingBlock`, `TransportRow`, `PlayerView` (`voxd/music_player/`) |
| `get`: copying a program's finished parts to a folder | Reused | `AlbumContents`, `AlbumExportReader`, `PartFile`, `AlbumExport`, `ExportManifest`: the existing music `get`, unchanged in behavior, serving every kind: a manifest reply, then one fetch per part file |
| The commands of every kind | New | section 10: `CreationCommands`, `ProgramCommands`, `PlaybackCommands` on the daemon; `KindCli` built once per kind; `KindTools` in the `mic` server, built once per kind; `ProgramGateway` on the client |
| Playback heartbeat | New | `PlaybackHeartbeat` (`voxd/programs/playback_heartbeat.py`), `PlaybackPosition` (`types_programs/playback_position.py`) |
| mpv health check in `vox doctor` | Reused | `MpvCheck` (`doctor_mpv.py`) |
| Catalog size in `vox doctor` | New | `CatalogUsage` (`voxd/programs/catalog_usage.py`), `CatalogCheck` (`doctor_catalog.py`) |

### 3.2 Shared by book and podcast, not used by music

Music cannot use these because a track is made from a music request, not a
speech request.

| Component | State | Class or module |
|-----------|-------|-----------------|
| The speech parts of a creation | New | `SpokenParts`, `SpokenPartTask` (`voxd/programs/spoken/spoken_parts.py`) |
| The program's defaults in the manifest | New | `SpokenProfile` (`types_programs/spoken_profile.py`): the default `model_id` and `language_code` |
| The producer: cut a request into segments, voice each, join, finish | New | `SpeechProducer`, `SegmentRule`, `Segment` (`voxd/programs/spoken/speech_producer.py`, `segments.py`) |
| Choosing the engine from the voices in a part | New | `SpeechRoute` (`voxd/programs/spoken/speech_route.py`) |
| The text-to-speech engine, for a part with one voice | New | `ElevenLabsNarrationProvider` (`providers/elevenlabs_narration.py`) |
| The text-to-dialogue engine, for a part with two or more voices | New | `ElevenLabsDialogueProvider` (`providers/elevenlabs_dialogue.py`) |
| Finished segments kept for a retry | New | `SegmentStore` (`voxd/programs/spoken/segments.py`) |
| The engine protocol both providers implement | New | `SpeechEngine`, `SpeechReceipt` (`types_speech_engine.py`) |

### 3.3 Music only

| Component | State | Why a book or podcast cannot use it |
|-----------|-------|-------------------------------------|
| `MusicParts`, `MusicPartTask` (`voxd/programs/music_parts.py`) | New | They make a track from a music request and a sampled length; a spoken part is made from a speech request. |
| `MusicProducer`, `LengthPolicy`, `EdgeTrim`, `EdgeTrimmedMusic`, `PlaylistMusic`, `ElevenLabsMusicProvider` | Reused | They call the music engine with a prompt and a duration; speech needs text and a voice. |

### 3.4 Book only

| Component | State | Why the podcast cannot use it |
|-----------|-------|-------------------------------|
| `Format.accepts`: a chapter is a text-to-speech request or a text-to-dialogue request | New | A podcast episode is a conversation (DES-076 ruling 3). |

### 3.5 Podcast only

| Component | State | Why the book cannot use it |
|-----------|-------|----------------------------|
| `Format.accepts`: an episode is a text-to-dialogue request with two or more voices | New | A book may be read by one narrator. |

Nothing else is kind-specific. Playback is one path for every kind. Both
speech engines, the segment rule, `SegmentStore` and the join are shared: a
performed book uses the text-to-dialogue path exactly as a podcast does. How
to write a track, a chapter or an episode is guidance for the agent in each
kind's skill, `plugin/skills/<kind>/SKILL.md`, and its templates, not code.

## 4. How the design meets DES-076

| Ruling | Where it is met |
|--------|-----------------|
| 1. A collaboration; vox holds no language model; the command line takes a finished script on standard input | `voxd` stores and voices requests and never writes one. Who wrote a request is not recorded or checked. `vox <kind> create` reads the script on standard input (section 10.3). |
| 2. The subject is open | No class holds a subject or a source. A program is not tied to a repository: the catalog is machine-wide and `voxd` state has no session owner (DES-041). |
| 3. The formats differ only in form | Section 3: the kind-specific rows are what request a part may be, and the authoring guidance in each kind's slash command. Language and model are fields of the ElevenLabs request, with the program's defaults in `SpokenProfile`. Topic, register and level appear nowhere in vox code. |
| 4. No length cap; audio is generated a part or two ahead | **No length cap:** a program has no part limit. **When audio is made** follows DES-079, not the "part or two ahead" clause: a creation makes every part it was given, whether or not anyone is listening. |
| 5. Vibe is an input | The slash command tells the agent to read the session mood before it writes. A mood change is the agent calling `music_create` (DES-079). |
| 6. Two voices never talk at once | `SpeechYield` and `PlaybackSuspension` (section 7.4), on all three speech paths. Chimes never hold. Playback of every kind is held for agent speech and for a voice call (DES-079 supersedes the clause that music never pauses). A user pause is a separate flag that no timer clears. The pause after speech is a daemon setting. |
| 7. Playback heartbeat | `PlaybackHeartbeat` reports part and offset every 10 seconds while anything plays. The saved place and the Lux progress bar both read it (section 7.5). |
| 8. Narration is one speech request per chapter; a podcast episode is about five stitched multi-speaker requests | A part with one voice is one text-to-speech request when it is within the limit, and is split at sentence boundaries and joined when it is longer. A part with two or more voices is cut into text-to-dialogue requests of at most 2,000 characters and joined. |
| 9. Direct to the speech and dialogue endpoints | `ElevenLabsNarrationProvider` and `ElevenLabsDialogueProvider` call `POST /v1/text-to-speech/{voice_id}` and `POST /v1/text-to-dialogue` through `ElevenLabsClient`. Nothing calls the Studio API. |
| 10. A listening session gates the spoken formats | Withdrawn: no listening session gates the build. The two character limits of section 8.3 are constants of `SegmentRule`, set in `SpeechRoute`. |

No part of this design reads, converts or detects an older layout.

## 5. Architecture

### 5.1 Two models, one catalog

```text
CREATION MODEL                                   PLAYBACK MODEL
<kind> create                                    <kind> play / pause / resume / stop /
  │                                              next / prev / back / forward
  │
  │ <kind> flag: records the remake and takes the part out (creation), then skips off it (playback), as one step
  ▼                                                │
CreationCommands                                   ▼
  │ writes the program directory                 PlaybackStarter ── a signal ──► ControlChannel
  │ and each part's request                                                         │
  ▼                                                                                 ▼
Creations ── one task per creation ──► CreationRunner                        ProgramPlayback
                                          │ up to parts_at_once                     │
                                          ▼                                         ▼
                          PartSource ──► PartTask.run()                     ProgramLoop ──► mpv
                          (MusicParts: MusicProducer;                               │
                           SpokenParts: SpeechProducer)                             │ reads the
                                          │                                         │ finished parts
                                          ▼                                         │
                      CATALOG: NNN.mp3, then its entry in manifest.json ◄───────────┘
                               creations.json, NNN.json
```

The catalog is the only thing both models touch. Creation writes a part's
entry to the manifest when the part is finished. Playback reads the finished
parts when it starts and each time it picks the next part.

| | Creation | Playback |
|---|----------|----------|
| Reads | the script | the finished parts in the catalog |
| Writes | finished parts to the catalog; its creation record | its own state and the saved places |
| Knows of the other | nothing | nothing |

| Action | Effect on playback | Effect on creation |
|--------|--------------------|--------------------|
| `play`, `pause`, `resume`, `stop`, `next`, `prev`, `back`, `forward`, `shuffle`, `repeat`, `speed` | as section 7 | none |
| `<kind> flag` | after creation has withdrawn the part, moves off it to the next finished part, or ends playback when there is none (`Skip`, section 7.2); the part is no longer among the finished parts | the remake is recorded, the part's entry is withdrawn from the manifest and the remake starts (section 8.6) |
| Agent speech, a voice call | playback is held (section 7.4) | none |
| Daemon restart | nothing plays until asked; the places are kept | every running creation carries on (section 8.5) |
| `<kind> create` | none | a creation starts |
| A part finishes | none until playback next reads the manifest; then it is one of the parts it can pick | the creation starts its next queued part |

### 5.2 One playback path

`voxd` plays one program at a time. `ControlChannel` holds the active source
and `ProgramLoop` plays it. Both see it only through the `PlaybackSource`
protocol, which two classes implement: `ProgramPlayback`, for every kind, and
`IdlePlayback`, a Null Object for when nothing plays.

No source generates, and no source reads a creation. `ProgramPlayback` reads
its program's finished parts from the manifest. Its members:

| Member | `ProgramPlayback` |
|--------|-------------------|
| `playing` | the cursor's part, while on |
| `rotate()` | `PartEnds` |
| `cue` | the current start of the cursor's part, while on; every move and every restart makes a new one |
| `step_forward()`, `step_back()` | `Next`, `Prev` |
| `part_unplayable(part)` | `AudioLost` (section 7.6) |
| `turn_off()` | `Stop` |
| `is_off` | `phase = off` |
| `start_offset_ms(part)` | the saved offset when it applies, else `0` |

`IdlePlayback` implements every member as a no-op or a refusal and reports
`is_off`. Every control signal calls a protocol member, so no signal tests
the type of the source. Nothing in playback depends on the program's kind,
except that a transport command names the kind it expects to be playing.

`Format` gains `accepts(request)`: true for a `MusicRequest` on `PLAYLIST`,
for a `SpeechRequest` or a `DialogueRequest` on `AUDIOBOOK`, and for a
`DialogueRequest` with two or more voices on `PODCAST`.

### 5.3 What this means for the class `Program`

Music's twelve-track album is made by a creation, as a book is, and played by
the same path. The class `Program` held two things at once: where the
listener is in the pool, and how far generation has got
(`generating_first`, `playing_filling`, `playing_rotating`, `retrying`,
`failed`, with `filling` and `attempts`). With creation and playback
separate, the class has nothing left to hold.

| What the class `Program` did | Where it is now |
|------------------------------|-----------------|
| Hold the pool of ready tracks and pick the next one | `ProgramPlayback`: `NextPick` over the album's finished tracks, read from the manifest at each pick |
| Play forever | `ProgramPlayback` with repeat on |
| `generating_first`: no track yet | The creation is `running` with no part finished. The album has no finished track, so `music play` is refused; the listener plays it once a track is finished |
| `playing_filling`: playing while more tracks arrive | Playback is on; a track finished since the last pick is there at the next pick |
| `playing_rotating`: the pool is full | The creation has `ended`; the album has its finished tracks |
| A rejected track is replaced until twelve are ready | Nothing: a failed track is not replaced and never appears in the catalog |
| `retrying`, `attempts` | Inside `CreationRunner`: every failed attempt counts, and the third fails the part (section 8.2). `music show` reports the attempts |
| `failed` with `last_error` | The failed parts and their reasons are in `creations.json`; `music show` reports them. Playback is not involved |
| `turn_off` keeps the pool and stops generation | `music stop` stops playback and keeps the album's place. The creation goes on |
| A retune to a new style or vibe | The agent calls `music_create` with the new prompts: a new album and its own creation. A creation already running goes on to its end, and both albums are saved |
| `next` skips to a random track; `prev` is refused | `music next` and `music prev`, as for every kind (section 7.2) |

`ProgramStatus` becomes `PlaybackView` and reports playback only, in
`vox status`. A running creation is reported by `<kind> show`. Creation
(section 8.1) and playback (section 7) are each one model shared by every
kind.

### 5.4 Who owns which record

Each record has one owner and one file.

| Record | Owner | File | Written through |
|--------|-------|------|-----------------|
| A finished part: title, file, duration, credits, and the request that made it | creation: `CreationRunner` when a part is finished, and `Creations.remake` when it withdraws one | `manifest.json` | `ProgramLedger.record_part`, `ProgramLedger.withdraw_part` |
| Request of a part | creation: `CreationCommands` when a creation starts | `NNN.json` | `ProgramLedger.save_request` |
| The program's identity (kind, tags, profile) until its first part finishes, and its creations: state, parts finished, failed with their reasons, parts being made, failed attempts of every unfinished part, the credits each finished part cost, requests in flight, characters of abandoned requests, cost | creation: `CreationCommands`, `Creations` and `CreationRunner` | `creations.json` | `CreationFile` |
| Place | playback: `PlaybackHeartbeat`, and `ProgramPlayback` on a cursor move | `listening.json` | `ListeningFile` |
| Finished segments and their receipts | creation: `SegmentStore` | `NNN.segments/<creation>/` | `SegmentStore` |
| Parts at once, pause after speech | the daemon | `settings.json` | `DaemonSettings` |

Rules that follow:

- **The manifest belongs to creation.** Playback never writes it.
- **The manifest holds finished parts only.** A part is added to it after its
  audio file is complete. A part that is queued or being made, and a part that
  failed, has no entry: its request is `NNN.json` and its state is in
  `creations.json`.
- **A finished file is written whole.** A part's audio is written to a
  temporary file in the program directory and renamed onto `NNN.mp3`, then
  its entry is written. Playback opens whichever file is on disk when the
  part starts.
- **The place belongs to playback.** Creation never writes
  `listening.json`.
- **A creation records the cost of each part it finishes.** When a part
  finishes, its credits are written into the creation's `spent` map in
  `creations.json`, beside the same figure in the part's manifest entry. A
  running creation's cost is the sum of its `spent` plus the receipts kept
  with the finished segments of its parts being made and of its parts that
  failed. It is never recomputed from the manifest, so a flag that withdraws
  or replaces an entry cannot change what a creation spent. The total is
  written into `creations.json` once, when the creation ends.
- **Playback reads the finished parts; it keeps no copy.** It reads them
  through `FinishedParts`, which reads the manifest at each call and exposes
  nothing of the part requests or of `creations.json`.
- **`ProgramLedger`** holds one program's `PartStore`, `PartRequestFile` and
  `CreationFile`. Creation writes through it. `ProgramPlayback` holds only a
  `FinishedParts` and a `ListeningFile`.
- **Every write to a program's files reads the file again under the
  program's lock.** `FilesystemPartStore` and `CreationFile` take one lock per
  program, read `manifest.json` or `creations.json` from disk at commit time,
  apply the one change, and write the whole file with `AtomicFile`. No commit
  writes from a snapshot taken earlier, so two creations adding to the same
  program, and a remake withdrawing a part, never overwrite one another's
  entries.
- **`PartStore` gains `withdraw(index)`**, which removes one entry from the
  manifest under that lock; `ProgramLedger.withdraw_part` calls it. `record`
  and `withdraw` are the only two writers of the manifest, and both are called
  by creation only.

`ControlChannel.request(signal)` posts the signal and returns an awaitable
`CommandOutcome`. The writer resolves it after `_apply_one`: applied, or
rejected with the message of the `GuardViolationError`, or, when applying
raises any other exception (a failed write), an error outcome carrying that
exception's message, which the writer also logs. A signal that writes to disk
does all its fallible writes before it changes the source's state, so an
error outcome means the state is unchanged: the caller gets an error reply and
nothing has moved. A write that succeeded before a later one failed is rolled
back, or has no effect (a flag's `pending` remake record, section 8.6), and the
command can be sent again. The writer never leaves a request without an outcome. `post` keeps its
meaning for callers that do not need the answer. A request that is queued
behind a `Stop` or a switch can find its source not active any more; it is
refused as a lost race and the caller sends the command again.

### 5.5 Module map

New and split modules, each with one responsibility. Paths are under
`src/punt_vox/`. A value class's behaviour is named with it.

| Module | Class | Responsibility |
|--------|-------|----------------|
| `types_programs/part_request.py` | `MusicRequest`, `SpeechRequest`, `DialogueInput`, `DialogueRequest`, `PartRequest` | The ElevenLabs request of one part, as given, with its `title`. `MusicRequest` is the music request body with its `prompt` and its `music_length_ms`. `SpeechRequest` is `voice_id`, `text` and the optional body fields `model_id` and `language_code`. `DialogueRequest` is `inputs`, each a `DialogueInput` of `text` and `voice_id`, and the same optional fields. `PartRequest` is the union. `voices()`, `char_count`, `body()`; `to_dict`, `from_wire` raises on a malformed request. |
| `types_programs/spoken_profile.py` | `SpokenProfile` | The default `model_id` and `language_code` of a book or podcast, used where a part's request leaves them out. |
| `types_programs/creation_view.py` | `CreationView` | One creation for clients: id, state, and per part `queued`, `making` (with its attempts and last error), `finished` or `failed` (with its reason); credits; abandoned characters. `line()`; `to_dict`, `from_wire`. |
| `types_programs/program_view.py` | `ProgramView` | One program for `show`: kind, title, finished parts (each a `PartView`), saved place, and a `CreationView` for each running creation, and for each failed part of an ended creation that is still not finished, its reason. `to_dict`, `from_wire`. |
| `types_programs/playback_view.py` | `PlaybackView` | Playback for `vox status`: state, kind, program, part, position, shuffle, repeat, speed, `playback_error`. `to_dict`, `from_wire`. |
| `types_programs/playback_position.py` | `PlaybackPosition` | Part index, offset and duration. `fraction` for the progress bar; `at_start()`; `to_dict`, `from_wire`. |
| `types_programs/part_view.py` | `PartView` | One finished part for clients: index, title, duration, credits, finished-listening mark. `line()`; `to_dict`, `from_wire`. |
| `types_programs/phase.py` | `Phase`, `Listening` | The phases of section 7.1 and the four playback states: `off`, `playing`, `paused`, `held`. |
| `types_speech_engine.py` | `SpeechEngine`, `SpeechReceipt` | The protocol `voice(segment, target) -> SpeechReceipt`. A receipt holds the request id and credits; receipts add with `+`. |
| `voxd/daemon_settings.py` | `DaemonSettings` | Reads `parts_at_once` (default 3, at least 3, at most 5) and `resume_delay_s` (default 3) from `settings.json`. |
| `voxd/programs/program_ledger.py` | `ProgramLedger`, `FinishedParts` | `ProgramLedger` holds one program's `PartStore`, `PartRequestFile` and `CreationFile`; `record_part`, `withdraw_part`, `save_request`. `FinishedParts` is the read-only view playback holds: `all()`, `after(index)`, `before(index)`, `by_index(index)`, read from the manifest at each call. |
| `voxd/programs/part_request_file.py` | `PartRequestFile` | Reads and writes the `NNN.json` files of one program. |
| `voxd/programs/creation/creation.py` | `Creation`, `CreationState`, `PartState` | One creation and its transitions: `part_starts`, `attempt_failed`, `part_finished`, `part_failed`, `restart`, `end`. It keeps each unfinished part's failed attempts. It names a program and part indices and nothing about a kind. |
| `voxd/programs/creation/creation_record.py` | `CreationRecord`, `CreationFile` | The creations of one program; `running()`. Its `creations.json`. |
| `voxd/programs/creation/creations.py` | `Creations` | The running creations, each its own task; `start`, `remake(program, index)` (the checks and writes of section 8.6: records the replacement creation as `pending`, withdraws the part's entry, makes the record `running`), `is_creating(program)`, `restore()`. |
| `voxd/programs/creation/creation_runner.py` | `CreationRunner` | Runs one creation: starts its queued parts in ascending index order with at most `parts_at_once` making, asks the program's `PartSource` for each `PartTask`, runs it, applies the attempt rule, writes the ledger and the record. |
| `voxd/programs/creation/ports.py` | `PartTask`, `PartSource` | `PartTask` is `index`, `target` and `run()`. `PartSource.part_for(index)` builds one. |
| `voxd/programs/creation/inflight_generation.py` | `InflightGeneration` | One shielded provider request in flight and the deletion of an abandoned request's file. |
| `voxd/programs/creation/generation_fault.py` | `GenerationFault` | Sorts a provider error into `ProducerBadInputError`, `ProducerTransientError` or its subclass `ProducerTimeoutError`, which this module defines. |
| `voxd/programs/creation/creation_commands.py` | `CreationCommands` | The `program_create` daemon command: checks each part request with `Format.accepts`, creates the program when none is named, writes the requests, and starts the creation. |
| `voxd/programs/program_commands.py` | `ProgramCommands` | The `program_list`, `program_show`, `program_get` and `program_remove` daemon commands over `Catalog`, `AlbumContents`, `ListeningFile` and `Creations`. |
| `voxd/programs/playback_commands.py` | `PlaybackCommands` | The `program_play`, `program_pause`, `program_resume`, `program_stop`, `program_next`, `program_prev`, `program_back`, `program_forward` and `program_settings` daemon commands over `PlaybackStarter` and `ControlChannel.request`; each but `program_play` and `program_settings` is refused unless a program of its kind is playing. |
| `voxd/programs/music_parts.py` | `MusicParts`, `MusicPartTask` | The `PartSource` of a music album: its `run()` calls `MusicProducer` with the track's stored request. |
| `voxd/programs/idle_playback.py` | `IdlePlayback` | The Null Object source when nothing plays. |
| `voxd/programs/playback/playback_state.py` | `PlaybackState` | The validated state value of section 7.1; `listening_for(suspension)`. |
| `voxd/programs/playback/next_pick.py` | `NextPick` | Given the finished parts, the cursor, shuffle, repeat and the parts heard since `play`, the next part or none, and the previous part (section 7.2). |
| `voxd/programs/playback/program_playback.py` | `ProgramPlayback` | The operations of section 7.2; implements `PlaybackSource`. |
| `voxd/programs/playback/switch_playback.py` | `SwitchPlayback` | The control signal that builds a `ProgramPlayback` from the program's `FinishedParts` and the listening record, and makes it the active one. |
| `voxd/programs/playback/control_signals.py` | `PartUnplayable`, `FlagPart` | The control signals for `AudioLost` and `flag`. |
| `voxd/programs/flag_command.py` | `FlagCommand` | The `program_flag` daemon command: takes the optional index the listener saw (default, the cursor's part), reads the program playing and posts `FlagPart(program, index)` through `ControlChannel.request`. The writer applies that signal as one step: playback computes the next pick without the part, `Creations.remake` records the remake, withdraws the entry and makes the record `running`, then, when the cursor is on that part, playback's `Skip(program, index)` moves off it in memory (section 8.6). A write failure before the withdrawal gives an error reply with nothing moved. |
| `voxd/programs/playback/active_playback.py` | `ActivePlayback` | The program playing: its id, kind, `FinishedParts` and directory; resolves a part's path. |
| `voxd/programs/playback/playback_starter.py` | `PlaybackStarter` | Resolves the program. For the program playing it resumes; otherwise it posts `SwitchPlayback`. |
| `voxd/programs/playback/listening.py` | `ListeningRecord`, `ListeningFile` | The place value (`moved_to(part)`, `with_offset`, `offset_for(duration)`, `finished_share`) and its `listening.json`. |
| `voxd/programs/player.py` | `PartLoad` (added) | The part, the paused flag and the start offset of one load. `options()` gives the per-file mpv options. |
| `voxd/programs/part_entry.py` | `PartEntry` | Moved out of `manifest.py`, which is over the module size limit. |
| `voxd/programs/playback_heartbeat.py` | `PlaybackHeartbeat` | The 10-second position task (section 7.5). |
| `voxd/programs/speech_yield.py` | `SpeechYield`, `Talker` | Holds playback while a voice talks; owns the resume timer (section 7.4). |
| `voxd/programs/catalog_usage.py` | `CatalogUsage` | Program count and bytes on disk per kind. |
| `voxd/audio_file_player.py` | `AudioFilePlayer` | File check, timeout and player subprocess, taken out of `PlaybackQueue`, whose module is over the size limit. |
| `voxd/programs/spoken/spoken_parts.py` | `SpokenParts`, `SpokenPartTask` | The `PartSource` of a book or podcast: reads `NNN.json`, builds a `PartOrder`, and its `run()` calls `SpeechProducer`. |
| `voxd/programs/spoken/speech_producer.py` | `SpeechProducer`, `PartOrder` | Cuts, voices, joins and finishes one part. `PartOrder.segments(rule)` cuts its request. |
| `voxd/programs/spoken/speech_route.py` | `SpeechRoute` | `SpeechRoute.for_request(request)` returns the engine and the `SegmentRule` for the number of distinct voices in the part. |
| `voxd/programs/spoken/segments.py` | `SegmentRule`, `Segment`, `SegmentStore` | The cut rule and character limit; one engine request; the finished segments of a part being made, each stored with its `SpeechReceipt`. |
| `providers/elevenlabs_narration.py` | `ElevenLabsNarrationProvider` | A `SpeechEngine` over the text-to-speech endpoint. |
| `providers/elevenlabs_dialogue.py` | `ElevenLabsDialogueProvider` | A `SpeechEngine` over the text-to-dialogue endpoint. |
| `cli_kind.py` | `KindCli` | One Typer group, built once per kind with its `Format`: the verbs of section 10.1. |
| `server_kind_tools.py` | `KindTools` | The `mic` tools of one kind, built once per kind. |
| `program_gateway.py`, `client_program_gateway.py` | `ProgramGateway`, `ClientProgramGateway` | The client protocol for the daemon commands of section 9 and its `VoxClientSync` implementation. |
| `creation_stdin.py` | `PartList` | Parses the script on standard input into a list of `PartRequest`. |
| `doctor_catalog.py` | `CatalogCheck` | The `vox doctor` catalog size line. |

`ProgramSubsystem` (`voxd/programs/wiring.py`) builds all of it. It holds two
explicit tables. From `Format` to the factory of a program's `PartSource`:

```text
Format.PLAYLIST  → MusicParts
Format.AUDIOBOOK → SpokenParts
Format.PODCAST   → SpokenParts
```

And, inside `SpeechRoute`, from the number of distinct voices in the part's
request to the engine and the segment rule:

```text
one voice        → ElevenLabsNarrationProvider, SegmentRule.at_sentences(10_000)
two or more      → ElevenLabsDialogueProvider,  SegmentRule.at_inputs(2_000)
```

## 6. Data on disk

### 6.1 Layout

All programs live under one catalog root, `~/Music/vox/`
(`VoxDaemon._programs_root`). `FilesystemProgramStore.scan()` reads every
program whatever its kind.

```text
~/Music/vox/
  quiet-hours-3f9a1c/              a music album
    creations.json                 the program's identity and the creations that made it
    manifest.json                  written when the first part finishes
    001.mp3  001.json              track 1: audio and request
    ...
    012.mp3  012.json
    listening.json
  the-cron-job-did-it-7b20e4/      a book
    manifest.json
    creations.json
    001.mp3  001.json              chapter 1: audio and request
    002.mp3  002.json
    003.json                       chapter 3: queued or being made; no manifest entry
    003.segments/c-7b20e4-01/01.mp3 01.json   chapter 3 while it is being made in segments
    listening.json
  week-in-vox-c41d09/              a podcast series
    manifest.json
    creations.json
    001.mp3  001.json              episode 1
    002.json
    listening.json
~/.punt-labs/vox/settings.json     parts at once and the pause after speech (DaemonConfig.config_dir)

plugin/skills/                     shipped with the plugin
  music/SKILL.md    music/templates/<style>.md
  book/SKILL.md     book/templates/<style>.md
  podcast/SKILL.md  podcast/templates/<style>.md
```

### 6.2 `manifest.json`

`AlbumManifest` keeps its fields `id`, `format`, `tags`, `created` and `parts`.
A book or podcast carries a `SpokenProfile`, written as `spoken`; a music
album carries none.

```json
{
  "id": "7b20e4",
  "format": "audiobook",
  "tags": {"style": "noir", "vibe": "weary", "name": "The Cron Job Did It"},
  "created": "2027-05-03T16:20:11+00:00",
  "spoken": {"model_id": "eleven_v3", "language_code": "en"},
  "parts": [
    {"index": 1, "file": "001.mp3", "title": "Opening",
     "duration_ms": 61200, "credits": 912,
     "request": {"voice_id": "XrExE9yKIg1WjnnlVkGX",
                 "text": "It was raining in the billing service."}},
    {"index": 2, "file": "002.mp3", "title": "The Ledger",
     "duration_ms": 58400, "credits": 874,
     "request": {"inputs": [{"text": "...", "voice_id": "XrExE9yKIg1WjnnlVkGX"},
                            {"text": "...", "voice_id": "JBFqnCBsd6RMkjVDRZzb"}]}}
  ]
}
```

Rules:

- `tags.name` is the title and the unique handle (`Catalog.by_name`).
- `parts` holds finished parts only. An entry is added by `CreationRunner`
  after the part's audio file is complete on disk. A part that is queued,
  being made or failed has no entry.
- `PartEntry` gains `title`, `credits`, `request` and `made_by` (the id of the
  creation that made the part, written with the entry; two creations never
  share an id, so unlike a content hash it tells a replacement from the
  original even when their bytes are identical), and loses `status` and
  `reason`: every entry is finished, so `duration_ms` and `credits` are always
  present. `request` is the request body that made the part, copied from
  `NNN.json`: the prompt of a track or the script of a chapter or episode.
  The part keeps it for as long as the part exists.
- `AlbumManifest.with_part` inserts an entry in index order.
  `PartStore.record` keeps its name and gains that meaning.
- The indices in `parts` need not be consecutive: a part that failed, or one
  still being made, leaves a gap. Playback plays the finished parts in index
  order.
- A program may have no finished part. Its directory and `creations.json`
  exist from the moment its first creation starts. `manifest.json` is written
  from the program's identity in `creations.json` when the first part
  finishes, so a program with no finished part has no manifest and appears in
  the catalog only once a part finishes. Until then it is found by its id,
  which `create` returned, and by `creations.json`, which is what recovery
  after a restart reads (section 8.5), and its title stays reserved in the
  name registry while it has `creations.json` and no manifest. Once the
  manifest is written it stays: a program whose only part is withdrawn by a
  flag stays listed in the catalog with 0 finished parts, and `play` is
  refused for it until the remake finishes.
- `PartStore.withdraw` removes one entry, after the remake that replaces it is
  recorded as `pending` and before it is made `running` (section 8.6), so that
  a flagged part is not among the finished parts. The audio file stays on disk until its remake replaces
  it.

### 6.3 Part requests

`NNN.json` is the request part `NNN` is made from, stored as it arrived. A
creation reads it when it starts the part, which is why a creation can carry
on after a restart. When the part is finished, its manifest entry keeps the
same request (section 6.2).

- A music track is a music request:

  ```json
  {"title": "Blue Hour", "prompt": "Slow modal jazz trio, brushed drums, upright bass",
   "music_length_ms": 184000}
  ```

  `music_length_ms` is the ElevenLabs field for the length. A script may give
  it. When it does not, `MusicPartTask` samples a length once, with
  `LengthPolicy`, before the first attempt, and writes it into `NNN.json`
  with the request. Every later attempt, a restart and a remake send the
  stored value, so a remade track is made from the request that made the
  original, length included.

- A part with one voice is a text-to-speech request:

  ```json
  {"title": "Opening", "voice_id": "XrExE9yKIg1WjnnlVkGX",
   "text": "It was raining in the billing service."}
  ```

- A part with two or more voices is a text-to-dialogue request:

  ```json
  {"title": "Opening", "inputs": [
    {"text": "It was raining in the billing service.", "voice_id": "XrExE9yKIg1WjnnlVkGX"},
    {"text": "Who ran the job at midnight?", "voice_id": "JBFqnCBsd6RMkjVDRZzb"}
  ]}
  ```

- A speech request may carry `model_id` and `language_code`, as the
  ElevenLabs request does; where it does not, the program's `SpokenProfile`
  supplies them.

`title` is the one field vox adds; it names the part in the manifest, in
`<kind> show` and in the Lux player. vox defines no other script format.

### 6.4 `creations.json`

```json
{"program": {"id": "7b20e4", "format": "audiobook",
             "tags": {"style": "noir", "vibe": "weary", "name": "The Cron Job Did It"},
             "created": "2027-05-03T16:20:11+00:00",
             "spoken": {"model_id": "eleven_v3", "language_code": "en"}},
 "creations": [
  {"id": "c-7b20e4-01", "state": "running", "parts": [1, 2, 3, 4, 5, 6],
   "finished": [1, 2], "failed": {},
   "spent": {"1": 912, "2": 874},
   "making": [3, 4],
   "attempts": {"3": {"failed": 1, "last_error": "429 Too Many Requests"}},
   "dispatched": {"4": 2000},
   "characters": 26400, "abandoned_characters": 0,
   "started": "2027-05-03T16:20:12+00:00"},
  {"id": "c-7b20e4-02", "state": "running", "parts": [3], "making": [],
   "remake": {"part": 3, "replaces": "c-7b20e4-01"},
   "started": "2027-05-04T17:02:11+00:00"}
]}
```

`remake`, present only on the creation of a flagged part, names the part and
the `made_by` of the entry it replaces (the id of the creation that made the
original); restore uses it to tell the original from the finished replacement
(section 8.5). `program` is what the
program's manifest is written from when its first part
finishes. `CreationRecord` is the list of a program's creations, oldest first.
`Creation` is one entry. `state` is `running` or `ended`; a remake creation is `pending` from when it is written until its original entry is withdrawn, and a `pending` record has no effect. `failed` maps a
part index to its reason. `making` lists the parts being made. `attempts`
holds, for every part that has failed at least one attempt and is not
finished or failed, the count of failed attempts and the reason of the last;
a part with no entry has none. It is written each time an attempt fails, so a
restart does not give a part a fresh budget. A part of `parts` in none of
`finished`, `failed` and `making` is queued. Nothing in `listening.json`
depends on this file, nothing in it depends on listening, and playback never
reads it.

Cost fields:

- `spent` maps each part the creation finished to its credits, written when
  the part finishes. A running creation stores no total: its cost so far is
  the sum of `spent` and the receipts of the kept segments of its parts making
  or failed (section 5.4). A remake's creation records its own part.
- A creation that has ended carries `ended` and `credits`, the total,
  written once.
- `dispatched` maps a part to the characters of the one request now in
  flight for it: written when the request is sent, cleared when it completes
  with a receipt or is refused before it was sent.
- `abandoned_characters` is the size of the requests that timed out or were
  in flight when the daemon stopped. The provider may still charge for such a
  request, and its receipt never arrives, so the credits for it are not
  known. A timeout moves its request's characters from `dispatched` to here;
  so does a restart, for each request still in `dispatched`. The characters
  sent are recorded so the spend is visible and not silently missing.

### 6.5 `listening.json`

```json
{"part": 3, "offset_ms": 81234, "duration_ms": 312400, "at_end": false,
 "started": [1, 2, 3], "finished": [1, 2],
 "updated": "2027-05-04T17:02:11+00:00"}
```

Every program has one once it has been played. `ListeningRecord` is the
value and `ListeningFile` writes it with `AtomicFile`. `part` is the cursor
and `offset_ms` is the saved offset. `duration_ms` is the duration of that
part's audio when the offset was saved; an offset is used only while the
part's audio still has that duration. `at_end` is true when playback stopped
after the last part. `started` and `finished` give the per-part "played to
its end" flag and the share of started parts that were finished (PR/FAQ
feature F16).

Shuffle, repeat and speed are not part of a place. They belong to the kind and not
to one program, so `SettingsFile` keeps them for `music`, `book` and `podcast` in
`playback-settings.json`, in `voxd`'s configuration directory. They outlast `stop`,
`play` and a restart, on and off alike. A change takes effect before it is saved. When
saving fails, the reply says that a restart may undo the change, and `voxd` tries
again after 1 second, then after twice as long each time, up to 60 seconds, until it
succeeds.

### 6.6 Segments

`NNN.segments/<creation>/` holds the finished engine requests of a part
being made by one creation: `KK.mp3` and beside it `KK.json`, the request's
`SpeechReceipt`. A segment reused on a retry or after a restart still counts
its cost, because the receipt is read back with it. `SegmentStore` deletes
the directory after the part's entry is in the manifest, not before. The
directory of a part that failed stays, so the cost of its segments is still
counted in the creation's total; it is deleted with the program.

### 6.7 `settings.json`

`DaemonSettings` reads two values: `parts_at_once`, default 3, at least 3 and
at most 5; and `resume_delay_s`, the pause after agent speech, default 3
seconds. Both are daemon-wide, because a program is not tied to a repository.

## 7. Playback

This section is about the playback model only. Nothing in it starts, slows or
stops a creation, and nothing in it reads one. Playback sees the finished
parts in the catalog and nothing else about creation. Creation is section 8.
There is one playback path, `ProgramPlayback`, and nothing in it depends on
the program's kind.

### 7.1 State

The playback states every client sees are `off`, `playing`, `paused` and
`held`:

```text
off ──play──▶ playing ──pause──▶ paused ──resume──▶ playing
playing | paused ──stop──▶ off
playing ──agent speaks or call starts──▶ held ──ends, then pause──▶ playing
```

`PlaybackState` is a frozen value whose constructor checks every invariant.

| Variable | Type | Meaning |
|----------|------|---------|
| `program` | a program id | Fixed for the life of the source. |
| `cursor` | a part index, or none | The current part. It is the index of a finished part whenever the phase is `on`. |
| `phase` | `off`, `on` | On has the speakers. |
| `at_end` | bool | Playback stopped after the last part. |
| `heard` | a set of part indices | The parts played since `play`, or since repeat last started over. Used by shuffle. |
| `history` | a list of part indices | The parts played since `play`, in order. Used by `Prev` under shuffle. |
| `unplayable` | a set of part indices | The parts whose audio was lost since `play` (section 7.6). Never picked. |

The finished parts are not part of the state. The source reads them from the
manifest, through `FinishedParts`, when it starts and at every cursor move.

Kept outside the source:

| Variable | Holder | Meaning |
|----------|--------|---------|
| `offset` | mpv | The true position inside the current part. |
| `saved_offset` | `ListeningRecord.offset_ms` | The position as last written to disk. |
| `shuffle(kind)`, `repeat(kind)`, `speed(kind)` | `PlaybackChoices` | How the listener wants each kind played (section 6.5). |
| `user_paused` | `PlaybackSuspension` | The listener's own pause. |
| `talkers` | `PlaybackSuspension` | The voices talking now: a subset of `{agent, call}`. |
| `linger` | `PlaybackSuspension` | The last voice has stopped and the pause after speech is running. |

**The next part.** `NextPick` decides it from the finished parts read at that
moment, less the parts in `unplayable`: these are the candidates. A flagged
part is not among the finished parts until its remake is finished:

| `shuffle` | `repeat` | The next part |
|-----------|----------|---------------|
| off | off | The first candidate whose index is greater than the cursor; none when there is no such part. |
| off | on | As above; when there is no such part, the first candidate. |
| on | off | A candidate not in `heard`, picked at random by `RotatePolicy`; none when every candidate has been heard. |
| on | on | As above; when every candidate has been heard, `heard` is emptied and a new round starts with any candidate but the cursor's part, or with that part when it is the only candidate. |

When there is no next part, playback stops: `phase := off`,
`at_end := true`, and the place is kept. With repeat on, playback therefore
still stops when no candidate is left, as when the only part's audio is lost. A part finished later is not waited
for; the next `play` plays it. There is no waiting state and no timer. `NextPick`
reads shuffle and repeat when it picks, so a change made while a part plays counts
at its end.

The state a client sees is derived, never set.
`PlaybackState.listening_for(suspension)` returns the first line that
applies:

| State | Holds when |
|-------|------------|
| `off` | `phase = off` |
| `paused` | `phase = on ∧ user_paused` |
| `held` | `phase = on ∧ (talkers ≠ ∅ ∨ linger)` |
| `playing` | `phase = on` and none of the above |

The `held` line is the expression that pauses mpv (section 7.4), so the
state is never `playing` while the player is held.

Invariants:

- **S1.** `phase = on ⇒ cursor` is the index of a finished part. It holds
  after every operation, including `FlagPart`, which withdraws the flagged part and then moves the
  cursor off it as one step, so no operation sees the cursor on it.
- **S2.** `saved_offset ≤ offset`, except after a skip back until the next
  heartbeat.
- **S3.** `playing` (the `PlaybackSource` property) is the cursor's part
  exactly when `phase = on`.
- **S4.** `linger ⇒ talkers = ∅`.
- **S5.** `phase = on ⇒ ¬at_end`.
- **S6.** With shuffle and repeat on and two or more candidates, no part
  plays twice in a row.
- **S7.** No playback operation writes the manifest or `creations.json`, and
  no playback operation reads `creations.json` or `Creations`.

### 7.2 Operations

Each operation is one method of `ProgramPlayback`, applied by one
`ControlSignal` in the `ControlChannel` writer. A method whose precondition
fails raises `GuardViolationError` with a message; `ControlChannel.request`
returns that message to the caller. "The finished parts" means the parts the
source reads from the manifest at that moment. Every command but `play` names
a kind and is refused when no program of that kind is playing.

The operations marked "a direct call" move no cursor, so they are no
`ControlSignal`. `Transport` applies them at once. Those with the precondition
"none" work with nothing playing too, and never interrupt what plays.

| Operation | Command and signal | Precondition | Effect |
|-----------|--------------------|--------------|--------|
| `Play` | `<kind> play <program>`, `SwitchPlayback`, for a program that is not the one playing | the program has a finished part | `phase := on`; `heard := ∅`; `history := []`; `unplayable := ∅`. Not `at_end`: the cursor is kept when its part is finished, and the saved offset is kept when that part's duration equals the saved `duration_ms`; otherwise the offset is 0. A cursor whose part is no longer finished moves to the next finished part after it, or to the first. `at_end`: the cursor moves to the first finished part after it, at offset 0; when there is none, to the first finished part. `at_end := false`. Clears `user_paused`. |
| `PlayRefused` | `<kind> play` | the program has no finished part | Refused: nothing has been made yet. |
| `Resume` | `<kind> resume`, or `<kind> play` naming the program playing | `phase = on` | Clears `user_paused`. |
| `Stop` | `<kind> stop`, `TurnOff` | `phase = on` | The place is saved. `phase := off`. |
| `Pause` | `<kind> pause` | `phase = on` | `user_paused := true`. |
| `Next` | `<kind> next`, `StepForward` | `phase = on` and there is a next part | `cursor :=` the next part; offsets 0. Pause and voices are unchanged. |
| `NextRefused` | `<kind> next`, `StepForward` | there is no next part | Nothing changes. The reply is "No next track." |
| `Prev` | `<kind> prev`, `StepBack` | `phase = on` | Shuffle off: a candidate precedes the cursor, `cursor :=` the last candidate before it; none does, the cursor's part starts again. Shuffle on: the last part in `history` before the cursor's that is still a candidate, `cursor :=` that part; none, the cursor's part starts again. A candidate is a finished part not in `unplayable` (section 7.1), so a part that was flagged, whose remake is running, or whose audio was lost is not chosen. Offsets 0. |
| `Skip10(±)` | `<kind> back`, `<kind> forward`, a direct call | `phase = on` | `offset` moves by 10 seconds of the recording, whatever the speed. It stops at the start of the part and one second before its end, so the part never ends by it. In that last second a skip forward does nothing. Speed, pause and voices are unchanged. |
| `SetShuffle(kind, on)` | `<kind> shuffle on\|off`, a direct call | none | `shuffle(kind) := on`, saved. What plays goes on. Turned on part-way, the parts already heard since `play` are left out; turned off, playback goes on with the part after the cursor. |
| `SetRepeat(kind, on)` | `<kind> repeat on\|off`, a direct call | none | `repeat(kind) := on`, saved. |
| `SetSpeed(kind, s)` | `<kind> speed <s>`, a direct call | `s` is one of 1.00, 1.05 … 1.50 | `speed(kind) := s`, saved. A program of that kind that plays goes on at the new speed. |
| `Skip(p, i)` | `<kind> flag`, `FlagPart(p, i)`, where `p` is the program and `i` the index of the part the listener flagged | `phase = on`, the program playing is `p`, and `cursor = i` | The next part was picked as `NextPick` does, from the finished parts without `i`, less `unplayable`, before the entry was withdrawn, and `Skip` carries that pick. There is one: `cursor :=` it, offsets 0. `Skip` is an in-memory change and cannot fail; the heartbeat saves the place. There is none: `phase := off`, `at_end := true`, and the place is kept. The flagged part is not marked finished. This is the one definition of flag's skip. It differs from `Next`, which is refused when there is no next part and changes nothing; a flag always acts, and ends playback when nothing else can play. |
| `SkipRefused(p, i)` | `FlagPart(p, i)` | `phase = off`, or the program playing is not `p` | Nothing changes and no part is withdrawn or remade. The reply says the program flagged is no longer playing; the caller sends the command again. When the program is `p` but the cursor has moved off `i`, the flag is not refused: part `i` is withdrawn and remade, and there is no `Skip`, since nothing is playing it. A queued switch to another program of the same kind therefore cannot make the signal act on that program's part at the same index. |

`Play` and `Resume` do not clear `linger`: a command given during the pause
after agent speech waits the pause out, and sound starts when it ends
(section 7.4).

Events from the player:

| Operation | Signal | Precondition | Effect |
|-----------|--------|--------------|--------|
| `PartStarts(i)` | the load of part `i` | `phase = on` | `heard ∪= {i}`; `history` gains `i`; the place records `i` as started. |
| `PartEnds` | `Rotate` | the cursor's part is playing | The part joins `finished` in the place. There is a next part: `cursor :=` it, offsets 0. There is none: `phase := off`, `at_end := true`. |
| `AudioLost(i)` | `PartUnplayable` | part `i` is the cursor's part and its file is missing or mpv could not play it, and no pause or hold is on | `unplayable ∪= {i}`; section 7.6. Under a pause or a hold the fault is recorded at once and this operation waits for the end of it. |

Voices:

| Operation | Trigger | Effect |
|-----------|---------|--------|
| `SpeechStarts(t)` | a speech path opens (section 7.4) | `talkers ∪= {t}`; `linger := false`. |
| `SpeechStops(t)` | that speech path closes | `talkers −= {t}`. When `talkers` is now empty: `linger := true` and the timer starts. |
| `DelayElapses` | the timer | `linger := false`. |

Rules worth stating in words:

- **A switch is only for a different program.** `play` naming the program
  playing performs `Resume`. A program that stopped is not active: `play` on
  it is a `SwitchPlayback`, and the program that was playing stops and keeps
  its place.
- **The source is built inside the writer.** `SwitchPlayback.apply` reads
  the program's `FinishedParts` and the listening record and builds the
  `PlaybackState` there. `PlaybackStarter` only resolves the program and
  posts the signal.
- **Flag is one step in the writer.** `FlagPart(p, i)` is one control signal.
  The writer applies one signal at a time. In order, it checks that `p` is
  playing and the cursor is on `i`; it computes the next pick from the finished
  parts without `i`; it asks `Creations.remake` to prepare the remake: its
  checks, then write the remake record as `pending`, withdraw the entry, and
  make the record `running` (section 8.6). These are the durable writes that
  can fail. Then it runs `Skip(p, i)` with the pick, an in-memory change that
  cannot fail, and starts the remake's task. If a write raises before the
  entry is withdrawn, nothing has moved: the cursor is unchanged, the entry is
  kept, the caller gets an error reply (section 5.4,
  `ControlChannel.request`), and what was written has no effect: a `pending`
  record is ignored until a retry reuses it or restore discards it. No other
  signal runs between the steps. The entry is withdrawn before the cursor
  leaves part `i`, so inside the step the cursor is on a part that is not
  finished; no playback operation runs then, and S1 holds after the signal.
  `Skip(p, i)` reads nothing of creation and writes nothing of the manifest
  (S7); the remake is creation's operation, called by the signal. The refusal
  when a remake of the part is already running is a check inside
  `Creations.remake`, not a playback operation.
- **A part finished while another plays** is there at the next pick:
  `PartEnds` and `Next` read the finished parts at the moment they move the
  cursor. Parts are made several at once, so a later part can be finished
  before an earlier one; playback plays what is finished at that moment.
- **A part finished after playback stopped does not start sound.** `play`
  plays it.
- **A crash of mpv** does not move the cursor. `ProgramLoop` replays the
  cursor's part from the saved offset, paused when a hold is on.
- **An `eof` that arrives under a hold** does not advance (the existing
  `is_paused` guard in `ProgramLoop._finish`). A faulted end is not an `eof`:
  `_finish` tests for it before the guard, so the part does not load again.
- **A paused program never moves on by itself.** A lost part or a decode error
  under a pause or a hold records its fault, and the cursor stays. When
  playback is released, `PartUnplayable` is posted and the program moves on.
  `Next`, `Prev`, `Play` of another program and `Stop` leave the part without
  waiting.

`ProgramLoop` changes in two places. `_play` builds
`PartLoad(part, paused=suspension.is_paused, start_ms=source.start_offset_ms(part))`
and `MpvProgramPlayer.play(load)` adds the per-file `start` option to
`loadfile` beside the existing `pause` option. `_finish` tests for a faulted
end first, before its `is_paused` guard, so that a faulted end under a hold
records its fault and does not load the part again. `_skip_unplayable` waits in
`_hold_while_paused` until playback is released, then posts
`PartUnplayable(part)` in place of the `Rotate` it posts now (section 7.6). It still goes through `_advance_after`, so the test
`source.cue is cue` stays in front of the signal: an end advances nothing once
its start of the part has been replaced. `_step` already idles mpv and waits on `channel.changed` when
`playing` is `None`, which is what `off` needs.

### 7.3 Every playback command in every state

A program that is not playing is off; its place is its `listening.json`.
`pause`, `resume`, `stop`, `next`, `prev`, `back`, `forward` and `flag`
carry no program: they act on the program that is playing, and are refused when no
program of the command's kind is playing. `shuffle`, `repeat` and `speed` set how the
kind is played, so they work whatever plays, and when nothing does.

| Command | `playing`, `paused` or `held` | `off` |
|---------|-------------------------------|-------|
| `play` with this program | `Resume` | `Play` at the saved place, or after it when `at_end` |
| `play` with another program | `Play` of the other program; this one stops and keeps its place | `Play` |
| `play` on a program with no finished part | refused | refused |
| `stop` | `Stop` | refused: nothing playing |
| `pause` | `Pause` | refused |
| `resume` | `Resume` | refused: use `play` |
| `next` | `Next` or `NextRefused` | refused |
| `prev` | `Prev` | refused |
| `back`, `forward` | `Skip10` | refused: nothing playing |
| `shuffle on\|off` | `SetShuffle` | `SetShuffle` |
| `repeat on\|off` | `SetRepeat` | `SetRepeat` |
| `speed <s>` | `SetSpeed` | `SetSpeed` |
| `flag` | `Skip(p, i)` of the part playing, then its remake starts (section 8.6); `SkipRefused` when the program has changed meanwhile; refused by `Creations.remake` when its remake is running or part `i` is not finished | refused |
| `vox status` | the kind, program, part, position, state, shuffle, repeat and speed | `off`, and music's shuffle, repeat and speed |

None of the rows touches a creation, and a creation of any kind may run
while any program plays.

### 7.4 Pauses and hold

`PlaybackSuspension` holds `user_paused`, `talkers` and `linger`. mpv is
paused when:

```text
user_paused ∨ talkers ≠ ∅ ∨ linger
```

The same expression holds for every kind: agent speech and a voice call hold
any program.

`SpeechYield` owns the timer and offers one context manager,
`speaking(talker)`, which performs `SpeechStarts` on entry and `SpeechStops`
on exit, whatever the exit. Agent speech reaches the speakers by three paths,
and each one is wrapped:

| Path | Where | Wrapped at |
|------|-------|-----------|
| A queued audio file | `PlaybackQueue._play_item` (`voxd/playback.py`) | around `play_audio`, for an item whose `kind` is `SPEECH` |
| A PCM stream | `PlaybackQueue.stream_pcm` | around the open stream, as `Talker.AGENT`, when `locked` is false. A stream opened with `locked=True` is a reply inside a voice call, which `hold_for_call` already wraps as `Talker.CALL` for its whole length, so it is not wrapped again. |
| Direct play, which bypasses the queue | `SynthesisPipeline._run_direct_play` (`voxd/synthesis.py`) | around `invocation.run`, inside the playback mutex |

`PlaybackItem` gains `kind: PlaybackKind` with members `SPEECH` and `CHIME`.
`SynthesizeHandler` and `play_handler` create `SPEECH` items. `ChimeHandler`
creates `CHIME` items, which are not wrapped. A voice call enters
`speaking(Talker.CALL)` for its whole length through
`ProgramService.hold_for_call`.

- A switch signal changes the active source, so whether mpv is paused is
  computed again from the expression above.
- `play` and `resume` during the pause are accepted and do not end it: the
  program stays silent until the pause passes, then plays.
- The pause follows the end of a voice call as it follows agent speech.

Invariants:

- **Y1.** While any of the three speech paths is open, mpv is paused.
- **Y2.** `user_paused ⇒` mpv is paused. No timer and no speech event changes
  `user_paused`.
- **Y3.** A `CHIME` changes no flag.
- **Y4.** The heartbeat does not move the position while playback is held.
- **Y5.** The timer is armed `⇔ linger`.
- **Y6.** Several utterances closer together than the pause produce one
  silence: each `SpeechStarts` clears `linger`.
- **Y7.** A part that the cursor moves to while a voice holds playback loads
  paused and plays when the pause ends.
- **Y8.** No command clears `linger`; only `DelayElapses` and `SpeechStarts`
  do.
- **Y9.** No voice, pause or hold changes a creation.

### 7.5 Heartbeat and the saved place

`PlaybackHeartbeat` is one task in the daemon lifespan beside `serve_control`
and `run_playback`.

- Every `HEARTBEAT_SECONDS = 10` while a part is loaded and mpv is not paused,
  it asks `Player.offset_ms()`, which `MpvProgramPlayer` answers with
  `get_property time-pos` through `MpvClient.request`, and builds
  `PlaybackPosition(part, offset_ms, duration_ms)`. The duration comes from
  the part's `PartEntry`.
- It also samples once at each of these moments: a pause of any kind, `Stop`,
  a switch away from the program, and daemon shutdown.
- Each sample goes to three places: the position in `PlaybackView`;
  `ChangeSignal.emit()`, which makes `MusicPlayer` redraw the progress bar;
  and `ListeningFile`.
- `PartEnds`, `Next`, `Prev` and `Skip` set the new cursor with offset 0 in
  memory, inside the writer, so both offsets are 0 after a cursor move. The
  heartbeat saves the place at its next sample; a crash within one heartbeat
  replays that part from its saved place. When `Skip` ends playback
  (`phase := off`, `at_end := true`) no heartbeat samples any more, so the
  place is written at once, as `Stop` writes it. A failed place write is
  logged and does not change the reply of the flag; the earlier saved place
  stands.

The saved offset is never ahead of what was heard. A crash or a daemon restart
replays at most one heartbeat. `NowPlaying` gains `offset_ms`, `duration_ms`
and `title`.

### 7.6 Lost or unplayable audio

A part can be in the manifest while its file is missing, is a symlink out of
the program directory, or will not decode.

- **Found when the cursor moves to it.** Before a part is loaded its file is
  checked to exist and to be contained in the program directory. A part that
  fails the check is treated as `AudioLost`.
- **Found while playing.** mpv ends the part with reason `error`, or
  `MpvProgramPlayer.play` refuses the path. `ProgramLoop` records the fault in
  `PlaybackHealth` as it does now and posts `PartUnplayable(part)`.
- **Found under a pause or a hold.** The fault is recorded and reported at
  once, and the cursor stays on the part. `PartUnplayable(part)` is posted when
  playback is released, unless the cursor has moved by then.
- **`AudioLost(i)`:** the fault goes to `PlaybackHealth`, as
  `ProgramLoop._skip_unplayable` records it now, `i` joins `heard` and
  `unplayable`, and the cursor moves on as `PartEnds` does, to a candidate
  (section 7.1). With repeat on, a part in `unplayable` is not picked again,
  so a lost sole part does not loop: when no candidate is left, playback ends
  with `phase := off`, `at_end := true`. The manifest is not written, and no
  creation is started. `vox status` reports the fault. The next `play` clears
  `unplayable` and tries the part again.

### 7.7 Daemon start and stop

- On shutdown the heartbeat saves one last sample.
- On start the catalog is scanned and no source is active. Every program is
  off at its saved place. Pause, talkers and the pause after speech are
  clear.
- Nothing plays until a client sends `program_play`. The program then plays
  from its saved place.
- What a restart does to a creation is section 8.5: it carries on. The two
  are independent.

### 7.8 Removal

`remove` always works. It cancels the program's creations, including a
`running` remake, and waits for their tasks to end. If the program is the one
playing or paused, playback then stops, as `stop` does. The last-played record
forgets it, and its directory and catalog entry are deleted. A provider request
already sent cannot be recalled: a part that finishes late finds no directory
and is dropped. Other programs keep playing and being made.

## 8. Creation

This section is about the creation model only. No creation depends on the
listener's place or on the playback state, and creation reads nothing from
playback. Any creation of any kind runs while any program plays, and
creations run in parallel with each other. The one thing creation hands
playback is a finished part's entry in the manifest.

### 8.1 A creation

A creation makes the parts of one program. It is started by `<kind> create`,
in one of two forms, or by `<kind> flag` as the remake of one part (section
8.6):

| Form | Parts in the creation |
|------|-----------------------|
| `<kind> create` with no `--program` | every part in the script, as parts 1, 2, ... of a new program of that kind: a twelve-track album, a whole book, one or more episodes |
| `<kind> create --program P` | every part in the script, as the parts after the last part of `P` that has a request: more chapters, later episodes, more tracks |
| `<kind> flag` | the flagged part, from the request in its metadata |

`CreationCommands` first makes the program directory when the program is new.
Then, in one critical section under the program's lock, it allocates the
creation's index range and writes the creation to `creations.json`, with the
indices of its parts and, for a new program, the program's identity. After
that it writes each part's request as `NNN.json`, and the creation starts at
once. Nothing is written to the manifest until a part is finished. A creation
therefore holds nothing that is not on disk, and can carry on after a
restart: recovery reads `creations.json`, not the manifest (section 8.5), and
tolerates a record whose `NNN.json` is absent, because the daemon stopped
between the two writes: that part fails with the reason that its request is
missing, and the creation goes on. A new program with no finished part is not
yet in the catalog; it appears there when its first part finishes, and its
title stays reserved while it has `creations.json` and no manifest.

A new creation never stops, trims, delays or replaces another one, whatever
program or kind that one is for. Two creations adding to the same program at
once take consecutive index ranges: each is given the indices after the last
one any creation of that program has been given, and the allocation and the
write of its record are one critical section, so two creations never take the
same range.

States:

```text
creation:  running ──▶ ended      (a remake: pending ──▶ running ──▶ ended)
part:      queued ──▶ making ──▶ finished   written to the catalog
                         └──▶ failed     after 3 attempts
```

| Operation | Precondition | Effect |
|-----------|--------------|--------|
| `Start` | every part request is accepted by the program's kind | The creation is `running` with every part `queued`, written to `creations.json`, and its task starts. |
| `PartStarts(i)` | `running`; `i` is the lowest-indexed queued part; fewer than `parts_at_once` parts are making | `i` is `making`, and its failed attempts are the count saved in `creations.json` for it, 0 when none. |
| `PartFinished(i)` | `i` is making and its audio is complete | The audio is renamed onto `NNN.mp3`; then the part's entry, with its title, duration, credits and the request from `NNN.json`, is added to the manifest, written from the manifest as read at that moment under the program's lock; then `i` is `finished` in `creations.json` and its credits are recorded in `spent`. |
| `AttemptFailed(i, reason)` | `i` is making, an attempt at it failed for any reason, and its failed attempts are fewer than 2 | The count of failed attempts of `i` rises by one and is written to `creations.json`; `last_error := reason`. A request is recorded in `dispatched` when sent; when it times out (it may have been accepted), its characters move to `abandoned_characters`. The part is tried again after a wait. Nothing is written to the manifest. |
| `PartFailed(i, reason)` | `i` is making, and an attempt at it failed with 2 failed attempts before it | `i` is `failed` with the reason. When that last attempt timed out, its request's characters move to `abandoned_characters`, as for `AttemptFailed`. The manifest is not written. |
| `End` | `running`; no part is queued or making | `ended`. The total is written. `<kind> show` lists the finished and failed parts. |
| `Restart` | the daemon starts and finds the creation `running` | Its task starts again, keeping its finished and failed parts and the saved failed attempts of every part. A part whose entry is already in the manifest is `finished`, whatever `creations.json` says. Each other part that was making is queued again with its saved count. Each request still in `dispatched` moves its characters to `abandoned_characters`; text not yet sent, and text of segments that were kept, adds nothing. A part found finished in the manifest has its `spent` read from the entry's credits, the one time the manifest is read for cost. |

Invariants:

- **C1.** A creation has at most `parts_at_once` parts making.
- **C2.** A creation starts its parts in ascending index order. They may
  finish in any order.
- **C3.** Each part of a creation is in exactly one of queued, making,
  finished and failed. The set of parts never grows.
- **C4.** A part has an entry in the manifest only after its audio file is
  complete on disk.
- **C5.** No creation's state depends on `listening.json`, on the active
  source, or on `PlaybackSuspension`.
- **C6.** Every failed attempt counts, whatever its cause, a permanent error
  included. A part is failed by its third failed attempt and by nothing else.
  The count is saved, so a restart does not reset it.
- **C7.** At most three attempts are made at one part. The budget counts
  attempts at making the part, not provider requests: one attempt sends a
  request for each segment of the part not already kept, and a failed request
  ends the attempt.
- **C8.** A failed part is not replaced and never appears in the catalog.
- **C9.** No creation is stopped, trimmed, delayed or replaced by another
  creation or by playback.
- **C10.** No two creations that may still write the same part index of one
  program hold it. An ended creation does not, and neither does the original
  creation of a part that a remake now owns (section 8.6).
- **C11.** At most one remake of a part index is `running`, and at most one
  is `pending`. A `pending` remake record has no effect: nothing has been
  withdrawn from the manifest and nothing is billed for it. A flag reuses a
  `pending` record for the same entry, closes the record of a published
  replacement whose completion is not yet written before it writes a new one,
  and is refused while a `running` remake of the part exists without an
  entry. Restore resumes `running` records, and a `pending` record only when
  its entry is already withdrawn; it discards the others and closes such a
  replacement record first.

### 8.2 Running creations

`Creations` holds the running creations. Each runs in its own task, so
creations run in parallel, as many as are started, with no queue and no
order between them, whatever their programs and kinds.

```python
class PartTask(Protocol):
    @property
    def index(self) -> int: ...
    @property
    def target(self) -> Path: ...
    async def run(self) -> PartResult: ...  # raises the two Producer errors


class PartSource(Protocol):
    def part_for(self, index: int) -> PartTask: ...
```

`MusicPartTask.run()` calls `MusicProducer.produce` with the track's stored
request. `SpokenPartTask.run()` reads `NNN.json`, builds a
`PartOrder(index, request, profile, tags)` and calls
`SpeechProducer.produce(order, target)`. `CreationRunner` runs one creation
and knows neither:

1. Start the queued parts in ascending index order, keeping at most
   `parts_at_once` making. For each, ask the program's `PartSource` for the
   `PartTask` and run it through `InflightGeneration`.
2. On success, rename the finished audio onto `NNN.mp3`, write the part's
   entry to the manifest, then the record, then let the part source discard
   what it kept for a retry. A crash between the manifest write and the record
   is repaired by the restore rule of section 8.5.
3. On `ProducerBadInputError`, `ProducerTransientError` or
   `ProducerTimeoutError`, count the attempt and write the count to the
   record; below three, wait and try the same part again, the wait doubling
   from 2 seconds to a cap of 60 seconds; at three, fail the part. A
   `ProducerTimeoutError` also moves its request's characters to
   `abandoned_characters` (section 8.4).
4. When no part is queued or making, `End`.

`parts_at_once` is read from `DaemonSettings` when a part starts. It bounds
the parts of one creation making at once; creations do not share it.

**The attempt rule**, one for every creation: every failed attempt at a part
counts, whatever the error, a refusal or a permanent error included. The
third failed attempt fails the part with the reason of the last. The creation
goes on to every part it was given. A provider outage
therefore fails the parts it meets, each after three attempts.

### 8.3 The speech producer

`SpeechProducer.produce(order, target)` is the same for every book and
podcast:

1. `SpeechRoute.for_request(order.request)` gives the engine and the
   `SegmentRule` from the distinct voices in the part's request. One voice
   gives `ElevenLabsNarrationProvider` and `SegmentRule.at_sentences(limit)`.
   Two or more give `ElevenLabsDialogueProvider` and
   `SegmentRule.at_inputs(limit)`. A `DialogueRequest` whose inputs all have
   one voice is voiced as one text-to-speech request of their text, joined
   with paragraph breaks. Nothing else about the program is consulted.
2. `order.segments(rule)` cuts the request. `at_sentences` returns one
   segment when the text is within the limit, and otherwise cuts it at
   sentence ends into segments within the limit. `at_inputs` cuts between
   inputs into segments of at most the limit, and cuts an input that is
   longer than the limit at sentence ends into consecutive inputs for the
   same voice. A sentence longer than the limit is cut at the last word break
   before the limit.
3. For each segment not already in `SegmentStore`, it calls
   `engine.voice(segment, path)` and keeps the `SpeechReceipt` beside the
   segment.
4. It joins the segments in order with `MP3Assembly` (`_audio.py`). One
   segment needs no join.
5. It writes the audio to a temporary file in the program directory, tags it
   with `write_tags` from its `PartTags`, and returns the `Part`, the probed
   duration and the sum of every segment's receipt, including the receipts
   read back with segments kept from an earlier attempt. `CreationRunner` renames it onto `NNN.mp3`
   and deletes `NNN.segments/<creation>/` after the manifest write.

A failure in step 3 leaves the finished segments and their receipts on disk,
and the next attempt starts at the first missing one. Attempts are counted
per part, not per request: the attempt that fails ends at its failed request,
and the next attempt sends requests only for the segments still missing.

`SpeechEngine.voice(segment, target)` takes a segment that carries the
request body to send: for text-to-speech the voice id and the body `text`,
`model_id` and `language_code`; for text-to-dialogue the body `inputs`,
`model_id` and `language_code`, with the program's defaults filled in.

| Engine | Used when | Request |
|--------|-----------|---------|
| `ElevenLabsNarrationProvider` | the part has one voice | `POST /v1/text-to-speech/{voice_id}` with the segment's text |
| `ElevenLabsDialogueProvider` | the part has two or more voices | `POST /v1/text-to-dialogue` with the segment's inputs |

Both go through `ElevenLabsClient.call`, so every failure is already
translated to the provider error classes. Both read the `request-id` and
`character-cost` response headers into the receipt. The spike read those
headers from the HTTP response; the SDK call that exposes them is not
verified.

| Constant | Value | Applies to | Evidence |
|----------|-------|------------|----------|
| Text-to-speech limit per request | 10,000 characters | a part with one voice | None. The spike proved one request of 3,096 characters. ElevenLabs documents 10,000 on one page and 100,000 on another. |
| Text-to-dialogue limit per request | 2,000 characters | a part with two or more voices | The ElevenLabs recommendation quoted in the PR/FAQ. |

Both are arguments of `SegmentRule` in `SpeechRoute`. A part longer than its
limit is split, never refused.

`GenerationFault` sorts every provider error, for music and for speech, into
three kinds. Permanent: a `ProviderStatusError` whose `is_permanent` is true,
and any member of `PERMANENT_ERRORS`; it raises `ProducerBadInputError`. A
refusal: a `ProviderStatusError` that is not permanent, such as a 429 or a
5xx, and a `ProviderTransportError` raised before the request was sent; it
raises `ProducerTransientError`. A timeout: `TimeoutError`, and a
`ProviderTransportError` raised after the request was sent; it raises
`ProducerTimeoutError`, a subclass of `ProducerTransientError`. An unexpected
exception is logged at ERROR and treated as permanent. Permanent errors,
refusals and timeouts all count as failed attempts (section 8.2); a timeout
differs from the others only in that its
characters are added to `abandoned_characters`, since that request may be
charged. Whether `ProviderTransportError` carries enough to tell "before the
request was sent" from "after" is not verified; where it does not, the error
is sorted as a timeout, so its characters are recorded.

### 8.4 Cost

A creation spends for every part it was given. There is no estimate, no
confirmation and no credit guard: `<kind> create` starts the creation.

- **Each part's cost is stored once.** The receipts of its segments are
  summed into `credits` on the `PartEntry`. A segment kept from an earlier
  attempt brings its receipt with it, so a retry or a restart does not lose
  what was already paid.
- **A creation's total is derived, then written once.** While it runs, its
  cost is the sum of the `spent` it recorded for the parts it finished plus
  the receipts of the kept segments of its parts making and of its parts that
  failed: a chapter
  whose last segment exhausted its attempts still counts the segments that
  were paid for. When it ends, that total is written to `creations.json`.
- **A request that never returns a receipt** is counted in characters. A
  request that timed out, or that was in flight at a shutdown, may still be
  charged; its characters go to `abandoned_characters`, and `<kind> show`
  reports them as spend of unknown size. They are accounted per dispatched
  request, not by the state of the part: a request is recorded in `dispatched`
  when it is sent and cleared when it completes, so a restart during a retry
  wait, or before a segment was sent, adds nothing, and the last timeout of a
  part that then fails is counted.
- **Playback does not affect spending.** `stop` and `pause` do not stop a
  creation.
- **Playing is free.** Playing a finished part makes no request.

### 8.5 Daemon start and stop

- On shutdown every creation's task is cancelled. The requests in flight are
  abandoned and their parts have no manifest entry. Finished segments stay in
  `NNN.segments/<creation>/`. `creations.json` still says `running`.
- On start `Creations.restore()` reads every program directory's
  `creations.json`, not the manifest, so a new program with no finished part
  is recovered, its title is reserved again in the name registry
  (`NameReservations`) so that no later `create` takes it, and starts again
  every creation that is `running`. Each skips
  the parts it already finished. A part whose entry is already in the manifest
  counts as finished whatever the record says, so a track published just
  before a crash is not made or paid for again. The exception is a remake
  creation, which restore reads by its state and the entry's `made_by`:
  `running` with an entry whose `made_by` differs from `remake.replaces` means
  the entry is the finished replacement: the part counts as finished, and the
  record is closed (`ended`) before anything else is done for that part, so
  published audio is not withdrawn or paid for again and two running remakes
  of one index cannot exist; `running` with an entry whose `made_by` equals `remake.replaces` is treated
  as `pending`: restore withdraws the entry and resumes the remake; `running`
  with no entry is resumed;
  `pending` with its original still in the manifest, or with a different
  entry, is discarded, since nothing was withdrawn or billed; `pending` with
  no entry, the case of a crash after the withdrawal and before the record was
  made `running`, is made `running` and resumed, since the part is already out
  of the catalog. A part that was making resumes
  with the failed attempts saved for it, not a fresh three. Nothing has to be
  playing and nobody has to ask.
- **A crash between the manifest entry and the record.** The entry is in the
  manifest and `creations.json` still says the part is making. Restore counts
  the part finished, writes that to the record and deletes its segments
  directory. No request is made.
- **A crash between a part's audio and its manifest entry.** The audio is
  complete and the manifest has no entry for the part. For a part made in
  segments, the segments and their receipts are still on disk, because they
  are deleted only after the manifest write; the creation joins them again
  and makes no request. For a part made by one request with nothing kept, a
  music track, that one part is generated again and paid for again. That is
  the whole cost of a crash in that window.

### 8.6 Flag and remake

`<kind> flag [<index>]` marks a part defective: the index the listener saw, by
default the part playing. `FlagCommand` reads the program `p` playing and the
index `i` (given, else the cursor's), and posts one signal, `FlagPart(p, i)`,
with `ControlChannel.request`. A retry after playback has moved on, as after
the error reply of the double fault below, names the same index and so targets
the same part, not the new current one. The writer applies it as one
step (section 7.2). Both fallible writes happen before anything moves, and a
failed flag changes nothing that has an effect. The remake record has two
states: `pending` (written, entry not yet withdrawn, no task started) and
`running` (entry withdrawn, task started).

1. The writer checks that the program playing is `p`. When a switch or a stop
   changed that first, nothing is written, withdrawn or remade and the caller
   is told to send `flag` again (`SkipRefused`). If the cursor is on `i`, it
   then computes the next pick from the finished parts without `i`, less
   `unplayable`, before anything is withdrawn, so that `Skip` needs no read
   after the withdrawal. If the cursor has moved off `i` meanwhile, there is
   no pick and no `Skip`; the flag withdraws and remakes `i` all the same.
2. `Creations.remake(p, i)` reads the part's entry and its `made_by`, then
   looks for a remake record of `i`. The refusal below is a check in
   `Creations.remake`, not a playback operation:
   - none: go on to the next step;
   - `running`, and the entry's `made_by` differs from its `replaces`: the entry
     is a published replacement whose completion record was not written. The
     record is closed first, as `ended` with its `spent` from the entry, as
     restore would; then go on;
   - `running`, and the part has no entry: the command is refused with the
     reason that a remake is running (the part is not playing, so this is a
     safeguard);
   - `pending`, and `replaces` equals the entry's `made_by`: a retry of an
     earlier flag that failed. That record is reused, and no second one is
     written;
   - `pending`, and the part has no entry: the earlier flag withdrew the entry
     and failed to make the record `running`. The record is promoted to
     `running` and the flag goes on to step 4;
   - `pending`, and `replaces` differs from an entry that exists: stale. It is
     discarded; then go on.
3. Unless a record was reused, it writes `creations.json` once, under the
   program's lock: the replacement creation as `pending`, with
   `remake.replaces` set to the entry's `made_by`, and, in the same write, the
   part `i` marked `finished` in its original creation with its `spent` taken
   from the entry's credits, if that creation's record still says the part is
   making. The part is thereby finished in the original creation before the
   entry is withdrawn, so no crash between the withdrawal and the original's
   own `finished` write can make the original make the part again or bill it
   twice. It then withdraws the entry with `ProgramLedger.withdraw_part`. In
   the same step as the acknowledgement that the withdrawal is complete it
   makes the record `running`. If any of these raises before the entry is
   withdrawn, the command returns an error reply and nothing has moved: the
   cursor is unchanged and the task has not started. A `pending` record has no
   effect, so a failed flag leaves the catalog and playback as they were. If
   the withdrawal succeeded and the promotion to `running` failed, the entry
   is put back (the same entry, written again) before the reply, and nothing
   has moved. If that put-back also fails, the entry stays withdrawn with a
   `pending` record: the double fault, the one case in which a failed flag has
   an effect. The reply is an error that carries the part index and says the
   part is already withdrawn, so it does not promise that nothing moved, and
   the caller retries with `flag <index>`. `Skip` still runs when the cursor is
   on the part, since the entry is withdrawn and the cursor must leave it, and
   the daemon does
   not wait for a restart: it retries the promotion to `running` under the
   attempt rule (section 8.2), three attempts like any other, and starts the
   remake's task once one succeeds. If all three fail, the record is written
   durably as `ended` with part `i` in `failed` and the reason, so restore does
   not resume it and `<kind> show` lists the same failed part. Like any
   failed part it stays out of the catalog and is not replaced (C8). If even that write fails, the record stays
   `pending` with no entry, and restore, which agrees with `show`, treats the
   part as owed and resumes it.
4. When the cursor is on `i`, playback's `Skip(p, i)` moves it off part `i` to
   the pick computed in step 1, or ends playback when it was none. It is an
   in-memory change and cannot fail; the heartbeat saves the place, and when it
   ends playback the place is written at once because no heartbeat follows. It
   runs whenever the entry is withdrawn at the end of step 3, whether or not
   the reply is an error.
5. The remake's task starts, whether or not the reply is an error, and
   `FlagCommand` replies. From the withdrawal the part is not among the
   finished parts, so playback never sees it again.

What each step means after a restart and when it fails while the daemon stays
up:

| Step | Daemon restarts just after it | It fails while the daemon is up |
|------|-------------------------------|---------------------------------|
| Close of a published replacement's `running` record | The record may still be `running`; restore closes it first, so two running remakes of one index cannot exist. | Error reply. Nothing moved; the retry closes it. |
| `creations.json` written: the remake `pending`, the original part `finished` | Restore finds the original still in the manifest and discards the `pending` record: nothing was withdrawn or billed. The original creation's part is `finished`, which is true. | Error reply. Nothing moved; the record, if written, has no effect and the retry reuses it. |
| Withdrawal of the original's entry | The record is `pending` with no entry: restore makes it `running` and resumes it. The original creation does not make the part again, since its record says `finished`. | Error reply. Nothing moved; the entry is kept and the `pending` record is reused by the retry. |
| `pending` becomes `running`, with the withdrawal's acknowledgement | Restore resumes the `running` record. | The entry is put back, then an error reply; nothing moved. In the double fault `Skip` runs, the reply carries the part index and says the part is already withdrawn, the promotion is retried up to three attempts, and the task starts when one succeeds; after three failures the record is written `ended` with the part `failed`, so restore and `show` agree. |
| `Skip(p, i)` | Not a write: the heartbeat saves the place as for any cursor move, and when `Skip` ends playback the place is written at once. | Cannot fail; a failed place write is logged and the earlier place stands. |
| Replacement finished: entry added to the manifest | The entry's `made_by` differs from `replaces`: restore counts the part finished, closes the record, records `spent` from the entry and makes no request. | The attempt fails and counts under the attempt rule (section 8.2). The original stays withdrawn. |
| Record updated to `ended`, with `spent` | As the line above. | The part is already playable and counts as finished; the record is closed by the next flag of that part or by restore, before either acts. |

The remake is a creation like any other, of one part, under the same
attempt rule (section 8.2). Its audio is written to a temporary file and
renamed onto `NNN.mp3` when finished, and the part's entry, with the same
request, including the length a music track was made with, is added to the
manifest again: the part is back. If every attempt
fails, the part stays out of the manifest; `<kind> show` lists it as failed
with the reason. A part whose remake is running cannot be flagged again: it
is not playing, because it is not among the finished parts, and a flag of it
is refused by `Creations.remake`.

The remake reads nothing from playback, and playback learns of the remake
only by reading the manifest at its next pick.

## 9. Daemon commands

Every command is one WebSocket message type handled in `voxd`. A client
command for a kind sends the daemon command with the kind as a field; the
daemon commands are named for the code's terms. Clients send requests and
print replies; they hold no state about a program and make no choice for it.
A playback command never creates, changes or reads a creation; a creation
command never starts, changes or reads playback. `program_flag` acts on both,
each through its own model, as one step in the playback writer: playback
creation records the remake and withdraws the part, then playback skips off it.

**Message size.** `program_create` carries a whole script in one message, and
a whole-book script is larger than the 256 KiB the daemon accepts today
(`_WS_MAX_FRAME_BYTES`). The cap is 16 MiB. Every other command sends a small
message and is unaffected in practice. A script over the cap is refused before
any file is written.

| Wire type | Payload | Reply | Effect |
|-----------|---------|-------|--------|
| `program_create` | `kind`, `parts` (a list of part requests), optional `program`, `title`, `vibe`, `model_id`, `language_code` | the program id and the creation id | Section 8.1. Without `program`, creates the program with `title`, with `model_id` and `language_code` as its `SpokenProfile`, and with `vibe` as its `vibe` tag. A part request the kind does not accept refuses the whole command, naming the part. |
| `program_play` | `kind`, `program` | acknowledgement | Section 7.3: `Play`, or `Resume` when the program is the one playing. |
| `program_pause` | `kind` | acknowledgement or refusal | `Pause`. Refused unless a program of that kind is playing. |
| `program_resume` | `kind` | acknowledgement or refusal | `Resume`, under the same refusal. |
| `program_stop` | `kind` | acknowledgement or refusal | `Stop`, under the same refusal. The heartbeat saves the place first. |
| `program_next` | `kind` | acknowledgement or refusal | `Next` or `NextRefused`, through `ControlChannel.request`, under the same refusal. |
| `program_prev` | `kind` | acknowledgement or refusal | `Prev`, under the same refusal. |
| `program_back`, `program_forward` | none | acknowledgement or refusal | `Skip10`. Refused when nothing plays, while the audio player is not ready, and on a part that cannot be played. |
| `program_settings` | `kind`, any of `shuffle`, `repeat`, `speed` | `kind`, `shuffle`, `repeat`, `speed` and `warning` | `SetShuffle`, `SetRepeat`, `SetSpeed`. With none of the three it only reports. Never refused because nothing plays. `warning` says that a restart may undo the change when it could not be saved. |
| `program_flag` | `kind`, optional `index` (default: the part playing) | acknowledgement or refusal | Section 8.6: the remake is recorded and the part leaves the manifest, then playback skips off the part playing (to the next part, or to the end when there is none), as one step; an error reply when a write fails before the withdrawal, with nothing moved and nothing in effect; after the withdrawal, an error reply that carries the part index and says it is already withdrawn, and a retry with that `index` targets the same part. Under the same refusal; also refused when the program playing has changed, or when a remake of the part is running or the part is not finished. When the cursor has moved off the part, it is still withdrawn and remade, with no skip. Acknowledged when the remake has started. |
| `program_list` | `kind` | a row per program of that kind | Each row carries the id, title, the count of finished parts, the credits of those parts, whether a creation for it is running, and the saved part. |
| `program_show` | `kind`, `program` | a `ProgramView` | The title, finished parts, saved place, and a `CreationView` for each running creation: each part queued, making with its attempts, finished, or failed with its reason. For an ended creation it lists each of its failed parts that is still not finished, with the reason from `creations.json`; a flagged part whose remake failed is listed that way. A program with no finished part is named by its id. |
| `program_get` | `kind`, `program` | the export manifest: the program's finished parts, the file name and size of each, and any part missing | The existing music `get` path (`AlbumContents`, `AlbumExportReader`, `ExportManifest`). The audio is not in this reply: the client fetches each part's file with a separate `fetch` message, as the music export does today, and writes it into the folder it names, wherever the daemon runs. Same for every kind. |
| `program_remove` | `kind`, `program` | acknowledgement | Deletes the program, its place and its creation record. Ends its creations and stops it first (section 7.8). |
| `status` | none | the existing status, with a `PlaybackView` | Reports what is playing: the state, the kind, the program, the part, the position, shuffle, repeat and speed. |
| `catalog_usage` | none | count and bytes per kind | For `vox doctor`. |

A program named in a command must be of the command's kind; a program of
another kind, and a name that matches no program, are refusals. A refusal
exits non-zero and says why.

## 10. Clients

### 10.1 The command map

This follows the punt-kit standards. The CLI is `vox <noun> <verb>` (CLI-2).
Each `mic` tool is `<kind>_<verb>`, with the same nouns and verbs. Every tool
has a matching slash command. There are no aliases (CLI-3). The nouns are
the three kinds, `music`, `book` and `podcast`, and every verb exists for all
three. "Program" and "creation" are the code's terms for the domain; they are
not command nouns.

Creation:

| CLI | Does | Exit 0 means |
|-----|------|--------------|
| `vox <kind> create [--program P] [--title T]` | Starts a creation, with the script on standard input. With no `--program`, makes a new program; with `--program`, adds parts to it. | accepted: returns the program id |

Progress, including failed parts and why each failed, appears in
`vox <kind> show`.

Playback. Pause, next and the rest act on the program that is playing. A
command naming a kind that is not playing is refused, except `shuffle`, `repeat`
and `speed`, which set how that kind is played.

| CLI | Does | Exit 0 means |
|-----|------|--------------|
| `vox <kind> play <program>` | Plays the program from its saved place, with the shuffle, repeat and speed chosen for the kind. Refused when the program has no finished part. | accepted: the daemon took the request. The reply says `held` when a voice call or the pause after agent speech holds playback, so no audio has started yet; it plays when the hold ends |
| `vox <kind> pause` | Holds in place. | performed |
| `vox <kind> resume` | Continues in place. | performed |
| `vox <kind> stop` | Turns playback off. The program keeps its place. | performed |
| `vox <kind> next` | Moves to the next part. Refused when there is no next part. | performed |
| `vox <kind> prev` | Moves back one part. | performed |
| `vox <kind> back` | Moves back 10 seconds within the part. | performed |
| `vox <kind> forward` | Moves forward 10 seconds within the part. | performed |
| `vox <kind> shuffle [on\|off]` | Turns shuffle on or off for the kind, also while nothing plays. Without an argument it reports the setting. | performed |
| `vox <kind> repeat [on\|off]` | The same for repeat. | performed |
| `vox <kind> speed [<speed>]` | The same for the speed, 1.00 to 1.50 in steps of 0.05. | performed |
| `vox <kind> flag [<index>]` | Marks a part defective, the index the listener saw, by default the part playing: its remake is recorded and the part leaves the catalog's finished parts, then playback skips to the next part, or ends when there is none, and the remake starts from the request in its metadata. Refused when the program is no longer playing, its remake is running or the part is not finished; an error, with nothing changed, when a write fails before the withdrawal (a `pending` remake record has no effect); after the withdrawal, an error that carries the index and says the part is already withdrawn. | accepted: the remake has started, not finished |

`vox status` reports what is playing.

Catalog:

| CLI | Does | Exit 0 means |
|-----|------|--------------|
| `vox <kind> list` | Lists the programs of that kind. | performed |
| `vox <kind> show <program>` | Shows the title, finished parts, saved place, the progress of any running creation, and the failed parts of ended creations with their reasons. | performed |
| `vox <kind> get <program> <dir>` | Copies the finished parts into a folder on the caller's machine, wherever the daemon runs. | performed: files written |
| `vox <kind> remove <program>` | Deletes the program, first ending its creations and stopping it if it plays. | performed |

Rules for every command:

- Every command takes `--json` and writes one JSON value, an object with
  `error` on failure (CLI-11).
- `--verbose`/`-v` and `--quiet`/`-q` are accepted before or after the command
  path with the same effect, and are mutually exclusive. Quiet does not
  suppress a requested JSON result (CLI-12).
- A refusal exits non-zero and says why.
- Commands run against the selected daemon (CLI-14, CLI-16): `--remote <url>`,
  else the environment variable `VOX_REMOTE`, else the local daemon. The flag
  takes precedence over the variable, and both override a saved default and
  local discovery. `get` writes on the caller's machine.
- The transport is unchanged. A remote selection uses the daemon's existing
  WebSocket connection, which carries the same trust for every command; this
  design adds no transport and no trust of its own. The credential for an
  explicit target (`--remote` or `VOX_REMOTE`) is read only from that
  target's own configured credential and is never replaced by the local
  `serve.token`; a target with no credential of its own fails the command
  (CLI-15). `vox status` follows the same rule.
- "Exit 0 means" in each table is the success contract CLI-18 requires.
- A program is named by id or title; the daemon resolves it.
- A part request names voices by ElevenLabs voice id. The `mic` tools and the
  CLI accept a vox voice name in a `voice_id` field and resolve it to its id
  with `ElevenLabsProvider.resolve_voice` before sending, as voice names are
  resolved now.
- The `mic` server passes the session mood as `vibe` on `<kind>_create`.
- `plugin/hooks/suppress-output.sh` formats tool output by tool name; it has
  a case for each of the three kinds.

`KindCli` (`cli_kind.py`) is one Typer group, built once per kind with its
`Format`. `KindTools` (`server_kind_tools.py`) registers the fourteen tools
of one kind, built once per kind. Both call `ProgramGateway`, whose methods
send the daemon commands of section 9 with the kind.

### 10.2 Command syntax

This is the command map submitted for Jim's approval under CLI-4. No change
to the code's commands is made before that approval. `[x]` is optional,
`a | b` is a choice, and `<x>` is an operand.

```text
command    ::= "vox" { global } kind verb { global }
kind       ::= "music" | "book" | "podcast"
verb       ::= create | play | control | list | show | get | remove

create     ::= "create" [ "--program" <program> ] [ "--title" <title> ]
               ; script on stdin
play       ::= "play" <program>
control    ::= "pause" | "resume" | "stop" | "next" | "prev"
             | "back" | "forward"
             | "shuffle" [ "on" | "off" ] | "repeat" [ "on" | "off" ]
             | "speed" [ <speed> ]
             | "flag" [ <index> ]
list       ::= "list"
show       ::= "show" <program>
get        ::= "get" <program> <dir>
remove     ::= "remove" <program>

global     ::= "--json" | "--remote" <url>
             | "--verbose" | "-v" | "--quiet" | "-q"
                ; before or after the command path, same effect (CLI-12);
                ; --verbose and --quiet are mutually exclusive;
                ; VOX_REMOTE is the environment form of --remote, and the
                ; flag wins over it (CLI-14)

program    ::= program id or title
script     ::= JSON list of part, each the body of its ElevenLabs request:
               music request | text-to-speech request | text-to-dialogue inputs
```

```text
MCP tool   ::= kind "_" verb-name        ; e.g. music_create, book_next
verb-name  ::= "create" | "play" | "pause" | "resume" | "stop"
             | "next" | "prev" | "back" | "forward"
             | "shuffle" | "repeat" | "speed" | "flag"
             | "list" | "show" | "get" | "remove"
slash      ::= "/vox:" kind verb-name [operands]
```

This map lists the program commands only. Every other command (`enable`,
`disable`, `say`, `doctor` and the rest) is unchanged, and so are
the global flags it already takes. `vox status` reports what is playing, and
also takes `--remote` and `VOX_REMOTE` with the selection rules of section
10.1, so that it asks the same daemon the program commands do (CLI-16). The
commands of today's `vox music` group that are not in this map are removed
(section 11); no alias is kept for them (CLI-3).

### 10.3 The script on standard input

`vox <kind> create` reads one JSON list of parts on standard input, parsed by
`PartList`. Each part is the body of the ElevenLabs request that makes it,
with a `title` (section 6.3):

```bash
cat book.json | vox book create --title "The Cron Job Did It"
vox book show "The Cron Job Did It"
vox book play "The Cron Job Did It"
vox book get "The Cron Job Did It" ~/Books/cron
```

```json
[
  {"title": "Opening", "voice_id": "XrExE9yKIg1WjnnlVkGX",
   "text": "It was raining in the billing service."},
  {"title": "The Interview", "inputs": [
    {"text": "It was raining in the billing service.", "voice_id": "XrExE9yKIg1WjnnlVkGX"},
    {"text": "Who ran the job at midnight?", "voice_id": "JBFqnCBsd6RMkjVDRZzb"}
  ]}
]
```

A music album is twelve music requests, each with its prompt. The command
line has no language model: the script is finished before it arrives.

### 10.4 Slash commands

A slash command is how the person asks the agent. It mirrors the CLI, with
one difference for `create`: the person gives a description in plain words,
and the agent writes the script (the ElevenLabs request bodies) by
following the kind's skill and calls `<kind>_create`. Every other verb passes straight through to its `mic` tool.

```text
/vox:music   create <description>
/vox:book    create <description>
/vox:podcast create <description>
/vox:podcast create --program <program> <description>   ; add parts

/vox:<kind> play <program>
/vox:<kind> pause | resume | stop | next | prev | back | forward
/vox:<kind> shuffle [on|off]
/vox:<kind> repeat [on|off]
/vox:<kind> speed [<speed>]
/vox:<kind> flag [<index>]
/vox:<kind> list
/vox:<kind> show <program>
/vox:<kind> get <program> <dir>
/vox:<kind> remove <program>
```

The slash command files, `plugin/commands/music.md`, `book.md` and
`podcast.md`, route the verb. How to write a script is in the skills, one
per kind, shipped in `plugin/skills/`. One per kind is the starting set, not
a limit:

- `plugin/skills/music/SKILL.md`: a base prompt and a variation for each of
  twelve tracks, within the genre, naming no artist or work.
- `plugin/skills/book/SKILL.md`: chapters that follow one another, narrated
  with one voice or performed with a cast; narration-only chapters as
  text-to-speech, chapters with dialogue as text-to-dialogue inputs.
- `plugin/skills/podcast/SKILL.md`: two or more hosts in conversation, with a
  recap.

All prompt text lives in Markdown template files next to the skills, in each
skill's `templates/` directory, one template per style, chosen by name: the music
skill picks `templates/lo-fi.md` for "calm lo-fi", for example. No prompt
text lives in vox's code. The agent is the only writer of scripts; vox runs
no language model.

For every kind the skill tells the agent to read the session mood first, to look
facts up before writing factual material, and to build each part as the
ElevenLabs request. The person may supply the text, the agent may write it,
or both. It then tells the person that `play` plays the program once its
first part is finished, and that `show` shows how far the creation has got.

### 10.5 Scenarios

**Music while you work.**

```text
you    /vox:music create calm lo-fi for deep focus, mostly piano
agent  writes 12 track prompts, calls music_create  →  program "Quiet Hours"
       (3 tracks are made at a time; each is saved when finished)
you    /vox:music shuffle on     kept for all music until changed
       /vox:music repeat on
       /vox:music play quiet-hours
vox    plays a random finished track; each later pick is from the tracks
       finished by then, so the album fills in as you listen
you    /vox:music next      skips to another finished track
```

**An audiobook with a cast.**

```text
you    /vox:book create docs/novel.md, chapters 1–10. Narrator: a warm
       baritone. Mara and Teo speak in their own voices.
agent  writes 10 chapters: narration-only chapters as text-to-speech,
       chapters with dialogue as text-to-dialogue inputs; calls book_create
you    /vox:book show novel        →  chapters 1–2 finished, 3–5 being made
you    /vox:book play novel        plays chapter 1, then 2
vox    after chapter 2 (the last finished one) playback stops; place kept
you    later: /vox:book play novel  resumes at chapter 3, now finished
```

**A podcast made while music plays.**

```text
       Quiet Hours is playing
you    /vox:podcast create a 15-minute two-host episode on this week's PRs
agent  writes the dialogue, calls podcast_create  →  program "Week in Vox"
       the music plays on; neither one knows about the other
you    /vox:podcast show week-in-vox   →  episode 1 finished
you    /vox:music stop
you    /vox:podcast play week-in-vox
```

**The next episode.**

```text
you    /vox:podcast create --program week-in-vox next week's episode
agent  calls podcast_create with --program  →  episode 2 is added when finished
you    /vox:podcast play week-in-vox   resumes at the saved place
```

**The mood changes.**

```text
agent  the session turns tense; calls music_create for a new album
       "Steady Hands"; Quiet Hours keeps playing and keeps being made
agent  once music_show reports a finished track:
       music_play steady-hands
```

**A part fails.**

```text
vox    chapter 7 fails 3 times; it never appears in the catalog
you    /vox:book show novel  →  chapter 7 failed: <reason from ElevenLabs>
vox    playback goes from chapter 6 to chapter 8; chapter 7 was never there
```

### 10.6 Lux player

`MusicPlayer` lists every program in the catalog. `AlbumTable` shows a kind
label, the count of finished parts, a mark while a creation for it is
running, and the saved part. Opening a program lists its finished parts with
title and a mark for parts listened to the end. `NowPlayingBlock` has a third
fixed element, a progress bar drawn from `PlaybackPosition.fraction`, and
shows the part title, the playback state, shuffle, repeat and the speed. It is
patched on every heartbeat through the `ChangeSignal` path; `CreationRunner`
emits the same signal when a part is finished, so the table redraws. The
signal redraws the display only; no playback source listens to it.
`TransportRow` sends the pause, resume, next, prev, back, forward, shuffle, repeat and speed
commands for the kind that is playing. The play button sends `program_play`
with the program's kind and id.

### 10.7 Doctor

`vox doctor` has `CatalogCheck`, which calls `catalog_usage` and prints the
program count and size on disk for each kind.

## 11. What the design removes

No alias, re-export or second code path is kept for anything in this table.

| Removed | Replaced by |
|---------|-------------|
| The class `Program`, `ProgramState`, `StateInvariants`, `Activation`, `RetryMachine` | `ProgramPlayback` for where the listener is; `Creation` and `CreationRunner` for how far creation has got (section 5.3) |
| The six members of `Mode` (`off`, `generating_first`, `playing_filling`, `playing_rotating`, `retrying`, `failed`); `GenerationStatus` | The four playback states `off`, `playing`, `paused`, `held`; `CreationView` |
| `Filler`, `FillPlan`, `FillPlanSource`, `FillRecorder`, `FillReconciler`, `Fill`; `Produced`, `PermanentFailure`, `TransientFailure`, `RecoveringFillOutcome`, `FreshFillOutcome` | `Creations`, `CreationRunner`, `PartSource`, `InflightGeneration`. Nothing tells playback that a part was made: it reads the manifest |
| `PlaybackSource.wants_generation` | Nothing: no source generates |
| `SelectionPlayback`, `Selection`, `SelectedPart`, `SwitchSelection`, `ActiveSelection`, and playback across several albums or a tag query | `ProgramPlayback` for every kind, one program at a time |
| `TurnOn`, `VibeStyleChange`, `SwitchProgram`, `PlayPart`, `StartFromDisk`, `ActiveProgram`; `OnHandler` and the wire type `program_on` | `music_create`; `SwitchPlayback`, `ActivePlayback` |
| `MusicLibrary` with `produce`, `_materialise` and `new` | `CreationCommands` and a creation through `MusicParts` |
| `PromptSet`, `PromptFingerprint`, `AlbumBinder`, the manifest's `prompt_fingerprint` | Twelve music requests on standard input; `--program` names the album to add to |
| The `music` verbs `on`, `new` and `status`, and the one `mic:music` tool that takes a `subcommand`; `MusicTool`, `MusicCli`, `MusicArgs`, `MusicMarquee`, `CatalogVerbs`, `CatalogGateway`, `MusicNewVerb`; the wire types `program_select`, `program_status`, `music_on`, `music_new`, `music_manifest`, `music_remove` | The verbs of each kind in section 10.1: `KindCli`, `KindTools` and `ProgramGateway`; the wire types of section 9 |
| `/music` | `/vox:music`, `/vox:book`, `/vox:podcast` |
| `MusicHint` and the vibe reply's `music_hint` | A mood change is the agent calling `music_create` |
| `ProgramService.hold_music_for_call`; `PlaybackSuspension._call_held`; the rule that music is not held for agent speech | `hold_for_call` on the service; `talkers` and `linger` on the suspension, for every kind |
| `MusicProducer._classify`, `_is_permanent` | `GenerationFault` |
| `Format.pool_size`, `_POOL_SIZE` and the placeholder 6 for podcast and audiobook | The number of parts in the creation |
| `PartStatus` (`READY`, `FAILED`, `PENDING`, `GENERATING`), `PartEntry.status`, `PartEntry.reason` | The manifest holds finished parts only; a failed part and its reason are in `creations.json` |
| The empty-pool wait and the hand-over to a new album when its first track lands | Nothing: playback plays what is finished and is started by `play` |
| The replacement of a rejected track | Nothing: a failed part is not replaced |
| The credit and confirmation checks around music generation | Nothing: `<kind> create` starts the creation |
| Nothing marks the end of a program: music plays on | `NextPick`. The end of a program is `at_end` in `PlaybackState`. |
| The `isinstance` tests in `StepForward.apply`, `StepBack.apply`, `TurnOff.apply` and `ControlQueue.is_off` | Members of `PlaybackSource` |
| The `Rotate` that `ProgramLoop._finish` and `_skip_unplayable` post for a faulted part | `PartUnplayable` and `PlaybackSource.part_unplayable` |
| `ProgramService.replay`, `replay_album`, `replay_last`, `_start_replay`, `turn_on`, `current_plan`; `LastPlayed` | `PlaybackStarter`; `CreationCommands`. `play` always names its program |
| `Player.play(part, *, paused)` | `Player.play(load: PartLoad)` |
| The "no progress bar" rule in `NowPlayingBlock` | The progress bar element |
| "Reload from offset 0" for every source in `docs/mpv-program-player.md` section 8 | The saved offset |
| The Z model of the class `Program` in `docs/audio-programs.tex` | Nothing: Jim ruled that no formal model is kept for creation or playback |
