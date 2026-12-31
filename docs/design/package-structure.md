# Vox Package Structure

Status: proposed (PL-786). The model is biff's
(`biff/docs/design/package-structure.md`, DES-088 and DES-112): one component
per program, four rings inside each, and a layer gate that reads imports.

This document says where code goes in `src/punt_vox/`, which layers may import
which, which imports break that rule today, and the move-only pull requests
that take vox from 836 modules in a flat root to the target tree.
`docs/design/package-structure.csv` places every module.

## The rule

Every module belongs to one cell of a grid with two axes.

**Component**: which program the code belongs to.

| Component | Program | Holds |
|-----------|---------|-------|
| `core` | every program | Data types (`core/types/`), configuration, paths and directories, atomic files, logging, front matter, the keys file, the hook-context wire types, the lux connection |
| `client` | every front end | The voxd client: `VoxClient`, `VoxClientSync`, the transport, the gateways, the short control request |
| `daemon` | `voxd` | The daemon, the providers, synthesis orchestration (`tts_client`), the quip cache, speech normalization, the music Programs, the workers, the call |
| `mcp` | `vox mcp` | The FastMCP server and its tools |
| `cli` | `vox` | The typer commands and `commands/` |
| `setup` | `vox enable`, `vox doctor`, `vox daemon install` | Enablement, `vox doctor`, the desktop entry, the vendored guide, the service installer (`service/`) |
| `plugins/claude_code` | `vox hook` | The Claude Code adapter: hook handlers, CLAUDE.md and permission edits, `settings.json` editors, the vibe nudge |
| `panel` | `vox-panel` | The Lux control panel applet |

`testing` is one more layer with no rings: test helpers that ship in the
package. It holds `testing/app_factory.py` (today `voxd/app_factory.py`): no
module in `src/` imports it, and seven test files build the voxd app with it.

**Ring**, from the inside out: `domain`, `application`, `adapters`, `entry`.
Each module keeps the ring it has in today's `[tool.oo-ratchet.layers]`; this
plan changes components and directories, not rings.

A cell is a layer named `<component>_<ring>`. Only cells that hold modules
exist. `plugins/claude_code` is one layer per ring, `plugins_claude_code_<ring>`.

**A layer may import the layers of the components it may use, at its own ring
or inside it.**

| Component | May import |
|-----------|------------|
| `core` | `core` |
| `client` | `client`, `core` |
| `daemon` | `daemon`, `core` |
| `mcp` | `mcp`, `setup`, `client`, `core` |
| `setup` | `setup`, `client`, `core` |
| `cli` | `cli`, `setup`, `client`, `core` |
| `plugins_claude_code` | `plugins_claude_code`, `setup`, `client`, `core` |
| `panel` | `panel`, `client`, `core` |
| `testing` | every layer |

For example `mcp_application` may import `mcp_domain`, `mcp_application`,
`setup_domain`, `setup_application`, `core_domain` and `core_application`
(`client` has no domain or application cell); it may not import
`mcp_adapters` or anything in `daemon`, `cli` or a plugin.

Four rules sit on top of the table:

- **Nothing imports `daemon` but `daemon`.** `mcp`, `cli` and
  `plugins/claude_code` reach voxd only through `client`, so `vox`, `vox mcp`
  and `vox hook` never load a provider SDK, the playback queue or the cache.
- **`core` imports nothing outside `core`.** It is the one component every
  program loads, so whatever it imports every program carries.
- **`cli_entry` may also import `mcp`, `plugins_claude_code` and `panel`.**
  `vox mcp`, `vox hook` and `vox panel` are `vox` subcommands, and `cli_entry`
  fills the plugin registry (below). Nothing else imports a plugin, so a
  future second plugin cannot import the first.
- **No layer imports `testing`.** `testing` may import every layer. The rule
  binds existing code: `app_factory` moves into `testing` in PR 2's policy and
  into `testing/` in PR 6, and no `src` module imports it today.

`mcp` may import `setup`, which biff does not allow. The reason is
`mic:enablement`: the MCP tool runs the same enablement code as `vox enable`,
in the MCP process, against the caller's checkout. Enablement writes files in
the repo, so routing it through voxd (which may run on another host) would be
wrong. In biff, enablement has no MCP tool.

### Placements that are judgements

The proposed grouping in PL-786 placed most modules. The importer graph on
`origin/main` placed the rest: a module only one program imports joins that
program's component, and a module two programs import joins `core`. These
placements differ from the proposed grouping or needed a reason:

| Module | Component | Reason |
|--------|-----------|--------|
| `synthesis_batch` | `mcp` | Only the `unmute` and `rec new` tools validate segment batches |
| `daemon_control` | `client` | A short-lived voxd control request built on `client_transport` |
| `client_errors` | `core` | `cascade`, `install_incomplete` and `synthesis_batch` raise and catch the voxd errors; they are wire types, not client code |
| `keys` | `core` | `voxd.config` and `setup` both read the keys file |
| `settings_problems` | `core` | `config`, `frontmatter`, `main_checkout_config` and `tracked_config` report through it |
| `enablement_state`, `enablement_status` | `core` | `config` reads the enablement marker to gate itself |
| `gitignore_entry` | `core` | `local_state_ignore` and `personal_target_guard`, both `core`, write ignore lines |
| `hook_log_context`, `hook_envelope` | `core` | `logging_config` stamps the hook context on every log line |
| `hook_context_event`, `hook_context_projection`, `hook_session_id` | `core` | The hook-context wire types: voxd stores them, the hook client sends them |
| `lux_common` (package) | `core` | Both voxd's music player and `vox-panel` open the lux connection through it |
| `voxd.app_factory` | `testing` | No `src` module imports it; only tests build the voxd app with it |

