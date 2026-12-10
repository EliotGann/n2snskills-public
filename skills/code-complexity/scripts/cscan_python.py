"""Facts about one Python module that come from its syntax tree.

Nothing here imports or runs the code: the source is only parsed.
"""

from __future__ import annotations

import ast
from collections import defaultdict

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
INIT_LIKE = {"__init__", "__new__", "__post_init__"}
CONTROL = tuple(
    getattr(ast, name)
    for name in (
        "If",
        "For",
        "AsyncFor",
        "While",
        "Try",
        "TryStar",
        "With",
        "AsyncWith",
        "Match",
    )
    if hasattr(ast, name)
)


def dotted(node: ast.AST) -> str | None:
    """'a.b.c' for a Name/Attribute chain, else None. A subscript is looked through."""
    parts = []
    while isinstance(node, (ast.Attribute, ast.Subscript)):
        if isinstance(node, ast.Attribute):
            parts.append(node.attr)
        node = node.value  # Base[T] is Base
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def decorator_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    names = set()
    for dec in node.decorator_list:
        name = dotted(dec.func if isinstance(dec, ast.Call) else dec)
        if name:
            names.add(name.rsplit(".", 1)[-1])
    return names


class UnionFind:
    def __init__(self, items) -> None:
        self.parent = {item: item for item in items}

    def find(self, item: str) -> str:
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, a: str, b: str) -> None:
        self.parent[self.find(a)] = self.find(b)

    def groups(self) -> list[list[str]]:
        found: dict[str, list[str]] = defaultdict(list)
        for item in self.parent:
            found[self.find(item)].append(item)
        return sorted((sorted(g) for g in found.values()), key=lambda g: (-len(g), g))


def positional(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.arg]:
    """Positional parameters in order, including positional-only ones."""
    return [*fn.args.posonlyargs, *fn.args.args]


def instance_methods(cls: ast.ClassDef) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    """Methods that have an instance: not initialisers, static or class methods."""
    return [
        n
        for n in cls.body
        if isinstance(n, FUNCTIONS)
        and n.name not in INIT_LIKE
        and not ({"staticmethod", "classmethod"} & decorator_names(n))
        and positional(n)
    ]


