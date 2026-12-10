---
name: precommit-verify
description: >
  Run a repository's pre-commit hooks on the files you changed, and handle the
  result correctly. Use before staging or committing in any repository that has
  a .pre-commit-config.yaml, after editing files in such a repository, and
  whenever pre-commit, prek, ansible-lint, markdownlint, ruff, yamllint, codespell or
  a hook failure comes up. Covers finding the repository's own lint command,
  running prek or pre-commit without installing it system-wide (pixi), running only on
  changed files, handling hooks that fix files in place, and what to do when a
  hook fails (stop and report, never skip), including a git commit that stops
  with "`pre-commit` not found" because the installed git hook names a deleted
  tool path. Triggers on: pre-commit, prek, lint, ansible-lint, markdownlint,
  commit hooks, .pre-commit-config.yaml, hook failures, pre-commit not found.
---

# Pre-commit verification

Run the repository's own checks on what you changed before it is staged or
committed. The hooks are the repository's definition of "passes"; CI usually
runs the same ones.

## Rules that always apply

- If the repository has a `.pre-commit-config.yaml`, run its hooks after every
  change and before any commit.
- Run on the **changed files only** (`--files`). Do not use `--all-files` unless
  the user or the repository's `AGENTS.md` asks for it: it reports old problems
  in files you did not touch.
- **`--files` does not limit every hook.** A hook with `pass_filenames: false`
  (or a command such as `ruff format .` or `--fix` on the whole tree) works on the
  repository whatever you pass. Read the hooks the run will use in
  `.pre-commit-config.yaml` before an auto-fixing run. If one can rewrite files
  outside your list and the tree holds changes that are not yours, stop and ask
  the user first. After every run compare `git status --porcelain` with how it
  was before, and report any file outside your list that changed.
- **Let staged-only hooks see your changes, and leave the user's staging
  alone.** Some hooks read only the index: `gitleaks` (and any hook run with
  `--staged`) reports `Passed` on a file that is untracked, only intent-to-add
  (`git add -N`), or changed in the working tree but not staged, because it
  scans nothing of that content. See "Choose the files" for which files to
  `git add` (staging is allowed; it is not a commit) and which to leave.
- **Never skip hooks**: no `SKIP=...`, no `git commit --no-verify`, no editing the
  hook config to make a failure go away.
- If a hook fails and you cannot fix it, **stop and report**. Do not carry on as
  if it passed.
- A repository's own `AGENTS.md` or contributing guide wins over this skill
  (for example a required `pixi run ...` command or extra hooks). Read it first.

## Find the command to run

Use the first of these that works for the files you changed:

1. **The repository's documented command**, in its `AGENTS.md`, `README.md` or
   `CONTRIBUTING.md`. A common form is a pixi task:

   ```bash
   pixi run lint-files <file> <file>
   ```

   Look at `pixi.toml` for a `lint`, `lint-files` or `pre-commit` task if the
   documentation does not say. **Read the task's command before you use it.**
   A task named `lint` often runs `--all-files` or takes no file arguments, and
   would then check and auto-fix files you did not touch. Use a task only if it
   passes your list of files to the runner (a `--files` form); otherwise go to
   the next option.
2. **The repository's pixi environment that has the runner**, when `pixi.toml`
   pins `prek` or `pre-commit` and the repository has no usable task. Find the
   environment that lists it: a top-level `[dependencies]` entry is in every
   environment except one that sets `no-default-feature = true`, and a
   `[feature.<name>.dependencies]` entry is in the environments whose
   `features` include that feature. If you cannot tell, ask
   the user or read the documentation; do not guess an environment. This runs
   the hooks with the repository's own pinned tools, including those that
   `language: system` hooks expect:

   ```bash
   pixi run --frozen -e <env> prek run --files <file> <file>
   pixi run --frozen -e <env> pre-commit run --files <file> <file>
   ```

   Leave out `-e <env>` for the default environment, and `--frozen` if there is
   no `pixi.lock`.
3. **`prek` or `pre-commit` already on `PATH`**, `prek` first
   (`command -v prek pre-commit`). prek is a faster Rust re-implementation
   that reads the same `.pre-commit-config.yaml`:

   ```bash
   prek run --files <file> <file>
   pre-commit run --files <file> <file>
   ```

   Hooks that call tools the repository pins in pixi may fail here for lack of
   them.
