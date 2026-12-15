"""vox's provider key names, bound to the rules that merge them into ``keys.env``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.keys import HEADER_CARRIED_KEY_NAMES, PROVIDER_KEY_NAMES, parse_keys_env
from punt_vox.service.key_admission import KeyAdmission
from punt_vox.service.keys_env_merge import KeysEnvMerge

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["KeysEnvCatalog"]


@final
class KeysEnvCatalog:
    """The key names ``keys.env`` may hold, and the merge of a shell onto a file.

    The merge rules know no provider; this class hands them the names the
    provider registry derives, so the file can hold no variable the daemon does
    not read and omit none it does.
    """

    __slots__ = ("_admission",)

    _admission: KeyAdmission

    def __new__(cls) -> Self:
        """Bind the registry's key names to the admission rules."""
        self = super().__new__(cls)
        self._admission = KeyAdmission(PROVIDER_KEY_NAMES, HEADER_CARRIED_KEY_NAMES)
        return self

    @property
    def admission(self) -> KeyAdmission:
        """Return the admission rules for vox's key names."""
        return self._admission

    def merge(
        self, text: str, env: Mapping[str, str], *, rotate: bool = False
    ) -> KeysEnvMerge:
        """Return the merge of *env* onto the keys stored in keys.env *text*."""
        return KeysEnvMerge(self._admission, parse_keys_env(text), env, rotate=rotate)
