"""Which config keys are personal, and which values an enumerated key accepts."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, final

if TYPE_CHECKING:
    from collections.abc import Iterable

logger = logging.getLogger(__name__)

__all__ = ["ConfigValues"]


@final
class ConfigValues:
    """The value rules shared by every reader of a personal setting."""

    # A repo's vox config directory, relative to its root.
    CONFIG_DIR: ClassVar[Path] = Path(".punt-labs") / "vox"
    # Per-user preferences: writes land in gitignored ``vox.local.md``.
    PERSONAL_KEYS: ClassVar[frozenset[str]] = frozenset(
        {"model", "notify", "provider", "speak", "voice"}
    )
    # Keys with a closed set of values; any other personal key is free text.
    ENUMS: ClassVar[dict[str, tuple[str, ...]]] = {
        "notify": ("y", "c", "n"),
        "speak": ("y", "n"),
    }

    # What an invalid value has always read as: notifications off, speech on.
    COERCED: ClassVar[dict[str, str]] = {"notify": "n", "speak": "y"}
    _warned: ClassVar[set[tuple[Path, str, int]]] = set()

    @staticmethod
    def accepts(key: str, value: str) -> bool:
        """Return whether *value* is valid for *key*."""
        allowed = ConfigValues.ENUMS.get(key)
        return allowed is None or value in allowed

    @staticmethod
    def overlay(merged: dict[str, str], layer: dict[str, str]) -> None:
        """Lay one config layer over *merged*, which holds the layers below it.

        A model or voice belongs to the provider it was chosen for.  A layer
        that names a different provider than the one already effective drops
        the lower layers' model and voice (its own, if any, land just after).
        Naming the effective provider again changes nothing, and neither does
        naming one where no lower layer did: nothing below contradicts it, so
        a model set there stays.
        """
        effective = merged.get("provider")
        if effective is not None and layer.get("provider", effective) != effective:
            merged.pop("model", None)
            merged.pop("voice", None)
        merged.update(layer)

    @staticmethod
    def merge(layers: Iterable[dict[str, str]]) -> dict[str, str]:
        """Return *layers*, least specific first, laid over one another in order.

        The one merge every reader and write check uses, so no path sees a
        provider change the others do not.
        """
        merged: dict[str, str] = {}
        for layer in layers:
            ConfigValues.overlay(merged, layer)
        return merged

    @staticmethod
    def valid(
        fields: dict[str, str], keys: frozenset[str], source: Path
    ) -> dict[str, str]:
        """Return the fields of one file that *keys* admit, values made valid.

        The one place a value is judged, for every layer.  An invalid value is
        coerced to what an invalid value has always read as, and that is what
        the layer supplies, so it wins over lower layers exactly as the raw
        value would.  A muting typo (``notify: off``) therefore stays muted, in
        a worktree's main-checkout file too.
        """
        return {
            k: ConfigValues.coerce(k, v, source) for k, v in fields.items() if k in keys
        }

    @staticmethod
    def coerce(key: str, value: str, source: Path) -> str:
        """Return *value*, or the coerced value after one WARNING if it is invalid.

        The warning names *source* and *key*, never the value.
        """
        if ConfigValues.accepts(key, value):
            return value
        coerced = ConfigValues.COERCED[key]
        ConfigValues.warn_once(
            source, key, "Invalid %s in %s, using %r", key, source, coerced
        )
        return coerced

    @staticmethod
    def warn_once(source: Path, key: str, message: str, *args: object) -> None:
        """Log a WARNING once per process for this file's content and key.

        Config is read fresh per hook, refresh and field lookup, so the same
        bad file would otherwise warn on every read; a changed file warns again.
        """
        try:
            stamp = source.stat().st_mtime_ns
        except OSError:
            stamp = 0
        token = (source, key, stamp)
        if token not in ConfigValues._warned:
            ConfigValues._warned.add(token)
            logger.warning(message, *args)
