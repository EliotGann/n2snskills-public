---
name: code-complexity
description: >
  Measure the complexity of a repository, directory or script and advise where
  to change it: cyclomatic and cognitive complexity, nesting depth, parameter
  count, lines of code, Halstead metrics, maintainability index, change risk
  (CRAP, with a coverage report), depth of inheritance, cohesion (LCOM4) and
  coupling (import cycles), plus churn hotspots from git history. Static and
  read-only: it never runs the code. Python gets every metric; other languages
  that lizard reads (C/C++, JavaScript, TypeScript, Java, Go, Rust and more) get
  the function-level ones. Use whenever the user asks if code is too complex,
  hard to maintain or hard to read, where to refactor, what the technical debt or
  code smells are, to review a script or repo for quality, to check or clean up
  a branch or pull request, or mentions cyclomatic, cognitive, Halstead, CRAP,
  coupling, cohesion, maintainability or hotspots, even without naming a metric.
  Gives findings with corrections and before/after sketches.
---

# Code complexity

Scan code for complexity, rank what needs attention, and tell the user what to
change and how. The scan is a script; the judgement is yours. Numbers show
where to look. They do not say the code is wrong, so read the flagged code
before you advise on it.

The skill is static and read-only: nothing in the scanned files is imported, run
or built, so it is safe to point at code you have not reviewed, and at beamline
or IOC code where running it could have side effects.

The one other program it starts is read-only `git` (to list files and count
commits, and with `--changed-since` or `--blame` to diff and blame). Git reads
the settings of the repository it runs in, and those can name programs to run:
clean filters, textconv, an external diff, a file-system monitor, a signature
program. The scan turns off the ones we know of, and on git 2.40 or later it
reads attributes from an empty tree so that a repository's `.gitattributes`
selects no filter. That is hardening, **not a guarantee**: attributes kept in
`.git/info/attributes` or in `core.attributesFile`, and settings we have not
listed, are not covered. So **scan only repositories whose `.git` directory you
trust**: your own clones, or a fresh clone or GitHub archive of someone else's
code (those carry no `.git` settings of their own). For an archive or a folder
from someone else that contains its own `.git`, scan a copy without the `.git`
directory, placed outside any other repository: the scan then finds no
repository, lists files by walking the folder, and `--changed-since` and
`--blame` are not available.

## Workflow

1. **Scan.** Run the script on the path the user named (a file, a directory or
   a repository root). Say in one line what you are scanning.

   ```bash
   scripts/complexity_scan.py PATH [PATH ...]
   ```

   `scripts/` is not on `PATH`: use the script's full path under this skill's
   base directory. The script runs with `uv`, which fetches the two pinned
   packages (lizard, radon) on the first run, so the first run needs network
   access. If `uv` is missing or the download fails, report the error and stop;
   do not fall back to another Python or to `pip`.

   Useful options (full list with `--help`):

   | Option | Use |
   | --- | --- |
   | `--top N` | rows per table (default 15) |
   | `--min-severity high` | only the worst findings |
   | `--output FILE` | write every measurement as JSON, for a second look |
   | `--format json` | a short JSON summary on stdout |
   | `--coverage FILE` | Cobertura XML or lcov: adds CRAP scores |
   | `--include-tests` | also measure test files (skipped by default) |
   | `--exclude GLOB` | skip paths, repeatable |
   | `--threshold cc=15:25` | change a limit for this run |
   | `--churn-months N` | git history window, 0 turns it off |
   | `--changed-since REF` | only the files, functions and classes a branch changed since it left `REF` (see "Reviewing a branch") |
   | `--include-untouched` | with `--changed-since`: also list flagged code the change did not touch |
   | `--blame` | add the main author of the top flagged functions (from `git blame`) |
   | `--fail-on high` | exit 1 if a finding of this severity exists (CI use) |

   Put `--output` in a scratch directory outside the scanned tree
   (`/tmp/opencode/` in a sandbox), never inside the repository.

2. **Read the summary.** Check the header lines before the tables: how many
   files were scanned and skipped (tests, vendored, generated), whether a
   coverage report was used, whether churn was available, and the notes
   (they name test tools the project lists, functions that share a name across
   languages, and a repository too young for churn to mean much). These decide
   how much you can claim. If a list of files was given, the first line is the
   common folder and the next line names the paths. If nothing was scanned, say
   why and ask which path to use.

3. **Look at the worst first.** Rank by the order the tables give (the number
   of flagged metrics, high counting double). For each of the top findings,
   open the code with the read tool: the function, class or module at the
   `path:line`. Judge whether the number is real (see below).

