# Voice selection: one daemon-owned choice

Provider, model and voice are nested choices. A voice belongs to a provider
and, for some providers, to a model within it. The selection is therefore one
value, a triple, and it changes as a whole. The
[routing model](z-spec/voice-intent.tex) governs persistence and credentials
under [DES-082](../DESIGN.md#des-082-keep-explicit-choices-when-availability-changes).
The [cascade model](z-spec/voice-selection.tex) describes how a valid provider,
model or voice selection determines the other two fields.

## Problem

The CLI, MCP tools and panel need a consistent choice. A fresh installation
needs a working default. Once a person chooses a destination, switching to
another provider during an outage could disclose their speech to a service
they never authorized.

## Design

### The daemon owns the selection

The daemon stores each repo's desired `VoiceTriple` (provider, model, voice)
and the machine default. It checks availability separately. Only the daemon
writes `voice-selection.json`.

### One choice per repo, and a machine default

The scope is per repo, with a machine-wide default (operator ruling). A request
names the repo it comes from by that repo's root, in the optional `repo` field.
The model keeps both in one partial function from repos to triples; the entry
of the distinguished repo `machine` is the default (`Daemon`).

- A repo with no choice of its own acts on the machine default. Reading never
  stores a choice for the repo (`Read`).
- A set request changes the named repo's choice only, and leaves the default
  and every other repo as they were (`held' = base! \oplus {repo? -> t}`). A
  successful set pins the repo's choice even when the value matches the default.
- The machine default is stored the first time any request needs one, whichever
  repo asked (`DefaultOk`). A machine selection pins it for all inheriting repos.
- With no default and no usable provider, the daemon reports `nothingUsable`.
- An explicit choice stays saved through credential loss, restart and unrelated
  writes. The daemon may recompute only an automatic default (`Automatic`).

`VoiceChoice` validates a live provider, model and voice together.
Language and rate stay outside
it: they are per-request synthesis parameters, not part of the stored selection,
and the model does not cover them. Its invariants are the ones in the
`Coherent` schema and the `Daemon` schema:

- the provider is usable: its credentials work (`Daemon`) and the roster of its
  first model is not empty (`Coherent`);
- the model belongs to the provider; a provider with no models has the empty
  model;
- the voice belongs to the roster of that provider and model.

A `VoiceChoice` that breaks any of these cannot be constructed. The triple is
never partial.

### One RPC

One daemon RPC, `select_voice`, takes a partial choice and returns the whole
triple. The request carries at most one field: a provider, a model or a voice,
or none, and optionally the `repo` it acts for. The reply is the full
`VoiceChoice` in force for that repo plus a result code. `repo` must be an
absolute path; a relative one is refused. The daemon normalizes it lexically
(`SelectionRequest.root`: trailing slash, `.`, `..` and `//` collapse), so every
spelling of one repo shares one choice. It does not resolve symlinks, because it
does not see the client's filesystem; clients send resolved roots.

| Request | Effect | Model operation |
|---|---|---|
| provider | model and voice cascade to that provider's first model and first voice | `SetProvider` |
| model | voice cascades to the first voice of the new roster | `SetModel` |
| voice | provider and model are kept | `SetVoice` |
| none | return the current choice; if nothing is stored, choose the default first | `Read`, `Default` |

**A set request on an empty store runs the default first, then the set.** The
model states this in `Current`: the effective current triple is the repo's own,
else the machine default, else the default one when the store is empty. A
refused set request on an empty store therefore still leaves the machine
default stored. When no provider is usable
the default fails and the result is `nothingUsable` for every request. That
reply carries no triple: the wire frame omits `provider`, `model` and `voice`,
and the model's `answer!` is the empty set (`NothingUsable`).

The daemon checks credentials on each selection request. A read of an unavailable
explicit destination returns the saved triple, `noCredentials` and a remedy
until access returns. The next request checks again. A read that recomputes
an automatic default returns `reselected`; a set request after recomputation
returns its own result with the reply's `reselected` flag true.

The daemon owns the cascade rules and the roster.
Listing (what providers, models and voices exist) stays a read RPC; the
clients show it, they do not combine it.

### The default

When nothing is stored the daemon chooses the usable provider of lowest
preference (elevenlabs, openai, polly, say, espeak), its first model and its
first voice, stores it as the machine default, and returns it. A user who sets
nothing gets a working voice when a provider is available. An automatic
default carries `automatic: true`. A stored default without that evidence
stays pinned because the daemon cannot tell who chose it.

### Speech reads the held selection

A speech request (`synthesize` or `record`) may name a provider, a model and a
voice, or leave each unset. The daemon fills an unset field from the choice held
for the request's repo (the machine default when the repo has none), through
the same code that answers `select_voice`. Clients send the repo's absolute root
in a `repo` field, which is the key the choice is held under.

- **Explicit wins.** A field the request names is used for that request and
  does not change the held choice.
- **A choice belongs to its provider.** The held model and voice are inherited
  only when the request's provider is the held one; a request naming another
  provider gets that provider's own defaults.
- **A missing credential stops the request.** No speech goes to another
  provider unless the caller names it or the default is automatic. A per-call
  key can serve the selected provider for that request. Recovery never replays
  the text. The next request uses the saved voice when readiness returns.
- **No usable provider** rejects the request with the daemon's message naming
  each provider and why it is unusable; nothing is spoken.
- **Clients inject nothing.** `mic:unmute`, `mic:rec new`, `vox say`,
  `vox rec new` and the hooks send no provider, model or voice of their own.
  The `voice`, `provider` and `model` keys of `vox.md` are no longer read for
  speech. `mic:status`, `vox status` and `vox voice` with no argument report the
  daemon's selection.
- **Chimes** carry no provider or voice: they play the bundled sound assets, so
  the selection does not touch them.
- Language, rate, vibe and notify are not part of the selection and stay with
  the client.

### Thin clients

The MCP tools, the CLI commands and the panel each build the partial request,
send it, and show the reply. The daemon serializes selection changes. The
panel requests a roster for display only. An unavailable saved choice shows
its voice in the warning and disables the list and preview until recovery.

### Failure modes and what each client shows

| Failure | Model result | Selection | Client shows |
|---|---|---|---|
| Provider has no working credentials | `noCredentials` | unchanged | The reply's message naming the provider and the missing credential. MCP: `{"error": ...}`. CLI: failure exit and message. Panel: notice band. |
| Provider or model whose roster is empty | `emptyRoster` | unchanged (the default, on an empty store) | The same, naming the provider and model. The current code would write an empty voice; the design refuses. |
| Model not in the provider's list | `unknownModel` | unchanged | The error with the provider's model list. |
| Voice not in the roster | `unknownVoice` | unchanged | The error with the roster. |
| No usable provider at all | `nothingUsable` | empty | Every client shows "no voice available: set a provider's credentials" and the list of providers with the reason each is unusable. Synthesis falls to chimes. |
| Daemon down | none (the model has no client) | unchanged, held by the daemon | The existing connection error, as every daemon call shows it today. No client writes a fallback selection to disk. |

A refused request never changes a held selection. A request naming what is
already selected (same provider, same model) pins the selection and keeps the
chosen voice. A same-model request keeps the current voice,
and an empty roster is refused with `emptyRoster`.

## Findings from the original cascade model

The state counts below refer to the earlier credential policy. The separate
`voice-intent.tex` model governs credentials, explicit selections and speech
destinations. Its type check does not establish exhaustive state coverage.

The specification is `fuzz -t` clean. The per-repo state (a map from repo to
triple, with the machine default under the key `machine`) is larger than the
single-triple state the first model checked: ProB's `-model_check` (with
`MAX_INITIALISATIONS` 40, `MAX_OPERATIONS` 2000) did not finish within 20 to 35
minutes on either three repos or two, so the whole state space of the per-repo
model has not been explored. A bounded variant,
[`z-spec/voice-selection-bounded.tex`](z-spec/voice-selection-bounded.tex), has
the same schemas and only smaller constants (two providers, two models, three
voices, three repos including `machine`); `fuzz -t` accepts it and ProB's
`-model_check` (`MAX_INITIALISATIONS` 20, `MAX_OPERATIONS` 3000, per-operation
`TIME_OUT` 60 s) did not finish in a 15 minute limit, so it produced no state
count and no counterexample. Two other runs did not finish in 15 minutes
either: the same schemas with three providers, three models and four voices,
and that larger catalogue without the `Refresh` and `PublicRead` compositions
(which ProB translates from `\semi`); the second of these showed that the
compositions are not the only cause. No exhaustive result exists for the
per-repo model; the next attempt should shrink the number of repos to two
including `machine`, or reduce the schemas' output components, which this
variant deliberately did not do. ProB's coverage report did confirm the operations
`Coherent`, `SetProvider`, `SetModel`, `SetVoice`, `ReadEmpty` and `PublicRead`
all fire ("ALL OPERATIONS COVERED"). The exhaustive result below, 113 states and
11835 transitions with no counterexample, is from the single-triple model
before the per-repo change; the findings that follow came from it, and the
per-repo invariant (`held` non-empty implies the machine default is held) is
checked by `fuzz -t` and asserted by tests, not by a completed model check.
Findings:

