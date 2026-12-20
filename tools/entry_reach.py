"""Compute which ``punt_vox`` modules a program can load by import.

A program starts at one module.  :class:`ModuleReach` follows every import from
there: top-level and function-level imports, ``TYPE_CHECKING`` blocks, literal
``importlib.import_module`` and ``__import__`` calls, relative imports, and the
packages above each loaded module (loading ``a.b.c`` runs ``a`` and ``a.b``).
Which programs exist and which components each may load is policy, stated in
``tools/layer_policy.py``; ``tests/test_entry_reach.py`` joins the two.

The module imports nothing from its siblings, so ``mypy tools/`` and the tests
(which import it as ``tools.entry_reach``) see it under one name.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

__all__ = ["NAMESPACE", "SRC", "ImportScanner", "ModuleReach"]

SRC = Path(__file__).resolve().parents[1] / "src"
NAMESPACE = "punt_vox"

# What ``read`` returns for a module: its source, and whether it is a package.
type SourceReader = Callable[[str], tuple[str, bool]]
# One import: ``from P import n`` is ``(P, n)``; ``import P`` is ``(P, "")``.
type ImportPair = tuple[str, str]


@final
class ImportScanner:
    """Read the ``punt_vox`` imports out of one module's source."""

    DYNAMIC = frozenset({"import_module", "__import__"})

    def imports(self, source: str, module: str, *, is_package: bool) -> set[ImportPair]:
        """Return every ``punt_vox`` import in ``source``, relative ones resolved.

        ``module`` is the importing module's dotted name; a package's own
        ``__init__`` resolves relative imports against itself.
        """
        package = module if is_package else module.rpartition(".")[0]
        found: set[ImportPair] = set()
        for node in ast.walk(ast.parse(source)):
            found.update(self._pairs(node, package))
        return {pair for pair in found if pair[0].split(".")[0] == NAMESPACE}

    def _pairs(self, node: ast.AST, package: str) -> Iterator[ImportPair]:
        match node:
            case ast.ImportFrom(module=base, names=names, level=level):
                anchor = self._anchor(package, level, base or "")
                yield from ((anchor, alias.name) for alias in names)
            case ast.Import(names=names):
                yield from ((alias.name, "") for alias in names)
            case ast.Call(func=func, args=[ast.Constant(value=str(name)), *_]) if (
                self._is_dynamic(func)
            ):
                yield (name, "")
            case _:
                return

    @staticmethod
    def _anchor(package: str, level: int, base: str) -> str:
        """Return the absolute module a ``from`` import at ``level`` names."""
        if not level:
            return base
        anchor = package.rsplit(".", level - 1)[0]
        return f"{anchor}.{base}" if base else anchor

    def _is_dynamic(self, func: ast.expr) -> bool:
        match func:
            case ast.Attribute(attr=name) | ast.Name(id=name):
                return name in self.DYNAMIC
            case _:
                return False


@final
class ModuleReach:
    """The module graph of a source tree, walked from one start module."""

    __slots__ = ("__modules", "__read", "__scanner")

    __modules: frozenset[str]
    __read: SourceReader
    __scanner: ImportScanner

    def __new__(cls, modules: frozenset[str], read: SourceReader) -> Self:
        """Walk ``modules``, every importable name, reading each with ``read``."""
        self = super().__new__(cls)
        self.__modules = modules
        self.__read = read
        self.__scanner = ImportScanner()
        return self

    @classmethod
    def from_tree(cls, src: Path = SRC) -> Self:
        """Read the modules and packages under ``src/punt_vox`` from disk."""
        return cls(
            frozenset(cls._tree_modules(src)), lambda name: cls._source(src, name)
        )

    @staticmethod
    def _tree_modules(src: Path) -> Iterator[str]:
        """Yield every module and every directory that holds one, as dotted names."""
        for path in (src / NAMESPACE).rglob("*.py"):
            parts = path.relative_to(src).with_suffix("").parts
            if parts[-1] == "__init__":
                parts = parts[:-1]
            yield ".".join(parts)
            yield from (".".join(parts[:i]) for i in range(1, len(parts)))

    @staticmethod
    def _source(src: Path, module: str) -> tuple[str, bool]:
        """Return a module's source and whether it is a package.

        A directory without ``__init__.py`` is a namespace package, which runs
        no code when imported.
        """
        path = src.joinpath(*module.split("."))
        if (file := path.with_suffix(".py")).is_file():
            return file.read_text(), False
        if (init := path / "__init__.py").is_file():
            return init.read_text(), True
        return "", True

    def reach(self, entry: str) -> frozenset[str]:
        """Return every module ``entry`` can load, ``entry`` and its parents included.

        ``from P import n`` reaches ``P.n`` when that is a module and ``P``
        otherwise.  An import of a ``punt_vox`` name that does not exist raises
        :class:`LookupError` rather than counting as its parent package, so a
        misspelled ``import_module`` string cannot record the wrong module.
        """
        seen: set[str] = set()
        todo = [entry]
        while todo:
            if (module := todo.pop()) in seen:
                continue
            seen.add(module)
            parts = module.split(".")
            todo.extend(".".join(parts[:i]) for i in range(1, len(parts)))
            todo.extend(self.imported(module))
        return frozenset(seen)

    def imported(self, module: str) -> frozenset[str]:
        """Return the modules ``module``'s own source imports, one step deep."""
        source, is_package = self.__read(module)
        pairs = self.__scanner.imports(source, module, is_package=is_package)
        return frozenset(self._target(module, pair) for pair in pairs)

    def _target(self, importer: str, pair: ImportPair) -> str:
        """Return the module one import loads, or raise if it names none."""
        base, member = pair
        if base not in self.__modules:
            msg = f"{importer} imports {base}, which is not a {NAMESPACE} module"
            raise LookupError(msg)
        return (
            submodule if (submodule := f"{base}.{member}") in self.__modules else base
        )

    def outside(
        self, entry: str, allowed: frozenset[str], components: Mapping[str, str]
    ) -> list[str]:
        """Return the sorted modules ``entry`` reaches outside ``allowed``.

        ``components`` maps each module to its component; a reached module it
        does not list is reported under the component ``"?"`` so it cannot
        pass unseen.
        """
        return sorted(
            module
            for module in self.reach(entry)
            if components.get(module, "?") not in allowed
        )
