"""The daemon-held voice selection: one coherent triple, changed as a whole.

Each test is named for the property of the voice-selection model in ``docs/`` it
asserts.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from _voice_catalogue import ALL_PROVIDERS, FakeCatalogue

from punt_vox.core.atomic_file import AtomicFile
from punt_vox.core.types.no_voice_error import NoVoiceAvailableError
from punt_vox.core.types.provider_errors import (
    ProviderAuthError,
    ProviderUnavailableError,
)
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.types.voice_request import (
    InvalidSelectionRequestError,
    SelectionRequest,
)
from punt_vox.core.types.voice_selection import (
    SelectionResult,
    VoiceSelection,
    VoiceTriple,
)
from punt_vox.daemon.voice_selection.request import VoiceRequest
from punt_vox.daemon.voice_selection.selector import VoiceSelector
from punt_vox.daemon.voice_selection.speech_defaults import SpeechDefaults
from punt_vox.daemon.voice_selection.store import SelectionStore

if TYPE_CHECKING:
    from collections.abc import Callable

ELEVEN_V3_MATILDA = VoiceTriple("elevenlabs", "v3", "matilda")


class _Rig:
    """A selector over the fake catalogue, with the store file it persists to."""

    def __init__(self, path: Path, creds: set[str] | None = None) -> None:
        self.catalogue = FakeCatalogue(set(ALL_PROVIDERS) if creds is None else creds)
        self.path = path / "voice-selection.json"
        self.selector = VoiceSelector(self.catalogue, SelectionStore(self.path))

    def ask(
        self,
        *,
        provider: str | None = None,
        model: str | None = None,
        voice: str | None = None,
        repo: str | None = None,
    ) -> VoiceSelection:
        return self.selector.select(
            VoiceRequest(
                SelectionRequest(provider=provider, model=model, voice=voice, repo=repo)
            )
        )

    def held(self, repo: str | None = None) -> VoiceTriple:
        triple = self.ask(repo=repo).triple
        assert triple is not None
        return triple

    def stored(self) -> dict[str, str]:
        """Return the machine default as the file holds it."""
        default: dict[str, str] = json.loads(self.path.read_text())["default"]
        return default

    def stored_repos(self) -> dict[str, dict[str, str]]:
        """Return each repo's own choice as the file holds it."""
        entries: list[dict[str, str]] = json.loads(self.path.read_text())["repos"]
        return {e["repo"]: {k: v for k, v in e.items() if k != "repo"} for e in entries}

    def restarted(self) -> VoiceSelector:
        return VoiceSelector(self.catalogue, SelectionStore(self.path))


@pytest.fixture
def rig(tmp_path: Path) -> _Rig:
    return _Rig(tmp_path)


