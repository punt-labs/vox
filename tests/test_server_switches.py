"""Tests for the three switch MCP tools -- model, provider, voice.

Each tool is a humble object: driven directly with an in-memory session and
config-dir factory, plus (for VoiceTool) an in-memory voxd client fake. No
daemon, no socket. Asserts:

* the no-arg path returns ``{"available", "current"}`` for model/provider and
  ``{"provider", "current", "available", "featured"}`` for voice;
* the name-given path writes to the session AND to the config file, matching
  the ``ConfigStore.write_fields`` choke-point the CLI already uses;
* shorthand resolution on ``mic:model``, closed-enum rejection on
  ``mic:provider`` (schema layer is tested in ``test_switches_schema.py``);
* a daemon fault on the voice roster returns ``{"error": ...}``, matching
  every other tool's contract.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, Self, cast, final
from unittest.mock import MagicMock

import pytest

from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.config import ConfigStore
from punt_vox.core.seed_notices import SeedNotices
from punt_vox.core.voice_target import VoiceTarget
from punt_vox.mcp.switches import ModelTool, ProviderTool, VoiceTool

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.client.sync import VoxClientSync
    from punt_vox.mcp.session_config import SessionConfig


@final
class _FakeSession:
    """A minimal SessionConfig: mutable voice/provider/model + refresh counter.

    Mirrors just the fields the switch tools touch, so a test can drive the
    tools without importing ``session_config.SessionConfig`` (which pulls the whole
    module import graph and its module-level singleton).
    """

    __slots__ = ("model", "provider", "refreshes", "voice")
    voice: str | None
    provider: str | None
    model: str | None
    refreshes: int

    def __new__(
        cls,
        voice: str | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> Self:
        self = super().__new__(cls)
        self.voice = voice
        self.provider = provider
        self.model = model
        self.refreshes = 0
        return self

    def refresh_from_config(self, *, strict: bool = False) -> None:
        self.refreshes += 1


def _session_provider(
    session: _FakeSession,
) -> Callable[[], SessionConfig]:
    """Return a callable typed as producing SessionConfig -- casts at the seam."""
    return cast("Callable[[], SessionConfig]", lambda: session)


def _client_factory(client: MagicMock) -> Callable[[], VoxClientSync]:
    """Return a callable typed as producing VoxClientSync -- casts at the seam."""
    return cast("Callable[[], VoxClientSync]", lambda: client)


def _tools(
    session: _FakeSession,
    tmp_path: Path,
    voices: list[str] | None = None,
    voices_by_provider: dict[str, list[str]] | None = None,
) -> tuple[ModelTool, ProviderTool, VoiceTool]:
    """Build the three tools wired to *session*, *tmp_path*, and a voices fake.

    ``voices`` gives the default voice list. ``voices_by_provider`` lets a
    test supply distinct rosters per provider so cascade tests can verify the
    tool queried the correct one.
    """
    client = MagicMock()

    def _voices_side_effect(provider: VoiceTarget) -> list[str]:
        if voices_by_provider is not None and provider.provider in voices_by_provider:
            return voices_by_provider[provider.provider]
        return voices if voices is not None else []

    client.voices.side_effect = _voices_side_effect

    def _finder() -> Path:
        return tmp_path

    provider_of_session = _session_provider(session)
    factory = _client_factory(client)
    return (
        ModelTool(provider_of_session, _finder, factory),
        ProviderTool(provider_of_session, _finder, factory),
        VoiceTool(provider_of_session, _finder, factory),
    )


# ---------------------------------------------------------------------------
# ModelTool
# ---------------------------------------------------------------------------


def test_model_no_arg_lists_the_current_providers_models(tmp_path: Path) -> None:
    """No-arg model call reads the enum for the session's provider."""
    session = _FakeSession(provider="elevenlabs", model="eleven_v3")
    model, _, _ = _tools(session, tmp_path)

    result = json.loads(model.dispatch())

    assert result["current"] == "eleven_v3"
    assert result["available"] == [
        "eleven_v3",
        "eleven_flash_v2_5",
        "eleven_turbo_v2_5",
        "eleven_turbo_v2",
        "eleven_multilingual_v2",
    ]


