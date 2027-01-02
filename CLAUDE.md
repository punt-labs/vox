# Vox

Part of [Punt Labs](https://github.com/punt-labs). This repo must be checked out inside the `punt-labs/` workspace meta-repo so that org-wide configuration loads via Claude Code's ancestor directory walk:

- **`punt-labs/CLAUDE.md`** — org workflow, delegation model, Linear issue tracking, tool configuration
- **`.claude/rules/python-*.md`** — the canonical Python OO coding rules, scoped via `paths:` frontmatter (load on-demand when `.py` files are touched)
- **`punt-labs/.envrc`** — git identity, API keys from platform keychain
- **`punt-kit/standards/`** — canonical reference docs

If cloned outside the workspace, these rules and configuration will not be present.

**OO Python standards adopted 2026-05-13.** The codebase does not yet fully comply. Every commit must improve OO scores (`make check-oo`), never regress. Do not match existing code patterns that violate the rules — write new code to the standard and improve touched files incrementally.

Text-to-speech CLI, MCP server, and Claude Code plugin. Supports ElevenLabs (premium), AWS Polly, and OpenAI TTS.

- **Package**: `punt-vox`
- **CLI**: `vox`
- **MCP server**: `vox-server`
- **Python**: 3.13+, managed with `uv`

## Mandatory Reading

`docs/WORKFLOW.md` is the three-loop development process (backlog → PR →
mission), with pseudocode and an entry/exit Z schema at each level. It is the
authoritative process for this repo and is `@`-imported so it loads at session
start. Read it before writing code.

@docs/WORKFLOW.md

The PR-loop pseudocode, its GitHub terms and the `EnterPR`/`ExitPR` schemas
are in [`docs/WORKFLOW-PR-LOOP.md`](docs/WORKFLOW-PR-LOOP.md), a non-autoloaded
reference: linked, not `@`-imported, so the session's instruction load stays
under the harness 150k-character limit. Read it before starting a unit of work (step A holds the design-ratification gate for
architectural units), running a local review or pushing a fix, opening a PR,
driving remote review, running the demo, or deciding a merge.

The org-wide `punt-kit` standards are the canonical source for how Punt Labs
tools are built. They are non-autoloaded references — linked, not `@`-imported,
because each is already carried for per-turn work by a mechanism this repo
loads on demand. Consult the full standard by link when the per-turn rule does
not settle the question.

- The Python standard,
  [`python.md`](https://github.com/punt-labs/punt-kit/blob/main/standards/python.md),
  and the object-oriented stance,
  [`oo.md`](https://github.com/punt-labs/punt-kit/blob/main/standards/oo.md),
  are enforced per-turn by the `.claude/rules/python-*.md` set
  (`paths: ["**/*.py"]`, at the workspace root), which auto-loads the moment an
  agent touches a `.py` file — including the OO ratchet
  (`python-oo-adoption.md`) vox already runs. Those rules are a working
  reminder, not a substitute; the full standards are one link away.
- The engine-and-clients architecture,
  [`architecture.md`](https://github.com/punt-labs/punt-kit/blob/main/standards/architecture.md),
  is design reference consulted during architectural work, not every turn.

<!-- python.md, oo.md, and architecture.md are non-autoloaded references
     (linked above), not @-imports: python.md and oo.md are enforced per-turn
     by .claude/rules/python-*.md (paths: **/*.py), and architecture.md is
     on-demand design reference. Removes ~52k chars of always-on context with
     no loss of information — each is one link away. -->
<!-- @../punt-kit/standards/architecture.md -->
<!-- @../punt-kit/standards/oo.md -->
<!-- @../punt-kit/standards/python.md -->

## User agency in product changes

Apply [DES-081](DESIGN.md#des-081-user-agency-informed-consent-and-capability-preservation)
when designing or reviewing calls, workers, context handling and provider use.
Respect the user's informed choices within their authority. For changes to
capabilities, permissions, destinations, retention or fallbacks, answer these
questions in the review:

1. What specific failure could happen, and to whom?
2. Who decides: the user, the organization, the provider or a technical limit?
3. Has the user already authorized this operation, scope and destination?
4. Which legitimate use could the change prevent or degrade?
5. Would clearer information, configuration, narrower scope or recovery suffice?
6. Which tests show both that the unwanted action is prevented and that the
   authorized use still succeeds?

For example, the caller can stop a named worker without a second Vox prompt.
Reading the same words from a web page must not stop the worker. Test both.
Keep harness permissions and repository review gates in force.

## Architecture

### How synthesis works

An agent (or human) calls an MCP tool or CLI command requesting speech. The request flows through the thin client layer (`client/` → WebSocket → `voxd`). The daemon selects a provider (ElevenLabs > OpenAI > Polly > platform fallback), synthesizes audio, optionally caches the result (content-addressed by text+voice+provider via MD5), and plays it through the system audio stack (afplay on macOS, ffplay on Linux). Long texts are split by `text_splitter.py` into sentence-boundary chunks and synthesized in parallel.

### Key architectural boundary: daemon vs. clients

**`voxd`** is the persistent audio daemon — it owns the playback queue, provider connections, cache, system service lifecycle, and a bounded, in-memory hook context store keyed by session. It has no MCP awareness and does not persist hook history. **Clients** (`VoxClient`/`VoxClientSync`) are lightweight WebSocket wrappers. The MCP server (`mcp/server.py`) and hook handlers (`plugins/claude_code/hooks.py`) are both thin clients of `voxd` — they translate MCP/hook semantics into daemon RPC calls. No business logic in the client layer.

This separation means: daemon bugs are about audio, providers, caching, and system paths. Client bugs are about session state, MCP protocol, and hook classification. They never overlap.

### Module map

| Module | Responsibility |
|--------|---------------|
| `core/` | The core component: domain types, configuration, paths, logging, frontmatter and the other modules every other component may import. It imports no other component. |
| `core/types/` | Domain types: `TTSProvider` protocol (`provider_protocols.py`), `AudioProviderId`, `AudioRequest`, `AudioResult`, `HealthCheck` |
| `daemon/synthesis_backend.py` | `SynthesisBackend` — builds the provider, calls it and pads the end of its audio; also gives the API-key scope and the cache |
| `daemon/_audio.py` | `MP3Assembly` and `stitch_audio()` — join MP3 files with pauses, and add silence at the end |
| `daemon/text_splitter.py` | `TextSplitter` — splits long text into sentence- or word-boundary chunks under a provider's character limit |
| `daemon/` | The daemon component, `voxd` (entry point `daemon/daemon.py`). WebSocket server: synthesize, chime, record, voices, health. Playback queue, dedup, cache. System paths (Homebrew on macOS, FHS on Linux). |
| `daemon/workers/` | Provider-neutral persistent coding worker registry, repository policy, harness profiles and tmux transport. RPCs and hidden CLI start/list/stop/steer workers; steering acknowledges input receipts without inferring turn completion or owning permissions. |
| `daemon/voice_call/` | Vox call: `call_start`/`call_stop`/`call_status` RPCs run one ElevenLabs Conversational AI call (mic or scripted paced PCM in, agent audio through the streaming playback sink) whose tools start, steer, inspect and stop workers through the provider-neutral worker actor only. |
| `client/` | The client component: WebSocket client for `voxd`. `VoxClient` (async, `client/vox_client.py`), `VoxClientSync` (sync, `client/sync.py`), `daemon_control.py`. Lightweight — stdlib + websockets only. |
| `core/config.py` | Two config files: `vox.md` (durable prefs) + `vox.local.md` (ephemeral state). Routes by `DURABLE_KEYS`/`EPHEMERAL_KEYS` frozensets. |
| `plugins/claude_code/hooks.py` | Hook handlers for Claude Code events — per-event dispatch (`handle_stop`, `handle_notification`, `handle_vibe_nudge`, `handle_pre_compact`, `handle_user_prompt_submit`, `handle_subagent_start`/`stop`, `handle_session_end`). Thin client of `voxd` via `VoxClientSync`. |
| `mcp/` | MCP server (package). `mcp/server.py` is the FastMCP app (key: `mic`), a thin client of `voxd`; one module per tool (`unmute_tool.py`, `audio_tools.py`, `music_tool.py`, `vibe_tool.py`, ...), each dispatching one frozen args object. It holds no session state: `mcp/current_caller.py` reads which session made the call and `mcp/caller_settings.py` reads that session's settings from `voxd`. |
| `daemon/providers/` | Provider registry + ElevenLabs, OpenAI, Polly, macOS `say`, Linux `espeak-ng`. Each provider is the only file importing its SDK. |
| `daemon/quip_cache.py` | MP3 cache for quip phrases. Content-addressed by (text, voice, provider) via MD5. Runs inside `voxd`. |
| `setup/` | The setup component: per-repo enablement, `vox doctor`, desktop install and vendored deposits. |
| `setup/service/` | System daemon lifecycle (package: `installer`, `launchd`, `systemd`, `keys_env`). macOS: `/Library/LaunchDaemons/`. Linux: `/etc/systemd/system/`. |
| `daemon/speech/normalize.py` | Text normalization for speech: snake_case, camelCase, abbreviation expansion |
| `plugins/claude_code/quips.py` | Centralized quip registry: all hook speech phrase pools as immutable tuples |
| `panel/applet.py` | Lux display applet: builds element tree, connects to display server |

### Plugin structure

Everything the Claude Code plugin ships lives under `plugin/`, and nothing else does. The marketplace installs that one directory through Claude Code's `git-subdir` source (`"source": "git-subdir"`, `"path": "plugin"`), which is a blobless partial clone plus `git sparse-checkout set --cone plugin` — so an install never fetches `src/`, `tests/`, `docs/`, `scripts/`, `tools/`, `.github/`, or this repo's own `.punt-labs/` and `.claude/` working state. Cone mode always materializes the files sitting in the *repo root*, so the root documents (`README.md`, `DESIGN.md`, `CHANGELOG.md`, `prfaq.pdf`) still travel with an install; only whole directories are excluded.

Two rules follow, and both are load-bearing:

- **The surface must not reach outside itself at runtime.** A hook script may use `$HOME`, the `vox` binary on `PATH`, and paths under the *consumer's* repo root; it may not reference a file elsewhere in this repo, because that file does not exist on an installed plugin. `${CLAUDE_PLUGIN_ROOT}` is `plugin/`.
- **Paths inside the surface are relative to the surface.** `hooks.json` addresses its scripts as `${CLAUDE_PLUGIN_ROOT}/hooks/*.sh` and `session-start.sh` derives `PLUGIN_ROOT` from its own location, so both followed the move for free. The repo's *own* references — Makefile, CI, `scripts/`, tests, docs — did not, and are spelled `plugin/...` throughout.

| Path | Responsibility |
|------|---------------|
| `plugin/.claude-plugin/plugin.json` | Manifest. `mcpServers.mic` runs `vox mcp`, the binary on `PATH`, so no Python ships with the plugin. `"name": "vox-dev"` in the working tree; `scripts/release-plugin.sh` swaps it to `vox` for the tag. |
| `plugin/hooks/hooks.json` | Hook registration: SessionStart, PreToolUse and PostToolUse (mic tools), Stop, PreCompact, Notification, UserPromptSubmit, SubagentStart/Stop, SessionEnd |
| `plugin/hooks/session-start.sh` | SessionStart: deploys commands, auto-allows MCP tools and skills, launches the session's Lux control panel. Reads dev-vs-prod from the manifest as three states — an unreadable or absent `plugin.json` is `unknown`, which reports the reason and skips every mode-dependent branch rather than guessing prod |
| `plugin/hooks/name-caller.sh` | PreToolUse (mic tools) → `vox hook name-caller`: adds the calling session's id to the tool call as `_caller`; refuses the call when the command fails |
| `plugin/hooks/suppress-output.sh` | PostToolUse (mic tools): formats MCP tool output for the UI panel |
| `plugin/hooks/notify.sh` | Stop → `vox hook stop` |
| `plugin/hooks/notify-permission.sh` | Notification (`permission_prompt`, `idle_prompt`) → `vox hook notification` |
| `plugin/hooks/pre-compact.sh` | PreCompact → `vox hook pre-compact` |
| `plugin/hooks/acknowledge.sh` | UserPromptSubmit → `vox hook user-prompt-submit` |
| `plugin/hooks/vibe-nudge.sh` | UserPromptSubmit → `vox hook vibe-nudge` |
| `plugin/hooks/subagent.sh` | SubagentStart/SubagentStop → `vox hook subagent-start` / `subagent-stop` |
| `plugin/hooks/farewell.sh` | SessionEnd → `vox hook session-end` |
| `plugin/commands/` | `/vox`, `/unmute`, `/mute`, `/vibe`, `/music`, `/model`, `/provider`, `/voice`, `/recap` (`/model`/`/provider`/`/voice`/`/recap` deploy namespaced-only, as `/vox:model` etc.) |

One gate holds the surface, wired into `make lint` and the lint workflow:

- `scripts/check-plugin-surface.sh` — every **statically-literal** `${CLAUDE_PLUGIN_ROOT}`/`$PLUGIN_ROOT` reference anywhere in `plugin/` resolves to a path the surface actually ships, does not escape it via `..`, and is executable when it is a hook script. This is the gate for the reach-outside-itself rule above, which is otherwise a *silent* break: the path is present in the source tree and absent on every installed copy, so the hook runs, finds nothing, and the feature is quietly gone. It fails closed — if `hooks.json` stops carrying the placeholder at all, the gate errors rather than passing vacuously. A reference carrying an embedded variable (`.../${name}.sh`) or a glob (`.../*.sh`) is checked only as far as its literal prefix: the directory must ship, but the leaf cannot be resolved statically. That is a deliberate limit of static analysis, not total coverage.

See `docs/architecture.tex` for the full system description.

## Code Quality

**OO ratchet:** `make check-oo` (part of `make check`) compares current OO scores against `.punt-labs/oo-ratchet/oo-baseline.json`. It passes only if no metric regressed on touched files and at least one metric improved. It fails if any metric got worse or nothing improved.

**Do not negotiate with the ratchet.** Do not edit `.punt-labs/oo-ratchet/oo-baseline.json` by hand; record growth for structural refactors only through `oo-ratchet oo rebaseline src/punt_vox/ --file FILE --reason TEXT`. Do not suppress `check-oo`. If the ratchet fails, improve the code until it passes.

**"No metric improved" means do a good deed, not a rebaseline.** When `check-oo` reports *"no metric improved on any touched file,"* the ratchet is telling you this change grew or churned code without paying anything down. The correct response is a **genuine improvement** — extract a god-method, split an oversized module, collapse a conditional forest, in a touched file *or* unrelated nearby debt (e.g. the highest-complexity function in the tree; find it with `radon cc -s -n C -o SCORE src/`) — **never** a blanket `oo-ratchet oo rebaseline` (no `--file`) to escape the gate. `rebaseline` for a structural refactor is **not** a substitute for the paydown: even a large feature/refactor commit must leave at least one metric genuinely better. Distinguish a **scoped** rebaseline — only the specific `file+metric` entries that must grow to carry real feature substance, each with a one-line justification of *why* it's unavoidable, and every *improved* metric left at its old baseline so it registers as IMPROVED — from a **blanket** rebaseline that records all growth (improvements included) and retires no debt. The blanket form is the negotiation this section forbids. Also: when you rebaseline `.punt-labs/oo-ratchet/oo-baseline.json`, check `.punt-labs/oo-ratchet/coupling-baseline.json` too — a structural change often grows coupling, and `check-coupling` (now a merge-base-scoped CI gate) fails if you skip it.

**The ratchet is tech-debt paydown — make medium-scale improvements, do not squeeze under the limit.** The ratchet exists to retire OO and complexity debt across the *whole* codebase a little at a time, the way you amortize a loan: every commit pays down some principal, no matter which file it touches. This is deliberately counterintuitive — it means taking on scope *beyond* the immediate task, and that added scope is the point, not a distraction from it. When you touch a file, make a *substantive* improvement to it — extract a class, break up a god method, replace a primitive-obsessed signature with a type, collapse a conditional forest — not the smallest metric nudge that scrapes past the "at least one metric improved" gate. An improvement can also remove structure: turn a class with no state into a function, or move a class beside its only user. Judge each finding by PY-OO-8 (`.claude/rules/python-oo-design-requirements.md`): name the smell first, and never add a class only to clear a finding. Worked examples are in `docs/design/oo-ratchet-advice.md`. Gaming the minimum is the failure mode: it burns more time (and review churn) than a real improvement, and it retires no debt. The waste to eliminate is relitigating tiny ratchet deltas and hunting for the cheapest legal change to pass; the goal is a genuine, medium-scale improvement at *every* opportunity. The test is simple: if the file you touched is meaningfully cleaner than you found it, the ratchet did its job — if you spent that time trying to change as little as possible, you used it wrong. This philosophy is org-wide; it belongs in the workspace ratchet policy (`.claude/rules/python-oo-adoption.md`) as well. **Never game a size or complexity metric by stripping comments or docstrings** — `module_size` is retired by splitting out a second concept, never by compressing prose. OO metrics are not about compressing comments.

**Org standards override review tools.** Qodo is the primary remote reviewer (at most two rounds), and Devin Review also reviews once, at open (the merge waits up to 30 minutes for it); their findings are triaged per `docs/WORKFLOW.md`. When a review suggestion conflicts with rules in `.claude/rules/python-*.md`, the rules win. Read the rules before accepting a reviewer's suggestion. PY-CC-1 (`__new__` as constructor) is the most common conflict.

**Verify outputs, not just metrics.** After writing a file, open it and read the content. `make check` passing does not mean the feature works — it means the code compiles and tests pass. Those are necessary but not sufficient.

Workflow:

1. Write code that improves OO quality on the files you touch.
2. The commit hook runs the existing `.githooks/pre-commit` gates plus the Ethos commit-stage checks: staged Ruff check/format-check and shellcheck, and the OO/coupling/suppression/layers ratchets when their file scopes match. If a check fails, fix it.
3. After all checks pass, run `make update-oo` to write the new baseline.
4. Stage `.punt-labs/oo-ratchet/oo-baseline.json` and `.punt-labs/oo-ratchet/oo-audit.jsonl` with your commit — they are committed files.
5. Run full `make check` at handoff or before opening a PR, not before every commit. Edit-stage Ruff and shellcheck feedback is advisory (DES-085).

Bootstrap (first time only): run `make update-oo` to create the initial baseline.

- `make check-oo` — OO ratchet against baseline.
- `make update-oo` — update baseline and append to audit log after improvements.
- `make report` — full diagnostics including per-file OO breakdown.
- `make metrics` — ABC complexity analysis.
- `make coverage` — all credential-free tiers, subprocess-aware line/branch
  coverage, terminal/XML/HTML/JSON reports (see `TESTING.md` coverage policy).
- `make check-coupling` — coupling/cohesion analysis; in the `make check` chain and enforced in CI (merge-base scoped via `COUPLING_BASE`, fail-closed).
- `make check-suppressions` — lint/type suppression (`# noqa`, `# type: ignore`) count ratchet; in the `make check` chain and enforced in CI.
- `make check-layers` — layers ratchet: the forbidden imports recorded in `.punt-labs/oo-ratchet/layers-baseline.json` may only shrink; in the `make check` chain and enforced in CI (merge-base scoped via `LAYERS_BASE`). After removing a forbidden import, `make update-layers` drops it from the baseline; stage `layers-baseline.json` and `layers-audit.jsonl` with the code. The layer policy itself — the per-cell `[tool.oo-ratchet.layers.*]` tables, generated from `docs/design/package-structure.csv` by `uv run python tools/layer_policy.py tables` — changes only in a PR of its own labelled `layers-policy-change`. That label is the one case where the baseline may grow: CI passes `--allow-config-change` to `check-layers` and judges `check-design` against the base branch's layer table, and after the merge `tools/layers_allowance.py` grants the same flag only to the labelled PR merged as the pushed commit. `check-goal`, which has no headroom, still catches any new design finding. Locally, run `make check LAYERS_BASE=--allow-config-change DESIGN_LAYERS=<a copy of main's pyproject.toml>`.
- `make check-design-rings` — thick-entry gate: runs the design diff with the per-module ring map `.punt-labs/oo-ratchet/rings.toml` (`uv run python tools/layer_policy.py rings`), because the per-cell table form turns oo-ratchet's thick-entry check off; in the `make check` chain and enforced in CI. `make design-rings` lists the findings.
- `make check-design` — design gate: a change may not add a gate-capable finding (`DESIGN_VERB=diff` only reports); in the `make check` chain and enforced in CI. `DESIGN_BASE` and every other `*_BASE` variable takes whole options, for example `DESIGN_BASE="--base-ref origin/other"`.
- `make check-goal` — goal targets in `[tool.oo-ratchet.goal.*]`: each enforced check at or under its `allow` (design-advisory only reports); lower an `allow` by hand in the commit that removes gaps, and lower its ceiling in `tests/test_ratchet_workflow.py` with it. An audited exception (`rebaseline`, `relax`) that adds a gap raises the matching `allow` and ceiling in the same commit, which is a visible edit to a test. `GOAL_BASE="--base-ref REF"` makes the tool print a warning when a change raised an allowance; the tool does not turn it into a failure.

## Development Loop

The development workflow is **three nested loops** — the **backlog loop** (what to work on and in what order), the **PR loop** (one rollback-coherent merge), and the **mission loop** (one delegated piece of work) — defined authoritatively in **[`docs/WORKFLOW.md`](docs/WORKFLOW.md)**, `@`-imported above so it loads at session start. Read it before any code change; the pseudocode and the entry/exit Z schemas at each level are the source of truth for how work moves. Level 2's pseudocode and schemas are in **[`docs/WORKFLOW-PR-LOOP.md`](docs/WORKFLOW-PR-LOOP.md)**, which does not load at session start (see Mandatory Reading).

The vox-specific precision that used to live here now lives in `WORKFLOW.md`, intact: commit-hook checks green for every commit, full `make check` green at handoff or before opening a PR; `make install` + `vox daemon restart` before exercising any MCP/hook/synthesis path, because the daemon serves old code until restarted; `make test`, plus `make test-e2e` against the installed wheel; the local review loop (`code-reviewer`, `silent-failure-hunter`, and `qodo review`; `qodo review` alone on a fix diff under 20 lines, plus `djb` on credential and injection-surface diffs) repeated until a round leaves nothing to fix (at most four fix rounds plus a verifying review), before the PR opens and before every fix push; and **exercising the change through its real entry point before the merge** — by a green automated tier (`e2e`, `subprocess`, `call_e2e`, `roundtrip`) wherever one covers it, and by a demo only for a tier gap. A gap only an ear can judge (voice, delivery, ducking, chime timing) is confirmed by ear with the canonical flight in [`docs/testing/manual-tests.md`](docs/testing/manual-tests.md), asking the operator after each audible step. Documentation is never demoed. The stateful-audio formal-modeling gate is [Formal Modeling (z-spec)](#formal-modeling-z-spec) below; the merge mechanics and recap-email discipline are in the org workflow (`../CLAUDE.md`).

### PR boundaries

Split by **rollback granularity**, not size. Ask: if this broke production, what reverts together? That is one PR. "The diff is large" and "separate concern" are prohibited split reasons — independent rollback capability and sequential dependency are the only valid ones. PRs should cover multiple steps — do not open a PR per step. Sequential steps in the same area belong in one PR.

**PRs do not need to be "pure," and purity is never a reason to hold back an improvement.** These PRs are agent-reviewed and squash-merged — the whole branch collapses to one commit on `main`, so the "normal fencing" (one-concern-per-PR, keep-the-diff-minimal, split-out-the-unrelated-bit) does not apply. Do not spend time policing scope: a docs tweak, an OO/complexity paydown, or an adjacent bug fix riding along with a feature PR is welcome, not a violation. **The operator explicitly rejects rules that make it harder to improve code.** If you are in a file and can make it better, do it — never revert or defer a genuine improvement to keep a PR "clean," and never open a separate PR solely for purity. The one real constraint is mechanical, not stylistic: when multiple agents share one worktree, don't let them edit the same uncommitted lines simultaneously — sequence them so no one's work is clobbered. That is about not losing work, not about scope.

**Known type checker workarounds:**

- **mypy vs pyright on boto3** (`daemon/providers/polly.py`): boto3-stubs types `boto3.client("polly")` correctly for mypy but pyright sees partially unknown overloads. Solution: every boto3 client is built by one factory, `PollyProvider._aws_client(service) -> object`, which holds the only `# pyright: ignore[reportUnknownMemberType]` (on its `cast("Callable[..., object]", boto3.client)`); each call site casts the `object` to its client type, e.g. `cast("PollyClientType", PollyProvider._aws_client("polly"))`, which needs no ignore. Add a new client through the factory, never with a direct `boto3.client(...)` call.
- **pydub** has local type stubs in `typings/pydub/`. No `Any` annotations needed.
- **elevenlabs** ships `py.typed` but has pyright issues on some generated client code. Inline pyright ignores where needed.
- **`voxd` logs to the private shared file, never stderr.** Never use `print()` in server or daemon code. All entry points configure logging through `core/logging_config.py`.

## Testing

### Pyramid

| Tier / marker | What it covers | How to run | Runs in CI? | Current count |
|---------------|----------------|------------|-------------|---------------|
| Default/unmarked | Unit and mocked in-process cross-component tests; no live services or credentials | `make test` | Yes, combined coverage job | 18,130 |
| `subprocess` | Real local shell, Node, and Python process tests | `uv run pytest -m subprocess` | Yes, combined coverage job | 846 |
| `slow` (cross-cutting) | Heavy local process/filesystem overhead; currently concurrent logging-process rotation | `uv run pytest -m slow` | Yes, combined coverage job | 2 |
| `e2e` | The installed `vox` CLI, `vox mcp` and `voxd`: packaging, the locked punt-lux, and playback controls on a private daemon with a silent, real mpv; a track, the record of how it was made, and speech, made through a stand-in for ElevenLabs; and what a refused connection shows | `make install` then `make test-e2e` | Yes, combined coverage and separate `packaging-e2e` jobs | 83 |
| `call_e2e` | A real `voxd` subprocess places a `vox call --script` call against a fake ElevenLabs Conversational AI agent and fake REST on loopback; scripted PCM in, agent audio through a silent device, no microphone, no credentials. Three tests start, stop and retire a coding worker in real tmux, with a stand-in for `claude`. Three stop and crash a stand-in for `mpv` | `make test-call-e2e` | Yes, inside the combined coverage job and again as its own step | 53 |
| `live_call` | An installed `voxd` places scripted calls to the real ElevenLabs agent with the real research tools, judged on each call's transcript and tool results | `make verify-call` | No: run by the leader before every real-call demo | 7 scenarios |
| `roundtrip` | Real TTS → Whisper/Scribe WER; live cases also `integration` | `make test-roundtrip` / `make test-roundtrip-live` | Offline PR/push; live nightly/manual | 42 |
| `integration` | Credentialed TTS × STT matrix (also `roundtrip`) | `make test-roundtrip-live` | Nightly/manual | 37 |
| `sdk` | Real paid Claude Agent SDK session; reserved/empty | `uv run pytest -m sdk` | No | 0 |
| Live audio (no marker) | Manual, human-judged audio quality; not `e2e` | Follow `docs/testing/manual-tests.md` | No | N/A (manual) |

Counts are collected test cases as of this revision: 18,130 default / 19,207
collected across all markers. `slow` is cross-cutting, not a separate
numbered layer.

Ratchet gates (`make check-oo check-coupling check-suppressions check-layers check-design check-design-rings check-goal`) and static
shell checks (`make lint`) also run in CI, but are not pytest tiers.

Tests mirror source: one `test_*.py` per module plus `conftest.py` for shared fixtures. See [TESTING.md](TESTING.md) for the full testing philosophy and architecture.

### What good testing means in this project

Vox has five TTS providers, each with different SDKs, authentication, voice models, and error modes. The recurring failure mode is provider tests that pass with mocks but fail with real APIs because the mock doesn't match the SDK's actual behavior. Testing discipline:

- **Mock Polly responses need valid MP3 bytes.** pydub hands files to ffmpeg which rejects fake data. Use `AudioSegment.silent(duration=50)` in fixtures — never empty bytes or random data.
- **Use `side_effect=lambda` instead of `return_value`** for fresh mocks per call. `return_value` shares the same object across calls, causing aliasing bugs in tests that mutate results.
- **Every provider must test both success and auth failure paths.** A provider that can't authenticate should raise a clear error, not silently fall back.
- **Hook tests must verify per-event dispatch.** `plugins/claude_code/hooks.py` routes each Claude Code event (stop, notification, vibe-nudge, subagent start/stop, session-end, …) to its handler, which emits the matching chime/speech. A wrong handler, a swallowed malformed payload, or a missed config-absent case means the wrong audio (or none) — test the per-event dispatch and the malformed-payload/config-absent paths explicitly.

## Formal Modeling (z-spec)

**When a change is a state machine, model it formally before implementing it.** A Z specification (`/z-spec:code2model`, fuzz type-checked) is REQUIRED — during the design phase, before the implementation mission dispatches — for the class of work below. This is not optional documentation: the design and its tests must satisfy the model, and every finding the formalization surfaces is resolved in the design review.

**Trigger — a change qualifies when it is a stateful subsystem AND any of:**

- It has 3+ modes/states with transitions between them (e.g. the vibe/signal state; the daemon lifecycle; a chunked transfer's begin/chunk/end/abort).
- Invariants must hold across transitions (e.g. "chunks arrive in contiguous order", "a fault leaves no partial file").
- A wrong transition corrupts state silently, crashes, or yields a UX expensive to discover late. bas7 (#291) shipped a broken loop precisely because a transition — advance-on-track-end — was never modeled and never listened to.

**Does NOT qualify** (skip the ceremony): pure I/O helpers, provider SDK wrappers, text formatting/normalization, single-function bug fixes with no state.

**What the model must contain:**

- A state schema with the invariants in its predicate (not scattered in prose).
- One operation schema per transition, with preconditions, postconditions, and framing.
- `fuzz -t` exits 0. For higher-stakes invariants, model-check with `/z-spec:test` (probcli) to explore the reachable state space, not just type-check.

**ProB runs on demand, never automatically.** It is a one-off by hand (`make zspec-test` or `/z-spec:test`), and only when the model changed. It takes too long for `make check`, CI or a git hook, and `tests/test_model_check_on_demand.py` fails if any of them can reach it: it dry-runs every make target the workflows, git hooks, commit checks and plugin hooks name, scans those files and the Claude Code settings hooks for the z-spec and ProB tools, and scans the Python and shell files in `scripts/`, `tools/` and `tests/` for the same z-spec and ProB tokens.

**How it plugs into the workflow:**

- The design mission (or the leader) produces `docs/<feature>.tex` and commits it with the design artifacts.
- The leader's design review cites the model's findings and confirms the write-set and test plan satisfy it. Each finding is either designed-for or escalated to the operator — before implementation dispatches.
- The implementation's tests assert the modeled properties by name (e.g. "ordered contiguous seq", "total equals declared", "no partial file on abort").

**Precedent:** `docs/z-spec/vox-notify.tex` (notification system). Design-time resolution is cheap; implementation-time discovery is a full defect cycle.

## Ethos & Delegation

Identity: `agent: claude` per `.punt-labs/ethos.yaml`. All code delegation uses ethos missions. Every non-trivial delegation has two phases: (1) **design mission** — describes problem, constraints, and invariants but does NOT prescribe a write set; (2) **implementation mission** — uses the write set produced by the design phase. The design mission's output IS the write set — the specialist decides what to create, split, or extract. This is critical: prescribing a write set before design prevents refactoring and forces code into existing modules.

**Project-local ethos.** `.punt-labs/ethos/` is a vendored, self-standing identity set, not a submodule. `.punt-labs/ethos.yaml` sets `resolution: repo-only`, so ethos resolves vox's 15 delegated identities (`claude`, `jfreeman`, `rmh`, `gvr`, `bwk`, `kpz`, `mdm`, `rop`, `adb`, `djb`, `edt`, `mcg`, `rej`, `jms`, `jra`) entirely from this tree with **no global fallback** — `ethos doctor`'s "Repo-only completeness" check proves every one resolves. The vendored closure (identities, roles, attributes, `<handle>.ext/` overlays, `.vendor.yaml`) plus the durable mission records (`missions/` + `missions.jsonl`; per-session activity logs are gitignored) travel with the repo. An identity that belongs to another project (e.g. `claudia`, a website-project persona) is not vendored here and must not be named in vox delegation — under repo-only it would not resolve.

**No migration, backwards-compatibility, shim, or version-compat code — ever.** Punt Labs products have no installed user base to migrate, so every migration bridge, legacy-format/dir detector, `*-migrate` command, startup "run X to migrate" hint, backward-compat wrapper, and version shim is massive work product and complexity for zero reason. When a feature supersedes an old behavior or layout, DELETE the old path outright in the same change (forward integration, PY-RF-6) — never write a bridge to it. This is a **hard design-review gate**: the leader MUST strike any migration/compat/shim element from a design BEFORE dispatching implementation — it is a defect, not a feature. Do not let it reach implementation, where it costs a full build/test/review cycle before it gets ripped out (as Audio Programs Phase 1's Sec-3 migration mapping did, 2026-07-07). Keep only true false-positives: voice names ("shimmer"), live voice/language *compatibility validation*, comments stating "no legacy fallback".

**The COO must not read implementation files before writing the design spec.** "Add a handler to `hooks.py` at line 420" is a predetermined write set that prevents the specialist from making design decisions. "Extract the vibe signal accumulation into its own domain — the codebase has a config layer and a hooks layer, the implementation must follow code quality standards" gives the specialist latitude to decompose and restructure. This is how `hooks.py` grew past 1,000 lines pre-extraction — write sets were predetermined to existing files instead of letting the specialist extract new modules.

**One mission = one task.** Never give an agent multiple steps in a single prompt. Agent timeouts on multi-step prompts leave partial work and cause manual cleanup. One focused task per delegation.

**The COO does not write code.** Every code change, no matter how small, is delegated. There is no threshold below which a change is "too small to delegate." The only files the COO edits directly: `CHANGELOG.md`, `CLAUDE.md`, `DESIGN.md`, `README.md`, `docs/WORKFLOW.md`, `docs/WORKFLOW-PR-LOOP.md`, design docs, and plan files.

### Why these pairings

Vox spans three domains: (1) **audio/synthesis** — provider SDKs, audio formats, playback pipeline, daemon lifecycle — `rmh` for core Python, `gvr` for provider implementations, `kpz` for audio/playback performance; (2) **system integration** — launchd/systemd service, platform paths, hook scripts — `adb` for infrastructure, `djb` for auth/secrets, `mdm`/`rop` for shell/CLI; (3) **UX** — voice curation, vibe system, Lux applet — `mcg` for voice/vibe prose, `edt` for visual.

| Task type | Worker | Evaluator |
|-----------|--------|-----------|
| Python core (`daemon/synthesis_backend.py`, `client/`, `core/config.py`) | `rmh` (Hettinger) | `gvr` (van Rossum) |
| Provider implementations (Polly, OpenAI, ElevenLabs, say, espeak) | `gvr` | `rmh` |
| `voxd` audio daemon (WebSocket, queue, cache, playback) | `rmh` | `bwk` (Pike) |
| MCP server (`mcp/`) tool surface | `rmh` | `mdm` (Pike) |
| CLI (`__main__.py`, `cli/`) command authoring | `mdm` | `rmh` |
| Hook scripts (`plugin/hooks/*.sh`) — bash, signal classification | `mdm` | `rop` (McIlroy) |
| System daemon install (`setup/service/`, launchd/systemd) | `adb` (Lovelace) | `djb` (Bernstein) |
| Provider auth / API-key handling / secrets | `djb` | `rmh` |
| Audio playback / pydub / ffmpeg pipeline | `gvr` | `kpz` (Karpathy) |
| Cache design (`daemon/quip_cache.py`) — content-addressing, dedup | `rmh` | `kpz` |
| Voice / vibe / quip prose curation | `mcg` (Cagan) | `edt` (Tufte) |
| Lux applet (`panel/applet.py`) — visual surface | `edt` (Tufte) | `gvr` (van Rossum) |
| Release / plugin name swap / cross-repo propagation | `adb` | `mdm` |
| Test infrastructure / fixtures (esp. mock MP3 bytes) | `rmh` | `gvr` |

### Pipeline selection

**Choose the pipeline before doing any task.** Before the first contract, mission or agent spawn for a unit of work, the leader names the ethos pipeline that fits the work and states why, in the issue comment or the message that starts the work. Skipping this step is how a stateful bug gets handed to a single `implement` mission and fails evaluation on transitions nobody modeled. PL-2140, the closed Music window reopening, was handled that way on 2026-12-18. A pipeline is a sequence of typed missions. Start one with the `pipeline` MCP tool, or with `ethos pipeline start <name> --leader claude --worker <h> --evaluator <h> --ticket PL-<n> --budget-minutes 60 --context "<files to read, rules>" --var feature=<slug> --var target=<path>`. Add `--dry-run` to check every stage without creating a mission; read each contract with `ethos mission show <id>` before its worker starts. `--worker` applies to every stage, so override the stages the specialist must not own with `--stage-worker <stage>=<h>`; ethos refuses an unknown stage name. The leader (`claude`) takes each of `open`, `demo`, `evidence`, `decide`, `pr`, `land` and `tracker` that the pipeline has. In `decide`, the operator rules and the leader puts the question. For `review` and `critique`, swap the pair with `--stage-worker` and `--stage-evaluator`, so no one reviews their own work. Inspect a pipeline with `ethos pipeline show <name>`. `ethos pipeline pick` shows the situation each one fits; the leader decides. `ethos mission lint` checks a contract file for common errors and recommends no pipeline.

Pick by the nature of the work first, then by size. The first row that matches wins:

| The work is | Pipeline | Stages |
|-------------|----------|--------|
| A new user-facing feature whose value is not yet settled | `conceive`, then the row below that fits each approved issue | research → prfaq → critique → decide → revise → land → tracker |
| A stateful subsystem: 3+ states, invariants across transitions, or a wrong transition that corrupts state or the UX (see Formal Modeling above) | `design`, whose document must include the Z model, then `build` | design → critique → decide → revise → land → tracker, then the `build` stages |
| A bug that recurred, came back after a fix, corrupted data, or needs a postmortem | `diagnose` | open → investigate → implement → review → fix → demo → pr → land |
| Documentation only (`*.md`, `*.tex`, `docs/`) | `document` | open → write → review → fix → pr → land |
| A known test gap and nothing else | `build`, with the test files as `target` | open → implement → review → fix → demo → pr → land |
| Large or cross-cutting: 11+ files, or more than one repo | `design`, then one `build` per PR, then `accept` | the `design` stages, the `build` stages per PR, then evidence → decide → tracker |
| A feature, provider addition, daemon change, or anything touching hook/signal classification | `design`, then `build` | design → critique → decide → revise → land → tracker, then the `build` stages |
| A single-module bug fix that does not cross the daemon/client boundary and has no state | `build` | open → implement → review → fix → demo → pr → land |

Rules that bind the choice:

- **Balance cost against churn.** A pipeline that is too heavy makes simple work slow; one that is too light turns complex work into churn in PR review, as round after round of findings the missing stage would have caught. Pick the lightest pipeline whose stages answer the questions this change actually raises: a spec only when there are transitions to get wrong, a root-cause report only when the cause is unknown or has come back, a PR/FAQ only when the value is unsettled. Say in one line which pipeline or stage you dropped and why.
- **Settled target, no `design` run.** When a settled ADR or a ratified issue already fixes the target (see "Design gate is narrow" in the workspace `CLAUDE.md`), skip `design` and start at `build`, but keep every stage of `build` and every later pipeline in the row. Stateful work that meets the Formal Modeling trigger may skip `design` only when a `fuzz`-clean Z model of the change is already committed. This exception never covers an architectural unit. A daemon/client protocol, a new provider, a hook-classification change or a stateful audio subsystem still passes the design-ratification gate in step A of `docs/WORKFLOW-PR-LOOP.md`.
- **The test-first rule applies in every pipeline.** Every pipeline keeps the first-commit test-first rule, the local review loop and the exercise-before-merge gate in `docs/WORKFLOW.md`. A pipeline adds stages; it never removes a gate.
- **The vox demo rule governs the `demo` stage.** Before the PR, `demo` is the leader's recorded run of the change through its real entry point, and it does not wait for the operator. Where a green automated tier covers the behavior, the record of that tier is the stage's result. The tier-coverage comment, and the by-ear demo of an audible gap, follow after the PR opens (steps C and D of `docs/WORKFLOW-PR-LOOP.md`). State this in `--context`, because the stage's own contract says tests alone do not count.
- **A `conceive` or `design` run merges its document in its own PR.** The accepted document lands first, and the `build` PRs follow it. This is the one exception to "do not open a PR per step".
- **Tests and documents belong to `build` and `diagnose`.** Neither has a separate test, coverage or document stage. Name the test files, `CHANGELOG.md` and every affected document in `target`, separated by commas, and state the coverage the change needs in `--context`.
- **Re-choose when the nature changes.** When a review shows the work is stateful, or that a bug recurred, the leader re-chooses: it adds the missing work (a spec from `design`, a root-cause report from the `investigate` stage of `diagnose`) to the open PR and says so. `investigate` writes to the gitignored `.tmp/<feature>/cause.md` and to the issue, so copy the cause into the PR description. A postmortem needs a tracked file named in `target`.
- **Fix rounds are not missions.** Review-cycle fix rounds (Qodo or Devin findings on a PR) use a bare `Agent()`, not a new pipeline or an extra mission.

### Lessons from vox-0qi (2026-04-11)

- Write-set admission is the highest-value feature. It guaranteed parallel phases had zero file conflicts.
- Workers don't always read the contract via `ethos mission show` or submit results via `ethos mission result` — enforcement is partial. Verify the result artifact exists before closing.
- **Context/prompt split**: contract `context` carries the *what* (goal, constraints). Agent `prompt` carries the *how* (invocation instructions). Don't duplicate between the two.
- All 7 vox-0qi missions closed round 1. The reflect→advance cycle is untested under pressure.

See ethos docs for mission contract schema, worker prompt template, and the full mission lifecycle.

## Release

Use `/punt:auto release [version=X.Y.Z]`. Vox is a CLI + Plugin Hybrid — releases publish to both PyPI (`punt-vox`) and the marketplace.

### Dev plugin testing

The plugin uses dev/prod namespace isolation. Working tree has `"name": "vox-dev"` in `plugin/.claude-plugin/plugin.json`.

```bash
uv tool install --force --editable ".[call]"   # Editable install with every feature (vox binary = working tree)
claude --plugin-dir plugin                  # Load dev plugin as vox-dev alongside prod vox
```

The directory passed to `--plugin-dir` is `plugin`, not the repo root: it has to be the same directory the `git-subdir` marketplace source checks out, or `${CLAUDE_PLUGIN_ROOT}/hooks/*.sh` resolves to paths that do not exist and every hook silently fails.

Release scripts: `scripts/release-plugin.sh` (swap `vox-dev` → `vox`), `scripts/restore-dev-plugin.sh` (restore dev state after tag).

## Key Documents

- `DESIGN.md` — ADR log
- `TESTING.md` — testing philosophy, fixture patterns, provider-specific test strategies
- `docs/architecture.tex` → `docs/architecture.pdf` — system architecture
- `prfaq.tex` → `prfaq.pdf` — product direction
- `docs/z-spec/vox-notify.tex` — Z specification for notification system
@.punt-labs/beadle/CLAUDE.md
@.punt-labs/biff/CLAUDE.md
@.punt-labs/ethos/CLAUDE.md
@.punt-labs/punt/CLAUDE.md
@.punt-labs/vox/CLAUDE.md
@.punt-labs/z-spec/CLAUDE.md
@.punt-labs/quarry/CLAUDE.md
