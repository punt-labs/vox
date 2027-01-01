# How each track was made

Each MP3 that vox makes carries a record of how it was made, in its own tags.
`music_show` and `vox music show` read the record back. This is the design for
PL-2842.

## Problem

You cannot ask an agent for "something like that album, but slower", because
nothing says how the album was made.

| Fact | Where it is today |
|------|-------------------|
| A track's complete prompt | The album index (`manifest.json`) and the MP3, in the custom ID3 frame `vox prompt`. No command shows it. |
| The base prompt | Only as part of a hash in the index. It cannot be read back. |
| The style and mood asked for | Not kept as asked. The album's own tags may hold stand-ins: with no style the album is tagged `ambient`, and with no mood the style is used. |
| The music model | Nowhere. The request to ElevenLabs names none, so vox does not know it. |
| When a track was made | Only the album has a date. |
| The user's words | Nowhere. |
| The album or track it was based on | Nowhere. |

## Approach

The record lives in the MP3 tags and nowhere else. The album index does not
change.

- A track keeps its record wherever it is copied. `music get` copies the MP3s
  without the index, so the index could not do this.
- The index has a limit of 1 MiB. A base prompt for each track would use it up
  sooner.

### The frames

Each field is one plain-text `TXXX` frame, beside the existing `vox prompt`. A
field that is not known has no frame.

| Frame | Content |
|-------|---------|
| `vox prompt` | The complete prompt sent for this track. Exists today and keeps its meaning. |
| `vox base prompt` | The base prompt, as the agent passed it |
| `vox style` | The style asked for; absent when none was given |
| `vox mood` | The mood asked for; absent when none was given |
| `vox model` | The model id sent to ElevenLabs |
| `vox date` | When the request was accepted, in UTC, as `2026-12-31T16:54:00Z` |
| `vox request` | The user's request in their own words, when the agent passes it |
| `vox based on id` | The id of the album it was based on |
| `vox based on album` | That album's name at the time |
| `vox based on track` | The track's number in that album, when it was based on one track |
| `vox based on title` | That track's title |

The standard frames (title, album, artist, genre, track number, tempo and key)
stay as they are, so a normal player shows what it shows now.

`vox prompt` must keep the complete prompt. When voxd finds a track that the
index does not list, `AlbumRequest` recognizes it by comparing this exact text.
The track's own part is the prompt without the base prompt at its start, so it
is not stored a second time.

### The type

`TrackOrigin` is a new frozen dataclass in
`core/types/programs/track_origin.py`. It holds every field above except
`vox prompt`. Its `based_on` field is a second frozen dataclass, `BasedOn`, in
the same module. Every text field defaults to `""`, which means "not known".

Both the daemon and the clients use `TrackOrigin`: it writes and parses its own
wire form, and gives its own display lines. `PartTags` (what the writer takes)
and `AudioTags` (what the reader returns) each gain `origin: TrackOrigin`. Only
`mp3_file.py` knows the frame names.

### Where each value comes from

1. `AlbumCreator.create` resolves `based_on`, takes the time once, and builds
   one `TrackOrigin` from the request. All tracks of one call share it.
2. `AlbumRequest` puts it in the `PartTags` of each track.
3. `MusicProducer` adds the provider's model and calls `write_tags`. Tags are
   written before the file gets its final name, as they are now.

### The model

