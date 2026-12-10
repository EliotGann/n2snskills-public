# Activation and the README

The prek config (`.pre-commit-config.yaml`) is committed, but each developer
activates the git hook once per clone. Add `assets/README-development.md.tmpl` (no
placeholders to fill) as a "Development" section of the README, or merge it
into an existing one:

```bash
pixi install -e dev
pixi run -e dev prek install
```

If the developer ran `pre-commit install` in the clone before, `prek install`
keeps the old hook as `.git/hooks/pre-commit.legacy` and runs it as well; they
add `--force` (`pixi run -e dev prek install --force`) to remove it.

Install the hook from the **main checkout**, never from a git worktree. Worktrees
share the main checkout's `.git/hooks`, and the hook records the path of the
`prek` it was installed with, so a hook installed from a worktree points into
that worktree's environment, and once the worktree is deleted every commit fails
with a "not found" error ("`pre-commit` not found" for a hook written by
`pre-commit`, a missing `prek` for one written by `prek`). If that happens,
reinstall from the main checkout with `--force`.

The agent must not run `prek install` or `pre-commit install` (or
`--hook-type pre-push`): it writes the user's git hooks. Give the user the
command.

To lint in an agent session, run the hooks directly instead:
`pixi run -e dev prek run --files <changed files>`. If the
repository's git hook calls `prek` but the shell cannot find it, put
the dev environment on `PATH` rather than bypassing the hook: run
`eval "$(pixi shell-hook -e dev)"` in the current shell, or start
`pixi shell -e dev` and commit from inside it. `pixi shell-hook` on its own
only prints the activation code and changes nothing.
