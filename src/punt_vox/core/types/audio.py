"""Audio request and result value types for punt-vox."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from punt_vox.core.types.voice_tuning import VoiceTuning

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.types.provider_protocols import AudioProviderId

__all__ = [
    "FETCH_CHUNK_BYTES",
    "AudioRequest",
    "AudioResult",
]

# Per-frame byte bound for the chunked ``fetch`` transport. A store file of any
# total size streams as a sequence of ``chunk`` frames, each at most this many
# raw bytes; base64 inflates ~33%, so 256 KiB stays well under the client's
# default 1 MiB receive limit with room for the JSON envelope. There is
# deliberately no total-file ceiling on the daemon.
FETCH_CHUNK_BYTES = 256 * 1024


def _metadata() -> dict[str, str]:
    return {}


@dataclass(frozen=True)
class AudioRequest:
    """Request to synthesize a single audio clip."""

    text: str
    voice: str | None = None
    language: str | None = None
    rate: int | None = None
    tuning: VoiceTuning = field(default_factory=VoiceTuning)
    provider: AudioProviderId | None = None
    metadata: dict[str, str] = field(default_factory=_metadata)
    vibe_tags: str | None = None  # None means no separate session cue to prepend.

    def rate_or(self, default: int) -> int:
        """Return the requested speech rate, or *default* when none was set."""
        return self.rate if self.rate is not None else default

    def result(
        self,
        path: Path,
        text: str,
        provider: AudioProviderId,
        voice: str | None,
        *,
        fallback_language: str | None = None,
    ) -> AudioResult:
        """Return the synthesis result for this request.

        The request's own language wins; *fallback_language* is the voice's.
        """
        return AudioResult(
            path=path,
            text=text,
            provider=provider,
            voice=voice,
            language=self.language or fallback_language,
            metadata=self.metadata,
        )

    @staticmethod
    def validate_language(code: str) -> str:
        """Validate and normalize an ISO 639-1 language code.

        Checks format only (2 lowercase ASCII letters). Does not check
        whether the code is in SUPPORTED_LANGUAGES -- providers decide
        what they support.

        Raises:
            ValueError: If language is not a two-letter ASCII language code.
        """
        normalized = code.strip().lower()
        if len(normalized) != 2 or not normalized.isascii() or not normalized.isalpha():
            msg = (
                f"Invalid language code '{code}'. "
                "Expected ISO 639-1 format (2 letters, e.g. 'de', 'ko')."
            )
            raise ValueError(msg)
        return normalized

    @staticmethod
    def generate_filename(text: str, prefix: str = "") -> str:
        """Generate a deterministic MP3 filename from text content.

        Uses an MD5 hash of the text to produce a stable, filesystem-safe
        filename. An optional prefix is prepended for disambiguation.
        """
        digest = hashlib.md5(text.encode(), usedforsecurity=False).hexdigest()[:12]
        if prefix:
            return f"{prefix}{digest}.mp3"
        return f"{digest}.mp3"


@dataclass(frozen=True)
class AudioResult:
    """Result of an audio synthesis request."""

    path: Path
    text: str
    provider: AudioProviderId
    voice: str | None = None
    language: str | None = None
    metadata: dict[str, str] = field(default_factory=_metadata)

    def to_dict(self) -> dict[str, str]:
        """Serialize to a dict suitable for MCP tool responses."""
        d: dict[str, str] = {
            "path": str(self.path),
            "text": self.text,
            "provider": self.provider.value,
        }
        if self.voice is not None:
            d["voice"] = self.voice
        if self.language is not None:
            d["language"] = self.language
        if self.metadata:
            d.update(self.metadata)
        return d