### Dead modules

Four modules have no importer in `src/`. PR 1 deletes them with their tests;
the CSV marks their `target_path` as `deleted`. `git log -S` names the change
that removed each one's last importer:

| Module | Last importer removed by | Tests PR 1 deletes or edits |
|--------|--------------------------|-----------------------------|
| `audible_notify` | #803 (`c1a03758`) | `tests/test_audible_notify.py` |
| `provider_proposal` | #803 (`c1a03758`) | `tests/test_provider_proposal.py`; the `ProviderProposal` import at `tests/test_enablement.py:25` and its uses |
| `resolve` | #913 (`6789e2b5`) | `tests/test_resolve.py` |
| `playback` | #363 (`2f49e10e`) | `tests/test_playback.py`; `test_playback_worker_role` in `tests/test_logging_entrypoints.py` |

`playback.py` (the `flock`-serialized player) only spawns itself with
`python -m punt_vox.playback`; nothing starts that path since voxd took over
playback in `voxd/playback.py`. Deleting it also removes the rename to
`flock_playback.py` the first draft of this plan needed.

PR 1 also edits the documents that name the deleted modules: the pairing table
in `CLAUDE.md` (it lists `resolve.py` under Python core) and the module rows
for `resolve.py` and `playback.py` in `docs/architecture.tex`. `DESIGN.md` is
the ADR log and keeps its history unchanged.

`providers/elevenlabs_stt.py` also has no importer in `src/`, and it stays.
It is the ElevenLabs Scribe speech-to-text provider that the `roundtrip` tier
(`tests/roundtrip/backends.py`) uses to transcribe synthesized audio and
measure word error rate. It implements voxd's `conversation_mode.stt_provider`
protocol, which is why it imports `punt_vox.voxd`, the only import of `voxd`
from outside it today. Providers move into `daemon` with voxd (only voxd uses
them), so that import becomes `daemon -> daemon` and breaks nothing.

### The cells

Counts from the CSV, including the four deleted modules in their components:

| Cell | Modules | Cell | Modules |
|------|--------:|------|--------:|
| `core_domain` | 60 | `mcp_domain` | 4 |
| `core_application` | 5 | `mcp_application` | 3 |
| `core_adapters` | 48 | `mcp_entry` | 14 |
| `client_adapters` | 20 | `cli_domain` | 1 |
| `client_entry` | 1 | `cli_application` | 37 |
| `daemon_domain` | 135 | `cli_adapters` | 8 |
| `daemon_application` | 28 | `cli_entry` | 27 |
| `daemon_adapters` | 302 | `setup_domain` | 18 |
| `daemon_entry` | 9 | `setup_application` | 17 |
| `panel_adapters` | 26 | `setup_adapters` | 50 |
| `plugins_claude_code_domain` | 7 | `plugins_claude_code_adapters` | 12 |
| `plugins_claude_code_entry` | 3 | `testing` | 1 |

`client_entry` is `punt_vox/__init__.py`, the library API (`VoxClient`,
`VoxClientSync`, the voxd errors, the Program wire types). It stays at the
package root: PL-PA-1 requires the library import.

oo-ratchet places a module in a declared layer by a dotted prefix, and the
root package has no dot, so no prefix can name it. The pyproject therefore
holds 23 tables, with no `client_entry` table. `tests/test_layer_policy.py`
gates the root in its place: it resolves every `punt_vox.*` import in
`punt_vox/__init__.py` and fails when one names a layer `client_entry` may
not import.

## Imports that break the rule today

A script kept out of the repository (`.tmp/pl786/grid.py`, stdlib only) reads
every module's imports on `origin/main` (including `TYPE_CHECKING` blocks and
literal `import_module` calls), places the modules as the CSV does, and checks
the table above. Two imports break it:

| From | To | Fix |
|------|----|-----|
| `enablement_wiring` (`setup_adapters`) | `claude_md` (`plugins_claude_code_adapters`) | PR 3: a plugin contract |
| `enablement_wiring` (`setup_adapters`) | `settings_registration` (`plugins_claude_code_adapters`) | PR 3: a plugin contract |

The fix is biff's: `plugin_contract.py` (setup, application ring) declares
an `Installer` protocol: the files one AI tool needs in a repo for a given
scope. `installer_registry.py` (setup, application ring) holds installers by
name and fails loudly on an unknown or duplicate name.
`claude_code_installer.py` (plugins_claude_code, adapters ring) implements
the protocol with `claude_md` and `settings_registration`.
`cli_installers.py` (cli, entry ring) builds the registry, and `cli_entry`
hands it to
enablement, both for `vox enable` and, through `vox mcp`'s start-up, for the
`mic:enablement` tool. Enablement looks the adapter up by name and never
imports it.

### The JSON codec stays with the values

One more row is in the layers baseline today: `types_programs/wire.py`
(domain) imports `json`, which oo-ratchet's `DomainIO.IO` list counts as IO.
This plan keeps that import and its one baseline row, and argues why.

`JsonObject` is the codec for the Program wire values. Its callers:

