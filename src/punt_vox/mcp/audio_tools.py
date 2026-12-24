"""The recordings-store ``mic`` verbs behind one subcommand-dispatched ``rec`` tool.

``vox <group> <subcommand>`` maps to the MCP tool ``<group>`` with its first
argument ``<subcommand>``; ``rec`` folds to the same shape as ``music``. One
:class:`RecTool` collapses the five recordings verbs behind a ``subcommand``
argument. Every verb formats a JSON reply and calls exactly one
:class:`~punt_vox.client.sync.VoxClientSync` op -- the same op the ``vox rec``
CLI hits, so both share one code path and no logic is reimplemented here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Literal, Self, final

from punt_vox.core import usage
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.types.voice_tuning import VoiceTuning
from punt_vox.mcp.input_error import CallerInputError
from punt_vox.mcp.rec_store import RecStore
from punt_vox.mcp.synthesis_batch import SegmentBatch

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.client.sync_protocol import SyncClient
    from punt_vox.mcp.caller_settings import CallerSettings

__all__ = ["RecArgs", "RecSubcommand", "RecTool"]

RecSubcommand = Literal["new", "list", "play", "get", "remove"]


@final
@dataclass(frozen=True, slots=True)
class RecArgs:
    """The raw ``rec`` tool arguments bundled for a subcommand handler.

    One frozen value object per call (PY-OO-3) instead of a fan of loose
    parameters threaded through five handlers; each handler reads only the
    fields it needs -- ``new`` the synthesis inputs, ``play``/``get``/``remove``
    the bare store ``ref``.
    """

    # The agent-facing tool description FastMCP serves; its Args section
    # names these fields, and each entry becomes that property's description.
    TOOL_DESCRIPTION: ClassVar[
        str
    ] = """Create, list, play, fetch, or delete stored recordings.

    The recordings store is one daemon-owned directory of MP3s; every reply
    carries a bare store id, never a daemon path.

    Args:
        subcommand: The verb -- ``new`` synthesizes into the store; ``list``
            shows it; ``play``/``get``/``remove`` act on a bare store ``ref``.
        text: Simple text to synthesize (``new``). Ignored when segments set.
        voice: Default voice; falls back to the session voice or provider.
        language: Default ISO 639-1 language code (e.g. 'de', 'ko').
        segments: Segment objects, each with "text" and optional "voice",
            "language", and "vibe_tags".
        rate: Speech rate as a percentage. Defaults to 90.
        name: Bare filename to store under (no path). Content-addressed when
            omitted. Single-segment only.
        stability: ElevenLabs voice stability (0.0-1.0).
        similarity: ElevenLabs voice similarity boost (0.0-1.0).
        style: ElevenLabs voice style/expressiveness (0.0-1.0).
        speaker_boost: ElevenLabs speaker boost toggle.
        ref: The bare store id ``play``/``get``/``remove`` act on.

    Returns:
        JSON string: a list of ``{"id", "bytes", "cached"}`` for ``new``,
        ``{"recordings": [...]}`` for ``list``, ``{"played"}``/
        ``{"id", "bytes", "base64"}``/``{"removed"}`` for the ref verbs, and
        an ``{"error": ...}`` envelope on invalid options or daemon faults.

    Raises:
        ValueError: The synthesis segment batch is malformed.
    """

    subcommand: RecSubcommand
    text: str | None = None
    voice: str | None = None
    language: str | None = None
    # Wire-shaped optional list: the multi-voice segments FastMCP delivers, or
    # absent (PY-TS-14 -- the tool schema needs the list shape).
    segments: list[dict[str, str]] | None = None
    rate: int = 90
    name: str | None = None
    stability: float | None = None
    similarity: float | None = None
    style: float | None = None
    speaker_boost: bool | None = None
    ref: str | None = None

    def spec(self) -> SynthesisSpec:
        """Return the validated per-call synthesis spec these arguments describe.

        Raises:
            ValueError: A voice or rate setting is out of range.
        """
        spec = SynthesisSpec(
            voice=self.voice,
            language=self.language,
            rate=self.rate,
            tuning=VoiceTuning(
                self.stability, self.similarity, self.style, self.speaker_boost
            ),
        )
        spec.validate()
        return spec

    def source(self) -> list[dict[str, str]] | str:
        """Return the segments or text to record.

        Raises:
            ValueError: Neither text nor segments was given.
        """
        source = self.segments if self.segments is not None else self.text
        if source is None:
            msg = "Provide text or segments."
            raise ValueError(msg)
        return source


@final
class RecTool:
    """Dispatch one ``rec`` subcommand to its recordings-store handler.

    Twin of the ``vox rec`` CLI (:class:`~punt_vox.cli.rec.RecCli`): every verb
    formats a JSON reply and calls exactly one :class:`SyncClient` op -- the
    same op the CLI hits. ``new`` speaks in the calling session's vibe, which
    *settings* give; the other verbs act on the store alone.
    """

    __slots__ = ("_settings", "_store")

    _store: RecStore
    _settings: CallerSettings

    def __new__(
        cls,
        client_factory: Callable[[], SyncClient],
        settings: CallerSettings,
    ) -> Self:
        """Create a rec tool."""
        self = super().__new__(cls)
        self._store = RecStore(client_factory)
        self._settings = settings
        return self

    def dispatch(self, args: RecArgs) -> str:
        """Run one ``rec`` call; ``RecArgs.TOOL_DESCRIPTION`` is its contract."""
        if args.subcommand == "new":
            return self._new(args)
        return self._store.run(args.subcommand, args.ref)

    def _new(self, args: RecArgs) -> str:
        """Synthesize speech into the store; return a bare id per segment."""
        try:
            spec, source = RecTool._checked_input(args)
        except ValueError as exc:
            return RecStore.error(str(exc))
        with CallerInputError.raised_for(usage.McpTool.rec.value):
            segments = RecTool._segments(source)
            batch = SegmentBatch(segments)
        if RecTool._names_many(args.name, segments):
            return RecStore.error("name only supported for single-segment calls")

        # Provider, model and voice stay as given: voxd fills what is unset.
        defaults = self._settings.stamped(spec)
        client = self._store.client()

        def _handler(seg_text: str, seg_spec: SynthesisSpec) -> dict[str, object]:
            # The daemon validates explicit names, including "".
            result = client.record(seg_text, seg_spec, name=args.name)
            return result.metadata(include_warning=True)

        return batch.render(defaults, handler=_handler, error_label="Record")

    @staticmethod
    def _checked_input(
        args: RecArgs,
    ) -> tuple[SynthesisSpec, list[dict[str, str]] | str]:  # segments or text
        """Return the validated spec and the segments or text to record.

        A bad rate or voice setting is refused before the missing-input check
        and before any round-trip, as a ``ValueError`` the caller turns into a
        clean ``{"error"}`` envelope (the sibling verbs' contract).
        """
        return args.spec(), args.source()

    @staticmethod
    def _segments(source: list[dict[str, str]] | str) -> list[dict[str, str]]:
        """Return the segments to record; plain text becomes one segment."""
        if isinstance(source, str):
            return [SegmentBatch.text_segment(source)]
        return source

    @staticmethod
    def _names_many(
        name: str | None,  # unset when the caller lets the daemon name it
        segments: list[dict[str, str]],
    ) -> bool:
        """Return whether a name was given for more than one segment."""
        return name is not None and len(segments) > 1
