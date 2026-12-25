"""The ``mic`` enable/disable tool: one scoped, action-dispatched verb.

``tool-enable-disable.md`` § 2.14 / TED-35: the Claude Code surface writes the
*same* markers as the ``vox enable`` / ``vox disable`` CLI and takes the same
``scope`` parameter (``"local"`` default, or ``"project"``). Enablement is repo
file operations, not daemon-owned audio state, so this tool acts directly on
:class:`~punt_vox.setup.enablement.RepoEnablement`.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Literal, Self, final

from punt_vox.core.enablement_state import EnablementState
from punt_vox.core.enablement_status import EffectiveEnablement, EnablementScope
from punt_vox.core.seed_notices import SeedNotices
from punt_vox.setup.enablement import RepoEnablement
from punt_vox.setup.enablement_wiring import RepoEnablements
from punt_vox.setup.installer_registry import InstallerMissingError, InstallerRegistry

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

__all__ = ["EnablementTool"]


@final
class EnablementTool:
    """Route a ``mic`` enable/disable action to the per-repo enablement machine."""

    __slots__ = ("_source",)

    _source: Callable[[EnablementScope], RepoEnablement]

    def __new__(cls, source: Callable[[EnablementScope], RepoEnablement]) -> Self:
        """Create an enablement tool that opens each scope's machine with *source*.

        The server's source binds the installer registry ``vox mcp`` built at
        start-up; a test passes one rooted in a temporary repository.
        """
        self = super().__new__(cls)
        self._source = source
        return self

    @classmethod
    def working_in(
        cls,
        directory: Callable[[], Path],
        installers: Callable[[], InstallerRegistry],
    ) -> Self:
        """Create the tool that opens the repository enclosing the caller's directory.

        Both are asked on every call: a session can move to another worktree, and
        the registry arrives from ``vox mcp`` only at start-up.
        """
        return cls(
            lambda scope: RepoEnablements.enclosing(directory(), installers(), scope)
        )

    def dispatch(
        self,
        action: Literal["enable", "disable"],
        scope: EnablementScope = "local",
        *,
        refresh: bool = False,
        opt_out: bool = False,
        clear_opt_out: bool = False,
    ) -> str:
        """Enable or disable vox in the repo the session runs from.

        Args:
            action: ``"enable"`` or ``"disable"``.
            scope: ``"local"`` (personal, gitignored; default) or ``"project"``
                (shared, committed).
            refresh: When ``True`` on ``enable``, overwrite the deposited guide
                from the installed package.
            opt_out: When ``True`` on ``disable`` with ``scope="project"``,
                write committed ``.punt-labs/vox/opt-out``.
            clear_opt_out: When ``True`` on ``enable`` with ``scope="project"``,
                remove ``.punt-labs/vox/opt-out`` and enable.
        """
        try:
            enablement = EnablementTool._open(self._source, action, scope)
        except (InstallerMissingError, ValueError) as exc:
            return self._error(str(exc))
        with SeedNotices.collected() as notices:
            try:
                state = self._apply(
                    enablement,
                    action,
                    refresh=refresh,
                    opt_out=opt_out,
                    clear_opt_out=clear_opt_out,
                )
            except (OSError, ValueError) as exc:
                # A step that ran before the failure may have changed a file
                # and said so; the caller needs both.
                return self._error(str(exc), notices)
        reply: dict[str, object] = {
            "action": action,
            "scope": scope,
            "repo": str(enablement.root),
            "enabled": state.on,
            "status": state.status,
            "marker": str(enablement.marker_path),
            "deciding_file": self._deciding_file(state),
            "shared_guide_loads": state.shared_guide_loads,
        }
        if notices:
            # The call succeeded but left something the user should fix.  The
            # panel hook has no enablement branch: its final fallback shows
            # this whole JSON reply, warning included, with no separate
            # warning line.
            reply["warning"] = "; ".join(notices)
        return json.dumps(reply)

    @staticmethod
    def _open(
        source: Callable[[EnablementScope], RepoEnablement],
        action: Literal["enable", "disable"],
        scope: EnablementScope,
    ) -> RepoEnablement:
        """Return the scope's enablement machine once the request names real values.

        Raises:
            ValueError: If the action or scope is not one the tool accepts, or
                the source cannot build the enablement for this checkout.
            InstallerMissingError: If the source's registry holds no installer for the
                AI tool.
        """
        if action not in ("enable", "disable"):
            msg = f"invalid action '{action}'. Use enable or disable."
            raise ValueError(msg)
        if scope not in ("local", "project"):
            msg = f"invalid scope '{scope}'. Use local or project."
            raise ValueError(msg)
        return source(scope)

    @staticmethod
    def _apply(
        enablement: RepoEnablement,
        action: Literal["enable", "disable"],
        *,
        refresh: bool,
        opt_out: bool,
        clear_opt_out: bool,
    ) -> EffectiveEnablement:
        """Run the requested transition and return the resulting effective state."""
        if action == "enable":
            return enablement.enable(refresh=refresh, clear_opt_out=clear_opt_out)
        return enablement.disable(opt_out=opt_out)

    @staticmethod
    def dormant_reply(name: str, directory: Path) -> str | None:
        """Return the JSON reply for tool *name* when vox is off in *directory*'s repo.

        ``None`` is the contract for "vox is on here (or this tool answers even
        when it is off)": the caller runs the tool as usual.
        """
        if name in ("enablement", "status"):
            return None
        state = EnablementState.resolve_cwd(directory)
        if state is None or state.on:
            return None
        return json.dumps(
            {
                "error": (
                    f"vox is off in this repository ({state.status}); "
                    "run 'vox enable' or '/vox enable' to enable"
                ),
                "enabled": False,
                "status": state.status,
                "deciding_file": EnablementTool._deciding_file(state),
            }
        )

    @staticmethod
    def status_fields(directory: Path) -> dict[str, object]:
        """Return the effective enablement of *directory*'s repo (TED-24)."""
        state = EnablementState.resolve_cwd(directory)
        if state is None:
            return {
                "enabled": None,
                "enablement_status": "no_repo",
                "deciding_file": None,
                "shared_guide_loads": False,
            }
        return {
            "enabled": state.on,
            "enablement_status": state.status,
            "deciding_file": EnablementTool._deciding_file(state),
            "shared_guide_loads": state.shared_guide_loads,
        }

    @staticmethod
    def _deciding_file(state: EffectiveEnablement) -> str | None:
        """Return the deciding file as JSON carries it; ``None`` when none decides."""
        return str(state.deciding_file) if state.deciding_file is not None else None

    @staticmethod
    def _error(message: str, notices: Sequence[str] = ()) -> str:
        """Return a JSON error object -- the tool never raises across its boundary.

        Any *notices* collected before the failure ride along as ``warning``.
        """
        reply = {"error": message}
        if notices:
            reply["warning"] = "; ".join(notices)
        return json.dumps(reply)
