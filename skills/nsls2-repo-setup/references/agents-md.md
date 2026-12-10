# AGENTS.md and Copilot instructions

Template: `assets/AGENTS.md.tmpl`. Every NSLS-II repository has an
`AGENTS.md` at the root with the rules agents and reviewers follow, and
`.github/copilot-instructions.md` (`assets/github/copilot-instructions.md`)
pointing to it so GitHub Copilot reviews use the same rules.

## Filling the template

| Placeholder | Source |
| --- | --- |
| `__REPO_NAME__` | repository directory or `pixi.toml` name |
| `__DEFAULT_BRANCH__` | the repository's default branch, found in the audit (never assumed to be `main`) |
| `__BASE_REMOTE__` | the remote that tracks the shared repository, found in the audit: `upstream` if the clone has one, otherwise `origin` (never assumed to exist) |
| `__REPO_PURPOSE__` | one or two sentences from the README; ask if unclear |
| `__PROJECT_NOTES__` | repository-specific rules: layout, build and test commands, deployment caveats, things never to touch. Ask the user; write `None yet.` rather than inventing rules |

Keep the Git section pointing to the `nsls2-commit` skill (in
`skills/nsls2-commit` of NSLS2/n2snskills) rather than copying commit rules;
that skill is the single source of truth. The template includes a one-line
fallback for when the skill is not installed: stage only, suggest a
Conventional Commits message with an `Assisted-by: <agent>:<model>` trailer,
and leave committing and signing to the user. Keep it consistent with
`SKILL.md` section 5.

## When AGENTS.md already exists

Never overwrite it. Compare it with the template and add only the missing
sections (usually Git, Lint and AI disclosure). If its git rules forbid
agent commits, keep them: a repository may be stricter than the skill.
Show the user what you added.

## What does not belong there

- Secrets, internal hostnames that are not already public in the repo, or
  personal data (use made-up examples).
- Long how-to content: link to docs instead.