4. **Find the cause, not only the number.** Look for the pattern behind it:
   a long chain of branches, a loop with many exits, one class holding two
   jobs, a module that everything imports. Findings on the same function
   usually share one cause and one fix.

5. **Advise.** For each finding you keep, pick the matching section of
   [references/refactorings.md](references/refactorings.md) (the `hints` of a
   finding in the JSON output name them), adapt its example to the user's code,
   and write the report below. Where a fix is not worth it, say so.

6. **Offer, do not apply.** Do not edit the scanned code unless the user asks.
   If they ask, work one finding at a time on a branch or worktree, keep the
   behaviour the same, run the repository's tests and the pre-commit hooks
   (`precommit-verify`), re-run the scan on the changed files to show before
   and after, and commit as `nsls2-commit` describes.

## Reviewing a branch

When the user asks about "my branch", a pull request or "what I changed", do not
scan the whole tree and hand them findings in code they did not write.

1. **Scan what changed.** Find the base (usually `main`; ask if unclear) and run
   `--changed-since BASE`. It scans the files the branch changed and lists a
   function or class only if a changed line falls inside it. The rest of the
   tree is still read, so cycles and inheritance through unchanged modules are
   found. Add `--blame` to see who wrote each flagged function. Say in the report
   what the base was, and read the notes: a `--max-files` cut can leave the
   project metrics incomplete, and an older git says it cannot ignore the
   repository's filter settings.
2. **Check whose code it is.** A flagged function that someone else wrote and the
   branch only touched is theirs to change: list it under "Leave as is" with
   that reason, unless the user asks. Do not name people beyond what the user
   needs to decide.
3. **Treat ports as one finding.** When the report notes the same function in
   two languages (`add_to_queue` and `addToQueue`), the algorithm is the same:
   change both in one commit, or they drift apart.
4. **Do not trust churn on a young branch.** If the note says the history is
   shorter than the window, use `--churn-months 0` and rank by the complexity
   tables.
5. **Splitting can raise the warn count.** A good extraction makes several small
   helpers, and a warn-limit metric can cross on one of them. Halstead volume is
   secondary for that reason (it is listed only next to another flagged metric
   and does not rank). Compare cognitive complexity and the longest function
   before and after, not the number of warnings.

## Reading the numbers

Load [references/metrics.md](references/metrics.md) when you need a definition,
a threshold, or a reason a value may be harmless. In short:

- **`*` is warn, `**` is high** in the tables. Defaults: cyclomatic above 10 or
  20, cognitive above 15 or 25, nesting above 4 or 6, parameters above 5 or 8,
  function NLOC above 50 or 100, maintainability index below 20 or 10, CRAP
  above 30 or 100, inheritance depth above 4 or 6, LCOM4 above 2 or 3.
- **Rank by cognitive complexity** when it disagrees with cyclomatic: it
  follows what a reader finds hard.
- **Several metrics on one function** is the strong signal. One metric alone,
  such as a long but flat function, is often fine.
- **Leave it alone** when the number is an artefact: a flat dispatch or `match`
  (high cyclomatic, low cognitive), a flat `if` / `else if` ladder that lizard
  reports as deeply nested, a React component that is mostly markup, a data
  table, an argument parser, an entry-point module that imports much, an
  exception hierarchy, a class that extends a framework base. Put these in the
  report as "no change" with the reason; it shows the numbers were read, not
  copied.
- **Parameters with defaults** are shown apart (`params=11* (10 default)`). Ten
  optional keywords that callers rarely pass are not the problem a parameter
  object solves, and it would change a public signature; check the callers
  before advising it.
- **Python only:** file maintainability index, inheritance depth, cohesion,
  weighted methods per class, class and module coupling, import cycles. For
  other languages say these were not measured.
- **CRAP needs a coverage report.** Without one, the scan shows churn hotspots
  (commits times complexity) instead. When there is no report, tell the user
  the command that makes one (for example `pytest --cov=PACKAGE
  --cov-report=xml`) and do not run the tests yourself unless they ask. The
  notes name the test and coverage tools the project's manifests mention; if no
  coverage tool is named, say the project needs one before that command works
  (for pytest, `pytest-cov`), and ask how the user measures coverage.
- **Churn** is only as good as the history: a reformat or bulk rename inflates
  it, and on a young repository it ranks files by how many commits they have.

## Report

