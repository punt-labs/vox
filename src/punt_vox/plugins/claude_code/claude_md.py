"""Own a single bare ``@``-import line inside a host ``CLAUDE.md``.

Claude Code loads a ``CLAUDE.md`` and resolves any top-level ``@path`` line as
an included file. A punt tool registers exactly one *bare* import line pointing
at a file it owns entirely -- ``@.punt-labs/vox/CLAUDE.md`` in the repo's
``CLAUDE.md``, written only by ``vox enable`` -- so the guide loads in every
session in that repo. Composition happens at read time, when Claude Code
resolves the import;
this module never merges, marks, or manages a section inside the user's file
(``tool-enable-disable.md`` § 2.1). Every byte outside the single import line is
preserved verbatim.

:class:`ClaudeMdImport` implements the full § 2.4 write contract. It composes an
:class:`~punt_vox.core.pinned_directory.PinnedDirectory` for the byte-preserving,
atomic, mode-preserving read and write, and a
:class:`~punt_vox.plugins.claude_code.markdown_doc.MarkdownDoc` for the
top-level match (terminator-insensitive, code-block-aware with balanced-pair
fences and the unterminated-opener guard), and a
:class:`~punt_vox.core.sibling_lock.SiblingLock` to serialize the
read-modify-write against parallel invocations. A
:class:`~punt_vox.plugins.claude_code.host_link.HostLink` decides what a write
replaces: a host that is a link is followed only into its own directory or
below it, and the lock is named from the host path as written, never from the
link's target.

That decision is made again after the lock is taken, and the read and the write
go through the target's directory opened without following a link
(:class:`~punt_vox.core.pinned_directory.PinnedDirectory`): a target swapped for a
link while the lock was awaited is refused, never written through.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.core.host_rule import NO_RULE, HostRule
from punt_vox.core.new_file_mode import NewFileMode
from punt_vox.core.pinned_directory import PinnedDirectory
from punt_vox.plugins.claude_code.host_link import HostLink
from punt_vox.plugins.claude_code.markdown_doc import MarkdownDoc

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["ClaudeMdImport"]


@final
class ClaudeMdImport:
    """Registers or prunes one bare ``@``-import line in a host ``CLAUDE.md``.

    Bind the host file and the exact canonical import line at construction; the
    line is validated once at that boundary (:meth:`_validate`) because it is
    spliced into the host verbatim. :meth:`register` appends it if absent and
    :meth:`prune` removes every top-level match, both under an exclusive sibling
    lock so parallel invocations never lose an update.
    """

    __slots__ = ("_import_line", "_link")

    _import_line: str
    _link: HostLink

    _IMPORT_LINE: ClassVar[re.Pattern[str]] = re.compile(r"@(?:[^\r\n]*\S)?")

    def __new__(
        cls, host_path: Path, import_line: str, rule: HostRule = NO_RULE
    ) -> Self:
        """Create a claude md import.

        *rule* is applied to the destination decided under the lock; the
        default accepts any destination the host's link containment allows.
        """
        cls._validate(import_line)
        self = super().__new__(cls)
        self._import_line = import_line
        self._link = HostLink(host_path, rule)
        return self

    @property
    def path(self) -> Path:
        """Return the host file path."""
        return self._link.host

    @property
    def lock_path(self) -> Path:
        """Return the sibling lock every write of the host file takes."""
        return self._link.lock_path

    @property
    def import_line(self) -> str:
        """Return the canonical ``@``-import line this instance owns."""
        return self._import_line

    def ensure_contained(
        self,
        deposits: tuple[Path, ...],
        action: str,
        *,
        files: tuple[Path, ...] = (),
    ) -> None:
        """Raise ``ValueError`` when a write to the host would land where it must not.

        That is outside the host's directory (TED-15), or inside one of
        *deposits*, the directories vox deposits its own files in: a host
        linked to the deposited guide would get the import line written into
        vox's copy, which a refresh then replaces. Callers that change other
        files before the import line run this first, so a refused link leaves
        every file as it was; the refusal names *action* as the command to run
        again once the link is replaced.
        """
        self._link.refuse_inside(deposits, action, files=files)

    def occurrences(self) -> int:
        """Return how many top-level copies of the import line the host carries."""
        return self._document().occurrences(self._import_line)

    def audit(self) -> int:
        """Return how many top-level copies of the import line the host carries.

        Reads the host once. A pure read -- no lock needed, since every write
        lands atomically and a read therefore never observes a torn file. When
        there are none, :meth:`register` would insert one, so this raises the
        refusal it would raise. Enable runs it before it changes any file, so a
        host ending inside an unclosed fence is refused with every file as it
        was.

        Raises:
            ValueError: The host ends inside a code fence that never closes.
        """
        document = self._document()
        count = document.occurrences(self._import_line)
        if count == 0:
            document.with_inserted(self._import_line)
        return count

    def register(self) -> bool:
        """Insert the import line in sorted position if absent. Return whether changed.

        Idempotent by exact match net of terminator, top-level only: a line
        already present is a no-op, so re-running ``enable`` never duplicates it
        or rewrites the file (TED-12, TED-13). Raises :class:`ValueError`
        instead of inserting an inert line when the file ends inside a fence
        that never closes (TED-14).
        """
        with self._link.held(create=True) as (directory, name):
            doc = MarkdownDoc(directory.read_text(name), str(self._link.host))
            if doc.occurrences(self._import_line) > 0:
                return False
            directory.replace_text(
                name,
                doc.with_inserted(self._import_line),
                new_file_mode=NewFileMode.for_path(self._link.host),
            )
            return True

    def prune(self) -> bool:
        """Remove every top-level occurrence. Return ``True`` if the file changed.

        Collapses an accidental duplicate to zero (``RemoveImport`` 2->0) and
        leaves any inert copy inside a code block untouched. Creates no
        directory: a target whose directory is absent has no line to remove.
        """
        try:
            with self._link.held(create=False) as (directory, name):
                return self._without_import(
                    directory, name, self._import_line, self._link.host
                )
        except FileNotFoundError:
            # The host's directory, or the one its link names, is not there.
            return False

    @staticmethod
    def _without_import(
        directory: PinnedDirectory, name: str, import_line: str, host: Path
    ) -> bool:
        """Rewrite *name* in *directory* without the import; say whether it changed."""
        text = directory.read_text(name)
        new_text = MarkdownDoc(text, str(host)).without(import_line)
        if new_text == text:
            return False
        directory.replace_text(name, new_text, new_file_mode=NewFileMode.for_path(host))
        return True

    def _document(self) -> MarkdownDoc:
        """Return the host as it is on disk, named by its path in a refusal."""
        host = self._link.host
        text = host.read_text(encoding="utf-8", newline="") if host.is_file() else ""
        return MarkdownDoc(text, str(host))

    @classmethod
    def _validate(cls, import_line: str) -> None:
        """Raise ``ValueError`` unless *import_line* is a lone top-level ``@`` line.

        Validated at the construction boundary (PY-EH-1): the line is spliced
        into the host file verbatim, so a padded, multi-line, or non-``@`` value
        would inject a duplicate, a blank line, or inert markdown. One grammar
        states all of it: ``@`` first, no CR or LF anywhere, and no trailing
        whitespace (a leading one already fails the ``@``-first rule).
        """
        if cls._IMPORT_LINE.fullmatch(import_line) is None:
            msg = (
                "import line must be one '@' line with no surrounding "
                f"whitespace: {import_line!r}"
            )
            raise ValueError(msg)