def test_model_no_arg_on_modelless_provider_returns_empty(tmp_path: Path) -> None:
    """Polly has no user-selectable model -- the list is empty, current is null."""
    session = _FakeSession(provider="polly")
    model, _, _ = _tools(session, tmp_path)

    result = json.loads(model.dispatch())

    assert result == {"available": [], "current": None}


def test_model_no_arg_unconfigured_provider_lists_empty_no_substitution(
    tmp_path: Path,
) -> None:
    """No session provider -- the list is empty, not the ElevenLabs enum.

    An unconfigured session yields an empty available list while current
    reflects its model field, distinguishing missing provider configuration from
    a provider without selectable models.
    """
    session = _FakeSession()
    model, _, _ = _tools(session, tmp_path)

    result = json.loads(model.dispatch())

    assert result == {"available": [], "current": None}


def test_model_set_refuses_when_provider_unset(tmp_path: Path) -> None:
    """Setting a model when no provider is configured refuses, never substitutes.

    A model name is provider-scoped -- resolving one against a substituted
    ``"elevenlabs"`` would land a wrong-provider model in ``vox.md``. The
    tool refuses instead, matching the F1 client-side refusal every
    synthesis surface now emits.
    """
    session = _FakeSession()
    model, _, _ = _tools(session, tmp_path)

    result = json.loads(model.dispatch("v3"))

    assert "error" in result
    assert "no TTS provider" in result["error"]
    # Nothing landed on disk.
    assert ConfigStore(tmp_path).read_field("model") is None
    assert session.model is None


def test_model_shorthand_resolves_and_persists(tmp_path: Path) -> None:
    """A shorthand resolves via the model table and lands on both surfaces.

    The cascade rule also sets voice to first-from-roster on
    every model set. Here the roster is ``["matilda"]``, so voice lands as
    ``matilda`` alongside the resolved model.
    """
    session = _FakeSession(provider="elevenlabs")
    model, _, _ = _tools(session, tmp_path, voices=["matilda", "roger"])

    result = json.loads(model.dispatch("v3"))

    assert result == {"model": "eleven_v3", "voice": "matilda"}
    assert session.model == "eleven_v3"
    assert session.voice == "matilda"
    assert ConfigStore(tmp_path).read_field("model") == "eleven_v3"
    assert ConfigStore(tmp_path).read_field("voice") == "matilda"


def test_model_full_name_persists_unchanged(tmp_path: Path) -> None:
    session = _FakeSession(provider="elevenlabs")
    model, _, _ = _tools(session, tmp_path, voices=["matilda"])

    json.loads(model.dispatch("eleven_flash_v2_5"))

    assert session.model == "eleven_flash_v2_5"
    # Cascade rule: setting model also writes voice = first from roster.
    assert session.voice == "matilda"


def test_model_set_cascade_uses_empty_when_roster_is_empty(tmp_path: Path) -> None:
    """A daemon with no voices for the provider cascades voice = ''."""
    session = _FakeSession(provider="elevenlabs")
    model, _, _ = _tools(session, tmp_path, voices=[])

    result = json.loads(model.dispatch("v3"))

    assert result == {"model": "eleven_v3", "voice": ""}
    assert session.voice is None
    # Frontmatter treats "" as absent; the field is cleared on disk.
    assert not ConfigStore(tmp_path).read_field("voice")


def test_model_set_roster_fetch_error_returns_error_envelope(tmp_path: Path) -> None:
    """A daemon fault on the cascade roster fetch aborts the write cleanly.

    Same pattern as  on the panel: the model MUST NOT persist when
    we cannot read the voice roster to compute the cascaded default.
    """
    from unittest.mock import MagicMock

    from punt_vox.core.client_errors import VoxdConnectionError

    client = MagicMock()
    client.voices.side_effect = VoxdConnectionError("voxd unreachable")
    session = _FakeSession(provider="elevenlabs")
    model = ModelTool(
        _session_provider(session),
        lambda: tmp_path,
        _client_factory(client),
    )

    result = json.loads(model.dispatch("v3"))

    assert "error" in result
    assert session.model is None
    assert ConfigStore(tmp_path).read_field("model") is None