Write the report in this order, and keep it short enough to read: the top
findings, not every row. Match the size to the request. When the user asks for
a short answer or a single question ("which code is riskiest?"), give a ranked
list or small table, the one or two reasons, what was not measured and the
next step; keep the full template for reviews and "what should I refactor"
requests.

```markdown
# Complexity report: <path>

## Summary
<files, languages, functions, classes, NLOC; what was skipped; coverage and
churn available or not; counts of high and warn findings; the one-sentence
verdict>

## Priorities
| # | Where | Why it matters | Metrics | Effort | Risk |
| --- | --- | --- | --- | --- | --- |
| 1 | `path:line` name | one clause | cc 24, cog 31, nest 5 | small / medium / large | low / medium / high |

## Findings
### 1. `name` in `path:line`
- **Measured:** the flagged metrics against their limits.
- **Cause:** what in the code produces them.
- **Change:** the refactoring and the steps, named by its section.
- **Sketch:** a short before/after of the user's own code.
- **Check:** the tests that protect it; the expected metrics afterwards.

## Leave as is
<flagged items that are fine, each with the reason>

## What was not measured
<languages or metrics that were skipped; files that did not parse; no coverage>

## Next steps
<the first one or two changes to make, and the command to re-scan>
```

Effort is the work to make the change, Risk is the chance of breaking
behaviour. Order the priorities by value over effort, not by score alone: a
guard-clause rewrite of the worst function beats a class split that touches
twenty callers.

## Rules

- **Never run the scanned code.** Do not import it, run its tests, build it or
  start it to "measure" it. Coverage comes from a report the user gives or makes.
- **Read before you advise.** A recommendation on a function you did not open
  is a guess.
- **Report what was not measured**, including skipped files and languages.
  Silence reads as "clean".
- **Stay in scope.** Complexity is not correctness, security or style. If you
  notice a bug or a secret while reading, mention it in one line and carry on;
  do not widen the report. For secrets and safe development rules use
  `code-safety`.
- **Do not game the numbers.** Splitting a function into `part1` and `part2`
  lowers its score and leaves the code as hard to read. Advise changes that make
  the code clearer, and say if a score will not move.
- **Thresholds are defaults.** If the repository has its own limits (in
  `pyproject.toml` as `[tool.code-complexity.thresholds]`, or in a linter
  config such as ruff's `max-complexity`), use or mention them.
- **Beamline and instrument code.** IPython startup files and profile
  collections share one global namespace instead of importing each other, so
  coupling and cycles are invisible to the scan; say so. Be careful with
  hardware-facing code: a refactoring that changes the order of device calls
  changes behaviour.

## Limits

- Python gets every metric. Other languages get function-level metrics only
  (cyclomatic, cognitive, nesting, parameters, NLOC, Halstead, function-level
  maintainability index).
- Files lizard does not read (shell, YAML, Ansible, SQL, Markdown) are not
  scanned. Say so when a repository is mostly such files.
- Lizard drops one-line Python definitions and needs valid syntax; Python files
  that do not parse are listed in the notes and skipped for class metrics.
- Name resolution for coupling and cycles is syntactic, so dynamic imports are
  not followed.
- It scans up to 3000 files by default (`--max-files`); on a larger tree scan
  a subdirectory at a time.
- The git hardening above is best effort. Do not run the scan, and above all
  `--changed-since` or `--blame` (they read the working tree through git), on a
  repository whose `.git` directory you do not trust.

## Self-Improvement

After using this skill:

1. **If a metric was misleading** (a threshold too noisy, a language measured
   wrongly): propose a change to the thresholds in `scripts/complexity_scan.py`
   and the matching section of `references/metrics.md`, with the code that
   showed it.
2. **If advice did not fit** (a refactoring that was wrong for a pattern, a
   missing remedy): propose a new or corrected section in
   `references/refactorings.md`.
3. **If a language or metric was missing and needed**: propose it, noting what
   the scan could not see.
4. **If a workaround was needed** (an exclude that every repository wants, a
   tool that failed): propose documenting it where the guidance applies.

**Proposing the change.** The installed copy of this skill is read-only and
shared by every NSLS-II user, so do not edit it; the updates described above are
proposals. When something here was wrong or missing and the lesson would help
other users, tell the user at the end of the task what should change and why,
and encourage them to open a pull request to `NSLS2/n2snskills`. If they agree,
make the change in a worktree of that repository based on `upstream/main` and
follow the `nsls2-commit` skill to commit it and hand over the pull request
command. A lesson that only applies to one repository belongs in that
repository's `AGENTS.md` instead. Suggest this once per session and do not
interrupt the task for it.