`ElevenLabsMusicProvider` sends `model_id` with each request, and the
`MusicProvider` protocol gains a read-only `model` property. `EdgeTrimmedMusic`,
which wraps the provider, passes it through. Recording a model without sending
it would be a guess. The installed SDK's `music.stream` accepts `model_id`, and
its type names `music_v1`, `music_v2` and `music_v2_5`. See
[Open questions](#open-questions) for which one to send.

## The commands

### Creating

`music_create` gains three optional arguments:

| MCP argument | CLI | Meaning |
|--------------|-----|---------|
| `user_request` | key `user_request` in the script on stdin | What the user asked for, in their words |
| `based_on` | `--based-on` | The id or name of the album this one starts from |
| `based_on_part` | `--based-on-part` | One part of it, by the number `music_play` takes |

The argument is `user_request` because `CreateArgs` already has a method named
`request`.

voxd resolves `based_on` before it creates or changes any album. It stores the
id, the name and, for a part, the track number and title. The record therefore
still reads well after the source is renamed or removed. The part number itself
is not stored, because it can change as more tracks are finished.

Two inputs are refused, before any album is made or any credit is spent:

- **`based_on` names no album, or `based_on_part` no finished part.** A typing
  error would otherwise be written into paid tracks that are never made again.
- **`based_on_part` without `based_on`.** The number would otherwise be dropped
  silently.

Music outside the vox library can be named in `user_request`.

### Showing

`music_show` and `vox music show` return the record, in one call for a whole
album. Tracks of one creation share everything but their prompt, so the reply
gives each distinct record once, with the parts it covers.

```text
Night Drive  ...the existing summary line...
  part 1: Neon Rain (3:02)
    prompt: slow arpeggio, 84 BPM
  part 2: Last Exit (2:41)
    prompt: half-time drums, minor key
  made from (parts 1-2):
    request: something like Dawn Patrol, but slower
    based on: Dawn Patrol (dawn-patrol-1a2b3c), track 3 "First Light"
    style: synthwave
    mood: calm
    model: <model id>
    date: 2026-12-31T16:54:00Z
    base prompt: warm analog synthwave, instrumental, loopable
```

In the text form, a prompt that starts with its base prompt is shown without it.
The JSON form always has the complete prompt.

To make similar music, the agent reads the record with `music_show`, writes new
prompts, and passes `based_on` and `user_request` to `music_create`.

## Protocol between client and daemon

`program_create` gains three optional fields. Each is left out when not given.

```json
{
  "type": "program_create",
  "user_request": "something like Dawn Patrol, but slower",
  "based_on": "dawn-patrol-1a2b3c",
  "based_on_part": 2
}
```

The `program_create` reply does not change.

In the `program_show` reply, each part gains `prompt`, and a new list `origins`
holds the shared records. Unknown fields are left out of an origin.

```json
{
  "type": "program_show",
  "program": {},
  "parts": [
    {"part": 1, "track": 1, "title": "Neon Rain", "duration_ms": 182000,
     "prompt": "warm analog synthwave, ... slow arpeggio, 84 BPM"}
  ],
  "faults": [],
  "origins": [
    {
      "parts": [1],
      "base_prompt": "warm analog synthwave, instrumental, loopable",
      "style": "synthwave",
      "mood": "calm",
      "model": "<model id>",
      "date": "2026-12-31T16:54:00Z",
      "user_request": "something like Dawn Patrol, but slower",
      "based_on": {"id": "dawn-patrol-1a2b3c", "album": "Dawn Patrol",
                   "track": 3, "title": "First Light"}
    }
  ]
}
```

`ShowHandler` already opens each finished file for its title, in a worker
thread. The record comes from the same read. The client and the daemon ship in
one package and change together.

The client sets no receive limit, so the `websockets` default of 1 MiB applies.
A 12-track album with the base prompt and every variation at the 4,000-character
maximum needs about 100 KB of ASCII text, so the limit stays as it is.

## Behavior at the edges

- **Albums made before this record existed.** A part's prompt comes from its
  file, else from the index. The album's style and mood are in the `program`
  row, as they are now. There is no `origins` entry, and nothing is guessed.
  Their files are not rewritten.
- **Music vox did not make.** It has no prompt and no origin, and plays as
  before.
- **A copied folder or a single copied file.** The record is in the file. A
  copied album shows it once voxd has indexed the folder.
- **A retry.** Tracks made by a later `music_create` carry what that call
  passed, with its own date, and appear as a second entry in `origins`. The tool
  text and the skill tell the agent to repeat `user_request` and `based_on`.
- **A failed track.** It has no audio, so it has no record. Its prompt stays in
  the index.
- **A file whose tags cannot be read.** The part is listed by its number, as it
  is now, with the prompt from the index and no origin.
- **The user's words leave with the file.** Anyone given a copy of the MP3 can
  read `vox request`. The tool text says so.

## Effect on PL-2752

PL-2752 makes creation write only MP3s and leaves the album index to the
refresh, the job that rebuilds the index from the files. This design makes that
easier. Creation writes the whole record into the MP3, the index gains no field
for the refresh to rebuild, and there is one tag format. This design does not
take on PL-2752.

## Rejected alternatives

| Alternative | Why not |
|-------------|---------|
| Keep the record in the album index | It is lost when a track is copied, and the index grows toward its limit. It also gives the refresh more to rebuild. |
| Keep it in both places | Two copies can disagree. |
| A separate file beside each MP3 | It is lost when only the MP3 is copied. |
| One frame holding JSON | A tag editor shows it as code, and one damaged value loses the whole record. |
| Store only the track's own prompt in `vox prompt` | Finding an unlisted track depends on the complete prompt. |
| Write the album's style and mood into the record | They may be stand-ins, so the record would claim something nobody asked for. |
| Rewrite the files of existing albums | It changes finished files, which a sync would copy again, to add only what the index already shows. |
| A new command for the record | `music_show` already describes one album and reads the same files. |
| Store only the id of the source | It says nothing once the source is removed. |

## No state machine

The record is written once, before the file has its final name, and is only read
after that. It has no modes and no transitions, and it changes no step of a
creation. No Z specification is needed.

## Files the build will touch

| File | Change |
|------|--------|
| `src/punt_vox/core/types/programs/track_origin.py` (new) | `TrackOrigin`, `BasedOn` |
| `src/punt_vox/core/types/programs/control.py` | `StartRequest`: the three inputs, the script key and the wire fields |
| `src/punt_vox/core/types/programs/program_view.py` | The prompt of a part, `origins`, and their display |
| `src/punt_vox/core/types/provider_protocols.py` | `MusicProvider.model` |
| `src/punt_vox/daemon/programs/part_tags.py`, `audio_tags.py` | The `origin` field |
| `src/punt_vox/daemon/programs/mp3_file.py` | Write and read the frames |
| `src/punt_vox/daemon/programs/album_creator.py` | Resolve `based_on`, build the origin |
| `src/punt_vox/daemon/programs/creation/album_request.py` | Put the origin in each track's tags |
| `src/punt_vox/daemon/programs/music_producer.py` | Add the model |
| `src/punt_vox/daemon/programs/edge_trim.py` | Pass the model through |
| `src/punt_vox/daemon/providers/elevenlabs_music.py` | Send and expose the model |
| `src/punt_vox/daemon/programs/show_handler.py` | Return prompts and origins |
| `src/punt_vox/mcp/music_create.py`, `mcp/music_replay.py` | Arguments and tool text |
| `src/punt_vox/cli/music.py` | The two options and the help text |
| `plugin/skills/music-create/SKILL.md`, `plugin/commands/music.md`, and the `-dev` copy of each | When to pass the new arguments, and how to make similar music |
| `src/punt_vox/assets/agent-guide.md`, `.punt-labs/vox/CLAUDE.md` | The same, in the agent guide |
| `docs/design/package-structure.csv` | A row for the new module |
| `README.md`, `CHANGELOG.md`, `docs/architecture.tex` and its PDF | Describe the record |
| `tests/fixtures/mic_tool_schemas.json` | The new arguments |

`plugin/hooks/suppress-output.sh` formats the `music_show` panel. The build
checks its output with the longer text and changes it only if the panel needs it.

## Verification

### Through the real entry points

These tests join the `e2e` tier. They run the installed `vox` and a private
`voxd`, with a stand-in for ElevenLabs, so they need no credentials and spend
nothing. The file is `tests/e2e/test_track_origin.py`, except for the MCP case,
which belongs beside `tests/e2e/test_installed_mcp.py`.

| Case | Expected |
|------|----------|
| Create a track with a request, then a second album with `--based-on` and `--based-on-part` | Each MP3 has the expected `vox ...` frames, read with mutagen. The second names the first by id, name, track and title. |
| The same files | The title, album, artist, genre and track frames are what they are today |
| The body the stand-in received | `model_id` equals the `vox model` frame |
| `vox music show`, as JSON and as text | Prompts and origin match the frames |
| `music_create` and `music_show` through the installed `vox mcp` | One call returns the same record |
| `vox music get` | The exported MP3 has the same frames |
| Copy only the MP3s to a new folder in the library | The new album shows the same record |
| Remove the source album | The record still names it |
| Create with no style, mood or request | Those frames are absent, not empty and not `ambient` |
| An album whose index has prompts but whose files have no `vox` frames | The prompts are shown, `origins` is empty, and the files are unchanged byte for byte |
| A tone file vox did not make | No prompt and no origin, and it plays |
| An unknown `--based-on`, a part that does not exist, and a part with no album | Refused with the reason. The stand-in receives no request and no album appears. |

### Unit and component tests

- `TrackOrigin` and `ProgramView` survive a round trip over the wire, whole and
  with every optional field absent.
- `write_tags` and `read_tags` return the same origin, including text with line
  breaks, non-ASCII characters and 4,000 characters.
- Two creations in one album give two origins with the right part numbers.
- A track found on disk but not in the index is still recognized by its prompt
  and keeps its record.
- The client receives the reply for a 12-track album whose prompts are all at
  their maximum length.
- The model reaches the tags through `EdgeTrimmedMusic`.
- The MCP tool and the CLI build the same request, and the recorded tool schemas
  match.

The `e2e` cases cover every changed behavior that they can exercise without a
paid request. Whether ElevenLabs accepts the chosen model id is the one gap. The
build closes it with one real track, and records the command and its output.

## Open questions

1. **Which music model should vox name?** Recommendation: the model ElevenLabs
   uses today when none is named, so that neither the sound nor the price
   changes. The SDK does not say which that is, so the build must confirm it in
   the ElevenLabs API reference. Moving to a newer model is a separate choice,
   to be made by listening.
