"""Read/write access to a single vox config file's YAML frontmatter."""

from __future__ import annotations

import errno
import hashlib
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.config_text import ConfigText
from punt_vox.core.config_unreadable_error import ConfigUnreadableError
from punt_vox.core.frontmatter_block import FrontmatterBlock
from punt_vox.core.frontmatter_edit import FrontmatterEdit
from punt_vox.core.paths import run_dir
from punt_vox.core.settings_problems import SettingsProblems
from punt_vox.core.sibling_lock import SiblingLock

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.core.frontmatter_edit import FieldCheck, FieldUpdates

logger = logging.getLogger(__name__)

__all__ = ["ConfigFile", "ConfigLock", "Frontmatter"]

# Expressive mood text: log its length, never the content (PY-CS-11 privacy).
_REDACTED_KEYS = frozenset({"vibe", "vibe_tags"})


@final
class ConfigLock:
    """The lock file for a config path, shared across every spelling of it.

    A repo's ``.punt-labs/vox/`` may be read-only, so its lock lives in the
    pre-provisioned, writable local zone beside it; any other config path
    locks under the run directory, keyed by a digest of its resolved path so
    two custom configs never share a lock. The lock is world-writable: the
    daemon and a user's CLI must both be able to take it.
    """

    __slots__ = ("_target",)
    _target: Path

    def __new__(cls, config_path: Path) -> Self:
        """Resolve *config_path* once so every alias of it maps to one lock."""
        self = super().__new__(cls)
        self._target = config_path.resolve()
        return self

    @property
    def path(self) -> Path:
        """Return the lock file's path."""
        directory = self._target.parent
        if directory.name == "vox" and directory.parent.name == ".punt-labs":
            return directory.parent / "local" / "vox" / f"{self._target.name}.lock"
        digest = hashlib.sha256(str(self._target).encode()).hexdigest()
        return run_dir() / "config-locks" / digest

    def sibling(self) -> SiblingLock:
        """Return the exclusive lock to hold across a read-modify-write."""
        return SiblingLock(self._target, lock_path=self.path, mode=0o666)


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