def test_model_unknown_shorthand_returns_error(tmp_path: Path) -> None:
    """Unknown shorthand is a clean JSON error, no ValueError across the boundary."""
    session = _FakeSession(provider="elevenlabs")
    model, _, _ = _tools(session, tmp_path)

    result = json.loads(model.dispatch("made-up"))

    assert "error" in result
    assert "elevenlabs" in result["error"]


def test_model_on_modelless_provider_returns_error(tmp_path: Path) -> None:
    """Setting a model on a modelless provider is a clean error, not a crash."""
    session = _FakeSession(provider="polly")
    model, _, _ = _tools(session, tmp_path)

    result = json.loads(model.dispatch("eleven_v3"))

    assert "error" in result
    assert "polly" in result["error"]
    assert session.model is None  # untouched


def test_model_dispatch_refreshes_the_session(tmp_path: Path) -> None:
    session = _FakeSession()
    model, _, _ = _tools(session, tmp_path)

    model.dispatch()

    assert session.refreshes == 1


# ---------------------------------------------------------------------------
# ProviderTool
# ---------------------------------------------------------------------------


def test_provider_no_arg_lists_the_closed_enum(tmp_path: Path) -> None:
    session = _FakeSession(provider="openai")
    _, provider, _ = _tools(session, tmp_path)

    result = json.loads(provider.dispatch())

    assert result == {
        "available": ["elevenlabs", "openai", "polly", "say", "espeak"],
        "current": "openai",
    }


def test_provider_no_arg_reports_null_when_none_set(tmp_path: Path) -> None:
    session = _FakeSession()
    _, provider, _ = _tools(session, tmp_path)

    assert json.loads(provider.dispatch())["current"] is None


def test_provider_set_writes_session_and_cascades_defaults(tmp_path: Path) -> None:
    """The cascade rule: set provider populates model + voice defaults.

    ``openai`` first model is ``tts-1``; the fake client returns
    ``["alloy", "nova"]``, so voice cascades to ``alloy``.
    """
    session = _FakeSession()
    _, provider, _ = _tools(session, tmp_path, voices=["alloy", "nova"])

    result = json.loads(provider.dispatch("openai"))

    assert result == {
        "provider": "openai",
        "model": "tts-1",
        "voice": "alloy",
    }
    assert session.provider == "openai"
    assert session.model == "tts-1"
    assert session.voice == "alloy"
    assert ConfigStore(tmp_path).read_field("provider") == "openai"
    assert ConfigStore(tmp_path).read_field("model") == "tts-1"
    assert ConfigStore(tmp_path).read_field("voice") == "alloy"


def test_provider_set_modelless_leaves_model_empty_but_cascades_voice(
    tmp_path: Path,
) -> None:
    """A modelless provider (polly/say/espeak) cascades voice, leaves model blank."""
    session = _FakeSession()
    _, provider, _ = _tools(session, tmp_path, voices=["joanna", "matthew"])

    result = json.loads(provider.dispatch("polly"))

    assert result == {"provider": "polly", "model": "", "voice": "joanna"}
    assert session.model is None  # "" write clears the session field
    assert session.voice == "joanna"


def test_provider_dispatch_refreshes_the_session(tmp_path: Path) -> None:
    session = _FakeSession()
    _, provider, _ = _tools(session, tmp_path)

    provider.dispatch()

    assert session.refreshes == 1


