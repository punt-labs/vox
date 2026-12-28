from pathlib import Path

class MPEGInfo:
    length: float

class MP3:
    info: MPEGInfo
    def __init__(self, filething: str | Path) -> None: ...
