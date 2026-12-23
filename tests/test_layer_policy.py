"""Pin the component x ring layer policy so a relabel or a widened import is reviewed.

The gate (``make check-layers``) only sees imports.  Moving a module to another
layer, or widening a layer's ``imports``, changes which imports are violations
without touching any code, so both are asserted here.  The rules are stated
once, in ``tools/layer_policy.py``; the pyproject tables must equal what they
derive, and ``docs/design/package-structure.csv`` must agree with the tables.
"""

from __future__ import annotations

import ast
import csv
import json
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import cast

import pytest
from _host_tools import GIT
from oo_ratchet.core.domain.declared_layers import DeclaredLayers

from tools.entry_reach import ModuleReach
from tools.layer_policy import (
    DELETED,
    NAMESPACE,
    RINGS,
    TESTING,
    Cell,
    LayerRules,
    ModuleGrid,
    TomlWriter,
    main,
)

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / NAMESPACE
EXPECTED_MAP = Path(__file__).with_name("layer_map.json")
GRID_CSV = ROOT / "docs/design/package-structure.csv"
PLUGINS = "plugins"
BASELINES = ROOT / ".punt-labs/oo-ratchet"
PYPROJECT = ROOT / "pyproject.toml"
RINGS_TOML = BASELINES / "rings.toml"
# oo-ratchet places no module without a dot, so the gate never sees the root
# package's imports; the CSV puts the root in the client entry cell.
ROOT_LAYER = "client_entry"

type Specs = dict[str, dict[str, list[str]]]


def _layer_table() -> dict[str, object]:
    """Return the raw ``[tool.oo-ratchet.layers]`` table."""
    config = tomllib.loads((ROOT / "pyproject.toml").read_text())
    return cast("dict[str, object]", config["tool"]["oo-ratchet"]["layers"])


def _specs() -> Specs:
    """Return ``{layer: {"prefixes": [...], "imports": [...]}}``."""
    return cast("Specs", _layer_table())


def _declared() -> DeclaredLayers:
    return DeclaredLayers(_layer_table())