def test_selection_holds_at_most_one_triple(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requests are serialized: two never write the store at once.

    The store write is slowed so that, without the selector's lock, a second
    request reaches it while the first is still inside.
    """
    inside = 0
    most = 0
    guard = threading.Lock()
    real_save: Callable[..., None] = SelectionStore.save

    def slow_save(store: SelectionStore, *args: object) -> None:
        nonlocal inside, most
        with guard:
            inside += 1
            most = max(most, inside)
        time.sleep(0.05)
        real_save(store, *args)
        with guard:
            inside -= 1

    monkeypatch.setattr(SelectionStore, "save", slow_save)
    requests: tuple[dict[str, str], ...] = (
        {"provider": "polly"},
        {"provider": "elevenlabs"},
        {"voice": "roger"},
        {"model": "v3"},
        {},
    )
    start = threading.Barrier(len(requests) * 2)

    def worker(fields: dict[str, str]) -> None:
        start.wait()
        rig.ask(**fields)

    threads = [
        threading.Thread(target=worker, args=(fields,)) for fields in requests * 2
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert most == 1
    held = rig.held()
    assert rig.stored() == {
        "provider": held.provider,
        "model": held.model,
        "voice": held.voice,
    }


def test_selection_provider_holds_credentials(rig: _Rig) -> None:
    rig.ask(provider="polly")
    assert rig.held().provider in rig.catalogue.credentialed()


def test_set_on_empty_store_runs_default_first(rig: _Rig) -> None:
    """A set request applies to the default; a refused one still stores it."""
    reply = rig.ask(voice="roger")
    assert reply.triple == VoiceTriple("elevenlabs", "v3", "roger")

    fresh = _Rig(rig.path.parent / "second")
    refused = fresh.ask(voice="nobody")
    assert refused.result is SelectionResult.unknown_voice
    assert fresh.stored() == {
        "provider": "elevenlabs",
        "model": "v3",
        "voice": "matilda",
    }


def test_set_on_empty_store_nothing_usable(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, creds=set())
    for fields in ({"provider": "polly"}, {"model": "v3"}, {"voice": "joanna"}, {}):
        reply = rig.ask(**fields)
        assert reply.result is SelectionResult.nothing_usable
        assert reply.triple is None


def test_choice_is_never_partial(rig: _Rig) -> None:
    reply = rig.ask(provider="polly")
    assert reply.triple is not None
    assert all((reply.triple.provider, reply.triple.voice))


def test_set_provider_cascades_model_and_voice(rig: _Rig) -> None:
    rig.ask(provider="espeak")
    reply = rig.ask(provider="elevenlabs")
    assert reply.result is SelectionResult.ok
    assert reply.triple == ELEVEN_V3_MATILDA


def test_set_provider_same_is_noop(rig: _Rig) -> None:
    rig.ask(voice="roger")
    reply = rig.ask(provider="elevenlabs")
    assert reply.triple == VoiceTriple("elevenlabs", "v3", "roger")
    assert reply.result is SelectionResult.ok


def test_set_provider_without_credentials_refused(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, creds={"polly", "say"})
    rig.ask(provider="polly")
    reply = rig.ask(provider="elevenlabs")
    assert reply.result is SelectionResult.no_credentials
    assert "ELEVENLABS_KEY is not set" in reply.message
    assert reply.triple == VoiceTriple("polly", "", "joanna")


def test_set_provider_empty_roster_refused(rig: _Rig) -> None:
    """openai holds credentials but its first model has no voices."""
    rig.ask(provider="polly")
    reply = rig.ask(provider="openai")
    assert reply.result is SelectionResult.empty_roster
    assert reply.triple == VoiceTriple("polly", "", "joanna")


def test_set_model_cascades_voice(rig: _Rig) -> None:
    rig.ask(voice="roger")
    reply = rig.ask(model="turbo")
    assert reply.result is SelectionResult.ok
    assert reply.triple == VoiceTriple("elevenlabs", "turbo", "george")


def test_set_model_same_is_noop(rig: _Rig) -> None:
    rig.ask(voice="roger")
    reply = rig.ask(model="v3")
    assert reply.result is SelectionResult.ok
    assert reply.triple == VoiceTriple("elevenlabs", "v3", "roger")


def test_set_model_unknown_refused(rig: _Rig) -> None:
    reply = rig.ask(model="v9")
    assert reply.result is SelectionResult.unknown_model
    assert reply.triple == ELEVEN_V3_MATILDA


def test_set_model_unknown_on_modelless_provider_refused(rig: _Rig) -> None:
    rig.ask(provider="polly")
    reply = rig.ask(model="v3")
    assert reply.result is SelectionResult.unknown_model
    assert reply.triple == VoiceTriple("polly", "", "joanna")


def test_set_model_empty_roster_refused(rig: _Rig) -> None:
    reply = rig.ask(model="flash")
    assert reply.result is SelectionResult.empty_roster
    assert reply.triple == ELEVEN_V3_MATILDA


def test_set_voice_keeps_provider_and_model(rig: _Rig) -> None:
    reply = rig.ask(voice="roger")
    assert reply.result is SelectionResult.ok
    assert reply.triple == VoiceTriple("elevenlabs", "v3", "roger")


def test_set_voice_unknown_refused(rig: _Rig) -> None:
    reply = rig.ask(voice="nova")
    assert reply.result is SelectionResult.unknown_voice
    assert reply.triple == ELEVEN_V3_MATILDA


def test_default_prefers_lowest_preference_usable_provider(rig: _Rig) -> None:
    assert rig.held() == ELEVEN_V3_MATILDA


@pytest.mark.parametrize(
    ("creds", "expected"),
    [
        ({"openai", "polly", "say", "espeak"}, VoiceTriple("polly", "", "joanna")),
        ({"openai", "say", "espeak"}, VoiceTriple("say", "", "samantha")),
        ({"espeak"}, VoiceTriple("espeak", "", "espeakDefault")),
    ],
)
def test_default_falls_through_to_lower_preference(
    tmp_path: Path, creds: set[str], expected: VoiceTriple
) -> None:
    """openai holds credentials in each case but cannot form a triple."""
    assert _Rig(tmp_path, creds=creds).held() == expected


def test_default_held_changes_nothing(rig: _Rig) -> None:
    rig.ask(provider="polly")
    assert rig.held() == VoiceTriple("polly", "", "joanna")
    assert rig.held() == VoiceTriple("polly", "", "joanna")


def test_default_nothing_usable_reports(tmp_path: Path) -> None:
    reply = _Rig(tmp_path, creds={"openai"}).ask()
    assert reply.result is SelectionResult.nothing_usable
    assert "no voice available" in reply.message


def test_read_never_returns_empty_selection(rig: _Rig) -> None:
    reply = rig.ask()
    assert reply.triple == ELEVEN_V3_MATILDA
    assert reply.result is SelectionResult.ok


def test_refused_request_leaves_held_selection_unchanged(rig: _Rig) -> None:
    rig.ask(voice="roger")
    before = rig.stored()
    refusals = (
        {"provider": "openai"},
        {"model": "v9"},
        {"model": "flash"},
        {"voice": "nova"},
    )
    for fields in refusals:
        assert rig.ask(**fields).result is not SelectionResult.ok
        assert rig.stored() == before
        assert rig.held() == VoiceTriple("elevenlabs", "v3", "roger")


def test_credentials_kept_keeps_selection(rig: _Rig) -> None:
    rig.ask(voice="roger")
    rig.catalogue.set_credentials({"elevenlabs", "polly"})
    reply = rig.ask()
    assert reply.triple == VoiceTriple("elevenlabs", "v3", "roger")
    assert reply.reselected is False


@pytest.mark.parametrize("repo", [None, "/work/a"])
@pytest.mark.parametrize(
    "fields", [{"provider": "elevenlabs"}, {"model": "v3"}, {"voice": "matilda"}]
)
async def test_explicit_same_value_pins_even_the_automatic_default(
    rig: _Rig, repo: str | None, fields: dict[str, str]
) -> None:
    assert rig.held(repo) == ELEVEN_V3_MATILDA
    assert rig.ask(repo=repo, **fields).result is SelectionResult.ok
    before = rig.path.read_bytes()
    rig.catalogue.set_credentials({"polly"})
    for selector in (rig.selector, rig.restarted()):
        reply = selector.held_for(repo)
        assert reply.result is SelectionResult.no_credentials
        assert reply.triple == ELEVEN_V3_MATILDA
        assert "ELEVENLABS_KEY" in reply.message
        with pytest.raises(NoVoiceAvailableError, match="elevenlabs"):
            await SpeechDefaults(selector).fill(SynthesisSpec(repo=repo))
        assert rig.path.read_bytes() == before
    rig.catalogue.set_credentials({"elevenlabs", "polly"})
    filled = await SpeechDefaults(selector).fill(SynthesisSpec(repo=repo))
    assert (filled.provider, filled.model, filled.voice) == (
        "elevenlabs",
        "v3",
        "matilda",
    )


def test_offline_repo_survives_other_writes_and_recovers_exact_choice(
    rig: _Rig,
) -> None:
    rig.ask(repo="/work/a", model="turbo")
    chosen = rig.ask(repo="/work/a", voice="sarah")
    rig.catalogue.set_credentials({"polly", "say"})
    rig.selector = rig.restarted()
    assert rig.ask(repo="/work/b", provider="say").result is SelectionResult.ok
    assert (
        rig.ask(repo="/work/a", voice="joanna").result is SelectionResult.no_credentials
    )
    assert rig.stored_repos()["/work/a"]["voice"] == "sarah"
    rig.catalogue.set_credentials(set(ALL_PROVIDERS))
    assert rig.ask(repo="/work/a") == chosen
    assert rig.held("/work/b").provider == "say"


def test_credentials_lost_keeps_explicit_voice(rig: _Rig) -> None:
    rig.ask(voice="roger")
    rig.catalogue.set_credentials({"polly", "say"})
    reply = rig.ask()
    assert reply.result is SelectionResult.no_credentials
    assert reply.triple == VoiceTriple("elevenlabs", "v3", "roger")
    assert rig.stored()["provider"] == "elevenlabs"


async def test_per_call_key_uses_only_the_saved_provider(rig: _Rig) -> None:
    rig.ask(voice="roger")
    before = rig.path.read_bytes()
    rig.catalogue.set_credentials({"polly"})
    defaults = SpeechDefaults(rig.selector)
    filled = await defaults.fill(SynthesisSpec(api_key="test-only"))
    assert (filled.provider, filled.model, filled.voice) == (
        "elevenlabs",
        "v3",
        "roger",
    )
    assert rig.path.read_bytes() == before
    with pytest.raises(NoVoiceAvailableError):
        await defaults.fill(SynthesisSpec())


async def test_one_shot_switch_does_not_depend_on_old_roster(rig: _Rig) -> None:
    rig.ask(voice="roger")
    before = rig.path.read_bytes()
    rig.catalogue.fail_roster("elevenlabs", "v3", ValueError("roster down"))
    defaults = SpeechDefaults(rig.restarted())
    other = SynthesisSpec(provider="polly")
    assert await defaults.fill(other) == other
    assert rig.path.read_bytes() == before


def test_credentials_lost_reply_carries_reselected_flag(rig: _Rig) -> None:
    rig.ask()
    rig.catalogue.set_credentials({"say"})
    rig.selector = rig.restarted()
    lost = rig.ask()
    assert lost.reselected is True
    assert lost.result is SelectionResult.reselected
    assert rig.ask().reselected is False


def test_automatic_empty_roster_reports_voice_problem_not_missing_key(
    tmp_path: Path,
) -> None:
    rig = _Rig(tmp_path, creds={"elevenlabs"})
    assert rig.held() == ELEVEN_V3_MATILDA
    rig.catalogue.empty_roster("elevenlabs", "v3")
    reply = rig.restarted().held_for(None)
    assert reply.result is SelectionResult.nothing_usable
    assert "elevenlabs: its first model has no voices" in reply.message
    assert "ELEVENLABS_KEY" not in reply.message


def test_automatic_retired_voice_reselects_within_working_provider(rig: _Rig) -> None:
    gone = VoiceTriple("elevenlabs", "v3", "withdrawn")
    rig.path.write_text(
        json.dumps({"default": gone.to_record(), "automatic": True, "repos": []})
    )
    reply = rig.ask()
    assert reply.result is SelectionResult.reselected
    assert reply.triple == ELEVEN_V3_MATILDA


def test_automatic_roster_auth_refusal_preserves_http_reason(tmp_path: Path) -> None:
    rig = _Rig(tmp_path, creds={"elevenlabs"})
    assert rig.held() == ELEVEN_V3_MATILDA
    rig.catalogue.fail_roster(
        "elevenlabs", "v3", ProviderAuthError.rejected("elevenlabs", 401)
    )
    selector = rig.restarted()
    reply = selector.held_for(None)
    assert reply.result is SelectionResult.nothing_usable
    assert "HTTP 401" in reply.message
    assert "ELEVENLABS_KEY" not in reply.message
    assert "Your choice is saved" not in reply.message
    assert "HTTP 401" in selector.held_for(None).message
    rig.catalogue.heal_rosters()
    assert selector.held_for(None).triple == ELEVEN_V3_MATILDA


def test_automatic_selection_skips_rejected_gate_without_losing_other_candidates(
    rig: _Rig,
) -> None:
    rig.catalogue.fail_roster(
        "elevenlabs", "v3", ProviderAuthError.rejected("elevenlabs", 401)
    )
    assert rig.held() == VoiceTriple("polly", "", "joanna")


def test_explicit_switch_while_offline_supersedes_saved_choice(rig: _Rig) -> None:
    rig.ask(provider="elevenlabs")
    rig.catalogue.set_credentials({"polly", "say"})
    reply = rig.ask(provider="say")
    assert reply.reselected is False
    assert reply.result is SelectionResult.ok
    assert reply.triple == VoiceTriple("say", "", "samantha")
    rig.catalogue.set_credentials(set(ALL_PROVIDERS))
    assert rig.restarted().held_for(None) == reply


def test_credentials_lost_nothing_usable_empties_store(rig: _Rig) -> None:
    rig.ask()
    rig.catalogue.set_credentials({"openai"})
    reply = rig.ask()
    assert reply.result is SelectionResult.nothing_usable
    assert reply.triple is None
    assert reply.reselected is False
    assert not rig.path.exists()


def test_selection_survives_a_restart(rig: _Rig) -> None:
    rig.ask(voice="roger")
    restarted = VoiceSelector(rig.catalogue, SelectionStore(rig.path))
    reply = restarted.select(VoiceRequest(SelectionRequest()))
    assert reply.triple == VoiceTriple("elevenlabs", "v3", "roger")


def test_load_rechecks_credentials(rig: _Rig) -> None:
    """A stored provider whose credentials are gone at startup stays pinned."""
    rig.ask(voice="roger")
    rig.catalogue.set_credentials({"say"})
    restarted = VoiceSelector(rig.catalogue, SelectionStore(rig.path))
    reply = restarted.select(VoiceRequest(SelectionRequest()))
    assert reply.triple == VoiceTriple("elevenlabs", "v3", "roger")
    assert reply.result is SelectionResult.no_credentials
    assert not reply.reselected


def _store_file(path: Path, default: VoiceTriple, repo: str, own: VoiceTriple) -> None:
    """Write a store file holding *default* and one repo's own choice."""
    path.write_text(
        json.dumps(
            {
                "default": default.to_record(),
                "repos": [{"repo": repo, **own.to_record()}],
            }
        )
    )


def test_stored_choices_with_lost_credentials_survive_load(
    tmp_path: Path,
) -> None:
    """A restart with the stored providers' keys gone does not fault.

    Neither the default nor the repo's own choice is replaced by a live one.
    """
    rig = _Rig(tmp_path, creds={"say"})
    _store_file(
        rig.path,
        ELEVEN_V3_MATILDA,
        "/work/a",
        VoiceTriple("polly", "", "joanna"),
    )

    before = rig.path.read_bytes()
    reply = rig.ask(repo="/work/a")
    assert reply.triple == VoiceTriple("polly", "", "joanna")
    assert reply.result is SelectionResult.no_credentials
    assert rig.held() == ELEVEN_V3_MATILDA
    assert rig.path.read_bytes() == before


def test_stored_choices_with_lost_credentials_and_nothing_usable_report_it(
    tmp_path: Path,
) -> None:
    rig = _Rig(tmp_path, creds=set())
    _store_file(
        rig.path, ELEVEN_V3_MATILDA, "/work/a", VoiceTriple("polly", "", "joanna")
    )

    reply = rig.ask(repo="/work/a")

    assert reply.result is SelectionResult.no_credentials
    assert reply.triple == VoiceTriple("polly", "", "joanna")


def test_a_repo_choice_with_lost_credentials_stays_unavailable_after_load(
    tmp_path: Path,
) -> None:
    rig = _Rig(tmp_path, creds={"elevenlabs", "say"})
    _store_file(
        rig.path, ELEVEN_V3_MATILDA, "/work/a", VoiceTriple("polly", "", "joanna")
    )

    first = rig.ask(repo="/work/a")
    second = rig.ask(repo="/work/a")

    assert first.triple == VoiceTriple("polly", "", "joanna")
    assert first.result is SelectionResult.no_credentials
    assert first == second
    assert rig.held() == ELEVEN_V3_MATILDA


def test_each_repo_reports_its_own_unavailability_until_recovery(
    tmp_path: Path,
) -> None:
    """Each requester sees the missing credentials for its own destination."""
    rig = _Rig(tmp_path, creds={"say"})
    _store_file(
        rig.path, ELEVEN_V3_MATILDA, "/work/a", VoiceTriple("polly", "", "joanna")
    )

    first_for_a = rig.ask(repo="/work/a")
    first_for_b = rig.ask(repo="/work/b")
    again_for_a = rig.ask(repo="/work/a")
    again_for_b = rig.ask(repo="/work/b")

    assert first_for_a == again_for_a
    assert first_for_b == again_for_b
    assert "POLLY_KEY" in first_for_a.message
    assert "ELEVENLABS_KEY" in first_for_b.message


def test_a_provider_gate_refusal_on_load_preserves_the_choice(tmp_path: Path) -> None:
    """The gate can refuse a roster fetch the credential check let through."""
    rig = _Rig(tmp_path)
    rig.ask(provider="polly")
    gate = ProviderUnavailableError("POLLY gate refused")
    rig.catalogue.fail_roster("polly", "", gate)

    selector = rig.restarted()
    reply = selector.held_for(None)
    assert reply.triple == VoiceTriple("polly", "", "joanna")
    assert reply.result is SelectionResult.no_credentials
    rig.catalogue.heal_rosters()
    assert selector.held_for(None).result is SelectionResult.ok


def test_provider_auth_failure_reports_the_real_cause_and_recovers(rig: _Rig) -> None:
    saved = rig.ask(voice="roger")
    failure = ProviderAuthError.rejected("elevenlabs", 401)
    rig.catalogue.fail_roster("elevenlabs", "v3", failure)
    selector = rig.restarted()
    refused = selector.held_for(None)
    assert refused.triple == saved.triple
    assert refused.result is SelectionResult.no_credentials
    assert "HTTP 401" in refused.message
    rig.catalogue.heal_rosters()
    assert selector.held_for(None) == saved


def test_unbacked_choice_never_authorizes_another_voice(rig: _Rig) -> None:
    gone = VoiceTriple("elevenlabs", "v3", "gone")
    _store_file(rig.path, gone, "/work/a", ELEVEN_V3_MATILDA)
    before = rig.path.read_bytes()
    reply = rig.ask()
    assert reply.triple == gone
    assert reply.result is SelectionResult.empty_roster
    assert rig.path.read_bytes() == before


@pytest.mark.parametrize(
    ("saved", "spec", "expected"),
    [
        (
            VoiceTriple("elevenlabs", "v3", "gone"),
            SynthesisSpec(voice="roger"),
            VoiceTriple("elevenlabs", "v3", "roger"),
        ),
        (
            VoiceTriple("elevenlabs", "gone", "sarah"),
            SynthesisSpec(model="turbo"),
            VoiceTriple("elevenlabs", "turbo", "sarah"),
        ),
        (
            VoiceTriple("elevenlabs", "gone", "gone"),
            SynthesisSpec(model="turbo", voice="george"),
            VoiceTriple("elevenlabs", "turbo", "george"),
        ),
    ],
)
async def test_one_shot_replacement_uses_effective_triple_without_saving(
    rig: _Rig, saved: VoiceTriple, spec: SynthesisSpec, expected: VoiceTriple
) -> None:
    _store_file(rig.path, saved, "/work/a", ELEVEN_V3_MATILDA)
    before = rig.path.read_bytes()
    defaults = SpeechDefaults(rig.selector)
    assert (await defaults.fill(spec)).spoken_with() == expected.to_record()
    with pytest.raises(NoVoiceAvailableError):
        await defaults.fill(SynthesisSpec())
    with pytest.raises(NoVoiceAvailableError):
        await defaults.fill(SynthesisSpec(voice="still-gone"))
    rig.catalogue.set_credentials({"polly"})
    with pytest.raises(NoVoiceAvailableError, match="ELEVENLABS_KEY"):
        await defaults.fill(spec)
    assert rig.path.read_bytes() == before


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"voice": "roger"}, VoiceTriple("elevenlabs", "v3", "roger")),
        ({"model": "turbo"}, VoiceTriple("elevenlabs", "turbo", "george")),
    ],
)
def test_explicit_repair_of_a_withdrawn_voice(
    rig: _Rig, fields: dict[str, str], expected: VoiceTriple
) -> None:
    gone = VoiceTriple("elevenlabs", "v3", "gone")
    _store_file(rig.path, ELEVEN_V3_MATILDA, "/work/a", gone)
    assert rig.ask(repo="/work/a").result is SelectionResult.empty_roster
    assert (
        rig.ask(repo="/work/a", provider="elevenlabs").result is not SelectionResult.ok
    )
    assert rig.held("/work/a") == gone
    assert rig.ask(repo="/work/a", **fields).result is SelectionResult.ok
    assert rig.restarted().held_for("/work/a").triple == expected
    assert rig.held() == ELEVEN_V3_MATILDA


