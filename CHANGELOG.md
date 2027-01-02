# Changelog

All notable changes to punt-vox will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Each track that vox makes keeps a record of how it was made, in the tags of its MP3: the prompts, the style and mood asked for, the music model, the date, your request in your own words, and the album or track it was based on. `vox music show` and `mic:music_show` give it back, so you can ask an agent for "something like Dawn Patrol, but slower". An agent passes your words as `user_request`, and the source as `based_on` and `based_on_track`; on the command line they are the script key `user_request` and the options `--based-on` and `--based-on-track`. A source that does not exist is refused before anything is paid for. Anyone you give the MP3 to can read the record. Tracks made earlier are not changed and show their prompts (PL-2842).
- `mic:music_show` gives a long album in pages, so that an agent always gets complete prompts: `next_part` in the reply is the `from_part` of the next call (PL-2842).
- The source-checkout adapters for Pi and OpenCode expose `vox_status`. Pi also has `/vox:status`, which reads settings without a model turn. If voxd is unavailable, settings show as unknown rather than off. Neither adapter is installed automatically (PL-2864, PL-803).
- `vox call --session pi:<id>` or `--session opencode:<id>` starts a call with that session's context instead of an inherited Claude session. Omitting the flag preserves Claude and plain-shell behavior (PL-2864, PL-803).
- Shuffle, repeat, speed and 10-second skips for music, as buttons in the Music window, as `vox music shuffle`, `repeat`, `speed`, `back` and `forward`, and as `mic:music_shuffle` and so on (PL-2540, PL-2343, PL-840). Shuffle plays the tracks in random order, each one once. Repeat starts the album again after its last track. Speed goes from 1.0 to 1.5 in steps of 0.05, at the same pitch. The three settings work with nothing playing, never interrupt what plays, and stay until you change them, also after a restart of voxd. When one cannot be saved, it still takes effect, voxd tries again by itself, and the reply, the window and the status say so until it is saved. `vox music status` shows all three. A skip that cannot be made, as on a track that cannot be played, is refused with the reason, and its buttons are grey.
- A click on a track in the Playing tab plays it from its beginning, and the tracks after it follow. It also works while the music is paused and on the track that is playing. If the track has left the album, the window says so and the music goes on (PL-2699).
- `vox music play <album> --part N`, and `part` on `mic:music_play`, start at the Nth finished track of the album, from its beginning, and go on in order. It also plays when the music was paused, and starts the track again when it is the one playing. A track that is not there is refused, and what plays is left alone (PL-2699).
- A folder of ordinary MP3s is an album. Copy one into the music folder and vox lists and plays it within seconds, without a restart; an MP3 added to an album's folder later joins it. The names, order, genre, tempo, key and cover come from the ID3 tags. Vox writes a `manifest.json` into the folder as its index and reads the tags again only when the number of MP3s changes, so a file that is renamed or retagged is not noticed. A file that is still being copied, or an album whose manifest has not synced yet, waits until it is complete (PL-2749).
- `vox music status`, its `--json` form and `mic:music_status` say how far the track is: "playing 2 of 12, 1:12 of 3:15" (PL-1738).
- The Music window shows the cover stored in the playing track (PL-2536).
- `vox music show <program>` and `mic:music_show` show the parts of one album under the numbers that `play --part` takes, and which tracks failed or are not made and why (PL-1858).
- The Music window and the Vox control panel open in the Room of Lux where you clicked their menu entry. A window that is already open stays in its Room. A click right after you close a window opens it again. This needs a Lux that has Rooms (PL-2923).

### Changed

- `vox music get` names the folder it writes `<name>_<id>` instead of `<name>-<id>`. Before, a vox library that the folder was copied into waited for an index that an export does not have, and never listed it (PL-2842).
- `vox music show` prints the prompt of each track, its track number when that differs from its part number, and why the tags of a file cannot be read. `mic:music_show` gives the album's summary alone as its `message` (PL-2842).
- Music requests name the model, `music_v1`, which ElevenLabs used by default. The sound and the price stay the same (PL-2842).
- **Breaking:** the music commands have new names, and the old ones are gone (PL-1858).
  - `vox music create` replaces `on` and `new`. It reads its script, a JSON object, from stdin: `base_prompt` alone makes one track, and with 12 `variations` it makes 12. `style` and `vibe` are in the script, not options. `--title` names a new album. `--program` adds to a saved one, made by vox or copied in: each prompt that none of its tracks was made from makes a new track, so the same command again makes only what is missing. The new track gets the next free number after those of the script that the album was made from. A track of that script that is still missing keeps its number, and the script alone makes it later.
  - Vox writes the whole prompt of each track into its file, in an ID3 frame `TXXX` named "vox prompt". By that frame it knows a track that it made and could not write down, as when voxd was stopped: the next `create` takes it up and does not make it, and pay for it, again. A file without the frame is yours.
  - A new track never replaces a file in the album's folder. When a file has its name, it is saved beside it, as in `004-1.mp3`. A file that you add while tracks are made is listed among them, and no track loses its prompt by it.
  - `create` always returns at once, for one track too: `vox music show` says when the track is made. A single track that the provider refuses now leaves its album in the list with the reason. An album made without a style is tagged "ambient", not "custom".
  - A script with a key that vox does not know is refused, and the reply names the key. A blank `--title`, `--program` or program argument is refused too, so an empty shell variable never makes a new album.
  - A `--title` that a full album made from other prompts has is refused as in use. An album that got no track and has no audio in its folder gives its title up: the corrected script makes a new album under it, and the empty one is removed. An album that lists no track at all, not even a failed one, gives it up only while the voxd that left its tracks unmade still runs: another computer that shares the music folder may be making it. Otherwise it stays, and the new album gets the title and a number. When the empty album cannot be read or removed, `create` is refused with its title and id and what to do: `vox music remove` it, or give another title.
  - `vox music play <program>` takes an id, a name, or a style or mood, and the first that matches, in that order, decides. The options `--style` and `--vibe` are gone. A word that matches nothing is named in the refusal.
  - `vox music get <program> <dir>` always names its directory, where `~` is your home directory; `--dest` is gone. `get` and `remove` take a name as well as an id. `get` on an album with no finished track says so. Before, it always said "still generating".
  - `vox music list` and `show` say of an album that has no tracks, and is not being made, that none were made and to run `create` again.
  - The MCP server has one tool for each verb, `music_create` to `music_remove`, in place of the `music` tool and its `subcommand`. `music_play`, `music_show`, `music_get` and `music_remove` name the album with `program`, and `music_get` names the directory with `directory`.
  - The slash command is `/vox:music <verb>`, with the same verbs.
  - The daemon messages take the same verbs, so restart `voxd` after the upgrade.
