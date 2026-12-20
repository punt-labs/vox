"""Hold each vox program to the components it may load.

``tests/entry_reach.json`` records, per program, every ``punt_vox`` module the
program can reach by import that lies outside the components its start module
may import.  The assertion is equality, so reaching a new module fails and so
does dropping a recorded one: every change to a program's reach is an edit of
that file, seen in review.  The target is an empty list for each program but
the daemon's, which loads the root package's library API (and with it
``client``) because every ``punt_vox.daemon.*`` import runs
``punt_vox/__init__.py`` first.
"""

from __future__ import annotations

import ast
import json
import sys
import tomllib
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

import tools.entry_reach
from tools.entry_reach import ImportScanner, ModuleReach
from tools.layer_policy import NAMESPACE, PROGRAMS, ModuleGrid, Program

if TYPE_CHECKING:
    from collections.abc import Mapping

ROOT = Path(__file__).resolve().parents[1]
ENTRY_REACH = Path(__file__).with_name("entry_reach.json")
PACKAGE = ROOT / "src" / NAMESPACE


@pytest.fixture(scope="module")
def grid() -> ModuleGrid:
    return ModuleGrid.from_csv()


@pytest.fixture(scope="module")
def tree() -> ModuleReach:
    return ModuleReach.from_tree()


def _outside(reach: ModuleReach, program: Program, grid: ModuleGrid) -> list[str]:
    """Return the modules ``program`` reaches outside its components."""
    components = {module: cell.component for module, cell in grid.cells.items()}
    return reach.outside(program.entry, program.components(grid), components)


def test_each_program_reaches_only_its_own_components(
    tree: ModuleReach, grid: ModuleGrid
) -> None:
    recorded = json.loads(ENTRY_REACH.read_text())
    actual = {program.name: _outside(tree, program, grid) for program in PROGRAMS}
    assert actual == recorded, (
        "a program's reach changed; review it, then write this to "
        f"tests/entry_reach.json:\n{json.dumps(actual, indent=2)}"
    )


def test_the_walker_and_the_policy_name_one_namespace() -> None:
    assert tools.entry_reach.NAMESPACE == NAMESPACE


def test_every_program_starts_in_a_module_of_the_grid(grid: ModuleGrid) -> None:
    assert [p.entry for p in PROGRAMS if p.entry not in grid.cells] == []


def test_every_project_script_is_a_program() -> None:
    scripts: Mapping[str, str] = tomllib.loads((ROOT / "pyproject.toml").read_text())[
        "project"
    ]["scripts"]
    targets = {target.partition(":")[0] for target in scripts.values()}
    assert targets - {p.entry for p in PROGRAMS} == set()


def _dash_m_targets() -> set[str]:
    """Return every ``punt_vox`` module the package runs with ``python -m``.

    A ``-m`` not followed by a string literal raises :class:`ValueError`: the
    scan cannot tell which program it starts.
    """
    found: set[str] = set()
    for path in PACKAGE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.List | ast.Tuple | ast.Call):
                continue
            items = node.args if isinstance(node, ast.Call) else node.elts
            values = [e.value if isinstance(e, ast.Constant) else None for e in items]
            for flag, target in pairwise([*values, None]):
                if flag != "-m":
                    continue
                if not isinstance(target, str):
                    msg = f"{path}:{node.lineno}: -m is not followed by a module name"
                    raise ValueError(msg)
                if target.split(".")[0] == NAMESPACE:
                    found.add(target)
    return found


def test_every_dash_m_target_is_a_program() -> None:
    """``python -m P`` runs ``P.__main__`` when ``P`` is a package."""
    entries = {p.entry for p in PROGRAMS}
    missing = {
        target
        for target in _dash_m_targets()
        if target not in entries and f"{target}.__main__" not in entries
    }
    assert missing == set()


def test_the_dash_m_scan_finds_both_known_targets() -> None:
    assert {
        f"{NAMESPACE}.plugins.claude_code.hook_context_relay",
        f"{NAMESPACE}.daemon.workers.bootstrap",
    } <= _dash_m_targets()