def test_request_names_at_most_one_field() -> None:
    with pytest.raises(ValueError, match="at most one"):
        SelectionRequest(provider="polly", voice="joanna")


def test_request_reads_the_wire_frame() -> None:
    named = VoiceRequest.from_wire({"type": "select_voice", "model": ""})
    assert named.repo is None
    assert SelectionRequest(model="").is_read is False
    assert SelectionRequest().is_read is True


def test_request_rejects_a_non_string_field() -> None:
    with pytest.raises(ValueError, match="provider must be a string"):
        VoiceRequest.from_wire({"type": "select_voice", "provider": 3})


def test_request_unknown_provider_is_refused(rig: _Rig) -> None:
    with pytest.raises(ValueError, match="Unknown provider"):
        rig.ask(provider="nowhere")


def test_roster_fetch_fault_leaves_the_held_selection_unchanged(rig: _Rig) -> None:
    rig.ask(voice="roger")
    before = rig.path.read_text()
    rig.catalogue.fail_roster("elevenlabs", "turbo", ValueError("provider is down"))

    with pytest.raises(ValueError, match="provider is down"):
        rig.ask(model="turbo")

    assert rig.path.read_text() == before
    rig.catalogue.heal_rosters()
    assert rig.held() == VoiceTriple("elevenlabs", "v3", "roger")