def test_provider_switch_cascades_across_providers(tmp_path: Path) -> None:
    """Genuine switch overwrites model + voice with the new provider's defaults.

    Was: 'clears stale model' (.1). Under  the rule is
    'sets model to first, voice to first' -- deterministic default rather than
    a cleared placeholder.
    """
    ConfigStore(tmp_path).write_fields({"provider": "elevenlabs", "model": "eleven_v3"})
    session = _FakeSession(provider="elevenlabs", model="eleven_v3", voice="matilda")
    _, provider, _ = _tools(
        session,
        tmp_path,
        voices_by_provider={
            "elevenlabs": ["matilda"],
            "openai": ["alloy", "nova"],
        },
    )

    provider.dispatch("openai")

    assert session.provider == "openai"
    assert session.model == "tts-1"
    assert session.voice == "alloy"
    assert ConfigStore(tmp_path).read_field("provider") == "openai"
    assert ConfigStore(tmp_path).read_field("model") == "tts-1"
    assert ConfigStore(tmp_path).read_field("voice") == "alloy"


def test_provider_no_op_when_unchanged_preserves_model_and_voice(
    tmp_path: Path,
) -> None:
    """Re-publishing the same provider does not rewrite the disk or drop state."""
    ConfigStore(tmp_path).write_fields(
        {"provider": "elevenlabs", "model": "eleven_v3", "voice": "roger"}
    )
    session = _FakeSession(provider="elevenlabs", model="eleven_v3", voice="roger")
    _, provider, _ = _tools(session, tmp_path, voices=["matilda", "aria"])

    result = json.loads(provider.dispatch("elevenlabs"))

    # No-op returns the provider only; no cascade fires.
    assert result == {"provider": "elevenlabs"}
    assert session.model == "eleven_v3"
    assert session.voice == "roger"
    assert ConfigStore(tmp_path).read_field("model") == "eleven_v3"
    assert ConfigStore(tmp_path).read_field("voice") == "roger"


def test_provider_set_roster_fetch_error_returns_error_envelope(
    tmp_path: Path,
) -> None:
    """A daemon fault on the cascade roster fetch aborts the write cleanly.

    Same pattern as  on the panel: the provider MUST NOT persist
    when we cannot read the voice roster to compute the cascaded default.
    """
    from unittest.mock import MagicMock

    from punt_vox.core.client_errors import VoxdConnectionError

    client = MagicMock()
    client.voices.side_effect = VoxdConnectionError("voxd unreachable")
    session = _FakeSession(provider="elevenlabs")
    provider = ProviderTool(
        _session_provider(session),
        lambda: tmp_path,
        _client_factory(client),
    )

    result = json.loads(provider.dispatch("openai"))

    assert "error" in result
    # The failed switch left the previous state intact.
    assert session.provider == "elevenlabs"
    assert ConfigStore(tmp_path).read_field("provider") is None


# ---------------------------------------------------------------------------
# VoiceTool
# ---------------------------------------------------------------------------


def test_voice_no_arg_returns_the_roster_and_current(tmp_path: Path) -> None:
    session = _FakeSession(provider="elevenlabs", voice="matilda")
    _, _, voice = _tools(session, tmp_path, voices=["matilda", "roger", "aria"])

    result = json.loads(voice.dispatch())

    assert result["provider"] == "elevenlabs"
    assert result["current"] == "matilda"
    assert result["available"] == ["matilda", "roger", "aria"]
    assert isinstance(result["featured"], list)


def test_voice_no_arg_carries_blurbs_on_featured(tmp_path: Path) -> None:
    """The featured list carries the VOICE_BLURBS entries for the current provider."""
    session = _FakeSession(provider="elevenlabs")
    _, _, voice = _tools(session, tmp_path, voices=["matilda", "roger", "aria"])

    result = json.loads(voice.dispatch())
    entries = {entry["name"] for entry in result["featured"]}

    assert entries.issubset({"matilda", "roger", "aria"})
    for entry in result["featured"]:
        assert entry["blurb"]  # non-empty blurb


