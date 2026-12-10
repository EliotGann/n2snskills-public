# Hook configuration (prek)

Template: `assets/pre-commit-config.yaml`, saved as `.pre-commit-config.yaml`
at the repository root.

## prek and pre-commit

The standard runs the hooks with [prek](https://prek.j178.dev), a single-binary
Rust re-implementation of pre-commit. It reads the same
`.pre-commit-config.yaml` and the same hook repositories, so the file keeps its
name and stays valid for upstream pre-commit. prek is on conda-forge and is
pinned through `pixi.toml` and `pixi.lock` like the other tools.

Differences that matter here:

- `prek run` has the same options the workflow uses (`--files`,
  `--all-files`, `--from-ref`, `--to-ref`, `--hook-stage`,
  `--show-diff-on-failure`, `--color`) and exports `PRE_COMMIT_FROM_REF` and
  `PRE_COMMIT_TO_REF` to the hooks, which `gitleaks-ci` reads.
- The cache is `~/.cache/prek` (override with `PREK_HOME`), not
  `~/.cache/pre-commit`.
- prek runs some `pre-commit-hooks` hooks (for example `check-yaml`,
  `trailing-whitespace`) as built-in Rust code instead of installing the hook
  repository. Set `PREK_NO_FAST_PATH=1` to use the original implementations
  when a result needs comparing.
- prek downloads a Node release for `language: node` hooks when no matching
  one is found (see "Pin Node for markdownlint").
- `SKIP=` still works as a fallback for `PREK_SKIP=`; agents must not use either
  to get past a failure.

## Hook groups

| Group | Hooks | When |
| --- | --- | --- |
| Hygiene | trailing-whitespace, end-of-file-fixer, check-yaml, check-json, check-toml, check-merge-conflict, check-added-large-files | always |
| Spelling | codespell (pixi) | always |
| YAML | yamllint (pixi) | always |
| Markdown | markdownlint-cli | always |
| Actions | actionlint, zizmor (pixi) | always (the lint workflow is added) |
| Secrets | gitleaks, plus the manual-stage `gitleaks-ci` copy for CI | always |
| Python | ruff check, ruff format (pixi) | only if the repo has Python |
| Shell | shellcheck | only if the repo has shell scripts |

Delete the optional groups the repository does not need, and remove the
matching packages from `pixi.toml` (for example `ruff` without Python).
Repositories with other file types can add hooks the same way (n2sndocs on
GitHub, `NSLS2/n2sndocs`, also runs prettier, HTMLHint, stylelint, ESLint and
shfmt); add a hook only with a matching pin in one place.

## Local hooks run through pixi

Tools that exist on conda-forge (ruff, codespell, yamllint, zizmor) run as
`language: system` hooks with `entry: pixi run --frozen -e dev <tool>`.
Their versions come from `pixi.toml`, so local runs and CI are identical and
prek does not build its own Python environments. Hooks whose upstream
repository ships pre-commit support (markdownlint-cli, actionlint,
shellcheck-py, gitleaks, pre-commit-hooks) are pinned by `rev:`.

## Pin Node for markdownlint

markdownlint-cli is a Node hook. Upstream pre-commit, under `pixi run`, does
not use pixi's Node (its `npm` is a symlink under `$HOME`, which it treats as a
version-manager shim), so it falls back to nodeenv, which installs the newest
Node release listed on nodejs.org. When that is a pre-release such as
`27.0.0-alpha.0.0.0`, nodeenv cannot parse it and the hook environment fails
to build (`ValueError: invalid literal for int() with base 10: '0-alpha'`).
Clearing the pre-commit cache does not help. prek does not use nodeenv: it
looks for a matching Node (under `pixi run` it found the Node of the `dev`
environment) and downloads one when there is none, so it did not show this
failure when tried on the template.

The template still sets `default_language_version: node: <NODE_VERSION>` to an
exact LTS release, so every run uses the same Node and the config stays safe
for upstream pre-commit, and constrains `nodejs` in `pixi.toml` to the same
major line.
`scripts/latest_versions.py` supplies `NODE_VERSION`, `NODE_MAJOR` and
`NODE_NEXT_MAJOR`. When bumping Node, change both places together; conda-forge
can lag nodejs.org, so check that the pixi range still solves.

## Hygiene hooks in CI

`check-merge-conflict` does nothing unless a merge is in progress, and
`check-added-large-files` only checks staged additions. CI's clean checkout
has neither, so the template passes `--assume-in-merge` and `--enforce-all`
to make them check the files prek hands them. With `--enforce-all` any
tracked file over 500 KB fails, including on `--all-files` runs: before
adding it to an existing repository, list such files
(`git ls-files -z | xargs -0 du -k | awk '$1>500'`) and exclude the ones
that are meant to be there.

## Secrets in CI

The upstream `gitleaks` hook runs `gitleaks git --pre-commit --staged`: it
scans staged changes only, ignores the file list pre-commit passes, and so
finds nothing in CI, where nothing is staged, even with `--from-ref`/`--to-ref`
or `--all-files`. The template therefore adds a second hook from the same
`repo:` entry (so the version is pinned once), `gitleaks-ci`, in the
`manual` stage. It scans the commit range in `PRE_COMMIT_FROM_REF..`
`PRE_COMMIT_TO_REF`, which prek sets from `--from-ref`/`--to-ref`, or the
whole history without them, so a secret committed and later deleted in the
range is still found. The lint workflow runs it in its own step. Keep both
hooks: the staged one blocks local commits, the manual one checks pushes.

Both invocations pass `-m` in `--log-opts`. gitleaks reads `git log -p -U0`,
which prints no patch for merge commits, so a secret added only while
resolving a merge conflict (present in neither parent) is never scanned
without it. `-c` and `--cc` do not help: gitleaks cannot parse the combined
diff format. With no range, gitleaks' own defaults
(`--full-history --all --diff-filter=tuxdb`) are repeated explicitly because
passing `--log-opts` replaces them. The cost of `-m` is that a merge also
rescans what the other side brought in.

Do not use `gitleaks dir` here: it also reads the untracked `.pixi/`
environment and reports false positives. gitleaks is not on conda-forge, and
the gitleaks GitHub Action needs a licence for organisations, which is why
the hook is reused instead.

## Companion configs

| File | Template | Notes |
| --- | --- | --- |
| `.markdownlint.yaml` | `assets/markdownlint.yaml` | see [markdownlint.md](markdownlint.md) |
| `.yamllint.yaml` | `assets/yamllint.yaml` | extends `default`, ignores `pixi.lock` |
| `zizmor.yaml` | `assets/zizmor.yaml` | allows tag pins for `actions/*` only |
| `.codespellrc` | `assets/codespellrc` | skips `pixi.lock`; add project words |
| ruff | none | `[tool.ruff]` in `pyproject.toml` **or** `.ruff.toml`, not both |

## Existing failures

CI lints only changed files, so do not reformat the whole repository in the
setup change. Lint the files the setup adds or edits; existing files are
fixed when they are next edited. Say so in the repository's `AGENTS.md`.

## Activation

The config is committed, but the git hook is installed per clone by the
developer (`pixi run -e dev prek install`). The agent never runs
`prek install` or `pre-commit install`: it changes the user's local git
configuration. Put the
command in the README instead ([activation.md](activation.md)).
