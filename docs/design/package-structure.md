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
| `daemon` | `voxd` | The daemon, the providers, synthesis orchestration (`tts_client`), the quip cache, playback, speech normalization, the music Programs, the workers, the call |
| `mcp` | `vox mcp` | The FastMCP server and its tools |
| `cli` | `vox` | The typer commands and `commands/` |
| `setup` | `vox enable`, `vox doctor`, `vox daemon install` | Enablement, `vox doctor`, the desktop entry, the vendored guide, the service installer (`service/`) |
| `plugins/claude_code` | `vox hook` | The Claude Code adapter: hook handlers, CLAUDE.md and permission edits, `settings.json` editors, the vibe nudge |
| `panel` | `vox-panel` | The Lux control panel applet |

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

For example `mcp_application` may import `mcp_domain`, `mcp_application`,
`setup_domain`, `setup_application`, `core_domain` and `core_application`
(`client` has no domain or application cell, so none of it); it may not import `mcp_adapters` or
anything in `daemon`, `cli` or a plugin.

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
- **No layer imports `testing`.** Vox has no `punt_vox.testing` package today;
  the policy declares the rule so one added later starts out isolated.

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
| `settings_problems` | `core` | `config`, `config_file`, `frontmatter`, `main_checkout_config` and `tracked_config` report through it |
| `enablement_state`, `enablement_status` | `core` | `config` reads the enablement marker to gate itself |
| `gitignore_entry` | `core` | `local_state_ignore` and `personal_target_guard`, both `core`, write ignore lines |
| `hook_log_context`, `hook_envelope` | `core` | `logging_config` stamps the hook context on every log line |
| `hook_context_event`, `hook_context_projection`, `hook_session_id` | `core` | The hook-context wire types: voxd stores them, the hook client sends them |
| `lux_common` (package) | `core` | Both voxd's music player and `vox-panel` open the lux connection through it |
| `audible_notify`, `provider_proposal`, `resolve` | `setup`, `setup`, `core` | No module imports them; PR 1 deletes them and their tests |

`providers/elevenlabs_stt.py` imports `punt_vox.voxd.conversation_mode`
today, the only import of `voxd` from outside it. Providers move into
`daemon` with voxd (only voxd uses them), so that import becomes
`daemon -> daemon` and breaks nothing.

### The cells

Counts from the CSV:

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
| `daemon_entry` | 10 | `setup_application` | 17 |
| `panel_adapters` | 26 | `setup_adapters` | 50 |
| `plugins_claude_code_domain` | 7 | `plugins_claude_code_adapters` | 12 |
| `plugins_claude_code_entry` | 3 | | |

`client_entry` is `punt_vox/__init__.py`, the library API (`VoxClient`,
`VoxClientSync`, the voxd errors, the Program wire types). It stays at the
package root: PL-PA-1 requires the library import, and it is the public API,
not a re-export kept for old callers.

## Imports that break the rule today

A script kept out of the repository (`.tmp/pl786/grid.py`, stdlib only) reads every module's imports on `origin/main`
(including `TYPE_CHECKING` blocks and literal `import_module` calls), places
the modules as the CSV does, and checks the table above. With the placements
above, two imports break it:

| From | To | Fix |
|------|----|-----|
| `enablement_wiring` (`setup_adapters`) | `claude_md` (`plugins_claude_code_adapters`) | PR 3: a plugin contract |
| `enablement_wiring` (`setup_adapters`) | `settings_registration` (`plugins_claude_code_adapters`) | PR 3: a plugin contract |

The fix is biff's: `setup/plugin_contract.py` declares an `Installer`
protocol (write, remove and check what one AI tool needs in a repo).
`plugins/claude_code/installer.py` implements it with `claude_md` and
`settings_registration`. `cli_entry` builds the registry and hands it to
enablement, both for `vox enable` and, through `vox mcp`'s start-up, for the
`mic:enablement` tool. Enablement looks the adapter up by name and never
imports it.

One more import is in the layers baseline today, and the plan removes it:
`types_programs/wire.py` (domain) imports `json`. PR 4 moves the decode into
the client adapter that receives the frame, so `JsonObject` takes an already
parsed mapping.

Three further defects the moves would otherwise carry:

- `types.py` defines `SynthesisRequest = AudioRequest` and
  `SynthesisResult = AudioResult`, aliases kept for old names. PR 1 points
  every caller (`core.py`, `normalize.py`, the five providers and their tests)
  at `AudioRequest` and `AudioResult` and deletes the aliases.