| Method | Callers | Their cell |
|--------|---------|------------|
| `parse` | `voxd/daemon_settings.py:62`, `voxd/programs/filesystem_store.py:292`, `voxd/programs/mpv/mpv_client.py:190` | `daemon_adapters` |
| `parse` | `voxd/programs/album_manifest.py:139` | `daemon_domain` |
| `pretty` | `voxd/programs/album_manifest.py:130` | `daemon_domain` |
| `compact` | `types_programs/mpv_event.py:84` | `core_domain` |
| `compact` | `music_faults.py:63` | `mcp_domain` |
| `literal` | `music_hint.py:67-93` | `mcp_domain` |
| `canonical`, `literal` | `hook_context_projection.py:47,106` | `core_domain` |

`wire.py` keeps `json` because converting between JSON text and a mapping is
pure: `json.dumps` and `json.loads` touch no file, socket, clock or process,
the same input always gives the same text, and a test needs no fake for them.
The `DomainIO` rule exists to keep IO out of the domain so it can be tested
without ports, and `json` breaks neither property.

The alternative is for each domain caller to return a mapping and its adapter
to encode it (for example `mpv_event`'s encoding moving into `mpv_client`).
That is possible, but it buys nothing the purity argument does not already
give. For scale only: if the domain callers kept serializing and imported a
codec adapter instead, `.tmp/pl786/codec_cascade.py` counts 37 modules that
would change ring (13 after `album_manifest`'s text methods move to
`album_manifest_file`). That count is the worst placement, not the cost of the
return-a-mapping alternative. So `wire.py` keeps `json`,
the baseline keeps that row with this section as its reason, and no other
domain module may add an IO import. Where the row lives as the policy changes:

- Today and after PR 1: in `layers-baseline.json` (1 row).
- From PR 2: not in the root gate. The per-cell tables are oo-ratchet's
  declared form, and `oo_ratchet/layers/module_violations.py` reports domain IO
  edges only for the fixed four-ring form ("declared layers have no domain").
  PR 2 drops the row, because a baseline row the gate no longer reports fails
  the gate.
- From PR 2 on: pinned by `tests/test_domain_io.py` (below), which asserts
  that this import is the only `domain-io` finding in the tree.

Three further defects the moves would otherwise carry:

- `types.py` defines `SynthesisRequest = AudioRequest` and
  `SynthesisResult = AudioResult`, aliases kept for old names. PR 1 points
  every caller (`core.py`, `normalize.py`, the five providers and their tests)
  at `AudioRequest` and `AudioResult` and deletes the aliases.
- `types_programs/__init__.py` forwards `HealthStatus`, which
  `types_health.py` defines. PR 4 points its callers at
  `core/types/health.py` and drops it from the package `__init__`.
- `voxd/programs/__init__.py` forwards seven names `types_programs` defines
  (`Format`, `PartRef`, `ProgramName`, `Reason`, `Mode`, `ProgramStatus`,
  `NowPlaying`). PR 6 drops them; `tests/programs/` imports them from
  `core.types.programs`.

### Package `__init__` files

The rule: a package `__init__.py` may be a facade, naming with `__all__` the
public names its own submodules define. It may not forward a name another
package defines.

| Package | Names it exports | Verdict |
|---------|------------------|---------|
| `punt_vox` (root) | `VoxClient`, `VoxClientSync`, the voxd errors, the Program wire types, `installed_version` | Facade (PL-PA-1, PY-DP-10): the package's own public API. Kept |
| `commands/` | `CommandResult`, `Ctx`, `model`, `provider`, `voice` from its submodules | Facade. Kept, moves to `cli/commands/` |
| `lux_common/` | `HubOutageLog`, `LiveScene`, `MenuEntry`, `LuxNotice`, `ScenePush` from its submodules | Facade. Kept, moves to `core/lux_common/` |
| `types_programs/` | Its submodules' wire types, plus `HealthStatus` from `types_health` | Facade for its own names; `HealthStatus` forwarded. PR 4 drops `HealthStatus` |
| `voxd/programs/` | `Part`, `PartStatus`, the playback policy names, plus seven `types_programs` names | Facade for its own names; the seven are forwarded. PR 6 drops them |
| `voxd/programs/mpv/` | `MpvClient`, the program player and supervisor from its submodules | Facade. Kept |
| `voxd/programs/creation/` | `AlbumRequest`, `AlbumTally`, `CreationStart`, `Creations`, `ATTEMPTS`, `PartAttempts` from its submodules | Facade. Kept |
| `voxd/voice_agent/` | `VoiceAgent`, `ClientTool`, `SessionOptions`, `ConvAIControl`, `ConvAIError`, `Conversation`, `EventTrace` from its submodules | Facade. Kept |
| `panel/` | `VoxPanelApplet` from `panel.applet` | Facade. Kept |

Every new package the moves create (`core/`, `core/types/`, `client/`,
`daemon/`, `daemon/speech/`, `mcp/`, `cli/`, `setup/`, `plugins/`,
`plugins/claude_code/`, `testing/`) gets an `__init__.py` with a one-line
docstring, `__all__: list[str] = []` and no imports, and a layer prefix: the
component's innermost cell (`core_domain`, `client_adapters`,
`daemon_domain`, `mcp_domain`, `cli_domain`, `setup_domain`,
`plugins_claude_code_domain`, `testing`). An `__init__` with no imports is
pure, so it belongs inside. Its prefix also catches a new submodule no table
names: it lands in that cell, and `test_every_module_keeps_its_layer` fails
until someone places it.

### What each program reaches after the moves

Following imports from each program's start module, with the placements
above:

