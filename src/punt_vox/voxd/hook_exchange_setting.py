"""How many exchanges a session call is given: the ``call_exchanges`` setting."""

from __future__ import annotations

import logging
import re
from typing import Final, final

from punt_vox.config import ConfigStore
from punt_vox.voxd.hook_exchanges import DEFAULT_EXCHANGES, MAX_EXCHANGES

__all__ = ["ExchangeSetting"]

logger = logging.getLogger(__name__)

_FIELD: Final = "call_exchanges"
_WHOLE: Final = re.compile(r"[0-9]{1,3}")  # ASCII only: int() accepts other digits.


@final
class ExchangeSetting:
    """Read the window size from the global vox config, as the allowlist is."""

    __slots__ = ()

    @classmethod
    def global_window(cls) -> int:
        """Return the window the user's global vox config asks for."""
        return cls.read(ConfigStore(ConfigStore.global_dir()))

    @staticmethod
    def read(config: ConfigStore) -> int:
        """Return the configured window, or the default when absent or unusable."""
        raw = config.read_field(_FIELD)
        if raw is None:
            return DEFAULT_EXCHANGES
        value = raw.strip()
        if _WHOLE.fullmatch(value) and int(value) <= MAX_EXCHANGES:
            return int(value)
        logger.warning(
            "Ignoring %s %r: it must be a whole number from 0 to %d; using %d",
            _FIELD,
            raw,
            MAX_EXCHANGES,
            DEFAULT_EXCHANGES,
        )
        return DEFAULT_EXCHANGES
