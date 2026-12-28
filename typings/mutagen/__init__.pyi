"""Minimal local stubs for mutagen -- only what vox reads and writes.

mutagen ships ``py.typed`` but its call signatures are unannotated, so
``mypy --strict`` rejects every call as untyped. These stubs type just the
handful of ID3 frames, the ``ID3`` container and the mp3 length vox uses for
its tracks (mirrors the ``typings/pydub`` precedent).
"""

class MutagenError(Exception): ...
