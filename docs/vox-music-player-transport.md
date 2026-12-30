# The Music player window

The Music window shows what is playing, controls it, and lists the saved albums. It
is a Lux window (`vox.music`, titled "Music"). The daemon, `voxd`, owns the playback
and everything the window shows. Lux draws it and reports clicks.

The transitions and their invariants are specified in
[`vox-music-player-transport.tex`](vox-music-player-transport.tex), a Z model. Its
"Findings" section numbers what the code has to provide. The tests in
`tests/music_player/` that cover a finding by itself carry its number in their name
(`test_finding_5_...`).

## Layout

From top to bottom: what is playing, the controls, the tabs, a line for warnings.

| State | First line | Second line | Controls |
|-------|------------|-------------|----------|
| Nothing playing | "Choose your vibe" | the number of albums, as in "28 albums" | drawn dim, none works |
| No albums at all | "No albums yet" | "Ask Vox to create one." | drawn dim, none works |
| Playing | the track's name | "Night Drive  ·  2 of 12" | previous, pause, next |
| Paused | the track's name | "Night Drive  ·  2 of 12" | previous, play, next |
| mpv being started again | the track's name | "Night Drive  ·  2 of 12" | as while playing or paused, and mpv does what they say once it is back; the two skips are grey |
| mpv gone for good | the track's name | "Night Drive  ·  2 of 12" | previous, play, next and the skips drawn dim, and none works |

- There is one layout. On the left is a square with the cover. On its right are the two
  lines, the bar with its times, and the controls. Everything stands at the same place
  with a cover, without one and with nothing playing, so a change of the music moves
  nothing.
- A track without a cover, and nothing playing, have a drawn music note in the square.
- The square is at most 300 pixels wide. In a window made narrower it shrinks with its
  column, and so do the bar and the controls.
- Each line is cut to the width of its column, so it never takes a second line. On the
  second line the album's name is cut and "2 of 12" stays whole. The full name is in the
  tooltip. Playback of several albums at once is called "Several albums".
- The cover comes from the MP3 of the current track. The Lux Hub reads the file, so it
  has to be on the machine `voxd` runs on, not on the one that shows the window.
- Lux enlarges a drawing with the user's text size, but not a picture or the size the
  window opens at (688 by 932 pixels). So `voxd` reads the text size and the window's
  width from Lux and works out the size of the square from them.
- The colours are those of Lux's theme, light or dark. A change of the theme, the text
  size or the window's width shows within about two seconds, also while paused.

## Controls

The controls and the settings are one drawing (`TransportRow`) with a click region for each
control that works.

| Control | Works | Topic and value | Daemon call |
|---------|-------|-----------------|-------------|
| Previous | while something is playing or paused, on the first track too | `music.control`, `prev` | `ProgramService.prev()` |
| Pause | while playing | `music.control`, `pause` | `ProgramService.pause()` |
| Play | while paused | `music.control`, `resume` | `ProgramService.resume()` |
| Next | while a track follows the current one | `music.control`, `next` | `ProgramService.advance()` |
| -10s, +10s | while a track is playing or paused that mpv can move in | `music.control`, `back` or `forward` | `ProgramService.skip_back()`, `skip_forward()` |
| Shuffle | always | `music.control`, `shuffle_on` or `shuffle_off` | `ProgramService.set_shuffle()` |
| Repeat | always | `music.control`, `repeat_on` or `repeat_off` | `ProgramService.set_repeat()` |
| Speed | always; minus not at 1.0x, plus not at 1.5x | `music.control`, `slower`, `normal_speed` or `faster` | `ProgramService.set_speed()` |

- Play and pause share one place, and it is the only bold shape. A click sends the
  one command its picture shows, never a "toggle".
- `ProgramStatus.has_next` says whether a track follows. After the last track none does,
  and playback stops there, as after a stop. With repeat on a track
  always follows. With shuffle on one follows until every track has been heard. A
  current track that has left its album still has its place in the order: the track with
  the next higher number follows.
- Next works again when a new track lands behind the last one.
- `ProgramStatus.can_skip` says whether the ten-second skips can move. They cannot while
  mpv is away or on a track that cannot be played.
- Previous goes to the track before in the album, and with shuffle on to the track heard
  before. When there is none it starts the current track again.
- The two skips are grey while mpv is down: it could not be started, or it crashed and
  is being started again. They are grey too while the album is paused on a track that
  cannot be played. A skip has nothing to move in then, and unlike a pause it is not
  made up for later. mpv also refuses a skip for the moment it takes to open a track;
  the skips are not grey then, and a click moves nothing.
- There is no stop button. `vox music stop` and the `music` tool stop playback.

## Tabs

**Music** is leftmost and always there. It lists every album with its genre. The
columns sort and resize, and the playing album's row is highlighted.

- A click on a row publishes `music.play` with the row's key, and `voxd` plays that
  album from its first track. A click on the album that is already playing or paused
  starts it again.
- Lux reports a click only when it selects a row that was not selected, and it keeps
  a clicked row selected by its key. So the table never declares a selected row, and
  after each click all the keys change: a key is the album's name, a carriage return
  that keeps the sort order right, then `##` and a count, which goes up by one with
  each click. Lux draws nothing after `##`, and makes no column wider for it. The
  count starts at a random number, because Lux still holds the last key when `voxd`
  restarts. `AlbumNames.resolve` ignores the count.

**Playing** is rightmost and there while something plays or is paused.

- For one album it lists the tracks by number and file name, and highlights the
  current one. The length column is there when the manifest records a length for at
  least one track.
