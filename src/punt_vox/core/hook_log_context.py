"""Name the repo and session on every log record a hook process emits."""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.core.dirs import find_repo_name
from punt_vox.core.git_checkout import GitLayoutError
from punt_vox.core.hook_envelope import HookEnvelope

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

_UNKNOWN = "unknown"
# A detached child inherits the bound context through these two variables.
_REPO_ENV = "VOX_HOOK_REPO"
_SESSION_ENV = "VOX_HOOK_SESSION"
# What loggable() emits: printable ASCII, so anything else in an inherited
# value is not ours and is dropped.
_SAFE_VALUE = re.compile(rf"[\x20-\x7e]{{1,{HookEnvelope.LOGGABLE_MAX_LENGTH}}}")


@final
@dataclass(frozen=True, slots=True)
class _Context:
    """The repo and session named in the log prefix."""

    repo: str = _UNKNOWN
    session: str = _UNKNOWN
    # True once a payload was read; a second payload in one process is a bug.
    from_payload: bool = False

    @property
    def prefix(self) -> str:
        """Return the text prepended to each message."""
        return f"[repo={self.repo} session={self.session}] "


_DEFAULT = _Context()


@final
class _PrefixedMessage:
    """A non-string message with the prefix applied when logging formats it.

    Stock logging calls ``str()`` on a message under its error guard in
    ``Handler.emit``; deferring to there keeps a message whose ``__str__``
    raises from escaping out of ``logger.info()`` and killing the hook.
    """

    __slots__ = ("_message", "_prefix")

    _message: object
    _prefix: str

    def __new__(cls, prefix: str, message: object) -> Self:
        """Pair *prefix* with the message object it will precede."""
        self = super().__new__(cls)
        self._prefix = prefix
        self._message = message
        return self

    def __str__(self) -> str:
        """Return the prefixed text of the wrapped message."""
        return self._prefix + str(self._message)

    def __repr__(self) -> str:
        """Return a constructor-style form for debugging."""
        return f"_PrefixedMessage({self._prefix!r}, {self._message!r})"

    def __reduce__(self) -> tuple[type[Self], tuple[str, object]]:
        """Rebuild through ``__new__`` so copy and pickle keep the slots."""
        return (type(self), (self._prefix, self._message))


@final
class _PrefixingFactory:
    """A record factory that prefixes each message with the bound hook context."""

    __slots__ = ("_inner",)

    _inner: Callable[..., logging.LogRecord]

    def __new__(cls, inner: Callable[..., logging.LogRecord]) -> Self:
        """Wrap *inner*, the factory that builds the bare record."""
        self = super().__new__(cls)
        self._inner = inner
        return self

    def __call__(self, *args: object, **kwargs: object) -> logging.LogRecord:
        """Build the record, then prefix its message with the bound context."""
        record = self._inner(*args, **kwargs)
        prefix = HookLogContext.current().prefix
        if isinstance(record.msg, str):
            # With args the message is %-formatted later, so a literal % in the
            # prefix is doubled; without args it is emitted verbatim.
            record.msg = (prefix.replace("%", "%%") if record.args else prefix) + (
                record.msg
            )
        else:
            record.msg = _PrefixedMessage(
                prefix.replace("%", "%%") if record.args else prefix, record.msg
            )
        return record


@final
class HookLogContext:
    """Bind a hook payload's repo and session to every later log record.

    ``install`` runs once from the hook entry point; ``bind`` runs once from
    the one function that reads the payload.  Handlers keep calling
    ``logger.info`` unchanged and a new log line carries the context.  A
    detached child inherits the bound context through the environment.
    """

    __slots__ = ()

    # One hook process binds once, so a plain value serves every thread; a
    # ContextVar would leave a new thread on the default.
    _current: ClassVar[_Context] = _DEFAULT

    @staticmethod
    def current() -> _Context:
        """Return the context now prefixing records."""
        return HookLogContext._current

    @staticmethod
    def install() -> None:
        """Prefix every record from now on; idempotent.

        Starts payload-free (repo and session ``unknown``) so a line logged
        before the payload is read is still marked, or from the context a
        parent process exported.
        """
        factory = logging.getLogRecordFactory()
        if not isinstance(factory, _PrefixingFactory):
            logging.setLogRecordFactory(_PrefixingFactory(factory))
        HookLogContext._current = HookLogContext._inherited()

    @staticmethod
    def bind(data: dict[str, object]) -> None:
        """Bind the repo (from the payload cwd) and session id of *data*.

        Total: a lookup that fails logs one sanitized WARNING and binds
        ``repo=unknown`` rather than killing the hook.
        """
        repo, failure = HookLogContext._repo_of(data)
        session = data.get("session_id")
        previous = HookLogContext._current
        context = _Context(
            repo=repo,
            session=(
                HookEnvelope.loggable(session)
                if isinstance(session, str) and session
                else _UNKNOWN
            ),
            from_payload=True,
        )
        HookLogContext._current = context
        os.environ[_REPO_ENV] = context.repo
        os.environ[_SESSION_ENV] = context.session
        if previous.from_payload:
            logger.warning("hook payload bound twice in one process; replacing context")
        if failure:
            logger.warning(
                "repo name lookup failed (%s); logging repo=unknown", failure
            )

    @staticmethod
    def clear() -> None:
        """Drop the bound context and the copy exported to children."""
        HookLogContext._current = _DEFAULT
        os.environ.pop(_REPO_ENV, None)
        os.environ.pop(_SESSION_ENV, None)

    @staticmethod
    def _repo_of(data: dict[str, object]) -> tuple[str, str]:
        """Return ``(repo, failure)``; no cwd or no repo is ``unknown``, no guess."""
        cwd = HookEnvelope.cwd_of(data)
        if cwd is None:
            return _UNKNOWN, ""
        try:
            name = find_repo_name(Path(cwd))
        except GitLayoutError as exc:
            return _UNKNOWN, str(exc)  # a fixed cause, never file content
        except (OSError, ValueError) as exc:
            return _UNKNOWN, type(exc).__name__
        return (HookEnvelope.loggable(name) if name else _UNKNOWN), ""

    @staticmethod
    def _inherited() -> _Context:
        """Return the context a parent hook process exported, else unknown."""
        repo = os.environ.get(_REPO_ENV, "")
        session = os.environ.get(_SESSION_ENV, "")
        return _Context(
            repo=repo if _SAFE_VALUE.fullmatch(repo) else _UNKNOWN,
            session=session if _SAFE_VALUE.fullmatch(session) else _UNKNOWN,
        )


__all__ = ["HookLogContext"]
