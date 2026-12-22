# Voice selection: one daemon-owned choice

Provider, model and voice are nested choices. A voice belongs to a provider
and, for some providers, to a model within it. The selection is therefore one
value, a triple, and it changes as a whole. The formal model is
[`z-spec/voice-selection.tex`](z-spec/voice-selection.tex).

## Problem

The MCP tools (`mcp/switches.py`), the CLI (`cli/commands/provider.py`,
`model.py`, `voice.py`) and the panel (`panel/panel_settings.py`) each fetch the
voice roster from the daemon, apply the cascade rules from `core/cascade.py`
themselves, and write the config file. Three clients hold the same rules, each
with its own error handling and race handling. A user must set all three
fields, and a fresh install has no defined working combination.

## Design

### The daemon owns the selection

The daemon holds one `VoiceChoice` (provider, model, voice) and persists it.
The persisted choice is the only copy of the selection; the config files are
written by the daemon alone, as invariant 10 in `docs/WORKFLOW.md` requires.

`VoiceChoice` is one frozen value class that replaces the loose provider, model,
voice, language and rate fields that clients pass around today. Its invariants
are the ones in the `Coherent` schema:

- the provider is usable: its credentials work and the roster of its first
  model is not empty;
- the model belongs to the provider; a provider with no models has the empty
  model;
- the voice belongs to the roster of that provider and model.

A `VoiceChoice` that breaks any of these cannot be constructed. The triple is
never partial.

### One RPC

One daemon RPC, `select_voice`, takes a partial choice and returns the whole
triple. The request carries at most one field: a provider, a model or a voice,
or none. The reply is the full `VoiceChoice` plus a result code.

| Request | Effect | Model operation |
|---|---|---|
| provider | model and voice cascade to that provider's first model and first voice | `SetProvider` |
| model | voice cascades to the first voice of the new roster | `SetModel` |
| voice | provider and model are kept | `SetVoice` |
| none | return the current choice; if nothing is stored, choose the default first | `Read`, `Default` |

The cascade rules move from `core/cascade.py` into the daemon. The
roster-fetch error sentinels (`RosterError`, `RosterRejectedError`) and
`fetch_first_voice` leave the clients; the daemon already owns the roster.
Listing (what providers, models and voices exist) stays a read RPC; the
clients show it, they do not combine it.

### The default

When nothing is stored the daemon chooses the usable provider of lowest
preference (elevenlabs, openai, polly, say, espeak), its first model and its
first voice, stores it, and returns it. A user who sets nothing gets a working
voice. `Default` is part of every read, so no client ever sees an empty
selection.

### Thin clients

The MCP tools, the CLI commands and the panel each build the partial request,
send it, and show the reply. They hold no cascade logic, no roster, no config
writer for these three fields and no race handling. The panel's mid-fetch
provider check disappears: the daemon serializes selection changes, and the
reply is the confirmed state the panel shows.

### Failure modes and what each client shows

| Failure | Model result | Selection | Client shows |
|---|---|---|---|
| Provider has no working credentials | `noCredentials` | unchanged | The reply's message naming the provider and the missing credential. MCP: `{"error": ...}`. CLI: failure exit and message. Panel: notice band. |
| Provider or model whose roster is empty | `emptyRoster` | unchanged | The same, naming the provider and model. The current code would write an empty voice; the design refuses. |
| Model not in the provider's list | `unknownModel` | unchanged | The error with the provider's model list. |
| Voice not in the roster | `unknownVoice` | unchanged | The error with the roster. |
| No usable provider at all | `nothingUsable` | empty | Every client shows "no voice available: set a provider's credentials" and the list of providers with the reason each is unusable. Synthesis falls to chimes. |
| Daemon down | none (the model has no client) | unchanged, held by the daemon | The existing connection error, as every daemon call shows it today. No client writes a fallback selection to disk. |

A refused request never changes the selection. A request naming what is
already selected (same provider, same model) changes nothing and keeps the
chosen voice.

## Findings from the model

The specification is `fuzz -t` clean. ProB (`-model_check`, 7 states, 103
transitions) found no counterexample and covered every operation. A random
animation run exhibited `ok`, `noCredentials`, `unknownModel` and
`unknownVoice`; `emptyRoster` and `nothingUsable` are defined by the model but
were not exhibited in that run. Findings:

1. **Re-selecting the current provider reset the voice (first draft).** From
   `elevenlabs/v3/roger`, `SetProvider(elevenlabs)` returned to `matilda`.
   Designed for: `SetProviderSame` and `SetModelSame` are no-ops, matching the
   existing "re-publish is a no-op" behaviour for providers. The model
   extends that to models, which the existing code does not do (it resets the
   voice). See escalation 1.
2. **A credentialed provider whose first model has an empty roster is
   unselectable.** `elevenlabs/flash` (empty roster) and every `openai` state
   (no credentials in the model's catalogue) are unreachable. Designed for: the invariant
   requires a voice in the roster, so the request is refused with
   `emptyRoster`. See escalation 2.
3. **Reachable states are exactly the coherent triples of usable providers.**
   Five triples, plus the empty state before `Default`. Designed for: this is
   the `Coherent` invariant.
4. **The empty state is never readable.** `Read` is enabled only after
   `Default`. Designed for: `Default` runs inside every read.
5. **The model's catalogue is static; real credentials change.** If a stored
   provider later loses its credentials, the stored triple is no longer
   coherent against the catalogue. The model cannot express this. Designed
   for in the implementation: the daemon re-checks the stored choice when it
   loads it and on every read; a stored provider that is no longer usable
   triggers `Default` and the reply carries a `reselected` flag so the client
   can say the voice changed. Test below.
6. **`rank` is a B keyword** (ProB warning). Renamed `pref` in the model.

## Escalations to the operator

1. **Same-model request keeps the voice.** Today `mic:model` with the current
   model resets the voice to the roster's first. Recommendation: keep the
   voice (no-op), as for providers.
2. **An empty roster refuses the selection.** Today the code writes an empty
   voice, which the config treats as absent, and synthesis picks a provider
   default silently. Recommendation: refuse with `emptyRoster`, so the
   selection is always complete.

Neither is a migration or compatibility question: the old path is deleted, not
bridged.

## Tests that assert the modeled properties

Each test is named for the property it asserts. All run in the default tier
unless stated.

| Test name | Property |
|---|---|
| `test_choice_model_belongs_to_provider` | `Coherent`: model in the provider's list, or empty for a modelless provider |
| `test_choice_voice_belongs_to_roster` | `Coherent`: voice in the roster of provider and model |
| `test_choice_rejects_unusable_provider` | `Coherent`: provider must be usable |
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
| `test_default_prefers_lowest_preference_usable_provider` | `DefaultOk`: openai without credentials is skipped |
| `test_default_nothing_usable_reports` | `DefaultNothingUsable` |
| `test_read_never_returns_empty_selection` | `Read` after `Default` |
| `test_refused_request_leaves_selection_unchanged` | every `Xi` error schema |
| `test_stored_provider_losing_credentials_reselects` | finding 5 |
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
