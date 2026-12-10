# Refactorings for complexity findings

Each finding from `scripts/complexity_scan.py` carries `hints`: the keys of the
sections below. Pick the section, read the flagged code, and adapt the example
to it. The examples are Python; the moves apply to any language, and the notes
say where one does not.

## Contents

- [Rules for every change](#rules-for-every-change)
- [Which section for which metric](#which-section-for-which-metric)
- [guard-clauses](#guard-clauses-return-early-instead-of-nesting)
- [flatten-nesting](#flatten-nesting-lift-loop-bodies-out)
- [decompose-conditional](#decompose-conditional-name-the-conditions)
- [dispatch-table](#dispatch-table-replace-a-chain-of-branches-with-data)
- [extract-function](#extract-function-name-a-step)
- [split-long-function](#split-long-function-separate-the-phases)
- [parameter-object](#parameter-object-group-arguments-that-travel-together)
- [simplify-expressions](#simplify-expressions-name-values-and-cut-repetition)
- [test-first](#test-first-lower-crap-by-covering-the-code)
- [split-class](#split-class-one-class-per-group-of-methods)
- [composition-over-inheritance](#composition-over-inheritance-hold-instead-of-extend)
- [reduce-coupling](#reduce-coupling-depend-on-less)
- [split-module](#split-module-one-responsibility-per-file)
- [break-import-cycle](#break-import-cycle-make-dependencies-point-one-way)

## Rules for every change

- **Cover it before changing it.** A refactoring keeps behaviour. If the code
  has no tests, write characterisation tests that pin down what it does now
  (`test-first`), or say that the change is unprotected.
- **One move at a time**, running the tests between moves, so a failure points
  at one change.
- **Do not change what the user did not ask for.** Report and sketch; edit only
  when asked, and keep the edit to the findings the user chose.
- **Check whether the high number is real.** A flat dispatch, a generated
  table or a parser can score high and read well. Say "leave as is" when that
  is the honest answer, and why.
- **Prefer the cheapest move that moves the metric.** Guard clauses and
  extracted functions are cheap. Splitting classes and modules touches callers.
- **Re-run the scan** on the touched files afterwards and report before and
  after, so the user sees the change helped.

## Which section for which metric

| Finding | Start with | Then |
| --- | --- | --- |
| `cog` high, `nest` high | `guard-clauses` | `flatten-nesting`, `extract-function` |
| `cc` high, many `elif` or `case` | `dispatch-table` | `decompose-conditional` |
| `cc` high, long boolean conditions | `decompose-conditional` | `extract-function` |
| `params` high | `parameter-object` | |
| `nloc_fn` or `mi_fn` bad | `split-long-function` | `extract-function` |
| `halstead_volume` high | `simplify-expressions` | `extract-function` |
| `crap` high | `test-first` | `extract-function` |
| `lcom4` or `wmc` high | `split-class` | |
| `dit` high | `composition-over-inheritance` | |
| `cbo` or `module_ce` high | `reduce-coupling` | `split-module` |
| `nloc_file` or `mi_file` bad | `split-module` | |
| import cycle | `break-import-cycle` | |

## guard-clauses: Return early instead of nesting

*For `cog`, `nest`.* Handle the error and edge cases first and leave, so the
main path is not indented under each check.

```python
# before: the real work is three levels deep
def send(msg, user):
    if user is not None:
        if user.active:
            if msg:
                return deliver(msg, user)
            else:
                return None
        else:
            return None
    else:
        return None


# after
def send(msg, user):
    if user is None or not user.active:
        return None
    if not msg:
        return None
    return deliver(msg, user)
```

Care: if the early exits did different things (raised, logged, returned
different values), keep one clause per outcome. In languages with required
cleanup (C `goto cleanup`, no destructors) keep the single exit and flatten
with a cleanup label instead.

## flatten-nesting: Lift loop bodies out

*For `nest`, `cog`.* Use `continue` for the skip cases, turn the loop body into
a function, or replace a loop and condition with a comprehension or generator.

```python
# before
for item in items:
    if item.ready:
        if item.size < limit:
            process(item)

# after
for item in items:
    if not item.ready or item.size >= limit:
        continue
    process(item)

# or, when the body is an expression
ready = (i for i in items if i.ready and i.size < limit)
for item in ready:
    process(item)
```

Care: `continue` in a `try` with `finally` still runs the `finally`. A generator
is lazy; do not use it where the loop must see a snapshot.

## decompose-conditional: Name the conditions

*For `cc`, `cog`.* A long `and`/`or` expression adds complexity and hides
intent. Give the parts names, as variables or small predicate functions, and
simplify with De Morgan where it helps.

```python
# before
if (
    (u.role == "admin" or u.role == "owner")
    and not u.suspended
    and (req.method in ("POST", "PUT", "DELETE") or req.path.startswith("/api/v2"))
):
    ...


# after
def can_modify(u):
    return u.role in {"admin", "owner"} and not u.suspended


def is_write_request(req):
    return req.method in {"POST", "PUT", "DELETE"} or req.path.startswith("/api/v2")


if can_modify(u) and is_write_request(req):
    ...
```

The tool counts each `and`/`or` in `cc`, so extracting predicates moves the
count into functions that can be tested alone; it does not make it vanish.
Cognitive complexity usually drops more than cyclomatic.

## dispatch-table: Replace a chain of branches with data

*For `cc` from `if`/`elif` chains or `match` over one value.* Map each case to a
function or value.

```python
# before
def handle(cmd, args):
    if cmd == "start":
        return start(args)
    elif cmd == "stop":
        return stop(args)
    elif cmd == "status":
        return status(args)
    elif cmd == "restart":
        stop(args)
        return start(args)
    else:
        raise ValueError(cmd)


# after
HANDLERS = {"start": start, "stop": stop, "status": status, "restart": restart}


def handle(cmd, args):
    try:
        handler = HANDLERS[cmd]
    except KeyError:
        raise ValueError(cmd) from None
    return handler(args)
```

When the branches differ by object type rather than by a value, a method on
each class (polymorphism) does the same job. Care: a flat chain of 10 simple
cases may be clearer as it is; check `cog` before doing this. A table cannot
share local variables between branches; pass them as arguments.

## extract-function: Name a step

*For `cc`, `cog`, `nloc_fn`, `halstead_volume`.* Find a block that does one
thing, with few inputs and one output, and move it to a function whose name says
what it does. Comments that label a block are the cue.

```python
# before
def report(rows):
    # drop incomplete rows
    good = []
    for r in rows:
        if r.a is not None and r.b is not None:
            good.append(r)
    # compute totals
    total = 0
    for r in good:
        total += r.a * r.b
    ...


# after
def complete_rows(rows):
    return [r for r in rows if r.a is not None and r.b is not None]


def total_cost(rows):
    return sum(r.a * r.b for r in rows)


def report(rows):
    good = complete_rows(rows)
    total = total_cost(good)
    ...
```

Care: a block that reads and writes many local variables will need many
parameters; that is a sign to bundle them (`parameter-object`) or that the
function is doing two jobs. Do not extract only to lower a number: a function
named `part2` helps nobody.

## split-long-function: Separate the phases

*For `nloc_fn`, `mi_fn`.* Most long functions have phases: validate, gather,
compute, format, write. Make each a function and let the original read as an
outline.

```python
def main(argv):
    args = parse_args(argv)
    config = load_config(args.config)
    data = fetch(config, args.since)
    result = summarise(data)
    write_report(result, args.out)
```

Care: keep side effects (printing, file writes, network) in the outer function
or a clearly named step, and keep computations pure; that makes them testable
without mocks. Command-line `main` functions that only parse, call and print
are the usual place to start.

## parameter-object: Group arguments that travel together

*For `params`.* If several parameters are always passed together, they are one
concept. Use a dataclass (or a named tuple, struct or options object).

```python
# before
def query(host, port, user, token, timeout, retries, verify, since, until): ...


# after
@dataclass(frozen=True)
class Connection:
    host: str
    port: int = 443
    user: str = ""
    token: str = ""
    timeout: float = 30.0
    retries: int = 3
    verify: bool = True


@dataclass(frozen=True)
class Window:
    since: datetime
    until: datetime


def query(conn: Connection, window: Window): ...
```

Care: do not make one big options bag for unrelated values. Keep secrets out of
`repr` output (`field(repr=False)`) when grouping them. Changing a signature
changes every caller: list them first.

Leave the signature alone when it is public: a command-line entry point, a
library function other code imports, or a function that many tests call by
keyword. The scan shows how many parameters have a default (`params=11* (10
default)`): ten keyword-only options that callers rarely pass are not the
problem a parameter object solves, and grouping them would change the API for
little gain. If the list still has to shrink, keep the old signature as a thin
wrapper that builds the object, so existing callers do not change, and say in
the report what was left alone and why.

## simplify-expressions: Name values and cut repetition

*For `halstead_volume`.* A high volume with moderate `cc` means a dense
function: many distinct names, literals and operators. Give repeated
expressions and magic numbers names, replace repeated lookups with a local, and
move literal tables to module constants.

```python
# before
if (now - t0).total_seconds() > 3600 * 24 * 7 and size > 1024 * 1024 * 50:
    ...

# after
MAX_AGE_S = 7 * 24 * 3600
MAX_SIZE = 50 * 1024 * 1024

if (now - t0).total_seconds() > MAX_AGE_S and size > MAX_SIZE:
    ...
```

Care: this changes appearance, not structure. If volume stays high afterwards
the function is too big; use `extract-function`.

## test-first: Lower CRAP by covering the code

*For `crap`.* The formula rewards tests more than refactoring for a function
with moderate complexity: at `cc` 15, going from 0 to 80 per cent coverage takes
CRAP from 240 to about 17. Write tests for the branches, starting with the ones
that fail loudly if behaviour changes, then reduce `cc` under their protection.

```python
# characterisation test: record what the code does today
@pytest.mark.parametrize("value, expected", [(-1, "neg"), (0, "zero"), (5, "pos")])
def test_classify_current_behaviour(value, expected):
    assert classify(value) == expected
```

Make a coverage report with the project's own test command (for example
`pytest --cov=PACKAGE --cov-report=xml`) and scan again with
`--coverage coverage.xml`. The scan never runs tests; ask the user to run the
command, or run it only with their approval.

Care: tests that execute lines without asserting anything raise coverage and
leave the risk where it was. Say what each test checks.

## split-class: One class per group of methods

*For `lcom4`, `wmc`.* `components` in the scan result lists the groups of
methods that share no state. Each group, with the attributes it uses, is a
candidate class. The original can hold instances of them (composition) or be
removed.

```python
# before: LCOM4 = 2 ({load, parse, rows} and {render, style})
class Report:
    def __init__(self, path):
        self.path, self.data, self.theme = path, None, "plain"

    def load(self): ...
    def parse(self): ...
    def rows(self): ...
    def render(self): ...
    def style(self): ...


# after
class Table:
    def __init__(self, path): ...
    def load(self): ...
    def parse(self): ...
    def rows(self): ...


class Renderer:
    def __init__(self, theme="plain"): ...
    def render(self, table): ...
    def style(self): ...
```

Care: only split along real responsibilities; do not split to hit a number. A
class with `lcom4` 2 whose methods use no state at all may just be functions in
a module. Keep the old name importable (re-export or thin wrapper) when other
code or users depend on it.

## composition-over-inheritance: Hold instead of extend

*For `dit`.* Deep chains make a method's behaviour depend on code several files
away. Replace "is a" by "has a": keep the parent as a field and forward the
calls that are needed, or pass the varying behaviour in as a function or a small
object.

```python
# before
class Base: ...


class Cached(Base): ...


class Retrying(Cached): ...


class Client(Retrying): ...


# after
class Client:
    def __init__(self, fetch, cache, retry_policy):
        self._fetch, self._cache, self._retry = fetch, cache, retry_policy

    def get(self, key):
        return self._cache.get_or_set(key, lambda: self._retry.call(self._fetch, key))
```

Care: check whether callers rely on `isinstance`. Framework base classes
(`unittest.TestCase`, an ORM model) are the one place where depth is expected;
say "leave as is" for those.

## reduce-coupling: Depend on less

*For `cbo`, `module_ce`.* A class or module that uses many others breaks when
any of them change. Options, cheapest first:

1. Remove unused imports and names (a linter finds them).
2. Pass dependencies in (constructor arguments) instead of creating them, so
   the class depends on a behaviour, not on a concrete class.
3. Put a facade in front of a group of related modules, so callers import one.
4. Move the part that uses a different set of modules into its own class or
   module (`split-class`, `split-module`).

```python
# before: the class builds its own collaborators
class Exporter:
    def __init__(self):
        self.db = PostgresClient(os.environ["DSN"])
        self.mail = SmtpMailer(...)
        self.fmt = CsvFormatter()


# after: it receives what it needs
class Exporter:
    def __init__(self, rows, send, fmt):
        self.rows, self.send, self.fmt = rows, send, fmt
```

Care: an entry-point module (a `main`, a CLI, a composition root) is meant to
import many modules; coupling there is expected. Do not wrap things in
interfaces that have one implementation and no tests that need a substitute.

## split-module: One responsibility per file

*For `nloc_file`, `mi_file`, `module_ce`.* List the top-level functions and
classes by what they work on, and move each group to its own module. Start with
the groups that have the fewest connections to the rest (helpers, constants,
data tables, argument parsing).

```text
tool.py (1500 lines)              tool/
  parsing, API client,      ->      cli.py        parsing and main
  caching, formatting,              client.py     API calls
  main()                            cache.py      caching
                                    formatting.py output
```

Care: keep the old import path working (re-export from the package `__init__`)
so scripts and docs that import it do not break. A script that is deployed as a
single file (for example one run with `uv run --script`) may have a reason to
stay in one file; ask before splitting it.

## break-import-cycle: Make dependencies point one way

*For import cycles.* Two modules that import each other cannot be understood or
tested alone, and break at import time depending on load order. Ways out:

1. Move what both need into a third module that imports neither.
2. Move the one function that creates the back edge to the module it really
   belongs to.
3. Invert the dependency: the lower module takes a callback or an interface,
   and the higher module passes it in.
4. As a stopgap only, import inside the function that needs it. It hides the
   cycle from the import graph; it does not remove it.

```python
# before: orders imports customers, customers imports orders
# after:  both import `pricing`, which imports neither
```

Care: names that are only needed for type hints can be imported under
`if TYPE_CHECKING:` and do not need to be a real dependency. Check where the
back edge is used before moving code.