4. **A temporary `prek` through pixi**, when `pixi` is on `PATH` (if it is
   not, tell the user; do not install it yourself). Nothing is installed:

   ```bash
   pixi exec --quiet -s prek -- prek run --files <file> <file>
   ```

   Use it only when the repository does not pin its runner in pixi. A tool
   added with another `-s` (for example `-s ansible-lint`) is the version
   conda-forge has today, not the one in the repository's lock file; if a hook
   needs it, say so in your report.

Run it from the repository root, or from the worktree you are editing: each
git worktree has its own files to check.

prek and pre-commit read the same configuration, so a repository that pins
`pre-commit` (in pixi and CI) can be checked with either, but run what the
repository documents first: CI runs that, and the two tools can differ in small
ways (prek runs some of the standard hooks as built-in Rust code). If a hook
passes with one tool and fails with the other, report both results.

## When the commit stops at the git hook

A message such as "`pre-commit` not found.  Did you forget to activate your
virtualenv?" at `git commit` means the git hook (`.git/hooks/pre-commit`)
cannot find its tool. A hook written by `pre-commit install` or `prek install`
records the path of the tool it was installed with, and **worktrees share the
hooks of their main checkout**, so a hook installed from a worktree breaks for
every checkout when that worktree is deleted. It is not a lint failure and the
commit did not happen.

1. Diagnose with the read-only helper (step 2) first, then run the hooks
   directly (see "Find the command to run") to check the files. If the helper
   names a `--config <file>` for the hook that stopped the commit (the hook
   type is in the line: `pre-commit` unless the commit failed at another
   stage), run them with that file: the git hook runs those checks, and a direct
   run with `.pre-commit-config.yaml` can pass where the commit fails. A config
   named for another hook type, such as `pre-push`, belongs to that stage: run
   it separately with `--hook-stage <stage>`, and do not report its checks as
   the commit's. If the file cannot be found or used, report the checks as
   unverified. Apart from that, the direct result is real even though the git
   hook is broken.
2. Diagnose with the read-only helper, from the repository or any of its
   worktrees:

   ```bash
   <skill base directory>/scripts/check_hooks.py
   ```

   It is a Python script with no dependencies that starts with
   `#!/usr/bin/env -S uv run --script`; `uv run <path>` or `python3 <path>`
   (3.9 or newer) also work.

   For each generated hook, and for the `<hook>.legacy` file next to it, it
   prints `OK` (the tool is in the main checkout), `EXTERNAL` (outside every
   checkout; leave it), `FRAGILE` (inside a linked worktree and so gone with
   it), `BROKEN` (the recorded path is missing or not executable), `DISABLED`
   (the hook file is not executable, so git ignores it), `CUSTOM` (a `.legacy`
   hook that pre-commit and prek did not write; not checked), `INACTIVE` (a
   `.legacy` file that is not executable, so the hook does not run it; leave
   it) or `UNKNOWN` (the hook records no tool path, as with a prek
   `--hook-command` hook; not checked). A `.legacy` file is looked at only
   when the hook next to it is generated, because nothing runs it otherwise.
   The main checkout comes from `git worktree list`, not from directory names,
   and is reported as none when it cannot be found (a bare repository, or a
   git directory kept apart from its working tree and seen from a worktree).
   `BROKEN` is the recorded path only: the hook falls back to `pre-commit` or
   `prek` on `PATH`, so it still works in a shell where that is found, and the
   helper says whether it is found in the shell that ran it. The failing
   commit may run in a different environment, so ask where it was run before
   saying it cannot work.
