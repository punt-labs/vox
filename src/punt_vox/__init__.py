"""Vox's public Python API: the voxd clients and the types to call them."""

from __future__ import annotations

from punt_vox.client.results import SynthesizeResult
from punt_vox.client.sync import VoxClientSync
from punt_vox.client.vox_client import VoxClient
from punt_vox.core.client_errors import (
    VoxdConnectionError,
    VoxdProtocolError,
    VoxdRejectionError,
    VoxError,
)
from punt_vox.core.paths import installed_version
from punt_vox.core.types.health import HealthStatus
from punt_vox.core.types.programs import (
    CommandOutcome,
    ProgramStatus,
    ProgramSummary,
    PromptSet,
)
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.voice_target import VoiceTarget

__all__ = [
    "CommandOutcome",
    "HealthStatus",
    "ProgramStatus",
    "ProgramSummary",
    "PromptSet",
    "SynthesisSpec",
    "SynthesizeResult",
    "VoiceTarget",
    "VoxClient",
    "VoxClientSync",
    "VoxError",
    "VoxdConnectionError",
    "VoxdProtocolError",
    "VoxdRejectionError",
    "__version__",
]

# Read from installed metadata; a literal here drifts from pyproject.toml.
__version__ = installed_version()
