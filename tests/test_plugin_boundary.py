"""Nothing in ``setup`` imports a plugin: enablement reaches one through a registry.

``vox enable``, ``vox disable``, ``vox doctor`` and the ``mic:enablement`` tool
need a Claude Code installer, but ``setup`` may not import
``plugins_claude_code``: a second plugin would then have to be imported there
too.  ``cli_entry`` fills an ``InstallerRegistry`` and hands it down instead.
This test reads every ``setup`` module's imports -- top level, lazy inside a
function, under ``TYPE_CHECKING`` and literal ``import_module`` calls -- and
refuses any that lands in a plugin.  The layers gate counts the same imports;
this test names the rule on its own, so a relabel in the CSV cannot hide it.
"""

from __future__ import annotations

import ast
import csv
from pathlib import Path
from typing import Self, final

import pytest

from tools.layer_policy import DELETED

ROOT = Path(__file__).resolve().parents[1]
GRID_CSV = ROOT / "docs/design/package-structure.csv"
NAMESPACE = "punt_vox"
SETUP = "setup"
PLUGIN_PREFIX = "plugins_"
CLAUDE_CODE_PACKAGE = f"{NAMESPACE}.plugins.claude_code"
# The modules the design places in plugins_claude_code, pinned apart from the
# CSV: a relabel there fails the agreement test and still trips the import check.
CLAUDE_CODE_PLUGIN = frozenset(
    [f"{NAMESPACE}.plugins", CLAUDE_CODE_PACKAGE]
    + [
        f"{CLAUDE_CODE_PACKAGE}.{name}"
        for name in [
            "installer",
            "caller_stamp",
            "claude_md",
            "claude_process",
            "hook_cli",
            "hook_context_admission",
            "hook_context_client",
            "hook_context_relay",
            "hook_context_stage",
            "hook_delivery_retry",
            "hook_payload",
            "hook_sequence",
            "hook_session",
            "hook_speech",
            "hooks",
            "host_link",
            "markdown_doc",
            "markdown_fence",
            "nudge_hook",
            "permission_rules",
            "quips",
            "settings_document",
            "settings_json",
            "settings_registration",
            "vox_owned",
        ]
    ]
)


@final
class ModuleImports:
    """The ``punt_vox`` modules one source file imports, however it imports them."""

    __slots__ = ("_module", "_tree")

    _module: str
    _tree: ast.Module

    def __new__(cls, module: str, source: str) -> Self:
        """Parse *source*, the text of the dotted *module*."""
        self = super().__new__(cls)
        self._module = module
        self._tree = ast.parse(source)
        return self

    def names(self) -> frozenset[str]:
        """Return every dotted ``punt_vox`` module the source names in an import."""
        found: set[str] = set()
        for node in ast.walk(self._tree):
            if isinstance(node, ast.Import):
                found.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                base = self._resolve(node)
                found.add(base)
                found.update(f"{base}.{alias.name}" for alias in node.names)
            elif isinstance(node, ast.Call) and self._is_import_module(node):
                argument = node.args[0]
                if isinstance(argument, ast.Constant) and isinstance(
                    argument.value, str
                ):
                    found.add(argument.value)
        return frozenset(name for name in found if name.startswith(f"{NAMESPACE}."))

    def _resolve(self, node: ast.ImportFrom) -> str:
        """Return the absolute module an ``from ... import`` statement names."""
        if node.level == 0:
            return node.module or ""
        package = self._module.split(".")[: -node.level]
        return ".".join([*package, node.module] if node.module else package)

    @staticmethod
    def _is_import_module(node: ast.Call) -> bool:
        """Return whether *node* calls ``import_module`` with an argument."""
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else None
        if isinstance(func, ast.Name):
            name = func.id
        return name == "import_module" and bool(node.args)


