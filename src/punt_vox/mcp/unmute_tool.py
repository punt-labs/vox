"""The ``unmute`` ``mic`` tool: synthesize and play one call's text or segments."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.types.synthesis_errors import (
    ModelNotAvailableError,
    ProviderNotConfiguredError,
)
from punt_vox.core.types.voice_tuning import VoiceTuning
from punt_vox.core.usage import McpTool
from punt_vox.mcp.input_error import CallerInputError
from punt_vox.mcp.synthesis_batch import SegmentBatch

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.client.sync import VoxClientSync
    from punt_vox.mcp.session_config import SessionConfig

__all__ = ["UnmuteArgs", "UnmuteTool"]


@final
@dataclass(frozen=True, slots=True)
class UnmuteArgs:
    """The ``unmute`` tool arguments, one frozen value object per call."""

    # The agent-facing tool description FastMCP serves; its Args section
    # names these fields, and each entry becomes that property's description.
    TOOL_DESCRIPTION: ClassVar[str] = """Synthesize and play audio sequentially.

    Pass either a simple ``text`` string or a ``segments`` list for
    multi-voice sequential playback. Top-level ``voice`` is the default
    for this call; per-segment ``voice`` overrides it. Session-wide
    switches live on their own tools: change the TTS model with
    ``mic:model``, the provider with ``mic:provider``, and the session
    voice with ``mic:voice`` -- ``unmute``'s ``voice`` argument is a
    per-call override on this synthesis, not a session-voice write.

    Args:
        text: Simple text to speak. Ignored when segments is provided.
        voice: Per-call voice for this synthesis. If omitted, uses the
            session voice (set via ``mic:voice``) or provider default.
        language: Default ISO 639-1 language code (e.g. 'de', 'ko').
            Per-segment "language" overrides this.
        segments: List of segment objects, each with "text" (required)
            and optional "voice", "language", and "vibe_tags".
            Per-segment "vibe_tags" override the top-level default.

    Example:
            [{"voice": "roger", "text": "Hello.", "vibe_tags": "[excited]"},
             {"text": "Hi."}]
        rate: Speech rate as percentage. Defaults to 90.
        pause_ms: Pause between segments in milliseconds. Defaults to 500.
        ephemeral: Accepted and ignored; voxd manages its own playback files.
        stability: ElevenLabs voice stability (0.0-1.0).
        similarity: ElevenLabs voice similarity boost (0.0-1.0).
        style: ElevenLabs voice style/expressiveness (0.0-1.0).
        speaker_boost: ElevenLabs speaker boost toggle.
        vibe_tags: ElevenLabs expressive tags (e.g. "[warm] [satisfied]").
            When provided, writes tags to config.

    Returns:
        JSON string with synthesis results.

    Raises:
        CallerInputError: The synthesis settings or segment batch are malformed.
    """

    text: str | None = None
    voice: str | None = None
    language: str | None = None
    # Wire-shaped optional list: the multi-voice segments FastMCP delivers, or
    # absent (PY-TS-14 -- the tool schema needs the list shape).
    segments: list[dict[str, str]] | None = None
    rate: int = 90
    # Reserved for a future multi-segment pause; accepted so the schema keeps it.
    pause_ms: int = 500
    # Accepted for callers; voxd manages its own playback files.
    ephemeral: bool = True
    stability: float | None = None
    similarity: float | None = None
    style: float | None = None
    speaker_boost: bool | None = None
    vibe_tags: str | None = None

    def spec(self) -> SynthesisSpec:
        """Return the per-call synthesis spec these arguments describe."""
        return SynthesisSpec(
            voice=self.voice,
            language=self.language,
            rate=self.rate,
            tuning=VoiceTuning(
                self.stability, self.similarity, self.style, self.speaker_boost
            ),
            vibe_tags=self.vibe_tags,
        )


@final
class UnmuteTool:
    """Synthesize and play one ``unmute`` call through the daemon.

    Holds the session and the daemon client factory as call-time providers, so
    a test that replaces the server's module values is honoured on the next
    call.
    """

    __slots__ = ("_client_factory", "_session_provider")
    _session_provider: Callable[[], SessionConfig]
    _client_factory: Callable[[], VoxClientSync]

    def __new__(
        cls,
        session_provider: Callable[[], SessionConfig],
        client_factory: Callable[[], VoxClientSync],
    ) -> Self:
        """Create an unmute tool."""
        self = super().__new__(cls)
        self._session_provider = session_provider
        self._client_factory = client_factory
        return self

    def dispatch(self, args: UnmuteArgs) -> str:
        """Run one ``unmute`` call; ``UnmuteArgs.TOOL_DESCRIPTION`` is its contract."""
        session = self._session_provider()
        session.refresh_from_config()

        # One per-call spec: validated before any side effect, filled from state below.
        spec = args.spec()

        # Validate BEFORE the vibe write so an error path (missing text/segments)
        # does not leave the session holding new vibe tags the caller never got
        # to synthesize under.
        with CallerInputError.raised_for(McpTool.unmute.value):
            spec.validate()
            if args.segments is None and args.text is None:
                return UnmuteTool._error("Provide text or segments.")
            batch = SegmentBatch(UnmuteTool._segments(args))

        # Fill defaults BEFORE mutating session vibe: a refusal for no provider or
        # a provider-alien model must leave the session untouched, otherwise a
        # refused call still leaks its vibe tags into the next successful
        # synthesis. The refusal is the ``{"error": ...}`` envelope every sibling
        # surface returns, never a bare exception FastMCP would re-raise as a
        # protocol-level ToolError.
        try:
            defaults = session.fill_defaults(spec)
        except (ProviderNotConfiguredError, ModelNotAvailableError) as exc:
            return UnmuteTool._error(str(exc))

        session.set_vibe(tags=args.vibe_tags)

        client = self._client_factory()

        def _synth_handler(seg_text: str, seg_spec: SynthesisSpec) -> dict[str, object]:
            result = client.synthesize(seg_text, seg_spec)
            entry: dict[str, object] = {
                "id": result.request_id,
                "text": seg_text,
                "voice": seg_spec.voice,
                "provider": seg_spec.provider,
                "cached": result.cached,
                **result.outcome_fields(),
            }
            if result.warning is not None:
                entry["warning"] = result.warning
            return entry

        return batch.render(defaults, handler=_synth_handler, error_label="Synthesis")

    @staticmethod
    def _segments(args: UnmuteArgs) -> list[dict[str, str]]:
        """Return the call's segments; plain text becomes one segment."""
        if args.segments is not None:
            return args.segments
        return [SegmentBatch.text_segment(args.text or "")]

    @staticmethod
    def _error(message: str) -> str:
        """Return a JSON error string."""
        return json.dumps({"error": message})