1. **Re-selecting the current provider reset the voice (first draft).** From
   `elevenlabs/v3/roger`, `SetProvider(elevenlabs)` returned to `matilda`.
   Designed for: `SetProviderSame` and `SetModelSame` are no-ops, matching the
   existing "re-publish is a no-op" behaviour for providers. The model
   extends that to models, which the existing code does not do (it resets the
   voice). See escalation 1.
2. **In the catalogue instance, `openai` has credentials available but its
   first model (`tts1`) has an empty roster, so it can never be selected;
   `elevenlabs/flash` has an empty roster, so it can never be the model.**
   The two causes are separate: an empty first-model roster makes a provider
   unusable (`SetProvider(openai)` returns `emptyRoster` when it holds
   credentials), and an empty roster of a non-first model makes only that model
   unselectable (`SetModel(flash)` returns `emptyRoster`). Designed for: the
   invariant requires a voice in the roster, so both are refused.
3. **Reachable triples are exactly the coherent triples of usable providers.**
   With the instance's catalogue there are five: `elevenlabs/v3/matilda`,
   `elevenlabs/v3/roger`, `polly/joanna`, `say/samantha` and
   `espeak/espeakDefault`. Of the 113 analysed states, one is the constants
   set-up state and 112 are the 32 empty-store states plus 80 states holding a
   triple whose provider is in the credential set (five triples, each in the 16
   credential sets that contain its provider).
   Designed for: this is the `Coherent` and `Daemon` invariant.