| Program | Start module | Modules reached | Outside its components |
|---------|--------------|----------------:|-----------------------:|
| `vox` | `__main__` | 317 | 0 (no `daemon`) |
| `vox mcp` | `mcp/lifecycle` (loads `mcp/server`) | 146 | 9 (`claude_md`, `settings_registration` and what they import; PR 3 removes them) |
| `vox hook` | `plugins/claude_code/hooks` | 99 | 0 |
| `voxd` | `daemon/daemon` | 547 | 0 (plus the root-package row below) |
| `vox-panel` | `panel/applet` | 114 | 0 |
| `import punt_vox` | `__init__` | 38 | 0 |

As in biff, the `vox mcp` and `vox hook` rows cover only those programs' own
import graphs. Both actually start at `__main__`, since they are `vox`
subcommands, so their processes load what `vox` loads; the rows show what the
server and the hooks themselves pull in.

`punt_vox/__init__.py` imports `client`, and every module of every program
loads it, voxd included: a `voxd` process therefore loads 38 `client` and
`core` modules it does not use. The layer gate does not see this (no voxd
module imports the root package); see the open question at the end.

## Target tree

```text
src/punt_vox/
  __init__.py           library API (client_entry), unchanged
  __main__.py           vox: the typer app (cli_entry), unchanged
  py.typed
  assets/               package data, unchanged (importlib.resources)
  core/
    types/              types.py -> provider_protocols.py; types_X.py -> X.py
      programs/         types_programs/ (the Program wire values)
    lux_common/         lux_common/
    config.py, config_*.py, paths.py, dirs.py, atomic_file.py,
    logging_*.py, frontmatter*.py, keys.py, client_errors.py, ...
  client/
    vox_client.py       client.py
    sync.py, transport.py, gateway.py, ...   client_X.py -> X.py
    daemon_control.py
  daemon/               voxd/ (every subpackage keeps its name)
    programs/           voxd/programs/ (the Program domain)
    providers/          providers/
    speech/             _speech_*.py, _currency_*.py, _code_currency.py,
                        _inline_code.py, _link_labels.py,
                        _markdown_offsets.py, normalize.py
    tts_client.py       core.py (renamed in PR 1)
    quip_cache.py       cache.py
    _audio.py
  mcp/
    server.py, lifecycle.py (mcp_lifecycle.py), X.py (server_X.py),
    synthesis_batch.py, plus the size-cap splits below
  cli/
    X.py (cli_X.py), commands/ (commands/)
  setup/
    enablement*.py, doctor*.py, desktop_*.py, vendored_*.py, ...
    service/            service/
    plugin_contract.py, installer_registry.py (PR 3)
  plugins/
    claude_code/        hooks.py, hook_*.py, claude_md.py, nudge_hook.py,
                        permission_rules.py, settings_*.py, vibe_nudge.py,
                        installer.py (claude_code_installer.py, PR 3)
  panel/                panel/, unchanged
  testing/
    app_factory.py      voxd/app_factory.py
```

The CSV's `target_path` column is the exact path for every module.

**The `programs` collision.** Today `types_programs/` (the Program wire
values every client parses) and `voxd/programs/` (the Program domain voxd
runs) share a name. They become `core/types/programs/` and
`daemon/programs/`: the component in the import path says which one a module
means (`punt_vox.core.types.programs.status` against
`punt_vox.daemon.programs.player`), and the layer prefixes never overlap.
Both already mean "Program" (the audio Program), so a different word for
either would be less accurate, not more.

**No package may shadow a module.** A package and a module of the same name
cannot both be imported: once `src/punt_vox/core/` exists,
`import punt_vox.core` finds the package, and `TTSClient` in `core.py` can no
longer be imported. The rule: no commit creates a package whose name a module
in the same directory still uses. Two names collide:

- `core.py` against the `core/` package. PR 1 renames `core.py` to
  `tts_client.py` (its class is `TTSClient`), in place at the root, three PRs
  before PR 4 creates `core/`. PR 6 moves `tts_client.py` into `daemon/`.
- `client.py` against the `client/` package. PR 5 creates `client/` and moves
  `client.py` to `client/vox_client.py` in the same commit (`git mv` removes
  the module as it creates the directory), so no commit holds both.

`cache.py` becomes `daemon/quip_cache.py`, because voxd already has
`synthesis_cache` and "cache" alone does not say which.

`commands/` moves into `cli`, not `daemon`. In biff, `commands/` holds the
operations biffd runs. In vox it holds the CLI's own command objects (voice
call, worker, voice, model); voxd's operations are its handlers in
`daemon/`. The importer graph agrees: only `cli` modules import `commands`.

## Migration

The plan proceeds with the three recommendations this document makes: `json`
stays in the domain ring, `mcp` may import `setup`, and the root
`__init__.py` keeps the library API (option 1 below).

Each step is one pull request. A move PR moves files with `git mv`, changes
every importer in `src/`, `tests/`, `scripts/`, `tools/` and
`docs/api-reference/` in the same PR, and adds no alias, no re-export and no
module left behind to forward imports. Nothing in this plan keeps an old
import path working. On `origin/main` five files outside `src/` and `tests/`
name modules the plan moves or deletes: `scripts/smoke-published.sh` (which
also uses the `SynthesisRequest` alias PR 1 deletes),
`scripts/pcm_flush_demo.py`, `scripts/smoke-voice-agent.py`,
`tools/check_python_docs.py` and `docs/api-reference/index.md`. Each move PR
finds its own with
`grep -rn -E 'punt_vox[./]<moved module>' scripts tools docs/api-reference`
and runs `tools/verify_call.py --help` and the strict API-docs build, if one
is wired, before it merges.