- Upgrade the quality-gate dev dependency to `punt-oo-ratchet==0.19.0`. The limit on OO gaps goes from 4 to 0 and on coupling gaps from 23 to 13. `ConversationSender` and `ToolCalls` move into the conversation module, their only user, which keeps the design count within its limit.
- The settings have one name each in the control panel, the commands and their replies: **Notify** (Off, On, Continuous), **Voice** (Off, On; Off still plays chimes) and **Speaker**, the voice that speaks. `vox notify` takes `off`, `on` or `continuous`, and `vox speak` takes `off` or `on`; `vox notify normal` and `vox speak y` or `n` are refused. `vox notify off`, and `mic:notify` with `n`, turn off only the notifications and leave Vox enabled. `vox status` shows the same names, and its JSON form keeps its keys and values (PL-2806).
- Tracks play in the album's order, and playback stops after the last one. With repeat on, the first plays again. Several albums play one after the other, and a track finished while its album plays takes its place in the order. Next after the last track is refused with "No next track.", and its button is grey, unless repeat is on. Before, the next track was picked at random and the music never ended (PL-2540, PL-840).
- When a track that is playing leaves its album, the track with the next higher place follows it, and Previous goes to the next lower one (PL-2540).
- `vox music remove` and `mic:music_remove` work on any listed album. An album that is being made has its creation cancelled, and one that is playing or paused is stopped; then it is deleted. Before, both were refused (PL-2751).
- A new track gets a short name from the words that open its prompt, such as "Dreamwave" instead of the whole prompt, and no two tracks of an album share one. Its tempo and key are written to the file when the prompt gives them, and its length to the album's manifest (PL-2696).
- Lux shows the Music player's frame and its Services menu entry under the name "Vox Player" instead of `voxd` (PL-2497). The installed Lux must be 0.39 or later: an older one still shows `voxd`.
- The Music window has a new layout (PL-2694). At the top left is the cover, or a drawn music note when the track has none or nothing plays. Beside it are the track's name, the album with the place in it ("Night Drive  ·  2 of 12"), a bar that shows how far the track is and moves each second, and Previous, Play or Pause, and Next. Nothing moves when the music changes, starts or stops. In a window made narrower, or on a desktop with a scale of 2, the cover, the bar and the controls shrink to the room there is, and long names are cut to one line. Below are two tabs: **Music** lists the albums, and **Playing** lists the tracks of the album that plays, with tempo and key, and length, where they are known. The Playing tab is there only while an album plays or is paused. When it has no tracks to list it says why, and a read that failed is tried again by itself. The columns can be resized, and the playing album's row is highlighted. The colours follow the theme of Lux, light or dark. A change of the theme, of the text size or of the window's width shows within about two seconds, also while the music is paused. The window opens at 688 by 932.
- The Music window has no Stop button. Pause holds the music; `vox music stop` and the `music_stop` tool stop it.
- A click on the album that is playing or paused starts it again from its first track.
- When an album cannot be played, the Music window says why: its files cannot be read, it has no finished tracks, its first track is still being made, or it was deleted. A control that fails is named too, as in "couldn't pause".
- Vox now requires `punt-lux` 0.42 (at least 0.42.0, below 0.43) (PL-2705, PL-2923).
- Upgrade the quality-gate dev dependency to `punt-oo-ratchet==0.15.0`. Since 0.12 it finds problems the earlier version did not look for: classes that are really one function, classes with a single user, and modules with too much total complexity. On unchanged code that is 164 design findings and 8 complexity findings, recorded as allowances to pay down to zero (PL-2535). A change that adds one still fails. Its corrected cohesion score takes the coupling allowance from 82 to 24.
- Update dependencies: elevenlabs 2.86.0, openai 3.75.0, markdown-it-py 4.4.0, mypy 2.5.0, types-markdown 3.11.4.20261223, pyyaml 6.0.5, httpx2 2.18.2, fastmcp 4.2.11, truststore 0.10.5, audioop-lts 0.3.1 and the AWS credentials action 6.3.3.
- Previous on the first track starts that track again (`mic:music_prev`, `vox music prev`, and the player's button, which is no longer greyed out there). A paused album stays paused, at the start of the track. Before, nothing happened. The reply of both commands is now "Previous." on every track (PL-2694).

### Fixed

- A click on Music in the Lux menu right after you close the Music window always opens it again. Before, the click was lost when voxd was busy and read the close and the click together (PL-2923).
- In a call, Vox no longer asks you to confirm what you said. It ends with one short recap and does not ask whether anything is wrong with it; to change something, say so at any time. "Stop it" stops the worker you were just talking about, and when two are running and it could mean either, Vox asks which one. Before, it could stop both (PL-1915).
- After `/call`, your session acts on what you said in the call without asking you to confirm it, and asks only about what the call left open (PL-1915).
- `vox worker retire` works when the worker's project is a linked git worktree and, with `--force`, when that worktree is gone. Before, it refused both (PL-1915).
- A music script with very long prompts in a language that is not written in ASCII no longer loses the connection to voxd: a message may be 1 MiB, before 256 KiB (PL-2842).
- Text with a NUL character or half of an emoji is refused in a music script. Before, the first cut the text off in the file, and the second failed after the track was paid for (PL-2842).
- Long speech ends with 150 ms of silence, like short speech. Before, text over the provider's limit for one request ended with 300 ms. A long text that voxd already keeps in its speech cache has the old ending until it is made again (PL-2863).
- Turning Vox on or off no longer asks for permission, for you or your agent: `vox enable`, `vox disable` and `mic:enablement` run straight away. `vox disable --purge`, which deletes files, still asks. Run `vox enable` once to clear the old prompts from your own settings, or `vox enable --scope project` for the repository's shared ones (PL-2871).
- When a change of Notify, Voice or the vibe is refused, you see why. The control panel gives the reason, as in "couldn't save Notify: disk full", and the panel, `vox notify`, `vox speak` and `vox vibe` also show a warning that came with the refusal. `/mute` and `/unmute` report the error instead of confirming, and a `mic` call with a wrong argument shows the first line of its error. `vox status` shows the speaker as unknown, not "(default)", when `voxd` is not running (PL-2806).
- The Vox control panel closes at once when you click its ×, also while voxd is slow to answer. A setting changed just before is still saved, and the Vox menu entry opens the panel again without waiting. Before, the panel stayed on screen until voxd answered (PL-2779).
- The Vox control panel shows the right settings again by itself after Lux was slow, away or refused an update. Before, a setting changed and changed back while Lux did not answer could stay wrong on screen, and after one refused update the panel was no longer updated until you opened it again. It recovers the way the Music window does, and neither window opens unless you ask for it (PL-2796).
- A click on the Vox or Music menu entry that Lux does not answer, or that fails, is always logged as a warning or an error. Before, a click during a long outage left nothing in the log (PL-2796).
- After Resume, the position in the Music window and in `vox music status` moves on within about a second. Before, when mpv answered late, it could stand still for up to 10 seconds while the music played (PL-1773).
- An album whose folder is renamed keeps its id when another album takes the old folder name just then. Before, it could be taken for a copy and given a new id (PL-2796).
- The Music window shows a playback fault and its reason for as long as it lasts, as in "stopped: mpv could not be kept running" (PL-2726). Before, it showed the track as playing while mpv was missing or had failed, and gave no reason when an album ran out of tracks.
- A change made while Lux was away reaches the Music window by itself when Lux is back. Before, the window stayed out of date until the next change.
- A step, another album or a stop while mpv is being restarted takes effect at once when mpv is back. Before, the old track was loaded first for a moment.
- When mpv never starts, the fault says "mpv could not be started", not "could not be kept running", and its kind is `player_failed`.
- The Music window stays in use after Lux refuses one update. Before, Vox took any refusal for a closed window and stopped updating it. The refused update is sent again by itself, later each time, so the progress bar goes on. A slow Lux no longer holds up a click on the menu, a close or the bar (PL-2694).
- The Vox Player window shows an album's name as it was given: "Hard-Won Calm", not "Hard Won Calm", and "Detroit to Berlin", not "Detroit To Berlin". A name vox made itself still loses its time stamp and hyphens (PL-2694).
- Starting a coding worker just as the last running one ends no longer fails. tmux refuses a new session while its server shuts down, and vox blamed systemd for it; the start is now tried again.
- Stopping or restarting voxd no longer logs "mpv crashed". The service manager ends mpv together with voxd, and vox took that for a crash. An mpv that dies while voxd keeps running is still logged and restarted; the log line now comes 2 seconds later, with the restart.
- voxd no longer starts mpv again and resumes the music while it is stopping. That happened when a spoken reply held the stop open for more than 2 seconds.
- A paused album no longer moves on by itself when a track's file cannot be played. It stays on that track, with the fault shown in the status, until you resume, step, switch album or stop (PL-2694).
- Playing the album that is already playing, just as its first track ends, starts that track again. Before, the album could jump to another track instead (PL-2694).
- Stepping to a track that voxd cannot load stops the track before it. Before, the old track could play on under the new track's name.
- `vox music status` and the message of `mic:music_status` give the album's name, as the Music window does: "Hard-Won Calm", not `hard-won-calm-3bc817`. The JSON form has both, as `title` and `name`; `play` takes the id as before (PL-2694).
- While mpv is missing, failed or restarting, the status says "stopped:" and the reason. Before, it said "playing 1 of 3: mpv could not be kept running" (PL-2694).
- `vox music status` and the message of `mic:music_status` say when the player has a fault while an album is playing or paused. For a paused album held on a track that cannot be played, they say why and how to move on. Before, only the JSON form showed it, and it could show the fault of the track just left (PL-2694).
- A track whose file is missing, refused or not readable is skipped and reported with that reason. Before, the status and the log blamed mpv, and a file in a folder voxd may not read was tried again for ever.
- Next, Previous, a switch or a stop acts at once after a track that could not be loaded. Before, it waited up to 2 seconds.
- The status of a track that is no longer in its album says that it is playing or paused. Before, it said the music had stopped.
- `make install` installs the `punt-lux` that `uv.lock` pins. Before, it took the published one, and the Music window did not open when vox needed a newer commit.
- The log names the album of a track that cannot be played.
- When the Music window or its menu entry fails for an unexpected reason, the log also says where in vox: the file, the line and the function.
- The music window names the album, and its buttons work, while a track that is no longer in the album plays or is paused. Before, it showed "Nothing playing" with every button greyed out.
- A pause just as a track ends no longer lets the album move to the next track (PL-2694).
- Next and Previous start the album's first track when the current track is no longer in the album. Before, they did nothing.
- voxd no longer hangs, at its start or later, when an album folder holds a named pipe called `manifest.json`. It skips that album and the log says why.

## [6.0.0] - 2026-12-24

### Removed

- Code that handled files and daemons from earlier versions. If something from an earlier version is left over, delete it by hand; vox no longer looks for it.
  - Session start no longer deletes old command files such as `say.md`, `enable.md` or `model.md` from `~/.claude/commands`. That cleanup could also delete a command of your own named `say.md`, `speak.md`, `notify.md`, `enable.md` or `disable.md`.
  - `install.sh` no longer removes root-owned `__pycache__` folders left by an earlier `sudo vox daemon install`.
  - `vox call` no longer checks for a `voxd` too old for call IDs or briefs. The daemon's `call_start_scoped` and `call_stop_scoped` requests are gone; `call_start` and `call_stop` both require a `call_id`.
  - A voice agent registration missing any field is refused as invalid. An album manifest with no `id` is logged as unreadable instead of being skipped quietly.

### Changed

- The plugin hook that names the calling session on each `mic` call also names the directory the session works in.
- **Breaking:** A vibe belongs to the Claude Code session that set it. Before, all sessions in a repository shared one vibe, so setting it in one changed the voice of the others. `vox vibe` in a plain shell sets the repository's default, which a session uses until it sets its own. Ending a session keeps its vibe for when it resumes; `voxd` forgets a session unused for 30 days. The reminder count is per session too.
- The MCP server and the hooks keep no settings and read none from the repository's files: they ask `voxd` on each call. A change made in the CLI or the panel takes effect in a running session at once. With `voxd` down, hooks stay silent and log a warning, and `mic:status` reports the settings as unknown.
- **Breaking:** A new plugin hook adds the calling session's id to each `mic` tool call. `mic:vibe` refuses a call that names no session and says why; speech still works, in the repository's default vibe. The plugin and the `vox` command must be updated together.
- **Breaking:** Claude Desktop has no sessions, so `vox desktop install` registers the server as `vox mcp --sessionless`. Run `vox desktop install` again to set a vibe from Claude Desktop.
- `mic:unmute` with `vibe_tags` applies them to that call only. Before, they replaced the session's vibe tags.
- **Breaking:** `voxd` writes the session vibe. `vox vibe` and `mic:vibe` send the change to the daemon, as `notify` and `speak` do. `mic:vibe` keeps a change made while `voxd` is down and retries until it lands; changes made in parts (`auto`, then a mood) land in the order they were made. `vox vibe` needs a running `voxd` and exits 1 without one.
- `voxd` counts the prompts toward the automatic vibe reminder. The prompt hook asks the daemon to count, so two prompts arriving together are both counted. With `voxd` down the hook stays silent and logs a warning.
- Changes to the notification level, speech and vibe land in the settings the session reads. A session in a subdirectory with its own `.punt-labs/vox` reads that directory's settings; a change made there, from the CLI, the MCP tools or the panel, is written there, not at the repo root.
- **Breaking:** The Music player and the Vox settings panel float above Lux's tiled frames. Lux tiles every frame unless its sender sets the `floating` frame flag; both scenes now set it, so each opens at its own size. The Vox panel no longer declares a fixed size, so Lux fits it to its rows. Content, ids and handlers are unchanged. Vox now requires `punt-lux` 0.38, which has the flag and fits a floating frame to its content. The installed Lux must be 0.38 or later as well: an older Lux ignores the flag and tiles both frames.
- The daemon holds the voice selection. Provider, model and voice are one choice, kept per repo with a machine-wide default. One `select_voice` request changes at most one field and returns the whole selection with a result code. The CLI, MCP tools and panel use the same rules. With nothing stored, the daemon chooses the first usable provider in preference order, its first model and its default voice. A refused request leaves a saved choice intact.
- **Breaking:** `vox provider`, `vox model` and `vox voice`, the MCP tools of the same names, and the panel's three controls are thin clients of `select_voice`. `vox voice NAME --provider X` now exits 2: one request carries at most one of the three.

- **Breaking:** Speech uses the selection the daemon holds. `mic:unmute` without a voice, `vox say`, `vox rec new`, `mic:rec new` and hook speech send no provider, model or voice; the daemon fills them from the choice held for the repo (the machine default when the repo has none), and an explicit one wins for that request without changing the held choice. Before, switching provider, model or voice changed only the daemon's choice while speech was still prepared from `vox.md`, so it used the old voice, or failed when `vox.md` named no provider. The `voice`, `provider` and `model` keys of `vox.md` are no longer read for speech. `mic:status`, `vox status` and `vox voice` with no argument report the daemon's selection.
- Choosing a provider, model or voice saves the full selection, even when it matches the current default. If credentials disappear, Vox keeps the choice across restarts and refuses speech and recording through that provider. `vox status` and the panel show the problem. Restore access for the next request, choose another provider, or name one for a single request. Vox never replays failed speech. Only a default marked as automatic can switch providers on its own (`reselected`). Unmarked saved choices stay fixed.
- Personal `vox enable` and `vox disable` survive changes to the project's default. Personal enable installs its own guide and permissions. A project opt-out still overrides both scopes.
- **Breaking:** The package is organised into components: `punt_vox.core`, `client`, `daemon`, `mcp`, `cli`, `setup` and `plugins.claude_code`. Python import paths of the old flat modules changed. The `vox`, `voxd` and `vox-server` commands, the MCP tools and the wire protocol are unchanged.

### Fixed

- `/mute`, `/unmute` and every other `mic` tool act on the repository the session works in now. Before, they used the one the MCP server was started in, so after a session moved to another worktree `/mute` said it had worked and speech carried on. The same applied to the notification level, provider, model, voice, status and enable or disable.
- Changing the notification level in the panel or CLI preserves **Chimes only** and **Voice**, including when you select **Continuous**. `vox notify --json` reports only the notification setting it writes. The panel reads saved notification and mic settings even when `voxd` is unavailable.
- The Vox panel and Music player retry lost Lux connections and missing menu registrations until recovery or shutdown. Delays double up to 30 seconds. A crashed panel listener logs the failure immediately and restarts while its session is active. Reconnecting leaves closed windows closed.
- Closing the Music window or the Vox panel keeps it closed. Before, the next track change, play or pause brought the window back, and so did every voxd restart or reconnect to Lux. Only the menu entry opens a window, and it opens showing the current state. (PL-2140)
- `music play` by album id or saved name, and a bare `music play`, reply "♪ Playing" followed by the album's name. Before, they replied "♪ radio mode — full crate" while playing one album. A blank album reference is refused instead of playing every album. (PL-2247)
- An album's mood comes only from the `vibe` passed to `music on`, not from the session's vibe. With no vibe, the album is tagged and named by its style and the reply says so. (PL-2248)
- voxd finds albums again when a folder sync renames, adds or removes album folders while it runs. Before, play, list and remove failed with "album gone". `music remove` deletes every copy of the album, including sync conflict copies, and reports an error if one survives. (PL-2243)
- The panel line for the `provider`, `model` and `voice` tools shows the selection (`♪ polly · neural · Joanna`) and the result code of a refusal. The output hook treated the reply's `result` field as an envelope and printed `♪ error`.

- The development plugin's commands and music-create skill call the development plugin's own tools. Each command and skill has a `-dev` copy naming the `mcp__plugin_vox-dev_mic__*` tools, as the plugin standard requires; before, a command loaded from the working tree was allowed the installed plugin's tools instead. The release removes the copies from the tagged plugin and restores them afterwards.
- The Whisper speech checks filter out non-speech before transcribing. Without the filter, Whisper invented words for silence (" You" for silence alone, a whole sentence after speech ending in a pause), which failed a release's live check on correct speech.
- When the agent check sees no vox tool call, its failure now names the plugin's MCP server status at session start, whether the tool was offered to the model, and what the model said.
- The agent check no longer fails when vox's MCP server starts slowly. `claude -p` did not wait for a plugin's MCP server before the first turn, so on a cold CI runner the vox tool was not yet offered and the model ended the session without calling it. The check now sets `CLAUDE_CODE_MCP_STARTUP_WAIT_MS` so the first turn waits for the server, and its budget is $0.10, since a cold first run went past $0.05 after making its call.

## [5.3.2] - 2026-12-14

5.3.0 and 5.3.1 were tagged but never published to PyPI; this release is the first to carry their changes.

### Fixed

- The release's TestPyPI install check starts a PulseAudio server before it imports `sounddevice`. Importing `sounddevice` initializes PortAudio, and Ubuntu's PortAudio refuses to initialize when no PulseAudio server answers, so on a runner with no audio the check failed and blocked the PyPI publish.

## [5.3.1] - 2026-12-14

### Fixed

- Every generated music track now plays at the same loudness. ElevenLabs returns each track at whatever level the model produced, and two tracks of one album have measured 6.5 LU apart, an audible jump at the track change. voxd measures each track as it is made (ITU-R BS.1770, through ffmpeg) and applies one gain to bring it to -18 LUFS, never lifting its true peak above -1 dBTP. A track ffmpeg cannot measure keeps its level, and voxd logs why. The gain and the edge trim are applied together, so a track is re-encoded once.
- A track change no longer has up to a second of silence in it. The edge trim judged silence at -50 dBFS in the file, but music plays 13.3 dB quieter than its file, so a fade audible in the file was heard as silence. The trim now cuts what plays below -50 dB.

## [5.3.0] - 2026-12-13

### Changed

- `install.sh` has one form, which installs everything: the `--no-plugin` flag and the `VOX_NO_PLUGIN` and `VOX_NO_SYSTEM_DEPS` variables are gone, and an argument other than `--help` exits 2. The plugin step is skipped only when Claude Code (`claude`) is not installed; a missing `git` is installed. On Linux a missing `espeak-ng` is installed, instead of a warning telling you to install it. A missing `ffmpeg`, which `vox doctor` requires and Linux mpv packages do not bring, is installed (`ffmpeg-free` with dnf). A too-old mpv is upgraded through the package manager, and the install fails, naming the mpv on `PATH` and its version, only when that mpv is still older than 0.35.0 afterwards. apt refreshes its package lists once, before the first install, so a fresh Debian or Ubuntu container installs mpv. A package that cannot be installed stops the install with the package and the reason (no package manager, no Homebrew on macOS, `sudo` missing for a non-root user, or the install command's failure), never an instruction to install it yourself. A PortAudio library that is found but cannot be loaded counts as missing.
- `install.sh` reports "NOT ready" and exits 1 when `vox doctor` reports a failure or `vox daemon install` fails; it used to print "vox is ready!" after a failed `vox doctor`. That `vox doctor` checks the local install: it runs from your home directory with `VOXD_HOST`, `VOXD_PORT`, `VOXD_TOKEN` and `VOXD_BIND` unset, so neither a remote daemon nor the repo you ran the installer in decides the result. A root-owned `__pycache__` that cannot be removed stops the install with its directory, instead of failing later inside `uv tool install`.
- The standard install now includes everything `vox call` needs, so `vox doctor` no longer reports microphone capture as unavailable after a fresh install. `install.sh` installs `punt-vox[call]` (the `call` extra carries `sounddevice`) instead of bare `punt-vox`. On Linux it also installs the PortAudio library that `sounddevice` loads (`libportaudio2` with apt, `portaudio` with dnf or pacman), the same way it installs mpv: the install stops if PortAudio cannot be installed. macOS needs no step, because the `sounddevice` wheel includes PortAudio. The release's TestPyPI check installs `punt-vox[call]` and imports `sounddevice`. The README shows one command, the `install.sh` line, for installing and for upgrading. A missing `sounddevice` or PortAudio is reported as an incomplete install: `vox doctor` fails its microphone row and says to re-run `install.sh`.

### Fixed

- A call (`vox call`, scripted or by microphone) whose audio output cannot load is refused before it dials, reserves its trace or spends its call ID: a missing `sounddevice` or PortAudio is answered with the incomplete-install message, and a PortAudio that loads but will not initialize with a device refusal. A scripted call used to dial and fail at the agent's first word; a PortAudio that would not initialize got no reply at all.
- Every place voxd imports `sounddevice` (the call, the microphone probe, the device list, input capture) reports a missing package or library as an incomplete install, and voxd logs each one at ERROR with its cause in `vox.log`, including one met during a call already in progress, which used to leave no log line.
- The incomplete-install message says "is missing" only when the part itself is absent, and "could not be loaded" when it is present but fails to load (a missing dependency of `sounddevice` or of PortAudio). Directories are stripped from the cause it quotes; the full cause stays in `vox.log`.
- The release's TestPyPI check fails, naming the wheel, when TestPyPI's answer gives a wheel no https URL, instead of handing uv an empty install target.

## [5.2.1] - 2026-12-13

### Fixed

- `vox daemon install` and `vox daemon start` on macOS no longer report a failure while voxd starts fine. After launching voxd, vox used to restart it straight away with `launchctl kickstart -k`; launchd held that restart for 10 seconds, vox gave up at 10 seconds, and the install printed "Install failed" for a daemon that came up moments later. vox now launches voxd once, and waits up to 60 seconds for it to answer before reporting failure (vox.log showed launches taking up to 31 seconds). A real failure still exits non-zero and names the launchctl step that failed. A reinstall over a running daemon, directly or through `install.sh`, no longer reports a false failure from a slow launch.
- On Linux, `vox daemon install`, `start` and `restart` also wait up to 60 seconds for voxd to answer (it was 5 seconds for install, 10 for start), so a systemd unit that crash-loops on startup now takes 60 seconds to report failure.

## [5.2.0] - 2026-12-13

### Security

- The locked `filelock`, a transitive dependency, moves from 4.2.12 to 4.5.2.
  This closes 30 Dependabot advisories (5 medium, 25 low): two holders admitted
  to one lock, files overwritten, deleted or re-permissioned through planted
  paths, and lock waits that overrun their timeout on Windows. 4.3.0 is the
  first patched release. vox does not import `filelock` itself; it reaches the
  `roundtrip` test group through faster-whisper and huggingface-hub. (PL-2137)

### Removed

- The spoken confirmation of voice-call worker actions: the read-back, the
  wait for a spoken yes and the taint record behind them. The call agent's
  `start_worker`, `steer_worker` and `stop_worker` take effect when it calls
  them, in a briefed call and in an unbriefed one, like the handoff notes. The
  field checks, the project allowlist, the worker policy and the replay of a
  repeated request are unchanged. (PL-1779)

- The unused voice and language resolver. Default voice selection is unchanged.

- The unused append-log factory and stderr reporter from `PrivateState`.
  The shared observability package supplies the active append sink.

### Changed

- vox requires punt-lux 0.35, fastmcp 4 and mcp 2. voxd's Lux identity now
  names the machine it runs on, so voxds on two machines sharing one Lux hub
  each keep their own Music window and receive only their own Music menu
  clicks. Every machine that runs a Lux hub needs Lux 0.35 or later. (PL-1366,
  PL-1267, PL-2136)
- The MCP server runs on standalone fastmcp 4. Mic tool names, arguments,
  descriptions and replies are unchanged, but fastmcp words its errors
  differently: a failing tool reports `Error calling tool 'unmute': ...`, a bad
  argument value `1 validation error for call[notify] ...`, and an unknown tool
  `Unknown tool: 'name'`.
- fastmcp's log records, including a failing tool's traceback, now go to
  `vox.log` at vox's configured level instead of a stderr that MCP and voxd
  processes discard. A refused mic call logs one line naming the tool and the
  error class, never the caller's argument values.

- Enable and disable refuse a symlink at `.claude`, `.punt-labs`, the settings
  file or `.gitignore` even when it stays inside the repository. A dotfile
  manager such as stow or chezmoi that links `.claude` into the repo is
  affected: link only the files in it that vox does not write, or enable vox
  from the real directory.

- The layers, design and goal checks gate every change, as the oo-ratchet guide
  sets out. `make check-layers` fails on a forbidden import missing from the new
  `.punt-labs/oo-ratchet/layers-baseline.json`, which records the 120 that exist
  today and may only shrink. `make check-design` replaces the report-only
  `make design-shadow` and fails when a change adds a gate-capable design
  finding. `make check-goal` fails when an enforced check is over its `allow`
  (design-advisory only reports), and warns when a change raised one. All three run in `make check`, in the PR job against
  the merge base and after a merge on `main`, where the oo, coupling,
  suppressions and layers checks now also pass `--tripwire`. The goal
  allowances were 0 for every check and could never be met; each is now the
  measured count (layers 120, design 75, design-advisory 162, oo 5, coupling
  128, suppressions 170) and is lowered as gaps are removed. The commit hook
  also runs `check-layers`, and the ratchet commit checks now also run when
  `pyproject.toml` changes.

- The hook command (`punt_vox.hook_cli`) and the `vox` CLI (`punt_vox.__main__`)
  no longer load the daemon (`punt_vox.voxd`) or the provider package
  (`punt_vox.providers`) when they start. The contracts both sides use moved out
  of those packages: `provider_credentials` and
  `provider_credential_requirements`, `hook_context_projection`,
  `types_worker_deadlines`, `types_programs.mpv_version` and
  `types_voice_call_catalog`. `vox call teardown` priced its wait by importing
  the daemon's tool catalog at run time, which loaded 39 daemon modules; it now
  reads the tool names from `types_voice_call_catalog`. Vox modules loaded by
  importing each entry point in a fresh interpreter, before and after:
  `punt_vox.hook_cli` 72 to 71 and `punt_vox.__main__` 225 to 221;
  `punt_vox.server` (105) and `punt_vox.client` (34) already loaded neither.
  The subprocess test `tests/test_client_import_weight.py` fails if any of the
  five entry points, or any of these run paths, loads the daemon, the provider
  package, `boto3`, `botocore`, `elevenlabs`, `openai`, `pydub` or
  `sounddevice`: `vox --help`, `vox version`, the Stop hook in voice mode and in
  chime mode, the MCP `status` tool called in process, the teardown budget, and
  the provider proposal with an ElevenLabs key set. One exception, by design:
  `vox desktop install` without `--provider` checks AWS credentials through
  `boto3` and loads it when `TTS_PROVIDER` names polly or when no ElevenLabs or
  OpenAI key is set.

- Upgrade the quality-gate dev dependency to `punt-oo-ratchet==0.11.1`, which
  requires openai 3.62 or newer. Its commands are a noun-verb tree: `oo
  check|update|show|rebaseline`, `coupling check|update`, `suppressions
  check|update` and `design diff|list`. The Makefile targets (`check-oo`,
  `update-oo`, `check-coupling`, `check-suppressions`, `report`) keep their names and call the new spellings. The gates exit 2
  when they cannot read all of their input (an unparseable or unreadable
  module, an unlistable directory) instead of scoring what they could read,
  `oo rebaseline` requires `--reason`, and a baseline is written atomically
  with its audit line. 0.11.0 refused vox's `oo-audit.jsonl` over a
  hand-written entry from August and failed the OO check on any change to
  `src/`; 0.11.1 drops that entry's value, as 0.10 did, so vox pins 0.11.1 and
  no baseline or audit file was edited.

- `vox call teardown` waits for the whole tool catalog, which now holds
  `note_handoff`, instead of a count written into the code. (PL-1779)

- The voice-call speaker no longer clicks when agent audio runs dry
  mid-utterance, when the caller barges in (the fade now sounds before the
  device is released), or when a response ends. The daemon fades the last
  samples to zero over 3 ms at a cut and blends the first 3 ms back in when
  audio resumes, with no added latency; audio that never runs dry plays
  unchanged. The `PCM stream closed` log line counts underflows only when the
  same utterance resumed after a silence (with total and longest gap at any
  length), counts pauses at tool calls and between utterances as `idle_gaps`,
  and shows the silence a stream ended in as `trailing_gap`; before, it counted
  every silent 20 ms block and read in the thousands on a long call. A hang-up
  or barge-in no longer waits on a stalled audio device, and a cancelled close
  still releases it. Call status now tells an operator what happened to the
  last reply: after a remote hang-up the call stays `live` until the reply has
  played out and then settles once, to `ended` or `failed`; a device that
  stopped or stalled fails the call and names the cause; a device that only
  confirmed late, or was lost before a barge-in or a caller hang-up, adds a
  non-fatal `note` that `vox call` prints as a `note:` line. (PL-1757)

- The voice agent's `worker_status` tool now says what a worker is doing from
  the hook events voxd already collects: a state (`working`, `blocked`,
  `idle`, `finished`), the tool in flight, the files being touched, an open
  failure, and seconds since the last event. The old registry value moves to
  a `lifecycle` field. `make verify-call` places a worker and checks this live,
  and the call report keeps every turn of the call instead of the last 20. (PL-1724)

- `make test` and `make test-push` default to four pytest workers. Override
  the count with `PYTEST_WORKERS`, e.g. `make test PYTEST_WORKERS=auto`. (PL-1627)

- Point agent guidance, rules, and docs at the punt noun-verb CLI
  (`punt repo audit`, `punt repo scan-pii`, `punt release run`); needs the
  punt-kit CLI cutover. (PL-1519)

- Reuse the ElevenLabs voice catalog across syntheses with the same API key,
  so repeat voice-name lookups do not add a network request. (PL-1561)

- `vox music list` reads saved album manifests off the daemon event loop, so
  listing a large catalog does not delay unrelated requests. (PL-1546)

- `vox say` and `vox rec new` share how they prepare synthesis settings and
  text segments. Command behavior is unchanged.

- `vox music get` reads album metadata off the daemon event loop so slow disks
  do not stall other requests. (PL-1539)

- `vox rec get` streams recordings to disk instead of keeping the entire
  download in memory. It still verifies the download before saving it. (PL-1484)

- Clarify in CLI help and docs that same-text recordings without `--name`
  replace the earlier take and that distinct names keep takes separate. (PL-1486)

- Separate panel provider/model roster fetches and atomic commits from scene
  orchestration without changing selector behavior. (PL-837)

- Resolve non-repo config locks and SessionStart panel logs through the shared
  per-user paths without moving them. (PL-1444)

- Vox call now has one implementation. The CLI and plugin both use
  the daemon's ElevenLabs call and persistent workers. Retired the former
  pi call, its context snapshot and summary handoff, and its prompt lock.

- `ToolReply.from_wire` reads the tool runner's error once at the call
  boundary; main's `ToolAnswer` and `BossTools` are unchanged. (PL-1491)

- Use advisory Ruff and shellcheck feedback on agent edits, blocking staged
  lint and quality ratchets at commit, and the full quality gate at handoff
  through the Ethos `vox-python` check set.

### Fixed

- A trailing-sign amount beside an em dash is spoken with its currency. `wait—5€`
  gives "wait—5 euros", `10€—20€` gives "10 euros—20 euros", `a/b—5€` gives
  "a/b—5 euros", and `5€/month` gives "5 euros per month". A word that is a path
  or a URL (starting `/`, `./`, `../`, `~`, a drive letter, or holding `://`)
  keeps its amount as written, and a sign is never moved unless it is then
  spoken. A currency word that names another currency, as in "The 5€ won by
  Anna", no longer drops the sign. The same rules apply without a dash: `5€/month`
  is spoken "5 euros per month", `5$'s worth` "5 dollars worth", `5 million€`
  "5 million euros", and `5€ euros` "5 euros". (PL-1845)
- When vox is off in a repository, a mic tool's reply is accepted by MCP
  clients; before, a client rejected it for carrying no structured output.
- A voice-call documentation lookup that DeepWiki answers with an HTTP error or
  a protocol error is spoken as the lookup failure, and `vox.log` records the
  error class and code, never the upstream text.
- Disabling, purging and withdrawing a rule no longer delete through a symlinked
  `.punt-labs` or `.git/info`: removals go through directory descriptors that
  never follow a link. A new shared file (`CLAUDE.md`, `.claude/settings.json`,
  `.punt-labs/vox/`) is created 0644 and a new personal file
  (`CLAUDE.local.md`, `settings.local.json`, anything under
  `.punt-labs/local/`) 0600, whatever the umask, so a strict umask keeps
  personal files private; the umask is never read, because reading it could
  briefly make a racing thread's files world-writable. A named pipe at a lock
  path is refused instead of raising a traceback, a refused link says which
  path is a symlink, and the host rule is checked again by file identity on
  the directory the write lands in.

- `vox enable` and `vox disable` decide and write the host target (`CLAUDE.md`,
  `AGENTS.md` and the like) under the lock, through directory descriptors that
  never follow a link, so a link or directory swapped in after a check is
  refused instead of written through. A preflight checks every path they write
  before the first write or lock file is created. A `CLAUDE.local.md` link to a
  case-aliased spelling of its own directory, or under an unreadable parent
  directory, is no longer wrongly refused.

- `vox enable` and `vox disable` no longer write through a `CLAUDE.md` or
  `CLAUDE.local.md` that is a symlink leaving its directory. A link to a file
  outside the repo, a link to a directory, and a dangling chain that climbs
  with `..` are refused, naming the link, and nothing is changed. A link that
  stays inside its directory, such as `CLAUDE.md -> AGENTS.md`, still works.
  (PL-1967)

- The permission rules `vox enable` registers ask before exactly the install,
  enablement and MCP-server commands: `vox install`, `uninstall`, `enable`,
  `disable`, `mcp` and `desktop`, and the MCP `enablement` tool, which the
  broad `mcp__plugin_vox_mic__*` allow rule had covered without asking.
  `vox cache` and `vox daemon` no longer ask. `vox disable` removes the same
  rules. A settings file written by an earlier vox keeps its old
  `Bash(vox daemon:*)`, `Bash(vox cache:*)` and `Bash(vox -*)` ask rules;
  delete them by hand. (PL-2040, PL-2085)

- A test now proves that `vox disable --purge --scope local` refuses, and
  deletes nothing, when `.punt-labs` is a symlink to committed files. (PL-1860)

- The lock file resolves `av` 18.1.1. PyPI yanked 18.1.0, which the roundtrip
  test group used through faster-whisper, for memory corruption. (PL-1974)

- A subagent's `Stop` event no longer asks for a spoken summary when it
  carries an `agent_id`. Each `Stop` logs its `agent_id` and `agent_type` so a
  real session can confirm Claude Code sends the field.
- Every hook log line starts with `[repo=<name> session=<id>]`, including the
  detached chime and context-relay processes. The spoken repository name is the
  repository's, not the worktree folder's.
- A linked worktree reads `notify`, `speak`, `voice`, `model` and `provider`
  from its own `vox.local.md`, then the main checkout's, then the tracked
  `vox.md`, so a subagent worktree follows the main checkout's silent setting.
  The tracked `vox.md` no longer carries personal values.
- `vox notify normal` on a first init writes `speak: "y"` only when no layer
  sets `speak`.

- A pasted terminal block or `<pasted_content>` tag is no longer the goal a
  session call opens on: the goal is the person's own words outside the paste,
  and the opener never speaks a tag. (PL-1779)

- `make verify-call`'s completed briefed call no longer answers before the
  question is asked: the scripted caller acknowledges the opener, waits for the
  question, then answers. (PL-1779)

- The auto-vibe reminder no longer fires, and its cadence counter is no longer
  written to `vox.local.md`, while notifications or speech are off. Muting now
  silences the every-fifth-prompt "Vibe check" context as well as speech.

- Stopping a worker whose pane is still part way through exiting no longer fails
  with a bare `[Errno 1] Operation not permitted` on macOS. The stop waits out
  the pane's exit within its budget, and a pane that stays alive past the budget
  reports "Worker pane did not exit after stop" rather than a bare `ps` timeout.

- Vox asks git about one repository only and never treats a git failure as an
  answer. The guard that keeps personal settings out of git used
  `git -C <dir>`; when git rejected that directory it answered for the
  enclosing repository, wrote ignore rules into that repository's
  `.git/info/exclude`, and then accepted the file as ignored. It now fails for
  such a directory and writes nothing outside it. `vox disable --purge`
  refuses when git cannot read the repository, where it used to delete tracked
  files. A settings write in a repository git cannot read writes no ignore
  rule and returns a `warning` in the `mic` reply, which the panel shows; the
  rule is added on the next write once git answers. A `vox.local.md` that is
  tracked in git gets no rule and no warning. Ignore files are read and
  replaced only as regular files, under a lock, so a planted symlink is never
  written through. `mic:notify`, `mic:speak` and `mic:vibe` return a clean
  error when another vox process holds the lock, and change the session only
  after the write lands. Six tests that failed when pytest's temp directory
  was inside a checkout now pass anywhere. (PL-1848)

- Keep scaled currency units next to em dashes and possessives, and keep
  amounts separate when a pause tag is stripped. Amounts after prose and an
  em dash, amounts in quotes or parentheses beside an em dash or a pause tag,
  and a possessive on a rate word (`$5/process’s`) are spoken too, and
  `5.50€ million` reads like `€5.50 million`. A range whose dash follows a
  pause tag stays a range. (PL-1606)

- A first settings write in a Git checkout ignores `vox.local.md` and its locks
  even before `vox enable`, including when `vox.md` is already tracked. (PL-1605)

- Stopping or replacing voxd no longer depends on the terminal width. `ps`
  cut the daemon's command line at `$COLUMNS`, so with a long install path
  and `COLUMNS=80` a live voxd read as "not voxd" and was left running.
  The process probes now pass `ps -ww`. (PL-1607)

- Remove temporary synthesized audio when writing it to the daemon cache
  fails, while still reporting the cache error.

- `vox daemon status` asks voxd for health first, through the port voxd
  published in `serve.port`, with a reserved share of its deadline that the
  `lsof`/`fuser` attribution probes cannot consume. On a loaded Mac, where
  `lsof` walks every open file, a voxd that answers is now reported running
  instead of `unknown (cannot run lsof: ... timed out)`. When both steps
  fail within the deadline, the `unknown` reason names the probe that
  failed and what the health request before it came to. voxd now publishes
  `serve.pid` beside `serve.port`, and the token goes out through that door
  only when this user's own `serve.port` names the service port, its
  `serve.pid` names a process that is alive, this user's, running voxd and
  itself holding the listener, the bind is loopback and the port accepts a
  connection: a port file left by a crash, or by a voxd whose socket is
  already closed while it shuts down, cannot send the token to whatever
  binds the port next. voxd unpublishes both files first thing on
  shutdown, before its workers and players are torn down. (PL-1497)

- A vox call now uses the system's current default microphone and output
  device, not the ones voxd saw when it started. Headphones connected after
  the daemon came up are used for both legs without a restart; the daemon
  logs the input device, the output device, and a warning when the two are
  different hardware, the configuration that feeds the agent its own voice.
  (PL-1619)

- The vox call agent ends the call when asked. Saying goodbye, or asking it
  to end the call or hang up, gets one short closing sentence and then the
  agent's built-in `end_call` tool; the daemon treats that as a normal end,
  and `vox call status` reports it as `call ended by agent` (`ended_by:
  agent` in `--json`) while the daemon logs `Call ended: ended by agent`. An
  `end_call` the agent skipped, or the provider blocked, is not its hang-up.
  The agent registration changed, so run `vox call teardown` once before
  the next call. (PL-1620)

- Speak standalone comparisons such as `x < 3` and `x != y`. Bare `<`
  and `>` require a number and only accept numbers or single-letter
  operands, leaving word breadcrumbs such as `Settings > Voice` alone. (PL-1610)

- Speak inline Markdown images' alt text instead of their source filenames,
  including images used as link labels.

- `start_worker` gives up on `git worktree add` after 90 s with a spoken
  error instead of hanging the call. A launch that fails returns its error
  at once and discards its own worktree and branch in the background, off
  the worker lock; a discard that was skipped because the pane would not
  stop, or that failed, is retried on a later `stop_worker`. The client's
  start budget is derived from that deadline plus a margin, so a start that
  runs to the deadline still hears the reason. (PL-1496)

- Speak spaced currency scales such as `$1 million` as “1 million dollars.”

- `vox say --from` and `vox rec new --from` reject a segment whose text has an
  escaped lone surrogate (such as `"\ud800"`) as an invalid segments file:
  one usage error, exit 2, before any segment is spoken or recorded. (PL-1611)

- The first setting written from a Git repo's subdirectory now goes to the
  repo root's `.punt-labs/vox/` when no config exists yet. (PL-1601)

- A setting write (`vox notify`, `speak`, `vibe`, `model`, `provider`,
  `voice`, or the matching `mic` tool) from a git repo nested in a workspace
  no longer edits the workspace's config. The repo gets its own
  `.punt-labs/vox/` config, seeded from the inherited one so only the
  written setting differs, and reads it from then on. A nested repo with no
  config of its own still reads the workspace's. (PL-1598)

- `vox say` and `vox rec new` reject a positional TEXT argument combined with
  `--from` instead of silently using the file. (PL-1599)

- ElevenLabs v3 applies the session vibe cue to every chunk of long speech.
  Inline cues stay where they were written. (PL-1577)

- `vox desktop install --provider` rejects unknown providers and shows how to
  set the suggested provider in Claude Desktop instead of claiming it was set.
  (PL-1594)

- Hooks on machines without `jq` decode the payload's `cwd` instead of
  cutting it at the first quote, so a repo path with a quote, backslash or
  non-ASCII name no longer silently drops the Stop and other notifications.
  (PL-1595)

- Warn when ElevenLabs ignores a non-default speech rate in `vox say`,
  `vox rec new`, and the corresponding MCP and daemon replies. (PL-1570)

- Selecting Continuous notifications in the Lux Vox panel switches Mic Mode
  to Voice, matching `vox notify continuous`. (PL-1574)

- OpenAI voice listings and validation follow the selected model. The
  `gpt-4o-mini-tts` roster includes marin, cedar, ballad, and verse. (PL-1568)

- SessionEnd resets the auto-vibe counter even when notifications are off
  (`notify=n`), so the count no longer carries into the next session. (PL-1567)

- `vox say` and `vox rec new` report `Error: empty text after normalization`
  when the requested model leaves nothing to synthesize, without contacting
  the speech provider. (PL-1566)

- `vox cache status` and `vox cache clear` accept `--json`, `--verbose` (`-v`),
  and `--quiet` (`-q`) after the subcommand. (PL-1560)

- Unknown voice errors identify the unrecognized name and suggest each
  available voice once, without listing lookup aliases separately. (PL-1550)

- `vox doctor` accepts `--json`, `--verbose` (`-v`), and `--quiet` (`-q`)
  after the command. (PL-1554)

- `vox rec new --name` rejects a whitespace-only name with
  `Error: recording name must not be empty or whitespace` instead of storing a
  recording whose id lists as a blank row. Existing blank-named recordings
  can still be played, fetched, and removed. (PL-1557)

- A config write that is refused, such as `vox voice` with no provider set,
  no longer leaves a lock file or empty `.punt-labs/` directories behind.
  (PL-1552)

- `vox music pause` and `vox music resume` report "Nothing playing." instead
  of claiming success when music is off. (PL-1553)

- `vox music next` and `vox music prev` report "Nothing playing." instead of
  claiming success when the last queued start or stop projects music to be off
  (or music is already off and neither is queued). (PL-1559)

- `vox model` and `vox provider` prefix invalid-name errors with `Error:` in
  text mode. JSON output is unchanged. (PL-1549)

- `vox daemon status --json` and `vox doctor` report the actual listening port
  when `voxd --port 0` lets the operating system choose a port.

- `vox voice` and `mic:voice` reject unknown voice names without changing the
  saved voice. Raw ElevenLabs voice IDs still work. (PL-1551)

- `vox --json rec` reports operational errors, including an unavailable daemon,
  as JSON on stdout, matching `vox --json music`. (PL-1538)

- `vox say --from` and `vox rec new --from` validate the segment file before
  selecting a TTS provider. Invalid JSON errors name the file and location.
  (PL-1541)

- Partial album export confirmations in Claude Code show the number of skipped
  tracks instead of listing every filename. Export details still include the
  filenames. (PL-1540)

- `vox enable` ignores untracked runtime locks in the host repo. Existing
  tracked lock files stay tracked. (PL-1489)

- `vox rec list` lists large recording stores without exceeding WebSocket frame
  limits or blocking other daemon requests while it scans the directory.

- `vox say` and `vox rec new` reject whitespace-only text with `empty text`,
  like `''`, instead of sending it to the provider and failing with
  `operation failed`. (PL-1547)

- `vox say --from` and `vox rec new --from` now reject a segments file with
  no text (`[]`, `[""]`, `["  "]`) as a usage error instead of exiting 0
  having said nothing, and skip whitespace-only segments instead of failing
  the run. (PL-1483)

- `vox enable` adds `.punt-labs/vox/vox.local.md` to the repo's `.gitignore`
  (once, after any existing rules), so machine-local session state is never
  committed. A symlinked `.gitignore`, which git does not read, stops enable
  with an error instead of being written through. (PL-818)

- `vox voice <name> --provider <provider>` rejects an inactive provider
  without changing the active provider or saved voice. (PL-1487)

- `vox music get` and `mic:music get` now export an album's surviving tracks
  when a track file was deleted out of band, naming each skipped track
  instead of failing the whole export. (PL-1476)

- A vox call now opens with the agent speaking first. It says it is Vox,
  that it starts, steers, checks and stops coding workers, and names the
  allowlisted repositories, or tells you to run `vox worker allow` with the
  repository path when none is. Away updates follow the greeting. (PL-1495)

- A live `vox call` whose microphone delivers only silence for its first
  3 seconds (macOS denying the microphone to the daemon's process) now fails
  with a message naming the cause and the two remedies, instead of sending
  silence to the agent. The daemon logs each call's start, input mode, echo
  declaration, input device, first-second capture level, every tool call
  with its outcome, and the end with duration, tool call count and trace
  path. (PL-1491, PL-1494)

- Tag radio skips saved albums deleted from disk while the daemon is running
  and plays the remaining matches. (PL-856)

- `vox call --script` on a file that is not UTF-8 now gives a usage error
  telling you to save it as UTF-8, instead of a `UnicodeDecodeError`
  traceback. `vox say --from` reports the same message. (PL-1472)

- Speak trailing currency signs on standalone prose amounts (`5€`, `12.50$`)
  as money. For dollar, euro, and pound decimals, say cents or pence explicitly
  with either sign position so speech engines do not misread the fraction.
  Amounts with an attached scale (such as `$1.5million`) and ranges without a
  currency sign on the second endpoint (such as `£.50–1.25`) keep decimal
  wording. Decimal commas and inline code are unchanged. (PL-1473)
- Speak euro amounts such as `€1,50` and `1,50€` as euros and cents. Commas
  with three-digit groups still mark thousands, and other currencies and
  inline code are unchanged. (PL-1535)
- Speak dotted thousands in euro amounts with a two-digit decimal comma,
  such as `€1.234,56` and `1.234,56€`, as euros and cents. Dot-only amounts
  such as `€1.234` keep their existing reading. (PL-1536)
- Speak the percent sign of a number or range, such as `5%`, `.5%` and
  `85%–90%`, as "percent" instead of dropping it, so `5%` no longer sounds
  like a bare `5`; a range's dash is spoken as "to" ("85 percent to 90
  percent"). Modulo, format codes, identifiers and paths are unchanged.
  (PL-1603)

- `vox doctor` now confirms each configured provider with an authenticated
  live call. A present but rejected ElevenLabs or OpenAI key, or expired AWS
  credentials, now reports not ready with the provider's reason instead of
  `ready`, and is never the preferred provider. (PL-834)

- Lux scene trees and patches now report themselves as unhashable while
  retaining structural equality.

- Local `vox daemon` lifecycle commands ignore invalid `serve.port` hints
  and no longer crash while clearing a stale hint with thousands of digits.
  (PL-1432)

- `vox daemon install` (and `install.sh`) no longer replaces a key stored in
  `keys.env` with a different value from the installing shell, which could
  swap a working key for a revoked one and fail speech with HTTP 401. The
  stored key is kept and the install output names it; `vox daemon install
  --rotate-keys` replaces it and reports each key it replaced. AWS key pairs
  and session tokens are kept or replaced together, and rotation needs a
  whole new key pair from the shell. Values are never shown.
  Settings (`TTS_PROVIDER`, `AWS_PROFILE`, `AWS_DEFAULT_REGION`) still
  follow the shell. (PL-1322)

- `vox status` reports the running daemon's live log level after `vox log`,
  or `unknown` when the daemon can't report it. (PL-854)

- `vox status` and `vox status --json` report Claude Desktop as
  `platform unsupported` instead of failing on platforms where Vox cannot
  locate its config. (PL-804)

- Reject malformed daemon discovery ports before connecting, so status reports
  an unknown daemon state rather than mistaking it for a stopped daemon. (PL-1421)

- Keep the daemon responsive to other requests while it hashes a large store
  file before sending it. (PL-1430)

- Stop hashing a download when the daemon receives a WebSocket disconnect,
  including while the request is still waiting for a digest slot. (PL-1433)

- Treat non-object JSON replies from voxd as protocol errors. Instead of
  crashing, `vox status` reports `unknown`. `vox daemon status` reports
  `unresponsive` for an identified local daemon and `unknown` for an
  explicitly configured endpoint. (PL-1422)

- `vox say --provider <other>` without `--voice` now uses that provider's
  default voice instead of failing with `VoiceNotFoundError` on the saved
  voice of the configured provider. (PL-799)

- `vox doctor` probes the output dir with a private, uniquely created
  temporary file, so it no longer overwrites or deletes an existing
  `.doctor_test` file or writes through a symlink of that name. (PL-1431)

- Fall back to `~/Music` instead of aborting when Linux's XDG user-dirs file
  is not UTF-8. (PL-1429)

- Preserve currency and signs when speaking attached amounts, rates, compact
  amounts, and price ranges such as `-$5off`, `$5/month`, `$10k`, and
  `$5-$10`. (PL-1414)

- `vox say`, `vox rec new`, and voice listings from `vox voice` use the
  repo's configured provider unless given an explicit `--provider` flag.
  `TTS_PROVIDER` only guides provider selection during setup. To override
  the model for one request, use `--model` instead of `TTS_MODEL`.
  (PL-1151, PL-1150)

- Speak inline-code amounts such as `$1` literally without changing prose
  prices. (PL-1413)

- `vox status` reports the daemon as `unknown`, not `not running`, when vox
  cannot tell: an unreadable or malformed `serve.port`, a malformed
  `VOXD_PORT`, a rejected handshake or a bad reply. Only a refused connection
  or an unpublished local `serve.port` is `not running`. (PL-1187)

- Updating settings preserves existing CRLF line endings and the Markdown
  body. (PL-1142)

- `vox status --json` reports `config unreadable` instead of crashing when the
  Claude Desktop config contains invalid UTF-8. (PL-1420)

- `vox call stop` and foreground hangup no longer stop a replacement call
  that started after the original call ended. (PL-1380)

- Pause the vox music player during a call and resume after it ends, without
  starting music that was already paused or stopped. (PL-1374)

- Hooks no longer hang when given a relative working directory outside a Git
  worktree. (PL-820)

- A `serve.port` holding bytes that are not UTF-8 no longer crashes vox
  with a traceback where it reads the file: `vox daemon status` (with no
  voxd on the service port) reports `unknown` with "invalid UTF-8", and
  `vox daemon install`, or `uninstall` when it stopped no voxd, fails with
  that message. (PL-1189)

- `vox doctor` warns when an older systemd cannot launch call workers
  from the Vox service. These workers require systemd 254 or newer. (PL-1332)

- Queued speech and recordings keep their audio even if the original entry
  is evicted from the speech cache. (PL-1191)

### Added

- `vox worker retire <worker-id>` (RPC `worker_retire`) retires a finished
  worker: it removes the worker's worktree and its `vox-worker/` branch, then
  clears its record from the registry and from disk, and reports what each
  step did (`worktree removed`, `worktree already absent`, `branch deleted`).
  A stop keeps all three; retire is the explicit step that discards them. The
  cleanup job decides, right before it deletes, whether the work may go: it
  refuses a worker still running, and any worker whose branch or worktree
  `HEAD` (a detached `HEAD` included) holds commits the repository's default
  branch lacks, whose worktree has uncommitted changes, or which holds
  git-ignored files such as `.env` or a scratch `.tmp/`, naming which. The
  default branch is origin's `HEAD` target, else the branch the repository has
  checked out; with neither the retire refuses. `--force` discards the work
  knowingly, and also clears a worker whose repository is gone. The consent
  is a field of the queued job, never a property of the worker: it dies with
  its job, so a failed retire, a cancelled client, a thread that cannot start
  or a restarted daemon never leaves a forced discard for the next ordinary
  stop. Retire always runs the full check, a failed launch included; only a
  stop's own automatic discard treats a failed launch as debris. Retires of one
  worker run one at a time, each answered by its own request, and a retire
  waits for a job parked behind a busy cleanup lane. The check also refuses
  edits hidden by `assume-unchanged` or `skip-worktree`, commits reachable only
  from the `HEAD` reflog, a checkout with files and no git index, and a
  checkout that does not belong to the registered repository, one with
  initialized submodules and a locked one. The reflog is read whole, from the
  project's own administrative entry, so detached commits count even when the
  checkout directory is gone. A refusal is recorded under its own marker, so
  a later ordinary stop never turns it into an automatic discard (a failed
  retire is recorded the same way), and a pending discard is run only by a
  job of the mode that asked for it; a restart drops a person's pending
  request. A failed launch's directory with no index is debris only when
  every file in it is empty or identical, in content and mode, to what the
  branch tracks; any other file, or a directory that is its own repository,
  refuses. Relative `gitdir` links are resolved. Sparse-checkout files absent
  from disk are not edits, but a skip-worktree file whose content, mode or
  type differs is. The history is checked in one call. A branch checked
  out in any worktree is never deleted, the worker's own branch is never the
  comparison target, and a forced retire with the repository gone deletes only
  a directory that is still the worker's own checkout, forced or not. Nothing
  is removed when another worktree has the branch checked out, and a failed
  removal keeps git's entry and the branch in force mode too. Files that
  appear between the check and the removal keep the checkout. A clean
  `assume-unchanged` file is not an edit; a deleted or changed one is. The
  merge state in `vox worker list` reads the branch alone. Without
  `--force` the removal is a plain `git worktree remove`; work written after
  the check keeps the worktree: after a failed removal nothing else is
  deleted, and the branch goes only if it is still at the commit the check
  saw. A cancelled reply still clears the record, and
  a failed harness cleanup keeps it. A step that fails keeps the record
  registered with the reason and the steps that did run, so a later retire
  retries.
  `vox worker list` shows `branch_merged` and `unmerged_commits` for each
  finished worker, and `branch_merged: null` with `merge_state_error` when git
  cannot answer within the listing budget. A squash-merged branch counts as
  unmerged: its commits never reached the default branch. An unknown worker is
  now reported as `no such worker`.

- `vox enable` writes an inventory, `.vendored-manifest`, beside the guide it
  deposits (`.punt-labs/vox/` for project scope, `.punt-labs/local/vox/` for
  local scope). It lists the files vox shipped there. `vox enable --refresh`
  replaces only those files and removes one a newer vox no longer ships; it
  never touches `vox.md`, `vox.local.md` or a lock file. The first enable that
  writes the inventory adopts a guide already there and warns when it differs
  from the shipped copy, naming it, because `--refresh` will replace it. An
  inventory that names a protected file, under any case or Unicode form, or
  that is a directory or a pipe, is refused before anything is written.
  (PL-2039)

- A session call now holds the conversation, not just its last message. The
  system prompt carries a seed: the person's current focus, the last reply, what
  is open, and the newest exchanges whole, newest first, as many as fit 30,000
  bytes. That limit was measured with live calls (seeds up to 30,110 bytes,
  reply latency 585 to 716 ms with no trend). A new read-only `session_history`
  tool lets the agent page back through the whole session or search it, for the
  call's own session only. The agent answers from the seed when it holds the
  answer and calls the tool for anything older. The hook store keeps every
  turn the hook delivers, whole (the prompt and the turn's newest reply), with no
  cap of its own on what a call may know; the hook sends at most 240 KiB per
  event and keeps 1,000 characters of a larger one. Every text bound for
  the model, and every history result, is screened for credentials: a match is
  withheld and the log names the kind, never the text. The screen is best-effort:
  a list of named shapes, not a guarantee, and it does not stop encoded or split
  secrets. (PL-1779)

- The session call opener says where the work stands from the last reply and
  never reads the person's last prompt back. (PL-1909)

- `make verify-call` gains `seed` and `history` scenarios placed from a stored
  session: a first-minute question must be answered from the seed with no lookup,
  and an older one only after a `session_history` call. (PL-1779)

- A bare `/vox:call` places the call at once: it assumes a headset, asks
  nothing, and writes a brief only when the session has open questions.
  (PL-1779)

- A coding session can brief a call and get the person's answers back.
  `vox call --brief FILE` (`-` reads standard input) sends the session's
  topic, background and questions to voxd as content, never a path.
  `vox call` prints `call: ID` first and `brief: N bytes, M questions sent to
  the call agent`; `--no-brief` places the call without one. A briefed call is
  followed until its handoff is sealed (at most 10 seconds past the end), and
  its report ends with `handoff: complete` or `handoff: partial (reason)` and
  one `handoff answer`, `decision`, `instruction` or `unresolved` line per
  item. Past the bound it prints `handoff: unsealed (recover it with vox call
  handoff --call-id ID)`. `vox call handoff --call-id ID [--json]` reads one
  handoff by call ID and waits up to 30 seconds while the call runs. `vox call
  status` shows the handoff too. `/call` writes the brief with the file tool,
  shows it to the human with the notice that it goes to ElevenLabs, reads the
  handoff afterwards and recovers an unsealed one. `make verify-call` gains a
  complete and a partial scenario. (PL-1779)

- `vox doctor` asks the running daemon to open its default microphone for one
  second (`mic_probe`) and reports the device, sample rate and peak level,
  warning with the privacy-grant fix when the daemon hears only silence. It
  also reads the worker repository allowlist from the daemon (`worker_repos`)
  and warns when nothing is allowlisted. (PL-1492)

- A voice-call end-to-end tier (`make test-call-e2e`, marker `call_e2e`): a
  real `voxd` subprocess places one scripted `vox call --script` call against
  a fake ElevenLabs Conversational AI agent and REST endpoint on loopback,
  with no microphone, credentials or network. Three test-only daemon switches
  make it possible: `VOX_CONVAI_BASE_URL` (exactly `http://127.0.0.1:<port>`
  or `http://[::1]:<port>`, any other value fails the call by name, and the
  daemon sends the placeholder key `test-override` instead of its real one),
  `VOX_CALL_ALLOW_LOOPBACK=1` (plaintext `ws://` to those two loopback IPs)
  and `VOX_PCM_OUTPUT=silent` (agent audio plays through a silent device, so
  a host with no sound card still plays, cuts and plays out agent audio).

- `vox worker allow <path>`, `vox worker disallow <path>` and `vox worker repos`
  edit and list the repositories workers may start in, through the daemon;
  `vox status` shows them on a `Workers:` line, and `--json` carries
  `worker_repos`. With an empty allowlist, a vox call's `start_worker` names
  `vox worker allow` instead of a dead end, and the agent says so once and
  stops offering workers. (PL-1493)

- `vox doctor` reports call prerequisites: the local ElevenLabs key's
  `convai_write` scope, Claude login expiry, tmux, and echo cancellation.
  Live calls require `--headset` or `--aec` (a system echo-cancelled
  audio path); scripted calls have no live microphone. (PL-1397)

- Bare `vox call` talks to voxd's voice agent: it starts the call, shows
  a live status line, and prints the transcript, worker tool calls and trace
  path when the call ends. `vox call --script greet.jsonl` feeds recorded PCM
  caller turns instead of the microphone, `vox call status` shows the call,
  and `vox call stop` or Ctrl-C (even while the call is still connecting)
  hangs it up. `/call` in the plugin does the same.
  If the CLI loses voxd's status mid-call it hangs the call up and exits 1
  rather than leave it running unwatched, and a call that fails to connect
  still prints its error and trace.

- `vox worker steer WORKER_ID WORDS [--urgent]` sends literal input to ready
  workers with harness-defined paste settling. Replies acknowledge a later
  matching input receipt, or report `heard: false` after a bounded wait;
  interruption and receipt never imply that a worker turn has ended.

- Gate TestPyPI publication on the nightly suite against the exact release
  wheel, including Polly via OIDC, and smoke-test speech from published PyPI.
  PyPI publication retains plain `release` environment approval.

## [5.1.0] - 2026-11-22

### Added

- Provider-neutral background coding workers with a tmux launcher, Claude Code
  profile, durable registry and hidden `vox worker start|list|stop` controls.
  Workers use new git worktrees of repositories explicitly listed in the global
  durable `worker_repos` setting and inherit the harness's own permissions.

- Report-only design ratchet: `make design-shadow` compares against
  `origin/main` (override `DESIGN_BASE`), and PR CI appends its advisory
  verdict to the job summary even after a gate fails. Explicit architecture
  layers cover every current module; the report never gates `make check` or CI.
  Upgrade the quality-gate dev dependency to `punt-oo-ratchet==0.4.0` without
  changing existing gate policies or baselines.

- `vox call context --session <id>` displays a session's in-memory hook
  snapshot and sender sequence gaps. The Vox plugin feeds it live Claude Code
  hooks from enabled projects.

- Daemon-side ElevenLabs Conversational AI transport and lazy agent provisioning.

- Parallel local and coverage test loops, changed-module pre-commit selection,
  opt-in Git hooks, exact-commit cached CI coverage baselines, and a tracked,
  time-bounded flaky-test quarantine policy.

- Opt-in real speech roundtrip oracle with CPU Whisper and ElevenLabs Scribe,
  a tight 0.02 offline word error rate limit, synthesized dropped/swapped-word
  and normalization fault checks, non-silence gates, offline PR checks, and a
  strict nightly credentialed provider matrix.

- Combined line and branch coverage for all credential-free test tiers,
  including installed-wheel subprocesses, with published reports and a PR
  merge-base no-regression gate instead of an absolute percentage floor.
- Logging lint rules and a source-policy gate reject private-sink bypasses,
  including aliased imports and rotating-handler configuration strings.
- Privacy-safe usage spans for MCP tools, hooks, CLI commands, and daemon
  synthesis through shared `punt-observe`. Local-only SQLite capture is the
  default; `VOX_TELEMETRY=off` or `PUNT_TELEMETRY=off` disables it entirely.
- Shared private, redacting diagnostic logging through `punt-observe`.
  Client logging setup fails open with
  a metadata-only warning; daemon setup remains fail-closed with no stderr copy.

- Google-style public Python API documentation, comment and docstring lint
  gates, and a generated API reference verified during local checks and CI.
  Audited, documentation-only OO baseline migration updates module-size counts
  without changing executable code or any other OO metric.

### Fixed

- Bump punt-observe to 0.1.1: diagnostic logs now mask bare bearer
  credentials and home-directory prefixes, and URL query redaction keeps
  prose punctuation.

- Report AWS credential rejection during Polly voice discovery the same way
  as rejection during synthesis, including on a cold voice cache.

- Daemon startup diagnostics omit the working directory. Lux music diagnostics
  omit event payloads and rejected values, quiet repeated connection failures to
  DEBUG, and summarize recovery or shutdown after an outage.

- Logger-specific test assertions ignore unrelated captured records, preventing
  asyncio DEBUG diagnostics from breaking single-record checks.

- Daemon DEBUG startup diagnostics report environment-variable presence rather
  than values and omit numeric user/group IDs, preventing account identity leaks.

- Local-provider caller rejections emit only the request-ID-stamped warning,
  with a fixed reason code instead of private voice or rejection details and
  without an additional direct-play error traceback. Synthesis and record start
  logs omit caller-supplied voice, provider and recording names; all wire
  rejections (including chimes) omit rejection details from logs. Unexpected
  direct-play failures retain their error tracebacks.

- Daemon synthesis rejections emit one sanitized, request-ID-stamped warning
  instead of duplicate warning records.

- Tightened the live speech roundtrip WER limit from 0.25 to 0.05 after all
  24 provider/backend/passage cases measured zero WER, so one wrong word in
  the shortest passage fails the gate.
- Isolated merge-base coverage configuration from the test environment so
  inherited `COVERAGE_RCFILE` cannot break nested coverage harness tests.
- Turn-timer sink setup failures leave ordinary client logging intact while
  disabling only the dedicated timer logger and emitting the fixed warning.
- Shared `punt-observe` provides concurrent SQLite initialization safety,
  strict rotation caps, and idle telemetry pruning.
- Direct local speech records error outcomes for nonzero subprocess exits,
  including subprocess timeouts, without changing playback return values.
- CLI help and successful system exits record successful usage outcomes while
  preserving their original exit behavior.
- Handled MCP JSON error responses now record an error outcome without changing
  tool responses or exporting error content.
- Local `say` and `espeak` direct playback records daemon synthesis telemetry
  with the provider, derived text length, and uncached status.
- Turn-timer logging setup fails open so an unusable private log path does not
  prevent call startup, including with `--trace-turns`.
- Live diagnostic level changes restore root DEBUG admission; failed client
  setup detaches old sinks so only the fixed metadata warning reaches stderr.
- **Clients report corrupt daemon discovery files as a connection error.**
  Invalid UTF-8 in `serve.port` or `serve.token` is reported by filename
  without a traceback or the file's contents.

- **Non-UTF-8 `--api-key-file` contents report a usage error.** `vox say`
  now exits with code 2 and a JSON error under `--json` instead of a
  `UnicodeDecodeError` traceback, without echoing the key's bytes (PL-1186).

- **A reused `VoxClient` no longer returns a stale reply after a timeout.**
  When a request timed out or was cancelled, voxd's late answer stayed on the
  open connection and was returned as the next request's reply. Any failed or
  abandoned exchange now discards the connection, so the next request
  reconnects.

- **Unreadable `vox say --from` inputs report a usage error.** Directory paths
  and file read failures now exit with code 2 instead of a traceback, with a
  JSON error under `--json`.

- Speech cleanup preserves combining marks on text such as decomposed `café`
  and `हिन्दी` instead of dropping them before synthesis (PL-1166).

- **Non-UTF-8 `vox say --from` files report a usage error.** Invalid encoding
  now exits with code 2 instead of a traceback, with a JSON error under `--json`.

- **`vox say --help` now explains that `--once 0` disables deduplication.**
  Omitting `--once` still plays every time; negative values are rejected.

- **`--json` reports CLI usage and unknown-command errors on stdout.**
  Invalid arguments and unknown commands now return a JSON error object
  instead of empty stdout, retaining exit code 2 and unchanged non-JSON output.

- **Speech settings no longer reuse stale cached audio.** Cache identity now
  includes rate, model, language, and all voice settings. Entries written with
  the incomplete legacy key are not reused.

- **A config value with a backslash is stored as written.** Updating a field
  already in `vox.md` or `vox.local.md` passed the value to `re.sub` as a
  replacement template, so `vox vibe 'abc\1'` stored `abcold`,
  `vox vibe 'C:\new'` wrote a raw newline into the file, and
  `vox vibe 'abc\q'` crashed with `PatternError`.
- **Hooks no longer crash when `vox.md` is not valid UTF-8.** Vox logs a
  warning and uses defaults for the unreadable file.
- Concurrent config writers preserve each other's field updates (PL-1152) using an
  inter-process lock in machine-local state, preserving in-place file writes.
- **`vox --version` and `vox --help` no longer prompt in an enabled repo
  (punt-kit DES-039).** `vox enable` stops granting the `Bash(vox -*)` ask
  rule, which matched every command starting with an option. The ask tier is
  now one rule per unsafe verb. `vox enable` and `vox disable` both remove
  the old rule from a repo an earlier version enabled.
- **An unclosed code fence in `CLAUDE.md` runs to the end of the file
  (PL-1087).** Claude Code's Markdown lexer treats a fence that never closes
  as code through EOF, so an `@`-import after it never loads. `vox enable`
  now refuses, before writing any settings rule, instead of appending an
  inert import; an import before the open fence is unaffected. A
  triple-backtick inline span such as ```` ```x``` ```` is not a fence.

### Changed

- Install shared diagnostics from PyPI with `punt-observe==0.1.0`, including
  upstream fork-hook and exit-flush fixes. Package installation no longer
  requires git for this dependency.

- Upgrade to `punt-oo-ratchet==0.3.1` and backfill the missing `_audio.py`
  and `voxd/synthesis_cache.py` coupling baseline rows through its audited
  update path (PL-1196).

- **`.oo-audit.jsonl` merges with git's union driver (PL-1183).** A new
  `.gitattributes` marks the append-only OO audit log `merge=union`, so
  merging `main` into a PR branch keeps both sides' audit lines instead of
  stopping on a conflict the ratchet cannot parse.

- Pin `punt-oo-ratchet==0.3.0` and audit the OO baseline refresh for
  code-only module sizes and class-count exemptions (PL-1141). Merged
  suppression waivers now retire; align the documented default efferent
  coupling limit with the package's 10-module limit (PL-1188).

- **Install touches no `CLAUDE.md`; `vox enable` is the only guide writer**
  (vox-f9ih, punt-kit#425). `vox install`, `vox uninstall`, and
  `install.sh` no longer write `~/.punt-labs/vox/CLAUDE.md` or an
  `@~/.punt-labs/vox/CLAUDE.md` line in `~/.claude/CLAUDE.md`. The agent
  guide is per repo: `vox enable` deposits `.punt-labs/vox/CLAUDE.md`, the
  enabled marker, and the `@.punt-labs/vox/CLAUDE.md` import. A stale
  user-scope import line and `~/.punt-labs/vox/CLAUDE.md` file from an older
  install are left alone; delete both by hand. The packaged guide asset is renamed `agent-guide.md`.

- Vox now installs the dev-only `punt-oo-ratchet` package from PyPI instead
  of embedding the OO, coupling, and suppression ratchets (PL-1160).

- **Faster CLI and hook startup.** Load the live-call runtime and ElevenLabs
  SDK only when starting a call, not when running other commands or viewing help.

- **`vox enable` allows each surface broadly with exact `ask` carve-outs
  (PL-1033, punt-kit#471).** It adds `Bash(vox:*)`, `mcp__plugin_vox_mic__*`
  and `Skill(vox:*)` to `permissions.allow`, and `ask` rules for `install`,
  `uninstall`, `enable`, `disable`, `daemon`, `desktop`, `cache`, and `mcp`,
  which prompt even though
  the broad allow matches. New safe commands, MCP tools and skills work with
  no rule update. `vox disable` removes both sets; the bare `Skill(<cmd>)`
  rules an earlier `vox enable` wrote stay until you delete them (no cleanup
  code, punt-kit#396). `scripts/check-skill-permissions.sh` is removed: with
  `Skill(vox:*)` there is no per-command list to keep in sync. `vox enable`
  prints the allowed rules and the rules that still prompt on separate lines
  (`allowed` and `ask` in `--json`).

- **Linear is the tracker of record for vox; beads is a scoped local
  mirror.** The 78 active beads are pushed to Linear (`PL-781`–`PL-858`,
  team Punt Labs) each carrying the `repo:vox` label and a type label;
  the three open epics are Linear projects (`vox Packaging remediation`,
  `vox opencode host support`, `vox Conversation Mode`).
  `.beads/config.yaml` sets `issue-prefix: vox` and
  `linear.pull_label: repo:vox` with the prefix-precedence and by-id-pull
  notes, and `.beads/.gitignore` ignores the Linear sync lock and the pull
  clock. The deposited tracker guide (`.punt-labs/punt/CLAUDE.md`) and the
  `CLAUDE.md` Issue-tracking section already point at Linear.

### Removed

- The hidden `vox register-guidance` command and the user-scope guidance
  module (`guidance.py`).

## [5.0.7] - 2026-11-06

### Added

- **`vox call` talks to a persistent, read-only call agent** (vox-hobl.2,
  DES-066/067/074). One `pi --mode rpc` process is held for the whole call
  instead of a `claude -p --resume` spawn per turn.
  - **Opening context:** `vox call start --context <path|->` is required;
    `/call start <topic>` has your session write the snapshot.
  - **Summary:** a call that ends cleanly writes a structured summary under
    `~/.punt-labs/vox/calls/` (newest 50 kept), which `/call start` reads back.
  - **No hang-up mid-work:** the reply bound is an inactivity timeout, so a
    reply that spends minutes reading files is not killed as a hang; the
    `--trace-turns` trace gains `turn sent` and `first tool event` marks.
  - **Provider retries:** when `pi` retries a failed model call, the failed
    attempt's text is dropped from the spoken reply and the summary; earlier
    messages in the same turn are kept. A turn that ends with no text says
    "I don't have anything to add." instead of ending the call.
  - **Read-only and secret-safe:** the agent has only `read`, `grep`, `find`
    and `ls`; no extensions, skills, MCP or repo context files; and an
    environment allowlist with no API keys or tokens. A vox-owned `pi` guard
    checks every tool call before it runs and refuses paths outside the repo,
    inside `.git/`, matching secret patterns, or ignored by git (nested
    `.gitignore` files and excludes included, as git answers), including any
    directory search that would read a denied file. Secret-shaped text is
    redacted from the spoken reply and the saved summary.
  - **Requirements:** `git` and ripgrep (`rg`); `vox call start` fails up
    front with an install hint when `rg` is missing.
- **`vox daemon stop` and `vox daemon start`**, with `vox daemon restart`
  now composed from the two (vox-9354). Each verb checks the result against
  the real process instead of trusting the service manager.
  - **`stop`** reports success only when the unit is inactive, no voxd
    holds port 8421, every process it captured has exited, and the port
    refuses connections.
  - **`start`** reports success only when the service manager's own main
    process answers the authenticated health check, running this wheel's
    version.
  - **Unmanaged voxd:** one holding the port is stopped with SIGTERM, then
    SIGKILL after a grace period. The check is pid-reuse safe, uses a
    pidfd on Linux, and never signals a process the service still owns.
  - **Report:** every verb prints one outcome (`stopped`, `already
    stopped`, `started`, `already running`, `restarted`, `not installed`,
    `port conflict`, `version mismatch`, `permission denied`, `backend
    failed`, `timeout`), with `--json`. It names every process it
    signalled and what happened to it, and a service manager that stops
    answering is named rather than read as an answer.
  - **Refusals:** root and unsupported platforms exit 2.
  - **sudo on Linux:** vox tries `sudo -n` first and prompts once only
    when a terminal is attached.

### Changed

- **Permission rules are repo-level only.** The SessionStart hook no longer
  reads or writes `~/.claude/settings.json`: it used to add
  `mcp__plugin_vox_mic__*` (or the `-dev` glob) and vox's `Skill()` rules to
  it on every session, and prune legacy and stale bare rules there. Now
  `vox enable` adds `Bash(vox:*)`, `mcp__plugin_vox_mic__*` and a `Skill()`
  rule per vox command to the repo's `.claude/settings.json` and prints them,
  and `vox disable` removes exactly those. A symlinked `.claude/` or
  `settings.json`, a non-UTF-8 file, or a repo rooted at your home directory
  is refused, and the lock file is never followed through a symlink.
  `.claude/` is opened once without following a symlink, and the lock, read
  and atomic replace all go through that handle, so swapping `.claude/` for a
  symlink while `vox enable` waits on the lock cannot redirect the write. The
  home-directory check also consults the passwd entry, so overriding `HOME`
  does not let it through. Rules
  older versions put in `~/.claude/settings.json` are left in place; delete
  them by hand if you want them gone. Dev-plugin rules are not granted.
- **`vox daemon restart --json` has a new shape**: the stop-then-start
  report described above. The old `{"restarted": …}` object is gone, not
  aliased.
- **`vox daemon install` fails if voxd never becomes active**, instead of
  reporting "installed (not yet running)". It names the cause, including a
  service manager that stopped answering. `install` and `uninstall` turn
  every backend failure into a clean message (and a JSON payload under
  `--json`), never a traceback.
- **On macOS, `vox daemon uninstall` fails and keeps the LaunchAgent plist**
  when launchctl cannot confirm the job left the GUI domain, instead of
  reporting success while launchd could respawn voxd.
- **`vox daemon status` answers with four states**: `running`,
  `unresponsive` (a voxd holds the port but did not answer, with its pids),
  `unknown` (something holds the port that vox cannot attribute, or vox
  could not finish checking), and `not_running`. Only `running` exits 0. The
  whole check is bounded by one 5-second deadline, and it names a voxd found
  on another port. With `VOXD_HOST`/`VOXD_PORT` set, only a refused
  connection reads as `not_running`.
- **`vox doctor`** says "not running" only when nothing is listening, and
  "running but rejected the connection" for a stale token.
- **A hostname `VOXD_BIND` is refused.** Set it to an IP address
  (e.g. `127.0.0.1`); `install` refuses a hostname before writing anything.
- **`vox daemon uninstall` refuses to run as root**, like `install`.
- **websockets 15.0 or newer is required.**

### Removed

- **`vox call start --session` and `vox call transfer`** (and
  `/call transfer`). The call agent is not attached to a Claude Code
  session, so there is nothing to choose or transfer; `vox call` no longer
  needs `ANTHROPIC_API_KEY` or spawns `claude`.
- **The call-lock hook's relay and transfer bypasses.** While a call runs,
  only `/call stop` or `/vox:call stop` passes the prompt lock.

### Fixed

- **A newer voxd's `serve.port` is no longer deleted** by an older voxd's
  shutdown or by the CLI's stale-file cleanup; both now take a shared lock
  and remove only the exact file they found.
- **The voxd token no longer appears in error messages or tracebacks**, and
  the client never connects to voxd through an HTTP/SOCKS proxy from the
  environment.
- **The music widget's play-pause button pauses again** (vox-u7gz). Every
  press while an album played sent `music.resume`, so nothing happened. The
  defect was in lux (a patched button kept publishing its old topic); vox
  now requires punt-lux 0.33.1 or newer, which carries the fix.

## [5.0.6] - 2026-11-04

### Changed

- `punt-lux` is now `>=0.33.0,<0.34`: the floor for
  `client.callback.register(..., frame_id=...)`, the ceiling because lux is
  pre-1.0 and has removed an API in a minor release.
- `normalize.py`'s speech expansions for the `lmfao` and `wtf` chat
  abbreviations are now family-friendly ("laughing my head off" and "what
  the heck", respectively) instead of profane.

### Removed

- Stale session working notes (`RESUME.md`).

### Fixed

- **The `Music` window and the `Vox` panel reopen from the Lux menu after
  the user closes them.** Both menu entries were registered with no frame,
  so a click had nothing to reopen, and a content push never reopens a
  closed frame. Each entry now carries the frame its scene lands in
  (`vox.music`, `vox.panel`), and the display restores that frame on the
  click. The explicit `client.frame.raise_` call that stood in for this is
  gone: luxd removed it (a 404 logged as "luxd refused to raise the
  vox.music frame: Not Found"), and `FrameRaiser` and `FrameId` went with
  it. Needs `punt-lux>=0.33.0`.
- **`vox daemon install` no longer silently wipes a stored API key.** An
  empty or whitespace-only provider variable in the installing shell used to
  delete that key from `keys.env` with no message. The stored value is now
  kept, and the install status names the key and says so. Values are
  stripped of surrounding whitespace before they are written. A value an
  HTTP header cannot carry, or one containing a line break, is refused. The
  refusal names the key, the character class, and its position, and says
  whether a stored value was kept or the provider has no credential. The
  value itself is never shown. An unreadable `keys.env` stops the install
  with the path and the reason instead of being overwritten. The daemon
  now reads `keys.env` with the same parser the installer uses.
- voxd no longer dies at boot when `SSL_CERT_FILE` points at a missing or
  unusable bundle. The ElevenLabs and OpenAI clients are built on first use,
  so a bad bundle surfaces only on the path that needs it, as a permanent
  error naming `SSL_CERT_FILE` (or `SSL_CERT_DIR`, or the default trust
  store) and the reason — never the path, which is logged once.
- Provider failures are classified consistently: a rejected key is a
  credential error everywhere (including the voice lookup), a certificate
  verification failure is permanent, proxy and network blips are transient,
  and configuration faults (bad scheme, proxy auth) are permanent. Music no
  longer retries permanent failures forever, and a conversation call ends
  with a spoken reason instead of asking the caller to repeat.
- Speech and record requests return the specific failure instead of
  "operation failed"; a failed synthesis no longer leaves an empty `.mp3` in
  the temp directory; provider writes are atomic.
- An API key containing whitespace, a newline, or a non-ASCII character is
  rejected where it enters, and no key text reaches a log, message, or
  traceback. A long-lived client keeps the key in effect when it was built.

### Security

- **Four dependencies are upgraded, clearing all 19 open Dependabot alerts
  (#39–#57: 2 critical, 7 high, 10 medium).** The transitive dependencies
  anyio 4.12.1 → 4.14.2 (4.15.1 on Python 3.15+), PyJWT 2.13.0 → 2.15.1, and
  urllib3 2.7.0 → 2.8.0 move in `uv.lock`. mcp, a direct dependency, moves
  1.28.1 → 1.30.0, and its minimum in `pyproject.toml` rises from 1.28.1 to
  1.30.0 so an install from PyPI can no longer resolve the release covered by
  alert #57. No other package version moved.
- **Two transitive dependencies are upgraded in `uv.lock`, clearing Dependabot
  alerts #58 (critical) and #59 (medium).** certifi moves 2026.2.25 →
  2026.10.19, which drops the `emSign ECC Root CA - G3` root whose eMudhra
  intermediates have compromised keys (GHSA-6q48-6c7w-9gw2); certifi is the CA
  bundle behind vox's HTTPS calls to ElevenLabs (through httpx) and AWS Polly
  (through botocore). The OpenAI client uses httpx2, which verifies against
  the operating system's trust store instead, so OpenAI calls are unaffected.
  opentelemetry-api moves 1.40.0 → 1.45.1, which fixes quadratic-time
  `tracestate` parsing (GHSA-xcq7-p3pf-p88h); it arrives through punt-lux →
  fastmcp, and vox code does not import it. The upgrade removes
  importlib-metadata 8.7.1 and zipp 3.23.0, which only opentelemetry-api
  required. `pyproject.toml` is unchanged; no other package version moved.
- **Three dependencies are upgraded, clearing Dependabot alerts #60–#69
  (1 critical, 3 high, 5 medium, 1 low).** authlib
  moves 1.7.2 → 1.9.3, clearing #61–#68: JWS/JWT signature forgery (empty
  signatures accepted in JWS JSON deserialization, an empty HMAC key, and
  algorithm confusion with prefixed public keys), SSRF through an unvalidated
  JAR `request_uri` fetch, JWT bearer assertions accepted for the wrong
  audience, OpenID implicit-grant scope and ID-token nonce validation gaps,
  and a bypass of the `is_secure_transport()` loopback exemption. dnspython
  moves 2.8.0 → 2.9.1, clearing #69 (excessive CPU use in
  `dns.name.from_wire_parser()`, GHSA-45c3-73f7-pv4m). fastmcp moves 3.2.0 →
  3.4.11, clearing #60 (post-transform component authorization skipped on
  direct calls, GHSA-7xgj-8392-5q4r). All
  three arrive through punt-lux: fastmcp directly, authlib through
  fastmcp → fastmcp-slim, and dnspython through fastmcp-slim →
  pydantic[email] → email-validator; vox code imports none of them, and
  neither the `mic` MCP server nor voxd's lux client loads them. fastmcp 3.4
  is now a meta-package over fastmcp-slim, so the upgrade adds fastmcp-slim
  3.4.11 and griffelib 2.4.1. No other package version moved. Nothing upstream
  floors these three above the vulnerable releases, so `pyproject.toml` adds
  them as direct dependencies with security constraints — `authlib>=1.9.1`,
  `dnspython>=2.9.0`, and `fastmcp>=3.4.10,!=4.0.*,!=4.1.0.*,!=4.1.1.*` (the
  fastmcp advisory also covers 4.0.0 through 4.1.1, so those releases and
  their post-releases are excluded; no upper cap, so a patched later major
  still installs) — so an install from PyPI can no longer resolve a final or
  post-release covered by these alerts. 4.1.2 pre-releases cannot be excluded
  in PEP 508 without listing each; resolvers do not select a pre-release
  unless asked, and punt-lux's `fastmcp<4` keeps all of 4.x out today.
- **joserfc is upgraded, clearing Dependabot alerts #70 (high) and #71
  (medium).** joserfc moves 1.7.2 → 1.8.0. Before 1.7.5, a JWE General JSON
  message with an unbounded `recipients` array could exhaust CPU through
  repeated RSA private-key decryption (GHSA-jpxq-7h8p-2q76); before 1.7.6,
  the compact JWS size guard allocated attacker-controlled segments before
  rejecting them (GHSA-9pg5-8c7x-5hfx). joserfc arrives through punt-lux →
  fastmcp → fastmcp-slim, both via authlib and directly from fastmcp-slim's
  server extra; vox code does not import it. `pyproject.toml` adds
  `joserfc>=1.7.6` as a security floor, so an install from PyPI can no longer
  resolve an affected release. No other package version moved.

## [5.0.5] - 2026-09-01

### Fixed

- **The test suite no longer publishes a `vox.music` scene into the operator's live Lux hub (vox-ghqw).** `tests/test_voxd_daemon.py` drives the real `VoxDaemon._lifespan` to prove the background tasks are wired, and that lifespan composes the music player. It did so as `MusicPlayerSubsystem(service, service.changes)` — two arguments, leaving the third to default — so the subsystem built `VoxLuxClients()`, voxd's *production* identity resolved against whatever luxd was running. Within about 300ms of the scene task starting, its subscription leg asked that factory for a hub and connected. The row the operator kept seeing was this module's own `turn_on(style="techno", vibe="calm", name="mix", ...)`: `AlbumTags.display_title` title-cases `mix` to **Mix**, the Genre cell is the style, and the test's blocking producer leaves Tracks at **0**. Scenes are owned per connection, so the test's scene did not overwrite the real one — it stood a *second* "Music" frame beside it, which is why the widget appeared to flip between two states and why restarting voxd, the hub, or the display never helped. The client factory is now a `VoxDaemon` constructor argument, so whoever composes the daemon decides which luxd it reaches; a regression test asserts the lifespan asks the *injected* factory for a leg, checking the call count rather than trusting an exception, because both legs run inside tasks whose exceptions are discarded when the lifespan cancels them. This is the same defect class as the hook tests spawning real `vox-panel`s, one layer down in the daemon, which is why fixing those did not stop it.

### Changed

- **`voxd`'s boot sequence and its background-task set are their own objects.** `daemon.py` had grown to 336 lines — above the 300-line standard — by holding three jobs: the daemon class, the ordered startup (crash sinks, then logging, then keys, then compose), and the five background tasks with their hand-ordered teardown. The startup moves to `DaemonBoot`, where the *order* is the content: each step exists to make the next one's failures visible, which read as CLI plumbing while it sat beside the class it builds. The tasks move to `BackgroundTasks`, which cancels in reverse start order so the teardown sequence cannot drift out of step with the start sequence the way two hand-maintained lists do — kept as two groups, because `service.shutdown()` has to land between the producers stopping and the consumer that drains them stopping. `daemon.py` is now 290 lines with one fewer internal dependency (efferent coupling 13 → 12). `DaemonConfig` also gained `for_user()` and `user_log_dir()`, so callers name the intent instead of reaching into the module-private `_run_dir`/`_config_dir`/`_log_dir` triple; that removed three `reportPrivateUsage` errors rather than silencing them with a file-level pragma.

## [5.0.4] - 2026-08-31

### Changed

- **Every `astral-sh/setup-uv` pin now names the version it actually runs, and all six agree (vox-qw9r).** The workflows carried one pin at `c771a70e` commented `# v9.0.0` and five at `e58605a9` commented `# v5`. The automated bump raised only the first to `20cfd1bf # v10.0.1` and rewrote the other five to `c771a70e` while leaving their `# v5` comment intact — which would have shipped five pins claiming v5 while running v9.0.0, and two different versions of one action across the CI matrix. A SHA-pinned action whose version comment lies is worse than an unpinned one, because the comment is the only thing a reader can check. All six are now `20cfd1bf # v10.0.1`.
- **`openai` 3.1.0 → 3.6.0 and `httpx2` 2.7.0 → 2.12.0.** Regenerated with `uv lock --upgrade-package` rather than taking the aged bump branches, whose locks predated the `punt-lux` lock rewrite and no longer applied. `openai` lands on 3.6.0 rather than the 3.3.1 those branches proposed, since 3.3.1 was current four days ago and is not now. Pulls `httpcore2` 2.12.0, `jiter` 0.16.0 and a new `httpx2-jsfetch`; drops `distro` and `tqdm`. Full gate green (4663 tests, mypy, pyright).

- **The test environment now runs the same `punt-lux` a released vox resolves (vox-6e6l).** `pyproject.toml` declared a floor (`punt-lux>=0.28.0`) while `uv.lock` pinned `0.28.0`, so `uv tool install punt-vox` resolved the newest lux — `0.31.1` — and every green `make check` validated vox against a client three releases older than the one anyone actually ran. The lock is bumped to `0.31.1` and the floor raised to match. The two do different jobs and neither substitutes for the other: the floor bounds installs from below, so none can resolve a lux *older* than the one CI exercises, while the lock is what the test environment actually reads. Raising the floor does **not** pin installs to the lock — a newer lux still resolves — so keeping the lock current is the only thing that keeps the tests honest about what ships. The full gate passes unchanged across the six releases (4663 tests, mypy, pyright), so this fixes the fidelity of the gate rather than any behavior — but a bump that silently broke nothing is exactly what a stale lock hides until a user hits it first.

### Fixed

- **The release scripts no longer bypass git hooks (pkit-hsyi).** `scripts/release-plugin.sh` and `scripts/restore-dev-plugin.sh` both passed `--no-verify`, which the org standards ban: the release path was the one path that skipped every local hook, including the audit seal. Hooks now run on the release-prep commit. `restore-dev-plugin.sh` additionally no longer commits at all — it stages the restored dev state and the caller commits it with hooks running, because committing inside the script meant either keeping `--no-verify` or resolving a hook failure mid-release with no re-stamp step to fold the resolution into. A test now pins that neither script can reintroduce the flag.
- **`vox daemon install` now captures `SSL_CERT_FILE` and `REQUESTS_CA_BUNDLE` into the voxd LaunchAgent, and the plist is its own object.** Behind a TLS-inspecting corporate proxy — which presents its own CA — a launchd-started voxd could not reach HTTPS endpoints the installing shell reached, because the plist carried only `PATH` and `VOXD_BIND`. The only remaining way to supply the CA was a `launchctl bootout`/`bootstrap` cycle from an activation script, and `bootout` is asynchronous: on nix-darwin this raced `claude plugin install`'s git clone through a window where the CA was untrusted, failing 3/3 times with `SSL certificate verify result 20`. Both vars are now captured at install time, so no bootout dance is needed. An unset *or empty* var is omitted rather than written through, because an empty `SSL_CERT_FILE` is worse than an absent one — OpenSSL reads it as a bundle containing no certificates instead of falling back to the system trust store. The env capture, the plist XML, and the plist file move to a new `VoxdPlist`, leaving `LaunchdBackend` with only the launchd lifecycle it composes a `LaunchctlAgent` for: the class had held two disjoint responsibilities, which its cohesion score stated numerically — `max_lcom` and `avg_lcom` fall from 0.694 to 0.067, and `module_size` from 144 to 73.
- **The test suite no longer spawns real vox-panels against the live Lux hub
  (vox-h7k8).** `tests/test_hook_gate.py`'s stdin-edge tests (malformed and
  unreadable stdin) ran the real `session-start.sh` with the real PATH and
  pytest's inherited cwd — the enabled vox repo — so the hook's `$PWD`
  fallback found the real enablement marker and started a real panel with
  `--session-pid <pytest pid>` on every suite run: one rogue panel per run,
  registering menus on the shared display and self-reaping when pytest
  exited, which is why nothing survived to inspect. The relative-cwd test had
  the same shape one level removed (its scratch dir nests under the repo via
  `TMPDIR`, so `git -C` resolved to the enabled repo root). All three now run
  from an unenabled scratch directory outside the repo tree with a
  sentinel-recording `vox-panel` stub first on PATH and the real binary
  stripped from the tail, and assert zero invocations — a regression guard
  that fails the moment any future edit lets the hook reach a real panel
  again. Every other `session-start.sh` invocation in the file was aligned to
  the same standard: the spawn-path tests keep their stub but lose the real
  `vox-panel` from their PATH tail, the manifest-refusal tests strip it
  outright, and no invocation inherits pytest's cwd anymore. The fix's own
  verification sweep then caught the same defect two files over —
  `tests/test_session_start_hook.py` spawned one real panel per suite run
  via `.venv/bin` on the uv-run PATH, and `tests/test_session_start_pid.py`
  carried the same latent PATH tail — and both received the same
  stub-first, unenabled-scratch hardening with a per-run structural guard;
  `test_session_start_hook.py` additionally gained a module-teardown
  sentinel sweep (the pid tests expect their spawns, so no sweep there),
  closing the class suite-wide rather than instance by instance.

- **The Lux `vox.music` widget's Tracks column was frozen at album-mint time, and both `vox.music` and `vox.panel` force-raised/focused their window on every refresh instead of patching in place (vox-h777).** `AlbumDisplay.track_count` read `Album.manifest.parts`, a documented creation-time snapshot; parts are generated in the background after an album is minted, so the cell showed `0` for the album's entire life while the position line two elements above it correctly read live state — two contradictory numbers about the same album in one widget. `AlbumDisplay.read` performs the one live read this needs; the read drops an album on `LookupError` (deleted) but propagates any other exception rather than silently vanishing it. Separately, every widget refresh — a track change, a generated part, a control-panel setting change — called `scene.show()`, which reinstalls the whole tree and yanks the Lux frame in front of whatever the user had on top of it every time; showing on every refresh is what dragged the window forward unprompted, not something the Music/Vox menu entries needed replicated. A new `lux_common` package (`ElementPatch`/`ScenePatchSet`/`SceneTree`, `InstallScene`/`PatchScene`/`NoPush`, `LiveScene`) computes the cheapest correct push instead: nothing at all for an identical render, an element-level `scene.update()` patch when only values moved, and a full install only when the element roster or frame shell actually changed. `show()` now fires only at first-install/reconnect and the two explicit user gestures that mean "bring this window to me." Both `NowPlayingBlock` (two invariant slots, always present, blank position line when idle) and the album table's row-selection field (always emits `selected_row_ids`, empty when idle) had to stop varying their element/field shape by mode, since a patch can set or remove a field but never add one. `vox.panel` gets the identical treatment via a new `PanelPush`, extracted from `VoxPanelService` (which was already over the module-size standard) the same way `LuxScenePublisher` serves the music player. A follow-up review round found and fixed a real concurrency gap this introduced: two of the panel's triggers (a menu click and a control-change event) ran as independent, unserialized `asyncio` tasks, so an interleaved pair could diff against a render the other had claimed but not yet landed with luxd, silently dropping a field that had genuinely changed with nothing to self-heal it (the prior always-`show()` code repainted the whole tree every time, so it couldn't exhibit this) — `PanelPush` now holds an `asyncio.Lock` across the full plan-and-apply sequence, closing the window rather than detecting it after the fact. A second follow-up review round found that this design's own assumption — that `scene.show()` always raises and unminimizes the frame (DES-072) — was itself wrong: the Hub only clears a frame's minimized state and grabs focus when the scene is *new* to that frame, and both `vox.music` and `vox.panel` now stay permanently installed on their `LiveScene`, so by the time a real menu click fires, the scene is never new and `show()`'s raise never runs — live-reproduced by minimizing the Music widget, clicking the menu entry, and watching it stay minimized. `LuxScenePublisher` and `PanelPush` now each make an *explicit* `client.frame.raise_` call right after an install-intent push lands, rather than trusting `show()` to do it (DES-072 addendum). A third review round found that the live read introduced above had itself landed on the wrong side of the daemon: `AlbumRoster.read()` ran the per-album stat/open/read/JSON-parse inline inside `MusicPlayer._render()`, called synchronously from the control-channel single-writer (`notify_changed`, the failure presenters) and, with no `asyncio.to_thread`, from `install()` on the lux listener's event loop — the same loop that holds the session's lease keepalive. A new `TrackCountCache` is now the one place that still touches disk; every render reads it as a plain dict lookup instead. Every entry point — `install()` behind a menu click or hub handshake, `notify_changed`, and the failure presenters — installs or refreshes from whatever the cache already holds and hands the live read to a single-flighted background refresh that resubmits once it lands, so a render is never blocked and converges to the live count moments later. `install()` awaiting that refresh was tried first and reverted: it runs on the event loop holding the hub connection's session lease, so waiting even the bounded five seconds there stalls the very lease the widget needs to stay registered. A fourth review round bounded `serialized_refresh` with a 5-second timeout (`asyncio.wait_for`, distinguishing its own deadline from a genuine disk-level `TimeoutError` via `task.cancelled()`) so a stuck disk read can no longer block `install()`'s event loop, or `SingleFlightRefresh`, forever; a monotonic generation counter, captured at dispatch time in `serialized_refresh` and threaded explicitly through `_refresh` as a plain parameter (never read back off the counter at execution time — a fifth review round found that reading it internally reopens the exact race the counter exists to close, via ordinary lock-serialized dispatch with no timeout involved: a slow-to-start worker thread can read a later call's bump and commit stale data under that generation, permanently blocking the later call's genuinely fresher write), makes a late write from an abandoned, orphaned refresh thread a safe no-op once a newer refresh has already landed, closing the window a timeout alone would reopen. `MusicPlayer._try_refresh_cache` narrows its catch to `(OSError, ValueError)` — the store's own data-condition faults — so a genuine bug (`AttributeError`, `TypeError`) still propagates instead of being logged and swallowed under the same line as store corruption. The same round also closed a gap in the disarm-on-push-failure path added earlier: `LuxScenePublisher.run()` and `PanelPush._complete()` now disarm the live scene on *any* unexpected exception from `push.apply`, not only `HubUnavailableError` and a scene refusal, so an unforeseen fault can no longer leave either object believing a scene is installed that never landed. A sixth review round found the last surviving instance of the same class of bug the whole change is about — a state change the daemon made that no push ever carried to the display: re-publishing the provider a session had *already* selected wiped whatever warning the notice band was showing and then answered `ControlPush.NONE`, which means "nothing changed, push nothing," so the display kept rendering a warning the service no longer held, with nothing to clear it but an unrelated later change. Clearing a notice is a scene change like any other; `VoxPanelService._cleared_notice` now answers `REFRESH` when a present notice actually went away and `NONE` only over an already-silent panel. A second `NONE`-returning branch further down the same method was deleted outright rather than fixed: it is unreachable by construction, since the pre-fetch guard has already returned whenever the requested provider equals the one held, and the post-fetch re-check — in the same lock acquisition, so no interleaving reaches between them — returns `CORRECT` unless the held provider is still the pre-fetch one. `VoxPanelService`'s three near-identical click-index resolvers move out to a new `ClickTarget`, which answers what a radio's index names against one immutable settings snapshot the service takes under its lock, leaving the service five imports and one responsibility lighter. Reviewing that round turned up six more instances of the same species — a state the panel held that no push, and in some cases no pixel, ever carried to the user — and they are fixed here too. The Model combo rendered ElevenLabs' five models to a session that had chosen **no** provider, with a live `changed` handler over options its own resolver refused categorically, because the scene projection open-coded a `"elevenlabs"` default the click path had already dropped; `MODEL_TABLE.available` now takes the optional provider itself and answers the empty tuple for `None`, so the two surfaces ask one question and cannot drift. The ▶ Preview button and the Voice combo rendered live over an empty roster, where a click reached a log line and nothing else; both now go inert, as the Model combo already did. A preview the user *heard* left a stale "voxd is unreachable" warning standing — `_preview` returns a `ControlPush` instead of a `bool` and clears the band on success, and answers a press with no voice selected by saying so rather than swallowing it. A control change refused for a malformed payload or an out-of-range index snapped the widget back with the only account of why in a daemon log; it now sets a notice first, named for the control (`PanelTopic.label`, total) rather than the wire topic. That same handler's sibling could raise *while* handling: it asked `PanelTopic.field_name` for a topic that commits no field, which a preview's own config read can reach, leaving the widget with no correction and no notice at all — `PanelTopic.writes_field` is the guard, and `PanelRunner._recover` asks it. Three abort paths stopped wiping a notice they did not author, so a racing thread's rejection reason survives to be read. `PanelState.with_provider` lost a same-value guard that returned `self`, silently discarding the roster, model and voice the caller had just fetched and contradicting the method's own documented contract as a pure setter. Finally the combos stopped asserting a selection the daemon does not hold: a Lux combo's `selected` is a total index with no way to say "nothing chosen", so a fresh repo rendered `elevenlabs` as the provider in force while the config named none — and re-picking an already-highlighted entry fires no `changed` event, so the user could not correct it. A new `ChoiceList` gives that state an entry of its own, leading the list with `(none)` and refusing a click on it; it owns the offered list, the selected index and the click resolution together for all three combos, which is what makes render and resolve unable to disagree, and it retires the triplicated `_selected_index` that let them.

## [5.0.3] - 2026-08-29

### Fixed

- **The Vox Control Panel applet now survives long enough to register in the
  Lux menu (vox-nkn8).** Every `vox-panel-*.log` under `~/.punt-labs/vox/logs`
  contained exactly one line, ever — "session `<pid>` has gone; the applet is
  leaving" — because `plugin/hooks/session-start.sh` passed `$PPID` to
  `vox-panel --session-pid`, believing it named the Claude Code process that
  ran the hook. It doesn't: Claude Code invokes SessionStart hooks through a
  short-lived `sh` wrapper that exits within seconds of the hook script
  finishing, so the panel's own liveness check saw its watched process vanish
  almost immediately and left before it ever reached the Hub. The hook now
  resolves the wrapper's parent (the genuinely persistent `claude` process),
  verified by an exact — not substring/glob — match on its command name, and
  falls back to the old `$PPID` behavior for any process tree that doesn't
  match, so an unexpected shape fails safe (an applet that exits too early,
  same as before) rather than watching an unrelated long-lived ancestor
  forever. Both `ps` lookups are guarded so a vanished target can't abort the
  whole hook under `set -e`.
- **`vox desktop install` now knows where Claude Desktop keeps its config on
  Linux (vox-1gub).** Claude Desktop ships for Linux, where its Electron shell
  keeps `userData` under `$XDG_CONFIG_HOME` (default `~/.config`) — verified
  against a live install at `~/.config/Claude/claude_desktop_config.json`.
  `DesktopInstaller.config_path()` knew only the macOS
  `~/Library/Application Support` root, so every Linux run printed "config path
  is only known for macOS" and then wrote the registration to a macOS-shaped
  path Claude Desktop never reads. `config_path()` is now the single place that
  decides which platforms vox can register with: `vox desktop install` and
  `vox desktop uninstall` ask it for a path and report the refusal it returns,
  instead of running a second `platform.system()` probe that could reach a
  different verdict. On a platform vox has not verified, both verbs now refuse
  with a named reason and exit non-zero — before creating the output directory —
  rather than reporting success over a file that will never be read. Windows is
  deliberately still unsupported: vox's daemon installs on macOS and Linux only,
  so no supported host reaches the refusal, and no unverified path is guessed
  for one that does.
- **`vox doctor` no longer aborts on a host whose Claude Desktop config
  location vox cannot name (vox-1gub).** Making `config_path()` refuse instead
  of guessing turned it into a partial function, and `check_claude_desktop()`
  still called it bare — so on an unsupported platform the whole doctor run
  died with an uncaught `ValueError` traceback, taking every later check (output
  directory writability, the deposited-guide freshness stamp) with it. The
  refusal is now caught and reported as a single optional row naming the
  platform, the way `ServiceInstaller.detect_platform()`'s refusal already
  renders as one clean line. Two further crash paths in the same check are
  closed: a `claude_desktop_config.json` whose top level is a JSON array or
  string parses fine and then raised `AttributeError` on the `mcpServers`
  lookup, and a non-object `mcpServers` value made `"vox" in servers` a
  substring test that could report an unregistered host as registered. Both
  now report "could not read config" / "not registered" instead.
- **A relative `XDG_CONFIG_HOME` no longer sends the Claude Desktop
  registration into the caller's shell working directory (vox-1gub).** The XDG
  basedir spec directs an implementation that meets a relative path in these
  variables to treat it as invalid and ignore it; vox resolved it instead, so
  `XDG_CONFIG_HOME=config vox desktop install` wrote
  `./config/Claude/claude_desktop_config.json` under whatever directory the
  command ran from — a file Claude Desktop never reads, reported as a success.
  Relative now falls back to `~/.config` alongside unset and empty.
  Absoluteness is judged after tilde expansion, so `XDG_CONFIG_HOME=~/elsewhere`
  is still honoured.

### Security

- **`vox desktop install` / `uninstall` no longer risk other MCP servers'
  entries when rewriting `claude_desktop_config.json` (vox-1gub).** That file
  is shared: every MCP server the user has registered keeps its own `env`
  block there, API keys included, and vox rewrote the whole document to change
  one key of it with a truncate-then-write. A crash, a full disk, or Claude
  Desktop reading concurrently could see a half-written or empty file — losing
  *their* entries, not just vox's. The write now goes to a sibling temp file
  and lands by atomic rename, so a reader sees the old document or the new one
  and never a partial one; a failed write removes its own temp file and is
  reported as one error line rather than a traceback. The config is now left
  mode 0600 and a `Claude/` directory vox creates is 0700, matching what the
  Claude Desktop app itself writes — previously they took the process umask
  default, typically 0644/0755, leaving other servers' credentials
  world-readable.
- **`vox desktop install` no longer leaves an empty output directory behind
  when it refuses (vox-1gub).** `install` resolves four prerequisites — uvx,
  the platform's config location, the provider, and the credentials behind it
  — and each can decline. The output directory was created *before* the last
  of them, so `vox desktop install` with no provider credentials in view
  printed "No TTS provider credentials found" and still left an empty
  `~/Music/vox` (or `--output-dir`) behind, contradicting the command's own
  documented promise to create nothing on a refusal. All four refusals now run
  before anything is written to disk.

## [5.0.2] - 2026-08-26

### Changed

- **The ratified per-turn `claude -p --resume` session-attach mechanism (DES-064) is confirmed unworkable by real measurement, and superseded.** A live operator call plus a 20-run repeatable benchmark found 13-25s median latency per turn, dominated by process spawn and Claude Code's own `SessionStart` hook cascade, not model latency -- one to two orders of magnitude over what the component-level testing (STT, TTS, turn detection) had shown was possible. The replacement (DES-066/DES-067, `vox-hobl`, ratified 2026-08-24): one persistent `pi --mode rpc` call agent held alive for a call's whole duration instead of respawned per turn, spiked and confirmed working across process persistence, real tool-use latency (~5-7s per turn including an actual file read, an order of magnitude faster), and read-only enforcement via `pi`'s native `--tools` allowlist -- verified live, including a spike-confirmed finding that the allowlist blocks writes but not disclosure, closed as a required implementation-mission scope item rather than left implicit. FR-4 (`docs/conversation-mode-prd.tex`) is revised and ratified to name explicitly that the new mechanism satisfies FR-4's intent (real task context, not a blank start) via a context snapshot taken at call start, not a literal resume of the primary session's live state. A new Z specification (`docs/conversation-mode-call-agent.tex`, `fuzz`-clean) formalizes the call-agent process lifecycle. This branch's own `SessionAttach` implementation (`ClaudeSessionAttach`) is unaffected by this pivot and remains the shipped mechanism until the replacement's own implementation mission (`vox-hobl.2`) lands against the same `SessionAttach` Protocol boundary -- see `DESIGN.md` DES-065/066/067 for the full evidence trail.

### Fixed

- **Bare `/model` collided with Claude Code's own built-in `/model`.**
  `plugin/hooks/session-start.sh` deployed every `plugin/commands/*.md` to
  `~/.claude/commands/` unconditionally, so `/vox:model` — already the
  documented, correctly-namespaced invocation — also acquired an unwanted
  bare top-level form (`/model`) that shadowed Claude Code's own slash
  command. `model.md`, `provider.md`, `voice.md`, and `recap.md` now deploy
  namespaced-only, as `/vox:model`, `/vox:provider`, `/vox:voice`, and
  `/vox:recap`. `/provider` and `/voice` are not known to collide with
  anything today; they're namespaced preemptively for consistency with
  `/model` — the same class of name a future Claude Code release could
  equally claim. `/recap` has no collision either, namespaced by explicit
  operator ruling for consistency with the other three. The five
  session-scoped verbs — `/vox`, `/unmute`, `/mute`, `/vibe`, `/music` —
  are unaffected and still deploy bare. An already-installed plugin drops
  the stale bare copies on its next session start.
- **Seven rounds of local review hardened the `vox call` conversation-mode slice after it shipped without one.** Two confirmed-reachable crash/hang bugs stand out: `LiveCallDriver.run`'s drive loop never checked whether `CallSession` had already ended the call itself (a `BareAuthMissingError` or an `ElevenLabsSTTProvider` auth failure both apply `EndCall()` mid-loop) -- the loop spun on mic chunks forever, holding the `UserPromptSubmit` lock, until Ctrl-C; and `--script` calls crashed with `IllegalTransitionError` plus a second, contradictory spoken message on the same class of permanent auth failure, because the scripted driver never got the live driver's own IDLE-mode hangup guard. Also fixed: an uncaught `SessionAttachError`/STT-transcribe exception that ended the entire call instead of recovering to listening (mirroring the low-confidence-STT recovery path already in place); an STT `ProviderAuthError` (a revoked ElevenLabs key) previously laundered into an infinite "didn't catch that, try again" loop instead of ending the call with an actionable message; a missing `ANTHROPIC_API_KEY` never actually pre-flighted despite `LiveCallDriver.create`'s own docstring claiming it was; a missing `claude` binary bypassing `SessionAttachError` recovery entirely; `typer.BadParameter` (an expected usage error) getting buried under a generic "call ended unexpectedly" crash message instead of typer's own clean CLI error path; raw exception text (including decoded subprocess stderr) spoken aloud on a failed `/call transfer`, a real voice-disclosure hazard; a 50Hz control-mailbox poll turned into a 250ms interval; unvalidated cross-process lock/control file fields (`pid`, `kind`, `target_session_id`) crashing instead of being treated as stale/discarded, including a `bool`-is-a-subclass-of-`int` gotcha that could wedge the lock on PID 1 forever; a corrupt/hand-edited `call.lock` file with invalid UTF-8 raising uncaught instead of being treated as no active call; an `asyncio.gather` task leak on a mid-exchange `stdout` failure; a second interruption during one agent-turn wait silently overwriting the first instead of folding both together (an FR-9 violation); stale `_pending_chunks`/turn-in-progress state surviving past a reply, corrupting the *next* turn's own latency measurements; and a `MicAudioSource` device-open failure leaving its internal queue permanently marked live. An entire unwired playback-sink subsystem (~700 lines, zero production callers) and `CallActor`'s unused command-queue methods were deleted rather than left as scaffolding, per a standing no-dead-code policy for a codebase with no production users yet. Duplication cleanup: a byte-identical pre-flight check and hangup guard, both previously copy-pasted across the live and scripted drivers, are now each defined once; a six-times-duplicated "no TTS provider configured" message now lives on the exception class that raises it; two hand-rolled JSON field validators were replaced with an existing shared `JsonObject` helper.

### Added

- **`vox call` speaks an instant acknowledgment quip and plays a periodic wait chime to cover the `claude` subprocess spawn latency (vox-36xc).** A benchmark confirmed the per-turn `claude -p --resume` subprocess spawn costs 13-25s median, leaving a human on a live call in dead silence for the whole round trip. Two stopgaps, both explicitly a latency *mitigation*, not a fix for the underlying spawn cost (that is vox-hobl, out of scope here): (1) `CallSession._speak_reply` now speaks a short conversational filler -- "Mm-hmm.", "One moment.", "Give me a second." -- drawn from a new `punt_vox.quips.CALL_ACK_PHRASES` pool immediately after a turn closes, before the `claude` round trip starts; deliberately a dedicated pool rather than reusing the existing `ACKNOWLEDGE_PHRASES` (that pool's register reads as acknowledging a coding task, not a live conversational turn). `TurnTimer` gains a new `ack_spoken` stage between `stt_response_received` and `claude_spawned`. (2) A new `punt_vox.voxd.conversation_mode.wait_cue.WaitCue` repeats the daemon's existing bundled "acknowledge" chime (`voxd/chimes.py`) every 8 seconds for as long as the `claude` round trip runs, cancelled the instant a reply arrives -- reusing a real, already-tested daemon primitive rather than building new audio-playback machinery or reaching for the full music-Program subsystem (`voxd/music_player/`), which needs either a fresh multi-minute ElevenLabs generation or a pre-authored catalog album and carries unneeded playlist state for a short "still working" cue. Both cues go through the same mic-echo gate (`MicAudioSource.set_listening`) every other spoken cue in the live call path already uses -- `LiveCallDriver` gains `_chime_and_gate`, mirroring `_speak_and_gate` -- so neither is captured as if the human said it. `vox call start --script` and the scripted-path tests pass `chime=None` (no-op) since a scripted call has no human waiting through real latency. New `commands/call_cues.py` (`DaemonCues`, bundling the `speak`/`chime` closures `call.py`'s `_run` used to build separately -- the same shared "blocking client, single event loop" state, now one class instead of two free functions) and `voxd/conversation_mode/wait_cue.py` (`WaitCue`/`ChimeFn`, extracted from `CallSession` to keep it under the 300-line module-size standard). The third piece, `--bare`, is now wired in as well -- see the entry below.
- **`vox call start` spawns `claude -p --resume` with `--bare` (vox-36xc).** Operator-confirmed empirically: `--bare` eliminates the `SessionStart` hook cascade every non-bare spawn pays (0 hooks fire in bare mode versus 9-28 measured in normal mode), accounting for most of the 13-25s median per-turn subprocess-spawn latency the ack quip and wait chime above exist to cover. **This is an auth-model change, not just a flag.** `claude --help` is explicit that bare mode's auth is "strictly `ANTHROPIC_API_KEY` or `apiKeyHelper` via `--settings`" -- no OAuth support at all, the opposite of every other `claude`-spawn call site in this package, which strip `ANTHROPIC_API_KEY` from the subprocess environment specifically so a resumed session uses the human's own already-authenticated claude.ai login instead of a possibly-stale env-var key. `ClaudeSubprocessEnv.__call__` gains a `keep_api_key` parameter (default `False`, unchanged for every other call site -- `SessionDiscovery` still relies on OAuth and still gets the strip); `ClaudeSessionAttach._subprocess_env` is the one caller that passes `keep_api_key=True`. A new `BareAuthMissingError` (a `SessionAttachError` subclass) is raised *before* the subprocess is even spawned when `ANTHROPIC_API_KEY` is absent, so `vox call start` fails fast with an actionable message instead of a doomed spawn burning the full 120s reply timeout and surfacing as an opaque "did not reply within 120s". **`vox call` now requires `ANTHROPIC_API_KEY` to be set and no longer works on an OAuth-only setup with no API key configured.**
- **`vox call start --trace-turns` prints a turn-by-turn latency trace (vox-gs9u.2).** Live testing found the biggest usability problem was opaque latency -- no way to see where time went when a turn was slow. A new `TurnTimer` collaborator (`voxd/conversation_mode/turn_timer.py`) marks nine stages per turn (speech detected, turn ended, STT sent/received with the confidence score, claude spawned, first reply frame, reply complete, TTS sent, playback starts) with elapsed time since both the previous stage and the turn's start. Every mark is logged unconditionally at DEBUG through a dedicated logger (`configure_turn_timer_logging` in `logging_config.py`) that is *always* forced to DEBUG on `vox.log` for the duration of a call -- a scoped exception to the shared-handler-shared-level design, so every call gets a durable, greppable trace whether or not anyone remembered to pass a flag. `--trace-turns` additionally echoes those same lines live to the terminal. (Named `--trace-turns`, not `--verbose`: this CLI already establishes `--verbose`/`-v` as "raise the client log level" on every other subcommand, and a second, same-named flag scoped to `call start` with a disjoint effect would have silently done two different things depending on flag position.)
- **Four defects surfaced only by placing real calls, all fixed in the same slice (vox-gs9u.2 continued, vox-qw1x).** (1) A 1133-character reply's real ElevenLabs synthesis (~43s) exceeded `client.py`'s fixed 30s `_TIMEOUT_SYNTHESIS`, killing the call mid-reply with `VoxdProtocolError`; `VoxClient.synthesize`/`VoxClientSync.synthesize` gain an optional `timeout` parameter (default unchanged for every other caller -- `mic:unmute`, `vox say`, the Stop-hook helper), and `vox call`'s `speak()` passes a longer bound. (2) `claude -p --resume` now refuses to start at all without `--verbose` when combined with `--output-format=stream-json` ("requires --verbose") -- added to the spawn argv, verified live against a real `claude -p --verbose --output-format stream-json` run that the added verbosity only emits `type: "system"` frames the existing frame-parsing already treats as carrying no text. (3) The larger `--verbose` payloads then exceeded `asyncio`'s default 64KB `StreamReader` line-buffer limit, raising `ValueError` before any reply content was collected -- raised to 10MB via `create_subprocess_exec`'s `limit=` kwarg. (4) A stale `ANTHROPIC_API_KEY` in the parent shell (exported by this org's own `.envrc` in every repo) silently outranked the resumed session's own claude.ai login, failing every turn's auth with 10 retries at HTTP 401 before giving up -- both `claude` subprocess sites (`ClaudeSessionAttach`'s per-turn spawn and `SessionDiscovery`'s `claude agents --json`) now strip it via a shared `claude_subprocess_env` helper; `SessionDiscovery.discover` also gained a 20s timeout it previously lacked entirely (a stuck `claude agents --json` hung `vox call start` indefinitely, before the call state machine, the lock, or any feedback existed).
- **`vox call start`'s "no provider configured" refusal speaks CLI, not MCP (vox-gs9u.2 continued).** It surfaced `SessionSpec`'s shared message verbatim -- "set one with `mic:provider` \<name\>", the MCP tool name, unusable from a terminal. `commands/model.py`/`commands/voice.py` already write their own CLI-appropriate hint for the identical condition; `call.py` now does too ("set one with `vox provider` \<name\>"). Separately, `vox say`'s and `vox rec new`'s own provider-resolution helpers (`__main__.py`'s `_fill_from_state`, `cli_rec.py`'s copy) now actually route through `SessionSpec.for_repo()` -- the shared config-lookup path all three surfaces are meant to share -- instead of each duplicating the same `ConfigStore(find_config_dir() or DEFAULT_CONFIG_DIR).read()` line, which had silently drifted out of sync with `vox call`'s own copy.
- **`make install` ships the `call` extra by default.** It built `vox` via a bare `uv tool install --force dist/*.whl`, silently omitting `sounddevice`/PortAudio -- every install crashed with `ModuleNotFoundError` the moment `vox call start` ran. `dist/*.whl[call]` as one unquoted shell token does not work (the glob engine treats `[call]` as a bracket expression in the pathname pattern); the glob is now expanded first via command substitution, then the extra is appended to the literal path.
- **`vox call start` places a real voice call by default -- live microphone capture and ElevenLabs speech-to-text (vox-gs9u.2).** Two prior gaps in the Conversation Mode slice are closed: `punt_vox.providers.elevenlabs_stt.ElevenLabsSTTProvider` transcribes each closed turn via `speech_to_text.convert` (a batch call, model `scribe_v1` by default), deriving an honest `[0.0, 1.0]` confidence from the SDK's per-word log-probabilities (a transcript-level confidence the SDK does not itself report) so FR-19's "ask the human to repeat rather than act on an ambiguous or failed capture" gate has a real signal instead of the scripted fake's canned value; `punt_vox.voxd.conversation_mode.mic_audio_source.MicAudioSource` captures the system microphone through `sounddevice` and yields `AudioChunk` at the same cadence `TurnDetector` was designed against. `sounddevice` ships behind a new `call` optional extra, not as a hard dependency -- `uv sync --extra call` / `pip install punt-vox[call]` -- because it requires PortAudio, a system-level (non-Python) library not otherwise needed by `vox`: Homebrew's `portaudio` on macOS, `libportaudio2` on most Linux distributions. Every other `vox` command works without it. `--script` (a JSON Lines file of pre-written turns) is now an explicit opt-in for demos, tests, and CI -- it no longer stands in for the primary way to place a call. `ScriptedTurn`/`ScriptedSTTProvider` moved to the new `punt_vox.commands.call_scripted` module. `/call transfer` re-attaches an in-progress call to a different session via `CallSession.replace_session_attach`, without ending the call; an invalid transfer request (no session found, or too many to pick from) declines the transfer and speaks why, rather than ending the call. The live path's mic-echo defense, the `MicAudioSource.set_listening` gate plus `estimate_speech_duration_s`-based hold, an atomic take-by-rename `CallControl.consume`, kill+reap hardening on every `ClaudeSessionAttach` failure path (including `BaseException`, not just `Exception`), a stale-lock refusal on `/call stop`/`/call transfer`, and FR-2's inactivity timeout actually wired into the live drive loop all landed in the same slice and are extracted into the new `punt_vox.commands.call_live_driver.LiveCallDriver`. **Known limitation:** the mic-echo guard is duration-estimated, not signal-based -- `VoxClientSync.synthesize` returns once voxd reports audio *enqueued*, not once it finishes playing, so `LiveCallDriver` closes the mic gate for an *estimated* speech duration plus a safety margin rather than the real one. This bounds the echo window; it does not eliminate it. A real fix needs either `client.py` to expose a genuine "wait for playback done" signal, or routing live-call playback through the already-built `PlaybackSinkActor` (vox-gs9u.3, not yet wired to any caller) -- both are follow-up work.

## [5.0.1] - 2026-08-23

### Fixed

- **The published v5.0.0 PyPI release could not start `voxd`.** The tagged tree
  predated `bdfe559` (#439, `vox-oyfs`), which migrated `voxd`'s lux client to
  the `punt-lux>=0.28` `LuxClient` facade. The released build still imported
  `LuxHubClient` and `LuxRestClient` directly from `punt_lux` at module load
  time — names that facade removed — so `voxd` raised `ImportError` on every
  launch against any current `punt-lux` install. launchd retried and
  throttled it into a permanent crash loop (`spawn scheduled`, exit code 1),
  and every hook silently degraded to "voxd not running, skipping
  chime/speech" with no other symptom. This release re-tags the already-fixed
  `main` so `voxd` starts cleanly again.
- **`punt_vox.__version__` was a literal that missed this same release's
  version bump.** `src/punt_vox/__init__.py` hardcoded `__version__ =
  "5.0.0"` — the CLI's `--version`, the MCP server's advertised version, and
  `vox doctor`'s daemon-staleness check all read it, and none of them noticed
  `pyproject.toml` had moved on. `__version__` is now computed once at import
  time from `importlib.metadata.version("punt-vox")`, the single source of
  truth `pyproject.toml` already feeds. `paths.installed_version()`, which
  backed the same value for `vox doctor` and `voxd`'s health response, no
  longer falls back to the literal on `PackageNotFoundError` — an uninstalled
  source tree is a broken environment, so it now raises with a message
  naming the fix (`reinstall with 'uv tool install punt-vox'`) instead of
  reporting a version that may not match what's actually running.

## [5.0.0] - 2026-08-19

### Fixed

- **An unreadable `plugin.json` made `session-start.sh` guess "prod" and provision against it.** Dev-vs-prod was a boolean read through `grep -q '"vox-dev"' "$PLUGIN_JSON" 2>/dev/null`, so a missing manifest — and, because the redirect collapsed grep's exit 1 (no match) with its exit 2 (read error), an unreadable one — fell through to prod: the more invasive branch, deploying commands out of `$PLUGIN_ROOT` into `~/.claude/commands` and writing the prod permission glob on the strength of a file the hook never managed to read. A wrong `PLUGIN_ROOT` therefore failed *open*. The read now has three outcomes (`dev`, `prod`, `unknown`) with grep's status captured explicitly, and `unknown` refuses to guess: it reports the reason through the hook's `additionalContext` — the only channel it has to the agent — and skips the retired-command cleanup, the command deployment, and the permission setup, while the Lux panel spawn (which reads no mode) still runs. The `2>/dev/null` is gone, so a read error's real cause reaches stderr instead of being swallowed. Exit stays 0 throughout: a SessionStart hook must not take the session down. Pinned by `tests/test_hook_gate.py::TestManifestRefusal`, which asserts both refusal shapes write *nothing* under an isolated `$HOME`, alongside a positive control proving the fixture is live — verified by mutating the initializer back to `prod` and watching both refusal tests fail.
- **`scripts/release-plugin.sh` reported success when the commands directory was missing.** `find` on an absent directory exits non-zero, but inside the process substitution that fed `dev_files` the status was discarded, so the script printed "No -dev commands found — name swap only" and committed a release that had stripped nothing. A `[[ -d "$COMMANDS_DIR" ]]` preflight now refuses first (verified: exit 1 with the path named, before any commit).
- **`scripts/restore-dev-plugin.sh` masked a failed `git add` of the commands it had just restored.** The add ran unconditionally behind `2>/dev/null || true` — tolerant because the usual case was a directory nothing had touched — and that tolerance also swallowed a genuine staging failure, producing a "restore dev plugin state" commit carrying none of the restored commands and reporting success. The add now runs only when the restore branch actually fired, and runs unguarded, so a real failure aborts.
- **`scripts/restore-dev-plugin.sh` never restored the dev commands it was written to restore.** Its guard was `git ls-tree -d <ref> -- <dir>/`, and the trailing slash asks git for a tree entry literally named `<dir>/`, which never exists — so the condition was permanently false and every release restored only `plugin.json`, leaving the dev commands deleted for good. The pathspec loses the slash, and the round trip is now verified end to end: seed a `*-dev.md`, run `release-plugin.sh` (name `vox-dev` → `vox`, dev command removed), run `restore-dev-plugin.sh` (name back to `vox-dev`, dev command back).
- **`scripts/release-plugin.sh` stopped stripping `*-dev.md` commands from the shipped surface.** It searched `.claude/commands/`, the project-local command directory the plugin's dev commands were deliberately moved *out* of, so `find` errored on a directory that no longer exists and any future dev command would have shipped to production. It and `scripts/restore-dev-plugin.sh` now address `plugin/commands`, where `session-start.sh` and `scripts/check-skill-permissions.sh` already look for the `*-dev.md` files they skip.
- **The lint workflow did not run `scripts/check-skill-permissions.sh`.** The job spells out `make lint`'s steps one at a time and this one was missing, so a command added without its matching `Skill()` grant in `session-start.sh` could land on main — surfacing as an unexplained permission prompt on first use — even though `make check` caught it locally. CI now mirrors the local gate.
- **Two hook tests spoke the wrong repository name whenever `TMPDIR` pointed inside a git tree.** `tests/test_hooks.py::_make_repo` built its fixture with a `.punt-labs/vox/` config but no `.git`, so `find_repo_root` walked straight out of the fixture and named the enclosing checkout ("punt-labs") instead of the fixture ("vox") — which is the default in this workspace, where `.envrc` sets `TMPDIR` under the repo. The fixture now carries its own repo boundary, as `test_hook_gate`'s already did for the same documented reason.
- **voxd LaunchAgent pins to the Aqua GUI session so afplay stops failing with `AudioQueueStart failed (-66681)` (vox-mwc2).** The `com.punt-labs.voxd.plist` written by `vox daemon install` gains `LimitLoadToSessionType=Aqua`, binding the agent to the graphical login session that owns the CoreAudio bootstrap context. Without the pin, launchd could bootstrap the agent into a Background context that mostly works but intermittently cannot start an audio queue -- 72 such failures were logged in one session before the diagnosis, each costing a ~15s hang in the playback queue as afplay blocked then exited rc=1 with `AudioQueueStart failed (-66681)`. Existing installs pick up the pin on the next `vox daemon install` (which rewrites the plist and restarts the agent). The per-playback `audio_env` diagnostic on macOS is rewritten in the same commit: it used to record five Linux-only env vars (`XDG_RUNTIME_DIR`, `PULSE_SERVER`, `DBUS_SESSION_BUS_ADDRESS`, `DISPLAY`, `WAYLAND_DISPLAY`) all as `<unset>`, which told the operator nothing about the actual failure and let those 72 lines accrue before `ps` surfaced the missing session membership. It now records `mgr` (launchd manager name from `launchctl managername`, cached per daemon lifetime), `ppid`, and `sid` -- the facts that reveal whether the process is inside the Aqua session. The Linux branch still captures the audio-socket env vars ffplay needs.
- **`voxd` no longer invents a provider; a missing credential is a rejection, not a laundered "operation failed" (vox-w3f8, PR 2 of 3).** `ProviderRegistry.get` used to accept `name=None` (reading the daemon's own working-directory `.punt-labs/vox/vox.md` via `ConfigStore` and, failing that, calling `auto_detect` — an `aws sts get-caller-identity` subprocess plus an env-var probe cascade). Both branches are deleted outright: `get(name: str, *, model=None)` now requires an explicit provider name, runs the new `ProviderCredentials.require` gate before the factory (so no uncredentialed provider ever reaches SDK construction — no billable call, no temp file, no cache entry), and raises the typed `ProviderUnavailableError` when the daemon has no key for a known provider. The daemon wire ops require `provider` on every synthesize/record/voices message (`voxd/speech_handlers.py`, `voxd/system_handlers.py`) — the last three "auto-detect" call sites move out of the daemon. The synthesize handler catches `ProviderUnavailableError`, `ProviderAuthError`, and `VoiceNotFoundError` (F2/F3/F5 per `docs/provider-authority.md` §4) BEFORE the broad `except Exception` and routes them through `WireReply.error` (message verbatim) rather than `WireReply.fault` (which laundered every diagnosable failure to `"operation failed"` — the second half of the reported log line). The typed errors override `__str__` for the same reason `VoiceNotFoundError` does (`BaseException.__init__` clobbers `args` set in `__new__`, and every assertion pins the FULL rendered message rather than a substring — the exact failure mode vox-ll26 documented). The `TTS_MODEL` environment probe is gone with the provider probe (§3.9): `ElevenLabsProvider` and `OpenAIProvider` no longer read `os.environ.get("TTS_MODEL")` at construction, and `TTS_MODEL` leaves `PROVIDER_KEY_NAMES` so `vox daemon install` stops snapshotting it into `keys.env`. `TTS_PROVIDER` survives as one thing only — an input to `ProviderCredentials.preferred()`, consulted by `DesktopInstaller.detect(None, ...)` at install time and (in PR 3) by `vox enable` — never as a run-time override of state. The daemon health payload drops `provider` (§3.5, D4): the daemon has no provider of its own to report, and per-provider readiness moves to the `provider_status` op PR 3 delivers. `vox status` and `vox daemon status --json` read the provider from `vox.md` now, not from the daemon health probe.
- **A session running both applets now gets both its Beads and Vox menu entries (vox-iyny).** Before this release the two applets a session spawned on one repository -- lux's `lux-beads` and vox's control panel -- declared identities that agreed on every field the Hub keys a connection on, so the second applet to connect silently took the first's Hub connection over: one menu entry vanished, and clicks on the survivor went to whichever program registered last. `AppletIdentity.for_session` now takes a program token first (`AppletIdentity.for_session("vox-panel", session_pid)`, mirroring the `SessionClaim.for_session("vox-panel", session_pid)` at the same call site), so `vox-panel` and `lux-beads` resolve to distinct Hub connections and both menu entries are live for the life of the session. Requires `punt-lux>=0.24.0`. Regression pinned in `tests/panel/test_applet.py` at the `ConnectionId` level -- the property that actually broke -- rather than at the label the identity happens to carry.
- **Vox Control Panel: voice roster refreshes on provider change (vox-w79f).** The panel's voice combo used to keep showing the previous provider's roster after a provider switch, and left the stored voice untouched even when it was not a member of the new provider's roster — so switching from `elevenlabs` to `espeak` while `voice=benno` left `benno` in place, and the next `mic:unmute` failed because espeak cannot render an elevenlabs voice. The panel's `_commit_provider` now refetches the roster from `voxd` for the new provider, clears the stored voice on disk when it is not in the new roster, and updates the held state atomically under the panel's own lock. The `VoiceRoster.voices()` port grows an optional `provider` argument (matching `VoxClientSync.voices`), and `PanelState.read` passes the current session provider so a resync after any switch — panel-driven or not — sees the right roster. Symmetric with the model-clear invariant vox-0rp9.12 already installed for `MODEL`.
- **`mic:notify mode="n"` retired — off is routed through `mic:enablement action="disable"` (vox-0rp9.5).** The MCP tool's `mode` argument was `str`, guarded at runtime for `{"y", "n", "c"}` — while the CLI's `vox notify` had accepted only `normal|continuous` since the tool-enable-disable standard (§2.3) retired the `y|n` vocabulary for enablement and moved off to `vox disable`. That divergence let a caller turn spoken notifications off through the wrong channel — via `mic:notify` — bypassing the marker-based enablement contract §2.3 mandates as the sole enable/disable path. `mode` is now `Literal["y", "c"]`, so FastMCP rejects an `"n"` call at the schema layer before dispatch (a stronger boundary than the runtime guard it replaces), with the docstring pointing callers at `mic:enablement action="disable"` for the off path. The internal state can still be `"n"` (from config load, from a disable) — the change is only at the tool INPUT boundary, not the state model. First task delivered under epic **vox-0rp9** (vox surface consistency — split model/provider/voice out of `/vox`, close CLI/MCP parity gaps).

### Added

- **`scripts/check-plugin-surface.sh` — a gate against the silent break the `plugin/` move makes possible.** Since a marketplace install fetches only `plugin/`, a `${CLAUDE_PLUGIN_ROOT}`-relative path that reaches outside the surface (or at a file it does not ship) works in the source tree and is simply absent on every installed copy: the hook runs, finds nothing, and the feature is quietly gone with no error anywhere. The gate resolves every `${CLAUDE_PLUGIN_ROOT}`/`$PLUGIN_ROOT` reference in the surface against the surface root, rejecting any that escapes via `..`, points at an unshipped path, or names a hook script without the executable bit git carries. It fails closed on its own extraction: if `hooks/hooks.json` stops carrying the placeholder, it errors rather than passing vacuously — the shape of the `ls-tree` bug fixed in this same release. Wired into `make lint`, `make report`, and the lint workflow; `tests/test_plugin_surface.py` drives it against fixture surfaces and asserts all four rejections actually fire, because a guard that never fires is indistinguishable from no guard. Current surface: 11 references, all resolving inside `plugin/`.
- **The `provider_status` op, `mic:status` provider readiness block, `vox doctor` per-provider readiness, and daemon-proposed `vox enable` (vox-w3f8, PR 3 of 3 -- closes the bead).** The observability half of `docs/provider-authority.md`: the F2 error message every synthesis surface now raises tells the user to run `vox doctor`, and until this landed, doctor could not answer. A new `provider_status` wire op on `voxd` returns per-provider readiness (built by `ProviderCredentials.report_all`) plus the daemon's `preferred` proposal (built by `ProviderCredentials.preferred`); `mic:status` gains a `provider_status` block for the state-declared provider (fetched fresh, never cached server-side, with a `voxd_unavailable` shape that mirrors `MusicStateView.unavailable`) and a flat `model` field; `vox doctor` gains a per-provider readiness section that reports the daemon's verdict (never the caller's environment -- the D1 correction from §3.5 that PR 2 already applied to the removed `(provider: ...)` line stays honored). `RepoEnablement.enable` gains a `ProviderProposal` collaborator that calls the new op and writes the daemon's proposed provider into `vox.md` on first enable (an unreachable daemon or a host with nothing ready is a true report -- `EnableOutcome` carrying `reason` in `{"written", "already_set", "voxd_unavailable", "no_ready_provider"}` -- not an error; the rest of enable still lands); a repo whose `vox.md` already declares a provider is never overruled. The wire types live in a new `punt_vox.types_provider` module, importable without any provider SDK on the path; `ProviderReadiness.reason` is `Literal["ok", "unconfigured", "unknown_provider", "no_credentials", "voxd_unavailable"]` -- the closed set the enumeration comment above the Literal names, one code path per value, so a new reason has to land in the Literal, the runtime `PROVIDER_STATUS_REASONS` frozenset, the producer site, and every render branch at the same time. `ProviderCredentials.ProviderReadiness` moves to the new module (single source of truth): the daemon builds it, the server serializes it, the client rebuilds it via `from_wire`. The require-and-report-share-one-map property (§3.4) is proven directly in `tests/test_credentials.py::TestRequireAndReportShareOneMap` -- an exhaustive 32-combination sweep asserting `require` rejects iff `report` reports not-ready, for every provider.
- **`SessionSpec` — one state-to-spec constructor every synthesis surface uses (vox-w3f8, PR 1 of 3).** Six surfaces used to build a `SynthesisSpec` from state independently — `mic:unmute` (`SessionConfig.fill_defaults`), `mic:rec new`, the Stop-hook speech helper, `vox say`, `vox rec new`, and the panel voice preview — and four did it wrong: `vox say` and `vox rec new` ignored `vox.md` entirely, `mic:model`/`mic:voice`/`commands/model`/`commands/voice` substituted `"elevenlabs"` for an unset provider, and the panel preview sent no provider at all. The new `punt_vox.session_spec.SessionSpec` class turns a `SessionState` snapshot (structural protocol satisfied by both `VoxConfig` and `server.SessionConfig`) plus an optional per-call override into a `SynthesisSpec` whose `provider` is guaranteed non-empty and whose `model` is validated against the resolved provider. Every synthesis surface now calls through it; state is the sole authority on which provider `voxd` runs. An unconfigured provider — including a hand-edited whitespace-only `provider: "   "` — raises `ProviderNotConfiguredError` (`docs/provider-authority.md` §4, F1); the F1 guard strips the candidate so no padded name flows through to reach the daemon as the less-actionable "unknown provider" F4. `PanelState.read` applies the same normalisation at the panel boundary so `state.provider` is always a non-empty stripped string or `None`, and every downstream panel site trusts that invariant without re-stripping. A hand-edited provider/model pair the provider does not offer raises `ModelNotAvailableError` (F7), rejected rather than silently substituted for the provider default; the same strip normalises the model. `ModelNotAvailableError` and `VoiceNotFoundError` (the F5 case, this bead's original incident) both render via `__str__` so `str(exc)` is the crafted sentence rather than the args tuple repr — a `BaseException.__init__` clobber that six F7 and every F5 surface would have reported as `"('eleven_v3', 'openai', ['tts-1', ...])"` without the override — and both tuple-copy the `available` list in `__new__` so a caller mutating the original list cannot change `str(exc)`. `mic:unmute` catches both and returns the same `{"error": ...}` envelope every sibling synthesis surface uses (never a bare exception), and the guard fires before session-vibe mutation so a refused call leaves no trace on `_session._vibe_tags`. Typed errors live in the new `punt_vox.types_synthesis_errors` module (PY-OO-2 three-classes-per-module keeps `types_errors` at two).
- **Humble Object Commands layer for the switch trio: `commands/{model,provider,voice}.py` (vox-0rp9.11).** Adopts the `commands/` package pattern from python.md Rule 5 and cli.md Pattern 2 (see Biff DES-022). The public library API is a `Ctx` (ConfigStore + VoxClientSync), a `CommandResult` (text + json_data + error + exit_code), and three callable command objects (`model`, `provider`, `voice`) each returning a `CommandResult`. The CLI wrappers in `__main__.py` collapse to arg parsing plus one `_run(cmds.model(_ctx(), name))` line, and the shared `_run` translates CommandResult into the OutputFormatter's JSON/text branching and the CLI exit code. This is a pattern-adoption slice: the remaining CLI subcommands stay inline pending a follow-up bead. `__main__.py` module_size drops 838 → 803 lines and avg_complexity 3.55 → 2.91.
- **Vox Control Panel — Provider and Model selectors (vox-0rp9.12).** The panel already exposed the session voice; provider and model were missing, so the fourth surface (alongside CLI, MCP, and slash) did not reach the same engine capabilities as its peers under the epic's fleet-wide parity contract. The Voice engine section now groups three combos: **Provider** (the closed 5-provider enum — `elevenlabs`, `openai`, `polly`, `say`, `espeak`, current highlighted), **Model** (the current provider's models, current highlighted; refreshes when the provider changes; a modelless provider renders a `(no models)` sentinel with no publish handler so the widget cannot commit an invalid selection), and **Voice** (unchanged, with its `▶` preview button). A provider change writes the new provider and clears the stale model in the same commit — model names are provider-scoped, so an `eleven_v3` left behind after a switch to OpenAI would drive an invalid request. Selections apply through the same `ConfigStore.write_field` path the CLI and `mic:provider`/`mic:model` tools already use; a failed write surfaces in the panel's own transient status line, never only in a log. Under the parent epic `vox-0rp9`.

### Changed

- **The shippable plugin surface moved to `plugin/`, so a marketplace install fetches only the plugin (DES-063).** `.claude-plugin/`, `commands/`, and `hooks/` now live under one `plugin/` directory, which lets the marketplace entry use Claude Code's `git-subdir` source (`"source": "git-subdir"`, `"path": "plugin"`) — a blobless partial clone plus `git sparse-checkout set --cone plugin`, so an install stops fetching whole directories: `src/`, `tests/`, `docs/`, `scripts/`, `tools/`, `typings/`, `.github/`, and this repo's own `.beads/`, `.punt-labs/`, and `.claude/` working state are all absent. Measured against this branch on GitHub: 47 files / 2.0 MB of working tree (4.1 MB including `.git`) versus 1,019 files / 11 MB (14 MB including `.git`) for an equivalent shallow full clone — a 22x file-count and 5.5x working-tree reduction, with `plugin/` itself at 124 KB. Note that cone mode always materializes the files sitting in the *repo root*, so ~1.9 MB of the remaining 2.0 MB is root documents and root state rather than the plugin — here the OO-ratchet artifacts (`.oo-audit.jsonl` 460 KB, `.oo-coupling-audit.jsonl` 176 KB, `.oo-baseline.json` 100 KB), `uv.lock`, `prfaq.pdf`, `CHANGELOG.md`, and `DESIGN.md`. Shrinking that remainder means moving root files into a subdirectory, which this change does not attempt. Nothing in the surface reaches outside itself at runtime — the MCP server is the `vox` binary on `PATH` (`plugin.json` runs `vox mcp`), and every hook script depends only on `$HOME`, that binary, and paths under the *consumer's* repo root — and `${CLAUDE_PLUGIN_ROOT}/hooks/*.sh` in `hooks.json` stays correct because the whole `hooks/` directory moved together, as does `session-start.sh`'s dev-mode `plugin.json` probe and `commands/` deployment, both derived from the script's own location. Two consequences for anyone working in this repo: dev loading is now **`claude --plugin-dir plugin`** rather than `--plugin-dir .`, because `CLAUDE_PLUGIN_ROOT` has to be the same directory the marketplace would check out; and every one of the repo's own references had to move with the surface — the shellcheck globs in the `Makefile` and the lint workflow, `scripts/check-skill-permissions.sh`, both release scripts, and the four test modules that locate hook scripts relative to the repo root. There is no packaging coupling to unwind: the wheel ships `src/punt_vox` via `uv_build`, and the one `importlib.resources` consumer reads `punt_vox.assets`. No user-visible behavior change; existing installs are unaffected until the marketplace entry is repointed.
- **`VoxClientSync.voices`/`VoxClient.voices`/`Cascade.fetch_roster` require a provider (vox-w3f8, PR 1 of 3).** State is the sole authority on which provider `voxd` runs, so the caller names it on every roster fetch — the wire never omits the field and the daemon never has to guess. The current callers all resolve one from state (or refuse F1) before calling; the `voxd`-side substitution that used to answer a `voices` request without a provider is the daemon half of the same defect and lands in PR 2. Listing does not require synthesis and does not refuse — `mic:model` and `mic:voice` with an unset provider return an honest `{"available": [], "current": null}` (not the ElevenLabs enum passed off as the session's), and `vox model` / `vox voice` do the same on the CLI. Refusing at listing time when a user is trying to learn what to configure is the worst possible moment to answer "configure something first". Setting a value (with a name argument) still refuses cleanly (`{"error": ...}` on MCP, exit 1 on CLI) because writing a wrong-provider model or voice into `vox.md` is the substitution class this bead exists to prevent. The panel returns an empty roster with a notice band when unconfigured.
- **DRY refactor: `punt_vox.cascade` module consolidates the switch-cascade helpers (vox-awm9, follow-on to vox-s5uv).** After vox-s5uv the cascade rule was in place but copied four times: the "fetch the roster, wrap a daemon fault as a typed sentinel" step lived twice in `server_switches.py` (once each on `ProviderTool._first_voice` and `ModelTool._first_voice`) and again in `commands/{provider,model}.py` and `panel/service._commit_provider`/`_commit_model`; the "first from the list, empty otherwise" default lived in three places. The new `punt_vox.cascade` module exposes a `Cascade` class with static helpers (`first_or_empty(seq)`, `default_model(provider)`, `fetch_roster(client, provider)`, `fetch_first_voice(client, provider)`) plus `RosterError` (typed sentinel for daemon faults) and a `RosterClient` protocol (structurally satisfied by both `VoxClientSync` and the panel's `PanelDaemonClient`). MCP + CLI + panel now call one static method each; the daemon-fault branch has one shape and the "first or empty" computation has one shape. Panel `_commit_provider`/`_commit_model` share a private `_fetch_roster_or_notice` helper so the two race guards no longer duplicate the fetch-and-abort body. Behavior unchanged; caller-observable output identical; 4053 tests still pass.
- **BREAKING: provider/model/voice cascade rule (vox-s5uv, epic vox-awm9).** Setting the TTS provider or model now populates dependent fields with deterministic first-from-list defaults instead of leaving them cleared or stale. On every surface — MCP (`mic:provider`, `mic:model`), CLI (`vox provider`, `vox model`), and the Lux Control Panel — setting **provider** writes provider + model = `MODEL_TABLE.available(provider)[0]` (empty for modelless providers like say/espeak/polly) + voice = `client.voices(provider)[0]`, all in one atomic `write_fields` call. Setting **model** writes model + voice = `client.voices(current_provider)[0]`. Setting **voice** cascades nothing. A re-publish of the same provider is still a no-op (no disk write, no roster fetch). A daemon fault on the cascade roster fetch aborts the write cleanly with an error envelope, matching vox-w79f: the tools never persist a provider whose voice roster we could not read. Callers that want three deliberate choices call the three tools in order (provider → model → voice); each cascade fills the dependents and the next explicit call overrides. Was: setting provider cleared model to empty and left voice untouched (vox-0rp9.1, vox-0rp9.4); setting model did not touch voice; the panel special-cased voice-clear per vox-w79f. Now: one deterministic rule on every surface.
- **One MCP tool and one CLI subcommand per switch: `model`, `provider`, `voice` (vox-0rp9.1 + .2 + .3).** The three mid-session switches -- TTS model, TTS provider, session voice -- previously spread across four verbs on three surfaces (`/vox model`/`/vox provider` slash sub-verbs writing through `mic:unmute`'s overloaded `model=`/`provider=` parameters, `mic:who` for voice listing, `/unmute <voice>` and `vox voice <name>`/`vox voices` for voice writes) now speak with one voice: three `mic:*` tools, three `vox` subcommands, three `/vox:*` slash commands. Each takes an optional NAME: no arg lists (marking the current selection); a name writes to the same `ConfigStore.write_field` choke-point the CLI has always used. Design landed at PR #397 (docs/vox-0rp9-model-provider-voice.md, §§2-4). **Breaking changes:**
  - **`mic:who` retired** -- the voice roster now lives on `mic:voice(name=None)`. The reply keeps `provider`/`current`/`featured` and renames `all` to `available` for shape parity with `mic:model`/`mic:provider`.
  - **`vox voices` retired** -- folded into `vox voice`, which with no argument lists the roster (marking the current selection) and with a name writes it.
  - **`vox voice` no longer errors on no argument** -- it lists. Callers who need the write path pass the name.
  - **`/vox model`/`/vox provider` slash sub-verbs retired** -- replaced by top-level `/vox:model`/`/vox:provider` with the same shape plus a no-arg `AskUserQuestion` picker. `/vox` retains only `enable`/`disable`.
  - **`/unmute [voice]` retired** -- `/unmute` no longer accepts a voice argument. `/vox:voice` owns the session-voice picker; `/unmute` remains the "enable voice mode" toggle.
  - **`mic:provider` schema tightening** -- the `name` argument is now `Literal["elevenlabs", "openai", "polly", "say", "espeak"]`, so an unknown provider is rejected at the FastMCP schema layer before dispatch.
  - **`mic:unmute` keeps its `provider=`/`model=`/`voice=` parameters in this release** -- Unit B (vox-0rp9.4) strips them in a follow-up PR, and it is the release note that carries the "breaking" flag for the schema strip. This release adds the dedicated tools; the strip lands next.
- **`vox install-desktop` retired -- use `vox desktop install` (vox-0rp9.6).** The compound-verb form violated cli.md §Subcommand naming (single verbs, no hyphenated compounds). The replacement is a nested subcommand group `vox desktop`, symmetric with the existing `vox daemon`. The old command is deleted outright (PL-PP-1 forward integration, no alias); `install.sh` never registered `install-desktop`, `README.md` and `vox doctor` hints now name the new form.
- **`vox desktop uninstall` added -- symmetric with `vox desktop install` (vox-0rp9.7).** The CLI previously had three install verbs (`vox install`, `vox daemon install`, and `vox install-desktop`) but only one uninstall (`vox uninstall`, plugin-only), so the operator had to hand-edit `claude_desktop_config.json` to undo a desktop registration. `vox desktop uninstall` removes the `vox` entry from `mcpServers` and preserves every other entry; it is idempotent (absent config or absent `vox` entry both report "nothing to do" and exit 0). `vox daemon uninstall` already existed; `vox status` now surfaces a `Desktop:` line (`registered` / `not registered` / `no config`) so the operator can see what needs uninstalling.
- **`vox daemon *` subcommands answer `--json`/`--verbose`/`--quiet` (vox-0rp9.8).** `install`, `uninstall`, `restart`, and `status` all now carry the shared OutputFlags used by `vox music` and `vox rec`, matching cli.md §Global Flags ("`--json` output for every command"). `vox daemon status --json` emits the daemon health snapshot -- `{status, port, pid, provider, daemon_version, uptime_seconds, queued, active_sessions}` -- the same shape `mic:status` returns for the daemon block, so a caller reads one shape whether it drives the CLI or the MCP tool.
- **Toggle command help text standardised (vox-0rp9.10).** `vox speak`, `vox notify`, and `vox vibe` now carry help text following one pattern: a one-line description of what the toggle controls, a bullet-style example line, and a `See also` cross-reference. Follows cli.md §Help text ("Help text is an agent interface, not just a human convenience... If help text is vague or incomplete, the agent will hallucinate flags.").
- **Overload parameters on `mic:unmute`/`mic:notify`/`mic:speak` and `vox notify` retired (vox-0rp9.4, Unit B).** With the dedicated switch tools/subcommands in place, the overload paths that let callers change engine or voice through a mode/synthesis tool are removed outright (PL-PP-1, no shims). **Breaking changes:** `mic:unmute` no longer accepts `provider=`/`model=` keyword arguments (its per-call `voice=` override on that single synthesis stays); `mic:notify` and `mic:speak` no longer accept `voice=` (use `mic:voice` for session-voice writes); `vox notify` no longer accepts `--voice` (use `vox voice <name>`). FastMCP schema introspection tests in `tests/test_switches_schema.py` pin the absence of the retired parameters so a regression is caught before the tool ships.

## [4.17.0] - 2026-08-09

### Added

- **The Vox Control Panel — a session-scoped Lux applet for mic mode, notifications, and voice (vox-mhwj).** A `Vox` menu entry, launched per Claude Code session (mirroring lux's own `lux-beads` applet, spawned by a `hooks/session-start.sh` block gated on `.punt-labs/vox/enabled`) rather than hosted inside `voxd` like the Music Player. Opening it shows a Notifications radio (Off/Normal/Continuous, mirrors `mic:notify`), a Mic Mode radio (Chimes only/Voice, mirrors `mic:speak`), and a Voice combo populated from the roster with a `▶` preview button. Changes apply immediately through the same `notify`/`speak`/`voice` settings the CLI and MCP tool already write; a failed write or an unreachable `voxd` is shown in the panel itself (a transient status line), never only in a log. The new `vox-panel` console script and a new `src/punt_vox/panel/` package (`punt_lux.applets`-style session claim, Lux leg, and settings service) are `voxd`-independent — the daemon has no new wire method and no daemon-side lux client for this feature.
- **voxd music player — the transport controls (phase 3, vox-tqo1).** The `vox.music` scene gains a transport row — previous, play/pause, next, stop — that controls the now-playing album. Pause and resume suspend and continue playback **in place** via a persistent `mpv` process driven over its JSON IPC socket — `set_property pause` freezes the decoder gaplessly and click-free, so a paused source holds its part cursor and cannot auto-advance while paused. The program audio tier (music now; audiobooks and podcasts later) runs on this one persistent mpv, a **hard dependency** `install.sh` installs beside ffmpeg and `vox doctor` errors on when missing or older than 0.35; chime and speech playback keep the built-in `afplay`/`say`/`espeak` players. A missing or crashed mpv surfaces `PLAYER_UNAVAILABLE` on the program status (the daemon and notifications stay up), and the mpv process/connection lifecycle (spawn, crash, bounded restart, orphan-reap) is modelled in `docs/mpv-program-player.tex` (`fuzz`-clean, ProB-checked). Previous and next move the cursor within the album (previous at part 1 and next at the last part are no-ops), and moving the cursor while paused repositions playback without un-suspending it. Play from any state starts or **switches** to a clicked album, restarting at part 1 — no stop-first required. The play/pause button renders `⏸` while playing and `⏵` while paused, and the whole row is inert while nothing plays (playback starts from an album's own Play button). The daemon gains `pause`/`resume`/`prev` alongside the existing `next`, on both the `mic:music` and `vox music` surfaces. The idle/playing/paused state machine, its transitions, and its invariants are modelled in `docs/vox-music-player-transport.tex` (`fuzz`-clean, ProB-checked) before implementation.
- **The `vox.music` scene reads as a media player, not a debug dump.** The album table is sortable (click a column header), shows catalogue-unique, ID3-derived friendly names (title-cased, timestamp-stripped, collision-suffixed) instead of generation slugs, and renders directly rather than behind a collapsing header. The playing album is marked by **selecting its row** — lux highlights it — rather than a `▶` prefix in the name cell, which previously fought both the column sort and the click-to-play key. Now-playing shows the album name and its `N of M` position; the static progress bar and the per-track title line (which only ever carried the generation prompt, never a song name) are removed.
- **An album title authored at generation (vox-cdvk).** `music on` / `music new` now take a `title` — a human album name the authoring agent supplies alongside the prompt — which becomes the album's name and rides the ID3 `TALB`/`TIT2` frames, so a generated album carries a real title in any music player instead of a `{vibe}-{style}-{date}` slug. Absent a title, the timestamp slug is the fallback; `play` still selects a saved album by name.
- **A refused Play or Stop is shown in the scene, not just logged (vox-xvaw).** When a `music.play` names an album that has left the catalog or has no ready tracks, or a `music.stop` cannot apply, the `vox.music` scene carries a transient warning in a dedicated status line (`⚠ couldn't play <name> — no longer in the crate`) and clears it on the next successful action — the click no longer fails silently with only a daemon-log line.
- **`[lux]`-prefixed lifecycle logging across the music-player lux legs.** Every connect, menu registration, subscription, scene push, inbound click, disconnect, and reconnect writes one greppable `[lux]` line to the daemon log, so the whole receive/publish lifecycle replays with a single `grep '\[lux\]' ~/.punt-labs/vox/logs/vox.log`.
- **voxd music player — the interactive receive leg (phase 2, vox-efa6).** The `vox.music` scene is now clickable: in-scene Play/Stop buttons carry a `publish` attribute (`play-<id>` → `music.play {album_id}`, `stop` → `music.stop`), and `voxd` holds one persistent lux hub connection that registers a `Music` menu entry, subscribes to the two topics, and translates each inbound event into a single playback command — a play replays that album, a stop turns the source off — after which the phase-1 change signal re-pushes the scene. The daemon names itself with one explicit lux identity (`kind=app`, `name=voxd`, a 30s menu lease) for both legs instead of deriving it from a working directory (closes vox-hrjx). The receive leg honours the modelled `LuxListener` invariants (`docs/vox-music-player.tex`): at most one connection and subscription at a time, each event dispatched exactly once, and a boundary that logs and drops a malformed frame or a playback refusal so one bad event can never drop the connection. A guarded restart loop wraps the whole connect/register/subscribe/listen cycle and re-registers the `Music` menu on **every** fresh connection — first connect and reconnect alike — so once a >30s lease expiry lets luxd sweep the menu, the next connection restores it; the leg relies on no surviving Hub state. Any fault out of the listen loop — including a protocol frame that fails validation deep inside it — is logged to the daemon log and the cycle restarts after a backoff, so the receive leg can never die silently, and a fatal fault in either leg tears the other down cleanly (one `asyncio.TaskGroup`) instead of orphaning it. The end-to-end live click — a real click on the lux display driving voxd playback — is live on this release, verified against luxd's Hub-side publish handler.
- **voxd music player — the `vox.music` lux scene (phase 1, push-only, vox-efa6).** `voxd` now hosts a headless app that mirrors the saved-album catalog and the current now-playing onto a lux scene, keeping a live browse-your-music surface truthful as playback and the catalog change. The daemon holds lux's public `LuxRestClient`, builds the `vox.music` scene (a now-playing marquee, a Stop control, and one Play-buttoned row per album), and re-pushes it on every state change — a play or stop from any surface (CLI, `mic`, or a lux click), an auto-advance on track-end, or a catalog `music new`/`music remove`. The player adds no audio machinery: it is a projection of voxd's one active source, and the modelled `PlayerView` invariants (at most one album playing; now-playing present iff playing; a played album is catalogued) are pinned in `docs/vox-music-player.tex`. The re-push never blocks playback: the change signal fires inside the control-channel single-writer but only hands the freshly built scene to a latest-wins mailbox, and the blocking `PUT /scenes/vox.music` runs off-thread on the publisher's own task, where a slow or unreachable luxd is logged and dropped — a dead display can never stall audio. The in-scene Play/Stop buttons render but are inert until the phase-2 receive leg lands.

### Changed

- **`vox music status --json` now nests the program block under `program` and adds `music_mode` (vox-bx7b).** It previously emitted the status record at the top level; it now emits `{"message", "program", "music_mode"}` — the same three fields `mic:music subcommand="status"` returns, from the one `MusicStateView` projection. A script reading `vox music status --json | jq .mode` reads `jq .program.mode` instead. This is the shape both MCP status surfaces already used; the CLI was the odd one out, and matching it is what makes the `music_mode` label reachable from the CLI at all.
- **`vox music get` takes a `--dest` (vox-bx7b).** It exported only into the current directory while `mic:music get` exported into any directory the caller named. `--dest` closes that gap; omitted, it still writes to the current directory.
- **The music halt verb is now `stop`, not `off`.** `vox music stop` and `mic:music stop` replace `vox music off` / `mic:music off`, aligning the transport vocabulary (play / pause / resume / prev / next / **stop**) with the lux "Stop" button. `on` is unchanged — it still starts the generative radio. There is no `off` alias: the old verb is gone on every surface (the CLI, the MCP `music` tool, and the daemon's `program_stop` wire method).
- **A bare `music play` replays the last-played album.** `vox music play` / `mic:music play` with no argument now repeats the album you last played instead of silently starting the first album in the catalog. The daemon records each single album it plays; a no-argument `play` replays that recorded album. When nothing has played yet it fails with `no album played yet; specify an album by id, name, or style/vibe` and prints the saved-album list, rather than starting an arbitrary album. `play <id>` / `play <name>` / `play --style/--vibe` are unchanged.
- **`punt-lux` floor raised to `>=0.23.0`** — require punt-lux >= 0.23.0 for album click-to-play, which ships the publish-event-payload passthrough (lux-r4pp) that delivers the clicked album row's key to voxd.
- **`punt-lux` pinned to the PyPI release `>=0.22.0`** (vox-hnfr), retiring the interim git pin now that lux ships the Hub-side publish handler and the reconnect port re-resolution the Music Player needs.
- **Enable/disable moved under `/vox` (`/vox enable` | `/vox disable`) to fix a slash-command namespace collision.** Enablement was exposed as top-level `/enable` and `/disable`, which claimed those generic verbs in Claude Code's shared slash-command namespace. They are now two more `$ARGUMENTS` subcommands of `/vox`, beside `/vox model` and `/vox provider`, calling the same `mic:enablement` tool with identical confirmation text. The old `commands/enable.md` / `commands/disable.md` are deleted (no shim), and `hooks/session-start.sh` retires them so an already-installed plugin drops the stale top-level commands on the next session start. The `vox enable` / `vox disable` CLI verbs are unchanged (DES-060).

### Fixed

- **The `vox music` CLI and the `mic:music` tool disagreed about the same music state (vox-bx7b).** A full parity audit across all twelve subcommands both surfaces expose found seven places where the two answered differently for identical daemon state, every one of them because a surface hand-projected a domain object instead of delegating to a shared projection. `vox music list --json` omitted each album's `format` and the `message` line `mic:music list` carries alongside `status`'s `message`/`program` pair; `vox music status --json` omitted the derived `music_mode`; `vox music get --json` omitted the `album_id`; the seven control verbs (`on`, `stop`, `play`, `next`, `prev`, `pause`, `resume`) dropped the daemon's own reason from their JSON, so a `--json` consumer saw `"applied": false` with no explanation the human channel had printed; `vox music play --style "  "` sent a whitespace tag the tool would have treated as absent, which also defeated the bare-`play` replay-last route; `vox music new --title "  "` bound a whitespace album handle; and any `vox music` failure emitted nothing on stdout under `--json` instead of the `{"error": ...}` envelope the tool returns. The projections now live in one place each — `SavedAlbums` (new `music_catalog_view` module) for the saved crate, `MusicStateView` for the running Program, and a `__post_init__` on both `StartRequest` and `SelectionRequest` that canonicalises their own tags — so neither surface can forget. A new `tests/test_music_surface_parity.py` drives both surfaces against one fake gateway and compares them field for field.
- **`mic:music subcommand="status"` did not exist, though `/music status` and the deposited guide both told agents to call it (vox-9gqu).** FastMCP builds the tool's schema from the `MusicSubcommand` literal and validates the argument before dispatch, so the documented call was rejected outright and never reached a handler — `/music status` and a bare `/music` were broken on the MCP surface, while the `vox music status` CLI worked. The verb now exists and reports the daemon's authoritative `program` block, the coarse `music_mode` label, and a one-line summary: the same music state the `status` tool reports, from one shared `MusicStateView` projection, so the two surfaces cannot drift. `hooks/suppress-output.sh` treats it as the query verb it is — the program state reaches the agent, instead of the stop-narration directive its `*` catch-all applies to fire-and-forget control actions.
- **A voice the config could not save reverted in the Vox Control Panel with nothing on screen saying why.** `Frontmatter.validate_value` rejects a value carrying a newline or a double-quote — a real risk for a custom or cloned ElevenLabs voice whose display name contains one — but it raised a bare `ValueError`, indistinguishable from the `ValueError` a malformed wire payload raises. The panel routed it to the log-only bucket, so the combo snapped back with no explanation, while the functionally identical disk-write failure correctly showed `⚠ couldn't save voice -- reverted to the last saved value`. Frontmatter now raises a dedicated `ConfigValueError` (a `ValueError` subclass, so existing handlers are unaffected), and the panel answers it the way it answers a failed write: re-sync from the real settings and show the notice.
- **Two-tier audio levels rebalanced so speech and chimes sit above music, not under it.** Voice playback ran at the `afplay`/`ffplay` default (100%) while the mpv music program ran at 30% — a roughly 3x gap that left narration hard to hear over the background track. The notification/speech tier now plays at 80% (`afplay -v 0.8`, `ffplay -volume 80`) and the music program at 60% (mpv `--volume=60`), an interim static balance confirmed workable by ear. User-tunable levels and dynamic ducking (drop the music while speech plays, then restore it) are the follow-up, tracked in vox-wy7u.
- **A stale `end-file` could skip the freshly-loaded track after a boundary next/prev.** The mpv player's ended-future was armed before `loadfile` was acknowledged, so an in-flight `end-file` `eof` from the still-loaded previous part could resolve the *new* track's future while the load was in progress — the loop then treated the just-loaded part as already finished and advanced past it. The future is now guarded so an `eof` for the prior load cannot resolve the new one.
- **A `next`/`prev` at the pool boundary restarted the current track instead of no-op'ing.** A boundary step is modelled as a no-op, but the step signal still declared an interrupt, so the control channel reloaded the current part from the start. A boundary no-op no longer fires the interrupt; playback is left untouched.

### Security

- **`cryptography` bumped `49.0.0` → `50.0.0` (GHSA-g6cj-pr64-35w5 / CVE-2026-69247, high severity, vox-2q3i).** A transitive dependency (`punt-lux` → `fastmcp` → `authlib`/`joserfc`, and `mcp[crypto]` → `pyjwt[crypto]`), not imported directly by vox. The vulnerable range (`>=44.0.0,<50.0.0`) exposed a Bleichenbacher oracle in PKCS#7 `EnvelopedData` decryption through distinguishable errors and timing. No source change required — every parent dependency already accepted the newer version; the resolved lock is the whole fix.
- **The persistent mpv is spawned with `--ytdl=no` alongside `--no-config`**, so a crafted media path cannot trigger network or script fetching through mpv's youtube-dl integration.
- **The now-playing album title is markdown-escaped** before it reaches the scene's heading element — a curated album name is trimmed but was not previously escaped for markdown/HTML metacharacters.
- **`MpvProgramPlayer.play` validates the resolved part path is a regular file contained in its album directory before `loadfile`**, matching the containment check the `music get`/fetch path already applies — a hostile on-disk manifest `file` field can no longer make `loadfile` open a path outside the album directory.
- **`OrphanReaper.reap()` treats a connect `EACCES` as a bring-up hard stop, not just a no-unlink.** An unprobeable socket previously left the path in place but still let the supervisor spawn a second mpv, breaking the single-mpv invariant; it now aborts the bring-up and folds into the existing retry-to-`failed` path.

## [4.16.0] - 2026-07-28

### Added

- **`vox enable` / `vox disable` — per-repo enablement (vox-ck3w, `tool-enable-disable.md` conformance).** vox now turns on per repo via a committed `.punt-labs/vox/enabled` marker. `vox enable`, run in a repo, deposits the `.punt-labs/vox/CLAUDE.md` agent guide, writes the marker, adds the `@.punt-labs/vox/CLAUDE.md` import to the repo's `CLAUDE.md`, additively registers the enable/disable skill permissions, and establishes an audible notify level (`normal`) so a freshly-enabled repo chimes and speaks on task completion — silence is `vox disable` (marker removed, hook gate closed), never an enabled repo left at `notify=n`; a re-enable preserves an existing `continuous` choice. `vox disable` reverses the import and marker, leaving the guide dormant (non-destructive); `vox disable --purge` removes the subtree. The same verbs are on the `mic` MCP surface (`mic:enablement` with `action="enable"|"disable"`) and as `/enable` / `/disable` slash commands — all three write a byte-identical marker. No auto-enable: vox never turns itself on as a side effect of use.
- **`install.sh --no-plugin` / `VOX_NO_PLUGIN=1` — CLI-only install (`install-cli-only.md` conformance).** Installs the `vox` CLI and its user-scope guidance import without the Claude Code plugin — for scripts, CI, and non-Claude harnesses. Both `curl … | sh -s -- --no-plugin` and `curl … | VOX_NO_PLUGIN=1 sh` work, and the plugin is auto-skipped when `claude` is absent. A `--no-plugin` agent drives vox through the CLI, guided by the deposited guide's unconditional CLI section.

### Changed

- **vox's audio session hooks gate on the per-repo marker.** The Stop, Notification, and PostToolUse chime/narration hooks now fire only in repos that ran `vox enable` — vox is silent in a project until it opts in, and a clone on a box without vox is a graceful no-op. This replaces the retired `vox.md`-presence check.
- **The deposited `.punt-labs/vox/CLAUDE.md` guide is surface-aware** — it routes an agent to the `mic` MCP tools when present, otherwise to the `vox` CLI, so a plugin-less agent can still drive vox.

### Removed

- **`/vox y|n|c` is retired** (`tool-enable-disable.md` §2.3 — `y|n` is not an enablement vocabulary). Per-repo on/off is now `/vox enable` / `/vox disable`; the notify level moves to `vox notify normal|continuous`. The legacy managed-section `CLAUDE.md` marker code (`managed_section.py`, `markdown_fence.py`) is removed in favor of the bare `@`-import writer.

### Security

- **`vox enable` refuses to follow a symlink at its tool-owned paths.** The `.punt-labs/vox/enabled` marker and the deposited `.punt-labs/vox/CLAUDE.md` guide are now written with `O_NOFOLLOW`, so an untrusted repo that plants either path as a symlink to a sensitive file (`~/.ssh/id_rsa`, credentials) can no longer redirect the write onto the link's target. Such a path is refused with a clear error across all three surfaces (CLI, `mic`, slash command); the target is never overwritten. The host `CLAUDE.md` and `.claude/settings.json` writes remain intentionally symlink-resolving (dotfile managers symlink those).

## [4.15.0] - 2026-07-25

### Added

- **`vox music on` — CLI pool authoring from stdin (Audio Programs Phase 1.5).** The `vox music on` verb returns — 4.14.0 removed it — now as the structured-input authoring path: it reads a 12-variation pool as JSON on stdin (`cat pool.json | vox music on --style <genre>`, where `pool.json` is `{"base_prompt": "...", "variations": [... 12 ...]}`) and starts a generating program from it. With no piped input (a tty or empty stdin) it falls back to the daemon's minimal prompt. A malformed pool — bad JSON, the wrong variation count, or a non-object payload — is a clean CLI error, not a traceback.

### Changed

- **One MCP tool per audio group (Audio Programs Phase 1.5).** The `mic` surface collapses the twelve separate `music_*` and `rec_*` tools into one `music` tool and one `rec` tool, each taking a `subcommand` argument — `mic:music` with `subcommand` in `{on, off, play, next, new, list, get, remove}` and `mic:rec` with `subcommand` in `{new, list, play, get, remove}`. The mapping is uniform (`vox <group> <subcommand>` corresponds to `mic:<group> subcommand=<subcommand>`), so the CLI and MCP are two views of one structure. Both surfaces build one `PromptSet` and send it to the daemon; the `music new` wire key is `base_prompt`.

### Fixed

- **`--json` in the trailing position on the `music` and `rec` subcommands (vox-cnak).** `vox music list --json` and `vox rec list --json` were rejected because the sub-app commands did not declare the flag; they now accept `--json`/`--verbose`/`--quiet` in every position, matching the top-level commands.

## [4.14.0] - 2026-07-25

### Added

- **One verb vocabulary for both audio stores (vox-jei3).** `vox rec` and `vox music` are now parallel command groups sharing `new` / `list` / `play <id>` / `get <id>` / `remove <id>` (music keeps `next` / `status`). `vox rec new "text"` synthesizes into the daemon-owned recordings store and prints the bare id; `vox rec list` enumerates it; `vox rec get <id>` writes the recording into the current directory under its store name; `vox rec remove <id>` deletes it. `vox music new "<prompt>"` generates one track from a verbatim ElevenLabs prompt into a fresh single-track catalog album (it does not disturb the running program); `vox music get <id>` / `vox music remove <id>` export/delete an album by its catalog id. The same verbs are exposed on the MCP `mic` surface at parity (`mic:rec_new`/`rec_list`/`rec_play`/`rec_get`/`rec_remove`, `mic:music_new`/`music_get`/`music_remove`), each routing through the one engine.
- **Chunked `get` transport — any size.** Fetching a recording or album part streams the bytes in bounded, ordered, sha256-verified chunks and lands atomically, so a long recording or a real multi-MB music track transfers in full.

### Changed

- **`vox music play` accepts a bare `<id>` positional** in addition to the shipped `--style`/`--vibe`/`--name` tag selection (both resolve).
- **`get` never names an output path** — it writes into the current directory under the store's own name, refusing to clobber an existing target.

### Removed

- **The scattered top-level `vox record`, `vox play`, and `vox fetch` commands, the `-o`/`--output` flag on the old `fetch`, and `vox play <localfile>`** — superseded by the `vox rec` group (forward integration, no aliases). Local files are played with the OS tool (`afplay`/`ffplay`); `vox say` stays the ephemeral speak-now verb. The 700 000-byte single-frame fetch ceiling (`FETCH_FRAME_LIMIT_BYTES`) is gone with the chunked transport.
- **`vox music on`** — start the background-music radio with `vox music play --style <genre>` (or `--vibe`) instead; `vox music off` still stops it.

## [4.13.1] - 2026-07-22

### Security

- **Blocked record/play/fetch operations now leave an audit trail in `vox.log` (vox-1hbo)**: the vox-zu39 containment correctly *refused* a hostile record `--name` or a play/fetch `ref` (absolute, traversing `..`, separated, empty) and an unknown recording, but the rejection was silent — a `grep` of `vox.log` for a blocked path-escape probe returned nothing, so an operator could not detect probing of the recordings root while successes and resource failures were both logged. Every rejected daemon store op (a containment `ValueError` **and** a not-found probe) now emits one `WARNING` to the single `vox.log`, carrying the wire request id and the reason, so a blocked attempt is greppable alongside everything else. The logging is centralized: a new `WireReply` value object (bound to one request's socket and id) is the one place record, play, and fetch emit an error frame, and it logs the rejection there — the duplicated per-handler `_error`/`_safe_reply` helpers are removed. The attacker-controlled name/ref is **sanitized before it reaches the log** — newlines and control characters are escaped and the field is length-capped — to close a log-injection vector into `vox.log`; the client-facing error frame carries the message verbatim, so the wire protocol and exit behavior are unchanged. The store validator (`RecordStore`, shared by record/play/fetch) additionally now **rejects any control or non-printable character in a name** (`not str.isprintable()`), not just NUL — a crafted `--name` with an embedded newline or terminal escape is refused before any filesystem touch, closing a terminal/log-injection path through the record locator that would otherwise print the raw name. The rejection is delivered and audit-logged like any other; an oversize `fetch` (a legitimate too-large recording, not a probe) is logged at `INFO` for a symmetric audit trail. Closes vox-1hbo.

## [4.13.0] - 2026-07-22

### Added

- **`vox fetch <id> -o <path>` materializes a stored recording (vox-dvri, vox-eoq9)**: always retrieves the recording's bytes from the connected daemon (a single-frame wire transfer) and writes them to a local path. There is no local-copy shortcut — a same-named file under this machine's recordings dir is not provably the connected daemon's recording, so the client fetches the bytes; a recording above the single-frame limit is refused (retrieve it from the daemon host directly). The reference is a bare store id/name; no daemon path is named.

### Fixed

- **`vox record` no longer breaks past ~1 MiB — no audio crosses the wire (vox-tnum)**: a long recording (a ~6000-char text = a ~3 MB MP3) died with `ConnectionClosedError: sent 1009 (message too big)` because the daemon returned the audio as a single WebSocket frame over the client's 1 MiB `max_size`; a fresh long synthesis also blew a fixed 30 s client timeout, and both the client-side `ConnectionClosedError` and a daemon-side `AssertionError` on the interrupted send surfaced as raw tracebacks. The transport is deleted, not tuned: **`voxd` now writes the synthesized MP3 to disk itself (atomically, via a temp file + `os.replace`)** — no audio crosses the wire, so there is no frame ceiling and no receive buffer to bound. The client waits for the terminal reply under a length-scaled deadline (`60 + 0.05·len`, capped at 600 s) after an immediate `recording` ack, so a legitimate multi-minute synthesis is not abandoned. Every transport failure (`ConnectionClosed`/`WebSocketException`/`OSError`) is wrapped into a one-line CLI error instead of a traceback, and the daemon's reply is guarded so a client vanishing mid-transfer can neither crash it nor corrupt its send state. The old byte-return path and `recording.py` (`RecordingSink`) are removed (forward integration, no shim). **Superseded within this release by vox-dvri** (see Changed / Security): `#351`'s client-chosen `output_dir`/`output_path` and the `{path, bytes}` return are replaced by the daemon-owned recordings store and a locator (`RecordResult`) — `record` no longer takes `-o`, and remote record is now coherent (`vox play`/`vox fetch` by store id) rather than out of scope. Design of record: `docs/vox-tnum-record-transport.md` → `docs/vox-dvri-daemon-audio-host.md`. Closes vox-tnum.
- **"One `vox.log`" now actually holds every record — the ship transport and `vox-fallback.log` are gone (vox-2594)**: v4.12.5's fdmm logging rebuild promised a single log but shipped two — a hook that did no daemon work (the `Stop`/`UserPromptSubmit`/`SubagentStop` skip paths, config updates) never opened a WebSocket, so its records drained into `vox-fallback.log` even with the daemon up, and those hooks are the majority of fires (live measurement: 4.2 MB fallback + rotations vs a 404 KB `vox.log`). The transport is deleted rather than patched: **every process — daemon and every client — now appends directly to one `vox.log`** through the multi-writer-safe `O_APPEND` line writer (`AtomicAppendLog`), so a record reaches the file by local syscalls with no socket and no daemon dependency (DES-017 preserved: a hook's logging hot path never waits on a round-trip). The four ship modules (`log_ship.py`, `log_flush.py`, `log_wire.py`, `voxd/log_sink.py`) and the fallback file are removed outright — no shim, no migration. The one new safety mechanism is a `flock` shared/exclusive rotation protocol on a stable lock file (shared lock held across every append; exclusive lock + size re-check to rotate), formally modeled in `docs/vox-2594-log-rotation.tex` (fuzz-clean) and tested by invariant name: no lost or torn line under concurrent writers, no write to a renamed file, at most one rotator, `0600` on the active file and every backup. Stale pre-fdmm runtime files (`tts.log*`, `voxd.log*`, `hook-errors.log`, `voxd-stderr.log`) are confirmed unwritten and cleaned up. Design of record: `docs/vox-2594-unified-log.md` (DES-048). Closes vox-2594.

### Changed

- **The daemon is the audio host: `vox record` captures to a daemon-owned store, `vox play` plays on the daemon host (vox-dvri, vox-ovb7, vox-eoq9)**: `vox record` no longer takes `-o` and never names a daemon path. It synthesizes into a daemon-owned recordings store (`~/.punt-labs/vox/recordings`, `0700`) under a content-addressed name (or an optional bare `--name`) and prints a **locator** — the store id plus, locally, the on-disk store path; remotely, the host with the `vox play`/`vox fetch` commands. `RecordResult` becomes `(id, name, store_path, byte_count, cached)` — a locator, not a client write path. **`vox play` now routes through the daemon** (a `play` wire op onto the serialized `PlaybackQueue`), so a recording plays on the machine with speakers even when driven from a remote client; an argument that is an existing local file still plays client-side (loopback = the right machine). New `play(ref)`/`fetch(ref)` methods on `VoxClient`/`VoxClientSync`, and the MCP `record` tool drops `output_path`/`output_dir` for a bare `name` and reports the store locator. The `#351` `output_dir`/`output_path` absolute-path wire contract is superseded, not bridged (forward integration, no shim). Design: `docs/vox-dvri-daemon-audio-host.md`; containment model `docs/vox-dvri-record-store.tex` (fuzz-clean); ADR DES-049.
- **prfaq + README repositioned — vox is the voice and audio layer, not a notification tool, with three co-equal surfaces (vox-iyqq)**: the PR/FAQ (v1.3 → v2.2) and the README lede now lead with vox as the voice and audio layer for AI coding agents — voice personalities, mood-aware `/vibe` delivery, background music — of which spoken notifications are **one use, not the whole product**. The eyes-free benefit is stated only to what the evidence supports: listening and watching the screen draw on largely separate cognitive channels (Baddeley working-memory dissociation + HCI audio-notification sources) — with **no** "reduces cognitive load" claim, no percentage, and no misapplied modality-effect or dual-coding citation, plus an explicit boundary disclaimer in the evidence FAQ. The **MCP server**, the **Python library** (`VoxClient`/`VoxClientSync`), and the **`vox` CLI** now get co-equal, first-class treatment with a concrete example each, so vox reads as usable outside a Claude Code plugin. **Fun is a feature (DES-047)**: entertainment is now in scope — the old "agent personality voices / not personality entertainment" Won't-Do exclusion is **deleted**; the agent-as-DJ is called out (shipped) and codebase-aware podcast/audiobook programs are on the roadmap. The work/notification voice's mood stays honest signal, not a performed persona (DES-042 unchanged). The competitors FAQ is rewritten as a factual **AgentVibes head-to-head**: it concedes voice-quality parity (AgentVibes shipped ElevenLabs in v5.11.0, 2026-06-27, so premium voice is no longer a vox differentiator) and rests vox's edge on its reusable importable engine (`VoxClient`, used by langlearn-tts), dynamic auto-`/vibe` mood (vs 19 static personalities), generated vibe-matched music (vs a bundled MP3 catalog), and lean Python footprint (vs ~65% JavaScript + a `blessed` TUI) — with an honest note on what vox can learn from AgentVibes (offline voice breadth via local neural models). Closes vox-iyqq.

### Security

- **`vox record` can no longer overwrite an arbitrary file as the daemon user — the daemon owns the recordings store and every path stays inside it (vox-zu39)**: `#351` moved recording writes daemon-side but let a wire client dictate the absolute `output_dir`/`output_path`; `RecordHandler` checked only `is_absolute` and `RecordSink` `mkdir`-ed the parent and `os.replace`-d onto it. Across the documented remote setup (machine B holds A's `VOXD_TOKEN`, `docs/guide-remote-setup.md`) a compromised B could make A's daemon overwrite any file A's user can write — `~/.zshenv`, a launchd plist, an ssh key — i.e. likely RCE. The token authorizes audio operations, not filesystem writes as the daemon user. The fix removes the primitive by construction: a client now supplies at most a **bare name** (or nothing → content-addressed), and a new `RecordStore` resolves it under a daemon-owned `0700` root, **rejecting anything absolute, separated, traversing (`..`), empty, or NUL-bearing before any filesystem touch** and verifying `resolved.is_relative_to(root)` *after* `.resolve()` (so a symlink or `..` cannot smuggle an escape) before the existing atomic `mkstemp`-fd write. The same containment guards the new `play` and `fetch` wire ops. The trust boundary is **not** the network interface — a loopback peer can be a tunnelled remote — so peer address is never a security input. The containment invariant is formally modeled in `docs/vox-dvri-record-store.tex` (`fuzz -t` clean) and tested by name (`test_wire_absolute_path_rejected`, `test_wire_traversal_rejected`, `test_write_cannot_escape_root`, `test_token_does_not_grant_fs_write`). Closes vox-zu39.

## [4.12.5] - 2026-07-19

### Changed

- **Logging consolidated onto a single `vox.log`, with per-decision observability and a humble `log_level` toggle (vox-fdmm)**: the daemon (`voxd`) becomes the *single writer* of one durable log. Every client process — the `mic` MCP server, each hook, the CLI, detached playback — ships its log records to `voxd` over the WebSocket it already opens (`log_ship.py` → `voxd/log_sink.py`), which re-emits them into `vox.log`; the multi-writer `tts.log` and its rotation race are deleted, and the two duplicated `dictConfig` blocks collapse into a single owner (`logging_config.py`: `configure_daemon_logging` + `configure_client_logging`). When `voxd` is unreachable — a daemon-down hook, a failed send, or a client that never connects — records fall back to a local `vox-fallback.log` via a reusable multi-writer-safe `O_APPEND` sink (`append_log.py`, which also now backs `vibe-trace.log`). The long-lived MCP server drains its buffer every ~2 s so records are durable within seconds, not only on the next tool call (`log_flush.py`). **`voxd.log` is renamed to `vox.log`** (it now carries both daemon and client lines). **No-silent-gaps observability**: Program mode transitions log once on change at the control-channel choke point, generation success is logged symmetrically with failure, provider auto-detection logs a deduplicated decision line (with the AWS probe recording *why* Polly was skipped at DEBUG), and a malformed hook payload logs a byte-count-only WARNING. **Noise reduction**: the seven-lines-per-chime collapse to one `played chime: done`; synthesis cache/direct-play lines become plain sentences (`synthesized 5 chars with openai, cached`); the daemon env dump, per-field config writes, transport connect/disconnect, and the config-absent hook line all drop to DEBUG; the `mcp` framework request logger is suppressed and replaced by a vox-owned `mic:<tool>` line per invocation. **`log_level`** is a new ephemeral config key (default `info`); `vox log debug|info` (and the level shown by `vox status` and `mic:status`) raises verbosity when debugging — client processes apply it immediately, the daemon on `vox daemon restart`. A daemon-startup crash during logging construction is captured to a dedicated `vox-boot.log` (`voxd/crash_logging.py::install_bootstrap_excepthook`). The `hook-errors.log` shell redirect is removed (hook warnings now ship to `vox.log`). Closes vox-fdmm.
- **Slash-command voice arguments drop the `@` sigil (vox-qefg)**: the documented form is now bare — `/unmute matilda` and `/unmute` (no argument) to browse — instead of `/unmute @matilda` / `/unmute @`. Typing `@` in the Claude Code prompt triggers its @-mention / file-path autocomplete, which mangled the argument before vox ever saw it. Help text (`commands/unmute.md`, `commands/vox.md`, `README.md`, the deployed agent guidance) now shows the bare form. Parsing is lenient: a stray leading `@` is stripped so an old-habit `/unmute @matilda` or `vox voice @matilda` still resolves to `matilda`, and a lone `@` is treated as no argument. `SynthesisSpec` normalizes its `voice` field once, so every synthesis path (CLI `vox say`/`record --voice`, the `mic:unmute`/`mic:speak` MCP tools) inherits the leniency from a single choke point.

### Security

- **`voxd`'s `/ws` now rejects browser-origin handshakes as CSWSH / DNS-rebinding defense**: `WebSocketRouter.handle_connection` refuses any handshake carrying an `Origin` header (close 1008, metadata-only WARNING) before inspecting the auth token. Browsers always send `Origin` on a WebSocket handshake; vox's native Python clients (CLI, hooks, MCP server, remote over `VOXD_HOST`/SSH tunnel) never do — so native and remote clients are unaffected while a scripted cross-site connection from a browser is turned away.
- **`mcp` SDK bumped 1.27.1 → 1.28.1, resolving three High Dependabot alerts (vox-uujq)**: the direct `mcp` dependency (`pyproject.toml`) is repinned to `>=1.28.1` and `uv.lock` is re-resolved (`fastmcp` stays at 3.2.0 — its own `mcp` requirement was already satisfied by the new floor). Exposure verified against vox's actual runtime paths, not assumed from the advisory text: (1) **#35** (GHSA-hvrp-rf83-w775, experimental task handlers letting one client read/cancel another's tasks, fixed in 1.27.2) — **not exposed**; nothing in the tree calls `server.experimental.enable_tasks()` (`grep -r enable_tasks` is empty). (2) **#37** (GHSA-vj7q-gjh5-988w, `mcp.server.websocket.websocket_server` accepting WS handshakes with no Host/Origin check, fixed in 1.28.1) — **not exposed**; `voxd`'s `/ws` endpoint (`src/punt_vox/voxd/daemon.py`, `src/punt_vox/voxd/router.py`) is a Starlette `WebSocketRoute` on its own ASGI app, never the SDK's deprecated websocket transport. (3) **#36** (GHSA-jpw9-pfvf-9f58, SSE/Streamable-HTTP session lookup by ID alone, no principal check, fixed in 1.27.2) — **not exposed**; the mic MCP server (`src/punt_vox/server.py`) runs `mcp.run(transport="stdio")` only — no SSE or Streamable HTTP transport is wired up anywhere. The bump is still required: Dependabot flags the dependency regardless of whether the vulnerable code path is reachable, and the pin floor now excludes the vulnerable releases outright. Closes vox-uujq.
- **Log files are created private atomically, re-tightened at startup, and never fail silently (vox-cn0p)**: three hardening changes to `PrivateRotatingFileHandler` close the gaps left after the initial `0600` work landed. (1) **New log files are created `0600` atomically** — `_open()` pre-creates the file with `os.open(..., O_CREAT | O_NOFOLLOW, 0o600)`, so a brand-new log carries owner-only permissions the instant it exists, closing the sub-millisecond window a plain `open()` + `chmod` leaves at the umask default. `O_NOFOLLOW` additionally refuses a symlink at the log path — never legitimate, and a redirect-through-symlink vector — surfacing as a loud configuration error rather than writing through the link. (2) **The active file and every backup slot are re-tightened to `0600` on handler construction, not only on rollover** — a legacy `0644` backup left by an earlier, laxer run that never rotates is now fixed the first time the handler runs (via the `from_config` startup factory that both `tts.log` and `voxd.log` use), instead of staying world/group-readable until it happens to rotate. (3) **A file that cannot be tightened is surfaced, not swallowed** — a `chmod` that genuinely fails (changed ownership, a root-run leftover) is collected and reported as a durable `WARNING` in the now-live log naming the still-loose path, so an un-securable log leaves a greppable trace rather than silently remaining readable. Tightening remains fail-open, so a transient permission error never crashes logging. Closes vox-cn0p.

## [4.12.4] - 2026-07-18

### Security

- **The logging surface no longer leaks secrets, forges records, or duplicates sensitive logs (vox-q637)**: a security pass over how vox writes logs closes seven distinct exposures. (1) **Log files and every rotated backup are forced to `0600`** — a new `PrivateRotatingFileHandler` (`log_handlers.py`) opens **both the client `tts.log` (`logging_config.py`) and the daemon `voxd.log`** owner-only and, on every rollover, overrides `doRollover` to chmod the active file **and every** `.N` backup to `0600`. This is stronger than tightening on `rotate`: the stdlib only routes the `base → .1` shift through `rotate` and shifts the outer `.N → .N+1` backups with a bare `os.rename` that preserves the source's mode — so a backup left `0644` by an earlier, laxer run would keep those bits as it ages outward. Overriding `doRollover` tightens the whole chain, so a session's transcript of provider names, voices, and request IDs is never world-readable on a shared host. (2) **Auth rejections are logged at the daemon's one authentication boundary**, recording only metadata (remote address, outcome) — never the presented token or key. (3) **The ElevenLabs music prompt is no longer logged verbatim at INFO**: a generated-music prompt (potentially long, user/agent-authored content) now logs its length and a short hash at INFO, with the full text only at DEBUG. (4) **Untrusted interpolated values can no longer forge or corrupt a log line**: a shared `LogSanitizer` (`log_sanitize.py`) maps every C0 control, DEL, and the full C1 range U+0080–U+009F — which includes CSI (U+009B), the start of an ANSI escape sequence and a terminal-corruption vector on `cat` — plus the Unicode line separators U+2028/2029 to visible escapes, applied to the free-form external sink (a player subprocess's stderr) so an embedded newline cannot inject a second record and a raw control byte cannot corrupt a terminal; the wire-scalar sinks (request ID, provider, voice, chime signal) log via `%r`, which neutralizes the same code points. (5) **The daemon logs exactly once, to the `0600` `voxd.log`**: the parallel stderr `StreamHandler` — whose output launchd captured into a world-readable `voxd-stderr.log` and systemd into the journal — is removed, along with the launchd `StandardOutPath`/`StandardErrorPath` keys, so no second, unprotected copy of the records exists. (6) **`vibe`/`vibe_tags` are logged by length, not content**: the config writer logged every set value verbatim at INFO, persisting the expressive, agent-authored mood text in the durable config log; those two keys now log a `<N chars>` summary while all other keys still log their value for operability. (7) **An uncaught daemon exception can no longer vanish silently**: removing the stderr handler in (5) left a crash with nowhere to surface — launchd no longer tees stderr and the journal receives nothing — so a new `CrashLogger` (`crash_logging.py`) installs a `sys.excepthook` (sync/startup path) and an asyncio loop exception handler (fire-and-forget tasks) at daemon startup, both routing an uncaught exception with its full traceback to the `0600` `voxd.log`, so a fatal error is recorded rather than lost. Closes vox-q637.

## [4.12.3] - 2026-07-17

### Fixed

- **`[vibe-trace]` observability now writes to a durable log file (vox-9po7)**: the vibe→music and auto-vibe proof trace previously went to the mic-server/hook stderr, which the Claude Code host discards — so `grep '[vibe-trace]'` found nothing and the DES-046 proof was unreachable at runtime. Traces now append to a persistent, greppable file at `~/.punt-labs/vox/logs/vibe-trace.log` (multi-process-safe atomic appends); the stderr path is removed. The trace sink's health is queryable through `mic:status`. Proof recipe: `commands/vibe.md`.

## [4.12.2] - 2026-07-16

### Changed

- **A mood change now re-pools the music while it's playing (vox-1jke → vox-q1z4)**: setting the session vibe — via `/vibe <mood>` or the agent's own auto-vibe assessment — now switches the background music to match the mood, *when music is already playing*. The current track finishes, then playback switches to the `(new_mood, style)` pool: an existing pool rotates in for free, a new one is generated from rich, mood-colored genre prompts (e.g. `flamenco` + `relaxing` → slow soleá/guajira; `flamenco` + `intense` → fast bulerías). When music is **off**, a vibe change updates the speaking mood only — a music no-op. There is no confirmation and no credit prompt; the re-pool is the intended effect. Design: **`vibe()` stays a pure voice-mood tool** — it does not drive playback. It reads music status read-only and returns an imperative `music_hint` directive that steers the agent to author the prompts and call the existing `music` tool, which performs the re-pool (clean layering — vibe = mood, music = music, agent = orchestration). The hint fires only on genuinely-audible playback (never on a failed/retrying pool), and the playing style is tracked so the hint always names the genre actually playing (correct across `music_play` and `music off`). Because the mechanism is soft (it relies on the agent following the hint), a stable `[vibe-trace]` event log at each link (nudge → vibe-set → re-pool) makes it *provable* — `grep '[vibe-trace]'` shows whether the chain fired, and equally whether auto-vibe is working. Design: DES-045, DES-046. Closes vox-q1z4.

## [4.12.1] - 2026-07-15

### Changed

- **The ♪ music panel speaks like a DJ (vox-1jke)**: the `music` control panel lines are now DJ-booth flavored and varied — `/music on` reads `♪ dropping a trance beat` / `♪ trance in the booth` / `♪ cueing up trance`, `/music off` reads `♪ fading out` / `♪ that's a wrap` / `♪ decks off`, a replay reads `♪ now spinning: <name>` / `♪ <name> — encore`, a skip reads `♪ mixing the next one in`. Previously these lines were dead: the hook's phrase pools keyed off `.status`/`.style`/`.name` fields the music tools never return, so the panel silently showed a generic line (fixed to echo the plain server message in vox-lf6b). Now the **server** authors the flavored line — a new `MusicMarquee` (`music_phrases.py`) selects a randomized phrase from a curated per-action pool and interpolates the real style/name — and the `suppress-output.sh` hook stays a dumb `.message` echo (dead pools deleted). The panel uses the style/name, never the session mood (per vox-5aom). Design: DES-044. Closes vox-1jke.
- **Music and vibe control actions produce no agent narration — the audio panel is the whole response (vox-lf6b)**: `/music` (on/off/next/play) and `/vibe` are meant to be confirmed by the ♪ audio panel alone, but nothing enforced the "no text" contract — only a soft line in `commands/music.md` that the agent had to read and remember, and which failed in practice (the agent narrated "Trance pool is generating…" after `/music on`). The `suppress-output.sh` PostToolUse hook — which fires on every `mic` tool call — now enforces it: on a **success** of the fire-and-forget tools whose every slash-command flow wants silence (`music`, `music_play`, `music_next`, `vibe`) it injects a terminal stop-narration directive into the model's `additionalContext` channel instead of the raw result JSON that was inviting narration, so the silence is automatic regardless of whether the command file was read. Tools that back a flow which legitimately needs an agent reply keep their payload — `unmute` (`/vox model|provider` confirmations), `speak` (`/mute` acknowledgement), `notify` (`/vox c` voice listing), `record` (saved file paths), and the query tools `status`/`who`/`music_list` — so those flows retain both their data and permission to respond. The same change corrects the ♪ panel formatters, which had keyed off fields the tools never return (`music`/`music_play` read `.status`/`.style`/`.name`, `music_list` read `.tracks`) — so the panel had silently fallen back to a generic "♪ music updated" and a `?` album count. The formatters now read each tool's real schema: the panel line is the first line of the tool's authored `.message` (`music`, `music_play`, `music_next`), and the saved-album count comes from `.programs`. A bare-string guard ensures a FastMCP uncaught-exception error (surfaced as non-JSON text, not the `{"error":...}` contract) is still shown to the agent and never overwritten by the silence directive, so a tool failure is never reported as a silent success. Closes vox-lf6b.

### Fixed

- **Generated music pools no longer persist the session mood as a run-on tag or come back nameless (vox-5aom, vox-g58t)**: a pool's `vibe` tag stored the raw auto-vibe mood verbatim — a whole session narrative (`"a long brutal grind that shipped: 6 review rounds…"`, 40+ words with colons and em-dashes) — where a short, ID3-safe label belongs, and an unnamed pool's auto-name came back `null` instead of the documented `{vibe}-{style}-YYYYMMDD-HHMM` handle. The cause was shared: the unbounded vibe fed the auto-namer, which bailed rather than emit a 40-word slug. A new `VibeLabel` value type (`voxd/programs/vibe_label.py`) bounds any mood to a short, sanitized label — non-alphanumeric and control characters collapse to spaces, whitespace collapses, the result is capped at 48 characters on a word boundary, and it is empty when nothing usable remains (empty is a valid vibe; prose is not). It is applied symmetrically on the store (`AlbumTags`) and query (`TagQuery`) paths, so a resume on the raw mood still matches the stored bounded form. `AlbumTags.with_auto_name(created, taken)` now mints a guaranteed slug-safe `{vibe}-{style}-YYYYMMDD-HHMM` base name (a numeric suffix is appended when that base collides) from an injected clock (deterministic under a fixed clock), floors the style segment to `album` so the name always leads with an alpha token, and disambiguates the base name against the catalog's taken names via `mint_unique_name` — two same-`(style, vibe)` pools minted in the same clock-minute get distinct names, preserving the unique-`name` invariant `Catalog.by_name` relies on. Closes vox-5aom, vox-g58t.
- **Test suite no longer emits a `starlette.testclient` deprecation warning**: added `httpx2` to the dev dependency group so `starlette.testclient.TestClient` (used in `tests/test_voxd_health.py` and `tests/test_voxd_synthesis.py`) uses its preferred HTTP backend — `make test` now runs warning-free instead of surfacing `StarletteDeprecationWarning: Using 'httpx' with 'starlette.testclient' is deprecated; install 'httpx2' instead`.

## [4.12.0] - 2026-07-14

### Added

- **`vox voices` and stdin input on the CLI (vox-2vto)**: `vox voices [--provider X] [--json]` lists the voices the active (or given) provider offers plus the current session voice — previously you could *set* a voice (`vox voice NAME`) but had no way to *discover* one from the CLI (the capability existed only via the MCP `who` tool and `VoxClientSync.voices()`). And `vox say`/`vox record` now read the text from stdin — `echo "Build finished" | vox say`, or `vox say -` — so the CLI composes in shell pipelines.
- **Public Python API — `from punt_vox import VoxClient, VoxClientSync, SynthesisSpec, SynthesizeResult` (vox-iyqq)**: vox's WebSocket client is now a first-class, importable public API, not an internal detail you had to reach into `punt_vox.client` for. `punt_vox/__init__.py` exports the async `VoxClient`, the sync `VoxClientSync`, the `SynthesisSpec` request type, and the `SynthesizeResult` return type (with `__all__`; the package already ships `py.typed`), so a third-party program can drive the running `voxd` daemon directly — `VoxClientSync().synthesize("Build finished", SynthesisSpec(voice="sarah"))` to speak, or `.record(text, spec)` for MP3 bytes. Alongside the MCP server and the CLI, this makes all three of vox's surfaces usable outside a Claude Code plugin. `tests/test_public_api.py` locks the exported names as a permanent contract.
- **Python API — nameable failures, typed returns, a documented lifecycle (vox-1hfd)**: building on the client export above, the Python surface is now usable as a real public API, not just an import. **Failures are nameable**: `VoxError` is a new common base for `VoxdConnectionError` and `VoxdProtocolError`, and all three are exported — a caller writes one `except VoxError` to catch any client failure from the public namespace instead of reaching into the private `punt_vox.client_errors`, and every failure now raises a `VoxError` (a malformed daemon payload, previously a bare `ValueError` that escaped the contract, is wrapped as `VoxdProtocolError`). **Returns are typed**: `health()` returns a frozen `HealthStatus` and the `program_*` methods return `ProgramStatus`/`CommandOutcome`/`ProgramSummary` instead of bare `dict[str, Any]`, so a caller can discover the response shape from the type. The wire-observable value types live in neutral top-level modules (`types_health`, `types_programs`) shared by both the client and the daemon, so the thin client no longer reaches into the daemon's state-machine internals — `import punt_vox` pulls no Starlette/pydub/provider SDK (a test locks this invariant). **`PromptSet`** (the `program_on`/`program_select` prompt argument) is exported so authored prompts no longer need a private import. **`VoxClient` gained `async with`** support (connect on enter, close on exit). Client docstrings are rewritten for the API consumer, and `CommandOutcome`'s contract is documented honestly: in the current protocol commands are acknowledged at enqueue and `applied` is always True — surfacing a lost-race rejection to the caller is tracked as follow-up work. Closes vox-1hfd.
- **Vox self-registers an agent-facing usage guide via a CLAUDE.md `@`-import (vox-ys4z)**: `vox install` now writes `~/.punt-labs/vox/CLAUDE.md` — a focused usage manual for the `mic` MCP tools and the `/music`, `/vibe`, `/vox`, `/unmute`, `/mute`, `/recap` slash commands — and self-registers the line `@~/.punt-labs/vox/CLAUDE.md` in `~/.claude/CLAUDE.md` inside a shared `<!-- punt:mandatory-reading -->` section headed `## Tool Guidance (auto-loaded)`. Claude Code resolves the top-level `@`-import into every session's context regardless of the launch directory (verified empirically from four working directories, `~` resolved), so agents see how to drive vox in any project without a per-project edit. The installer owns and rewrites the guide every run, so it never drifts from the running version. The reconcile is deterministic (import lines sorted), corruption-safe (a lone or duplicated marker is repaired to one canonical section rather than appended), and writes `~/.claude/CLAUDE.md` only when the rendered text changes — no mtime churn on the shared global file. `vox uninstall` deletes the guide and prunes its import line — when that was the last import the whole section is removed — leaving all content outside the managed section unchanged (a file that had no section before install is restored byte-for-byte). The `@`-line is emitted at top level, never inside a code fence (fenced imports are not resolved). Split across two modules: `claude_md.py` (`GlobalClaudeImports` — the reconciler) and `guidance.py` (`VoxGuidance` — the installer). Teardown is self-healing: a failing guide unlink still prunes the import, so the `@`-line is never orphaned pointing at a deleted guide. The atomic write leaks no file descriptor on any error path (fdopen/write/replace) and orphans no temp file, and the reconcile round-trip preserves the file's final-newline state byte-for-byte. Closes vox-ys4z.

### Changed

- **Auto-vibe is now agent-driven, not derived from command exit codes (vox-ek1m)**: `/vibe auto` sets the session mood from the *conversation*, judged by the agent, instead of from a deterministic per-command signal. A non-blocking `UserPromptSubmit` hook injects a soft reminder every Nth prompt (N=5) — only in `auto` mode — nudging the agent to glance at how the session is going and set the vibe via the `vibe` tool if the mood has shifted (`[happy]` when flowing, `[focused]`/`[frustrated]`/`[weary]` when stuck, `[relieved]` after a fix). The interim attempt to read each Bash command's **exit code** from the `PostToolUse` hook is abandoned and its machinery deleted: Claude Code does not expose the exit code to `PostToolUse` hooks — the `tool_response` carries only `stdout`/`stderr`/`interrupted`/`isImage`/`noOutputExpected`, and the tool result is finalized *after* the hook runs — so the accumulator recorded nothing. The agent, which sees the whole session, holds the success/failure context a per-command hook never could. Deleted (forward integration, no shims): the exit-code accumulator (`vibe_window`, `vibe_mood`), the `PostToolUse` Bash hook and `BashPayload`, the `vibe_signals` config field, and the interim Z model + design doc. The earlier output-pattern classifier, the unused transcript watcher, and the dead mood-pitch chime machinery stay deleted; notification chimes are two flat tones (task done, permission prompt). Closes vox-ek1m.
- **CLI: `vox unmute` is renamed to `vox say`, and `--json`/`--verbose`/`--quiet` now work after the subcommand (vox-2vto)**: the synthesize-and-play command was named `unmute` — an unintuitive mute-word for the product's core verb, and `vox say` (what a user would actually type) did not exist while `vox speak` was a notification toggle. It is now **`vox say`**, with no backward-compat alias (Punt Labs has no installed base to migrate — forward rename per PL-PP-1). Separately, the global output flags were only accepted *before* the subcommand (`vox --json status`), so the far more natural `vox status --json` failed with a usage error — they now work in the post-subcommand position on `say`/`record`/`status`/`version`/`voices` (the pre-subcommand form still works). The MCP `unmute` tool and `/unmute` slash command keep their names for now; renaming them in lockstep so all three surfaces agree is tracked in vox-yn8u.
- **`check-coupling` gains the `--relax` audited waiver, reaching full parity with `check-oo`**: exposing a public API legitimately raises a module's coupling, but `check-coupling` was regression-only with no escape hatch — it would block a justified, under-ceiling increase with no sanctioned path forward (the "coupling stale-baseline deadlock"). It now has the same audited `--relax FILE --justify TEXT` waiver `check-oo` has: scoped to the current change (a relaxation recorded at or before the merge-base cannot bless a fresh regression), per-metric (relaxing `efferent_coupling` does not waive `public_names`), recorded in `.oo-coupling-audit.jsonl`, and refused without a justification, on an untracked file, or on a file that did not loosen. All three ratchets now share the identical audited-waiver contract. The change surfaced (and the first use waives) the irreducible coupling of the new public-API re-export in `punt_vox/__init__.py`, both metrics remaining well under the PL-CU-1 ceilings.
- **The OO-quality ratchet now measures against the merge-base baseline and is decomposed into a package (vox-wbx1)**: the enforcement tooling (`tools/oo_score.py`, now a thin entry over the new `tools/oo_ratchet/` package) no longer compares current code against the baseline *in the same tree* — it compares **code-at-HEAD against the baseline at the PR's merge-base**, so a change can improve code and lock in its baseline in one commit and a squash-merge no longer erases the improvement. `make update-oo` is now scoped to the changed files (symmetric with `--check`) and provably never loosens; `--reconcile` is the explicit whole-tree sweep; `--relax FILE --justify` is the audited path for an accepted regression (the waiver is scoped to the current change, so a stale relaxation can't license a future one). The check also enforces baseline completeness and lock-in, carries a renamed file's history so a regression can't launder through a rename, and **fails closed** on any git error. This is the tooling half (PR 1) of the ratchet redesign specified in `docs/oo-ratchet-improvements.md`; CI enforcement + branch protection follow in PR 2.
- **The coupling and suppression ratchets reach merge-base parity with `check-oo` and are enforced in CI (vox-26i1)**: `check-coupling` (`tools/oo_coupling.py`, now a thin entry over the new `tools/coupling/` package) and `check-suppressions` (`tools/suppression_ratchet.py`, now over `tools/suppression/`) previously scoped their touched set to the *last commit* (`HEAD~1..HEAD`) and read the baseline from the *worktree* — so a coupling/suppression regression introduced in an earlier commit of a multi-commit PR slipped through CI, and any regression could be laundered by hand-editing the in-tree baseline in the same PR. Both now scope to the whole PR (`--base-ref <merge-base>..worktree`) and read the baseline from the **base commit** (`git show <base>:.oo-coupling-baseline.json` / `.suppression-baseline.json`), closing both the per-commit hole and the hand-edit-launder path; both **fail closed** on a git error, a corrupt or empty baseline, or an unresolvable base under `--require-base`. `check-suppressions` — previously in `make check` but never run in CI — is now wired into the CI `lint` job alongside `check-coupling`, each threading `COUPLING_BASE`/`SUPPRESSION_BASE` (merge-base + `--require-base` on PRs, `HEAD~1` on push:main). The two 900+/350-line tool monoliths are decomposed into focused packages that pass their own OO self-check, and all three ratchets (`oo_ratchet`, `coupling`, `suppression`) now share one identical fail-closed, base-commit-authoritative contract. Closes vox-26i1.

### Fixed

- **Auto-vibe no longer resolves to "frustrated" on successful sessions (vox-p0u6)**: the signal classifier that drives `/vibe auto` was matching bare case-insensitive substrings — `FAILED`, `AssertionError`, `ERRORS?` — against only the first 500 characters of a Bash command's output, and ignoring the exit code. So any successful command whose output merely contained the word "error" or "failed" was logged as a test failure: a green `make check` that named the file `client_errors.py`, a `git commit` of an error-handling change, a `gh pr` with "error" in the title. Successful work accumulated a pile of `tests-fail` signals and the mood resolved to `[frustrated]` every session — a headline feature silently lying about how the work was going. The classifier is rebuilt (`command_signal.py`, `CommandSignal`) so the **exit code is authoritative** (a command that exits 0 can never produce a failure signal, and a structured `N failed` / `Found N error` / `CONFLICT` in the output still wins over a masked-exit pipeline like `pytest | tee`), markers are **anchored to structured summary tokens** rather than incidental words, and the **tail** of the output is scanned so pytest's end-of-run `N passed` summary is actually seen. Unrecognized commands emit no signal rather than a guessed one. Notably, the bug had been *protected* by tests that asserted the wrong behavior (`"AssertionError" → tests-fail`); those were inverted to the correct contract and the six audited false positives are pinned as regression tests, alongside an end-to-end test that a productive session resolves to a non-frustrated vibe. Closes vox-p0u6.
- **check-oo and check-suppressions reach full fail-closed / never-loosen parity with check-coupling (surfaced by the ratchet Z model)**: a fuzz-checked Z specification of the three ratchet tools (`tools/docs/ratchet.tex`) documented current behavior and, in doing so, surfaced three places where the OO and suppression ratchets still lacked hardening `check-coupling` already had. All three are now closed: (1) `oo_ratchet`'s base-commit and in-tree baseline readers reject a non-dict, non-numeric, boolean (an `int` subclass comparing as 0/1), or non-UTF8 baseline as a controlled non-zero — previously an ill-typed-but-parseable baseline slipped past `json.loads` and either crashed with an uncaught `TypeError` or skipped every metric via a `metric not in "<string>"` substring test (a fail-open); (2) `check-oo` fails closed on an empty `{}` base baseline under `--require-base`, where a pure-add change could previously pass as an ordinary success; (3) `check-suppressions --update` refuses to write a higher total (never-loosen) instead of writing the current count unconditionally, so the baseline can no longer be silently loosened. All three tools now genuinely share one fail-closed, base-commit-authoritative, never-loosen contract; the Z spec's Findings section records the closure. The type-hardened reader (1) is a prerequisite for the empty-baseline intercept (2) — an untyped reader could return `{}` on garbage and reopen the fail-open.
- **Manifest saves are race-safe, and the secrets writer is consolidated onto one atomic path (vox-djua)**: `voxd/programs/filesystem_store.py` saved a program manifest through a *fixed* temp name (`.manifest.json.tmp`), so two concurrent saves could collide on that path and corrupt the write; it now routes through the shared `AtomicFile`, whose `mkstemp` gives every writer a unique temp name. The API-keys writer (`service/keys_env.py`) also moves onto `AtomicFile` — `replace()` gained an explicit `mode` parameter so `keys.env` is still forced to `0600` even over an existing wider file, and the consolidation deletes the module's duplicate `mkstemp`/`fchmod`/`fsync`/`replace` block. The shared writer's cleanup now covers `BaseException` rather than only `OSError`, closing a class where an interrupt mid-write could orphan a temp file holding plaintext secret bytes. The two binary/streaming writers (`cache.py`, `providers/elevenlabs_music.py`) are deliberately left separate — a text-mode atomic writer would corrupt binary audio. Closes vox-djua.

## [4.11.0] - 2026-07-09

### Security

- **`vox install-desktop` no longer writes the provider API key in plaintext into `claude_desktop_config.json` (PL-PP-4)**: the command previously resolved `ELEVENLABS_API_KEY`/`OPENAI_API_KEY` and embedded it as `"env": {"ELEVENLABS_API_KEY": "sk_..."}` in a file that is world-readable in practice, cloud-synced, and captured in backups — spraying a long-lived secret into an unprotected config. The MCP server (`vox mcp`) is a thin WebSocket client of `voxd` and never needs the key; the daemon reads it from `keys.env` (mode 0600, in the 0700 state dir) at startup. The registration now carries only non-secret routing config (`TTS_PROVIDER`, `VOX_OUTPUT_DIR`), and the new `DesktopInstaller` (`desktop_install.py`) verifies the daemon can reach the credential from `keys.env` — the daemon's only key source, since a detached service never inherits the installing shell's environment — warning, without ever echoing the value, when it cannot (naming the variable and pointing at `vox daemon install`). No migration of key-bearing configs: the secret is simply never written going forward, and an overwritten `vox` entry drops it.

### Added

- **Per-vibe music pools — an album library keyed by style and vibe (vox-q7vh)**: music pools are now first-class **albums** you accumulate, not a single mutable pool. Every album has a stable id; `style`, `vibe`, and `--name` are *queryable tags*, so you can keep arbitrarily many albums for the same `(style, vibe)` — twelve different "trance / calm" variants side by side. `/music on` with no argument resumes the newest album matching your current vibe (or mints one); `--name` saves or replays a specific album (names are unique, auto-suffixed). Replaying by tags — `/music play <style> <vibe>` — assembles every matching album's tracks into an uncapped "radio" that rotates at zero credits and **generates nothing**. Re-authoring a pool's prompts mints a *fresh* album instead of mixing old and new tracks — a prompt fingerprint is part of album identity (closes vox-1uo5). Internally an in-memory `Catalog` over the on-disk manifests replaces the per-command directory scan, and playback is split behind a `PlaybackSource` protocol into the existing generate-and-fill `Program` and a new consume-only `SelectionPlayback` — the generate state machine is unchanged. Legacy single-pool directories are ignored by tag queries, never migrated. Closes vox-q7vh.
- **Audio Programs — persisted, replayable, ownership-free music pools (vox-oayr)**: the background-music subsystem is rebuilt on a first-class **Program** model. `/music on [style X]` generates a pool of up to 12 distinct instrumental tracks, plays the first at once, fills the rest in the background, and rotates the full pool at zero credits — and the pool is now **saved to disk and replayable**: `/music play <name>` / `vox music play <name>` (plus `list`, `next`, `loop`, and `playlist:2` part-addressing) drive a saved pool from the CLI or MCP with no generation. Pools live at `~/Music/vox/<name>/` (named by `--name`, else the style) with **ID3 tags** (artist/album/title/genre/track) on every track, so they drop straight into macOS Music.app and Ubuntu players. Control is **ownership-free** — any client (MCP session or CLI, from any process) drives any command against the single daemon-wide Program; the old session-ownership model is gone. Internally the 29-method `MusicScheduler` god-facade and the `voxd/music/` package dissolve into a single-writer `ControlChannel` + typed `ControlSignal`s, a `ProgramState` value object whose 16 invariants hold by construction (an executable Z model, `docs/audio-programs.tex`), a single-flight `Filler` bounded on permanent generation failure, and a `ProgramLoop` that auto-advances on track end. Player-spawn failures surface through the `status` API (`playback_error`), not only the daemon log. Closes vox-oayr.

### Changed

- **`/music` prompt authoring now forbids named artists/composers/titles**: ElevenLabs Music rejects prompts that reference a specific artist, composer, band, or copyrighted work under its Terms of Service (`bad_prompt`, no track generated). The `/music` command guidance now bans them explicitly and shows how to evoke the same sound by describing form/instruments/mode/era instead ("romantic-era nocturne in E-flat" not "Chopin nocturne"). Prevents the silent "music won't start" failure hit when a classical-piano pool named composers. The systemic fix — surfacing generation failures through the `status` API instead of only the daemon log — is specced in `docs/vox-ig52-music-resilience.md` (vox-ig52).

### Removed

- **Retired the one-time migration paths and their legacy shims**: the audio system has fully moved to saved Programs under `~/Music/vox` and a system-level `voxd.service`, so the transitional code that bridged the old layouts is gone. Dropped: the `vox music migrate` command and its `LegacyMigration` (the `tracks/ → programs/` importer, plus the daemon's start-up hint and `dirs.music_output_dir`); the `vox migrate-audio` command and its `AudioMigration` (the `~/vox-output → ~/Music/vox` mover); the `doctor` legacy checks that flagged `~/vox-output` and a stale user-level `vox.service` (and their now-dead parse/validate helpers); the systemd backend's stale user-unit auto-removal (`cleanup_stale_user_unit`/`legacy_user_unit_path`); the `logging_config.VOX_DATA_DIR` re-export (callers now import `paths.user_state_dir`); and the `config` module-level `read_config`/`read_field`/`write_field`/`write_fields` wrappers (callers now use `ConfigStore` directly). No supported workflow depends on these; the removals shrink `doctor.py` (−134 lines), `service/systemd.py` (−57), and `config.py`'s procedural surface (method_ratio 0.35 → 0.46).

### Fixed

- **Server-tool tests are hermetic — they never read or mutate the real `voxd` (vox-73m5 class)**: `tests/test_server.py::TestStatusTool::test_defaults_when_no_state_set` (and three sibling `status`-reading tests) called `status()` without redirecting the daemon-facing seam, so the tool connected to the *live* daemon and read its real `music_mode`. `make check` passed only because CI runs with no reachable `voxd` (the label defaults to `off` when unreachable); with a daemon actually playing music the test read `on` and failed — release-blocking and non-deterministic. A new autouse `_hermetic_daemon` fixture installs a clean *idle* `FakeProgramGateway` on `_program_tools` and an *unreachable* client on `_voxd_client` for every server-tool test, so no test can reach the real daemon by default; tests needing a specific Program state override the seam locally as before. A `TestSuiteDoesNotTouchRealDaemon` guard (mirroring `TestSuiteDoesNotTouchRealConfig`) fails loudly if the redirect ever regresses.
- **`vox daemon restart` no longer fails its first invocation on macOS (vox-kne8)**: a restart booted the running daemon out of launchd and then re-bootstrapped it, but `launchctl bootout` is asynchronous — it returns before launchd finishes unregistering the job. The re-`bootstrap` raced that teardown and failed with `Bootstrap failed: 5: Input/output error`, leaving voxd DOWN; only a second `vox daemon restart` (after the stale registration cleared) succeeded. The launchctl domain control is extracted into a new `LaunchctlAgent` (`service/launchctl.py`) that makes bring-up idempotent: `bootout` now **waits** (bounded, polling `launchctl print`) for the job to actually leave the `gui/<uid>` domain, and `bootstrap` waits for a clear domain before running and **retries once** on a residual exit-5 after re-confirming the job unregistered. Both `vox daemon install` and `vox daemon restart` share this one race-free path. If the job never clears or bootstrap keeps failing, the restart now **exits non-zero with a clear message** (never a false "restarted") — the client-observable contract. Extraction also shrinks `service/launchd.py` (160 → 134 lines) and `daemon_restarter.py` (174 → 165). Closes vox-kne8.
- **`vox install` degrades gracefully when the daemon registers but never becomes healthy**: the best-effort marketplace `install` command handled launchd *bring-up* failures but not the post-registration case — a daemon the service manager registered yet that never answered its health check within the deadline (bad env, port contention, a broken `voxd`). `ServiceInstaller` raised a bare `RuntimeError` that the command's `except` tuple did not catch, so `vox install` aborted with an uncaught traceback instead of the intended "Skipped — vox works without it" (exit 0). The post-install health poll is extracted into a `HealthVerifier` (`service/health_verify.py`) that raises a typed, sealed `ServiceHealthError`, which `install` now catches. `vox daemon install` still fails **loudly** (exit 1) on the same condition — only the best-effort marketplace install degrades. The extraction also relieves `installer.py` (252 → 207 lines).
- **The test suite no longer overwrites the developer's real vox config**: `DEFAULT_CONFIG_DIR` is a *relative* path (`.punt-labs/vox`) and `find_config_dir()` walks up from the cwd, so tests that drove a config-writing path without redirecting the dir — the `vibe` MCP tool, the `/vibe` CLI command — clobbered the live `.punt-labs/vox/vox.local.md` on every `make test`, silently resetting the session vibe (the "always reverts to sad" symptom, since fixtures wrote `vibe: "sad"` / empty into it). An autouse `hermetic_config` fixture now redirects every *ambient* config resolution — `ConfigStore(None)`, `server._find_config_dir()`, and the `__main__` CLI commands — to a per-test tmp dir, so no test can read or write the real config through the default path. A `test_suite_does_not_touch_real_config` regression guard asserts the redirect stays active and that the real config bytes are untouched after driving the default read/write paths.
- **Audio Programs hardened through pre-merge review (vox-oayr)**: seven correctness bugs in the new Program subsystem were caught by security/Bugbot review and fixed before merge. A **path traversal** via `.`/`..` in program names — `ProgramName` now rejects dot components and path separators, with a resolved-path guard in `FilesystemProgramStore`. `playlist:N` addressing and the "part N of M" status resolving by **list position instead of the intrinsic manifest index**, so a gap from a failed part played or reported the wrong track. A **retry-machine gap**: a transient generation error stranded the fill in `retrying` forever (the reconciler cancelled the retry engine), and an at-cap non-empty pool had no valid transition (`retry_capped` added; the reconciler keeps the fill alive while retrying). A **stale-fill orphan race**: a generation completing behind a program switch polluted the switched-in pool — fill outcomes are now tagged with their origin Program and discarded at apply if it changed. And the MCP `status` payload no longer carries a mutable `music_mode` shadow that could contradict the authoritative `program.mode`; it is derived per call.

## [4.10.0] - 2026-07-05

### Added

- **Background music is now a self-driving playlist**: `/music on` plays the first track the moment it is ready, then generates the rest of the pool (up to 12) in the **background with no commands**, and **auto-advances** to a different track as each one ends. Once the pool has 12 it stops generating and **rotates** (shuffle, never back-to-back) forever at zero credits. A vibe/style change finishes the current song, then switches to that vibe's pool. This replaces bas7's manual-skip rotation, which only advanced on `/music next` and otherwise looped a single track. Internally the loop was rebuilt (`MusicLoop` auto-advance + a scheduler-owned cancellable `PoolFiller` + a `Playlist` selection unit), and all disk access now sits behind an injected `TrackStore` protocol (filesystem impl in production, in-memory fake in tests). Behavior is proven by loop-level tests that drive the real playback loop. Closes vox-1rxb (rebuild of #291/bas7).
- **Background music now rotates a playlist instead of regenerating every time**: once a `(vibe, style)` has 12 saved tracks, `/music next` and vibe changes shuffle through the existing pool (never repeating the just-played track) with **zero** ElevenLabs credits, instead of generating a fresh track each time. Below 12 it still generates (lazy fill). And generated tracks are now genuinely distinct — each of the 12 gets a different musical variation descriptor (analog pads, arpeggios, sub-bass, Rhodes, lo-fi tape, four-on-the-floor, woodwinds, …), so the pool spans the sonic space rather than 12 near-clones. Fixes the "too repetitive" complaint. Closes vox-bas7.
- **Cache hit/miss is now observable**: the `unmute` MCP result (and the internal `playing` response) carries a `cached` boolean, and `voxd` logs a distinct `cache HIT` / `cache MISS` line at INFO with the cache file path. A second identical request (same text+voice+provider) is served from cache with `cached: true`, so callers — and the manual test flight (Step 2) — can confirm a cache hit directly instead of grepping the daemon log for a missing `Synthesize:` line. Caching behavior is unchanged; this is observability only. Closes vox-90vw.

### Changed

- **Ethos is now project-local, not a git submodule**: `.punt-labs/ethos/` was a `punt-labs/team` submodule; it is now a vendored project-local directory trimmed to the 15 identities vox delegates to, plus the engineering team and the durable mission records (`missions/` + `missions.jsonl`; verbatim per-session activity logs are gitignored). Removes `.gitmodules`. Vox owns its identity data rather than depending on the shared team submodule, so the repo is self-standing. (Ethos still *resolves* identities from the global `~/.punt-labs/ethos/` registry; repo-primary resolution is a pending ethos-side change coordinated with the ethos agent.)
- **Health-check target extracted and hardened**: the post-install health poll's `HealthTarget` (host/port/token resolution) moved out of `service/installer.py` into a focused `service/health.py` module (relieving `installer.py`, which sat at the OO `module_size` limit), and now validates its platform domain at construction — an unexpected value (e.g. a miscapitalized `"Linux"`) can no longer silently skip the systemd bind-gate and false-fail against a healthy daemon; it raises `ValueError`. Internal refactor plus latent-bug hardening; no behavior change on supported platforms. Closes vox-84ft.
- **Service platform domain is single-sourced and drift-proof (internal)**: the `macos`/`linux` platform is now one `PlatformName` type alias (`service/types.py`) threaded end-to-end, with `assert_never` exhaustiveness at every platform branch — adding a future third platform becomes a compile error instead of a silent mis-route (e.g. an un-narrowed value starting the daemon under the wrong init system). Also rehomed the `_voxd_exec_args` helper onto `ServiceInstaller`, restoring `installer.py`'s OO ratios. Behavior-preserving. Closes vox-376k, vox-n0b6.

### Fixed

- **Session vibe no longer reverts to a stale mood**: `vibe_mode` lived in the git-tracked `vox.md` (committed as `manual`), so any `git checkout`/`stash`/`reset`/branch-switch — constant during agent sessions — reverted it, silently resurrecting `manual` while the gitignored mood (`sad`) was never cleared; separately, the MCP `vibe` tool cleared only tags, not the mood, on `/vibe auto`/`off` (diverging from the CLI). A vibe change is now authoritative: the whole vibe cluster (mode, mood, tags, signals) moved to gitignored ephemeral config so git can't resurrect it, `ConfigStore.read()` loads only each file's own keys (a committed `vibe_mode` is inert), and a new `VibeChange` value object owns the transition rules so `/vibe auto`/`off` fully clear the mood — matching the CLI. Hooks only ever write `vibe_signals`/`vibe_tags`, never `vibe`/`vibe_mode`. Closes vox-73m5.
- **`/music on` gives a clear message when no ElevenLabs key is set**: background music generation is hard-wired to ElevenLabs, so with no usable `ELEVENLABS_API_KEY` the pool fill used to fail silently — the daemon retried, backed off, and disabled music, leaving only a stack trace in `voxd.log` while the user saw music quietly turn off. Turning music on now preflights the key and returns `Background music requires an ElevenLabs API key (set ELEVENLABS_API_KEY)` to the user immediately, instead of the silent attempt-then-disable. Replaying an already-saved track still works with no key, and a present key that later hits a rate/quota limit still goes through the existing retry/backoff. Closes vox-1rxb (robustness follow-up).
- **`vox daemon uninstall` no longer reports success when a daemon survives**: the uninstall path discarded `kill_stale_daemon()`'s result, so a failed kill (e.g. a `PermissionError`, or a daemon owned by another user) left `voxd` running while the command still reported success. Uninstall now re-scans the port and exits non-zero if a `voxd` daemon survives — distinguishing a genuine survivor from an already-stopped daemon (an empty port stays a clean success, so a normal uninstall doesn't false-fail). Closes vox-qogn.
- **Chime spawn failures now log the underlying error**: `_chime_via_voxd`'s `OSError` handler logged a bare "Could not spawn chime subprocess" with no context; it now includes the errno/strerror (`"…: %s", e`) so the failure is diagnosable. Closes vox-wqft.
- **Port-probe tool failures are no longer silent**: `find_pid_on_port` swallowed `lsof`/`fuser` spawn/timeout errors the same as an empty port, so a failed probe silently reported "no process" — masking a surviving daemon in the uninstall survivor-check and `ensure_port_free`. It now logs a WARNING (tool name + errno) on a genuine tool failure while keeping the common empty-port path quiet, and its PID parse guard uses `isdecimal` so it's total (a non-decimal token can't slip through to `int()`). Closes vox-sgmc.
- **Hooks no longer crash on config I/O errors**: `handle_post_bash` and `handle_session_end` now guard their `read_config`/`write_field` calls — a corrupt or unwritable `vox.local.md` logs a warning and the hook returns cleanly instead of raising a non-zero exit that could block the Claude Code tool it gates. Closes vox-nb7i.
- **Unexpected hook stdin read failures are now logged**: `_read_hook_input` logs any genuine `OSError` (with its errno) at WARNING instead of silently returning `{}`; the expected empty/closed-pipe case (no errno) stays quiet. Closes vox-gsh4.

## [4.9.0] - 2026-07-03

### Added

- **`/music next` command**: skip to a new generated track while the current one keeps playing (gapless). New `music_next` WebSocket message, MCP tool, and CLI subcommand. Closes vox-n3me.

### Changed

- **Dev tooling moved to PEP 735 `[dependency-groups]`**: `mypy`, `pyright`, `ruff`, `pytest`, `pytest-asyncio`, and `pytest-cov` now live in `[dependency-groups].dev` instead of `[project.optional-dependencies].dev`. A plain `uv sync` installs them automatically — `--extra dev` is no longer needed (and no longer accepted). `lux` remains an end-user extra. CI's `uv sync --frozen --all-extras` continues to install everything, since uv auto-includes the `dev` group unless `--no-dev` is passed.

### Fixed

- **macOS daemon 7x slower than manual launch**: `voxd` was installed as a LaunchDaemon (`/Library/LaunchDaemons/`), which macOS throttles with background QoS. Moved to a user LaunchAgent (`~/Library/LaunchAgents/com.punt-labs.voxd.plist`), eliminating CPU/IO throttling and every sudo requirement — macOS install *and* uninstall are now fully sudo-free. No automatic LaunchDaemon→LaunchAgent migration ships (only a handful of pre-release installs exist); the old system plist on those machines is removed once, by hand: `sudo launchctl bootout system /Library/LaunchDaemons/com.punt-labs.voxd.plist; sudo rm -f /Library/LaunchDaemons/com.punt-labs.voxd.plist`. Closes vox-wt79, vox-zt3r.
- **MCP server state went stale after CLI config writes**: the MCP server seeded `SessionState` from config at startup but never re-read. CLI commands like `vox vibe auto` wrote to `vox.local.md` but the MCP server retained the old values, causing `/music on` to report stale mood. All MCP tools now call `_refresh_state_from_config()` to re-read config before acting. Closes vox-duw.
- **Music restart glitch when `/music on` called while playing**: `_handle_music_on` killed the current playback subprocess before signaling the music loop, causing a stop/pause/restart gap. Now skips the kill when the same owner re-sends `music_on` — the existing gapless handoff path generates the new track while the old one keeps playing. Closes vox-rqc.
- **Hooks announced the wrong repo name**: spoken notifications derived the repo from the hook process's git directory (`git rev-parse --git-common-dir`), so a session in `punt-labs/vox` could announce "punt-labs" (the parent folder, itself a git repo). The repo name now comes from the session's working directory (`cwd`) that Claude Code puts on hook stdin. Shell scripts extract cwd and gate on the repo's own `.punt-labs/vox/vox.md`; repos without their own config stay silent. The Python layer resolves config via `find_config_dir(cwd)` and derives the spoken name from the cwd's git root (not the config directory). Also removed the dead `config.md` gate (config split into `vox.md` + `vox.local.md` in 7e151b1) and the dead daemon-relay branch (targeted a non-existent voxd `/hook` endpoint). Closes vox-q6v2.

## [4.8.1] - 2026-05-12

### Fixed

- **Long audio cut off at 30 seconds**: `_PLAYBACK_TIMEOUT_DEFAULT_S` in voxd was 30s, used as the fallback when ffprobe can't determine audio duration. Long `/recap` summaries producing >30s of audio were killed mid-sentence. Raised to 120s. Music playback is unaffected (separate playback path with no timeout).

## [4.8.0] - 2026-05-12

### Added

- **Remote voxd connectivity**: client-side env vars `VOXD_HOST`, `VOXD_PORT`, `VOXD_TOKEN` override localhost/file-based discovery, enabling cross-host audio playback without SSH tunnels. Server-side `VOXD_BIND` (via `--host` flag or env var) controls the bind address (default `127.0.0.1`, opt-in `0.0.0.0`). Token auth remains the security boundary. `vox doctor` reports active env var overrides. Access logs redact auth tokens. Warning logged when binding to non-localhost. See `docs/guide-remote-setup.md` for setup guide.
- **Repo name in spoken notifications**: hook quips now prefix the repo name (e.g. "vox. Needs your approval.") so users with multiple simultaneous sessions can identify which project needs attention. Derived from the config directory path. Degrades gracefully when config_dir is unavailable.

### Fixed

- **`make check` missing markdownlint**: added `docs` target running `npx markdownlint-cli2` to match the CI docs job. PRs that pass `make check` locally will no longer fail the docs CI check.

## [4.7.6] - 2026-05-12

### Security

- Bump authlib 1.6.9 → 1.6.11: CSRF fix in Starlette OAuth client, unvalidated `redirect_uri` on UnsupportedResponseTypeError (#236)
- Bump python-multipart 0.0.22 → 0.0.27: multipart header limits (DoS hardening), `chunk_size` validation (#233)
- Bump python-dotenv 1.2.1 → 1.2.2: symlink following fix in `set_key`/`unset_key` (#234)
- Bump pytest 9.0.2 → 9.0.3: insecure temporary directory CVE-2025-71176 (#235)

### Removed

- Dead `assets` symlink at repo root (pointed to `src/punt_vox/assets/`, unused since v3.0.0) (#241)

## [4.7.5] - 2026-05-11

### Changed

- **Config split into two files**: per-repo config moved from single `.vox/config.md` to two files under `.punt-labs/vox/`: `vox.md` (tracked in git, durable preferences: voice, provider, model, notify, speak, vibe_mode) and `vox.local.md` (gitignored, ephemeral session state: vibe, vibe_tags, vibe_signals). Removed legacy `.vox/` directory entirely. The `config_path` parameter is now `config_dir` throughout the API. Read/write helpers route fields by `DURABLE_KEYS`/`EPHEMERAL_KEYS` frozensets. `find_config()` renamed to `find_config_dir()` in new `dirs.py` module.

### Fixed

- **`/music` triggered permission prompt on first use**: `hooks/session-start.sh` auto-allows `Skill()` rules for plugin commands, but `Skill(music)` was missing from the hardcoded list. Added it, and introduced `scripts/check-skill-permissions.sh` (wired into `make lint`) to flag any drift between `commands/*.md` and the hook's allowlist. Closes vox-zz2.

## [4.7.4] - 2026-04-14

### Changed

- **ElevenLabs**: re-enabled `eleven_v3` in expressive models set — bracket-style tags like `[alert]` and `[serious]` are now preserved and interpreted as expressive cues instead of being stripped. The v4.7.1 removal was based on a misdiagnosis; the CLI was pre-normalizing brackets before the model saw them.

## [4.7.3] - 2026-04-14

### Fixed

- **CLI double-normalization defeated vibe tag stripping**: `vox unmute` and `vox record` called `normalize_for_speech` before sending text to voxd. This stripped brackets from vibe tags (e.g. `[alert]` → `alert`) before voxd's `_apply_vibe_for_synthesis` could match and remove them. Result: bare words "alert serious" survived into ElevenLabs. Fix: removed pre-normalization from both CLI commands — voxd already normalizes via `_apply_vibe_for_synthesis`. Closes vox-6kv.

## [4.7.2] - 2026-04-14

### Fixed

- **Trailing vibe tags spoken as literal words**: when vibe tags appeared at the end or middle of text (e.g. `"Wall from claude: hello [alert] [serious]"`), `normalize_for_speech` stripped the brackets but left the bare words "alert serious" in the TTS input. Root cause: `_apply_vibe_for_synthesis` only split *leading* tags before normalization — trailing and inline tags survived into `normalize_for_speech` which strips brackets but not content. Fix: strip all `[tag]` patterns at any position *before* normalization on non-expressive models. Expressive model path also fixed to normalize text around tags at any position, preserving them for future re-enablement. Closes vox-6ls.

## [4.7.1] - 2026-04-14

### Fixed

- **Vibe tags spoken literally by ElevenLabs**: `[serious]`, `[alert]`, and other bracket-style expressive tags were passed through to ElevenLabs `eleven_v3` as literal text instead of being stripped. The model does not interpret them as expressive cues — it speaks "[serious]" aloud. Emptied `_EXPRESSIVE_MODELS` so `strip_vibe_tags` runs unconditionally for all ElevenLabs models.

## [4.7.0] - 2026-04-12

## [4.6.0] - 2026-04-12

### Added

- **Directory migration from `.vox/` to `.punt-labs/vox/` (vox-4jk)**: per-repo config now lives at `.punt-labs/vox/config.md` (was `.vox/config.md`). Saved audio output defaults to `~/Music/vox/` (was `~/vox-output/`). Music tracks live at `~/Music/vox/tracks/` (was `~/vox-output/music/`). New `dirs.py` module centralizes all cross-platform path resolution. Auto-migration runs on `vox install` and `vox daemon install`; shell hooks check both paths during transition. `vox migrate-audio` command moves saved audio from `~/vox-output/` to `~/Music/vox/` with dry-run by default (`--execute` to move). `vox doctor` checks for legacy `.vox/` directory and `~/vox-output/` with remediation hints.

### Changed

- **Default output directory**: `default_output_dir()` now returns `~/Music/vox/` instead of `~/vox-output/`. `VOX_OUTPUT_DIR` env var override still works.

## [4.5.1] - 2026-04-11

## [4.5.0] - 2026-04-11

## [4.4.0] - 2026-04-11

### Added

- **Background music generation (`/music on|off`, `vox music on|off`)**: vibe-driven instrumental music that loops during coding sessions. When music mode is on, vox generates ~2-minute tracks via the ElevenLabs Music API using the current session vibe, style modifier, and time-of-day context, then loops them at reduced volume through voxd while speech and chimes play at full volume on top. When the vibe changes (via `/vibe` or auto-vibe), a new track generates to match. `/music on style techno` sets a persistent style preference; `/music off` stops playback. Session ownership ensures only the controlling session's vibe drives the music. State is daemon-wide and ephemeral (daemon restart = music off). Typical credit usage: 1-3 tracks per session (~2k credits each). Requires ElevenLabs paid plan. Includes CLI commands (`vox music on [--style ...]`, `vox music off`), MCP tool (`music`), slash command (`/music`), vibe-to-prompt mapping, `MusicProvider` protocol, `ElevenLabsMusicProvider`, `MusicLoop` async task in voxd, and dedicated playback subprocess separate from the speech/chime queue. Closes vox-0qi.

### Changed

- **`vox doctor --json` rows now include `status_kind` field (vox-kl7)**: each check row carries `status_kind` with values `"pass"`, `"warn"`, `"fail"`, or `"skip"` so machine consumers can distinguish warnings from hard failures. The existing `passed` boolean is unchanged.

### Fixed

- **Qualified "world-readable" and "/proc" references in comments (vox-t2f)**: replaced bare "world-readable" with "others-readable (mode & 0o004)" in `service.py` keys.env race comments, and added "(Linux-specific; macOS has no /proc)" to the `/proc` reference in `voxd.py`, for cross-location consistency with PR #175's broader phrasing.

## [4.3.2] - 2026-04-11

### Fixed

- **voxd `_ws_route` logged a full ERROR traceback on every chime (vox-ewh)**: after the vox-ehf fix in 4.3.0, chime/unmute clients return on the `"playing"` ack and close the WebSocket while voxd's receive loop is still awaiting the next `receive_text()`. The trailing `contextlib.suppress(WebSocketDisconnect, RuntimeError)` sends of the stale `"done"` message inside `_handle_synthesize` and `_handle_chime` land on the peer-closed socket, transition Starlette's `application_state` to `DISCONNECTED`, and swallow the resulting `WebSocketDisconnect(1006)`. The next `receive_text()` in the outer loop then observes `application_state != CONNECTED` and raises `RuntimeError('WebSocket is not connected. Need to call "accept" first.')` — not `WebSocketDisconnect` — so the narrow `except WebSocketDisconnect:` branch missed it and the loop fell through to `except Exception: logger.exception("WebSocket error")`, emitting a multi-line traceback on every `/recap`, every stop-hook chime, and every prompt chime. On the reporter's box this was filling the journal with hundreds of spurious error entries and burying real failures in the same unit slot. Fix preempts the RuntimeError at its source: `_ws_route` now checks `websocket.application_state` at the top of the receive loop and `break`s cleanly when it is no longer `WebSocketState.CONNECTED`, so `receive_text()` is never called against a disconnected socket. The outer `except WebSocketDisconnect:` clause stays exactly as narrow as it was pre-fix — the `except Exception` branch still catches any genuine unexpected `RuntimeError` from `receive_text`, `json.loads`, or a handler, preserving real error visibility. Two regression tests in `tests/test_voxd.py::TestWsRoutePeerClose` lock in the narrowing: one drives `_ws_route` with a fake WebSocket whose `application_state == DISCONNECTED` and asserts the loop breaks without calling `receive_text` and without logging a `"WebSocket error"` record; the complement drives a fake WebSocket whose `application_state == CONNECTED` but whose `receive_text` raises an unrelated `RuntimeError`, and asserts exactly one `"WebSocket error"` record is logged — documenting that the fix catches only the peer-closed-state case and nothing else. Audio playback, client acks, and dedup were all unaffected — this is purely log-spam cleanup. Closes vox-ewh.

## [4.3.1] - 2026-04-11

### Fixed

- **Stale user-level `vox.service` crash-looping on legacy `vox serve` entrypoint (vox-45r)**: an earlier install layout registered `~/.config/systemd/user/vox.service` with `ExecStart=.../vox serve --port 8421`. The `serve` subcommand was removed during the voxd/voxd.service split — later installs did not clean up the user-level file, and systemd's `Restart=on-failure` respawned the unit every 5 seconds against a CLI that exits with `No such command 'serve'`. Observed in the field at restart counter 107,069 over a 9-day boot window (~12 restarts/minute), filling the journal with hundreds of thousands of spurious lines and obscuring real failures in the same unit slot. The currently-running daemon is the system-level `voxd.service` at `/etc/systemd/system/voxd.service`; the user-level file is pure legacy. Fix is three parts: (1) `vox daemon install` (and `vox install`, which wraps it) now detects the stale user unit on Linux and removes it via `systemctl --user disable --now vox.service`, unlink, `systemctl --user daemon-reload` — idempotent, user-writable, no sudo, no-op on machines that never had the legacy unit. The cleanup runs before `_systemd_stop` / `_ensure_port_free` so a recovering install clears the crash-looping unit first. Scope is strictly `~/.config/systemd/user/vox.service`; the system-level `voxd.service` is never touched. (2) `vox doctor` gains a regression check that parses `ExecStart=` in the user unit (if present) and fails loudly when the referenced subcommand is not in the current CLI command set. Remediation hint points at `vox install` (which now cleans up automatically) and a manual `systemctl --user disable --now vox.service && rm ~/.config/systemd/user/vox.service && systemctl --user daemon-reload` recipe. Linux-only; macOS (no `systemctl --user`) is gated out. (3) Unit tests lock in the cleanup sequence (exact subprocess argv, `check=False` on both `systemctl` calls, file removal, return value), the platform gate, the scope guard against touching `voxd`/`sudo`/`/etc/systemd`, and the install-time ordering (`cleanup_stale_user_unit → systemd_stop → ensure_port_free`). Doctor-side tests cover stale-subcommand-fails, current-subcommand-passes, file-absent-passes, non-Linux-skipped, unparseable-ExecStart-fails. Closes vox-45r.

## [4.3.0] - 2026-04-09

### Added

- **`vox daemon restart` subcommand**: cycle the running `voxd` daemon via the service manager without hand-running `systemctl` or `launchctl`. Refuses to run as root (sudo is invoked internally for the two service-manager calls only), detects macOS vs Linux, drives `_launchd_stop`/`_systemd_stop` + `_ensure_port_free` for a clean shutdown, starts the daemon via `sudo systemctl start voxd` or `sudo launchctl load -w ... && sudo launchctl kickstart -k system/com.punt-labs.voxd`, and polls the authenticated health endpoint (5s window, 200ms interval) until the new process is confirmed up. On success, prints the new pid and port. On failure, exits 1 and points at `~/.punt-labs/vox/logs/voxd.log`. This is the intended command after `uv tool upgrade punt-vox` — a plain upgrade replaces the wheel but leaves the long-running daemon untouched, so changes to daemon behavior do not take effect until the service is cycled.
- **Per-call provider API key on `vox unmute`, four input paths**: scope a single synthesis call to a specific provider API key, forwarded to `voxd` over the local WebSocket and injected into the provider's environment for the duration of one synthesize request. Motivation is single-user multi-key billing attribution — one user holding multiple ElevenLabs or OpenAI keys for separate billing projects, not multi-tenant isolation (vox remains a single-user tool). The key is never persisted to `keys.env`, never written to logs, never echoed to stdout (including `--json` mode), and never visible to concurrent requests on the same daemon. Four input paths are supported and are mutually exclusive:
  1. **`VOX_API_KEY` env var** (recommended for scripting): typer reads it natively via `envvar="VOX_API_KEY"`. On Linux, `/proc/<pid>/environ` is owner-only; macOS differs (see README), but env vars are still materially harder to snoop than argv.
  2. **`--api-key-file <path>`** (recommended for stored keys): reads the key from a file, strips trailing whitespace/newlines. Rejects missing paths and empty files via `typer.BadParameter`. Warns (but does not fail) when the file is world-readable (mode `& 0o004`), suggesting `chmod 600`. Intended layout: `~/.config/vox/key_<project>.txt` at mode 0600.
  3. **`--api-key-stdin`** (recommended for password managers): reads one line from stdin, strips whitespace. Refuses to read from a tty so a forgotten pipe fails loudly. Intended usage: `pass show vox/proj | vox unmute ... --api-key-stdin`.
  4. **`--api-key <value>`** (kept for back-compat and demo): direct CLI flag. Still accepted, but now emits a stderr warning whenever the value came from argv (distinguished from `VOX_API_KEY` via `ctx.get_parameter_source("api_key") == ParameterSource.COMMANDLINE`). The warning text points at the three safer paths. The env-var path does not warn. Empty strings are rejected via `typer.BadParameter` rather than silently falling back to the `keys.env` default.

  Prompted by Cursor Automation security review of PR #175, which flagged `--api-key` on the command line as a practical credential disclosure path via `ps`, `/proc/*/cmdline`, shell history, and terminal recordings — a real concern for the exact billing-isolation scripting scenario the feature targets. Closes vox-a3e (`voxd` already parsed `api_key` from the WebSocket message; this adds the CLI surface, safer input paths, and the end-to-end integration test that exercises the full chain).

### Changed

- **`vox doctor` reports daemon version and warns on wheel/daemon mismatch**: doctor now reads the running daemon's version from the authenticated WebSocket health payload and compares it against `importlib.metadata.version("punt-vox")` — the wheel installed on disk. Matching versions produce the existing green checkmark with the version appended (`✓ Daemon: running on port 8421 (provider: elevenlabs, version 4.2.0)`). Mismatched versions produce a yellow `⚠ Daemon: running on port 8421 (version 4.1.1 — wheel has 4.2.0, run 'vox daemon restart' to refresh)`. The refresh hint intentionally omits `sudo`: `vox daemon restart` refuses to run as root and invokes sudo internally only for the service-manager calls that require it, so a literal copy-paste of the hint works as your normal user. Exit code stays 0 — the daemon is still functional, just out of date — but the warning counter increments and the `--json` payload carries a `warned` field for machine consumption. Pre-version daemons (pre-commit 2 builds that lack `daemon_version` in their health response) fall back to the existing PASS message so older daemons do not falsely trip the warning.
- **voxd health WebSocket response includes `daemon_version` and `pid`**: the authenticated full health payload (WebSocket handler, not the unauthenticated HTTP `/health` route) now carries `daemon_version` from `importlib.metadata.version("punt-vox")` and `pid` from `os.getpid()`. Both are cached or computed at startup — no per-request metadata scan. The unauthenticated HTTP `/health` route is deliberately unchanged: leaking a running version to anonymous callers is a fingerprinting aid for targeted exploitation, and `pid` is a diagnostic-only detail. `vox doctor` uses `daemon_version` for the mismatch warning above; `vox daemon restart` uses `pid` to confirm the daemon came back up as a fresh process.

### Fixed

- **`unmute` and `chime` now return after enqueueing for playback, not after playback (vox-ehf)**: `VoxClient.synthesize()` and `VoxClient.chime()` previously waited for voxd's `"done"` message, which arrives only after the audio finishes playing. On long texts with slow ElevenLabs synthesis the combined synthesis + playback duration exceeded the 30-second `_TIMEOUT_SYNTHESIS` budget, causing `/recap` timeouts. Both methods now return when voxd sends `"playing"` (audio synthesized and queued), letting playback continue independently in voxd's queue worker. Dedup short-circuits (which send `"done"` directly with no `"playing"`) continue to terminate correctly. voxd's `_handle_synthesize` and `_handle_chime` now suppress the stale `"done"` send that fires after a client has already closed the connection on `"playing"`. Closes vox-ehf.

- **Stale voxd survived release-day smoke tests (vox-nmb)**: during the v4.2.0 end-to-end verification of the `--once` flag, a stale voxd daemon that had been running since 2026-04-07 — 20 hours before the new code was merged — silently accepted every new `once` field in synthesize messages, ignored it, and played every request. `vox doctor` reported "Daemon: running" because it only checked reachability, not version alignment between the wheel on disk and the running process. The stale daemon was caught only when a human noticed dedup was not working at all. Fix has three parts: (1) `vox daemon restart` subcommand so the correct upgrade flow is discoverable, (2) `daemon_version` in the health payload so doctor has something to compare against, (3) doctor warning on wheel/daemon mismatch so smoke tests fail loudly instead of producing a false-positive pass. Closes vox-nmb.
- **Per-call API key passthrough had no CLI surface and no integration test (vox-a3e)**: voxd has known how to parse `api_key` from the synthesize WebSocket message since PR #152 and already knew how to inject it into `os.environ[ELEVENLABS_API_KEY]` / `os.environ[OPENAI_API_KEY]` under `_env_lock` for the duration of one request. But no CLI flag exposed the capability, and no integration test verified the end-to-end flow, so the feature was effectively dead code. Adds `vox unmute --api-key` (see Added above) and a new `TestApiKeyPassthroughIntegration` suite in `tests/test_voxd.py` that drives the real Starlette app via `starlette.testclient.TestClient`, opens a real WebSocket, sends record messages with different keys, and verifies that a stub provider sees exactly the key the caller sent, with no cross-call leakage, and that the ambient environment is restored after each call. Four scenarios: single-call key, two sequential calls with different keys (the billing-isolation invariant), `api_key=None` fallback to the ambient environment, and ambient-key restoration after a per-call override. Closes vox-a3e.
- **Per-call `api_key` now bypasses the synthesis cache (CodeQL `py/weak-sensitive-data-hashing`)**: an earlier draft of this PR added `api_key` to the cache-key digest (first as MD5, then as SHA-256) to prevent billing-scope collisions on cache hits. CodeQL correctly flagged the SHA-256 variant under `py/weak-sensitive-data-hashing`: the taint analysis classifies `api_key` as password-class material, and any regular cryptographic hash (MD5, SHA-1, SHA-256, SHA-384, SHA-512, SHA-3, even HMAC variants) is inappropriate for hashing that material. The rule wants a password KDF (Argon2, scrypt, bcrypt, PBKDF2 with high iteration counts), none of which are acceptable for a cache-filename computation — Argon2 alone would add >100 ms per call. Arguing with the linter is a losing battle. The principled fix is **cache bypass**: the `api_key` parameter is removed from `cache.py` entirely, and `voxd._synthesize_to_file` now gates both the `cache_get` lookup and the `cache_put` store on `api_key is None`. Per-call billing scopes synthesize every time; anonymous calls keep the unchanged MD5 cache that is byte-identical to pre-v4.2.1 so existing on-disk entries remain reachable after upgrade. The mixed-scope caching the earlier draft allowed was a latent correctness hazard regardless: a per-call billing scope that accepts cached bytes from another scope is violating the whole point of the isolation. Scripts that want cache hits for repeated quips should use `keys.env` (the anonymous path); scripts that want billing attribution should accept that every call re-synthesizes. As a byproduct of adding the anti-poison test, a latent bug in `_handle_record` was also fixed — the record handler unconditionally `unlink`ed the path returned from `_synthesize_to_file`, which silently deleted the cache entry on every anonymous cache hit. The handler now only unlinks tempfiles (paths that are NOT inside `CACHE_DIR`).

## [4.2.0] - 2026-04-08

### Added

- **`vox unmute --once <seconds>`**: new CLI flag that forwards a per-call dedup TTL to voxd. When set, voxd will skip a synthesize+play of the same text if an identical text was already played within the window. The motivating use case is `biff wall` broadcasts: N Claude Code sessions in the same repo independently shell out to `vox unmute` on the same broadcast text, and the user should hear the announcement exactly once. Without the flag, identical requests play every time — there is no default dedup for speech. The flag takes a positive integer (seconds); the biff wall integration passes `--once 600` for a 10-minute window that comfortably covers cross-session delivery jitter. Closes vox-0e9 on the vox side. The biff side follows in a separate PR against `punt-labs/biff` coordinated on the biff message channel.

### Changed

- **Speech dedup is now opt-in via `once`**: the legacy `AudioDedup` class unconditionally deduped every synthesize request within a 5-second window, keyed on `(text, voice, provider)`. The always-on behavior was removed — callers that want dedup must set the `once: <ttl_seconds>` field on the synthesize/direct_play WebSocket message (or pass `--once <seconds>` on the CLI). Without `once`, every request plays. The new `OnceDedup` class replaces the old one with a per-call TTL, a hash keyed on `md5(text)` only (so identical text with different voices or providers collapses), and an observable `DedupHit` result so callers can log "wall skipped, already played 53s ago". `ChimeDedup` (renamed from the old `AudioDedup` for the chime path) keeps the existing 5-second always-on behavior — chimes are event markers and always deduped, speech is not. Breaking change for any caller that relied on the silent always-on dedup for identical speech; in practice the hook handlers (`vox hook signal/notification/stop`) do not produce cross-session or rapid intra-session duplicates, so this change is safe for them.
- **`VoxClient.synthesize()` returns `SynthesizeResult`**: the async and sync client `synthesize()` methods previously returned a bare `str` request id. They now return a `SynthesizeResult` dataclass carrying `request_id: str`, `deduped: bool`, `original_played_at: float | None`, and `ttl_seconds_remaining: float | None`. Existing callers that only read the request id update to `.request_id`; new callers can check `.deduped` to surface observable dedup status. Internal callers (`server.py`, `__main__.py`, `hooks.py`) updated.

- **ElevenLabs default model reverted to `eleven_v3`**: The previous default `eleven_flash_v2_5` was chosen for low latency and lower cost, but `eleven_v3` is the only ElevenLabs model that interprets bracket-style expressive tags (`[excited]`, `[weary]`, `[sighs]`) — which the `/vibe` feature is built around. Using a non-expressive default silently broke `/vibe` for every user who never set `TTS_MODEL` explicitly: tags were prepended to the synthesis text and rendered as the literal words "excited", "weary", "sighs" instead of as performance cues. Reverting to `eleven_v3` makes the headline `/vibe` feature work out of the box. Users who want the lower cost or latency of `eleven_flash_v2_5` can still override via `TTS_MODEL=eleven_flash_v2_5`. The deeper fix (vibe tag stripping for non-expressive providers/models) is documented under Fixed below.

### Fixed

- **Vibe tags spoken as literal words on non-expressive models (vox-fhl)**: when `voxd` synthesized text with `vibe_tags` set, it unconditionally prepended the tag string to the normalized text on both the synthesize and direct-play paths without checking whether the active provider+model interprets bracket-style tags as performance cues. Any provider or model that does not interpret tags (Polly, OpenAI, macOS `say`, Linux `espeak-ng`, and every ElevenLabs model except `eleven_v3`) spoke the literal words — `[serious]` was read aloud as "serious", `[weary]` as "weary", and so on. The capability information already existed on the `TTSProvider` protocol as `supports_expressive_tags`; the gating just was not consulted at the prepend site, and `apply_vibe` in `resolve.py` had the right shape but was dead code in production (defined and tested, never imported by any synthesis path). A new `ElevenLabsProvider.model_supports_expressive_tags` classmethod does a pure lookup against `_EXPRESSIVE_MODELS = {"eleven_v3"}` without instantiating the SDK. A new `split_leading_expressive_tags(text) -> (tags, body)` helper in `resolve.py` pulls leading bracket tags off the raw input before normalization — crucial because `normalize_for_speech` strips brackets as part of its punctuation pass, so any tag fed in after normalization has already been converted to a literal word. Both voxd synthesis paths now call a shared `_apply_vibe_for_synthesis(raw_text, vibe_tags, provider, model)` helper that (a) splits leading tags from raw text, (b) normalizes only the body, (c) re-attaches vibe tags only when the active provider+model supports them, dropping them entirely otherwise. Lazy ElevenLabs import inside the helper keeps espeak-only and say-only systems from pulling the ElevenLabs SDK at voxd module load. Regression tests exercise the full production call path (`split → normalize → gate`) instead of the helper in isolation, so future changes to the order of operations fail loudly. Closes vox-fhl. (#170)
- **Watcher notification consumer throttled on first event on fresh systems (vox-2sj)**: the consumer closure returned by `make_notification_consumer()` in `src/punt_vox/watcher.py` used a throttle check of the form `last = last_fired.get(event.signal, 0.0); if now - last < throttle_seconds: return` with `now = time.monotonic()`. On Linux, `time.monotonic()` returns `CLOCK_MONOTONIC` — seconds since boot. On freshly-booted CI runners, that value is small (typically 5-30 seconds at test start). With the default sentinel of `0.0` and a throttle window of 100 s, the first event for any signal computed `now - 0.0 ≈ 10`, `10 < 100`, throttle fired, and the consumer returned without calling `_announce_voice`. Mock call counts ended up at 0 instead of 1 and the test failed. The bug was invisible on macOS and persistent Linux dev boxes because their `monotonic()` values are in the thousands or millions (uptime in hours, days, or months), so the throttle never fired on the first call — it only manifested on GitHub Actions ephemeral Ubuntu runners where uptime at test start is smaller than the throttle window. A 2026-02-28 workaround in PR #45 had added `pytest.mark.skipif(CI=true)` decorators on the two failing tests; the decorators hid the tests from CI for five weeks on the incorrect hypothesis that Ubuntu CI read `config.notify` differently (the regex in `config.py` is platform-independent, so that hypothesis was provably false). Fixed by changing the sentinel from `0.0` to `None` and gating the throttle check on `last is not None`. New regression test `test_first_call_fires_when_monotonic_below_throttle_window` mocks `time.monotonic` to return `5.0` and asserts the first event still fires, reproducing the CI condition deterministically on any host. The `skipif` decorators were removed in the same PR so both tests now run on every platform. Closes vox-2sj. (#168)

## [4.1.1] - 2026-04-07

### Documentation

- **README setup walkthrough for cloud providers**: added a `Configure providers` section between Quick Start and Features. Covers acquiring API keys (ElevenLabs, OpenAI, AWS Polly) with signup and free-tier details, editing `~/.punt-labs/vox/keys.env` with a normal editor (no sudo), restarting the daemon via `systemctl`/`launchctl` to apply changes, and verifying with `vox doctor` + `vox unmute`. AWS Polly section documents both the `AWS_PROFILE` path (recommended for users who already use the AWS CLI) and raw `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` credentials. Slimmed the Environment Variables section to cross-reference Configure providers instead of duplicating the edit/restart instructions.

### Fixed

- **`vox daemon install` no longer requires `sudo` for everything**: install runs as the user. Per-user state under `~/.punt-labs/vox/` is created with normal user permissions — no chown, no fchown, no symlink defenses. Sudo escalation is scoped to three subprocess calls per platform on a fresh install (place the unit/plist via `install(1)`, register with the service manager, start the daemon), growing to four on macOS and five on Linux when upgrading a previously-installed service (the extra calls stop the old daemon via the service manager so launchd's `KeepAlive=true` and systemd's `Restart=on-failure` cannot respawn it mid-upgrade). Eliminates the entire class of symlink-attack and chown-ordering bugs that existed when the entire install ran as root inside a user-controlled directory. See DES-029 for the full rationale.
- **`vox daemon install` upgrades left the old voxd running with stale ExecStart**: the first iteration of the new install path used `systemctl enable --now voxd` on Linux and `launchctl load` on macOS. Both are no-ops when the service is already running, so on upgrade from an older install the previous voxd kept its stale binary/args baked in until the next reboot. Fixed by switching Linux to `systemctl enable` + `systemctl restart` (unconditional cycle) and adding `launchctl kickstart -k system/com.punt-labs.voxd` after `load` on macOS. Cursor Bugbot 3048294138 / Copilot 3048295072 on PR #162.
- **`vox daemon install` upgrade raced against the service manager**: `install()` called `_ensure_port_free` (which issues a direct `os.kill(SIGTERM)` to the stale voxd PID) before running the platform-specific install path. On macOS, launchd's `KeepAlive=true` immediately respawned the killed daemon with the OLD plist; on Linux, systemd's `Restart=on-failure` treated the kill as a failure exit and restarted the process under the old unit. By the time the new unit write + restart sequence ran, the service manager had already resurrected the old binary. Fixed by adding `_launchd_stop()` and `_systemd_stop()` pre-flight helpers that tell the service manager to stop the daemon (via `sudo launchctl unload -w` / `sudo systemctl stop voxd`) BEFORE `_ensure_port_free` runs. Both are idempotent — fresh installs with no prior unit file skip the sudo call entirely. The Linux sudo count goes from 4 to 5; the macOS sudo count stays at 4 because the redundant inline `unload -w` inside `_launchd_install` was removed (the pre-flight stop now owns the unload). Cursor Bugbot 3048416720 on PR #162.
- **`vox daemon install` silently broke when run under `sudo`**: the new install path runs as the invoking user, but offered no guard against a user who ran `sudo vox daemon install` out of habit. In that case `getpass.getuser()` returned `root`, `Path.home()` resolved to `/root`, all state landed under `/root/.punt-labs/vox/`, and the generated systemd unit had `User=root` so the daemon lost audio device access. `install()` now refuses to run with `os.geteuid() == 0` and emits a clear error directing the user to re-run without sudo. Copilot 3048295090 on PR #162.
- **`vox daemon install` crashed when an existing `keys.env` was unreadable**: `_write_keys_env` called `keys_path.read_text()` with no error handling, so a corrupted file (non-UTF-8 bytes, permission denied, not-a-regular-file) would abort the whole install with a stack trace. The read is now wrapped in a `try`/`except (OSError, UnicodeDecodeError)` that logs a warning and overwrites the file fresh from env values at install time. Copilot 3048295101 on PR #162.
- **`keys.env` was world-readable for a brief window during install**: `_write_keys_env` used `Path.write_text` + `Path.chmod(0o600)`, which creates the file via `open(..., "w")` — that produces mode `0o666 & ~umask` (typically `0o644` on a `0022` umask) and only chmods afterward. The file was world-readable for the few instructions between create and chmod, a real API-key exposure window. Fixed by opening the file with `os.open(..., O_WRONLY|O_CREAT|O_TRUNC, 0o600)` so the mode is set at create time. A post-write `os.chmod(0o600)` remains as belt-and-suspenders for unusual umasks. Copilot 3048402515 on PR #162.
- **`_write_keys_env` did not tighten the parent state dir permissions**: if the state dir was pre-created at an umask-widened mode (for example 0755 from an older version of vox, or by hand), a secrets file inside a world-traversable directory let other local users read the dir listing and mount further attacks. `_write_keys_env` now calls `parent.mkdir(mode=0o700)` and `parent.chmod(0o700)` on every invocation so the helper is self-contained regardless of whether `install()` has already run `ensure_user_dirs`. Copilot 3048402424 on PR #162.
- **`_voxd_exec_args` accepted non-executable files and directories**: `Path.exists()` returns True for directories, symlink loops, and non-executable regular files, so a broken `voxd` at `sys.executable.parent` would pass validation and get baked into `ExecStart=` — the service would then fail at runtime with an opaque systemd error. Fixed by probing `Path.is_file()` + `os.access(..., os.X_OK)` and raising `SystemExit` with a clear message before the install proceeds. Copilot 3048402463 on PR #162.
- **README contradicted itself on sudo-free key management**: the doc said "you never need sudo again to manage your keys" but then instructed users to run `sudo systemctl restart voxd` / `sudo launchctl kickstart` to apply key changes. Both statements were true in different senses (editing `keys.env` is sudo-free; restarting the daemon requires sudo for `systemctl`/`launchctl`), but the phrasing blurred them together. Rewrote the section to separate "edit the file — no sudo" from "restart the daemon to apply — requires sudo" with an explicit heading on the restart step. Copilot 3048402487 on PR #162.
- **voxd state dirs left at loose permissions on upgrade**: `_configure_logging` and `_read_or_create_token` created `~/.punt-labs/vox/{logs,run}` with `Path.mkdir(exist_ok=True)`, which respects the process umask — on most shells (umask `0022`) pre-existing directories stayed at `0755` and could leak spoken-text logs, auth tokens, and cached synthesis output to other local users. `voxd.main()` now calls `paths.ensure_user_dirs()` at startup, which chmods every subdir (`logs`, `run`, `cache`, root) to `0700` regardless of prior mode. Copilot finding 3048101870 on PR #162.
- **voxd state location regression**: PR #130 (the v3 architecture rewrite) moved per-user voxd state from `~/.punt-labs/vox/` to FHS system paths (`/etc/vox/`, `/var/log/vox/`, `/var/run/vox/`). This stranded existing users' API keys silently on upgrade and required sudo to edit personal API tokens. State is now back in `~/.punt-labs/vox/`. Users who had cloud provider keys configured before v3 (commit 49879af) will see them work again automatically — the keys were never deleted, voxd just stopped reading from the right location.
- **Stale `voxd` binary in systemd unit**: `daemon install` resolved `voxd` via `shutil.which()` and could bake a stale binary from an earlier `uv tool install` into the systemd `ExecStart=`. Now resolves from `Path(sys.executable).parent / "voxd"` so the unit always runs the same distribution that provides `vox`.

### Changed

- **Dead cross-user path helpers removed from `punt_vox.paths`**: `user_state_dir_for(user)` and `installing_user()` existed to support the old sudo-aware resolution (mapping `$SUDO_USER` to the target home dir at install time). Now that install runs as the invoking user, both helpers are dead code and have been deleted along with their tests. Cursor Bugbot 3048294140 on PR #162.
- **Path helpers extracted to `punt_vox.paths`**: voxd, service, and client all share one source of truth for per-user state paths. Removed the duplicated `_data_root()`/`_config_dir()`/`_log_dir()`/`_run_dir()` helpers from those modules. The new module is stdlib-only so both the heavy voxd import chain and the minimal client can depend on it.
- **systemd unit no longer sets `RuntimeDirectory=vox`**: runtime state lives in `$HOME/.punt-labs/vox/run/` now, so systemd does not need to create `/run/vox`.
- **State directories tightened to mode 0700**: `~/.punt-labs/vox/` and all four subdirectories (`logs`, `run`, `cache`, root) now use mode 0700, same policy as `~/.ssh` and `~/.gnupg`. Previously `logs/` and `cache/` inherited the process umask and could be world-readable on systems with a permissive default, which would leak spoken text, operational details, and cached synthesis output to other local users.

### Security

- **Smaller privileged surface in `vox daemon install`**: the install command no longer escalates to root for any per-user file operation. By running the entire per-user portion as the invoking user, the attacker-controlled `~/.punt-labs/` tree is written under normal kernel permission checks and the privileged code path shrinks to three `sudo` subprocess calls per platform on a fresh install (place the service file via `install(1)`, register with the service manager, start the daemon), growing to four on macOS and five on Linux when upgrading a previously-installed service. The extra upgrade calls are a pre-flight stop through the service manager so launchd's `KeepAlive=true` and systemd's `Restart=on-failure` cannot respawn the old daemon mid-upgrade. Eliminates the whole class of symlink/TOCTOU/chown-ordering attacks that required defensive code (`O_NOFOLLOW`, `O_EXCL`, `lchown`, `fchown`, parent-symlink rejection, fd-based fstat verification) in the old root-inside-$HOME design. `install()` also refuses to run with `os.geteuid() == 0` so the sudo-habit user gets an explicit error instead of silently landing state under `/root/`. Keys.env still rejects control characters (`\n`, `\r`, `\x00`) in provider values to prevent env-var smuggling — that's input sanitization, not a privilege defense, and still applies.

## [4.1.0] - 2026-04-06

### Added

- **Direct-play path for local TTS providers**: `espeak-ng` and macOS `say` now implement an optional `DirectPlayProvider` protocol, spawning their binary without the `-w`/`-o` flag and playing straight to the default audio device -- the same syscall and audio session a user's shell would use. Cloud providers (ElevenLabs, OpenAI, Polly) keep using the existing synthesize-cache-enqueue pipeline, so MP3 caching and dedup replay still work. This eliminates the WAV -> ffmpeg -> MP3 -> ffplay round-trip for local synthesis and removes an entire class of audio-session negotiation bugs on Linux. Direct-play and queued playback share a single `_playback_mutex`, so two concurrent clients can never produce overlapping audio.

### Fixed

- **voxd playback observability**: playback was fire-and-forget with player stderr piped to `DEVNULL`, making silent failures impossible to diagnose remotely. `_play_audio` now captures the spawn command, audio env vars at call time (`XDG_RUNTIME_DIR`, `PULSE_SERVER`, `DBUS_SESSION_BUS_ADDRESS`, etc.), exit code, elapsed wall time, file size, and full stderr (truncated to 2 KB with head + tail kept). Logs `ERROR` on non-zero exit or spawn failure, `WARNING` on suspicious sub-50ms "success", `INFO` with stderr summary on normal success. Voxd startup logs its full process environment (pid, uid, gid, cwd, binary, audio env) so operators can verify systemd env injection without poking at `/proc`. Synthesis now fails fast on 0-byte output -- the broken file is deleted, the cache is not poisoned, and the client gets an error response. The token-authenticated `health` WebSocket message exposes `audio_env`, `player_binary`, and `last_playback` so `vox doctor` surfaces playback state; the unauthenticated HTTP `/health` route returns only the minimal public status fields and never leaks environment variables or player stderr.
- **Silent playback on Linux**: voxd systemd unit lacked `XDG_RUNTIME_DIR`, so ffplay couldn't reach PulseAudio/PipeWire for audio output. Now captures audio session env vars at install time. Also adds `RuntimeDirectory=vox` so `/var/run/vox` is created automatically at service start.

## [4.0.3] - 2026-04-06

### Fixed

- **espeak-ng VoiceNotFoundError on Linux**: espeak provider crashed with `VoiceNotFoundError: en` on systems where espeak-ng only has qualified voice variants (`en-us`, `en-gb`) but no bare `en`. Voice resolution now registers bare ISO 639-1 fallback keys and `default_voice` discovers what's actually installed instead of assuming a hardcoded voice exists. Same fix applied to the macOS `say` provider for `samantha`.

## [4.0.2] - 2026-04-02

### Fixed

- **Symbol mispronunciation**: parentheses, brackets, and other non-speech symbols are now stripped before TTS synthesis — only prosody punctuation (`.` `,` `?` `!` `:` `;`) is preserved (#150)
- **Linux install failure**: `sudo vox daemon install` wrote root-owned `__pycache__` into user's uv tools directory, causing subsequent `uv tool install` to fail with Permission denied. Fixed with `PYTHONDONTWRITEBYTECODE=1` and cleanup step (#149)

### Changed

- Add `punt-labs/team` git submodule at `.punt-labs/ethos/` for agent definitions and identity data (#149)

## [4.0.1] - 2026-04-01

### Fixed

- **Stop hook hang**: fire-and-forget chime in Stop hook prevents 5s+ hang when voxd is slow or unreachable (#143)
- **Acronym mispronunciation**: TTS engines no longer pronounce OCR as "ocker" or MCP as "mick-pee" — ALL_CAPS acronyms (2-5 chars) are letter-spaced unless in a ~280-entry pronounceable-words allowlist (#144)
- **State persistence**: notify/speak/vibe session state now persists to disk, surviving MCP server restart (#142)

### Security

- Bump Pygments to 2.20.0 in lockfile — ReDoS CVE (#141)
- Bump punt-lux to 0.15.1, fastmcp to 3.2.0+ in lockfile — CVE-2026-32871, CVE-2026-27124 (#139)
- Bump PyJWT in lockfile — security fix (#138)

### Changed

- Track `.envrc` in version control; user overrides go in `.envrc.local` (gitignored) (#140)
- Add Skill() allow entries via punt auto settings (#137)

## [4.0.0] - 2026-03-29

## [3.0.0] - 2026-03-29

### Changed

- **BREAKING:** New `voxd` audio server daemon replaces the old `daemon.py`. Pure audio server — synthesizes text and plays through speakers. Knows nothing about MCP, hooks, projects, or Claude Code.
- **BREAKING:** System-level service install. macOS: `/Library/LaunchDaemons/` (sudo required). Linux: `/etc/systemd/system/` (sudo required). Daemon data in Homebrew prefix (macOS) or FHS paths (Linux), not `~/.punt-labs/vox/`.
- **BREAKING:** `mcp-proxy` eliminated. MCP server runs as direct stdio process (`vox mcp`). Plugin.json simplified.
- MCP server is now a thin client of `voxd`. Session state in memory, not `.vox/config.md`. No provider imports — cold start target < 500ms.
- Hook handlers call `voxd` via WebSocket client for audio instead of in-process synthesis.
- WebSocket protocol between clients and `voxd` — streaming-capable for future real-time voice.

### Added

- `voxd` binary entry point (`punt_vox.voxd:main`) — audio daemon with playback queue, dedup, caching.
- `punt_vox.client` — lightweight WebSocket client library (`VoxClient` async, `VoxClientSync` sync wrapper).

### Removed

- `daemon.py` — replaced by `voxd.py`
- `proxy.py` — mcp-proxy eliminated
- `ephemeral.py` — no project-directory writes from daemon
- `_config_path_override` ContextVar — daemon has no session/config concept
- PID-based CWD resolution via `lsof` / `/proc` — eliminated
- `playback.py` flock/pending/subprocess queue — daemon owns playback

## [2.0.0] - 2026-03-29

### Changed

- **BREAKING:** Data directory migrated from `~/.punt-vox/` to `~/.punt-labs/vox/` per org filesystem standard. Clean break — old directory is not read or migrated. Re-run `vox daemon install` after upgrade.
- Auth token is now stable across daemon restarts. Generated once at install time, persisted to `serve.token`, reused on daemon startup. Enables mcp-proxy reconnection without session restart.
- Daemon service config uses `vox` shim path (via `shutil.which`) instead of `sys.executable`. Survives venv recreation by uv.
- `TTS_MODEL` now persisted to `keys.env` alongside provider API keys.
- AWS credential check (`_has_aws_credentials()`) no longer cached with `lru_cache` — expired session tokens are detected correctly in long-running daemon.
- Hook scripts log errors to `~/.punt-labs/vox/logs/hook-errors.log` instead of `/dev/null`.
- `install.sh` now installs `mcp-proxy` after daemon setup for fast hook relay.
- Plugin MCP server command uses `-s` (non-empty) file checks instead of `-f` for token/port files.

### Fixed

- `vox daemon install` now unloads the existing launchd plist before loading the new one, preventing `launchctl load` I/O errors on upgrades. Same fix for systemd: stops the service before writing the new unit.
- `vox daemon install` now creates parent directory before writing token file, fixing `FileNotFoundError` on fresh installs.
- `vox daemon install` reuses existing auth token instead of always generating a new one, preventing session breakage during upgrades.
- Daemon validates auth token on startup — empty or unreadable token files produce actionable `SystemExit` messages instead of silent auth bypass.
- Hook logging initialized via `configure_logging()` in CLI hook entry point.
- `httpx` logger suppressed (noisy at INFO from OpenAI SDK).
- `install.sh` mcp-proxy step uses `python` instead of `python3` for `uv tool run` (python3 not guaranteed by `uv python install`).

## [1.11.0] - 2026-03-28

### Added

- Daemon provider key resolution via `~/.punt-vox/keys.env` — `vox daemon install` snapshots API keys (ELEVENLABS_API_KEY, OPENAI_API_KEY, AWS_*) from the caller's environment into a chmod 0600 config file; the daemon loads it at startup before provider auto-detection
- `install.sh` now runs `vox daemon install` as part of installation, with graceful fallback

## [1.10.3] - 2026-03-28

### Fixed

- Daemon identity check (`_is_vox_daemon_process`) now matches all invocation patterns: `punt_vox` (underscore), `punt-vox` (hyphen in uv tool path), and bare `vox serve` binary
- Daemon launchd plist and systemd unit now embed the user's `PATH` at install time so ffmpeg and other tools in `/opt/homebrew/bin` or `/usr/local/bin` are found
- `python -m punt_vox` now works — added missing `if __name__ == "__main__"` guard to `__main__.py`, which caused the launchd-launched daemon to exit silently

## [1.10.2] - 2026-03-28

### Fixed

- Chime audio now plays in daemon and installed modes — assets are bundled inside the Python package (`src/punt_vox/assets/`) so `_resolve_assets_dir()` resolves correctly when `CLAUDE_PLUGIN_ROOT` is not set
- `vox daemon uninstall` now kills the running daemon process instead of only removing the launchd/systemd config
- `vox daemon install` detects and kills stale daemon processes occupying the port before installing

## [1.10.1] - 2026-03-20

### Changed

- Session-start hook now auto-allows Skill permissions (`Skill(unmute)`, `Skill(mute)`, `Skill(recap)`, `Skill(vibe)`, `Skill(vox)`) alongside MCP tool globs, matching the beadle PLUGIN_RULES pattern
- Session-start hook JSON output uses `jq -n --arg` instead of raw heredoc interpolation, preventing malformed JSON from special characters in action messages
- Legacy MCP pattern removal now cleans up temp files on failure

### Removed

- `commands/ask-test-dev.md` — dev test artifact for AskUserQuestion; finding documented in DES-022

## [1.10.0] - 2026-03-14

### Added

- Daemon mode (`vox serve`): single long-running process serving MCP-over-WebSocket and hook relay, fronted by mcp-proxy for sub-10ms session startup and hook dispatch
- Audio deduplication: prevents duplicate playback when multiple sessions receive the same notification (e.g. biff wall)
- Service management (`vox daemon install/uninstall/status`): registers launchd (macOS) or systemd (Linux) service for auto-start at login
- mcp-proxy integration: plugin.json falls back to `vox mcp` (stdio) when mcp-proxy is unavailable
- Hook scripts use daemon relay (~15ms) with subprocess fallback (~500ms)
- `vox install` now installs mcp-proxy binary and registers daemon service
- `vox doctor` checks mcp-proxy and daemon status

## [1.9.1] - 2026-03-13

### Fixed

- Flaky hook tests: tests that mock `subprocess.run` now also mock `cache_get` to prevent cache hits from bypassing the mocked call path
- README install.sh SHA checksum was stale after v1.9.0 release (57334a4→40c3769)

## [1.9.0] - 2026-03-13

### Added

- MP3 caching for quip phrases: hook speech is cached by (text, voice, provider) in `~/.punt-vox/cache/`, eliminating redundant TTS API calls and reducing latency on repeated quips
- `vox cache status` and `vox cache clear` CLI commands for cache management
- Text normalization for natural speech: snake_case, camelCase, and programmer abbreviations (stderr, stdout, eof, etc.) are converted to spoken English before synthesis

## [1.8.0] - 2026-03-12

### Added

- `/unmute` voice picker: shows AskUserQuestion dialog with featured voices when no argument is given (providers with 2+ voices only)
- `/ask-test-dev` command for testing AskUserQuestion inside command execution

### Changed

- Hook output: `speak` with voice shows "sarah at the mic" instead of generic "voice on"
- Hook output: `who` shows "25 agents standing by" instead of "25 voices checked in"

### Fixed

- Strip leading expressive tags (e.g. `[serious]`) from text when the provider does not support them, preventing literal bracket words in speech
- Prune `vibe_signals` to the most recent 20 entries, preventing unbounded growth in long sessions

## [1.7.0] - 2026-03-12

### Added

- `show_vox` MCP tool to display status widget in Lux display window (notifications, voice, vibe, engine)
- `applet.py` module for Lux element tree construction and display server connection
- `punt-lux` as optional dependency (`uv add punt-vox[lux]`)

## [1.6.0] - 2026-03-10

## [1.5.0] - 2026-03-10

### Added

- Technical architecture specification (`docs/architecture.tex`) — 15-page
  LaTeX document covering provider architecture, audio pipeline, hook
  integration, security model, and known limitations
- Chime mappings and voice phrases for `git-commit` and `pr-created` signals
- `All checks passed` pattern to lint-pass signal detection

### Fixed

- MCP server now uses worktree-safe `resolve_config_path()` instead of
  hardcoded CWD-relative path — voice mode no longer silently fails in
  git worktrees
- Signal classification unified: watcher delegates to
  `hooks.classify_signal()` instead of maintaining a separate pattern table
- `tests-pass` pattern tightened from bare `passed` to `[0-9]+ passed` to
  prevent false positives on prose text

### Removed

- `remove_ephemeral_dir()` from `ephemeral.py` — dead code that would have
  destroyed session config via `shutil.rmtree(.vox/)`
- Dead `voice_enabled` field from `VoxConfig` and `ALLOWED_CONFIG_KEYS`

## [1.4.1] - 2026-03-10

### Fixed

- **Hook stdin hang** — `_read_hook_input()` used blocking
  `sys.stdin.read()` which hangs when Claude Code does not close the
  pipe. Replaced with non-blocking `os.read()` in a `select` loop.
  Also removed unnecessary stdin drain calls from 5 handlers that
  never used the data. See DES-027.

## [1.4.0] - 2026-03-09

### Added

- **Continuous mode hooks**: UserPromptSubmit acknowledgment, SubagentStart/Stop announcements, SessionEnd farewell speech — all fire only in continuous mode (`/vox c`) except SessionEnd which fires whenever notify != off
- Centralized quip registry (`quips.py`) for all hook speech phrases — localization and theming ready
- Shared `_speak_phrase()` helper eliminates duplication across continuous-mode hook handlers

## [1.3.0] - 2026-03-09

## [1.2.4] - 2026-03-08

### Changed

- Switch default ElevenLabs model from `eleven_v3` to `eleven_flash_v2_5` (~75ms latency, 40k char limit)
- Correct `eleven_v3` per-request character limit to 5,000

### Added

- Mid-session model switching via `/vox model <name>` (shorthands: `v3`, `flash`, `turbo`, `multilingual`)
- Mid-session provider switching via `/vox provider <name>` (`elevenlabs`, `openai`, `polly`, `say`, `espeak`)
- `provider` and `model` fields in `.vox/config.md` session config
- Expressive tags (`[excited]`, `[warm]`, etc.) are now model-aware — only applied on `eleven_v3`

### Fixed

- Config model no longer leaks across incompatible providers (e.g. ElevenLabs model passed to OpenAI)

## [1.2.3] - 2026-03-08

### Fixed

- `vox install` used wrong plugin ID (`tts@punt-labs` instead of `vox@punt-labs`)
- `install.sh` pinned to stale version 1.2.0 instead of current release

## [1.2.2] - 2026-03-08

### Added

- `/mute` replies with a random personality phrase instead of silent confirmation (#83)
- PreCompact hook plays a playful "be right back" message before context compaction in continuous mode (#83)
- Distinct `"compact"` chime signal for PreCompact (distinguishable from task-complete `"done"`)

### Fixed

- Global `--json` flag now placed before subcommand for correct typer parsing in hook subprocess calls
- PreCompact CLI command drains stdin to prevent pipe backpressure
- Z spec partition test coverage for notify/speak state machine (#82)

## [1.2.1] - 2026-03-06

## [1.2.1] - 2026-03-07

### Fixed

- Clean stop hook reason — no internal data leak (#75)
- Align CLI with punt-kit standards (#76)
- Address Copilot review feedback from PR #76 (#77)
- Remove `[skip ci]` from release-plugin.sh (suppressed tag-triggered releases)

### Changed

- Add Makefile per makefile.md standard (#78)

## [1.2.0] - 2026-03-05

### Added

- Per-segment `vibe_tags` in `unmute` and `record` — each segment can now specify its own expressive tags, overriding the session default (same pattern as `voice` and `language`)

### Changed

- `unmute` MCP tool is now non-blocking — synthesis and playback run in a background thread; tool returns predicted metadata immediately
- `record` MCP tool is now non-blocking — returns the predicted file path immediately; synthesis completes in background
- CLI `status` now includes `vibe_tags` and `vibe_signals` in both text and `--json` output (parity with MCP `status` tool)

## [1.1.1] - 2026-03-05

### Fixed

- suppress-output hook now formats `notify`, `speak`, and `status` MCP tool output as compact panel lines instead of dumping raw JSON

## [1.1.0] - 2026-03-05

### Added

- `notify` MCP tool: set notification mode (y/n/c) and session voice without Bash
- `speak` MCP tool: toggle spoken notifications (y/n) without Bash
- `status` MCP tool: query current vox state (provider, voice, notify, vibe) without Bash

### Changed

- All slash commands (`/vox`, `/unmute`, `/mute`, `/vibe`) now use MCP tools exclusively — no Bash, Read, or Write tool permissions needed (DES-017)
- Stop hook block reason now embeds vibe context (mode, mood, signals) so the model never needs to Read `.vox/config.md`

## [1.0.3] - 2026-03-05

### Fixed

- SessionStart hook now updates stale commands on plugin upgrade — previously deployed commands in `~/.claude/commands/` were never refreshed, leaving users with old allowed-tools, old MCP tool names, and prompt-driven logic instead of CLI calls

## [1.0.2] - 2026-03-05

### Fixed

- Provider auto-detection now prefers AWS Polly over macOS `say` and Linux `espeak` when AWS credentials are valid — Polly produces significantly better audio than local fallbacks
- Session voice gracefully falls back to provider default when the configured voice isn't available in the current provider (e.g. ElevenLabs voice "sarah" stored in config but Polly is the active provider)
- Suppressed elevenlabs SDK pydantic v1 `UserWarning` on Python 3.14+ — their upstream issue, filtered at runtime and in test config

## [1.0.1] - 2026-03-05

### Changed

- CLI: replaced `vox on`/`vox off`/`vox mute` with `vox notify y|n|c`, `vox speak y|n`, and `vox voice <name>` — aligns CLI with the standard that every slash command has a corresponding CLI command
- Slash commands `/vox`, `/unmute`, `/mute` now delegate to CLI via Bash instead of manually editing `.vox/config.md` with Read/Edit tools
- Slash commands no longer request `Edit`, `Read`, or `Write` tool permissions — only `Bash` and MCP tools

## [1.0.0] - 2026-03-05

### Fixed

- `/unmute` now sets `notify: "c"` (continuous mode) so spoken notifications actually fire — previously only set `speak: "y"` while `notify` defaulted to `"n"`, silently disabling all notifications
- `/mute` now specifies exact config file location and create-if-missing behavior, matching other config-writing commands
- Hooks resolve `.vox/config.md` via `git rev-parse --git-common-dir` so config is found from worktrees
- All config-writing commands now specify exact `.vox/config.md` location and create-if-missing behavior, preventing agents from searching other directories
- Config path resolution now catches `subprocess.TimeoutExpired` (was `TimeoutError`, which subprocess.run never raises)
- Hook chime resolution uses `CLAUDE_PLUGIN_ROOT` env var for asset paths, fixing chime playback for pip-installed packages where `__file__` resolves into site-packages
- `notify-permission.sh` called non-existent `vox synthesize` — now uses `vox unmute` via the Python hook dispatcher
- Signal classifier now checks lint patterns before test patterns, fixing false matches where "Found N errors" was classified as `tests-fail` instead of `lint-fail`
- Signal classifier uses `re.MULTILINE` so `^` anchors match line starts in multi-line bash output (matches original bash `grep` behavior)
- Chime filename resolution normalizes signal hyphens to underscores (`tests-pass` → `chime_tests_pass.mp3`)
- Checkmark pattern in signal classifier uses literal `✓` instead of raw `\u2713` which was never interpreted as Unicode

### Changed

- Merged `/vox-on` and `/vox-off` into a single `/vox` slash command with `y` (enable), `n` (disable), or `c` (continuous) argument
- `/vox y` and `/vox c` now preserve existing `speak` setting on subsequent calls; only first init defaults `speak` to `"y"`
- Migrated hook business logic from bash to Python via `vox hook <event>` CLI dispatcher — stop, post-bash, and notification hooks are now thin shell gates delegating to testable pure functions in `hooks.py`
- Deleted `hooks/state.sh` — all config reading, mood classification, chime resolution, and audio helpers now use their Python equivalents

## [0.11.0] - 2026-03-04

### Added

- **Mic API**: new MCP server key `mic` with four tools: `unmute` (synthesize + play), `record` (synthesize + save), `vibe` (session mood), `who` (voice roster)
- Both `unmute` and `record` accept a uniform `segments` list — callers no longer need different tools for different cardinalities
- CLI product commands: `vox unmute`, `vox record`, `vox vibe`, `vox on`/`off`, `vox mute`, `vox version`, `vox status`
- Slash commands: `/unmute [@voice]`, `/mute`, `/vox on`, `/vox off`
- Shared modules: `resolve.py` (voice/language/output resolution, vibe application), `voices.py` (blurbs, excuses), `config.py` write API
- Vibe-driven chime notifications: chimes now reflect session mood (bright/neutral/dark) via pitch-shifted variants (±3 semitones)
- Mood classification module (`mood.py`): maps free-form vibe strings to bright/neutral/dark tonal families
- Mood-aware chime resolution: `resolve_chime_path(signal, mood=)` with four-level fallback chain
- Per-signal chime assets: distinct sounds for tests-pass, tests-fail, lint-pass, lint-fail, git-push-ok, and merge-conflict (chime mode only)
- Signal-aware `resolve_chime_path(signal)` with automatic fallback to `chime_done.mp3`
- Generation script `scripts/generate_chimes.py` for reproducible chime synthesis with mood variants

### Changed

- MCP server key from `vox` to `mic` (`plugin:vox:mic`)
- Hook matchers updated from `_vox__` to `_mic__` patterns
- Session-start hook auto-migrates old permission patterns and cleans retired commands

### Removed

- MCP tools: `speak`, `chorus`, `duet`, `ensemble`, `set_config`, `list_voices`
- CLI commands: `synthesize`, `synthesize-batch`, `synthesize-pair`, `synthesize-pair-batch`
- Slash commands: `/say`, `/speak`, `/notify`, `/voice`

## [0.10.1] - 2026-03-03

### Fixed

- Plugin name on release tags is now `vox` (was `vox-dev` — release script was not run before v0.10.0 tag)

## [0.10.0] - 2026-03-03

First release as **punt-vox**. The PyPI package name changed from `punt-tts` to `punt-vox`, the CLI binary changed from `tts` to `vox`, and all internal paths and namespaces follow suit. No functional changes — this is a pure rename release.

### Changed

- Rename env var `TTS_OUTPUT_DIR` → `VOX_OUTPUT_DIR`
- Rename default output dir `~/tts-output` → `~/vox-output`
- Rename ephemeral dir `.tts/` → `.vox/` (config, audio)
- Rename log/state dir `~/.punt-tts/` → `~/.punt-vox/` (logs, playback lock, pending queue)
- Release workflow installs `punt-vox` and verifies `vox --help` (was `punt-tts`/`tts`)
- `install.sh` installs `punt-vox` package with `vox` binary (was `punt-tts`/`tts`)
- Rename plugin name `tts-dev`/`tts` → `vox-dev`/`vox` (plugin.json, hooks, commands, settings)
- Plugin MCP tool namespace `mcp__plugin_tts_vox__*` → `mcp__plugin_vox_vox__*`
- Session-start hook cleans up all legacy `mcp__plugin_tts*` permission patterns
- Hook scripts use `vox` CLI binary (was `tts`)
- All documentation updated: README.md, CLAUDE.md, DESIGN.md, prfaq.tex — `punt-tts`/`tts` → `punt-vox`/`vox`

### Fixed

- `release-plugin.sh` no longer fails when no `-dev` commands exist — name swap proceeds with a warning instead of aborting
- `restore-dev-plugin.sh` no longer fails when `.claude/commands/` directory doesn't exist at the release commit
- PostToolUse hook matcher now fires for standalone MCP server registrations (`mcp__vox__*`) in addition to plugin-namespaced names

## [0.9.0] - 2026-02-28

### Added

- `list_voices` MCP tool: browse available voices for the current provider with curated personality blurbs, shuffled featured list (capped at 6), and full voice roster
- `/voice` bare invocation: displays featured voices with blurbs and prompts user to pick with `/voice <name>`
- `list_voices` panel handler in suppress-output hook: displays voice count or "here's who's around"

### Fixed

- Permission notification hook now uses the active session voice instead of always defaulting to matilda

## [0.8.1] - 2026-02-28

### Fixed

- eSpeak provider now passes language codes (e.g. `en-us`) to `espeak-ng -v` instead of display names (e.g. `English_(America)`) which espeak-ng rejects
- Installer uses `doctor || true` so diagnostic failures don't abort the install script under `set -eu`

## [0.8.0] - 2026-02-28

### Added

- Per-session voice selection: `/voice <name>` sets a default voice for all speak/chorus/duet/ensemble calls. Stored in `.tts/config.md` as `voice` field. Use `/voice clear` to revert to provider default.
- Session event watcher: daemon thread in MCP server tails the session transcript and announces milestones (tests passed, lint clean, code pushed) in real-time when `notify=c`. Uses pattern matching on bash tool output, per-signal throttle, and voice/chime modes.
- `vibe_tags` parameter on `speak` and `chorus` tools: applies expressive tags and clears `vibe_signals` in one step, replacing the separate `set_config` call in the stop-hook flow.
- Friendly voice-not-found errors: when a voice can't be resolved, providers raise `VoiceNotFoundError` with structured data. MCP tool handlers catch it and return a playful message (e.g. "bob stepped out for a coffee. How about matilda, aria, charlie?") instead of a raw traceback.

### Fixed

- Audio no longer clips at the end: 150ms trailing silence appended to all output files (single, stitched, and batch) to prevent MP3 frame truncation.

### Changed

- macOS Say provider default voice changed from Fred to Samantha.
- Stop hook now signal-gated: only fires when `vibe_signals` is non-empty (real work happened). Prevents empty recaps after trivial commands like `/say hello`.
- Signal accumulation decoupled from `vibe_mode`: signals accumulate in all modes (auto, manual, off), not just auto. Required for stop hook gating.
- New signal types: `git-commit` (commit created) and `pr-created` (pull request opened).

## [0.7.1] - 2026-02-27

### Added

- Batch `set_config` mode: pass `updates` dict to write multiple config fields in a single atomic read-write ([#33](https://github.com/punt-labs/vox/pull/33))

### Fixed

- Vibe tags (`[excited]`, `[weary]`, etc.) are now only prepended when the provider supports expressive tags (ElevenLabs). Other providers (Polly, OpenAI, say, espeak) no longer speak bracketed tag text literally ([#39](https://github.com/punt-labs/vox/pull/39))
- Speak hook output now uses gendered pronouns: "matilda said her piece" instead of "matilda said the piece" ([#31](https://github.com/punt-labs/vox/pull/31))
- `install.sh` now uses uninstall+install instead of `claude plugin update` which did not reliably pick up new versions
- `tts doctor` MCP check now says "Claude Desktop MCP" (not "MCP server") and suggests the correct command (`tts install-desktop`)

## [0.7.0] - 2026-02-27

### Added

- macOS `say` command fallback provider: zero-config, offline TTS when no API keys are configured. Uses Fred voice (the iconic 1984 Mac voice) to nudge users toward configuring a real provider
- Linux `espeak-ng` fallback provider: zero-config, offline TTS using espeak-ng speech synthesizer. Auto-detected when espeak-ng is installed and no API keys are set
- Auto-detection now falls back to system TTS on both platforms: `say` on macOS, `espeak` on Linux (when installed). Final fallback remains `polly`
- `--provider say` and `--provider espeak` flags for explicit use of system voices
- Installer and `tts doctor` now check for espeak-ng on Linux and show install hints when no API keys are configured

## [0.6.1] - 2026-02-27

### Fixed

- Stop hook no longer leaks `vibe_mode` debug data in user-visible hook error display; vibe data now read from `.tts/config.md` via Read tool ([#26](https://github.com/punt-labs/vox/pull/26))
- `_apply_vibe()` skips vibe tag prepend when text already starts with an expression tag, preventing `[calm] [calm] ...` doubling ([#27](https://github.com/punt-labs/vox/pull/27))
- Voice name now appears in speak tool panel output; `suppress-output.sh` unwraps the `{"result": "..."}` wrapper Claude Code adds to MCP tool responses
- `install.sh` now detects already-installed plugin and runs `claude plugin update` instead of silently no-oping ([#28](https://github.com/punt-labs/vox/pull/28))
- TestPyPI verification in release CI uses `--refresh` to bust stale uv index cache between retry attempts ([#29](https://github.com/punt-labs/vox/pull/29))

## [0.6.0] - 2026-02-27

### Added

- `/vibe` command with three modes: `auto` (default — detects session mood from signals), `manual` (`/vibe <mood>` — user-specified), and `off`
- Auto-vibe: PostToolUse hook on Bash accumulates session signals (test pass/fail, lint, git ops) and stop-hook continuation passes them to Claude for expressive tag selection
- `set_config` MCP tool: writes plugin config fields atomically, replacing Read/Write/Edit file-tool pattern for all config mutations
- Panel display for vibe shifts: `♪ vibe shifted to [weary]` on config writes
- Shell linting with shellcheck in quality gates and CI

### Changed

- `/vibe`, `/notify`, `/speak`, `/voice` commands now use `set_config` MCP tool instead of Read/Write/Edit file tools
- Panel output personifies the voice: `♪ matilda has spoken` instead of `♪ spoken — matilda (elevenlabs)`. Provider name dropped from display. Phrase pool adds variety.

## [0.5.0] - 2026-02-27

### Fixed

- Installer now refreshes marketplace clone before plugin install, ensuring existing users get the correct `source.ref` pins

## [0.4.0] - 2026-02-27

### Added

- Dev/prod namespace isolation for plugin testing (`claude --plugin-dir .`)
- Audio playback serialized via `flock` — concurrent utterances queue instead of overlapping or being killed
- `tts play <file>` CLI command for flock-serialized audio playback (used by hooks)
- Cross-platform audio player: `afplay` (macOS) with `ffplay` (Linux/cross-platform) fallback

### Changed

- MCP server key renamed from `tts` to `vox`; tools now appear as `plugin:tts:vox` (was `plugin:tts:tts`)
- Installer and session-start hook clean up legacy `mcp__plugin_tts_tts__*` permission entries from pre-rename installs

## [0.3.6] - 2026-02-26

### Changed

- ElevenLabs provider now uses streaming API (`text_to_speech.stream()`) for lower time-to-first-audio

### Fixed

- Installer now runs `claude plugin update` when plugin is already installed; previously users stayed stuck on old versions
- Chime playback detached from hook process group (`nohup + disown`) so audio survives hook exit
- `--scope user` added to `claude plugin update` command (Bugbot catch)

## [0.3.5] - 2026-02-26

### Changed

- Config moved from global `~/.claude/tts.local.md` to per-project `.tts/config.md`; settings no longer leak across projects

### Added

- `argument-hint` frontmatter on `/notify`, `/speak`, `/say`, `/voice` commands for autocomplete-style picker hints

## [0.3.4] - 2026-02-26

### Fixed

- Plugin name is now `tts` on main (was `tts-dev`); marketplace installs show `plugin:tts:tts` instead of `plugin:tts-dev:tts`
- MCP server command is now `tts serve` (was `uv run tts serve`); works on machines without `uv`
- Install script handles SSH auth failure with HTTPS fallback ([#8](https://github.com/punt-labs/vox/issues/8))

### Removed

- Dev/prod plugin name swap scripts (`release-plugin.sh`, `restore-dev-plugin.sh`); plugin.json is always prod-ready

## [0.3.3] - 2026-02-25

### Added

- MCP server `instructions` field primes stop hook behavior at session start (prior-context delivery pattern from biff)

### Changed

- Stop hook phrases now imply the action naturally ("Speaking my thoughts...", "Saying my piece...") — playful for the user, instructive for the model

## [0.3.2] - 2026-02-25

### Changed

- Stop hook reason now shows playful, randomized phrases ("Clearing my throat...", "Finding my words...") instead of functional text

## [0.3.1] - 2026-02-25

### Fixed

- MCP tools now return valid JSON instead of Python repr (fixes panel display showing raw dict)
- Stop hook reason is a clean single line instead of a wall of instructions
- CLI no longer crashes on `tts install` when no TTS provider API keys are configured (lazy provider init)

## [0.3.0] - 2026-02-25

### Changed

- Renamed MCP tools: `synthesize` -> `speak`, `synthesize_batch` -> `chorus`, `synthesize_pair` -> `duet`, `synthesize_pair_batch` -> `ensemble`
- Tool panel output now shows voice and provider context with `♪` prefix (two-channel display pattern)
- Permission and idle notification phrases now vary randomly instead of repeating the same line

## [0.2.0] - 2026-02-25

### Added

- `/notify` command: toggle task-completion and permission-prompt notifications (y/c/n)
- `/speak` command: toggle voice vs chime-only notifications (y/n)
- `/recap` command: on-demand spoken summary of Claude's last response
- Stop hook: blocks Claude's stop to generate a spoken summary when /notify is enabled
- Notification hook: async audio alerts for permission prompts and idle prompts
- Chime audio: bundled MP3 tones for `/speak n` mode (task-complete and needs-approval)
- Shared hook state library (`hooks/state.sh`) for reading tts.local.md from bash
- `tts install`: marketplace-based installation via `claude plugin install tts@punt-labs`
- `tts uninstall`: full cleanup (plugin, commands, permissions, marketplace)
- Marketplace installer module (`installer.py`) for punt-labs marketplace registration
- Release scripts: `scripts/release-plugin.sh` and `scripts/restore-dev-plugin.sh`
- DESIGN.md: design decision log for notification architecture

### Changed

- `tts install` now installs via the Claude Code marketplace (previously wrote Claude Desktop config)
- Old Claude Desktop install behavior moved to `tts install-desktop`
- Plugin uses `uv run` in dev mode for working tree source exercise

## [0.1.0] - 2026-02-25

### Added

- Multi-provider TTS engine extracted from langlearn-tts
- ElevenLabs, AWS Polly, and OpenAI TTS providers
- CLI commands: synthesize, batch, pair, pair-batch, doctor, install, serve
- MCP server with synthesize, batch, pair, and pair-batch tools
- Ephemeral output mode (`.tts/` directory in cwd) for transient audio
- Claude Code plugin shell: plugin.json, hooks, /voice and /say commands
- Auto-detection: ElevenLabs > Polly (based on available API keys)
- GitHub Actions CI: lint and test workflows