@final
class Frontmatter:
    """Owns one config file and reads/writes its YAML frontmatter fields."""

    __slots__ = ("_file",)

    _file: ConfigFile

    def __new__(cls, path: Path) -> Self:
        """Create a frontmatter."""
        self = super().__new__(cls)
        self._file = ConfigFile(path)
        return self

    @property
    def path(self) -> Path:
        """Return the backing file path."""
        return self._file.path

    @staticmethod
    def validate_value(value: str) -> None:
        """Reject values that would corrupt the ``key: "<value>"`` round-trip.

        Raises :class:`~punt_vox.core.types.errors.ConfigValueError`. Kept on this
        class because the config layer validates before routing a batch to
        two files, and asks the writer, not the format, whether a value fits.
        """
        FrontmatterBlock.validate_value(value)

    def read_fields(
        self,
        *,
        strict: bool = False,
        problems: SettingsProblems | None = None,  # None: nobody asked what failed.
    ) -> dict[str, str]:
        """Read all fields; strict reads wait for writes and raise on errors.

        A lenient read reports what it passed over to *problems*.
        """
        block = self._read_strictly() if strict else self._file.readable_block(problems)
        return {} if block is None else block.fields()

    def closed_fields(self) -> dict[str, str] | None:
        """Return the fields of a file an edit can land in; None for any other.

        An absent file has no fields (``{}``).  A file with no closed
        frontmatter -- prose, or an opening fence never closed -- answers
        ``None``: no edit may rewrite it.

        Raises:
            OSError: If the file exists but cannot be read.
            UnicodeDecodeError: If the file is not UTF-8.
        """
        return self._editable_fields(self._file.block())

    @staticmethod
    def _editable_fields(block: FrontmatterBlock | None) -> dict[str, str] | None:
        """Return *block*'s fields when an edit can land in it, else None."""
        if block is None:
            return {}
        return block.fields() if block.fenced else None

    def read_snapshot(self) -> dict[str, str]:
        """Return the fields of the last committed file without waiting on a writer.

        Writes replace the file whole, so this sees the old contents or the new
        ones.  It refuses what a strict read refuses, but never takes the lock.
        """
        block = self._file.fenced_block()
        return {} if block is None else block.fields()

    def write_private_fields(self, updates: dict[str, str]) -> None:
        """Write fields to a file no other writer can reach, without its lock.

        For a staged copy in a private directory: the shared lock would only
        leave a lock file behind that nothing reuses.  The write still lands
        whole or not at all.
        """
        for value in updates.values():
            FrontmatterBlock.validate_value(value)
        self._write_fields(self._file.edit(lambda _held: updates, None))

    def _read_strictly(self) -> FrontmatterBlock | None:
        """Wait for any cooperating writer before accepting a snapshot."""
        lock = ConfigLock(self.path).sibling()
        if not lock.path.exists():
            block = self._file.fenced_block()
            if not lock.path.exists():
                return block
        with lock.held():
            return self._file.fenced_block()

    def read_field(self, field: str, *, strict: bool = False) -> str | None:
        """Return a single frontmatter field, or ``None`` if absent.

        By default an unreadable file reads as absent. With *strict*, a file
        that exists but cannot be read or decoded raises, and so does one
        with an opening fence and no closing one: every edit of that file
        faults, so a policy read from it would list entries no edit could
        ever touch. A missing file is a valid, empty policy either way.

        Raises:
            OSError: If *strict* and the file exists but cannot be read, or
                has no closing fence.
            UnicodeDecodeError: If *strict* and the file is not UTF-8.
        """
        block = self._file.fenced_block() if strict else self._file.readable_block()
        return None if block is None else block.field(field)

    def write_fields(
        self,
        updates: dict[str, str],
        *,
        # A plain update has no precondition; checked writes opt in.
        check: FieldCheck | None = None,
    ) -> None:
        """Write multiple key-value pairs in a single read-write cycle.

        Every value is validated up front, so the serialization invariant
        is enforced by the class that serializes -- a caller bypassing
        ``ConfigStore`` still cannot corrupt the frontmatter (PY-EH-1).

        A check runs against the current block under the write lock, and a
        checked write refuses a file without a closing fence, even one that
        already holds every key, instead of editing or rebuilding it. That
        refusal is an ``OSError`` naming the file: the daemon's own config is
        at fault, not the caller's request. Until the lock file exists, the
        check also runs before the lock is taken, so a refused write leaves
        nothing on disk.

        Raises:
            ConfigValueError: If a value cannot be stored.
            ValueError: If *check* refuses.
            OSError: If the file exists but cannot be read, cannot be written,
                or (on a checked write) has no closing fence.
            UnicodeDecodeError: If the file is not UTF-8.
        """
        for value in updates.values():
            FrontmatterBlock.validate_value(value)
        self._replace(self._file.edit(lambda _held: updates, check))

    def update_field(
        self,
        key: str,
        transform: Callable[[str | None], str],
        *,
        check: FieldCheck | None = None,  # None: plain update.
    ) -> str:
        """Replace *key* with ``transform(current)`` in one locked read-modify-write.

        The file lock is held from the read through the write, so a writer
        that lands between them waits instead of being overwritten. *current*
        is ``None`` when the file or the key is absent. The new value is
        returned. A ``ValueError`` from *transform* leaves the file untouched.
        A *check* has the same meaning as on :meth:`write_fields`.

        Raises:
            ConfigValueError: If the new value cannot be stored.
            ValueError: If *check* refuses.
            OSError: If the file exists but cannot be read, cannot be written,
                or (on a checked write) has no closing fence.
            UnicodeDecodeError: If the file is not UTF-8.
        """

        def updates(held: FrontmatterBlock | None) -> dict[str, str]:
            value = transform(None if held is None else held.field(key))
            FrontmatterBlock.validate_value(value)
            return {key: value}

        return self._replace(self._file.edit(updates, check))[key]

    def _replace(self, edit: FrontmatterEdit) -> dict[str, str]:
        """Land *edit* under the lock; return the fields it wrote.

        A checked edit is admitted once before the lock file exists, so a
        refusal leaves nothing on disk. The early read comes before the
        lock-file test: every write holds the lock and its file is never
        removed, so a read that finds no lock file afterwards overlapped no
        write, while a writer that started during the read leaves the check
        to the locked pass.
        """
        # The lock every spelling of this config path shares.
        lock = ConfigLock(self._file.path).sibling()
        if edit.checked:
            held = self._file.block()
            if not lock.path.exists():
                edit.admit(held)
        with lock.held():
            return self._write_fields(edit)

    def _write_fields(self, edit: FrontmatterEdit) -> dict[str, str]:
        """Read and write the config while holding its local-state lock."""
        # Read strictly on write: rebuilding an unreadable file from just
        # the updates would destroy the existing fields we need to preserve.
        held = self._file.block()
        edit.admit(held)
        fields, block = edit.apply(held)
        self._file.replace(block)
        if held is not None:  # Creating the file is not logged as an update.
            self._log_write(fields)
        return fields

    def _log_write(self, updates: dict[str, str]) -> None:
        """Log one INFO summary per write, with the per-field detail at DEBUG.

        A multi-field change (a vibe set writes several) reads as a single
        line, not one per field; the mood keys log their length so the
        expressive text never lands in a durable log.
        """
        path = self._file.path
        for key, value in updates.items():
            shown = f"<{len(value)} chars>" if key in _REDACTED_KEYS else repr(value)
            logger.debug("Config: set %s = %s in %s", key, shown, path)
        logger.info("config: updated %d field(s) in %s", len(updates), path.name)