def test_roster_fetch_fault_on_load_keeps_the_stored_choice(rig: _Rig) -> None:
    """A fetch that fails while backing the stored triple is not "unbacked".

    The default (elevenlabs) still answers, so discarding the stored polly
    choice would go unnoticed: the daemon would quietly speak with another voice.
    """
    rig.ask(provider="polly")
    before = rig.path.read_text()
    rig.catalogue.fail_roster("polly", "", ValueError("provider is down"))

    with pytest.raises(ValueError, match="provider is down"):
        rig.restarted().select(VoiceRequest(SelectionRequest()))

    assert rig.path.read_text() == before
    rig.catalogue.heal_rosters()
    reply = rig.restarted().select(VoiceRequest(SelectionRequest()))
    assert reply.triple == VoiceTriple("polly", "", "joanna")


def test_roster_fetch_fault_is_a_fault_not_a_fall_through(rig: _Rig) -> None:
    """The default never skips a provider whose roster could not be fetched."""
    rig.catalogue.fail_roster("elevenlabs", "v3", LookupError("no such voice list"))

    with pytest.raises(LookupError):
        rig.ask()

    assert not rig.path.exists()


def test_unreadable_store_file_is_a_fault(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.ask(voice="roger")
    before = rig.path.read_text()
    real_read = Path.read_text

    def unreadable(
        path: Path,
        encoding: str | None = None,
        errors: str | None = None,
        newline: str | None = None,
    ) -> str:
        if path == rig.path:
            raise PermissionError(13, "Permission denied", str(path))
        return real_read(path, encoding, errors, newline)

    monkeypatch.setattr(Path, "read_text", unreadable)

    with pytest.raises(PermissionError):
        rig.restarted().select(VoiceRequest(SelectionRequest()))

    monkeypatch.undo()
    assert rig.path.read_text() == before


@pytest.mark.parametrize("damaged", [b"\xff\xfe not utf-8 \x80", b"{", b""])
def test_damaged_store_cannot_authorize_fallback(rig: _Rig, damaged: bytes) -> None:
    rig.ask(voice="roger")
    rig.path.write_bytes(damaged)

    restarted = rig.restarted()
    with pytest.raises(ValueError):
        restarted.select(VoiceRequest(SelectionRequest()))
    assert rig.path.read_bytes() == damaged


def test_a_surviving_default_needs_no_roster_fetch_when_a_repo_choice_is_lost(
    rig: _Rig,
) -> None:
    rig.ask(repo="/work/a", provider="polly")
    rig.catalogue.set_credentials({"elevenlabs", "say"})
    rig.catalogue.fail_roster("elevenlabs", "v3", ValueError("outage"))

    reply = rig.ask(repo="/work/a")

    assert reply.triple == VoiceTriple("polly", "", "joanna")
    assert reply.result is SelectionResult.no_credentials


def test_a_surviving_default_is_kept_when_no_first_model_roster_has_a_voice(
    rig: _Rig,
) -> None:
    rig.ask(model="turbo")
    rig.ask(repo="/work/a", provider="say")
    rig.catalogue.set_credentials({"elevenlabs"})
    rig.catalogue.empty_roster("elevenlabs", "v3")

    reply = rig.ask(repo="/work/a")

    assert reply.triple == VoiceTriple("say", "", "samantha")
    assert reply.result is SelectionResult.no_credentials
    assert rig.stored()["model"] == "turbo"


def test_failing_save_leaves_the_held_selection_unchanged(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.ask()
    before = rig.path.read_text()

    def full_disk(file: AtomicFile, text: str, *, mode: int | None = None) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(AtomicFile, "replace", full_disk)
    with pytest.raises(OSError, match="No space"):
        rig.ask(voice="roger")

    monkeypatch.undo()
    assert rig.path.read_text() == before
    assert rig.held() == ELEVEN_V3_MATILDA


def test_repos_hold_separate_choices(rig: _Rig) -> None:
    rig.ask(repo="/work/a", provider="polly")
    rig.ask(repo="/work/b", voice="roger")

    assert rig.held("/work/a") == VoiceTriple("polly", "", "joanna")
    assert rig.held("/work/b") == VoiceTriple("elevenlabs", "v3", "roger")
    assert rig.held() == ELEVEN_V3_MATILDA
    assert rig.stored_repos() == {
        "/work/a": {"provider": "polly", "model": "", "voice": "joanna"},
        "/work/b": {"provider": "elevenlabs", "model": "v3", "voice": "roger"},
    }


def test_a_set_request_with_a_repo_leaves_the_machine_default(rig: _Rig) -> None:
    rig.ask(repo="/work/a", provider="say")

    assert rig.held() == ELEVEN_V3_MATILDA


def test_a_repo_with_no_choice_starts_from_the_machine_default(rig: _Rig) -> None:
    rig.ask(provider="say")

    reply = rig.ask(repo="/work/new")

    assert reply.triple == VoiceTriple("say", "", "samantha")


def test_a_read_for_a_repo_does_not_store_a_choice_for_it(rig: _Rig) -> None:
    rig.ask(repo="/work/new")

    assert rig.stored_repos() == {}


def test_the_first_default_is_stored_whichever_repo_asks(rig: _Rig) -> None:
    rig.ask(repo="/work/first")

    assert rig.stored() == {"provider": "elevenlabs", "model": "v3", "voice": "matilda"}


def test_a_repo_follows_the_default_until_it_has_a_choice_of_its_own(
    rig: _Rig,
) -> None:
    rig.ask(repo="/work/a", provider="polly")
    rig.ask(provider="say")

    assert rig.held("/work/a") == VoiceTriple("polly", "", "joanna")
    assert rig.held("/work/b") == VoiceTriple("say", "", "samantha")


def test_a_repo_whose_provider_lost_credentials_remains_pinned(
    rig: _Rig,
) -> None:
    rig.ask(repo="/work/a", voice="roger")
    rig.catalogue.set_credentials({"polly", "say"})

    reply = rig.ask(repo="/work/a")

    assert reply.triple == VoiceTriple("elevenlabs", "v3", "roger")
    assert not reply.reselected
    assert reply.result is SelectionResult.no_credentials
    assert rig.stored_repos()["/work/a"]["voice"] == "roger"


def test_repo_choices_survive_a_restart(rig: _Rig) -> None:
    rig.ask(repo="/work/a", provider="polly")

    reply = rig.restarted().select(VoiceRequest(SelectionRequest(repo="/work/a")))

    assert reply.triple == VoiceTriple("polly", "", "joanna")


@pytest.mark.parametrize("repo", ["", ".", "repo", "work/a", "./work/a"])
def test_request_rejects_a_repo_that_is_not_an_absolute_path(repo: str) -> None:
    with pytest.raises(InvalidSelectionRequestError, match="absolute path"):
        SelectionRequest(repo=repo)
    with pytest.raises(InvalidSelectionRequestError, match="absolute path"):
        VoiceRequest.from_wire({"type": "select_voice", "repo": repo})


@pytest.mark.parametrize(
    "spelling", ["/work/a/", "/work//a", "/work/./a", "/work/b/../a", "//work/a"]
)
def test_request_normalizes_every_spelling_of_a_repo_to_one_key(spelling: str) -> None:
    assert SelectionRequest(repo=spelling).root == "/work/a"


def test_spellings_of_one_repo_share_one_choice(rig: _Rig) -> None:
    rig.ask(repo="/work/a/", provider="polly")

    assert rig.ask(repo="/work/b/../a").triple == VoiceTriple("polly", "", "joanna")


def test_request_wire_frame_names_only_what_was_given() -> None:
    assert SelectionRequest(model="", repo="/work/a").to_wire() == {
        "type": "select_voice",
        "model": "",
        "repo": "/work/a",
    }
    assert SelectionRequest().to_wire() == {"type": "select_voice"}


def test_request_reads_the_repo_from_the_wire_frame() -> None:
    request = VoiceRequest.from_wire({"type": "select_voice", "repo": "/work/a"})
    assert request.repo == "/work/a"


def test_reading_the_held_choice_for_speech_does_not_consume_the_notice(
    tmp_path: Path,
) -> None:
    """The same refusal remains visible to speech and interactive requests."""
    rig = _Rig(tmp_path, creds={"say"})
    _store_file(
        rig.path, ELEVEN_V3_MATILDA, "/work/a", VoiceTriple("polly", "", "joanna")
    )

    speech = rig.selector.held_for("/work/a")
    shown = rig.ask(repo="/work/a")

    assert shown == speech
    assert shown.result is SelectionResult.no_credentials