def test_voice_set_rejects_unknown_name(tmp_path: Path) -> None:
    session = _FakeSession(provider="elevenlabs", voice="matilda")
    config = tmp_path / "vox.md"
    original = '---\nprovider: "elevenlabs"\nvoice: "matilda"\n---\n'
    config.write_text(original)
    _, _, voice = _tools(session, tmp_path, voices=["matilda", "roger"])

    result = json.loads(voice.dispatch("nobody"))

    assert result == {
        "error": "Unknown voice 'nobody'. Available: ['matilda', 'roger']"
    }
    assert session.voice == "matilda"
    assert config.read_text() == original


@pytest.mark.parametrize("malformed", [False, True])
def test_voice_set_preserves_config_when_roster_unavailable(
    tmp_path: Path, malformed: bool
) -> None:
    session = _FakeSession(provider="elevenlabs", voice="matilda")
    config = tmp_path / "vox.md"
    original = '---\nprovider: "elevenlabs"\nvoice: "matilda"\n---\n'
    config.write_text(original)
    client = MagicMock()
    if malformed:
        client.voices.return_value = ["roger", None]
    else:
        client.voices.side_effect = VoxdConnectionError("connection refused")
    voice = VoiceTool(
        _session_provider(session), lambda: tmp_path, _client_factory(client)
    )

    result = json.loads(voice.dispatch("roger"))

    assert result == {
        "error": "voxd returned an invalid voice roster."
        if malformed
        else "connection refused"
    }
    assert session.voice == "matilda"
    assert config.read_text() == original


@pytest.mark.parametrize("provider_after", ["openai", None])
def test_voice_set_rejects_provider_change_during_roster_fetch(
    tmp_path: Path, provider_after: str | None
) -> None:
    session = _FakeSession(provider="elevenlabs", voice="matilda")
    config = tmp_path / "vox.md"
    config.write_text('---\nprovider: "elevenlabs"\nvoice: "matilda"\n---\n')
    switched = (
        '---\nprovider: "openai"\nvoice: "alloy"\n---\n'
        if provider_after
        else '---\nvoice: "matilda"\n---\n'
    )
    client = MagicMock()

    def switch_provider(provider: VoiceTarget) -> list[str]:
        assert provider.provider == "elevenlabs"
        config.write_text(switched)
        return ["roger"]

    client.voices.side_effect = switch_provider
    voice = VoiceTool(
        _session_provider(session), lambda: tmp_path, _client_factory(client)
    )

    result = json.loads(voice.dispatch("roger"))

    if provider_after is None:
        assert "no TTS provider" in result["error"]
    else:
        assert result == {
            "error": "The active provider changed from 'elevenlabs' "
            f"to {provider_after!r}. Retry setting the voice."
        }
    assert session.voice == "matilda"
    assert config.read_text() == switched


def test_voice_set_writes_session_and_config(tmp_path: Path) -> None:
    session = _FakeSession(provider="elevenlabs")
    ConfigStore(tmp_path).write_fields({"provider": "elevenlabs"})
    _, _, voice = _tools(session, tmp_path, voices=["matilda"])

    result = json.loads(voice.dispatch("matilda"))

    assert result == {"voice": "matilda"}
    assert session.voice == "matilda"
    assert ConfigStore(tmp_path).read_field("voice") == "matilda"


def test_voice_set_strips_leading_at_sigil(tmp_path: Path) -> None:
    """A ``@`` prefix is a common typo -- the tool strips it before writing."""
    session = _FakeSession(provider="elevenlabs")
    ConfigStore(tmp_path).write_fields({"provider": "elevenlabs"})
    _, _, voice = _tools(session, tmp_path, voices=["sarah"])

    result = json.loads(voice.dispatch("@sarah"))

    assert result == {"voice": "sarah"}
    assert session.voice == "sarah"


def test_voice_set_accepts_raw_elevenlabs_id_without_a_roster(tmp_path: Path) -> None:
    voice_id = "XrExE9yKIg1WjnnlVkGX"
    session = _FakeSession(provider="elevenlabs")
    ConfigStore(tmp_path).write_fields({"provider": "elevenlabs"})
    client = MagicMock()
    client.voices.side_effect = VoxdConnectionError("voxd unreachable")
    voice = VoiceTool(
        _session_provider(session), lambda: tmp_path, _client_factory(client)
    )

    assert json.loads(voice.dispatch(voice_id)) == {"voice": voice_id}
    assert session.voice == voice_id
    assert ConfigStore(tmp_path).read_field("voice") == voice_id
    client.voices.assert_not_called()