- `types_programs/__init__.py` re-exports its submodules' names (and
  `HealthStatus` from `types_health`). The core move points every
  `from punt_vox.types_programs import X` at the submodule that defines `X`,
  and `core/types/programs/__init__.py` keeps only its docstring.
- `punt_vox/__init__.py` imports `client`, and every module of every program
  loads it, voxd included: a `voxd` process therefore loads 38 `client` and
  `core` modules it does not use. This is outside what the layer gate sees
  (no voxd module imports the root package) and is the one row the
  entry-reach record keeps after the moves; see the open question below.

### What each program reaches after the moves

Following imports from each program's start module, with the placements
above:

| Program | Start module | Modules reached | Outside its components |
|---------|--------------|----------------:|-----------------------:|
| `vox` | `__main__` | 317 | 0 (no `daemon`) |
| `vox mcp` | `mcp/server` | 146 | 9 (`claude_md`, `settings_registration` and what they import; PR 3 removes them) |
| `vox hook` | `plugins/claude_code/hooks` | 99 | 0 |
| `voxd` | `daemon/daemon` | 547 | 0 (plus the root-package row above) |
| `vox-panel` | `panel/applet` | 114 | 0 |
| `import punt_vox` | `__init__` | 38 | 0 |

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
    tts_client.py       core.py
    quip_cache.py       cache.py
    flock_playback.py   playback.py (voxd/playback.py keeps daemon/playback.py)
    _audio.py
  mcp/
    server.py, lifecycle.py (mcp_lifecycle.py), X.py (server_X.py),
    synthesis_batch.py, plus the size-cap splits below
  cli/
    X.py (cli_X.py), commands/ (commands/)
  setup/
    enablement*.py, doctor*.py, desktop_*.py, vendored_*.py, ...
    service/            service/
    plugin_contract.py  (PR 3)
  plugins/
    claude_code/        hooks.py, hook_*.py, claude_md.py, nudge_hook.py,
                        permission_rules.py, settings_*.py, vibe_nudge.py,
                        installer.py (PR 3)
  panel/                panel/, unchanged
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

Three renames avoid a collision the move would create: `core.py` becomes
`daemon/tts_client.py` (its class is `TTSClient`, and `punt_vox.core` becomes
the component), `cache.py` becomes `daemon/quip_cache.py` (voxd already has
`synthesis_cache`), and `playback.py` becomes `daemon/flock_playback.py`
(voxd already has `playback.py`).

`commands/` moves into `cli`, not `daemon`. In biff, `commands/` holds the
operations biffd runs. In vox it holds the CLI's own command objects (voice
call, worker, voice, model); voxd's operations are its handlers in
`daemon/`. The importer graph agrees: only `cli` modules import `commands`.

## Migration

Each step is one pull request. A move PR moves files with `git mv`, changes
every importer in `src/` and `tests/` in the same PR, and adds no alias, no
re-export and no module left behind to forward imports. Nothing in this plan
keeps an old import path working.

Every move PR also:

- Rewrites the moved modules' prefixes in `[tool.oo-ratchet.layers.*]`; the
  layer of each module is unchanged, so `tests/layer_map.json` is regenerated
  with the new names and the same layers.
- Changes the string module names that no import statement shows, found with
  `grep -rn '"punt_vox\.' src tests`: `mcp_lifecycle`'s
  `import_module("punt_vox.server")`, `hook_context_relay`'s
  `-m punt_vox.hook_context_relay`, `playback`'s `-m punt_vox.playback`,
  `voxd/workers/tmux.py`'s `punt_vox.voxd.workers.bootstrap`, and every
  `mock.patch("punt_vox....")` target in the tests.
- Records the moved paths in the OO and coupling baselines with
  `oo-ratchet oo rebaseline src/punt_vox/ --file <new path> --reason "move-only (PL-786)"`
  for each moved file, and checks `coupling-baseline.json`; no metric value
  changes.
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
| `voxd` | `[project.scripts]` `punt_vox.voxd.daemon:entrypoint` | PR 7 changes it to `punt_vox.daemon.daemon:entrypoint` in the same commit as the move |
| `vox-panel` | `[project.scripts]` `punt_vox.panel.applet:app` | Unchanged; `panel/` does not move |
| `vox mcp` | `plugin/.claude-plugin/plugin.json` runs `vox mcp` | Unchanged; the plugin calls the `vox` binary, and PR 10 changes `mcp_lifecycle`'s `import_module` string |
| `vox hook <event>` | `plugin/hooks/*.sh` run `vox hook` | Unchanged; the scripts name `src/punt_vox/hooks.py` only in comments, which PR 9 updates |
| `python -m punt_vox` | `__main__.py` | Unchanged |
| launchd / systemd units | `service/voxd_plist.py`, `service/systemd_unit.py` | No `punt_vox.` module string appears in `service/`, so the units name an executable, not a module path; PR 7 confirms the installed unit starts the moved daemon with `vox daemon install` and `vox doctor` |