3. **Do not run any install command and never bypass the hook** (`--no-verify`,
   `SKIP=`, a different `core.hooksPath`): installing a hook writes the user's
   git hooks. The helper prints no install command. It says which hooks to
   reinstall, which tool wrote each, and the main checkout to run it from.
   Find the repository's own documented install command (its `AGENTS.md`,
   `README.md` or `CONTRIBUTING.md`; often a pixi task or a `pixi run ...
   install` line) and give it to the user, to run from the **main checkout**,
   with the commit command to run afterwards. If the documentation has none,
   say so and ask; do not compose one from `pixi.toml` or from the helper's
   output.

   Pass on what the helper points out:

   - When only a `<hook>.legacy` file is listed, the documented install
     rewrites the hook and keeps that file, so the next commit still fails. It
     has to be repaired or removed (a forcing flag deletes it).
   - A forcing flag (`--overwrite` for `pre-commit`, `--force` for `prek`)
     **deletes** any `<hook>.legacy` file, and a plain install by the other
     tool than the one that wrote the hook (`pre-commit install` over a prek
     hook, or the reverse) moves the current hook onto `<hook>.legacy` and
     overwrites what is there. If the helper warns that a custom `.legacy` hook
     exists, tell the user to read that file and keep any checks they need
     before reinstalling at all.
   - `the <hook type> hook was installed with --config <file>`: that hook was
     installed with a config file other than `.pre-commit-config.yaml`. The
     reinstall must use the same file for that hook type, or it will run
     different checks.
   - `core.hooksPath is set`: `pre-commit install` and `prek install` refuse to
     install while it is set, so the repository's documented hook setup applies,
     not a plain install.

## Choose the files

Keep a list of the paths this task created, changed or deleted, and pass exactly
those to the hooks. Do not build it from the whole index (`git diff --cached
--name-only` on its own): the user may have other work staged, and an
auto-fixing hook would rewrite it. Do not pass files you did not touch.

**Stage a file only if it is wholly yours**: you created it in this task, or it
was clean when you started. Note `git status --porcelain` before you edit, and
look at the path again before you stage a file you created: if it already had an
index entry, such as the user's staged deletion of a tracked file you then
recreated, `git add` would replace the user's change, so leave it. Use
`git add -- <file>`, which also stages a deletion, and never `git add -N`.
Staged-only hooks (`gitleaks`, any hook run with `--staged`) read only the
index: on an untracked, intent-to-add or unstaged file they report `Passed`
having scanned nothing.

**Leave anything else alone, and say so.** That is a file that is partly
staged (`MM`, `AM`), that the user had already edited or created, or that you
deleted with the user's edits in it, or that already has a staged entry of the
user's. Report that staged-only hooks did not check it, so verification is
incomplete for it, and ask the user how to proceed. Do not pass such a file to a
hook that fixes files in place: a formatter gets the whole file and can rewrite
the user's unstaged lines before you ask. Leave it out of the list, or stop and
ask first. Never `git add` it: that would put the user's other edits in the
commit.

**Stop and ask** if a file name starts with `-` or `:` or contains `*`, `?` or
`[`. Git reads such a name as an option or a pathspec pattern, and so do the
hook runners, so it cannot be staged or passed safely by quoting. Do not try to
stage or check it automatically.

If a hook rewrites a file you had staged cleanly (it shows `MM` afterwards,
though it was fully staged before the run), `git add -- <file>` it again,
because the whole difference is the hook's fix, and run the same list once
more. The final run is on exactly what will be committed, or you have said which
file it was not.

**A task that only deletes files** has no file to pass. Stage the deletions that
are wholly yours, so that staged-only and `always_run` hooks do not see the old
files. Do not run `--files` with an empty list: pre-commit then falls back to
every staged file and can auto-fix unrelated work. Pass the deleted paths as the
`--files` arguments instead: the hooks do not read them, hooks whose `files:`
patterns match them are reported `(no files to check)Skipped`, and hooks with
`always_run` still run. Name the hooks you saw skipped that way in your report,
and use a repository task or another runner only if it behaves the same.

## If there is no `.pre-commit-config.yaml`

Do not invent a configuration. Use the checks the repository documents, or the
obvious ones for the files you changed, and say which you used:

- shell scripts: `shellcheck <file>`
- Markdown: `markdownlint <file>`
- Python: `ruff check <file>` and `ruff format --check <file>`
- YAML: `yamllint <file>`

Run them through `pixi exec -s <tool> -- <tool> <file>` when the tool is not
installed.

## Read the result

