"""vox's provider key names, bound to the rules that merge them into ``keys.env``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core.keys import (
    HEADER_CARRIED_KEY_NAMES,
    PROVIDER_KEY_NAMES,
    parse_keys_env,
)
from punt_vox.setup.service.key_admission import KeyAdmission
from punt_vox.setup.service.keys_env_merge import KeysEnvMerge

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["KeysEnvCatalog"]


@final
class KeysEnvCatalog:
    """The key names ``keys.env`` may hold, and the merge of a shell onto a file.

    The merge rules know no provider; this class hands them the names the
    provider registry derives, so the shell contributes only variables the
    daemon reads. An entry already in the file is kept, whatever its name: an
    install rewrite carries an obsolete key forward rather than deleting it.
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