4. **A set request on an empty store was undefined in the first draft.**
   The ok operations had no case for it. Designed for: `Current` resolves the
   default when the store is empty, so every set request is defined, and the
   store is left holding the default even when the request is then refused.
5. **Credentials change while the daemon runs.** The first draft held the
   catalogue static and could not say what happens when a stored provider loses
   its credentials. The model now holds `creds` in the state and has
   `SetCredentials`: a held selection whose provider keeps its credentials is
   kept; otherwise the default is chosen again and the result is `reselected`;
   when nothing is usable the store is emptied and the result is
   `nothingUsable`. ProB exercised all three. The daemon runs this when its
   credentials are loaded and re-checks on every read.
6. **`rank` is a B keyword** (ProB warning). Renamed `pref` in the model.
7. **The empty store is read only internally.** `ReadEmpty` reports
   `nothingStored`; the public read runs `Default` first, so a client sees
   `nothingStored` never.

## Decisions and escalations

Decided by the leader (round 2):

1. **A same-model request keeps the current voice.** Today `mic:model` with the
   current model resets the voice to the roster's first; the model's
   `SetModelSame` keeps it, as `SetProviderSame` does for providers.
2. **An empty roster is refused with `emptyRoster`.** Today the code writes an
   empty voice, which the config treats as absent, and synthesis picks a
   provider default silently.

Decided during implementation:

1. **`NothingUsable` carries no triple.** The reply omits the triple in code
   and in the model (`answer! = \emptyset`); the unconstrained `cur!` is gone.
2. **Credentials are re-checked on every selection read.** The daemon validates
   the requested roster on first use and after credential changes. It can load
   another repository's preferences without contacting that provider.
3. **The selection is persisted by the daemon** in its own file,
   `voice-selection.json`, in the daemon's config directory (mode 0600): the
   machine default, its automatic flag and each repo's choice. An unavailable
   explicit triple remains saved. A malformed or unreadable file fails the
   request and remains untouched. Only a missing file starts a new store.
4. **A roster fetch failure is a fault, not a fallthrough.** A provider whose
   roster cannot be fetched (network) fails the request; the daemon does not
   fall to a lower-preference provider on a transient error. The wire reply is
   the generic `operation failed` fault, never a client rejection: only a
   malformed request or an unknown provider is rejected.

Open escalations: none.

Neither decision is a migration or compatibility question: the old path is
deleted, not bridged.

## Tests that assert the modeled properties

Each test is named for the property it asserts. All run in the default tier
unless stated.

