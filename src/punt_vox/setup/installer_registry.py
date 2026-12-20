"""The installers ``vox`` registered at start-up, looked up by tool name."""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar, Self, final

if TYPE_CHECKING:
    from punt_vox.setup.plugin_contract import Installer

__all__ = ["InstallerMissingError", "InstallerRegistry"]


@final
class InstallerMissingError(LookupError):
    """No installer is registered for the AI tool a caller looked up.

    A wiring fault each surface reports in one line; its own class, so a
    ``KeyError`` bug elsewhere in enablement is never mistaken for it.
    """


@final
class InstallerRegistry:
    """Map each AI tool's name to the installer for it.

    ``cli_entry`` builds one and hands it to enablement and the doctor; they
    look an installer up by name and never import one.
    """

    # The tool enablement installs for. A registry without it is a wiring
    # fault, reported when enablement looks it up.
    DEFAULT: ClassVar[str] = "claude-code"

    __slots__ = ("_installers",)

    _installers: dict[str, Installer]

    def __new__(cls) -> Self:
        """Create an empty registry."""
        self = super().__new__(cls)
        self._installers = {}
        return self

    def register(self, name: str, installer: Installer) -> None:
        """Add *installer* for the tool called *name*.

        Raises:
            ValueError: *name* is already registered.
        """
        if name in self._installers:
            msg = f"installer already registered: {name}"
            raise ValueError(msg)
        self._installers[name] = installer

    def installer(self, name: str) -> Installer:
        """Return the installer registered for *name*.

        Raises:
            InstallerMissingError: No installer is registered for *name*.
        """
        try:
            return self._installers[name]
        except KeyError:
            known = ", ".join(sorted(self._installers)) or "none"
            msg = f"no installer registered for {name!r} (registered: {known})"
            raise InstallerMissingError(msg) from None
