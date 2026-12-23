"""Compute which ``punt_vox`` modules a program can load by import.

A program starts at one module.  :class:`ModuleReach` follows every ``import``
and ``from ... import`` statement from there: top-level and function-level,
inside ``TYPE_CHECKING`` blocks, and relative; and the packages above each
loaded module (loading ``a.b.c`` runs ``a`` and ``a.b``).

It also follows a call to a loader.  A loader is one of these callees:

- the bare name ``import_module`` or ``__import__``;
- a name bound by ``from importlib import import_module [as x]``,
  ``from importlib import __import__ [as x]`` or
  ``from builtins import __import__ [as x]``;
- any attribute named ``import_module`` or ``__import__``, whatever it is
  read from (``importlib.import_module``, ``il.import_module``,
  ``builtins.__import__``).

A call is followed when its module name is a string literal, or, for
``import_module``, a relative name anchored by a literal, ``__package__`` or
``__name__``.  An ``__import__`` call is followed when its level is absent or
the literal ``0``; a fromlist of string literals loads its members as
``from name import member`` does.

These raise :class:`LookupError` rather than leaving the walk:

- a loader call with a computed module name or fromlist, a computed package
  for a relative ``import_module`` name, or a level that is not the literal
  ``0``;
- a relative import that climbs above the top package;
- an import of a ``punt_vox`` name with no module or package behind it;
- a loader used as a value (assigned, put in a container, passed as an
  argument), since it loads whatever it is later called with;
- ``getattr(x, "import_module")`` or ``getattr(x, "__import__")`` on any
  ``x``;
- ``getattr(m, <not a constant>)`` where ``m`` is a name bound by
  ``import importlib``, ``import importlib as m``, ``import builtins`` or
  ``import builtins as m``.

A load written to evade the scan is not followed: a fromlist or level spread
into ``__import__`` with ``*args`` or ``**kwargs`` after a literal name (only
the arguments the call spells out are read), a loader fetched by subscripting
``__dict__``, ``vars()`` or ``globals()``, a module rebound by assignment and
then passed to ``getattr``, ``runpy``, ``importlib.util``, ``exec`` and
``eval``.  This is a check of honest code, not a sandbox; ``make check-layers``
and review remain the gate against a disguised load.

Which programs exist and which components each may load is policy, stated in
``tools/layer_policy.py``; ``tests/test_entry_reach.py`` joins the two.

The module imports nothing from its siblings, so ``mypy tools/`` and the tests
(which import it as ``tools.entry_reach``) see it under one name.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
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

    def imports(self, source: str, module: str, *, is_package: bool) -> set[ImportPair]:
        """Return every ``punt_vox`` import in ``source``, relative ones resolved.

        ``module`` is the importing module's dotted name; a package's own
        ``__init__`` resolves relative imports against itself.  A dynamic import
        whose module the source does not spell out raises :class:`LookupError`,
        since it could load any module at all.
        """
        tree = ast.parse(source)
        scan = _ModuleScan(module, is_package=is_package, names=_Bindings.of(tree))
        found = {pair for node in ast.walk(tree) for pair in scan.pairs(node)}
        return {pair for pair in found if pair[0].split(".")[0] == NAMESPACE}


@final
@dataclass(frozen=True, slots=True)
class _Bindings:
    """The local names a module binds to the loaders, and the expressions it calls.

    ``importers`` name ``import_module``, ``dunders`` name ``__import__``, and
    ``modules`` name the ``importlib`` and ``builtins`` modules themselves.  A
    loader name that is not the callee of a call is a loader passed around as a
    value; ``callees`` is what tells the two apart.
    """

    importers: frozenset[str]
    dunders: frozenset[str]
    modules: frozenset[str]
    callees: frozenset[ast.expr]

    @classmethod
    def of(cls, tree: ast.Module) -> Self:
        """Collect the bindings from every import in ``tree``, wherever it sits."""
        nodes = tuple(ast.walk(tree))
        froms = tuple(
            (node.module, alias)
            for node in nodes
            if isinstance(node, ast.ImportFrom) and node.level == 0
            for alias in node.names
        )
        return cls(
            cls._bound(froms, "import_module", {"importlib"}),
            cls._bound(froms, "__import__", {"importlib", "builtins"}),
            cls._module_names(nodes),
            frozenset(node.func for node in nodes if isinstance(node, ast.Call)),
        )

    @staticmethod
    def _bound(
        froms: tuple[tuple[str | None, ast.alias], ...], name: str, homes: set[str]
    ) -> frozenset[str]:
        """Return ``name`` and each local name ``from <home> import name`` binds.

        The bare name always counts: ``__import__`` is a builtin, and a bare
        ``import_module`` that nothing visible binds fails closed.
        """
        return frozenset(
            {
                name,
                *(
                    alias.asname or name
                    for module, alias in froms
                    if module in homes and alias.name == name
                ),
            }
        )

    @staticmethod
    def _module_names(nodes: tuple[ast.AST, ...]) -> frozenset[str]:
        """Return the names an ``import`` binds to ``importlib`` or ``builtins``."""
        names: set[str] = set()
        for node in nodes:
            if not isinstance(node, ast.Import):
                continue
            for alias in node.names:
                # ``import importlib.util`` binds ``importlib``; with ``as`` it
                # binds the submodule, which is not a loader's home.
                target = alias.name if alias.asname else alias.name.partition(".")[0]
                if target in {"importlib", "builtins"}:
                    names.add(alias.asname or target)
        return frozenset(names)


@final
class _ModuleScan:
    """The imports of one module, read node by node."""

    __slots__ = ("__module", "__names", "__package")

    __module: str
    __names: _Bindings
    __package: str

    def __new__(cls, module: str, *, is_package: bool, names: _Bindings) -> Self:
        """Scan ``module``, whose own ``__package__`` follows from ``is_package``."""
        self = super().__new__(cls)
        self.__module = module
        self.__names = names
        self.__package = module if is_package else module.rpartition(".")[0]
        return self

    def pairs(self, node: ast.AST) -> Iterator[ImportPair]:
        """Yield the imports ``node`` makes, or raise if one cannot be read."""
        match node:
            case ast.ImportFrom(module=base, names=names, level=level):
                anchor = self._anchor(self.__package, level, base or "")
                yield from ((anchor, alias.name) for alias in names)
            case ast.Import(names=names):
                yield from ((alias.name, "") for alias in names)
            case ast.Call(func=func) if self._is_loader(func):
                yield from self._loaded(node)
            case ast.Call(
                func=ast.Name(id="getattr"),
                args=[_, ast.Constant(value="import_module" | "__import__"), *_],
            ):
                raise self._unresolved(node)
            case ast.Call(
                func=ast.Name(id="getattr"), args=[ast.Name(id=owner), name, *_]
            ) if owner in self.__names.modules and not isinstance(name, ast.Constant):
                raise self._unresolved(node)
            case ast.Name(ctx=ast.Load()) | ast.Attribute(ctx=ast.Load()) if (
                self._is_loader(node) and node not in self.__names.callees
            ):
                raise self._unresolved(node)
            case _:
                return

    def _is_loader(self, func: ast.expr) -> bool:
        """Any ``.import_module`` attribute counts: an unseen alias fails closed."""
        match func:
            case ast.Name(id=name):
                return name in self.__names.importers or name in self.__names.dunders
            case ast.Attribute(attr="import_module" | "__import__"):
                return True
            case _:
                return False

    def _loaded(self, call: ast.Call) -> Iterator[ImportPair]:
        """Yield what an ``import_module`` or ``__import__`` call loads."""
        name = self._literal(call, self._argument(call, 0, "name"))
        if self._is_dunder_import(call.func):
            depth = self._argument(call, 4, "level")
            if not (depth is None or self._is_constant(depth, 0)):
                raise self._unresolved(call)
            members = self._fromlist(call)
            yield from ((name, member) for member in members or ("",))
        elif not name.startswith("."):
            yield (name, "")
        else:
            relative = name.lstrip(".")
            dots = len(name) - len(relative)
            yield (self._anchor(self._package_of(call), dots, relative), "")

    def _fromlist(self, call: ast.Call) -> tuple[str, ...]:
        """Return the members an ``__import__`` fromlist names; empty when none."""
        match self._argument(call, 3, "fromlist"):
            case None | ast.Constant(value=None):
                return ()
            case ast.List(elts=elts) | ast.Tuple(elts=elts):
                return tuple(self._literal(call, elt) for elt in elts)
            case _:
                raise self._unresolved(call)

    def _package_of(self, call: ast.Call) -> str:
        """Return the package a relative ``import_module`` name resolves against."""
        match self._argument(call, 1, "package"):
            case ast.Constant(value=str(package)):
                return package
            case ast.Name(id="__package__"):
                return self.__package
            case ast.Name(id="__name__"):
                return self.__module
            case _:
                raise self._unresolved(call)

    def _literal(self, call: ast.Call, node: ast.expr | None) -> str:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        raise self._unresolved(call)

    def _anchor(self, package: str, level: int, base: str) -> str:
        """Return the absolute module ``base`` names at ``level`` dots up."""
        if not level:
            return base
        parts = package.split(".") if package else []
        if level > len(parts):
            msg = f"{self.__module}: a relative import climbs beyond the top package"
            raise LookupError(msg)
        anchor = ".".join(parts[: len(parts) - level + 1])
        return f"{anchor}.{base}" if base else anchor

    def _unresolved(self, node: ast.expr) -> LookupError:
        return LookupError(
            f"{self.__module}:{node.lineno}: cannot tell which module "
            f"{ast.unparse(node)} loads"
        )

    @staticmethod
    def _argument(call: ast.Call, index: int, keyword: str) -> ast.expr | None:
        """Return the argument at ``index`` or named ``keyword``; ``None`` if absent."""
        if len(call.args) > index:
            return call.args[index]
        return next((k.value for k in call.keywords if k.arg == keyword), None)

    def _is_dunder_import(self, func: ast.expr) -> bool:
        match func:
            case ast.Name(id=name):
                return name in self.__names.dunders
            case ast.Attribute(attr="__import__"):
                return True
            case _:
                return False

    @staticmethod
    def _is_constant(node: ast.expr, value: int) -> bool:
        return isinstance(node, ast.Constant) and node.value == value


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
        no code when imported.  A name with no file and no directory raises
        :class:`LookupError`: reading it as empty would end the walk unseen.
        """
        path = src.joinpath(*module.split("."))
        if (file := path.with_suffix(".py")).is_file():
            return file.read_text(), False
        if (init := path / "__init__.py").is_file():
            return init.read_text(), True
        if path.is_dir():
            return "", True
        msg = f"{module} is not a module or package under {src}"
        raise LookupError(msg)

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