| Test name | Property |
|---|---|
| `test_choice_model_belongs_to_provider` | `Coherent`: model in the provider's list, or empty for a modelless provider |
| `test_choice_voice_belongs_to_roster` | `Coherent`: voice in the roster of provider and model |
| `test_choice_rejects_unusable_provider` | `Coherent`: provider's first-model roster is not empty |
| `test_selection_holds_at_most_one_triple` | requests are serialized: no two write the store at once, and the file ends holding the one choice the daemon holds |
| `test_repos_hold_separate_choices` | `Daemon`, set operations: a set request changes the named repo only |
| `test_a_repo_with_no_choice_starts_from_the_machine_default` | `Current`: a repo with no choice reads the machine default |
| `test_a_read_for_a_repo_does_not_store_a_choice_for_it` | `Read` stores nothing |
| `test_the_first_default_is_stored_whichever_repo_asks` | `DefaultOk` |
| `test_a_repo_whose_provider_lost_credentials_remains_pinned` | `Credentials` preserves the repo choice |
| `test_roster_fetch_fault_leaves_the_held_selection_unchanged` | a fetch fault is not a transition |
| `test_roster_fetch_fault_on_load_keeps_the_stored_choice` | a roster fault keeps the stored choice |
| `test_roster_fetch_fault_is_a_fault_not_a_fall_through` | decision 4 |
| `test_unreadable_store_file_is_a_fault` and `test_failing_save_leaves_the_held_selection_unchanged` | a store fault leaves the held choices and the file as they were |
| `test_selection_provider_holds_credentials` | `Select`: a newly accepted provider has credentials |
| `test_set_on_empty_store_runs_default_first` | `Current`: a set request on an empty store applies to the default, and a refused one still stores the default |
| `test_set_on_empty_store_nothing_usable` | `NothingUsable` for every set request |
| `test_choice_is_never_partial` | the triple has no absent field after any request |
| `test_set_provider_cascades_model_and_voice` | `SetProviderOk` |
| `test_set_provider_same_is_noop` | `SetProviderSame`: model and voice kept |
| `test_set_provider_without_credentials_refused` | `SetProviderNoCredentials`: selection unchanged |
| `test_set_provider_empty_roster_refused` | `SetProviderEmptyRoster`: selection unchanged |
| `test_set_model_cascades_voice` | `SetModelOk` |
| `test_set_model_same_is_noop` | `SetModelSame` |
| `test_set_model_unknown_refused` | `SetModelUnknown`, including a model on a modelless provider |
| `test_set_model_empty_roster_refused` | `SetModelEmptyRoster` |
| `test_set_voice_keeps_provider_and_model` | `SetVoiceOk` |
| `test_set_voice_unknown_refused` | `SetVoiceUnknown` |
| `test_default_prefers_lowest_preference_usable_provider` | `DefaultOk`: the lowest-preference usable provider |
| `test_default_falls_through_to_lower_preference` | `DefaultOk`: with the preferred provider lacking credentials or a first-model roster, the next usable one is chosen |
| `test_default_held_changes_nothing` | `DefaultHeld` |
| `test_default_nothing_usable_reports` | `NothingUsable` |
| `test_read_never_returns_empty_selection` | `Read` after `Default`; `ReadEmpty` is internal only |
| `test_refused_request_leaves_held_selection_unchanged` | every refusal schema on a held selection |
| `test_credentials_kept_keeps_selection` | `SetCredentialsKept` |
| `test_credentials_lost_keeps_explicit_voice` | `Credentials` preserves the machine choice |
| `test_credentials_lost_reply_carries_reselected_flag` | `Automatic` reports a recomputed default |
| `test_missing_credentials_do_not_route_text_to_the_available_provider` | `Speech` refuses substitution; `OneRequestOverride` permits a named destination |
| `test_daemon_recovers_exact_voice_only_on_new_speech` | restored readiness permits new speech without replay |
| `test_credentials_lost_nothing_usable_empties_store` | `SetCredentialsNothingUsable` |
| `test_clients_hold_no_cascade` | architecture: no client imports the cascade or writes the three config fields |
| `test_select_voice_rpc_roundtrip` (e2e/subprocess tier) | one RPC, partial request in, whole triple out |

## Order of the implementation missions

1. **Choice value and daemon selection state**: `VoiceChoice`, the daemon
   selection with persistence, the cascade and the default. Tests: the
   `Coherent`, `Set*` and `Default` rows above. Everything else depends on it.
2. **The `select_voice` RPC and the client call**: the daemon handler and the
   client method, with the round-trip test. Depends on 1.
3. **Clients, in parallel**, each deleting its own cascade and config writes in
   the same change: the MCP tools, the CLI commands, the panel. Each depends
   on 2 and none on the others.
4. **Delete the shared cascade helpers and roster sentinels** that no client
   uses any more, and add `test_clients_hold_no_cascade`. Depends on 3.

The implementation design decides what to create, split or extract.
