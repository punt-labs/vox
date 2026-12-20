"""One config file on disk: read it as a frontmatter block, replace it whole."""

from __future__ import annotations

import errno
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.config_text import ConfigText
from punt_vox.core.config_unreadable_error import ConfigUnreadableError
from punt_vox.core.frontmatter_block import FrontmatterBlock
from punt_vox.core.frontmatter_edit import FrontmatterEdit
from punt_vox.core.settings_problems import SettingsProblems

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.frontmatter_edit import FieldCheck, FieldUpdates

logger = logging.getLogger(__name__)

__all__ = ["ConfigFile"]


@final
class ConfigFile:
    """The bytes of one config file, and nothing about what they mean.

    Three reads: a strict one for a writer, which must not mistake an
    unreadable file for an empty one; a fenced one for a policy reader,
    which also refuses a file no edit could land in; and a lenient one for a
    hook subprocess, which must not crash on either. One write, which lands
    whole or not at all.
    """

    __slots__ = ("_text",)

    _text: ConfigText

    def __new__(cls, path: Path) -> Self:
        """Bind the file's path; nothing is read until asked."""
        self = super().__new__(cls)
        self._text = ConfigText(path)
        return self

    @property
    def path(self) -> Path:
        """Return the file's path."""
        return self._text.path

    def edit(
        self,
        updates: FieldUpdates,
        check: FieldCheck | None,  # None: plain edit.
    ) -> FrontmatterEdit:
        """Return an edit of this file, named after it in any refusal or warning."""
        return FrontmatterEdit(self._text.path, updates, check)

    def block(self) -> FrontmatterBlock | None:  # None when absent.
        """Parse the file as UTF-8, or ``None`` if absent.

        Raises:
            OSError: If the file exists but cannot be read.
            UnicodeDecodeError: If the file is not UTF-8.
        """
        text = self._text.read()
        return None if text is None else FrontmatterBlock(text)

    def fenced_block(self) -> FrontmatterBlock | None:  # None when absent.
        """Parse the file strictly, refusing one with no closing fence.

        Every edit of such a file faults, so a policy read from it would list
        entries no edit could ever touch. The refusal is the same ``OSError``
        the writer raises, naming the file for the log alone.

        Raises:
            ConfigUnreadableError: If the file exists but cannot be read, or
                has an opening fence and no closing one.
            UnicodeDecodeError: If the file is not UTF-8.
        """
        block = self.block()
        if block is not None and block.unclosed:
            raise ConfigUnreadableError(
                errno.EBADMSG, "no closing ---", str(self._text.path)
            )
        return block

    def readable_block(
        self,
        problems: SettingsProblems | None = None,  # None: nobody asked what failed.
    ) -> FrontmatterBlock | None:
        """Return the file's frontmatter, or ``None`` if absent or unreadable.

        An I/O or decode failure must degrade to defaults, not crash the hook
        subprocess (PY-EH-1). A missing file is normal and needs no warning.
        A file with no closing fence counts as unreadable and is not parsed,
        so no value comes from a file that is reported as unread. A reader
        that wants to report what it passed over hands in *problems*, which
        learns of it from this same read.
        """
        found = SettingsProblems() if problems is None else problems
        try:
            return self.fenced_block()
        except (OSError, UnicodeDecodeError) as exc:
            logger.warning(
                "Config unreadable, using defaults: %s (%s)", self._text.path, exc
            )
            found.note(exc)
            return None

    def replace(self, block: FrontmatterBlock) -> None:
        """Land *block* as the whole file, or leave the file as it was.

        A sibling temp file renamed over the config: a write that runs out of
        space partway leaves every setting the file held, never a truncated
        file with nothing in it. An existing file is first opened for
        writing, because the rename needs only the directory and would
        otherwise replace a file its owner made read-only; it keeps its
        mode. A new file takes the mode a plain create would under the
        current umask.

        Raises:
            OSError: If the file or its directory cannot be written.
        """
        self._text.replace(block.text)