def method_links(methods: list) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Per method: the self attributes it uses, and the methods it calls."""
    names = {m.name for m in methods}
    uses: dict[str, set[str]] = {m.name: set() for m in methods}
    calls: dict[str, set[str]] = {m.name: set() for m in methods}
    for m in methods:
        self_name = positional(m)[0].arg
        for sub in ast.walk(m):
            on_self = (
                isinstance(sub, ast.Attribute)
                and isinstance(sub.value, ast.Name)
                and sub.value.id == self_name
            )
            if on_self:
                (calls if sub.attr in names else uses)[m.name].add(sub.attr)
    return uses, calls


def stored_attributes(cls: ast.ClassDef) -> set[str]:
    """Names assigned as self.x or cls.x anywhere in the class."""
    found = set()
    for n in ast.walk(cls):
        stored = isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)
        if stored and isinstance(n.value, ast.Name) and n.value.id in {"self", "cls"}:
            found.add(n.attr)
    return found


def lcom4(cls: ast.ClassDef) -> tuple[int | None, list[list[str]], int]:
    """LCOM4 of a class, its components, and the number of instance attributes.

    Methods are nodes; two are linked if they use the same self attribute or one
    calls the other. Initialisers, static methods and class methods are left
    out: the first touch every field by design, the others have no instance.
    """
    attributes = len(stored_attributes(cls))
    methods = instance_methods(cls)
    if len(methods) < 2:
        return None, [], attributes
    uses, calls = method_links(methods)
    sets = UnionFind(uses)
    owner: dict[str, str] = {}
    for name in uses:
        for attr in uses[name]:
            sets.union(name, owner.setdefault(attr, name))
        for callee in calls[name]:
            sets.union(name, callee)
    components = sets.groups()
    return len(components), components, attributes


def max_nesting(statements: list[ast.stmt], depth: int = 0) -> int:
    """Deepest nesting of control structures below statements.

    An elif continues the if it belongs to, so it does not add a level, and
    nested functions and classes are measured on their own.
    """
    best = depth
    for stmt in statements:
        if not isinstance(stmt, CONTROL):
            continue
        inner = depth + 1
        orelse = getattr(stmt, "orelse", [])
        # `else:` holding one indented `if` has the same tree as `elif`; only
        # the column tells them apart.
        is_elif = (
            isinstance(stmt, ast.If)
            and len(orelse) == 1
            and isinstance(orelse[0], ast.If)
            and orelse[0].col_offset == stmt.col_offset
        )
        blocks = [(getattr(stmt, f, []), inner) for f in ("body", "finalbody")]
        blocks.append((orelse, depth if is_elif else inner))
        blocks += [(h.body, inner) for h in getattr(stmt, "handlers", [])]
        blocks += [(c.body, inner) for c in getattr(stmt, "cases", [])]
        best = max(best, inner, *(max_nesting(b, d) for b, d in blocks))
    return best


def scope_facts(nodes: list[ast.AST]) -> dict:
    """Names used, dotted attribute references and imports bound in one scope."""
    names: set[str] = set()
    refs: set[str] = set()
    imports: dict[str, tuple] = {}
    for root in nodes:
        for sub in ast.walk(root):
            if isinstance(sub, ast.Name):
                names.add(sub.id)
            elif isinstance(sub, ast.Attribute):
                refs.add(dotted(sub) or "")
            imports.update(import_facts(sub)[1])
    return {"names": sorted(names), "refs": sorted(refs - {""}), "imports": imports}


def class_scopes(node: ast.ClassDef) -> list[dict]:
    """The class body and each method as scopes, so an import local to one method
    binds names only there."""
    body = [n for n in node.body if not isinstance(n, FUNCTIONS)]
    header = [*node.bases, *(k.value for k in node.keywords), *node.decorator_list]
    scopes = [scope_facts([*body, *header])]
    scopes += [scope_facts([n]) for n in node.body if isinstance(n, FUNCTIONS)]
    return scopes


def class_row(node: ast.ClassDef, qualname: str) -> dict:
    value, components, attributes = lcom4(node)
    return {
        "name": qualname,
        "line": node.lineno,
        "end_line": node.end_lineno or node.lineno,
        "bases": [b for b in map(dotted, node.bases) if b],
        "method_lines": [n.lineno for n in node.body if isinstance(n, FUNCTIONS)],
        "lcom4": value,
        "components": components,
        "attributes": attributes,
        "scopes": class_scopes(node),
    }


def own_ranges(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[tuple[int, int]]:
    """Line ranges that run when the function is called.

    From the first body statement to the end, without the signature (its
    defaults run when the enclosing scope does) and without the bodies of nested
    functions (they run only when those are called). The nested def lines stay:
    the call executes them. A function written on one line has no range of its
    own, because its only line runs at definition.
    """
    first = fn.body[0].lineno
    if first == fn.lineno:
        return []
    holes = sorted(
        (n.body[0].lineno, n.end_lineno or n.body[0].lineno)
        for n in ast.walk(fn)
        if isinstance(n, FUNCTIONS) and n is not fn
    )
    ranges, start = [], first
    for hole_start, hole_end in holes:
        if hole_end < start:
            continue
        if hole_start > start:
            ranges.append((start, hole_start - 1))
        start = max(start, hole_end + 1)
    if start <= (fn.end_lineno or start):
        ranges.append((start, fn.end_lineno or start))
    return ranges


class Collector:
    """Qualified function names, nesting and classes of one module."""

    def __init__(self) -> None:
        self.functions: dict[int, str] = {}
        self.nesting: dict[int, int] = {}
        self.own: dict[int, list[tuple[int, int]]] = {}
        self.parameters: dict[int, dict[str, int]] = {}
        self.classes: list[dict] = []

    def visit(self, node: ast.AST, stack: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (*FUNCTIONS, ast.ClassDef)):
                inner = [*stack, child.name]
                if isinstance(child, ast.ClassDef):
                    self.classes.append(class_row(child, ".".join(inner)))
                else:
                    self.functions[child.lineno] = ".".join(inner)
                    self.nesting[child.lineno] = max_nesting(child.body)
                    self.own[child.lineno] = own_ranges(child)
                    self.parameters[child.lineno] = parameter_facts(child)
                self.visit(child, inner)
            else:
                self.visit(child, stack)


def parameter_facts(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, int]:
    """How many parameters have a default and how many are keyword-only.

    A caller usually passes few of the defaulted ones, so a long parameter list
    of defaults is a lighter burden than the same number of required ones.
    """
    args = fn.args
    defaulted = len(args.defaults) + sum(1 for d in args.kw_defaults if d is not None)
    return {"defaulted": defaulted, "keyword_only": len(args.kwonlyargs)}


def import_facts(node: ast.AST) -> tuple[list[dict], dict[str, tuple]]:
    """The rows an import statement adds, and the local names it binds.

    A bound name maps to (module, symbol, level): symbol is None for
    `import a.b`, and the imported name for `from m import name`.
    """
    if isinstance(node, ast.Import):
        rows = [{"module": a.name, "level": 0, "names": []} for a in node.names]
        bound = {
            (a.asname or a.name.split(".")[0]): (
                a.name if a.asname else a.name.split(".")[0],
                None,
                0,
            )
            for a in node.names
        }
        return rows, bound
    if isinstance(node, ast.ImportFrom):
        module = node.module or ""
        names = [a.name for a in node.names if a.name != "*"]
        bound = {
            a.asname or a.name: (module, a.name, node.level)
            for a in node.names
            if a.name != "*"
        }
        return [{"module": module, "level": node.level, "names": names}], bound
    return [], {}


def module_level(statements: list[ast.stmt]):
    """Statements that run at module level: not inside a def or a class.

    Names bound there are what a class's bases and the module's own code see; an
    import inside a function must not replace them.
    """
    for stmt in statements:
        yield stmt
        if isinstance(stmt, (*FUNCTIONS, ast.ClassDef)):
            continue
        for field in ("body", "orelse", "finalbody"):
            yield from module_level(getattr(stmt, field, []))
        for handler in getattr(stmt, "handlers", []):
            yield from module_level(handler.body)


def parse_python(source: str, filename: str = "<source>") -> dict:
    """Classes, imports and function names of one Python module (syntax only)."""
    tree = ast.parse(source, filename)
    collector = Collector()
    collector.visit(tree, [])
    imports: list[dict] = []
    for node in ast.walk(tree):
        imports += import_facts(node)[0]
    import_map: dict[str, tuple] = {}
    for node in module_level(tree.body):
        import_map.update(import_facts(node)[1])
    return {
        "functions": collector.functions,
        "nesting": collector.nesting,
        "own_ranges": collector.own,
        "parameters": collector.parameters,
        "classes": collector.classes,
        "imports": imports,
        "import_map": import_map,
    }
