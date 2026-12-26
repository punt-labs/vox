"""Validation and recursive redaction for live hook events."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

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


def redacted(
    payload: dict[str, object],  # Wire boundary: a hook's decoded JSON object.
) -> dict[str, object]:
    """Return a copy of *payload* with credential-shaped values hidden, nested ones too.

    *payload* is never modified.
    """
    return {
        key: "[redacted]" if _is_credential_key(key) else _redacted_value(value)
        for key, value in payload.items()
    }


def _is_credential_key(key: str) -> bool:
    normalized = key.lower().replace("-", "").replace("_", "")
    return any(marker in normalized for marker in _CREDENTIAL_KEYS)


def _redacted_value(value: object) -> object:
    if isinstance(value, dict):
        return redacted(cast("dict[str, object]", value))
    if isinstance(value, list):
        return [_redacted_value(item) for item in cast("list[object]", value)]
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
