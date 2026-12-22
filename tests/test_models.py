"""Tests for ``punt_vox.core.models`` -- the model enum table and shorthand resolver.

The table is provider-scoped, so an ``elevenlabs`` shorthand never resolves
against an ``openai`` call, and a provider with no user-selectable model
(``polly``/``say``/``espeak``) refuses any ``MODEL_TABLE.resolve`` call with a
"no user-selectable model" message. Both the CLI and the MCP tool share this
one function -- a regression here breaks both surfaces at once.
"""

from __future__ import annotations

from types import MappingProxyType

import pytest

from punt_vox.core.models import MODEL_TABLE, ModelTable, ProviderModels
from punt_vox.core.types.synthesis_errors import ModelNotAvailableError

_EMPTY: MappingProxyType[str, str] = MappingProxyType({})

# ---------------------------------------------------------------------------
# ModelTable.available (the list surface both switch tools drive)
# ---------------------------------------------------------------------------


def test_elevenlabs_lists_all_five_models() -> None:
    assert MODEL_TABLE.available("elevenlabs") == (
        "eleven_v3",
        "eleven_flash_v2_5",
        "eleven_turbo_v2_5",
        "eleven_turbo_v2",
        "eleven_multilingual_v2",
    )


def test_openai_lists_its_three_models() -> None:
    assert MODEL_TABLE.available("openai") == ("tts-1", "tts-1-hd", "gpt-4o-mini-tts")


@pytest.mark.parametrize("provider", ["polly", "say", "espeak"])
def test_modelless_providers_expose_an_empty_list(provider: str) -> None:
    """Polly/say/espeak have no user-selectable model -- the list is empty."""
    assert MODEL_TABLE.available(provider) == ()


def test_unknown_provider_returns_empty_tuple() -> None:
    """An unknown provider reads as modelless -- callers surface the same message."""
    assert MODEL_TABLE.available("nonesuch") == ()


# ---------------------------------------------------------------------------
# MODEL_TABLE.resolve -- shorthand resolution
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("shorthand", "full"),
    [
        ("v3", "eleven_v3"),
        ("flash", "eleven_flash_v2_5"),
        ("turbo", "eleven_turbo_v2_5"),
        ("multilingual", "eleven_multilingual_v2"),
    ],
)
def test_elevenlabs_shorthand_resolves_to_full_name(shorthand: str, full: str) -> None:
    assert MODEL_TABLE.for_provider("elevenlabs").resolve(shorthand) == full


def test_elevenlabs_full_name_is_returned_unchanged() -> None:
    assert MODEL_TABLE.for_provider("elevenlabs").resolve("eleven_v3") == "eleven_v3"


def test_openai_full_name_is_returned_unchanged() -> None:
    assert MODEL_TABLE.for_provider("openai").resolve("tts-1") == "tts-1"


def test_openai_has_no_shorthand_so_only_full_names_resolve() -> None:
    """OpenAI's table advertises no shorthand -- ``v3`` is unknown here."""
    with pytest.raises(ValueError, match="unknown model 'v3'"):
        MODEL_TABLE.for_provider("openai").resolve("v3")


def test_shorthand_is_provider_scoped() -> None:
    """``v3`` is an elevenlabs shorthand; passing it to openai must not resolve."""
    with pytest.raises(ValueError, match="openai"):
        MODEL_TABLE.for_provider("openai").resolve("v3")


def test_unknown_shorthand_names_the_offending_input() -> None:
    with pytest.raises(ValueError, match="unknown model 'made-up'"):
        MODEL_TABLE.for_provider("elevenlabs").resolve("made-up")


@pytest.mark.parametrize("provider", ["polly", "say", "espeak"])
def test_modelless_provider_refuses_any_name(provider: str) -> None:
    """A modelless provider never accepts a model -- the message names it."""
    with pytest.raises(ValueError, match=f"provider {provider!r}"):
        MODEL_TABLE.for_provider(provider).resolve("anything")


def test_unknown_provider_refuses_any_name() -> None:
    with pytest.raises(ValueError, match="no user-selectable model"):
        MODEL_TABLE.for_provider("nonesuch").resolve("eleven_v3")


