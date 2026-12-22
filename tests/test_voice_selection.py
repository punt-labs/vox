"""The daemon-held voice selection: one coherent triple, changed as a whole.

Each test is named for the property of the voice-selection model in ``docs/`` it
asserts.
"""

from __future__ import annotations

import json
import threading
from typing import TYPE_CHECKING

import pytest
from _voice_catalogue import ALL_PROVIDERS, FakeCatalogue

from punt_vox.core.types.voice_selection import (
    SelectionResult,
    VoiceSelection,
    VoiceTriple,
)
from punt_vox.daemon.voice_selection.request import VoiceRequest
from punt_vox.daemon.voice_selection.selector import VoiceSelector
from punt_vox.daemon.voice_selection.store import SelectionStore

if TYPE_CHECKING:
    from pathlib import Path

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
    ) -> VoiceSelection:
        return self.selector.select(
            VoiceRequest(provider=provider, model=model, voice=voice)
        )

    def held(self) -> VoiceTriple:
        triple = self.ask().triple
        assert triple is not None
        return triple

    def stored(self) -> dict[str, str]:
        data: dict[str, str] = json.loads(self.path.read_text())
        return data


@pytest.fixture
def rig(tmp_path: Path) -> _Rig:
    return _Rig(tmp_path)


def test_selection_holds_at_most_one_triple(rig: _Rig) -> None:
    """Concurrent requests leave exactly one coherent triple, in memory and on disk."""
    requests: tuple[dict[str, str], ...] = (
        {"provider": "polly"},
        {"provider": "elevenlabs"},
        {"voice": "roger"},
        {"model": "v3"},
        {},
    )
    start = threading.Barrier(len(requests) * 4)

    def worker(fields: dict[str, str]) -> None:
        start.wait()
        rig.ask(**fields)

    threads = [
        threading.Thread(target=worker, args=(fields,)) for fields in requests * 4
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    held = rig.held()
    assert rig.stored() == {
        "provider": held.provider,
        "model": held.model,
        "voice": held.voice,
    }
    assert held in {
        ELEVEN_V3_MATILDA,
        VoiceTriple("elevenlabs", "v3", "roger"),
        VoiceTriple("polly", "", "joanna"),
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


def test_choice_is_never_partial_in_the_reply(rig: _Rig) -> None:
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


def test_credentials_lost_reselects(rig: _Rig) -> None:
    rig.ask(voice="roger")
    rig.catalogue.set_credentials({"polly", "say"})
    reply = rig.ask()
    assert reply.triple == VoiceTriple("polly", "", "joanna")
    assert rig.stored()["provider"] == "polly"


def test_credentials_lost_reply_carries_reselected_flag(rig: _Rig) -> None:
    rig.ask()
    rig.catalogue.set_credentials({"say"})
    lost = rig.ask()
    assert lost.reselected is True
    assert lost.result is SelectionResult.reselected
    assert rig.ask().reselected is False


def test_credentials_lost_on_a_set_request_flags_reselected(rig: _Rig) -> None:
    rig.ask(provider="elevenlabs")
    rig.catalogue.set_credentials({"polly", "say"})
    reply = rig.ask(provider="say")
    assert reply.reselected is True
    assert reply.result is SelectionResult.ok
    assert reply.triple == VoiceTriple("say", "", "samantha")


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
    reply = restarted.select(VoiceRequest())
    assert reply.triple == VoiceTriple("elevenlabs", "v3", "roger")


def test_load_rechecks_credentials(rig: _Rig) -> None:
    """A stored provider whose credentials are gone at startup is replaced."""
    rig.ask(voice="roger")
    rig.catalogue.set_credentials({"say"})
    restarted = VoiceSelector(rig.catalogue, SelectionStore(rig.path))
    reply = restarted.select(VoiceRequest())
    assert reply.triple == VoiceTriple("say", "", "samantha")
    assert reply.reselected is True


def test_a_stored_triple_the_catalogue_cannot_back_is_discarded(rig: _Rig) -> None:
    rig.path.write_text(
        json.dumps({"provider": "elevenlabs", "model": "v3", "voice": "gone"})
    )
    assert rig.held() == ELEVEN_V3_MATILDA


def test_request_names_at_most_one_field() -> None:
    with pytest.raises(ValueError, match="at most one"):
        VoiceRequest(provider="polly", voice="joanna")


def test_request_reads_the_wire_frame() -> None:
    request = VoiceRequest.from_wire({"type": "select_voice", "model": ""})
    assert request.is_read is False
    assert VoiceRequest.from_wire({"type": "select_voice"}).is_read is True


def test_request_rejects_a_non_string_field() -> None:
    with pytest.raises(ValueError, match="provider must be a string"):
        VoiceRequest.from_wire({"type": "select_voice", "provider": 3})


def test_request_unknown_provider_is_refused(rig: _Rig) -> None:
    with pytest.raises(ValueError, match="unknown provider"):
        rig.ask(provider="nowhere")
