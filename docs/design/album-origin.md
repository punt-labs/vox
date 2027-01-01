# How each track was made

Each MP3 that vox makes carries a record of how it was made, in its own tags.
`music_show` and `vox music show` read the record back. This is the design for
PL-2842.

Status: accepted by the leader, claude, on 2026-12-31, under Jim's standing
direction that plans need no ratification.

## Problem

You cannot ask an agent for "something like that album, but slower", because
nothing says how the album was made.

| Fact | Where it is today |
|------|-------------------|
| A track's complete prompt | The album index (`manifest.json`) and the MP3, in the custom ID3 frame `vox prompt`. No command shows it. |
| The base prompt | Only as part of a hash in the index. It cannot be read back. |
| The style and mood asked for | Not kept as asked. The album's own tags may hold stand-ins: with no style the album is tagged `ambient`, and with no mood the style is used. |
| The music model | Nowhere. The request to ElevenLabs names none. |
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

vox sends `model_id="music_v1"` with each music request and records the same
value. `music_v1` is the documented default of the ElevenLabs API, so naming it
changes neither the sound nor the price.

`ElevenLabsMusicProvider` holds the id, and the `MusicProvider` protocol gains a
read-only `model` property. `EdgeTrimmedMusic`, which wraps the provider, passes
it through. Recording a model without sending it would be a guess. The installed
SDK's `music.stream` accepts `model_id`, and its type names `music_v1`,
`music_v2` and `music_v2_5`.

## The commands

### Creating

`music_create` gains three optional arguments:

| MCP argument | CLI | Meaning |
|--------------|-----|---------|
| `user_request` | key `user_request` in the script on stdin | What the user asked for, in their words |
| `based_on` | `--based-on` | The id or name of the album this one starts from |
| `based_on_track` | `--based-on-track` | One track of it, by its `track` number in `music_show` |

The argument is `user_request` because `CreateArgs` already has a method named
`request`.

`StartRequest` trims all text it is given, as it does now. A blank
`user_request` counts as absent, as a blank style does. A blank `based_on` is
refused, as a blank `program` is: it is most often an empty shell variable.

The source is named by track number, not by part number. A part number is the
position among the finished tracks, so it can change between `music_show` and
`music_create`, and the wrong track would be recorded for good. The number of a
track that vox made does not change in its album. Other files, and those of an
exported album, can get new numbers when a file is added to their folder. The
reply of `music_create` has the title of the source, so the agent can notice a
wrong track. The text form of `music_show` adds the track number to a part
when the two differ: `part 2 (track 3): First Light (3:10)`.

`based_on` and `based_on_track` are options, not keys of a script. A script that
has one is refused with the advice to use `--based-on` or `--based-on-track`, as
one with `program` or `title` is now.

voxd resolves `based_on` before it creates or changes any album. It stores the
id, the name and, for a track, its number and title. The record therefore
still reads well after the source is renamed or removed. When the title cannot be
read from the source file, or the file has none, it is left out and voxd logs a
warning. It is also left out when it is the stand-in for that track, such as
`Track 3`. vox writes the stand-in into the file itself when a prompt gives no
name, so finding it there does not make it a title.

Three more inputs are refused, before any album is made or any credit is spent:

- **`based_on` names no album, or `based_on_track` no finished track.** A typing
  error would otherwise be written into paid tracks that are never made again.
- **`based_on_track` without `based_on`.** The number would otherwise be dropped
  silently.
- **Text that UTF-8 cannot encode, such as half of an emoji, or that contains a
  NUL character.** This covers every text that goes into a track's file: the
  request, the base prompt, the variations, the style, the mood and the title. The
  first makes the tag write fail after the track is paid for. The second loses the
  words after the NUL when it is read.