`plugin/` never imports Python, so no move PR changes a file under `plugin/`
except PR 9's comments. `scripts/check-plugin-surface.sh` stays green.

### The pull requests

`make check-layers` counts the entries in
`.punt-labs/oo-ratchet/layers-baseline.json`. It is 1 on `main` today.

| PR | Moves or changes | Component | Layers count after |
|----|------------------|-----------|-------------------:|
| 1 | Delete `audible_notify`, `provider_proposal`, `resolve` and their tests; delete the `SynthesisRequest`/`SynthesisResult` aliases | none moved | 1 |
| 2 | The policy: component x ring `[tool.oo-ratchet.layers.*]` tables with today's module names as prefixes; `tests/test_layer_policy.py`; `tests/layer_map.json`; the `layers-policy-change` label route | none moved | 3 |
| 3 | `setup/plugin_contract.py` (`Installer`), the Claude Code installer, the registry `cli_entry` fills | none moved | 1 |
| 4 | `JsonObject` takes a parsed mapping; the decode moves to the client adapter | none moved | 0 |
| 5 | `types*.py`, `types_programs/`, `config*`, `paths`, `dirs`, `atomic_file`, `logging_*`, `log_sanitize`, `frontmatter*`, `lux_common/` and every other CSV `core` row into `core/` | `core` | 0 |
| 6 | `client.py`, `client_*.py` (but `client_errors`), `daemon_control` into `client/` | `client` | 0 |
| 7 | `voxd/`, `providers/`, `core.py`, `cache.py`, `playback.py`, `_audio.py`, the speech and currency modules, `normalize`, `process_env` and every other CSV `daemon` row into `daemon/`; the `voxd` script target | `daemon` | 0 |
| 8 | `enablement*`, `doctor*`, `desktop_*`, `vendored_*`, `service/` and the rest of `setup` into `setup/` | `setup` | 0 |
| 9 | `hooks.py`, `hook_*.py`, `nudge_hook`, `claude_md`, `permission_rules`, `settings_*`, `vibe_nudge`, `host_link`, `vox_owned` and the other CSV `plugins_claude_code` rows into `plugins/claude_code/` | `plugins/claude_code` | 0 |
| 10 | `server.py`, `server_*.py`, `mcp_lifecycle`, `synthesis_batch`, `vibe_command`, `vibe_ports` and the other CSV `mcp` rows into `mcp/`, with the size-cap splits | `mcp` | 0 |
| 11 | `cli_*.py`, `commands/` into `cli/` | `cli` | 0 |
| 12 | `tests/entry_reach.json` and its test; the CSV-equality test pointed at the target paths; `rings.toml` | none moved | 0 |

`panel` needs no move: `panel/` is already its directory, and `lux_common/`
moves with `core` in PR 5.

PR 2 lands alone because it rewrites the policy: the new rules turn the two
`enablement_wiring` imports into violations the flat rings allowed, so the
baseline grows from 1 to 3 under `--allow-config-change`. Vox has no route for
that flag today (`tests/test_ratchet_workflow.py` asserts the main-branch step
never passes it), so PR 2 also brings biff's: `tools/layers_allowance.py`, the
`layers-policy-change` pull-request label, and the matching test changes. The
move PRs 5 to 11 rewrite prefixes but move no module to another layer, so they
need the same label only if the gate reads a prefix rename as a policy change;
PR 5, the first, finds out and the rest follow it.

Order: PRs 1 to 4 make the code obey the rules before anything moves, so every
move PR keeps the count at 0 and a regression in a move shows as a new
violation. `core` moves first because every other component imports it;
`client` next because `mcp`, `cli`, `plugins` and `panel` import it. `daemon`
then moves alone, which is the largest PR (475 modules) but only renames
imports inside itself and its tests. `setup` precedes `plugins/claude_code`,
`mcp` and `cli`, which import it.

### Size-cap splits in the mcp move

`oo-ratchet design list` reports three `size-cap` findings, all in `mcp`:

| Symbol | Finding | Split in PR 10 |
|--------|---------|----------------|
| `server.py:unmute` | 12 parameters > 5 | `mcp/unmute_tool.py`: an `UnmuteTool` with `dispatch(args: UnmuteArgs)`, `UnmuteArgs` a frozen dataclass |
| `server_audio_tools.py:RecTool.dispatch` | 12 parameters > 5 | `mcp/rec_tool.py`: `dispatch(args: RecArgs)` (`RecArgs` exists); `mcp/session_defaults.py` takes the `SessionDefaults` protocol |
| `server_music_tool.py:MusicTool.dispatch` | 9 parameters > 5 | `mcp/music_tool.py`: `dispatch(args: MusicArgs)` (`MusicArgs` exists) |

`server.py` (658 lines) also splits by what it holds: `mcp/session_config.py`
(`SessionConfig`), `mcp/config_dir.py` (finding the writable config
directory), `mcp/unmute_tool.py`, `mcp/vibe_tool.py` and `mcp/server.py` (the
FastMCP app, tool registration, `run_server`).

FastMCP builds each tool's input schema from the registered function's
signature, so the registered functions keep the tools' flat argument lists
for the agent. PR 10 starts with a test that pins the `tools/list` input
schema of `unmute`, `rec` and `music` on `main`; the split must leave that
test unchanged. The registered function then only builds the args object and
calls `dispatch`.

## How it is enforced

PR 2 replaces the four flat rings in `pyproject.toml` with one table per
cell, in biff's format:

```toml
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
```

A layer's `imports` names only cells that exist; `client` has modules only
in `adapters` and `entry`, so an application layer names no `client` layer.

The tables PR 2 writes, one per non-empty cell (23):
`core_domain`, `core_application`, `core_adapters`, `client_adapters`,
`client_entry`, `daemon_domain`, `daemon_application`, `daemon_adapters`,
`daemon_entry`, `mcp_domain`, `mcp_application`, `mcp_entry`, `cli_domain`,
`cli_application`, `cli_adapters`, `cli_entry`, `setup_domain`,
`setup_application`, `setup_adapters`, `plugins_claude_code_domain`,
`plugins_claude_code_adapters`, `plugins_claude_code_entry`,
`panel_adapters`. Prefixes are exact module or package names, never globs (the
flat policy's `cli_*` and `types*` globs go), and a module belongs to the
layer with the longest matching prefix. Each move PR rewrites the prefixes to
the module's new name; after PR 11 most components need one package prefix per
cell plus the exceptions.

`tests/test_layer_policy.py` (PR 2) pins the policy itself:

- Each layer's `imports` equals what `MAY_IMPORT` (the component table above)
  and the ring order derive from the layer name (`derive_imports`).
- Nothing imports `testing`; only `daemon_*` imports `daemon_*`; `daemon_*`
  imports only `daemon_*` and `core_*`; `core_*` imports only `core_*`.
- `docs/design/package-structure.csv` lists every module once, and each row's
  component and ring match the module's layer in `pyproject.toml`.
- `tests/layer_map.json` records the layer of every module.
  `test_every_module_keeps_its_layer` fails on a module whose layer changed or
  that the file does not list, so a new module or a layer move is a reviewed
  edit of that file.
- A prefix that names no module fails, so a typo or a dead layer cannot pass.
- Every `plugins/<tool>/` package has its own layers.

`tests/test_entry_reach.py` (PR 12) follows imports, literal
`import_module` calls and parent packages from each program's start module
(`vox`, `vox mcp`, `vox hook`, `voxd`, `vox-panel`, `import punt_vox`) and
asserts the exact list of reached modules that lie outside the components the
program may use, recorded in `tests/entry_reach.json`. Growth and shrinkage
both show as an edit of that file. The target is an empty list for each; the
existing `tests/test_client_import_weight.py` stays as the runtime check that
the client import stays light.

`make check-layers`, `make check-design` and the goal check keep running in
`make check` and CI as today.

## Open question

`voxd` loads `punt_vox/__init__.py`, and with it `client`, because every
`punt_vox.daemon.*` import runs the root package first.

Recommendation: keep the library API in the root `__init__.py`, as PL-PA-1
requires, and record the `voxd` row for those 38 `client` and `core` modules
in `tests/entry_reach.json` as the one known entry. The root `__init__.py` is
the package's one facade (PY-DP-10); it exists for library callers, not to keep
an old path alive, and the plan adds no other module that re-exports.

The alternative empties the root `__init__.py` to `__version__` and its
docstring and makes callers import `punt_vox.client.vox_client` directly.
That changes the public import path `from punt_vox import VoxClient`, which no
repository in the workspace outside vox uses (searched 2026-12-19), but which
a PyPI user of `punt-vox` may. It is a ruling on the public API, so it is the
operator's.
