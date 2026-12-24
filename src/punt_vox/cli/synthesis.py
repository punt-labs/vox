"""Prepare segments and synthesis settings for the speech and recording CLIs."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Self, final

import typer

from punt_vox.cli.shell_settings import ShellSettings
from punt_vox.cli.text_input import TextInput
from punt_vox.core.session_spec import SessionSpec
from punt_vox.core.types.synthesis import SynthesisSpec

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.cli.api_key_resolver import ApiKeyResolver
    from punt_vox.cli.output_formatter import OutputFormatter


@final
class CliSynthesis:
    """Translate CLI input and repo defaults into requests ready for voxd."""

    __slots__ = ("_text_input",)
    _text_input: TextInput

    def __new__(cls, formatter: OutputFormatter) -> Self:
        """Create a synthesis boundary using the command's formatter."""
        self = super().__new__(cls)
        self._text_input = TextInput(formatter)
        return self

    def prepare(
        self,
        text: str | None,  # File and stdin inputs do not require positional text.
        from_file: Path | None,  # Absent without --from.
        settings: SynthesisSpec,
        api_key: str | None = None,  # Omit to use the provider's configured key.
    ) -> tuple[list[str], SynthesisSpec]:
        """Resolve segments first, then validate options and fill repo defaults."""
        segments = self._text_input.resolve(text, from_file)
        spec = replace(settings, api_key=api_key)
        try:
            spec.validate()
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc
        return segments, CliSynthesis._stamped(spec)

    def resolve_api_key(
        self, resolver: ApiKeyResolver, text: str | None, from_file: Path | None
    ) -> str | None:
        """Resolve the key before speech, setting up stdin if they share it."""
        self._text_input.prepare_shared_stdin(
            text, from_file, api_key_stdin=resolver.uses_stdin
        )
        return resolver.resolve()

    @staticmethod
    def _stamped(spec: SynthesisSpec) -> SynthesisSpec:
        """Return *spec* for this repo, with the vibe tags in force when it sets none.

        Provider, model and voice stay as the user gave them: voxd fills the rest.
        When voxd cannot say, the speech carries no tags: the request that follows
        reports a daemon that is down.
        """
        view = ShellSettings().known()
        tags = None if view is None else view.vibe.tags
        return SessionSpec.for_cwd(tags).fill(spec)
