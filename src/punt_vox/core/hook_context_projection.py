"""Bounded fields retained from redacted Claude Code hook payloads."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from string import hexdigits
from typing import Self, TypedDict, cast, final

from punt_vox.core.types.programs.wire import JsonObject

HOOK_TOOL_EVENTS = frozenset({"PreToolUse", "PostToolUse", "PostToolUseFailure"})


class HookToolResult(TypedDict):
    """Curated outcome of one hook tool event."""

    relay_seq: int
    tool: str
    result: str


class HookToolUpdate(TypedDict):
    """Durable, ordered fields of a redacted tool event."""

    tool: str
    subject: str
    file: str
    result: str
    failed: bool
    completed: bool


@final
class HookToolSubject:
    """Match retries without exposing redacted input values."""

    __slots__ = ("_payload",)
    _payload: dict[str, object]

    def __new__(cls, payload: dict[str, object]) -> Self:
        """Match the tool call that *payload* describes."""
        self = super().__new__(cls)
        self._payload = payload
        return self

    def fingerprint(
        self,
        *,
        key: bytes | None = None,  # None for unkeyed hashes of sanitized inputs.
    ) -> str:
        """Hash canonical tool input, keying the hash if it contains secrets."""
        raw = self._payload.get("tool_input")
        fields = cast("dict[str, object]", raw) if isinstance(raw, dict) else {}
        canonical = JsonObject(fields, "tool input").canonical().encode("ascii")
        if key is not None:
            return hmac.digest(key, canonical, "sha256").hex()
        return hashlib.sha256(canonical).hexdigest()

    def resolved(self) -> str:
        """Prefer a valid sender fingerprint for clipped or redacted inputs."""
        subject = self._payload.get("relay_tool_subject")
        if (
            isinstance(subject, str)
            and len(subject) == 64
            and all(char in hexdigits for char in subject)
        ):
            return subject.lower()
        return self.fingerprint()


class HookText:
    """Project bounded, UTF-8-safe text from sanitized JSON."""

    LIMIT = 1000
    ELLIPSIS = "..."  # What ``clip`` adds where it cut a field.

    @staticmethod
    def clip(value: object, *, tail: bool = False) -> str:
        """Keep at most the useful head or tail of a text field."""
        text = HookText.whole(value)
        if len(text) > HookText.LIMIT:
            text = (
                HookText.ELLIPSIS + text[-HookText.LIMIT :]
                if tail
                else text[: HookText.LIMIT] + HookText.ELLIPSIS
            )
        return text

    @staticmethod
    def whole(value: object) -> str:
        """Return a text field uncut, with anything not valid UTF-8 replaced."""
        if not isinstance(value, str):
            return ""
        return value.encode("utf-8", errors="replace").decode("utf-8")

    @classmethod
    def result(cls, value: object) -> str:
        """Prefer shell output text and compact other tool results."""
        if isinstance(value, str):
            return cls.clip(value, tail=True)
        if streams := cls._streams(value):
            return cls.clip(
                "\n".join(
                    part
                    for field in ("stdout", "stderr")
                    if (part := cls.clip(streams.get(field), tail=True))
                ),
                tail=True,
            )
        if value is None:
            return ""
        return cls.clip(JsonObject.literal(value), tail=True)

    @staticmethod
    def _streams(value: object) -> dict[str, object]:
        """Return *value* when it is a dict with shell output, else an empty dict.

        A shell result always holds ``stdout`` or ``stderr``, so it is never
        empty, and an empty dict reads as "not shell output". Narrowing here
        keeps ``result``'s own *value* a plain object for the JSON fallback.
        """
        if not isinstance(value, dict):
            return {}
        fields = cast("dict[str, object]", value)
        return fields if "stdout" in fields or "stderr" in fields else {}


@dataclass(frozen=True, slots=True)
class ToolUpdate:
    """The small useful portion of a tool event, not the raw input/output."""

    tool: str
    subject: str
    file: str
    result: str
    failed: bool
    completed: bool

    @property
    def identity(self) -> tuple[str, str]:
        """Return the (tool, subject) pair a later outcome of the same work shares."""
        return self.tool, self.subject

    def checkpoint(self) -> HookToolUpdate:
        """Retain identity so a successful retry can clear a restored failure."""
        return {
            "tool": self.tool,
            "subject": self.subject,
            "file": self.file,
            "result": self.result,
            "failed": self.failed,
            "completed": self.completed,
        }

    @classmethod
    def from_payload(cls, payload: dict[str, object], event: str) -> ToolUpdate:
        """Project Claude's explicit success/failure and file-path fields."""
        raw = payload.get("tool_input")
        tool_input = cast("dict[str, object]", raw) if isinstance(raw, dict) else {}
        file = HookText.clip(tool_input.get("file_path"))
        subject = HookToolSubject(payload).resolved()
        failed = event == "PostToolUseFailure"
        if failed:
            result = HookText.clip(payload.get("error"), tail=True) or "tool failed"
        else:
            result = HookText.result(payload.get("tool_response"))
        return cls(
            HookText.clip(payload.get("tool_name")),
            subject,
            file,
            result,
            failed,
            event != "PreToolUse",
        )

    def as_result(self, sequence: int) -> HookToolResult:
        """Expose only curated tool details in the snapshot."""
        return {"relay_seq": sequence, "tool": self.tool, "result": self.result}
