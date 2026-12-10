# Lint workflow

Template: `assets/github/workflows/lint.yml`, saved as
`.github/workflows/lint.yml`. It runs the committed `.pre-commit-config.yaml`
with prek on the files changed in a pull request or push, with tools from the
committed `pixi.lock`.

## What it does

| Event | Files linted |
| --- | --- |
| `pull_request` | changed vs. `origin/<base branch>` |
| `push` to the default branch (`__DEFAULT_BRANCH__`) | changed vs. `github.event.before` |
| first push of a new branch (`before` empty or all zeros) | all files |
| force push whose old head is not in the checkout, or is not an ancestor of the new head (rewound or rewritten branch) | all files |
| `workflow_dispatch` | all files |

A second step, "Scan for secrets", runs the manual-stage `gitleaks-ci` hook
over the same commit range (the whole history where the table says all
files). The normal `gitleaks` hook only sees staged changes and finds nothing
in CI; see [pre-commit.md](pre-commit.md#secrets-in-ci).

## The first-push guard

On the first push of a new branch (including the push that creates a new
repository) `github.event.before` is
`0000000000000000000000000000000000000000`. Passing that to
`prek run --from-ref` fails with "Invalid revision range" and breaks
the job. The template falls back to `--all-files` in that case. Keep the
guard when adapting older workflows copied from n2sndocs, which lacked it.

## Hardening

- `permissions: contents: read` at the top.
- `actions/checkout` with `persist-credentials: false` and
  `fetch-depth: 0` (the diff needs history).
- `prefix-dev/setup-pixi` pinned by commit SHA with the version as a
  comment; `actions/*` may use version tags (`zizmor.yaml` allows that).
- Values from the event go through `env:`, never straight into `run:`
  (template injection; zizmor checks this).

## Optional daily drift job

For repositories where direct pushes or hook upgrades can let lint drift,
add a scheduled workflow that runs `prek run --all-files` and opens an
issue on failure (`permissions: issues: write`). n2sndocs has one
(`.github/workflows/lint-daily.yml`); add it only if the user asks.

## Testing the ref logic

The `refs` step is plain bash; test it before committing:

```bash
GITHUB_OUTPUT=/dev/stdout EVENT_NAME=push BEFORE=0000000000000000000000000000000000000000 \
  SHA=$(git rev-parse HEAD) BASE_REF= bash -c '<the run: block>'
```

Run it inside a real repository: the step checks that `BEFORE` exists and is an
ancestor of `SHA`, so a made-up `SHA` cannot exercise it. Expected: empty
`from_ref` for the all-zeros case, for a `BEFORE` that is not in the checkout
and for a `BEFORE` that is not an ancestor of `SHA` (a rewound branch);
`origin/<base branch>` for a pull request; the `before` SHA for a normal push.