def _modules() -> list[str]:
    """Return every dotted module of the package except the root."""
    found: list[str] = []
    for path in PACKAGE.rglob("*.py"):
        parts = list(path.relative_to(ROOT / "src").with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        if len(parts) > 1:
            found.append(".".join(parts))
    return sorted(found)


def _all_grid_rows() -> list[dict[str, str]]:
    with GRID_CSV.open(newline="") as handle:
        return list(csv.DictReader(handle))


def _grid_rows() -> list[dict[str, str]]:
    """Return the rows of the modules that exist, without the deleted ones."""
    return [row for row in _all_grid_rows() if row["target_path"] != DELETED]


def _imports_of(prefix: str) -> dict[str, frozenset[str]]:
    """Return the imports of every layer whose name starts with ``prefix``."""
    return {
        name: frozenset(spec["imports"])
        for name, spec in _specs().items()
        if name.startswith(prefix)
    }


def test_every_module_keeps_its_layer() -> None:
    declared = _declared()
    actual = {module: declared.layer(module) for module in _modules()}
    expected = json.loads(EXPECTED_MAP.read_text())
    assert actual == expected, (
        "a module changed layer or is new; review the placement, then "
        "regenerate tests/layer_map.json"
    )


def test_layer_map_places_every_module_in_exactly_one_layer() -> None:
    expected = cast("dict[str, object]", json.loads(EXPECTED_MAP.read_text()))
    unplaced = [m for m, layer in expected.items() if not isinstance(layer, str)]
    assert unplaced == []
    assert set(expected.values()) == set(_specs())


def test_layer_imports_match_the_grid_rules() -> None:
    specs = _specs()
    actual = {name: frozenset(spec["imports"]) for name, spec in specs.items()}
    assert actual == LayerRules().derive(specs)


def test_layer_names_are_grid_cells() -> None:
    components = set(LayerRules.MAY_IMPORT)
    wrong = [
        name
        for name in _specs()
        if name != TESTING and Cell.of_layer(name).component not in components
    ]
    assert wrong == []


def test_the_csv_lists_every_module_once_at_its_target_path() -> None:
    listed = [ModuleGrid.dotted(row["target_path"]) for row in _grid_rows()]
    assert len(listed) == len(set(listed))
    assert sorted(m for m in listed if m != NAMESPACE) == _modules()


def test_every_csv_target_path_is_a_file() -> None:
    paths = [row["target_path"] for row in _grid_rows()]
    assert [path for path in paths if not (ROOT / path).is_file()] == []


def test_every_module_already_stands_at_its_target_path() -> None:
    """Every move has landed, so a live row's current path is its target."""
    moved = {
        row["module"]: row["target_path"]
        for row in _grid_rows()
        if row["module"] != row["target_path"]
    }
    assert moved == {}


def test_a_deleted_row_names_no_module() -> None:
    deleted = {
        ModuleGrid.dotted(row["module"])
        for row in _all_grid_rows()
        if row["target_path"] == DELETED
    }
    assert deleted.isdisjoint(_modules())


def test_the_grid_skips_deleted_rows() -> None:
    grid = ModuleGrid(_all_grid_rows())
    assert sorted(m for m in grid.cells if m != NAMESPACE) == _modules()


def test_every_csv_row_matches_its_pyproject_layer() -> None:
    """A testing row has no ring in the gate; its ring column is for rings.toml."""
    declared = _declared()
    wrong: dict[str, tuple[str, str | None]] = {}
    for row in _grid_rows():
        module = ModuleGrid.dotted(row["target_path"])
        if module == NAMESPACE:
            continue
        expected = Cell(row["component"], row["ring"]).layer
        if (actual := declared.layer(module)) != expected:
            wrong[module] = (expected, actual)
    assert wrong == {}


def test_csv_rings_are_rings() -> None:
    assert {row["ring"] for row in _grid_rows()} <= set(RINGS)


def test_no_layer_may_import_the_test_helpers() -> None:
    importers = [name for name, spec in _specs().items() if TESTING in spec["imports"]]
    assert importers == []


def test_only_the_daemon_and_testing_import_the_daemon() -> None:
    importers = sorted(
        name
        for name, spec in _specs().items()
        if not name.startswith(("daemon_", TESTING))
        and any(target.startswith("daemon_") for target in spec["imports"])
    )
    assert importers == []


def test_the_daemon_imports_only_the_daemon_and_core() -> None:
    reached = {
        Cell.of_layer(target).component
        for imports in _imports_of("daemon_").values()
        for target in imports
    }
    assert reached == {"daemon", "core"}


def test_core_imports_only_core() -> None:
    reached = {
        Cell.of_layer(target).component
        for imports in _imports_of("core_").values()
        for target in imports
    }
    assert reached == {"core"}


def test_only_the_vox_entry_imports_a_plugin() -> None:
    importers = {
        name
        for name, spec in _specs().items()
        if not name.startswith(f"{PLUGINS}_")
        and any(target.startswith(f"{PLUGINS}_") for target in spec["imports"])
    }
    assert importers == {"cli_entry"}


def test_mcp_may_import_setup_for_the_enablement_tool() -> None:
    assert "setup_application" in _specs()["mcp_application"]["imports"]


def test_prefixes_are_exact_module_names() -> None:
    """A glob would hand every future module that layer's import rights."""
    globs = [
        prefix
        for spec in _specs().values()
        for prefix in spec["prefixes"]
        if "*" in prefix
    ]
    assert globs == []


def test_every_prefix_names_a_module_or_package() -> None:
    """A dead or misspelled prefix claims nothing, so nothing else would notice."""
    relative = [m.removeprefix(f"{NAMESPACE}.") for m in _modules()]
    dead = [
        f"{layer}: {prefix}"
        for layer, spec in _specs().items()
        for prefix in spec["prefixes"]
        if not any(m == prefix or m.startswith(f"{prefix}.") for m in relative)
    ]
    assert dead == []


def test_every_plugin_package_has_its_own_layers() -> None:
    """Each ``plugins/<tool>/`` module sits in a ``plugins_<tool>_<ring>`` layer.

    Sharing a sibling's layer would let two plugins import each other.
    """
    declared = _declared()
    misplaced = {
        module: declared.layer(module)
        for module in _modules()
        if module.startswith(f"{NAMESPACE}.{PLUGINS}.")
        and module.count(".") > 2
        and not str(declared.layer(module)).startswith(
            f"{PLUGINS}_{module.split('.')[2]}_"
        )
    }
    assert misplaced == {}


def test_every_plugin_layer_names_a_component_of_the_table() -> None:
    plugins = {
        Cell.of_layer(name).component
        for name in _specs()
        if name.startswith(f"{PLUGINS}_")
    }
    assert plugins <= set(LayerRules.MAY_IMPORT)


def _import_violations(reach: ModuleReach) -> dict[str, list[str]]:
    """Return each module's imports that its layer may not make.

    Imports count wherever they sit, as in the gate.  The root package stands
    in its CSV cell, ``client_entry``, which the pyproject tables cannot name.
    """
    declared = _declared()
    rules = LayerRules().derive([*_specs(), ROOT_LAYER])

    def layer(module: str) -> str:
        return ROOT_LAYER if module == NAMESPACE else str(declared.layer(module))

    found: dict[str, list[str]] = {}
    for module in [NAMESPACE, *_modules()]:
        source = layer(module)
        allowed = rules[source] | {source}
        if wrong := sorted(
            f"{target} ({layer(target)})"
            for target in reach.imported(module)
            if layer(target) not in allowed
        ):
            found[module] = wrong
    return found


def test_no_module_imports_a_layer_its_layer_may_not_import() -> None:
    """The pytest twin of ``make check-layers``, with the root package placed."""
    assert _import_violations(ModuleReach.from_tree()) == {}


def test_the_import_check_catches_a_core_module_importing_the_daemon() -> None:
    module = f"{NAMESPACE}.core.types.provider_protocols"
    source = "def f():\n    from punt_vox.daemon.dedup import ChimeDedup\n"
    # Every other module reads as empty, so only the planted import counts.
    reach = ModuleReach(
        frozenset(_modules()),
        lambda name: (source, False) if name == module else ("", True),
    )
    assert _import_violations(reach) == {
        module: [f"{NAMESPACE}.daemon.dedup (daemon_domain)"]
    }


def test_the_import_check_catches_the_root_package_importing_the_daemon() -> None:
    """The root ``__init__`` stands in ``client_entry`` and may not load the daemon."""
    source = "from punt_vox.daemon.dedup import ChimeDedup\n"
    reach = ModuleReach(
        frozenset(_modules()),
        lambda name: (source, True) if name == NAMESPACE else ("", True),
    )
    assert _import_violations(reach) == {
        NAMESPACE: [f"{NAMESPACE}.daemon.dedup (daemon_domain)"]
    }


def test_a_forbidden_import_is_refused_by_the_policy() -> None:
    """A core module importing the daemon is outside every rule above."""
    declared = _declared()
    source = declared.layer(f"{NAMESPACE}.core.types.provider_protocols")
    target = declared.layer(f"{NAMESPACE}.daemon.dedup")
    assert source == "core_domain"
    assert target == "daemon_domain"
    assert target not in declared.allowed(source)


def _package_imports(path: Path) -> set[str]:
    """Return every ``punt_vox.*`` module the root ``__init__.py`` at ``path`` imports.

    A relative import in the root package is resolved against ``punt_vox``;
    one that climbs above it cannot name a ``punt_vox`` module, so it is refused.
    """
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level <= 1, f"relative import above {NAMESPACE}: {path}"
            module = node.module or ""
            if node.level == 1:
                module = f"{NAMESPACE}.{module}".rstrip(".")
            if module == NAMESPACE:
                found.update(f"{NAMESPACE}.{alias.name}" for alias in node.names)
            else:
                found.add(module)
    return {name for name in found if name.startswith(f"{NAMESPACE}.")}


def _root_violations(init: Path) -> dict[str, str | None]:
    """Return each import of ``init`` outside the root layer's allowed imports.

    The value is the target's layer; ``None`` means it matches no layer.
    """
    declared = _declared()
    allowed = LayerRules().derive([*_specs(), ROOT_LAYER])[ROOT_LAYER]
    targets = {name: declared.layer(name) for name in _package_imports(init)}
    return {name: layer for name, layer in targets.items() if layer not in allowed}


def test_the_csv_places_the_root_package_in_the_client_entry_cell() -> None:
    assert ModuleGrid.from_csv().cells[NAMESPACE].layer == ROOT_LAYER


def test_the_root_package_imports_only_what_its_layer_allows() -> None:
    init = PACKAGE / "__init__.py"
    assert _package_imports(init), "the root package imports nothing to check"
    assert _root_violations(init) == {}


def _init_with(root: Path, line: str) -> Path:
    """Return a copy of the root ``__init__.py`` with ``line`` appended."""
    init = root / "__init__.py"
    shutil.copyfile(PACKAGE / "__init__.py", init)
    with init.open("a") as handle:
        handle.write(f"{line}\n")
    return init


@pytest.mark.parametrize(
    "line",
    [
        "from punt_vox.daemon.dedup import ChimeDedup",
        "from .daemon.dedup import ChimeDedup",
    ],
)
def test_the_root_package_check_catches_a_forbidden_import(
    tmp_path: Path, line: str
) -> None:
    init = _init_with(tmp_path, line)
    assert _root_violations(init) == {"punt_vox.daemon.dedup": "daemon_domain"}


def test_the_root_package_check_catches_a_relative_package_import(
    tmp_path: Path,
) -> None:
    init = _init_with(tmp_path, "from . import daemon")
    assert _root_violations(init) != {}


def test_the_root_package_check_refuses_an_import_above_the_root(
    tmp_path: Path,
) -> None:
    init = _init_with(tmp_path, "from .. import elsewhere")
    with pytest.raises(AssertionError, match="relative import above punt_vox"):
        _package_imports(init)


def _pyproject_layer_tables() -> str:
    """Return the ``[tool.oo-ratchet.layers.*]`` text of pyproject.toml."""
    text = PYPROJECT.read_text()
    start = text.index("[tool.oo-ratchet.layers.")
    end = text.index("\n[", text.rindex("[tool.oo-ratchet.layers.")) + 1
    return text[start:end]


def test_the_pyproject_tables_are_what_the_generator_writes() -> None:
    expected = TomlWriter().tables(ModuleGrid.from_csv())
    assert _pyproject_layer_tables() == expected


def test_rings_toml_is_what_the_generator_writes() -> None:
    expected = TomlWriter().rings(ModuleGrid.from_csv())
    assert RINGS_TOML.read_bytes() == expected.encode()


@pytest.mark.parametrize("argv", [[], ["bogus"], ["tables", "rings"]])
def test_the_generator_refuses_a_bad_argument(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["layer_policy.py", *argv])
    assert (code, capsys.readouterr().err) == (
        2,
        "usage: layer_policy.py tables|rings\n",
    )


@pytest.mark.subprocess
def test_the_generator_script_exits_2_on_a_bad_argument() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools/layer_policy.py"), "bogus"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2, result.stdout + result.stderr


def _gate(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run ``oo-ratchet layers check`` on a fixture package."""
    return subprocess.run(
        [sys.executable, "-m", "oo_ratchet", "layers", "check", "src/punt_vox/", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        [GIT, "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def _write_tables(root: Path, tables: dict[str, tuple[list[str], list[str]]]) -> None:
    """Write a pyproject with ``{layer: (prefixes, imports)}`` tables."""
    lines = ['[tool.oo-ratchet]\nnamespace = "punt_vox"\nroots = ["src/punt_vox"]\n']
    for layer, (prefixes, imports) in tables.items():
        lines.append(
            f"[tool.oo-ratchet.layers.{layer}]\n"
            f"prefixes = {json.dumps(prefixes)}\nimports = {json.dumps(imports)}\n"
        )
    (root / "pyproject.toml").write_text("\n".join(lines))


def _write_module(root: Path, name: str, source: str = "") -> None:
    path = root / "src" / Path(*name.split(".")).with_suffix(".py")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'"""{name}."""\n{source}')


def _fixture(root: Path) -> str:
    """Commit a three-module package under the policy's own core/daemon rules."""
    rules = LayerRules().derive(["core_domain", "core_adapters", "daemon_domain"])
    _write_tables(
        root,
        {
            "core_domain": (["types"], sorted(rules["core_domain"])),
            "core_adapters": (["paths"], sorted(rules["core_adapters"])),
            "daemon_domain": (["daemon"], sorted(rules["daemon_domain"])),
        },
    )
    _write_module(root, "punt_vox.__init__")
    _write_module(root, "punt_vox.daemon.__init__")
    _write_module(root, "punt_vox.daemon.dedup", "X = 1\n")
    _write_module(root, "punt_vox.paths", "Y = 1\n")
    _write_module(root, "punt_vox.types", "from punt_vox.daemon.dedup import X\n")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    return _git(root, "rev-parse", "HEAD")


@pytest.mark.subprocess
def test_the_gate_fails_a_forbidden_import(tmp_path: Path) -> None:
    base = _fixture(tmp_path)
    result = _gate(tmp_path, "--base-ref", base)
    assert result.returncode != 0
    assert (
        "punt_vox.types -> punt_vox.daemon.dedup  (core_domain -> daemon_domain)"
        in result.stdout
    )


def _clean_fixture(root: Path) -> str:
    """Commit the fixture without its forbidden import, with its empty baseline."""
    _fixture(root)
    _write_module(root, "punt_vox.types", "")
    # The baseline is scratch inside tmp_path, so CI's write guard does not apply.
    update = subprocess.run(
        [
            sys.executable,
            "-m",
            "oo_ratchet",
            "layers",
            "update",
            "src/punt_vox/",
            "--allow-ci-write",
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert update.returncode == 0, update.stdout + update.stderr
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "drop the forbidden import")
    return _git(root, "rev-parse", "HEAD")


@pytest.mark.subprocess
def test_a_moved_module_with_its_prefix_renamed_needs_no_label(tmp_path: Path) -> None:
    """A move renames a prefix and widens nothing, so the gate passes unflagged."""
    clean = _clean_fixture(tmp_path)
    (tmp_path / "src/punt_vox/core").mkdir()
    _write_module(tmp_path, "punt_vox.core.__init__")
    _git(tmp_path, "mv", "src/punt_vox/paths.py", "src/punt_vox/core/paths.py")
    text = (tmp_path / "pyproject.toml").read_text()
    (tmp_path / "pyproject.toml").write_text(
        text.replace('prefixes = ["paths"]', 'prefixes = ["core"]')
    )
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "move paths into core")
    result = _gate(tmp_path, "--base-ref", clean)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.subprocess
def test_moving_a_shared_module_to_a_wider_layer_needs_the_label(
    tmp_path: Path,
) -> None:
    clean = _clean_fixture(tmp_path)
    text = (tmp_path / "pyproject.toml").read_text()
    (tmp_path / "pyproject.toml").write_text(
        text.replace('prefixes = ["types"]', 'prefixes = ["types_moved"]').replace(
            'prefixes = ["paths"]', 'prefixes = ["paths", "types"]'
        )
    )
    _write_module(tmp_path, "punt_vox.types_moved")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "relabel types into the adapters ring")
    refused = _gate(tmp_path, "--base-ref", clean)
    allowed = _gate(tmp_path, "--base-ref", clean, "--allow-config-change")
    assert (refused.returncode, allowed.returncode) == (1, 0), (
        refused.stdout + allowed.stdout + allowed.stderr
    )


def _baseline_keys() -> dict[str, list[str]]:
    oo = json.loads((BASELINES / "oo-baseline.json").read_text())
    coupling = json.loads((BASELINES / "coupling-baseline.json").read_text())
    suppression = json.loads((BASELINES / "suppression-baseline.json").read_text())
    relax = json.loads((BASELINES / "suppression-relax.json").read_text())
    return {
        "oo": list(oo),
        "coupling": list(coupling),
        "suppression": list(suppression["by_file"]),
        "suppression-relax": [entry["file"] for entry in relax],
    }


@pytest.mark.parametrize(
    "baseline", ["oo", "coupling", "suppression", "suppression-relax"]
)
def test_every_baseline_key_names_an_existing_file(baseline: str) -> None:
    """A move that leaves a stale key behind fails here, not silently.

    A key with ``*`` is a ruff per-file-ignores pattern and must match a file.
    """
    stale = [key for key in _baseline_keys()[baseline] if not _names_a_file(key)]
    assert stale == []


def _names_a_file(key: str) -> bool:
    """Return whether ``key`` names a file, or is a pattern matching some file.

    Like ruff's, a pattern that matches a directory covers the files under it.
    """
    if "*" in key:
        return any(
            path.is_file() or any(p.is_file() for p in path.rglob("*"))
            for path in ROOT.glob(key)
        )
    return (ROOT / key).is_file()
