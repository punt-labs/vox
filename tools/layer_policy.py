"""Derive the component x ring layer tables from the package-structure CSV.

``docs/design/package-structure.csv`` places every module of ``punt_vox`` in a
component and a ring.  The rules of the grid are stated once, here:
:class:`LayerRules` turns a set of layer names into each layer's allowed
imports, and :class:`ModuleGrid` turns the CSV into the per-cell
``[tool.oo-ratchet.layers.*]`` tables and the four-ring ``rings.toml``.
:data:`PROGRAMS` names each program's start module; :class:`Program` derives the
components it may load from that module's cell.

``python tools/layer_policy.py tables`` prints the pyproject tables and
``python tools/layer_policy.py rings`` prints ``rings.toml``; a move rewrites
the CSV's paths and regenerates both.  The tests hold the committed files equal
to what this module derives.
"""

from __future__ import annotations

import csv
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

__all__ = [
    "DELETED",
    "GRID_CSV",
    "NAMESPACE",
    "PROGRAMS",
    "RINGS",
    "TESTING",
    "Cell",
    "LayerRules",
    "ModuleGrid",
    "Program",
    "TomlWriter",
    "main",
]

ROOT = Path(__file__).resolve().parents[1]
GRID_CSV = ROOT / "docs/design/package-structure.csv"
NAMESPACE = "punt_vox"
RINGS = ("domain", "application", "adapters", "entry")
TESTING = "testing"
# A target_path of deleted keeps a removed module's row as the record of
# where it stood; the grid holds only the modules that exist.
DELETED = "deleted"


@final
@dataclass(frozen=True, slots=True)
class Cell:
    """One module's place in the grid: its component and its ring."""

    component: str
    ring: str

    @classmethod
    def of_layer(cls, layer: str) -> Self:
        """Return the cell a ``<component>_<ring>`` layer name stands for."""
        component, _, ring = layer.rpartition("_")
        if ring not in RINGS or not component:
            msg = f"not a grid layer: {layer}"
            raise ValueError(msg)
        return cls(component, ring)

    @property
    def layer(self) -> str:
        """The layer name: ``testing`` has no rings, every other cell does."""
        if self.component == TESTING:
            return TESTING
        return f"{self.component}_{self.ring}"

    @property
    def depth(self) -> int:
        """The ring's index from the inside out; a layer imports at or inside it."""
        return RINGS.index(self.ring)


@final
class LayerRules:
    """The component import table plus the ring order, applied to layer names."""

    # The components each component may import, its own first.  Nothing but the
    # daemon imports the daemon, and core imports nothing outside core.  mcp may
    # import setup because the enablement MCP tool runs the same enablement code
    # as `vox enable`, in the caller's checkout, never through voxd.
    MAY_IMPORT: Mapping[str, tuple[str, ...]] = {
        "core": ("core",),
        "client": ("client", "core"),
        "daemon": ("daemon", "core"),
        "mcp": ("mcp", "setup", "client", "core"),
        "setup": ("setup", "client", "core"),
        "cli": ("cli", "setup", "client", "core"),
        "plugins_claude_code": ("plugins_claude_code", "setup", "client", "core"),
        "panel": ("panel", "client", "core"),
    }
    # `vox mcp`, `vox hook` and `vox panel` are `vox` subcommands, and the vox
    # entry fills the plugin registry, so it alone also reaches these.
    CLI_ENTRY = "cli_entry"
    CLI_ENTRY_EXTRA = ("mcp", "plugins_claude_code", "panel")

    def derive(self, layers: Iterable[str]) -> dict[str, frozenset[str]]:
        """Return each layer's allowed imports, itself excluded."""
        names = sorted(set(layers))
        cells = {name: Cell.of_layer(name) for name in names if name != TESTING}
        derived: dict[str, frozenset[str]] = {}
        for name, cell in cells.items():
            allowed = {
                other
                for other, theirs in cells.items()
                if other != name
                and theirs.component in self.MAY_IMPORT[cell.component]
                and theirs.depth <= cell.depth
            }
            if name == self.CLI_ENTRY:
                allowed |= {
                    other
                    for other, theirs in cells.items()
                    if theirs.component in self.CLI_ENTRY_EXTRA
                }
            derived[name] = frozenset(allowed)
        if TESTING in names:
            derived[TESTING] = frozenset(cells)
        return derived


@final
@dataclass(frozen=True, slots=True)
class Program:
    """One vox program: its name and the module its process starts in."""

    name: str
    entry: str

    def components(self, grid: ModuleGrid) -> frozenset[str]:
        """Return the components the start module's cell may import.

        The vox entry also loads ``mcp``, the plugin and ``panel``, because
        ``vox mcp``, ``vox hook`` and ``vox panel`` are ``vox`` subcommands.
        """
        cell = grid.cells[self.entry]
        allowed = set(LayerRules.MAY_IMPORT[cell.component])
        if cell.layer == LayerRules.CLI_ENTRY:
            allowed.update(LayerRules.CLI_ENTRY_EXTRA)
        return frozenset(allowed)


