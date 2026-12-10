"""Class and module metrics across a Python project: inheritance, coupling, cycles.

Names are resolved from the import statements, not by running anything, so the
results are approximate where code imports dynamically.
"""

from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path

NEUTRAL_BASES = frozenset(
    {
        "object",
        "ABC",
        "abc.ABC",
        "Protocol",
        "typing.Protocol",
        "Generic",
        "typing.Generic",
    }
)


def module_name(rel: Path) -> str:
    parts = list(rel.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def package_names(root: Path, paths: list[str]) -> dict[str, str]:
    """Dotted module name of each file.

    A file in a regular package (its directory has an __init__.py) is named from
    the highest package directory above it, so scanning repo/pkg still names
    pkg/base.py as pkg.base, which is what other modules import. Any other file
    keeps its path from the scan root (namespace packages and scripts), and an
    import that names only the end of that path still finds it.
    """
    names = {}
    for rel in paths:
        path = root / rel
        if not (path.parent / "__init__.py").is_file():
            names[rel] = module_name(Path(rel))
            continue
        parts = [] if path.stem == "__init__" else [path.stem]
        folder = path.parent
        while (folder / "__init__.py").is_file() and folder != folder.parent:
            parts.insert(0, folder.name)
            folder = folder.parent
        names[rel] = ".".join(parts)
    return names


def top_level(name: str) -> str:
    return name.split(".")[0]


class ProjectIndex:
    """Maps import names to the project's own Python modules."""

    def __init__(self, paths: list[str], names: dict[str, str] | None = None) -> None:
        """names maps each path to its dotted name; by default from the path."""
        self.names = names or {path: module_name(Path(path)) for path in paths}
        self.suffixes: dict[str, set[str]] = defaultdict(set)
        for path, name in self.names.items():
            parts = name.split(".")
            for i in range(len(parts)):
                self.suffixes[".".join(parts[i:])].add(path)
        self.stdlib = set(getattr(sys, "stdlib_module_names", ()))

    def resolve(self, name: str) -> str | None:
        """Relative path of the project module named name, or None.

        A module with exactly that name wins. Otherwise a name that ends one
        module's dotted name and no other's is taken, unless it starts with a
        standard-library name.
        """
        found = self.suffixes.get(name, set()) if name else set()
        exact = [p for p in found if self.names[p] == name]
        if len(exact) == 1:
            return exact[0]
        if len(found) == 1 and top_level(name) not in self.stdlib:
            return next(iter(found))
        return None

    def absolute(self, path: str, module: str, level: int) -> str:
        """The dotted name an import in path refers to, relative imports resolved."""
        if not level:
            return module
        base = self.names[path].split(".") if self.names[path] else []
        if Path(path).name != "__init__.py":
            base = base[:-1]
        base = base[: max(0, len(base) - (level - 1))]
        return ".".join([*base, *([module] if module else [])])

    def targets(self, path: str, entry: dict) -> set[str]:
        """Project modules one import statement refers to.

        `from pkg import sub` depends on the submodule, not on pkg/__init__.py;
        the package itself counts only when a name is not a submodule.
        """
        base = self.absolute(path, entry["module"], entry["level"])
        found = {self.resolve(base)} if not entry["names"] else set()
        for name in entry["names"]:
            sub = self.resolve(f"{base}.{name}" if base else name)
            found.add(sub or self.resolve(base))
        return {t for t in found if t}

    def classify(self, path: str, used: str, entry: tuple) -> tuple[str, str] | None:
        """('project', 'module:symbol'), ('external', package) or None for a name."""
        module, symbol, level = entry
        base = self.absolute(path, module, level)
        # An imported submodule comes first, as in targets(): `from . import
        # worker` is a dependency on pkg/worker.py, not on pkg/__init__.py.
        target = (self.resolve(f"{base}.{symbol}") if symbol else None) or self.resolve(
            base
        )
        if target:
            return None if target == path else ("project", f"{target}:{symbol or used}")
        top = top_level(base)
        if level or not top or top in self.stdlib:
            return None
        return "external", top

    def symbol_through(self, module: str, attrs: list[str]) -> tuple[str, str]:
        """(module path, symbol) for module.attrs[0].attrs[1]...

        Attributes that are themselves project modules are walked through, so
        `pkg.sub.Thing` is Thing in pkg/sub.py.
        """
        base = module
        for attr in attrs:
            nxt = self.resolve(f"{base}.{attr}")
            if nxt is None:
                return self.resolve(base) or "", attr
            base = f"{base}.{attr}"
        return self.resolve(base) or "", base.rsplit(".", 1)[-1]

    def referenced(
        self, path: str, used: str, entry: tuple, refs: list[str]
    ) -> list[tuple[str, str]]:
        """What a name imported into path stands for: (kind, key) pairs.

        A name bound to a project module stands for each distinct symbol the
        code reaches through it (c.Part00 and c.Part01 are two), as many as
        `from components import Part00, Part01` would give.
        """
        module, symbol, level = entry
        base = self.absolute(path, module, level)
        bound = base if symbol is None else f"{base}.{symbol}" if base else symbol
        prefix = used + "."
        chains = [
            r[len(prefix) :].split(".") for r in sorted(refs) if r.startswith(prefix)
        ]
        is_module = self.resolve(bound) is not None
        chains = [c for c in chains if is_module or self.resolve(f"{bound}.{c[0]}")]
        # pkg.one and pkg.one.X are one reference: keep the longest chain
        chains = [
            c for c in chains if not any(o != c and o[: len(c)] == c for o in chains)
        ]
        if is_module or chains:
            found = {self.symbol_through(bound, chain) for chain in chains}
            found = found or {(self.resolve(bound) or "", used)}
            return [("project", f"{t}:{s}") for t, s in sorted(found) if t != path]
        kind = self.classify(path, used, entry)
        return [kind] if kind else []


def strongly_connected(graph: dict[str, set[str]]) -> list[list[str]]:
    """Strongly connected components with more than one node (Tarjan).

    Iterative, so a long import chain cannot exhaust the recursion limit.
    """
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    result: list[list[str]] = []

    def enter(node: str) -> tuple[str, object]:
        index[node] = low[node] = len(index)
        stack.append(node)
        return node, iter(sorted(graph.get(node, ())))

    def leave(node: str) -> None:
        if low[node] != index[node]:
            return
        group = stack[stack.index(node) :]
        del stack[stack.index(node) :]
        if len(group) > 1:
            result.append(sorted(group))

    for start in graph:
        if start in index:
            continue
        work = [enter(start)]
        while work:
            node, children = work[-1]
            for child in children:
                if child not in graph:
                    continue
                if child not in index:
                    work.append(enter(child))
                    break
                if child in stack:
                    low[node] = min(low[node], index[child])
            else:
                work.pop()
                leave(node)
                if work:
                    parent = work[-1][0]
                    low[parent] = min(low[parent], low[node])
    return sorted(result, key=lambda g: (-len(g), g))


def import_graph(
    parsed: dict[str, dict], index: ProjectIndex
) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Project modules and third-party packages each module imports."""
    graph: dict[str, set[str]] = {path: set() for path in parsed}
    external: dict[str, set[str]] = {path: set() for path in parsed}
    for path, info in parsed.items():
        for entry in info["imports"]:
            found = index.targets(path, entry)
            graph[path] |= found - {path}
            top = top_level(entry["module"])
            if not found and not entry["level"] and top not in index.stdlib:
                external[path].add(top)
    return graph, external


def module_rows(parsed: dict, index: ProjectIndex, graph: dict, external: dict) -> dict:
    afferent: Counter[str] = Counter()
    for targets in graph.values():
        afferent.update(targets)
    rows = {}
    for path in parsed:
        ce = len(graph[path]) + len(external[path])
        ca = afferent[path]
        rows[path] = {
            "path": path,
            "module": index.names[path],
            "ce_project": len(graph[path]),
            "ce_external": len(external[path]),
            "ce": ce,
            "ca": ca,
            "instability": round(ce / (ce + ca), 2) if ce + ca else None,
            "imports_project": sorted(graph[path]),
        }
    return rows


class ClassResolver:
    """Finds a base class in the project and measures inheritance depth."""

    def __init__(self, parsed: dict[str, dict], index: ProjectIndex) -> None:
        self.parsed, self.index = parsed, index
        self.registry = {
            (path, c["name"]): c
            for path, info in parsed.items()
            for c in info["classes"]
        }
        self.memo: dict[tuple[str, str], tuple[int, list[str]]] = {}

    def qualify(self, path: str, expr: str) -> str | None:
        """Dotted name of expr through the module's imports, or None."""
        head, _, tail = expr.partition(".")
        entry = self.parsed[path]["import_map"].get(head)
        if entry is None:
            return None
        module, symbol, level = entry
        base = self.index.absolute(path, module, level)
        return ".".join(part for part in (base, symbol, tail) if part)

    def find(self, path: str, expr: str, seen: frozenset = frozenset()):
        """(module path, class name) of the class expr refers to, or None.

        A name a module only re-exports (`from .base import Mid` in
        pkg/__init__.py) is followed to the module that defines it.
        """
        if (path, expr) in self.registry:
            return path, expr
        if (path, expr) in seen:
            return None
        full = self.qualify(path, expr)
        parts = full.split(".") if full else []
        for i in range(len(parts) - 1, 0, -1):
            target = self.index.resolve(".".join(parts[:i]))
            name = ".".join(parts[i:])
            if not target:
                continue
            if (target, name) in self.registry:
                return target, name
            if target != path:
                found = self.find(target, name, seen | {(path, expr)})
                if found:
                    return found
        return None

    def lexical(self, key: tuple[str, str], base: str) -> tuple[str, str] | None:
        """A base named in the body of an enclosing class or function.

        For Outer.Leaf(Mid), Python looks Mid up in Outer's body first, so the
        class is Outer.Mid, not a module-level Mid.
        """
        parts = key[1].split(".")
        for i in range(len(parts) - 1, 0, -1):
            candidate = (key[0], ".".join([*parts[:i], base]))
            if candidate in self.registry:
                return candidate
        return None

    def depth(self, key: tuple[str, str], seen: frozenset = frozenset()):
        """(inheritance depth, external base names) of a class."""
        if key in self.memo:
            return self.memo[key]
        bases = [b for b in self.registry[key]["bases"] if b not in NEUTRAL_BASES]
        best, external = 0, []
        for base in bases:
            found = self.lexical(key, base) or self.find(key[0], base)
            if found is None:
                external.append(base)
            elif found != key and found not in seen:
                found_depth, found_external = self.depth(found, seen | {key})
                best = max(best, found_depth)
                external += found_external
        self.memo[key] = (best + 1 if bases else 0, sorted(set(external)))
        return self.memo[key]


def class_coupling(index: ProjectIndex, info: dict, path: str, cls: dict) -> tuple:
    """(project names, third-party packages) a class refers to.

    Each scope (the class body, each method) is resolved against the module's
    imports plus its own, then the results are combined, so an alias reused in
    two methods counts for both.
    """
    own = cls["name"].split(".")[-1]
    siblings = {c["name"].split(".")[-1] for c in info["classes"]} - {own}
    project: set[str] = set()
    third_party: set[str] = set()
    for scope in cls["scopes"]:
        table = {**info["import_map"], **scope["imports"]}
        for used in scope["names"]:
            if used not in table:
                if used in siblings:
                    project.add(f"{path}:{used}")
                continue
            for kind, key in index.referenced(path, used, table[used], scope["refs"]):
                (project if kind == "project" else third_party).add(key)
    return project, third_party


def class_rows(parsed: dict, index: ProjectIndex) -> list[dict]:
    resolver = ClassResolver(parsed, index)
    rows = []
    for (path, name), cls in resolver.registry.items():
        dit, external_bases = resolver.depth((path, name))
        project, third_party = class_coupling(index, parsed[path], path, cls)
        rows.append(
            {
                "path": path,
                "name": name,
                "line": cls["line"],
                "end_line": cls["end_line"],
                "lines": cls["end_line"] - cls["line"] + 1,
                "bases": cls["bases"],
                "dit": dit,
                "external_bases": external_bases,
                "lcom4": cls["lcom4"],
                "components": cls["components"],
                "attributes": cls["attributes"],
                "methods": len(cls["method_lines"]),
                "method_lines": cls["method_lines"],
                "cbo_project": len(project),
                "cbo_external": len(third_party),
                "cbo": len(project) + len(third_party),
            }
        )
    return rows


def analyse_python_project(
    parsed: dict[str, dict], names: dict[str, str] | None = None
) -> dict:
    """Class and module metrics for every parsed module (relative path -> parse).

    names gives each module's dotted name (see package_names); by default it
    comes from the relative path.
    """
    index = ProjectIndex(list(parsed), names)
    graph, external = import_graph(parsed, index)
    cycles = strongly_connected(graph)
    return {
        "classes": class_rows(parsed, index),
        "modules": module_rows(parsed, index, graph, external),
        "cycles": cycles,
    }
