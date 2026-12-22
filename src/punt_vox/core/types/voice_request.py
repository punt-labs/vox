"""The partial choice a ``select_voice`` request carries: one field, or none."""

from __future__ import annotations

import posixpath
from dataclasses import dataclass
from enum import StrEnum
from typing import final

__all__ = ["InvalidSelectionRequestError", "SelectionRequest", "VoiceField"]


class InvalidSelectionRequestError(ValueError):
    """A ``select_voice`` request the client built wrongly: the client's rejection."""


class VoiceField(StrEnum):
    """The one field a ``select_voice`` request names; ``read`` names none."""

    read = "read"
    provider = "provider"
    model = "model"
    voice = "voice"


@final
@dataclass(frozen=True, slots=True)
class SelectionRequest:
    """At most one of a provider, a model or a voice, for one repo or the machine.

    No field reads the choice. An empty-string model is a real request (the
    model of a provider with none), so an absent field is ``None``, never
    ``""``. A request names the repo it comes from by that repo's root, an
    absolute path that is normalized (no trailing slash, no ``.`` or ``..``
    segments) so every spelling of one root is one key; without a repo it acts
    on the machine default.

    Raises:
        InvalidSelectionRequestError: If more than one of provider, model and
            voice is named, or the repo is not an absolute path.
    """

    provider: str | None = None  # None: the request does not name a provider.
    model: str | None = None  # None: the request does not name a model.
    voice: str | None = None  # None: the request does not name a voice.
    repo: str | None = None  # None: the request acts on the machine default.

    def __post_init__(self) -> None:
        if len(self._named()) > 1:
            msg = "select_voice takes at most one of provider, model and voice"
            raise InvalidSelectionRequestError(msg)
        self._require_absolute_repo()

    @property
    def root(self) -> str | None:  # None: the request acts on the machine default.
        """Return the repo's normalized root: the key its choice is held under."""
        if self.repo is None:
            return None
        # normpath keeps a leading "//" as is, so the slashes are collapsed first.
        return posixpath.normpath(f"/{self.repo.lstrip('/')}")

    @property
    def field(self) -> VoiceField:
        """Return the field the request names, or ``read`` when it names none."""
        return self._choice()[0]

    @property
    def name(self) -> str:
        """Return the value of the named field; empty when the request reads."""
        return self._choice()[1]

    @property
    def is_read(self) -> bool:
        """Return whether the request names no field and only reads the choice."""
        return self.field is VoiceField.read

    def to_wire(self) -> dict[str, object]:
        """Return the request frame body, without its id."""
        body: dict[str, object] = {"type": "select_voice"}
        body.update({field.value: name for field, name in self._named()})
        if self.repo is not None:
            body["repo"] = self.root
        return body

    def _require_absolute_repo(self) -> None:
        if self.repo is not None and not self.repo.startswith("/"):
            msg = f"repo must be an absolute path: {self.repo!r}"
            raise InvalidSelectionRequestError(msg)

    def _choice(self) -> tuple[VoiceField, str]:
        return next(iter(self._named()), (VoiceField.read, ""))

    def _named(self) -> tuple[tuple[VoiceField, str], ...]:
        return tuple(
            (field, value)
            for field, value in (
                (VoiceField.provider, self.provider),
                (VoiceField.model, self.model),
                (VoiceField.voice, self.voice),
            )
            if value is not None
        )