# Every [project.scripts] target, every `vox` subcommand that runs another
# component's program, every `python -m` the package spawns, and the library
# import.  `vox mcp` runs in the vox process; its row records the MCP server's
# own module graph, from the module `vox mcp` hands control to.
PROGRAMS: tuple[Program, ...] = (
    Program("vox", f"{NAMESPACE}.__main__"),
    Program("vox mcp", f"{NAMESPACE}.mcp.lifecycle"),
    Program("vox hook", f"{NAMESPACE}.plugins.claude_code.hooks"),
    Program(
        "python -m hook_context_relay",
        f"{NAMESPACE}.plugins.claude_code.hook_context_relay",
    ),
    Program("voxd", f"{NAMESPACE}.daemon.daemon"),
    Program("python -m workers.bootstrap", f"{NAMESPACE}.daemon.workers.bootstrap"),
    Program("vox-panel", f"{NAMESPACE}.panel.applet"),
    Program("import punt_vox", NAMESPACE),
)


@final
class ModuleGrid:
    """Every module of the package and the cell the CSV places it in."""

    __slots__ = ("__cells",)

    __cells: dict[str, Cell]

    def __new__(cls, rows: Iterable[Mapping[str, str]]) -> Self:
        """Read ``target_path``, ``component`` and ``ring`` from each live CSV row."""
        self = super().__new__(cls)
        self.__cells = {
            cls.dotted(row["target_path"]): Cell(row["component"], row["ring"])
            for row in rows
            if row["target_path"] != DELETED
        }
        return self

    @classmethod
    def from_csv(cls, path: Path = GRID_CSV) -> Self:
        """Read the grid from the package-structure CSV."""
        with path.open(newline="") as handle:
            return cls(list(csv.DictReader(handle)))

    @staticmethod
    def dotted(path: str) -> str:
        """Return the dotted module name of ``src/punt_vox/...py``."""
        parts = list(Path(path).relative_to("src").with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        return ".".join(parts)

    @property
    def cells(self) -> dict[str, Cell]:
        """Each dotted module name and its cell."""
        return dict(self.__cells)

    def layers(self) -> dict[str, str]:
        """Each module below the root and its layer; the root is exempt."""
        return {
            module: cell.layer
            for module, cell in self.__cells.items()
            if module != NAMESPACE
        }

    def prefixes(self) -> dict[str, list[str]]:
        """Return each layer's prefixes, the fewest that place every module.

        A module takes the layer of its longest matching prefix, so a module
        needs a prefix of its own only when its layer differs from the layer
        its nearest enclosing package resolves to.
        """
        layers = self.layers()
        found: defaultdict[str, list[str]] = defaultdict(list)
        for module, layer in sorted(layers.items()):
            if self._enclosing_layer(module, layers) != layer:
                found[layer].append(module.removeprefix(f"{NAMESPACE}."))
        return dict(found)

    @staticmethod
    def _enclosing_layer(module: str, layers: Mapping[str, str]) -> str | None:
        """Return the layer of the nearest package above ``module``.

        ``None`` when no package below the root encloses it: a root module
        matches no other module's prefix.
        """
        parent = module.rpartition(".")[0]
        while parent.count("."):
            if parent in layers:
                return layers[parent]
            parent = parent.rpartition(".")[0]
        return None

    def rings(self) -> dict[str, list[str]]:
        """Return each ring's modules across components, the root included."""
        found: dict[str, list[str]] = {ring: [] for ring in RINGS}
        for module, cell in sorted(self.__cells.items()):
            found[cell.ring].append(module)
        return found


@final
class TomlWriter:
    """Render the layer tables in the repository's TOML layout."""

    @staticmethod
    def array(key: str, values: Sequence[str]) -> list[str]:
        """Return the lines of a multi-line string array."""
        if not values:
            return [f"{key} = []"]
        return [f"{key} = [", *(f'    "{value}",' for value in values), "]"]

    def tables(self, grid: ModuleGrid) -> str:
        """Return the ``[tool.oo-ratchet.layers.*]`` tables, one per cell."""
        prefixes = grid.prefixes()
        imports = LayerRules().derive(prefixes)
        lines: list[str] = []
        for layer in sorted(prefixes):
            lines.append(f"[tool.oo-ratchet.layers.{layer}]")
            lines.extend(self.array("prefixes", prefixes[layer]))
            lines.extend(self.array("imports", sorted(imports[layer])))
            lines.append("")
        return "\n".join(lines)

    def rings(self, grid: ModuleGrid) -> str:
        """Return ``rings.toml``: the four rings in the fixed ordered form."""
        lines = [
            "# The four rings across components, in oo-ratchet's fixed form, so the",
            "# domain-io and thick-entry checks still run: `make design-rings` lists",
            "# them, `make check-design-rings` gates thick-entry.  Generated from",
            "# docs/design/package-structure.csv by `tools/layer_policy.py rings`.",
            "[tool.oo-ratchet.layers]",
        ]
        for ring, modules in grid.rings().items():
            lines.extend(self.array(ring, modules))
        return "\n".join(lines) + "\n"


def main(argv: Sequence[str]) -> int:
    """Print the pyproject layer tables or ``rings.toml``."""
    grid = ModuleGrid.from_csv()
    writer = TomlWriter()
    match argv[1:]:
        case ["tables"]:
            sys.stdout.write(writer.tables(grid))
        case ["rings"]:
            sys.stdout.write(writer.rings(grid))
        case _:
            sys.stderr.write("usage: layer_policy.py tables|rings\n")
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