@final
class Grid:
    """Each module's component, as ``docs/design/package-structure.csv`` places it."""

    __slots__ = ("_components", "_paths")

    _components: dict[str, str]
    _paths: dict[str, Path]

    def __new__(cls) -> Self:
        """Read the CSV of the modules that exist."""
        self = super().__new__(cls)
        self._components = {}
        self._paths = {}
        with GRID_CSV.open(newline="") as handle:
            for row in csv.DictReader(handle):
                if row["target_path"] == DELETED:
                    continue
                module = self._dotted(row["target_path"])
                self._components[module] = row["component"]
                self._paths[module] = ROOT / row["target_path"]
        return self

    @staticmethod
    def _dotted(relative: str) -> str:
        """Return the dotted name of the module at ``src/<relative>.py``."""
        parts = list(Path(relative).relative_to("src").with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        return ".".join(parts)

    def setup_modules(self) -> dict[str, Path]:
        """Return every ``setup`` module and its file."""
        return {
            module: self._paths[module]
            for module, component in self._components.items()
            if component == SETUP
        }

    def claude_code_modules(self) -> frozenset[str]:
        """Return every existing module the CSV places in ``plugins_claude_code``."""
        return frozenset(
            module
            for module, component in self._components.items()
            if component == "plugins_claude_code"
        )

    def plugin_imports(self, imports: ModuleImports) -> list[str]:
        """Return the imports among *imports* that land in a plugin component.

        A module pinned in :data:`CLAUDE_CODE_PLUGIN` counts whatever the CSV
        labels it.
        """
        return sorted(
            name
            for name in imports.names()
            if name in CLAUDE_CODE_PLUGIN
            or self._components.get(name, "").startswith(PLUGIN_PREFIX)
        )


@pytest.fixture(scope="module")
def grid() -> Grid:
    return Grid()


def test_the_csv_places_some_modules_in_setup(grid: Grid) -> None:
    """A renamed component would make the check below vacuous."""
    assert f"{NAMESPACE}.{SETUP}.enablement_wiring" in grid.setup_modules()


def test_no_setup_module_imports_a_plugin(grid: Grid) -> None:
    offenders = {
        module: found
        for module, path in grid.setup_modules().items()
        if (found := grid.plugin_imports(ModuleImports(module, path.read_text())))
    }
    assert offenders == {}


_WIRING = f"{NAMESPACE}.{SETUP}.enablement_wiring"


@pytest.mark.parametrize(
    ("added", "expected"),
    [
        (
            "from punt_vox.plugins.claude_code.claude_md import ClaudeMdImport\n",
            "punt_vox.plugins.claude_code.claude_md",
        ),
        (
            (
                "if TYPE_CHECKING:\n"
                "    from punt_vox.plugins.claude_code.settings_registration"
                " import SettingsRegistration\n"
            ),
            "punt_vox.plugins.claude_code.settings_registration",
        ),
        (
            "def _late() -> None:\n    import punt_vox.plugins.claude_code.claude_md\n",
            "punt_vox.plugins.claude_code.claude_md",
        ),
        (
            "from ..plugins.claude_code import settings_registration\n",
            "punt_vox.plugins.claude_code.settings_registration",
        ),
        (
            "importlib.import_module('punt_vox.plugins.claude_code.claude_md')\n",
            "punt_vox.plugins.claude_code.claude_md",
        ),
    ],
    ids=["direct", "type-checking", "lazy", "relative", "import-module"],
)
def test_the_check_refuses_an_import_added_back(
    grid: Grid, added: str, expected: str
) -> None:
    source = grid.setup_modules()[_WIRING].read_text() + "\n" + added
    assert expected in grid.plugin_imports(ModuleImports(_WIRING, source))


def test_the_csv_places_exactly_the_pinned_claude_code_modules(grid: Grid) -> None:
    assert grid.claude_code_modules() == CLAUDE_CODE_PLUGIN


def test_a_relabel_in_the_csv_cannot_hide_a_plugin_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Moving ``claude_md`` out of the plugin fails both checks above."""
    text = GRID_CSV.read_text().replace(
        "src/punt_vox/plugins/claude_code/claude_md.py,plugins_claude_code,",
        "src/punt_vox/plugins/claude_code/claude_md.py,setup,",
    )
    relabelled = tmp_path / "package-structure.csv"
    relabelled.write_text(text)
    monkeypatch.setattr(f"{__name__}.GRID_CSV", relabelled)
    grid = Grid()
    source = "from punt_vox.plugins.claude_code.claude_md import ClaudeMdImport\n"
    assert "punt_vox.plugins.claude_code.claude_md" in grid.plugin_imports(
        ModuleImports(_WIRING, source)
    )
    assert grid.claude_code_modules() != CLAUDE_CODE_PLUGIN
