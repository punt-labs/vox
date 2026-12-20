"""Classify repository opt-in without consulting daemon worker state."""

from __future__ import annotations

from pathlib import Path
from typing import Self, final

from punt_vox.core.dirs import find_repo_root
from punt_vox.core.enablement_state import EnablementState
from punt_vox.core.hook_envelope import HookEnvelope


@final
class HookContextAdmission:
    """Keep hook enablement policy separate from stamping and transport."""

    __slots__ = ("_payload",)
    _payload: dict[str, object]

    def __new__(cls, payload: dict[str, object]) -> Self:
        """Bind the live hook's session identity and working directory."""
        self = super().__new__(cls)
        self._payload = payload
        return self

    def enabled(self) -> bool:
        """Classify repository enablement via the single TED-24 resolver."""
        text = HookEnvelope.cwd_of(self._payload)
        if text is None:
            return False
        cwd = Path(text)
        root = find_repo_root(cwd)
        if root is not None:
            return EnablementState.resolve(root).on
        for path in (cwd, *cwd.parents):
            state = EnablementState.resolve(path)
            if state.deciding_file is not None:
                return state.on
        return False