@pytest.mark.parametrize(
    "source",
    [
        "argv = [sys.executable, '-m', target]\n",
        "run(sys.executable, '-m', f'punt_vox.{name}')\n",
        "argv = [sys.executable, '-m']\n",
    ],
)
def test_the_dash_m_scan_refuses_a_target_it_cannot_read(
    source: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``-m`` whose module is not a string literal could start any program."""
    (tmp_path / "spawn.py").write_text(source)
    monkeypatch.setattr(sys.modules[__name__], "PACKAGE", tmp_path)
    with pytest.raises(ValueError, match=r"spawn\.py"):
        _dash_m_targets()


def test_the_vox_entry_may_load_its_subcommands(grid: ModuleGrid) -> None:
    assert Program("vox", f"{NAMESPACE}.__main__").components(grid) == {
        "cli",
        "setup",
        "client",
        "core",
        "mcp",
        "plugins_claude_code",
        "panel",
    }


def test_the_daemon_may_load_only_daemon_and_core(grid: ModuleGrid) -> None:
    assert Program("voxd", f"{NAMESPACE}.daemon.daemon").components(grid) == {
        "daemon",
        "core",
    }


def test_a_reached_module_outside_the_programs_components_is_recorded(
    grid: ModuleGrid,
) -> None:
    """``vox mcp`` reaching a cli module shows up in its row."""
    cli_module = f"{NAMESPACE}.cli.options"
    assert grid.cells[cli_module].component == "cli"
    sources = {
        "punt_vox": ("", True),
        "punt_vox.mcp": ("", True),
        "punt_vox.mcp.lifecycle": (f"import {cli_module}\n", False),
        "punt_vox.cli": ("", True),
        cli_module: ("", False),
    }
    reach = ModuleReach(frozenset(sources), sources.__getitem__)
    mcp = Program("vox mcp", f"{NAMESPACE}.mcp.lifecycle")
    assert _outside(reach, mcp, grid) == [f"{NAMESPACE}.cli", cli_module]


# The walker, on an in-memory tree.


def _reach(sources: Mapping[str, tuple[str, bool]], entry: str) -> frozenset[str]:
    return ModuleReach(frozenset(sources), sources.__getitem__).reach(entry)


def test_relative_imports_resolve_against_the_importing_package() -> None:
    source = (
        "from ..daemon import sessions\nfrom . import host\nimport punt_vox.core.run\n"
    )
    assert ImportScanner().imports(
        source, "punt_vox.client.connection", is_package=False
    ) == {
        ("punt_vox.daemon", "sessions"),
        ("punt_vox.client", "host"),
        ("punt_vox.core.run", ""),
    }


def test_a_package_init_resolves_relative_imports_against_itself() -> None:
    assert ImportScanner().imports(
        "from . import x\n", "punt_vox.client", is_package=True
    ) == {("punt_vox.client", "x")}


def test_imports_inside_functions_and_dynamic_imports_count() -> None:
    source = (
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    from punt_vox.daemon import sessions\n"
        "def run() -> None:\n"
        "    import punt_vox.relay\n"
        "    importlib.import_module('punt_vox.mcp.server')\n"
        "    __import__('punt_vox.daemon.talk')\n"
        "    import_module('json')\n"
    )
    assert ImportScanner().imports(source, "punt_vox.cli_x", is_package=False) == {
        ("punt_vox.daemon", "sessions"),
        ("punt_vox.relay", ""),
        ("punt_vox.mcp.server", ""),
        ("punt_vox.daemon.talk", ""),
    }


def _scan(source: str, module: str = "punt_vox.mcp.lifecycle") -> set[tuple[str, str]]:
    return ImportScanner().imports(source, module, is_package=False)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "from importlib import import_module as im\nim('punt_vox.cli.options')\n",
            "punt_vox.cli.options",
        ),
        (
            "import importlib as il\nil.import_module('punt_vox.cli.options')\n",
            "punt_vox.cli.options",
        ),
        ("importlib.import_module(name='punt_vox.cli')\n", "punt_vox.cli"),
        ("importlib.import_module('.server', __package__)\n", "punt_vox.mcp.server"),
        ("importlib.import_module('.server', 'punt_vox.mcp')\n", "punt_vox.mcp.server"),
        (
            "importlib.import_module(package=__package__, name='..cli')\n",
            "punt_vox.cli",
        ),
        ("importlib.import_module('.x', __name__)\n", "punt_vox.mcp.lifecycle.x"),
    ],
)
def test_a_dynamic_import_resolves_every_literal_form(
    source: str, expected: str
) -> None:
    assert _scan(source) == {(expected, "")}


@pytest.mark.parametrize(
    "source",
    [
        "importlib.import_module(name)\n",
        "importlib.import_module(f'punt_vox.{name}')\n",
        "importlib.import_module(name=name)\n",
        "importlib.import_module()\n",
        "import importlib as il\nil.import_module(name)\n",
        "from importlib import import_module as im\nim(name)\n",
        "other.import_module(name)\n",
        "__import__(name)\n",
        "__import__('server', globals(), None, (), 1)\n",
        "__import__('server', level=depth)\n",
        "importlib.import_module('.server')\n",
        "importlib.import_module('.server', package)\n",
        "importlib.import_module(name='.server', package=package)\n",
        "importlib.import_module('....server', __package__)\n",
    ],
)
def test_a_dynamic_import_it_cannot_resolve_is_refused(source: str) -> None:
    """An unresolved name could load any module, so the scan stops."""
    with pytest.raises(LookupError, match=r"punt_vox\.mcp\.lifecycle"):
        _scan(source)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("__import__('punt_vox', fromlist=['daemon'])\n", {("punt_vox", "daemon")}),
        (
            "__import__('punt_vox.a', globals(), locals(), ['b'], 0)\n",
            {("punt_vox.a", "b")},
        ),
        (
            "__import__('punt_vox', fromlist=('a', 'b'))\n",
            {("punt_vox", "a"), ("punt_vox", "b")},
        ),
        ("__import__('punt_vox.a', fromlist=[])\n", {("punt_vox.a", "")}),
        ("__import__('punt_vox.a', None, None, None)\n", {("punt_vox.a", "")}),
    ],
)
def test_a_dunder_import_fromlist_names_its_members(
    source: str, expected: set[tuple[str, str]]
) -> None:
    """A fromlist loads its members the way ``from name import member`` does."""
    assert _scan(source) == expected


@pytest.mark.parametrize(
    "source",
    [
        "__import__('punt_vox', fromlist=names)\n",
        "__import__('punt_vox', None, None, ['a', member])\n",
        "__import__('punt_vox', fromlist=[*names])\n",
    ],
)
def test_a_fromlist_it_cannot_read_is_refused(source: str) -> None:
    with pytest.raises(LookupError, match=r"punt_vox\.mcp\.lifecycle:1:"):
        _scan(source)


@pytest.mark.parametrize(
    "source",
    [
        "import importlib\nload = importlib.import_module\n",
        "from importlib import import_module\nf = import_module\n",
        "from importlib import import_module as im\nhooks = [im]\n",
        "import builtins\nimp = __import__\n",
        "import functools\nfunctools.partial(importlib.import_module, 'punt_vox')\n",
        "import importlib\nmap(importlib.import_module, names)\n",
        "import importlib\ngetattr(importlib, 'import_module')(name)\n",
        "import builtins\ngetattr(builtins, '__import__')('punt_vox')\n",
        "import builtins\nloader = builtins.__import__\n",
        "from builtins import __import__ as imp\nhooks = [imp]\n",
        "from importlib import __import__ as f\nload = f\n",
        "import importlib\ngetattr(importlib, name)('punt_vox')\n",
        "import importlib as il\nloader = getattr(il, name)\n",
        "import builtins\nloader = getattr(builtins, name)\n",
    ],
)
def test_a_loader_used_as_a_value_is_refused(source: str) -> None:
    """A loader passed around as a value loads whatever it is later called with."""
    with pytest.raises(LookupError, match=r"punt_vox\.mcp\.lifecycle:2:"):
        _scan(source)


def test_a_computed_getattr_on_another_module_is_not_a_loader() -> None:
    assert _scan("import os\ngetattr(os, name)\n") == set()


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "from builtins import __import__ as imp\nimp('punt_vox.daemon')\n",
            {("punt_vox.daemon", "")},
        ),
        (
            (
                "from importlib import __import__ as f\n"
                "f('punt_vox', fromlist=['daemon'])\n"
            ),
            {("punt_vox", "daemon")},
        ),
        (
            (
                "from builtins import __import__\n"
                "__import__('punt_vox', None, None, ['a'], 0)\n"
            ),
            {("punt_vox", "a")},
        ),
    ],
)
def test_an_imported_dunder_import_is_followed_like_dunder_import(
    source: str, expected: set[tuple[str, str]]
) -> None:
    assert _scan(source) == expected


@pytest.mark.parametrize(
    "source",
    [
        "from builtins import __import__ as imp\nimp('server', None, None, (), 1)\n",
        "from builtins import __import__ as imp\nimp('punt_vox', fromlist=names)\n",
        "from importlib import __import__ as f\nf(name)\n",
    ],
)
def test_an_imported_dunder_import_it_cannot_read_is_refused(source: str) -> None:
    with pytest.raises(LookupError, match=r"punt_vox\.mcp\.lifecycle:2:"):
        _scan(source)


@pytest.mark.parametrize(
    ("source", "module", "is_package"),
    [
        ("from ... import x\n", "punt_vox.client.connection", False),
        ("from .. import x\n", "punt_vox", True),
        ("from . import x\n", "toplevel", False),
    ],
)
def test_a_relative_import_above_the_top_package_is_refused(
    source: str, module: str, *, is_package: bool
) -> None:
    with pytest.raises(LookupError, match="beyond the top"):
        ImportScanner().imports(source, module, is_package=is_package)


def test_the_tree_refuses_a_module_that_is_not_there(tree: ModuleReach) -> None:
    """A reader that returned empty source would let the walk end unseen."""
    with pytest.raises(LookupError, match=r"punt_vox\.no_such_module"):
        tree.reach(f"{NAMESPACE}.no_such_module")


def test_the_real_tree_reads_the_root_package_imports(tree: ModuleReach) -> None:
    assert f"{NAMESPACE}.client.vox_client" in tree.imported(NAMESPACE)


def test_reach_loads_every_package_above_a_module() -> None:
    sources = {
        "punt_vox": ("", True),
        "punt_vox.daemon": ("", True),
        "punt_vox.daemon.app": ("", False),
    }
    assert _reach(sources, "punt_vox.daemon.app") == set(sources)


def test_reach_follows_what_a_package_init_imports() -> None:
    """Loading any submodule runs the root ``__init__``, and so what it imports."""
    sources = {
        "punt_vox": ("from punt_vox.client import VoxClient\n", True),
        "punt_vox.client": ("", True),
        "punt_vox.daemon": ("", True),
        "punt_vox.daemon.app": ("", False),
    }
    assert "punt_vox.client" in _reach(sources, "punt_vox.daemon.app")


def test_reach_follows_a_function_level_import() -> None:
    sources = {
        "punt_vox": ("", True),
        "punt_vox.cli": ("def run():\n    from punt_vox import mcp\n", False),
        "punt_vox.mcp": ("", False),
    }
    assert "punt_vox.mcp" in _reach(sources, "punt_vox.cli")


def test_reach_follows_a_literal_import_module() -> None:
    sources = {
        "punt_vox": ("", True),
        "punt_vox.lifecycle": (
            "import importlib\nimportlib.import_module('punt_vox.server')\n",
            False,
        ),
        "punt_vox.server": ("", False),
    }
    assert "punt_vox.server" in _reach(sources, "punt_vox.lifecycle")


def test_reach_follows_a_relative_import() -> None:
    sources = {
        "punt_vox": ("", True),
        "punt_vox.a": ("", True),
        "punt_vox.a.b": ("from ..c import d\n", False),
        "punt_vox.c": ("", True),
        "punt_vox.c.d": ("", False),
    }
    assert "punt_vox.c.d" in _reach(sources, "punt_vox.a.b")


def test_reach_takes_a_name_from_a_module_as_that_module() -> None:
    sources = {
        "punt_vox": ("", True),
        "punt_vox.a": ("from punt_vox.b import Thing\n", False),
        "punt_vox.b": ("", False),
    }
    reached = _reach(sources, "punt_vox.a")
    assert ("punt_vox.b" in reached, "punt_vox.b.Thing" in reached) == (True, False)


def test_reach_rejects_an_import_of_a_missing_module() -> None:
    """A misspelled target fails rather than counting as its parent package."""
    sources = {
        "punt_vox": ("", True),
        "punt_vox.a": (
            "import importlib\nimportlib.import_module('punt_vox.b')\n",
            False,
        ),
    }
    with pytest.raises(LookupError, match=r"punt_vox\.b"):
        _reach(sources, "punt_vox.a")


def test_the_tree_reads_a_namespace_directory_as_an_empty_package(
    tmp_path: Path,
) -> None:
    (tmp_path / NAMESPACE / "spaced").mkdir(parents=True)
    (tmp_path / NAMESPACE / "__init__.py").write_text("")
    (tmp_path / NAMESPACE / "spaced" / "mod.py").write_text("from . import other\n")
    (tmp_path / NAMESPACE / "spaced" / "other.py").write_text("")
    reach = ModuleReach.from_tree(tmp_path)
    assert reach.reach("punt_vox.spaced.mod") == {
        "punt_vox",
        "punt_vox.spaced",
        "punt_vox.spaced.mod",
        "punt_vox.spaced.other",
    }


def test_the_real_tree_follows_the_mcp_server_import_module(
    tree: ModuleReach,
) -> None:
    """``vox mcp`` reaches the server only through ``import_module``."""
    assert f"{NAMESPACE}.mcp.server" in tree.reach(f"{NAMESPACE}.mcp.lifecycle")


def test_a_reached_module_without_a_component_is_reported() -> None:
    """A module the grid does not place cannot pass as an allowed one."""
    sources = {
        "punt_vox": ("import punt_vox.stray\n", True),
        "punt_vox.stray": ("", False),
    }
    reach = ModuleReach(frozenset(sources), sources.__getitem__)
    assert reach.outside("punt_vox", frozenset({"core"}), {"punt_vox": "core"}) == [
        "punt_vox.stray"
    ]