def test_voice_set_rejects_blank(tmp_path: Path) -> None:
    """A blank name (or lone ``@``) is a clean error, session untouched."""
    session = _FakeSession(provider="elevenlabs", voice="matilda")
    _, _, voice = _tools(session, tmp_path)

    result = json.loads(voice.dispatch("@"))

    assert "error" in result
    assert session.voice == "matilda"  # untouched


def test_voice_no_arg_unconfigured_provider_lists_empty(tmp_path: Path) -> None:
    """No session provider -- ``mic:voice`` (no name) lists an empty roster.

    Listing is how a caller discovers what to configure; refusing to list
    because nothing is configured yet would be the worst possible moment
    to say "configure something first". Symmetric with ``mic:model``'s
    unconfigured-provider list branch. The daemon is never contacted
    because ``VoxClientSync.voices`` requires a provider.
    """
    session = _FakeSession()
    client = MagicMock()

    voice = VoiceTool(
        _session_provider(session),
        lambda: tmp_path,
        _client_factory(client),
    )

    result = json.loads(voice.dispatch())

    assert result == {
        "provider": None,
        "current": None,
        "available": [],
        "featured": [],
    }
    client.voices.assert_not_called()


def test_voice_set_refuses_when_provider_unset(tmp_path: Path) -> None:
    """Setting a voice when no provider is configured refuses, never writes.

    A voice name is provider-scoped -- writing ``matilda`` into ``vox.md``
    while no provider is set would land a wrong-provider voice the moment
    a caller runs ``mic:provider``. The tool refuses instead, matching the
    F1 client-side refusal every synthesis surface emits.
    """
    session = _FakeSession()
    _, _, voice = _tools(session, tmp_path)

    result = json.loads(voice.dispatch("matilda"))

    assert "error" in result
    assert "no TTS provider" in result["error"]
    # Nothing landed on disk or on the in-memory session.
    assert ConfigStore(tmp_path).read_field("voice") is None
    assert session.voice is None


def test_voice_no_arg_reports_daemon_connect_error(tmp_path: Path) -> None:
    """When voxd is unreachable, the roster path returns an error envelope."""

    def _fail(*_args: object, **_kwargs: object) -> NoReturn:
        raise VoxdConnectionError("voxd not running")

    session = _FakeSession(provider="elevenlabs")
    client = MagicMock()
    client.voices.side_effect = _fail

    voice = VoiceTool(
        _session_provider(session),
        lambda: tmp_path,
        _client_factory(client),
    )

    result = json.loads(voice.dispatch())

    assert result == {"error": "voxd not running"}


def test_voice_no_arg_reports_protocol_error(tmp_path: Path) -> None:
    """A protocol-level fault also returns an error envelope, not an exception."""

    def _fail(*_args: object, **_kwargs: object) -> NoReturn:
        raise VoxdProtocolError("bad frame")

    session = _FakeSession(provider="elevenlabs")
    client = MagicMock()
    client.voices.side_effect = _fail

    voice = VoiceTool(
        _session_provider(session),
        lambda: tmp_path,
        _client_factory(client),
    )

    result = json.loads(voice.dispatch())

    assert result["error"] == "bad frame"


def test_voice_dispatch_refreshes_the_session(tmp_path: Path) -> None:
    session = _FakeSession(provider="elevenlabs")
    _, _, voice = _tools(session, tmp_path)

    voice.dispatch()

    assert session.refreshes == 1


# ---------------------------------------------------------------------------
# Cascade: model/provider list is roster-free; write fires the cascade fetch
# ---------------------------------------------------------------------------
#
# Was (pre-vox-awm9): model and provider tools MUST NOT touch the voice
# roster on any path. Now: no-arg list is still roster-free, but a write
# fires exactly one voices() call to fetch the cascaded default. The two
# tests below enforce both halves of the new invariant.


