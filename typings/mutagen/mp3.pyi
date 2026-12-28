from pathlib import Path
from typing import IO

from mutagen.id3 import ID3

class MPEGInfo:
    length: float

class MP3:
    info: MPEGInfo
    tags: ID3 | None
    def __init__(self, filething: str | Path | IO[bytes]) -> None: ...