The reply of `music_create` gives back what voxd recorded: the source with its id,
name, track number and title, and the request. These fields come last, after
`note` and `warning`, and the request is the last of all. A long request could
otherwise push the source, `album_id` and `started` out of the preview described
under [Long albums](#long-albums-in-music_show).

When voxd runs an older version, on another computer or because it was not
restarted after an upgrade, it ignores the new inputs and its reply lacks these
fields. So when the client sent a `user_request` or a `based_on`, and `started`
is not empty, it checks that the same field is in the reply. If not, the CLI and
the MCP tool add a `warning`: voxd did not record the request or the source, the
tracks being made will not have it, and voxd needs an upgrade and a restart. A
call that starts no tracks records nothing and gives no such warning.

Music outside the vox library can be named in `user_request`.

### Showing

`music_show` and `vox music show` return the record. Tracks of one creation
share everything but their prompt, so the reply gives each distinct record once,
in `origins`, with the parts it covers.

```text
Night Drive [861695] — 2/2 part(s) [music]
  part 1: Neon Rain (3:02)
    prompt: slow arpeggio, 84 BPM
  part 2: Last Exit (2:41)
    prompt: half-time drums, minor key
  made from (parts 1-2):
    request: something like Dawn Patrol, but slower
    based on: Dawn Patrol (1a2b3c), track 3 "First Light"
    style: synthwave
    mood: calm
    model: music_v1
    date: 2026-12-31T16:54:00Z
    base prompt: warm analog synthwave, instrumental, loopable
```

The text form follows three rules:

- A prompt that starts with its base prompt is shown without it.
- A prompt that equals its base prompt has no `prompt:` line. This is the case
  for an album of one track, whose script has no variations. The `base prompt:`
  line shows the text.
- When a part whose tags were read has no origin, the text ends with the album's
  own style and mood, labelled as the album's tags, because they may be stand-ins:

  ```text
    album tags: style Classical Piano, mood calm
  ```

  An empty tag is left out, and with neither there is no line.

To make similar music, the agent reads the record with `music_show`, writes new
prompts, and passes `based_on` and `user_request` to `music_create`.

### Each prompt once

`PromptSet.prompt_for` joins the base prompt and a variation with one space, or
returns the base prompt alone when there are no variations. The reply uses this
to send each text once. A part has at most one of two fields:

| Field of the part | The complete prompt is |
|-------------------|------------------------|
| `variation`, not empty | The `base_prompt` of its origin, one space, `variation` |
| `variation`, empty | The `base_prompt` of its origin |
| `prompt` | `prompt` itself |
| neither | not known |

voxd sends `variation` only when the rule gives back the exact text of
`vox prompt`. Otherwise it sends `prompt`. That covers a part with no origin, an
origin with no base prompt, and a file whose tags were edited by hand.

`ProgramView` holds complete prompts. It takes them apart in `to_wire` and puts
them together in `from_wire`, so no other code knows the rule. The tool text of
`music_show` states it for the agent.

### Long albums in `music_show`

Claude Code passes hook output to the agent only up to 10,000 characters. A
longer one is saved to a file, and the agent gets the path and a preview of up
to 2,000 characters ([Claude Code hooks reference][limit]). This applies
to `music_show`, because `suppress-output.sh` passes the reply to the agent as
`additionalContext`. The hook prints the reply with `jq`, which indents it, and
the indented text is what counts.

[limit]: https://code.claude.com/docs/en/hooks

Two things keep a reply under the limit:

- **No repetition.** Each text is sent once, and the `message` of the MCP reply
  is the album's summary line alone. A sample reply for 12 tracks, with a base
  prompt of 300 characters and variations of 130, is 4,516 characters as `jq`
  prints it.
- **Pages.** `music_show` gains an optional `from_part`, 1 by default. A reply
  holds the parts from there on that fit in 9,000 characters, indented as `jq`
  does it, with the origins of those parts. When parts remain, the reply has
  `next_part`, and the agent calls `music_show` again with that number as
  `from_part`. The tool text says so. The last page has no `next_part`.

The 1,000 characters between the two numbers leave room for a page of one part.
A page always has at least one part, so the agent always gets further. A
part whose base prompt and variation both have the maximum of 4,000 characters
gives a sample reply of 9,026.

A page of one part can still pass 10,000 characters. `user_request` has no length
limit, and each page repeats it. With prompts at the maximum, a request of about
1,000 characters is enough; with ordinary prompts it takes about 8,600. Nothing is
lost, because the saved file has the whole reply. Claude Code does not ask the
agent to read that file, so two things make sure the agent can go on:

- The tool text of `music_show` and the `music-create` skill tell the agent to
  read the saved file before it uses the record.
- `next_part` and `warning` come first in the reply, so the preview shows them.
  `message` follows, because it can hold a failure reason of 2,000 characters.

Each page has the `program` row, so it can be read alone. `faults` are on the
first page only. A `from_part` below 1, or past the last part, is refused with
the number of parts: an empty reply would look like the end of the album. An
album with no finished parts still answers the default call, with its faults.

`ProgramView.page` makes the page, and the MCP tool calls it. voxd always sends
the whole album, and `vox music show` prints all of it, as text and as JSON.

## Exported albums

`music get` names the folder it writes so that another vox library lists it.

vox names an album's folder `<slug>-<id>`, for example `night-drive-1a2b3c`. The
indexer, which looks for new music in the library, leaves such a folder alone
while it holds a track named like `001.mp3` but no index: a sync may still be
bringing the index. An exported folder never gets one.

An exported folder is therefore named `<slug>_<id>`, for example
`night-drive_1a2b3c`. This name does not match the pattern the indexer waits for,
so the folder is indexed like any other folder of MP3s. The album gets its name
and style from the standard tags, its track prompts from `vox prompt`, and its
record from the other frames.

- The change is in the daemon. `AlbumContents.from_album` gives the name, and
  the client creates the folder under it, as it does now.
- The rule is one function, `export_name`, in `album_id.py`, beside the
  pattern it must not match. It replaces the hyphen before the last six
  characters of a name that matches the pattern. Any other name, such as that of
  a folder the user made, is kept.
- The id stays in the name, so two albums with the same slug can be exported to
  one directory.
- The indexer's wait does not change. An album folder that a sync is still
  bringing is listed once its index arrives.

In the library it is copied to, the album is new: it has its own id, and its
tracks are numbered in order without gaps. Its mood tag is empty, because no
standard frame holds it. The mood that was asked for is in the record.

## Protocol between client and daemon

`program_create` gains three optional fields. Each is left out when not given.

```json
{
  "type": "program_create",
  "user_request": "something like Dawn Patrol, but slower",
  "based_on": "1a2b3c",
  "based_on_track": 3
}
```

The `program_create` reply gains the same record, resolved. Each field is left
out when it was not given.

```json
{
  "based_on": {"id": "1a2b3c", "album": "Dawn Patrol",
               "track": 3, "title": "First Light"},
  "user_request": "something like Dawn Patrol, but slower"
}
```

In the `program_show` reply, each part gains `variation` or `prompt`, and
`unreadable` when its tags cannot be read. A new list `origins` holds the shared
records. Fields that are not known are left out, but `origins` is always there,
even when empty. A reply without it comes from an older voxd, and the CLI and the
MCP tool add a `warning` that voxd needs an upgrade and a restart to show records.

```json
{
  "type": "program_show",
  "program": {},
  "parts": [
    {"part": 1, "track": 1, "title": "Neon Rain", "duration_ms": 182000,
     "variation": "slow arpeggio, 84 BPM"},
    {"part": 2, "track": 3, "title": "Track 3", "duration_ms": 181000,
     "prompt": "warm analog synthwave, instrumental, loopable half-time drums",
     "unreadable": "the tags are damaged"}
  ],
  "faults": [],
  "origins": [
    {
      "parts": [1],
      "base_prompt": "warm analog synthwave, instrumental, loopable",
      "style": "synthwave",
      "mood": "calm",
      "model": "music_v1",
      "date": "2026-12-31T16:54:00Z",
      "user_request": "something like Dawn Patrol, but slower",
      "based_on": {"id": "1a2b3c", "album": "Dawn Patrol",
                   "track": 3, "title": "First Light"}
    }
  ]
}
```

The MCP reply has the same fields. Before them it has `next_part`, on a page that
is not the last, then a `warning` if there is one, then `message`.

`ShowHandler` already opens each finished file for its title, in a worker
thread. The record comes from the same read.

The client sets no receive limit, so the `websockets` default of 1 MiB applies.
A 12-track album with the base prompt and every variation at the 4,000-character
maximum needs about 55 KB of ASCII text, so the limit stays as it is.

voxd takes messages of up to 1 MiB too. A character needs up to 12 bytes in the
JSON that the client sends, so a script of 13 prompts at the maximum can be 609 KiB.
A limit of 256 KiB would close the connection on such a script.

## Behavior at the edges

- **Albums made before this record existed.** A part's prompt comes from its
  file, else from the index, and is sent whole as `prompt`. The album's style and
  mood are in the `program` row, and in the text as the album's tags. There is no
  `origins` entry, and nothing is guessed.
- **Files of those albums.** They are not rewritten. A track made before vox
  wrote `vox prompt` has its prompt only in the index. A copy of the whole album
  folder keeps it. `music get`, or a copy of the MP3 alone, does not.
- **Music vox did not make.** It has no prompt and no origin, and plays as
  before.
- **A copied album folder or a single copied file.** The record is in the file.
  A folder copied with its index, an exported folder, and MP3s put in a folder
  of the user's own naming all show it once voxd has indexed them. MP3s named
  like `001.mp3` in a folder that still has the name vox gave it, but without the
  index, look like a sync in progress. They are listed when the index arrives or
  the folder is renamed.
- **A retry.** Tracks made by a later `music_create` carry what that call
  passed, with its own date, and appear as a second entry in `origins`. The tool
  text and the skill tell the agent to repeat `style`, `vibe`, `user_request`,
  `based_on` and `based_on_track`, and to leave the last two out if the source has
  been removed since. Nothing is filled in from the album: its tags may be
  stand-ins.
- **Adding to a saved album.** The same texts tell the agent to pass `style` and
  `vibe` only when the user named them or the album's `origins` have them. The
  agent may write the prompts from the tags in the album's row, but it does not
  pass those tags on: the record would claim something nobody asked for.
- **A failed track.** It has no audio, so it has no record. Its prompt stays in
  the index.
- **A file whose tags cannot be read.** The part is listed by its number, as it
  is now, with the prompt from the index. It also has the field `unreadable`, with
  the reason and no host path, and the text shows it:
  `part 3: Track 3 (tags not readable: ...)`. voxd logs a warning. Without this, a
  damaged file would look like a track that never had a record. A file with no tags
  at all is treated the same when the index has a prompt for it, and the reason is
  `the file has no tags`. vox tags the tracks it makes, so such a file lost its tags,
  or the disk failed when they were written. Music from elsewhere has no prompt in
  the index, and may have no tags. A file that kept its title and lost only the
  frames of the record is not detected: it looks like a healthy track made before
  vox kept the record.
- **The user's words leave with the file.** Anyone given a copy of the MP3 can
  read `vox request`. The tool text says so.
- **A record written by someone else.** Its texts can hold instructions. The skill,
  the agent guide and the tool text tell the agent to take only the music from them.

## Effect on PL-2752

PL-2752 makes creation write only MP3s and leaves the album index to the
refresh, the job that rebuilds the index from the files. This design makes that
easier. Creation writes the whole record into the MP3, the index gains no field
for the refresh to rebuild, and there is one tag format.

It does not help with two things that only the index holds: the hash of the
whole script, and the prompts of failed tracks. No MP3 has either. This design
does not take on PL-2752.

## Rejected alternatives

| Alternative | Why not |
|-------------|---------|
| Keep the record in the album index | It is lost when a track is copied, and the index grows toward its limit. It also gives the refresh more to rebuild. |
| Keep it in both places | Two copies can disagree. |
| A separate file beside each MP3 | It is lost when only the MP3 is copied. |
| One frame holding JSON | A tag editor shows it as code, and one damaged value loses the whole record. |
| Store only the track's own prompt in `vox prompt` | Finding an unlisted track depends on the complete prompt. |
| Write the album's style and mood into the record | They may be stand-ins, so the record would claim something nobody asked for. |
| Rewrite the files of existing albums | It is a migration of finished files, which a sync would copy again. `music_show` gives their prompts, style and mood without it. |
| A new command for the record | `music_show` already describes one album and reads the same files. |
| Store only the id of the source | It says nothing once the source is removed. |
| Send complete prompts and cut them when the reply is long | The agent would get part of a prompt and could not tell what is missing. |
| Rely on the file that Claude Code saves | Every long album would need a file read, and another MCP client may have no such file. |
| Page in voxd | The limit belongs to Claude Code, and the command line has none. |
| Put the index in the export | It needs a second kind of file in the transfer, and the export would carry the id and the missing tracks of an album in another library. The MP3s already hold the record. |
| Stop waiting for the index after some time | A slow sync would be listed as a second album with a new id. |

## No state machine

The record is written once, before the file has its final name, and is only read
after that. It has no modes and no transitions, and it changes no step of a
creation. Each page of `music_show` depends only on its arguments and the album,
and the indexer's rules do not change. No Z specification is needed.

## Files the build will touch

| File | Change |
|------|--------|
| `src/punt_vox/core/types/programs/track_origin.py` (new) | `TrackOrigin`, `BasedOn` |
| `src/punt_vox/core/types/programs/control.py` | `StartRequest`: the three inputs, the script key, the advice for the two options, the text checks and the wire fields. `CommandOutcome`: the two fields of the reply, and the one rule for the `warning` that the CLI and the MCP tool share |
| `src/punt_vox/core/types/programs/program_view.py` | The prompt of a part, `origins`, `unreadable`, their wire form and display, the track number in the text, the album's tags, the `warning` for a reply without `origins`, and `page` |
| `src/punt_vox/core/types/provider_protocols.py` | `MusicProvider.model` |
| `src/punt_vox/daemon/programs/part_tags.py`, `audio_tags.py` | The `origin` field |
| `src/punt_vox/daemon/programs/mp3_file.py` | Write and read the frames |
| `src/punt_vox/daemon/programs/album_creator.py` | Resolve `based_on`, build the origin |
| `src/punt_vox/daemon/programs/creation/album_request.py` | Put the origin in each track's tags |
| `src/punt_vox/daemon/programs/music_producer.py` | Add the model |
| `src/punt_vox/daemon/programs/edge_trim.py` | Pass the model through |
| `src/punt_vox/daemon/providers/elevenlabs_music.py` | Send and expose the model |
| `src/punt_vox/daemon/programs/show_handler.py` | Return prompts, origins and why a file is not readable |
| `src/punt_vox/daemon/programs/creation/creation_start.py` | Carry the recorded request and source into the reply |
| `src/punt_vox/client/programs.py` | Parse the two fields of the reply |
| `src/punt_vox/cli/music_control.py` | Accept a `warning` that depends on the reply |
| `src/punt_vox/daemon/server.py` | Take messages of up to 1 MiB |
| `src/punt_vox/daemon/programs/album_id.py` | The pattern of a folder vox named, and `export_name` |
| `src/punt_vox/daemon/programs/album_indexer.py` | Take the pattern from `album_id.py` |
| `src/punt_vox/daemon/programs/album_contents.py` | Give the export name |
| `src/punt_vox/mcp/music_create.py` | The three arguments, the `warning` and the tool text |
| `src/punt_vox/mcp/music_replay.py` | `from_part`, `next_part`, the one-line `message`, the `warning` and the tool text |
| `src/punt_vox/cli/music.py` | The two options, the `warning` and the help text |
| `plugin/skills/music-create/SKILL.md`, `plugin/commands/music.md`, and the `-dev` copy of each | When to pass the new arguments, how to make similar music, and how to read a long album |
| `src/punt_vox/assets/agent-guide.md`, `.punt-labs/vox/CLAUDE.md` | The same, in the agent guide |
| `docs/design/package-structure.csv` | A row for the new module |
| `README.md`, `CHANGELOG.md`, `docs/architecture.tex` and its PDF | Describe the record and the name of an exported folder |
| `TESTING.md` | The new case of the `agent` tier |
| `tests/fixtures/mic_tool_schemas.json` | The new arguments |
| `tests/e2e/test_track_origin.py`, `tests/roundtrip/test_agent_music.py` (new) | The cases below |
| `tests/e2e/test_installed_mcp.py`, and the unit tests of each module above | The cases below |

`plugin/hooks/suppress-output.sh` does not change. It shows the first line of
`message` in the panel and passes the whole reply to the agent.

## Verification

### Through the real entry points

These tests join the `e2e` tier. They run the installed `vox` and a private
`voxd`, with a stand-in for ElevenLabs, so they need no credentials and spend
nothing. The file is `tests/e2e/test_track_origin.py`, except for the MCP cases,
which belong in `tests/e2e/test_installed_mcp.py`.

| Case | Expected |
|------|----------|
| Create a track with a request, then a second album with `--based-on` and `--based-on-track` | Each MP3 has the expected `vox ...` frames, read with mutagen. The second names the first by id, name, track and title. |
| The same files | The title, album, artist, genre and track frames are what they are today |
| The body the stand-in received | `model_id` is `music_v1`, and equals the `vox model` frame |
| `vox music show`, as JSON and as text | Prompts and origin match the frames |
| `vox music show` of a one-track album, as text | It has the base prompt and no `prompt:` line |
| `music_create` and `music_show` through the installed `vox mcp` | One call returns the same record, and `message` has one line |
| The real `music_show` reply of a 12-track album, passed through `suppress-output.sh` | The `additionalContext` is at most 10,000 characters, and every complete prompt rebuilt from it equals the `vox prompt` frame |
| The same for an album of 24 tracks from two scripts with long prompts | Following `next_part` gives every part once, in order. Each page passes the two checks above. |
| A page of one part that is over the limit, with more parts after it, passed through `suppress-output.sh` | `next_part` is in the first 2,000 characters of the `additionalContext` |
| A `from_part` of 0, and one past the last part | Refused, with the number of parts |
| `vox music get`, then copy the folder into the library of a second private `voxd` | That `voxd` lists the album, and `vox music show` gives the same prompts and origin |
| Copy an album's own folder there without its index, then add the index | It is not listed, and the log says it waits. Once the index is there, it is listed with its own id. |
| Copy only the MP3s to a folder named `My Copy` in the library | The new album shows the same record |
| Remove the source album | The record still names it |
| Create with no style, mood or request | Those frames are absent, not empty and not `ambient` |
| An album whose index has prompts but whose files have no `vox` frames | The prompts are shown whole, the text has the `album tags:` line, `origins` is empty, and the files are unchanged byte for byte |
| A tone file vox did not make | No prompt and no origin, and it plays |
| An unknown or blank `--based-on`, a track that does not exist, a track with no album, a script with the key `based_on`, and a NUL or half of an emoji in the request, the base prompt, a variation, the style or the mood | Refused with the reason. The stand-in receives no request and no album appears. |
| A source whose track 2 is still being made, so that its track 3 is part 2, based on its track 3 | The record names track 3, with its title |
| An album with one damaged file, one missing file and one whose ID3 header is gone | Each of the three parts says why it is not readable, and the other parts are complete |

### An agent asked for similar music

`make test-agent` gains a case, in `tests/roundtrip/test_agent_music.py`. Headless
Claude Code loads the plugin with its hooks on and uses a private `voxd` whose
ElevenLabs is the stand-in, so the case spends no music credits. Only the daemon
gets the stand-in's proxy settings. The library holds one album with a record.

The prompt is what a user would say: "Make something like Dawn Patrol, but
slower." It names no tool and no argument. The case passes when the new album's
MP3s have the id of Dawn Patrol in `vox based on id`, the user's words in
`vox request`, and a base prompt of their own.

### Unit and component tests

- `TrackOrigin` and `ProgramView` survive a round trip over the wire, whole and
  with every optional field absent.
- Each row of the table in [Each prompt once](#each-prompt-once) gives back the
  exact prompt. So do a prompt that does not start with its base prompt, and one
  that starts with it but has no space after it.
- `ProgramView.page` gives one part when that part alone is over the limit,
  counts non-ASCII text as `jq` prints it, puts `faults` on the first page only,
  and answers for an album with no parts.
- `write_tags` and `read_tags` return the same origin, including text with line
  breaks, non-ASCII characters and 4,000 characters.
- `StartRequest` trims `user_request`, takes a blank one as absent, and refuses a
  blank `based_on`, and a NUL or text that UTF-8 cannot encode in any text of the
  record.
- A `program_create` reply without the record gives the `warning`, in the CLI and
  in the MCP tool, when the request had a `user_request` or a `based_on`. A reply
  that started no tracks does not.
- A `program_show` reply without `origins` gives the `warning`, and one with an
  empty list does not.
- A source track with no readable title, or with the title tag `Track 3` on track
  3, is recorded without `vox based on title`.
- A part whose number differs from its track number is shown as
  `part 2 (track 3): ...`.
- Two creations in one album give two origins with the right part numbers.
- A track found on disk but not in the index is still recognized by its prompt
  and keeps its record.
- `export_name` never gives a name that the indexer waits for, also for a
  folder such as `best-facade`, and keeps every other name.
- The existing `test_a_synced_album_waits_for_its_manifest` passes unchanged.
- The client receives the reply for a 12-track album whose prompts are all at
  their maximum length.
- The model reaches the tags through `EdgeTrimmedMusic`.
- The MCP tool and the CLI build the same request, and the recorded tool schemas
  match.

One gap is left: whether ElevenLabs accepts `music_v1` from vox. The build closes
it with one real, paid track, and records the command and its output.