| Result | What it means | What to do |
| --- | --- | --- |
| Exit 0, every hook `Passed` or `(no files to check)Skipped` | Clean, if staged-only hooks could see every changed file (see "Choose the files") when it ran | Report that it passed and on which files. If a new or changed file was not staged and is wholly yours (see "Choose the files"), stage it and run again. Otherwise leave it, and say that verification is incomplete for it: `gitleaks` and other staged-only hooks have not checked it |
| A hook shows a plain `Skipped` with no `(no files to check)` note | The hook did not run, usually because `SKIP` (or, for prek, `PREK_SKIP`) is set in the environment. The run can still exit 0 | Not clean: see below |
| A hook says `Failed` and a file changed | The hook fixed the file (formatters, end-of-file, whitespace) | Keep the fix, run again on the **same files** until it passes, and tell the user which files the hook modified |
| A hook says `Failed` with messages | A real finding | Fix it in the code, then `git add -- <file>` again if the file is wholly yours and was staged (the index still holds the version before the fix, which staged-only hooks would scan), and run again. A file that is not wholly yours stays as reported. If it is a false positive or you cannot fix it, stop and report the hook name and message |
| The run itself fails (network, missing tool, bad config) | The check did not run | Report the error and stop. Do not skip the hook |
| (pre-commit) `AssertionError: language: node must have package.json or additional_dependencies` while installing a hook | The hook's repository has no `package.json` at the pinned `rev` and the config gives no `additional_dependencies`, or the cached clone of that repository is damaged | The check did not run: report it and stop. Look for `package.json` in the hook's repository at that `rev`, and for `additional_dependencies` in the config. If both are fine, the cached clone is probably damaged: ask the user to clear it (`pre-commit clean`, or a fresh `PRE_COMMIT_HOME`) and run it again. `language_version: system` does not fix this |
| `git commit` itself stops with "`pre-commit` not found" (or "`prek` not found") before any hook output | The git hook names a tool path that no longer exists, often an environment of a deleted worktree, and the tool is not on `PATH` in the shell that committed. The hooks themselves may be fine | The commit did not happen: do not bypass it. See "When the commit stops at the git hook" |
| (pre-commit) `nodeenv` fails while looking up a Node version (for example `ValueError: invalid literal for int()` on a pre-release such as `27.0.0-alpha`) | pre-commit is downloading its own Node | The check did not run: report it and stop. If the repository provides Node (for example through pixi), suggest `language_version: system` on the hook so it uses that Node; do not edit the hook config yourself |
| (pre-commit) Installing a hook environment fails with `[Errno 39] Directory not empty` (for example while pip builds the hook's wheel) | Only if the pre-commit cache (`$PRE_COMMIT_HOME`, else `$XDG_CACHE_HOME/pre-commit`, else `~/.cache/pre-commit`) is on NFS: `stat -f -c %T "${PRE_COMMIT_HOME:-${XDG_CACHE_HOME:-$HOME/.cache}/pre-commit}"` prints `nfs` (use its parent directory if it does not exist yet). Files still open when a directory is removed linger as hidden `.nfs…` files, so the removal fails; they are usually gone before anyone looks, so do not wait to see them. On any other filesystem the error does not point to NFS and the cause is not known | The check did not run: report it and stop. If the cache is on NFS, ask the user to point it at a node-local disk, for example `export PRE_COMMIT_HOME=/var/tmp/$USER/pre-commit`, and run the same command again (the first run installs every hook environment again); the half-built environment in the old cache can be deleted. If it is not on NFS, report the error and the path that failed, and give no cache advice. Do not skip the hook |

`(no files to check)Skipped` only means no changed file matched that hook, which
is normal. A plain `Skipped` means the hook did not run. Check
`env | grep -E '^(PREK_)?SKIP='`: if either `SKIP` or `PREK_SKIP` is set, a
verification that exits 0 is not clean. Run the same command again with
`env -u SKIP -u PREK_SKIP` (this removes skips, it does not add one), say which
variable was set, and treat a failure then as any other failure. Skipping hooks
yourself is never allowed.

## Report

End with one short line: the command used, the files it covered and the
outcome. If the hooks changed files, name them. If anything failed and was not
fixed, say so first.

## Self-Improvement

After using this skill:

1. **If a hook needed a tool or setup step that was not obvious:** add it under
   "Find the command to run".
2. **If a repository has its own lint command or exceptions:** tell the user to
   put them in that repository's `AGENTS.md`, not here.
3. **If a hook failure was misread:** add the case to the result table.