def test_model_no_arg_does_not_touch_voice_roster(tmp_path: Path) -> None:
    """Listing models is roster-free -- only a write fires the cascade fetch."""
    session = _FakeSession(provider="elevenlabs")
    client = MagicMock()
    client.voices.return_value = []

    model = ModelTool(
        _session_provider(session), lambda: tmp_path, _client_factory(client)
    )
    _ = model.dispatch()

    assert client.voices.call_count == 0


def test_model_set_fires_exactly_one_voices_call(tmp_path: Path) -> None:
    """The cascade fetches the roster once per model write (no duplicate)."""
    session = _FakeSession(provider="elevenlabs")
    client = MagicMock()
    client.voices.return_value = ["matilda"]

    model = ModelTool(
        _session_provider(session), lambda: tmp_path, _client_factory(client)
    )
    _ = model.dispatch("v3")

    assert client.voices.call_count == 1


def test_provider_no_arg_does_not_touch_voice_roster(tmp_path: Path) -> None:
    """Listing providers is roster-free -- only a genuine change fires the fetch."""
    session = _FakeSession()
    client = MagicMock()
    client.voices.return_value = []

    provider = ProviderTool(
        _session_provider(session), lambda: tmp_path, _client_factory(client)
    )
    _ = provider.dispatch()

    assert client.voices.call_count == 0


def test_provider_no_op_re_publish_does_not_touch_voice_roster(
    tmp_path: Path,
) -> None:
    """Re-publishing the same provider still short-circuits before the roster fetch."""
    session = _FakeSession(provider="polly")
    client = MagicMock()
    client.voices.return_value = []

    provider = ProviderTool(
        _session_provider(session), lambda: tmp_path, _client_factory(client)
    )
    _ = provider.dispatch("polly")

    assert client.voices.call_count == 0


def test_provider_set_fires_exactly_one_voices_call(tmp_path: Path) -> None:
    """A genuine provider switch fetches the roster once for the cascade."""
    session = _FakeSession(provider="elevenlabs")
    client = MagicMock()
    client.voices.return_value = ["joanna"]

    provider = ProviderTool(
        _session_provider(session), lambda: tmp_path, _client_factory(client)
    )
    _ = provider.dispatch("polly")

    assert client.voices.call_count == 1


@pytest.mark.parametrize(
    "provider_name", ["elevenlabs", "openai", "polly", "say", "espeak"]
)
def test_voice_carries_provider_and_model_from_session(
    tmp_path: Path, provider_name: str
) -> None:
    """The voice roster is fetched for the selected provider and model."""
    model = "gpt-4o-mini-tts" if provider_name == "openai" else None
    session = _FakeSession(provider=provider_name, model=model)
    client = MagicMock()
    client.voices.return_value = ["a", "b"]

    voice = VoiceTool(
        _session_provider(session),
        lambda: tmp_path,
        _client_factory(client),
    )

    voice.dispatch()

    client.voices.assert_called_once_with(VoiceTarget(provider_name, model))


def test_voice_set_reply_carries_a_notice_raised_by_the_write(tmp_path: Path) -> None:
    """The switch tools pass a seed notice through, as the mode tools do."""
    session = _FakeSession(provider="elevenlabs")
    ConfigStore(tmp_path).write_fields({"provider": "elevenlabs"})

    def finder() -> Path:
        SeedNotices.report("vox.local.md left trackable: git said why")
        return tmp_path

    voice = VoiceTool(_session_provider(session), finder, _client_factory(MagicMock()))

    assert json.loads(voice.dispatch("XrExE9yKIg1WjnnlVkGX")) == {
        "voice": "XrExE9yKIg1WjnnlVkGX",
        "warning": "vox.local.md left trackable: git said why",
    }


_NOTICE = "vox.local.md left trackable: git said why"


def _noticing(tmp_path: Path) -> Callable[[], Path]:
    """Return a directory finder that reports a seed notice, as seeding does."""

    def finder() -> Path:
        SeedNotices.report(_NOTICE)
        return tmp_path

    return finder