- When there is no track to list, its one row says why: "Reading the tracks…", "No
  finished tracks", "The tracks can't be read; trying again" or "The album's files were
  deleted". Tracks read earlier stay listed instead.
- A read that failed is made again after 1 second, then after twice as long each time,
  up to 30 seconds, while that album plays. A deleted album is not read again.
- For several albums it says so in one line, because the daemon's status does not
  list their tracks.
- A click on a row publishes `music.track` with the row's key, and `voxd` plays that
  track from its beginning and goes on from there: in order to the last track, or as
  shuffle and repeat say. It does so while paused too, and starts the track again when
  it is the one playing.
- The key is the number that shows, then, hidden in the same way, the count of clicks,
  the album's id and the track's file name (`TrackRow`). So a click on a row that has
  changed since plays the track the user saw. When that track has gone, the line
  under the tabs says so and the music goes on.

Lux keeps the selected tab but forgets it when a whole scene replaces the window's
content. So Lux publishes every tab click as `music.tab`, `TabSelection` remembers
the last one, and every scene names it. Playback never moves the user to another tab,
with one exception: when it stops on the Playing tab, that tab goes and Music is
shown. The next album to start then leaves the user on Music.

## What is sent to Lux

- A change of words, colours or rows is a patch. A change of the elements themselves,
  such as the Playing tab coming or going, is a whole scene.
- A closed window is sent nothing. A whole scene would open a window that Lux no
  longer has, so `voxd` first patches the warning line. When Lux answers
  `not_found`, the window is gone and stays closed.
- Any other refusal means that the scene is wrong and the window still on screen. It is
  logged as an error, the window stays open, and the next scene is sent whole.
- When a whole scene times out or fails, `voxd` cannot know what is on the screen, so
  the next one is sent whole too.
- A scene that could not be delivered because Lux was away is sent again by itself:
  after 1 second, then after twice as long each time, up to 30 seconds, and at once
  when the connection to Lux returns. A window that is closed by then stays closed.
- The Music menu entry opens the window, on the tab the user was on.

## When something cannot be played

A failed click shows one line under the tabs and moves nothing. Every table leaves
room for that line, and it never takes a second one: a long album name is cut so
that the reason stays whole, and a long reason from the daemon is cut at its end, with
all of it in the tooltip. It uses the name of the row the user clicked.

| What happened | The line |
|---------------|----------|
| The album's files cannot be read | "couldn't play Night Drive — it can't be read" |
| It has no finished tracks and none is being made | "couldn't play Night Drive — it has no finished tracks" |
| Its first track is being made | "couldn't play Night Drive — its first track is still being made" |
| It was deleted | "couldn't play Night Drive — its files were deleted" |
| Something else failed | "couldn't play Night Drive" |
| A control failed | "couldn't pause", "couldn't resume", "couldn't go to the next track", "couldn't go to the previous track" |

A fault that no click caused shows on the same line, for as long as it lasts. It has
the reason that `vox music status` gives. A failed click's line covers it until the
next change.

| What happened | The line |
|---------------|----------|
| mpv is missing, failed, or is being restarted | "stopped: mpv could not be started", "stopped: mpv could not be kept running", "stopped: mpv crashed; restarting" |
| No track of the album is left | "stopped: no finished tracks are left to play" |
| One track cannot be played, or the album cannot be read again | the reason alone, as playback goes on |
| The last track cannot be played | the reason alone; playback has ended, and the line stays until the next play or stop |
| A changed setting could not be saved | "Settings not saved; a restart may undo the change." |
| The saved settings could not be read | "Saved settings could not be read; trying again." |

The last two show after a change from the command line or an agent too, and with
nothing playing. `voxd` keeps trying, and the line goes once the settings are read and
saved. A fault of playback comes before them; they show again when it ends.

The daemon says which it is: `ProgramService.replay_album` raises
`AlbumNotPlayableError` with a `PlayRefusal`. The cause is in the log. A control that
is refused because nothing plays shows no line.

When the files of the playing album are deleted, its current track sounds on to its
end, or stays paused. Until then the window keeps the album's name and tracks.

When only the current track has left its album, it too sounds on or stays paused.

In both cases the second line says "A track no longer in the album", because the track
has no place there any more, and no row of the Playing tab is highlighted. The controls
work and the tab stays. Next plays the track with the next higher number and Previous the
one with the next lower number, or the first one left when there is no lower. When no
higher one is left, Next is refused, and playback stops at the track's end. With repeat
on it goes on from the first. With no track left at all, neither does anything.

## Where the code is

Everything is in `src/punt_vox/daemon/music_player/`.

| Module | What it does |
|--------|--------------|
| `player_view.py` | what plays, as a value the constructor keeps consistent |
| `scene.py` | the whole window as a pure function of its inputs |
| `now_playing_block.py`, `transport_row.py`, `album_table.py`, `tab_bar.py` | the parts of the window |
| `one_line.py` | an album name or a reason, cut to one painted line |
| `wire.py` | the topics and values Lux and `voxd` exchange |
| `music_event_receiver.py`, `player_event_codec.py`, `player_events.py` | a click, from Lux to the daemon call |
| `player.py` | builds the scene again when playback or the catalog changes |
| `lux_scene_publisher.py` | sends it, as a patch or whole |
| `parts_refresh.py`, `parts_cache.py`, `parts_store.py` | the playing album's tracks, read off the event loop, and why there are none |
| `live_window.py`, `retry_timer.py` (both in `src/punt_vox/core/lux_common/`, shared with the Vox panel) | when the window is open, and the growing delay before a lost scene or a failed read is tried again |
