"""The playlist Producer: ElevenLabs music generation with varied track lengths.

``MusicProducer`` is the playlist ``Producer``. It wraps an injected
``MusicProvider`` (the existing ``ElevenLabsMusicProvider`` in production, a fake
in tests) and maps the provider's failures onto the two ``Producer`` error
types. It also varies track length: instead of the hard-wired 120s, a
``LengthPolicy`` samples a realistic, slightly-randomized length per Part.
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.types.track_request import TrackRequest
from punt_vox.daemon.programs.mp3_file import write_tags
from punt_vox.daemon.programs.part import Part
from punt_vox.daemon.programs.producer import PartSpec
from punt_vox.daemon.programs.producer_errors import (
    ProducerBadInputError,
    ProducerTransientError,
    ProducerUnavailableError,
)
from punt_vox.daemon.providers.provider_faults import (
    PERMANENT_ERRORS,
    ProviderTransportError,
)
from punt_vox.daemon.providers.provider_status import ProviderStatusError

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.types.provider_protocols import MusicProvider

__all__ = ["LengthPolicy", "MusicProducer"]

# The answers that say no track can be made, whatever the prompt: a rejected key
# or forbidden account (401, 403) and an empty plan (402), which a top-up fixes.
_PAYMENT_REQUIRED: Final = 402
_ACCOUNT_STATUS: Final = frozenset({401, 402, 403})
_PLAYLIST_MIN_MS: Final = 90_000
_PLAYLIST_MAX_MS: Final = 210_000

# The provider's transport faults -- worth a retry. Not every OSError: a local
# PermissionError or a full disk is no network blip, and each retry would be
# paid for and lost too. It escapes to the track attempts instead, which stop
# the creation and leave its tracks unmade with the reason.
_TRANSIENT_ERRORS: Final = (ProviderTransportError, TimeoutError)

# Every provider failure ``produce`` maps; anything else escapes unclassified.
_GENERATION_ERRORS: Final[tuple[type[Exception], ...]] = (
    ProviderStatusError,
    *PERMANENT_ERRORS,
    *_TRANSIENT_ERRORS,
)


@final
class LengthPolicy:
    """Sample a realistic, slightly-randomized Part length in milliseconds.

    Draws a uniform length in the closed range ``[min_ms, max_ms]``; the
    playlist default is 90--210s, so an album's tracks vary in length rather
    than being uniform.
    """

    __slots__ = ("_max_ms", "_min_ms")
    _min_ms: int
    _max_ms: int

    def __new__(
        cls, *, min_ms: int = _PLAYLIST_MIN_MS, max_ms: int = _PLAYLIST_MAX_MS
    ) -> Self:
        """Create a length policy.

        Raises:
            ValueError: If the minimum duration is not positive or exceeds the maximum.
        """
        if min_ms < 1:
            msg = f"min_ms must be >= 1, got {min_ms}"
            raise ValueError(msg)
        if max_ms < min_ms:
            msg = f"max_ms {max_ms} must be >= min_ms {min_ms}"
            raise ValueError(msg)
        self = super().__new__(cls)
        self._min_ms = min_ms
        self._max_ms = max_ms
        return self

    @property
    def min_ms(self) -> int:
        """Return the lower bound of the sampled length."""
        return self._min_ms

    @property
    def max_ms(self) -> int:
        """Return the upper bound of the sampled length."""
        return self._max_ms

    def sample(self) -> int:
        """Return a fresh length in ``[min_ms, max_ms]`` milliseconds."""
        return self._min_ms + secrets.randbelow(self._max_ms - self._min_ms + 1)


@final
class MusicProducer:
    """Produce playlist Parts by wrapping a ``MusicProvider`` (ElevenLabs)."""

    __slots__ = ("_length", "_provider")
    _provider: MusicProvider
    _length: LengthPolicy

    def __new__(cls, provider: MusicProvider, length: LengthPolicy) -> Self:
        """Create a music producer."""
        self = super().__new__(cls)
        self._provider = provider
        self._length = length
        return self

    async def produce(self, spec: PartSpec, target: Path) -> Part:
        """Generate ``spec`` into ``target``, mapping failures to Producer errors.

        Raises:
            ProducerBadInputError: If generation fails permanently, for example on a
                rejected prompt.
            ProducerTransientError: If generation fails transiently, for example on a
                timeout.
            OSError: If the audio or its tags cannot be written. ``target`` exists
                when only the tags are missing.
        """
        try:
            await self._generate(self._provider, spec, target, self._length.sample())
        except _GENERATION_ERRORS as exc:
            raise self._classify(exc) from exc
        return Part(target.name, spec.index)

    @staticmethod
    async def _generate(
        provider: MusicProvider, spec: PartSpec, target: Path, duration_ms: int
    ) -> None:
        """Make the track under a temporary name, tag it, then give it its own.

        Audio named NNN.mp3 is always whole: a daemon that dies mid-write leaves
        only the temporary file, which nothing treats as a track. Audio that
        cannot be tagged gets its name too, so the caller can keep it: it is
        paid for.
        """
        partial = target.with_name(f".{target.name}.part")
        try:
            await provider.generate_track(
                TrackRequest(spec.prompt, duration_ms), partial
            )
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        try:
            write_tags(spec.tags.made_by(provider.model), partial)
        finally:
            partial.replace(target)

    @classmethod
    def _classify(
        cls, exc: Exception
    ) -> ProducerBadInputError | ProducerTransientError | ProducerUnavailableError:
        """Route a generation failure to the Producer error the attempts expect."""
        if cls._is_account_wide(exc):
            return ProducerUnavailableError(cls._account_reason(exc))
        if cls._is_permanent(exc):
            return ProducerBadInputError(str(exc))
        return ProducerTransientError(str(exc))

    @staticmethod
    def _account_reason(exc: Exception) -> str:
        """Return why the provider cannot make any track, as ``music list`` shows."""
        if (
            isinstance(exc, ProviderStatusError)
            and exc.status_code == _PAYMENT_REQUIRED
        ):
            return f"plan or credits exhausted: {exc}"
        return str(exc)

    @staticmethod
    def _is_account_wide(exc: Exception) -> bool:
        """Return whether every track would meet ``exc``: key, host or plan."""
        if isinstance(exc, ProviderStatusError):
            return exc.status_code in _ACCOUNT_STATUS
        return isinstance(exc, PERMANENT_ERRORS)

    @staticmethod
    def _is_permanent(exc: Exception) -> bool:
        """Return whether retrying ``exc`` with the same input cannot succeed.

        An answered failure knows whether it is permanent (bad prompt, ToS).
        Rate limits, 5xx, and network faults are not. Account-wide failures are
        routed before this, by :meth:`_is_account_wide`.
        """
        return isinstance(exc, ProviderStatusError) and exc.is_permanent
