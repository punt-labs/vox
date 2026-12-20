"""Typer option annotations shared by the speech and recording commands."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

__all__ = [
    "ApiKeyFileOpt",
    "ApiKeyOpt",
    "ApiKeyStdinFlag",
    "FromOpt",
    "LanguageOpt",
    "ModelOpt",
    "OnceOpt",
    "ProviderOpt",
    "RateOpt",
    "SimilarityOpt",
    "SpeakerBoostFlag",
    "StabilityOpt",
    "StyleOpt",
    "VoiceOpt",
]

FromOpt = Annotated[
    Path | None,
    typer.Option("--from", help="JSON file with segments array.", exists=True),
]
LanguageOpt = Annotated[
    str | None,  # Omitting --language leaves provider language selection unchanged.
    typer.Option("--language", "--lang", help="ISO 639-1 language code (e.g. de, ko)."),
]
ModelOpt = Annotated[
    str | None,
    typer.Option(
        "--model",
        help="Model name (e.g. eleven_v3, tts-1). Provider-specific.",
    ),
]
ProviderOpt = Annotated[
    str | None,
    typer.Option(
        "--provider",
        help=(
            "TTS provider (elevenlabs, polly, openai, say, espeak)."
            " Default: this repo's vox.md provider (vox provider <name>)."
        ),
    ),
]
RateOpt = Annotated[
    int,
    typer.Option(
        "--rate", help="Positive speech rate percentage (e.g. 90 = 90% speed)."
    ),
]
SimilarityOpt = Annotated[
    float | None,
    typer.Option("--similarity", help="ElevenLabs voice similarity boost (0.0-1.0)."),
]
SpeakerBoostFlag = Annotated[
    bool | None,
    typer.Option("--speaker-boost", help="Enable ElevenLabs speaker boost."),
]
StabilityOpt = Annotated[
    float | None,
    typer.Option("--stability", help="ElevenLabs voice stability (0.0-1.0)."),
]
StyleOpt = Annotated[
    float | None,
    typer.Option("--style", help="ElevenLabs voice style/expressiveness (0.0-1.0)."),
]
VoiceOpt = Annotated[
    str | None,
    typer.Option("--voice", help="vox.md voice for its provider, or provider default."),
]
OnceOpt = Annotated[
    int | None,
    typer.Option(
        "--once",
        min=0,
        help=(
            "Skip playback if the same text played within this many seconds. "
            "Use 0 or omit the option to play every time."
        ),
    ),
]
ApiKeyOpt = Annotated[
    str | None,
    typer.Option(
        "--api-key",
        envvar="VOX_API_KEY",
        help=(
            "Per-call provider API key. Forwarded to voxd over the local "
            "WebSocket and used for this single synthesis request only. "
            "Lets a single user maintain multiple ElevenLabs/OpenAI keys "
            "for per-project billing attribution without juggling "
            "environment variables. Not persisted, not logged, never "
            "echoed to stdout. vox is single-user — this is cost-tracking, "
            "not multi-tenant isolation. Passing --api-key literally on "
            "the command line exposes the value via 'ps' and shell history; "
            "prefer VOX_API_KEY env var, --api-key-file, or --api-key-stdin "
            "for real credentials."
        ),
    ),
]
ApiKeyFileOpt = Annotated[
    Path | None,
    typer.Option(
        "--api-key-file",
        help=(
            "Read per-call provider API key from a file. Safer than "
            "--api-key on the command line because the value never "
            "appears in argv, shell history, or 'ps'. The file should "
            "be mode 0600; vox warns if any group or other permission "
            "bits are set. Empty files and non-files are rejected. "
            "Trailing whitespace and newlines are stripped."
        ),
    ),
]
ApiKeyStdinFlag = Annotated[
    bool,
    typer.Option(
        "--api-key-stdin",
        help=(
            "Read per-call provider API key from stdin (one line). "
            "Safer than --api-key on the command line because the "
            "value never appears in argv. Intended for piped input "
            "from a password manager, e.g. 'pass show vox/project | "
            "vox say ... --api-key-stdin'. Refuses to read from a "
            "tty."
        ),
    ),
]