### Every move PR

- Rewrites the moved modules' prefixes in `[tool.oo-ratchet.layers.*]`; the
  layer of each module is unchanged, so `tests/layer_map.json` is regenerated
  with the new names and the same layers. No label is needed (see "Prefix
  renames need no label" below).
- Changes the string module names that no import statement shows, found with
  `grep -rn '"punt_vox\.' src tests`: `mcp_lifecycle`'s
  `import_module("punt_vox.server")`, `hook_context_relay`'s
  `-m punt_vox.hook_context_relay`, `voxd/workers/tmux.py`'s
  `punt_vox.voxd.workers.bootstrap`, and every `mock.patch("punt_vox....")`
  target in the tests. Three strings in that grep name no module and must not
  be renamed: `"punt_vox.speech.settings"` and
  `"punt_vox.speech.key_resolver"` (keys in `cli_speech_command.py`) and
  `"punt_vox.voice_call.flags"` (a key in `commands/voice_call_group.py`).
- Re-keys every path-keyed ratchet baseline for the moved files, all three
  keyed by `src/punt_vox/...` paths today:

  ```text
  make update-oo
  uv run oo-ratchet coupling rebaseline src/punt_vox/ \
      --file <new path> [--file <new path> ...] \
      --base-ref origin/main --reason "move-only (PL-786)" --source <PR>
  uv run oo-ratchet suppressions rebaseline src/punt_vox/ \
      --reason "move-only (PL-786)" --source <PR>
  ```

  `suppressions rebaseline` has no `--file`; it resets the whole
  `suppression-baseline.json` (its `by_file` map is keyed by path), so the PR
  checks the `total` (62 today) is unchanged. `suppression-relax.json` is also
  keyed by path and is edited by hand for any moved file it names. The
  `--file` lists are generated from the CSV (`module` to `target_path` for the
  moved component), never typed: PR 6 moves 473 files (the 474 `daemon` rows
  minus the deleted `playback.py`). PR 2 adds a test that every key of the
  three baselines names a file that exists, so a stale key left by a move
  fails `make check`. `oo rebaseline --file` refuses a path that no longer
  exists, but `make update-oo` (`oo-ratchet oo update`) re-keys a move: in a
  trial move of `atomic_file.py` into `core/` it reported "files removed: 1",
  dropped the old key and added the new one. A moved file still has to pass
  `check-oo` first, so the new package's `__init__.py` carries
  `from __future__ import annotations`, and the PR's paydown (below) supplies
  the improvement `check-oo` requires. Touching a file can also expose a stale
  coupling row: `desktop_config.py` measures LCOM 0.48 on `main` against a
  recorded 0.267, so the PR that rewrites its import improves its cohesion
  rather than relaxing the row.
- Pays down one real finding inside the moved component (a
  `stateless-function-bag` or `split-cohesion` entry from
  `oo-ratchet design list`), so `check-oo` sees an improvement and the PR is
  not a bare rebaseline.
- Runs `make install`, `vox daemon restart` and `make test-e2e`, which drive
  the installed `vox`, `voxd` and `vox mcp` entry points.

### Entry points

| Entry point | Defined in | After the moves |
|-------------|------------|-----------------|
| `vox` | `[project.scripts]` `punt_vox.__main__:app` | Unchanged; `__main__.py` does not move |
| `voxd` | `[project.scripts]` `punt_vox.voxd.daemon:entrypoint` | PR 6 changes it to `punt_vox.daemon.daemon:entrypoint` in the same commit as the move |
| `vox-panel` | `[project.scripts]` `punt_vox.panel.applet:app` | Unchanged; `panel/` does not move |
| `vox mcp` | `plugin/.claude-plugin/plugin.json` runs `vox mcp` | Unchanged; the plugin calls the `vox` binary, and PR 9 changes `mcp_lifecycle`'s `import_module` string |
| `vox hook <event>` | `plugin/hooks/*.sh` run `vox hook` | Unchanged; the scripts name `src/punt_vox/hooks.py` only in comments, which PR 8 updates |
| `python -m punt_vox` | `__main__.py` | Unchanged |
| launchd / systemd units | `service/voxd_plist.py`, `service/systemd_unit.py` | No `punt_vox.` module string appears in `service/`, so the units name an executable, not a module path; PR 6 confirms the installed unit starts the moved daemon with `vox daemon install` and `vox doctor` |

`plugin/` never imports Python, so no move PR changes a file under `plugin/`
except PR 8's comments. `scripts/check-plugin-surface.sh` stays green.

### The pull requests

The layers count is the number of rows in
`.punt-labs/oo-ratchet/layers-baseline.json` for the root gate,
`make check-layers` (1 on `main` today). `[tool.oo-ratchet.goal.layers] allow`
in `pyproject.toml` and the `"layers"` entry of `ALLOWANCE_CEILING` in
`tests/test_ratchet_workflow.py:33` follow it in the same PR.

| PR | Moves or changes | Component | Layers count after | Goal `allow` and ceiling |
|----|------------------|-----------|-------------------:|-------------------------:|
| 1 | Delete the four dead modules, their tests and their doc rows; rename `core.py` to `tts_client.py`; delete the `SynthesisRequest`/`SynthesisResult` aliases | none moved | 1 | 1 |
| 2 | The policy: per-cell `[tool.oo-ratchet.layers.*]` tables with today's module names as prefixes, the `testing` layer, `[tool.oo-ratchet]` roots; `tests/test_layer_policy.py`; `tests/layer_map.json`; `rings.toml` and `make check-design-rings`; the `layers-policy-change` label route; rewrite `test_design_layer_boundaries` | none moved | 2 | raised 1 to 2 |
| 3 | `plugin_contract.py` (`Installer`), `installer_registry.py`, `claude_code_installer.py`, and `cli_installers.py`, which `cli_entry` uses to build the registry; each is created at the package root and moves with its component later | none moved | 0 | lowered to 0 |
| 4 | `types*.py`, `types_programs/`, `config*`, `paths`, `dirs`, `atomic_file`, `logging_*`, `log_sanitize`, `frontmatter*`, `lux_common/` and every other CSV `core` row into `core/`; drop the `HealthStatus` forward | `core` | 0 | 0 |
| 5 | `client.py`, `client_*.py` (but `client_errors`), `daemon_control` into `client/` | `client` | 0 | 0 |
| 6 | `voxd/`, `providers/`, `tts_client.py`, `cache.py`, `_audio.py`, the speech and currency modules, `normalize`, `process_env` and every other CSV `daemon` row into `daemon/`; `app_factory` into `testing/`; the `voxd` script target; drop the seven forwarded names | `daemon`, `testing` | 0 | 0 |
| 7 | `enablement*`, `doctor*`, `desktop_*`, `vendored_*`, `service/` and the rest of `setup` into `setup/` | `setup` | 0 | 0 |
| 8 | `hooks.py`, `hook_*.py`, `nudge_hook`, `claude_md`, `permission_rules`, `settings_*`, `vibe_nudge`, `host_link`, `vox_owned` and the other CSV `plugins_claude_code` rows into `plugins/claude_code/` | `plugins/claude_code` | 0 | 0 |
| 9 | `server.py`, `server_*.py`, `mcp_lifecycle`, `synthesis_batch`, `vibe_command`, `vibe_ports` and the other CSV `mcp` rows into `mcp/`, with the size-cap splits | `mcp` | 0 | 0 |
| 10 | `cli_*.py`, `commands/` into `cli/` | `cli` | 0 | 0 |
| 11 | `tests/entry_reach.json` and its test; the CSV-equality test pointed at the target paths | none moved | 0 | 0 |

`panel` needs no move: `panel/` is already its directory, and `lux_common/`
moves with `core` in PR 4.

**PR 2 lands alone** because it rewrites the policy. Under the new rules the
two `enablement_wiring` imports become violations the flat rings allowed, and
the `json` row leaves (declared layers report no domain IO), so the baseline
goes from 1 to 2 under `--allow-config-change`. The gate admits a new row only
for an import that exists at the base, was allowed by the base policy and is
forbidden by the new one; both rows qualify. Vox has no route for that flag
today (`tests/test_ratchet_workflow.py` asserts the main-branch step never
passes it), so PR 2 also brings biff's: `tools/layers_allowance.py`, the
`layers-policy-change` pull-request label, and the matching test changes.

PR 2 also changes three things in `tests/test_ratchet_workflow.py` and
`pyproject.toml`:

- `[tool.oo-ratchet.goal.layers] allow` and the `"layers"` ceiling at
  `tests/test_ratchet_workflow.py:33` rise from 1 to 2, in the same commit as
  the policy, as the ceiling comment there requires for an audited exception.
  PR 3 lowers both to 0 with the fix.
- `test_design_layer_boundaries` (line 206) reads the flat ring lists with
  `fnmatchcase`. PR 2 rewrites it to resolve a module's layer by the longest
  matching prefix across `[tool.oo-ratchet.layers.*].prefixes`, with cases
  such as `cli_music` to `cli_entry`, `client` to `client_adapters`,
  `client_errors` to `core_domain`, `tts_client` to `daemon_application`,
  `voxd.app_factory` to `testing`, and an undeclared name to none.
- The design goal. Under declared layers oo-ratchet's ring exemptions stop
  applying (`design/layers.py` `skips` returns false unless the form is
  ordered), so the gate-capable design count may change. PR 2 measures it with
  `make check-design` and `make check-goal` and sets
  `[tool.oo-ratchet.goal.design] allow` and its ceiling to the measured count.

**Order.** PRs 1 to 3 make the code obey the rules before anything moves, so
every move PR keeps the count at 0 and a regression in a move shows as a new
violation. `core` moves first because every other component imports it;
`client` next because `mcp`, `cli`, `plugins` and `panel` import it. `daemon`
then moves alone, the largest PR (473 files), which only renames imports
inside itself and its tests. `setup` precedes `plugins/claude_code`, `mcp`
and `cli`, which import it.

### Prefix renames need no label

A move PR renames prefixes and leaves every layer's `imports` unchanged. In
punt-oo-ratchet 0.11.1, `layers check --base-ref` treats a change as a policy
change in `EdgeCheck._against` (`oo_ratchet/core/application/edgeops.py`,
lines 130-167) on two counts: `scan.widened_over(config)`, a layer whose
permitted imports grew over the base's, and `scan.relabelled_over(config,
shared)`, a module present at both base and head (`shared_at(base,
scan.modules, ...)`) whose layer change loosens the base's. A moved module has
a new name, so it is not in `shared`, and its old name is gone; no `imports`
list grows. Neither count fires, so a move PR needs no
`--allow-config-change` and no label.

PR 2 adds a test that shows it: in a temporary git repository with a
two-layer table, commit a base, then `git mv` one module, rename its prefix,
leave `imports` unchanged, commit, and assert that
`oo-ratchet layers check --base-ref <base>` exits 0 without the flag. The same
test asserts the converse: moving a shared module to a layer with wider
imports fails without the flag.

### Size-cap splits in the mcp move

`oo-ratchet design list` reports three `size-cap` findings, all in `mcp`:

| Symbol | Finding | Split in PR 9 |
|--------|---------|----------------|
| `server.py:unmute` | 12 parameters > 5 | `mcp/unmute_tool.py`: an `UnmuteTool` with `dispatch(args: UnmuteArgs)`, `UnmuteArgs` a frozen dataclass |
| `server_audio_tools.py:RecTool.dispatch` | 12 parameters > 5 | `mcp/audio_tools.py`: `RecTool.dispatch(args: RecArgs)`; `RecTool` stays in that module, and the verbs on stored recordings are `RecStore` in `mcp/rec_store.py` |
| `server_music_tool.py:MusicTool.dispatch` | 9 parameters > 5 | `mcp/music_tool.py`: `ProgramTools` registers one tool per verb; `CreateArgs`, what `create` was asked to make, is in `mcp/music_create.py` |

`server.py` (658 lines) also splits by what it holds: `mcp/current_caller.py`
(`CurrentCaller`, the session making a call), `mcp/caller_settings.py`
(`CallerSettings`, what voxd holds for it), `mcp/unmute_tool.py`, `mcp/vibe_tool.py`,
`mcp/flat_tool.py` and `mcp/server.py` (the FastMCP app, tool registration,
`run_server`).

FastMCP builds each tool's input schema from the registered function's
signature, and the size-cap rule counts the parameters of every function, so
a flat twelve-parameter registered function would itself be a finding.
`FlatTool` (`mcp/flat_tool.py`) instead builds the registered function from
the args dataclass: one positional-or-keyword parameter per field, with its
type and default, named for the tool, and refusing a field it cannot
represent (`default_factory`, `init=False`). The agent still sees the flat
argument list. PR 9 starts with a test that pins the `tools/list`
description and input schema of `unmute`, `rec` and `music` as `main` served
them; the split leaves that test unchanged, and `tests/test_mcp_tool_errors.py`
pins that a validation error still names its tool.

## How it is enforced

PR 2 replaces the four flat rings in `pyproject.toml` with one table per
cell, in biff's format, and names the package once:

```toml
[tool.oo-ratchet]
namespace = "punt_vox"
roots = ["src/punt_vox"]

