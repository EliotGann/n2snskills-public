# pixi

pixi is the NSLS-II standard for project environments, and prek plus
pixi is the standard for linting. Never migrate an existing project's build
or environment to pixi as part of setup.

## Which pixi.toml

| Repository | Action | Template |
| --- | --- | --- |
| New repository | pixi manages the project: add project dependencies and tasks, plus the `dev` lint feature | `assets/pixi.toml.new` |
| Already uses pixi (`pixi.toml`) | Merge the `[feature.dev.*]` sections and the `dev` environment into its `pixi.toml`; keep everything else | sections of `assets/pixi.toml.new` |
| Already uses pixi through `pyproject.toml` (`[tool.pixi.*]`, no `pixi.toml`) | Merge the same sections into `pyproject.toml` as `[tool.pixi.feature.dev.dependencies]`, `[tool.pixi.feature.dev.tasks]` and `[tool.pixi.environments]`; do not add a `pixi.toml` | sections of `assets/pixi.toml.new`, with the `tool.pixi.` prefix |
| Uses pip, uv, conda, npm, ... (no `[tool.pixi]`) | Leave its own files (`pyproject.toml`, `uv.lock`, `environment.yml`, `package.json`, ...) untouched; add a lint-only `pixi.toml` | `assets/pixi.toml.lint-only` |

A lint-only `pixi.toml` has empty `[dependencies]` and says in a comment
that it does not manage the project. If the repository already has a file
called `pixi.toml` for another purpose, stop and ask.

Find the manifest before choosing a row:

```bash
ls pixi.toml 2>/dev/null; grep -n '^\[tool\.pixi' pyproject.toml 2>/dev/null
```

pixi uses `pixi.toml` when it exists and otherwise `pyproject.toml` with
`[tool.pixi.*]`. Adding a `pixi.toml` next to a pyproject-based manifest
silently replaces it and regenerates `pixi.lock` for the wrong workspace.
Elsewhere in this skill, "`pixi.toml`" means whichever file is the manifest.

## The lock file is committed

`pixi.lock` must be committed, never ignored: CI installs with
`locked: true` and runs hooks with `pixi run --locked`, which fail if the
lock is missing or does not match `pixi.toml`. Do not use `frozen` in CI:
it installs the lock as it is without checking it, so a changed tool pin
with a stale lock would go unnoticed. Only `.pixi/` (the local environments)
is ignored.

Generic Python `.gitignore` templates often add `pixi.lock`. Check:

```bash
git check-ignore -v pixi.lock   # prints a rule -> it is ignored (bad)
git ls-files pixi.lock          # empty -> not tracked (bad)
```

Fix:

1. Remove the `pixi.lock` line from `.gitignore`; keep or add `.pixi/`
   (`assets/gitignore.snippet`).
2. Add `assets/gitattributes` as `.gitattributes` (or append its line): it
   marks the lock as generated YAML and stops line-by-line merges.
3. Make codespell skip it (`assets/codespellrc` already does).
4. Run `pixi install -e dev` and commit `pixi.toml`, `pixi.lock`,
   `.gitignore` and `.gitattributes` together.

## Version lockstep

When a tool version changes, update every place it appears in one change:

| Location | What |
| --- | --- |
| `.pre-commit-config.yaml` `rev:` | upstream hook tags |
| `pixi.toml` `[feature.dev.dependencies]` | conda-forge pins (`==x.y.z`), `nodejs` major line |
| `.pre-commit-config.yaml` `default_language_version` | exact Node LTS, same major as `nodejs` |
| `pixi.lock` | refreshed by `pixi install -e dev` |
| `.github/workflows/lint.yml` | `setup-pixi` SHA and comment, `pixi-version` |

Get versions from `scripts/latest_versions.py`, never from memory or from
another repository.
