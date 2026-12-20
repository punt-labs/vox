"""The voxd music player: project the active source onto a lux scene, and back.

The package is a headless app inside ``voxd`` that mirrors the saved-album catalog
and the current now-playing onto the ``vox.music`` lux scene. ``MusicPlayer`` (in
``player``) is the facade (PY-DP-10); the daemon builds it through
``MusicPlayerSubsystem`` (in ``composition``). Import each from its submodule.
"""

from __future__ import annotations

__all__: list[str] = []
