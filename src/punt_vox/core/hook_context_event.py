"""Validation and recursive redaction for live hook events."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Self, cast, final

from punt_vox.core.hook_session_id import require_session_id

_CREDENTIAL_KEYS = (
    "token",
    "secret",
    "signedurl",
    "apikey",
    "accesskey",
    "authorization",
    "password",
    "privatekey",
    "credential",
)
_LEDGER_FIELDS = frozenset({"recv_seq", "session_seq", "received_at", "received_ns"})
MAX_SEQUENCE = 2**63 - 1


@final
class HookRedaction:
    """One hook payload whose credential-shaped values, nested ones too, are hidden."""

    __slots__ = ("_payload",)
    _payload: dict[str, object]

    def __new__(
        cls,
        payload: dict[str, object],  # Wire boundary: a hook's decoded JSON object.
    ) -> Self:
        """Hold *payload*; it is never modified, only copied."""
        self = super().__new__(cls)
        self._payload = payload
        return self

    def cleaned(self) -> dict[str, object]:
        """Return a redacted copy of the payload."""
        return {
            key: "[redacted]"
            if HookRedaction._credential_key(key)
            else HookRedaction._value(value)
            for key, value in self._payload.items()
        }

    @staticmethod
    def _credential_key(key: str) -> bool:
        normalized = key.lower().replace("-", "").replace("_", "")
        return any(marker in normalized for marker in _CREDENTIAL_KEYS)

    @staticmethod
    def _value(value: object) -> object:
        if isinstance(value, dict):
            return HookRedaction(cast("dict[str, object]", value)).cleaned()
        if isinstance(value, list):
            return [HookRedaction._value(item) for item in cast("list[object]", value)]
        return value


@dataclass(frozen=True, slots=True)
class HookIdentity:
    """Identity of a live hook payload, excluding its transport sequence."""

    session: str
    event: str

    @classmethod
    def parse(cls, payload: dict[str, object]) -> HookIdentity:
        """Reject ledger records and require the live hook envelope."""
        if _LEDGER_FIELDS.intersection(payload):
            msg = "refusing to ingest a hook ledger record"
            raise ValueError(msg)
        session = payload.get("session_id")
        event = payload.get("hook_event_name")
        session = require_session_id(session, "hook payload")
        if not isinstance(event, str) or not event.strip() or len(event) > 64:
            msg = "hook payload requires a valid hook_event_name"
            raise ValueError(msg)
        return cls(session, event)