# ---------------------------------------------------------------------------
# ProviderModels + ModelTable directly
# ---------------------------------------------------------------------------


def test_provider_models_is_frozen() -> None:
    """A frozen dataclass -- mutating an attribute raises ``FrozenInstanceError``."""
    entry = ProviderModels("p", full=("a",), shorthands=MappingProxyType({"x": "a"}))
    with pytest.raises(Exception, match="cannot assign"):
        entry.full = ("b",)  # type: ignore[misc]


def test_provider_models_resolve_returns_full_name_for_shorthand() -> None:
    entry = ProviderModels(
        "p", full=("eleven_v3",), shorthands=MappingProxyType({"v3": "eleven_v3"})
    )
    assert entry.resolve("v3") == "eleven_v3"


def test_provider_models_resolve_returns_full_name_unchanged() -> None:
    entry = ProviderModels("p", full=("eleven_v3",), shorthands=_EMPTY)
    assert entry.resolve("eleven_v3") == "eleven_v3"


def test_provider_models_resolve_on_empty_table_refuses() -> None:
    with pytest.raises(ValueError, match="no user-selectable model"):
        ProviderModels("p", full=(), shorthands=_EMPTY).resolve("anything")


def test_model_table_lists_the_declared_providers() -> None:
    assert set(MODEL_TABLE.providers()) == {
        "elevenlabs",
        "openai",
        "polly",
        "say",
        "espeak",
    }


def test_model_table_for_provider_returns_empty_for_unknown() -> None:
    entry = MODEL_TABLE.for_provider("nonesuch")
    assert entry.full == ()
    assert dict(entry.shorthands) == {}


def test_ad_hoc_model_table_composes_from_provider_models() -> None:
    """Building a table by hand exercises ``ModelTable.__new__`` end-to-end."""
    table = ModelTable(
        {
            "custom": ProviderModels(
                "custom", full=("m1", "m2"), shorthands=MappingProxyType({"m": "m1"})
            )
        }
    )
    assert table.available("custom") == ("m1", "m2")
    assert table.for_provider("custom").resolve("m") == "m1"


# ModelTable.validate checks provider/model pairs for both public surfaces.


def test_validate_accepts_a_name_on_the_provider_list() -> None:
    """A name that appears in the provider's list is silent on success.

    ``validate`` returns ``None``; callers keep the un-mutated name they
    already hold. The pair check belongs on the table because the list
    belongs on the table (PY-OO-5).
    """
    # No return value; the assertion is "does not raise".
    MODEL_TABLE.for_provider("elevenlabs").validate("eleven_v3")
    MODEL_TABLE.for_provider("openai").validate("tts-1")


def test_validate_rejects_a_name_not_on_the_provider_list() -> None:
    """A name absent from the list raises the typed error, carrying the pair.

    The error names both the requested model and the resolved provider so
    the caller can render the F7 sentence without reconstructing the pair.
    """
    with pytest.raises(ModelNotAvailableError) as excinfo:
        MODEL_TABLE.for_provider("openai").validate("eleven_v3")

    assert excinfo.value.model == "eleven_v3"
    assert excinfo.value.provider == "openai"
    assert "tts-1" in excinfo.value.available


@pytest.mark.parametrize("provider", ["polly", "say", "espeak"])
def test_validate_rejects_any_name_against_a_modelless_provider(provider: str) -> None:
    """Any non-empty model against a modelless provider is refused.

    Modelless providers report ``available == ()``; the pair
    ``provider, any-name`` is invalid by construction and the caller sees
    the same F7 refusal as the alien-pair case.
    """
    with pytest.raises(ModelNotAvailableError):
        MODEL_TABLE.for_provider(provider).validate("eleven_v3")


def test_validate_rejects_unknown_provider_as_modelless() -> None:
    """An unknown provider reads as modelless, matching ``for_provider``."""
    with pytest.raises(ModelNotAvailableError):
        MODEL_TABLE.for_provider("nonesuch").validate("tts-1")