[tool.oo-ratchet.layers.daemon_domain]
prefixes = [
    "voxd.dedup",
    "voxd.programs.album_id",
    # ... every daemon_domain module, relative to punt_vox
]
imports = ["daemon_domain", "core_domain"]

[tool.oo-ratchet.layers.mcp_application]
prefixes = ["synthesis_batch", "vibe_command", "vibe_ports"]
imports = [
    "mcp_domain", "mcp_application",
    "setup_domain", "setup_application",
    "core_domain", "core_application",
]

[tool.oo-ratchet.layers.plugins_claude_code_adapters]
prefixes = [
    "claude_md",
    "hook_context_admission",
    # ... the other ten plugins_claude_code_adapters modules
]
imports = [
    "plugins_claude_code_domain", "plugins_claude_code_adapters",
    "setup_domain", "setup_application", "setup_adapters",
    "client_adapters",
    "core_domain", "core_application", "core_adapters",
]

[tool.oo-ratchet.layers.testing]
prefixes = ["voxd.app_factory"]
imports = [
    # every other layer
]
```

A layer's `imports` names only cells that exist; `client` has modules only
in `adapters` and `entry`, so an application layer names no `client` layer.

The tables PR 2 writes, one per non-empty cell (24):
`core_domain`, `core_application`, `core_adapters`, `client_adapters`,
`client_entry`, `daemon_domain`, `daemon_application`, `daemon_adapters`,
`daemon_entry`, `mcp_domain`, `mcp_application`, `mcp_entry`, `cli_domain`,
`cli_application`, `cli_adapters`, `cli_entry`, `setup_domain`,
`setup_application`, `setup_adapters`, `plugins_claude_code_domain`,
`plugins_claude_code_adapters`, `plugins_claude_code_entry`,
`panel_adapters`, `testing`. Prefixes are exact module or package names,
never globs (the flat policy's `cli_*` and `types*` globs go), and a module
belongs to the layer with the longest matching prefix. Each move PR rewrites
the prefixes to the module's new name; after PR 10 most components need one
package prefix per cell plus the exceptions.

`tests/test_layer_policy.py` (PR 2) pins the policy itself:

- Each layer's `imports` equals what `MAY_IMPORT` (the component table above)
  and the ring order derive from the layer name (`derive_imports`).
- Nothing imports `testing`; only `daemon_*` and `testing` import `daemon_*`;
  `daemon_*` imports only `daemon_*` and `core_*`; `core_*` imports only
  `core_*`.
- `docs/design/package-structure.csv` lists every module once, and each row's
  component and ring match the module's layer in `pyproject.toml`. A
  `testing` row is matched on its component only: `testing` is one layer with
  no rings, and the row's ring column is the ring `rings.toml` gives the module
  (`entry` for `app_factory`), used by the rings view and nothing else.
- `tests/layer_map.json` records the layer of every module.
  `test_every_module_keeps_its_layer` fails on a module whose layer changed or
  that the file does not list, so a new module or a layer move is a reviewed
  edit of that file.
- A prefix that names no module fails, so a typo or a dead layer cannot pass.
- Every `plugins/<tool>/` package has its own layers.
- Prefix renames need no label (above).
- Every key in the oo, coupling and suppression baselines names an existing
  file.

### What the declared form stops checking, and `rings.toml`

oo-ratchet has two forms of layer table. The fixed four-ring form (today's
`entry`, `adapters`, `application`, `domain` lists) is "ordered": the tool
knows which layer is the domain and which is the entry. The declared form
(per-cell tables with `prefixes` and `imports`, what PR 2 writes) is not.
From the 0.11.1 source:

| Check | Fixed four-ring form | Declared per-cell form |
|-------|----------------------|------------------------|
| `layer-import` (design) and refused imports (layers gate) | Yes | Yes: `_dependencies` and `refused` run for every layer |
| `domain-io` (design) and domain IO edges (layers gate) | Yes | No: `_shape` and `ModuleViolations.of` require a layer named `domain` and the ordered form |
| `thick-entry` (design) | Yes | No: `_outer` requires a layer named `entry` and the ordered form |
| Ring exemptions (stateless codecs in `adapters`, concrete imports in `entry`) | Yes | No: `skips` returns false |

So under PR 2's tables `layer-import` findings still fire, and `domain-io`
and `thick-entry` do not. Two things keep them:

- `.punt-labs/oo-ratchet/rings.toml` (PR 2) lists the modules of each ring
  across components: the same four rings without the component axis, in the
  fixed form. `make design-rings` runs `oo-ratchet design list` with it, as
  biff's does, and shows `domain-io` and `thick-entry` findings. PR 2 also
  adds `make check-design-rings`, which runs
  `oo-ratchet design check src/punt_vox --layers .punt-labs/oo-ratchet/rings.toml`
  against the base in `make check`. `design check` gates `thick-entry` (its
  gate-capable rules are layer-import, size-cap, thick-entry,
  unlayered-module and stateless-single-method), but not `domain-io`. So PR 2
  adds `tests/test_domain_io.py`, which runs
  `oo-ratchet design list --layers .punt-labs/oo-ratchet/rings.toml --json`
  and asserts the `domain-io` findings are exactly `types_programs/wire.py:
  json` (its path updated by PR 4). A new IO import in a domain module fails
  that test during the moves. A test keeps `rings.toml` equal to the CSV's
  ring column.
- Vox does not add biff's per-component four-ring tables (biff's migration
  step 7). `oo-ratchet layers check` reads only the repository-wide
  `layers-baseline.json` (`core/adapters/statefiles.py`; the command has no
  baseline option), so a per-component run of `core` could not hold the
  `json` row apart from the root gate. The two PR 2 gates already cover what
  those tables would add: `make check-design-rings` gates `thick-entry`, and
  `tests/test_domain_io.py` gates `domain-io`. Both stay permanent.

`tests/test_entry_reach.py` (PR 11) follows imports, literal
`import_module` calls and parent packages from each program's start module and
asserts the exact list of reached modules that lie outside the components the
program may use, recorded in `tests/entry_reach.json`. The programs are listed
in `PROGRAMS` in `tools/layer_policy.py`: `vox` (`__main__`), `vox mcp`
(`mcp.lifecycle`), `vox hook`, `python -m` the hook-context relay, `voxd`,
`python -m` the worker bootstrap, `vox-panel`, and `import punt_vox`. A test
checks that every `[project.scripts]` entry and every literal `-m punt_vox…`
target in `src` is one of them. Growth and shrinkage both show as an edit of
that file. The target is an empty list for each, except the two daemon
programs (`voxd` and the worker bootstrap), which carry the root package and
the `client` modules it loads (below); the existing
`tests/test_client_import_weight.py` stays as the runtime check that the
client import stays light.

`make check-layers`, `make check-design` and the goal check keep running in
`make check` and CI as today.

## Open question

`voxd` loads `punt_vox/__init__.py`, and with it `client`, because every
`punt_vox.daemon.*` import runs the root package first. Four ways to handle
it:

1. **Keep the library API in the root `__init__.py`** and record the `voxd`
   row for those 38 `client` and `core` modules in `tests/entry_reach.json`
   as the one known entry. PL-PA-1 requires the library import, and the root
   `__init__` is a facade for the package's own names.
2. **Empty the root `__init__.py`** to `__version__` and its docstring, and
   make callers import `punt_vox.client.vox_client` directly. This changes the
   public import path `from punt_vox import VoxClient`.
3. **A namespace package with no root `__init__.py`** (biff's choice). Nothing
   runs on `import punt_vox.daemon.x`, so voxd loads only what it imports. It
   removes `from punt_vox import VoxClient` too, and `__version__` moves to a
   module.
4. **A lazy `__getattr__` in the root `__init__.py`** (PEP 562). The facade
   keeps `from punt_vox import VoxClient`, but the import runs only when a
   caller asks for the name, so voxd never loads `client`. Type checkers need
   the names under `TYPE_CHECKING` as well, and `__all__` stays.

Recommendation: option 1. Options 2 and 3 change the public import path,
which no repository in the workspace outside vox uses (searched 2026-12-19)
but which a PyPI user of `punt-vox` may; that is a ruling on the public API,
so it is the operator's. Option 4 keeps the path but makes the package's
first import depend on module-level `__getattr__` for 38 modules of load time
in one process. If that load time matters, option 4 is the change to make.