def _client_with_voices(*names: str) -> Callable[[], VoxClientSync]:
    client = MagicMock()
    client.voices.return_value = list(names)
    return _client_factory(client)


def test_model_set_reply_carries_a_notice_raised_by_the_write(tmp_path: Path) -> None:
    session = _FakeSession(provider="elevenlabs")
    model = ModelTool(
        _session_provider(session), _noticing(tmp_path), _client_with_voices("roger")
    )
    assert json.loads(model.dispatch("v3")) == {
        "model": "eleven_v3",
        "voice": "roger",
        "warning": _NOTICE,
    }


def test_provider_set_reply_carries_a_notice_raised_by_the_write(
    tmp_path: Path,
) -> None:
    session = _FakeSession(provider="elevenlabs")
    provider = ProviderTool(
        _session_provider(session), _noticing(tmp_path), _client_with_voices("alloy")
    )
    reply = json.loads(provider.dispatch("openai"))
    assert reply["provider"] == "openai"
    assert reply["voice"] == "alloy"
    assert reply["warning"] == _NOTICE


def test_a_switch_whose_write_fails_still_reports_the_notice_and_keeps_the_session(
    tmp_path: Path,
) -> None:
    def noticing_then_failing() -> Path:
        SeedNotices.report(_NOTICE)
        raise PermissionError(13, "Permission denied", str(tmp_path))

    session = _FakeSession(provider="elevenlabs", model="eleven_v3", voice="matilda")
    of_session = _session_provider(session)
    client = _client_with_voices("roger")
    model = ModelTool(of_session, noticing_then_failing, client)
    provider = ProviderTool(of_session, noticing_then_failing, client)
    voice = VoiceTool(of_session, noticing_then_failing, client)

    for reply in (
        model.dispatch("flash"),
        provider.dispatch("openai"),
        voice.dispatch("XrExE9yKIg1WjnnlVkGX"),
    ):
        assert set(json.loads(reply)) == {"error", "warning"}
        assert json.loads(reply)["warning"] == _NOTICE
    assert (session.provider, session.model, session.voice) == (
        "elevenlabs",
        "eleven_v3",
        "matilda",
    )


_BAD_VOX_MD = {
    "non-utf8": b"---\nvoice: caf\xe9\n---\n",
    "unclosed fence": b"---\nvoice: matilda\n",
    "directory": None,
}


@pytest.mark.parametrize(
    "call",
    [
        "model",
        "model v3",
        "provider",
        "provider openai",
        "voice",
        "voice matilda",
    ],
)
@pytest.mark.parametrize("shape", list(_BAD_VOX_MD))
def test_a_switch_tool_refuses_an_unreadable_vox_md_by_name(
    call: str, shape: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Listing or setting, an unreadable vox.md is an error naming it."""
    from punt_vox.mcp.session_config import SessionConfig as RealSession

    monkeypatch.setattr("punt_vox.mcp.config_dir.ConfigDir.resolve", lambda: tmp_path)
    tracked = tmp_path / "vox.md"
    content = _BAD_VOX_MD[shape]
    if content is None:
        tracked.mkdir()
    else:
        tracked.write_bytes(content)
    client = _client_factory(MagicMock())
    model = ModelTool(RealSession, lambda: tmp_path, client)
    provider = ProviderTool(RealSession, lambda: tmp_path, client)
    voice = VoiceTool(RealSession, lambda: tmp_path, client)
    replies = {
        "model": lambda: model.dispatch(),
        "model v3": lambda: model.dispatch("v3"),
        "provider": lambda: provider.dispatch(),
        "provider openai": lambda: provider.dispatch("openai"),
        "voice": lambda: voice.dispatch(),
        "voice matilda": lambda: voice.dispatch("matilda"),
    }

    reply = json.loads(replies[call]())

    assert str(tracked) in reply["error"]
    assert not (tmp_path / "vox.local.md").exists()
