# AGENTS.md: n2snskills

Instructions for AI agents (and humans) working in this repository.

This repository holds the agent skills (`skills/<name>/SKILL.md`) for NSLS-II:
facility-wide best practices and per-beamline skills. Anything merged to
`main` is published to every NSLS-II host, so changes are change controlled.

## Git

Follow the `nsls2-commit` skill (NSLS2/n2snskills) for staging, committing
and commit messages, including the `Assisted-by` trailer. In short: work in
a worktree or feature branch made from `upstream/main`; the agent may commit
**unsigned** (`git -c commit.gpgsign=false commit`) and may fetch with the
skill's `agent_fetch.py`, but never signs, pushes, pulls, merges or tags, and
gives the user the command to sign its commits
when they have `commit.gpgsign` enabled.
If the skill is not installed, only stage the files, suggest a Conventional
Commits message ending with an `Assisted-by: <agent>:<model>` trailer, and
leave committing and signing to the user.

## Lint

The repository uses pre-commit, with tool versions from pixi (`pixi.toml`,
committed `pixi.lock`):

```bash
pixi run -e dev lint-files <files>   # lint specific files
pixi run -e dev lint                    # lint everything
```

Run it on every file you change and fix all failures; never use
`--no-verify` or `SKIP=`. CI lints only changed files, so older files that
predate a rule are fixed when they are next edited.

When upgrading a tool, update its pin everywhere it appears in the same
change: `rev:` in `.pre-commit-config.yaml`, `pixi.toml` (then
`pixi install -e dev` to refresh `pixi.lock`), and the `setup-pixi` SHA and
pixi version in `.github/workflows/lint.yml`. Look up the current release;
do not reuse versions from memory. When bumping the pixi version here,
also update the `PIXI_VERSION` pin in the Containerfile example in
[skills/code-safety/references/examples.md](skills/code-safety/references/examples.md).

## Project notes

- **Layout:** one directory per skill directly under `skills/`. Never nest
  skills: agents only look one level deep. OpenCode 2 plugins are in
  `opencode/plugins/<name>/` (see `opencode/plugins/README.md`). No script
  validates a plugin; the change advisory board reviews every change, so read
  the rules in that README before editing one.
- **Agents:** one Markdown file per agent directly under `opencode/agents/`
  (`opencode/agents/<name>.md`), with `opencode/agents/README.md` holding the
  guidelines, the install steps and the third-party licence text. Every agent is
  opt-in: the `nsls2-agents` plugin creates only the agents a user names in its
  options. No script
  validates an agent; the change advisory board reviews every change, so read
  the rules in the README before editing one. Every shared agent has only the
  keys `description`, `mode`, `color` and `permissions`, sets `mode: subagent`
  and no `model`, starts `execute`, `subagent` and `opencode_*` with a deny of
  `*` (OpenCode allows any action that no rule denies) and `edit` and `shell`
  with a deny or an ask, has no wildcard in the shell patterns except a final
  `*` after a space, allows only exact read-only `git` and `gh` commands
  (arguments ask), follows a rule ending in `*` with denies for `>`, `<`, `$`, a
  backtick, `;`, `&` and `|`, and denies the credential locations for `read` and
  `external_directory`. A user can change `mode` and `model` for themselves in
  their own `opencode.json`, because the `nsls2-agents` plugin creates the
  shared agents underneath all configuration; never publish them to
  `/etc/opencode/agents`, which wins over everything. Keep personal paths out.
  Adapted work names its
  source, commit and licence in a frontmatter comment.
- **Naming:** the directory name equals the frontmatter `name` (1-64 characters,
  `^[a-z0-9]+(-[a-z0-9]+)*$`) and the `description` is 1-1024 characters. Name
  beamline skills `nsls2-<beamline>-<topic>`. Run
  `python3 scripts/validate_skills.py` before committing; the same check runs
  in pre-commit and before every publish.
  After changing `scripts/validate_skills.py`, also run
  `python3 -m unittest discover -s tests`; pre-commit runs it too.
- **Scope:** portable best practices and single-beamline skills belong here.
  Instructions tied to one non-beamline repository belong in that repository's
  `AGENTS.md`; say so instead of adding them. The one accepted exception is
  `n2sndocs-writing` (authoring the shared NSLS-II docs site, needed from any
  repository); see the README Scope section.
- **Skill shape:** every skill ends with a Self-Improvement section. Use the
  `skill-creator` skill when creating one.
- **Publishing:** the deployment publishes `skills/`, `opencode/plugins/`, and
  the agent files of `opencode/agents/` into the `nsls2-agents`
  plugin's `agents/` folder (not to `/etc/opencode/agents`).
  Repository-root files such as this one are not deployed to hosts.
  Site-specific facts (internal hosts, endpoints, directory layout, attribute
  meanings) go in `_site/nsls2.md` and `_site/nsls2.env`, which the deployment
  renders beside the skills and which are not in this repository; a skill reads
  them as `../_site/...` (see the README). `_site/` is in the directory that
  holds the skills, and scripts resolve their own path through symbolic links
  before looking for it. Facts from public sources may stay in a skill.
  Structured data goes in `_site/<scope>.json`, which the skill validates
  itself; the deployment renders data only, never skill code, and a skill does
  not edit `/etc/opencode/AGENTS.md` (see README "Structured site data").
- **Scripts:** write them in Python; use a shell script only when one is really
  needed, and keep it short (no long bash). Run Python with `uv run --script`
  (the default, inline PEP 723 metadata) or with `pixi exec` when you need conda
  packages, with every version pinned. Do not rely on the system `python3`
  (3.6 on RHEL 8). A script that reads the site file, uses a token or calls a
  service uses the shared library `skills/_lib/n2sn_skills.py` and keeps its
  start-up light (see `skill-creator` and README "Scripts in skills").
- **No secrets:** this repository is public, and published skills and plugins
  can be read by anyone who can read the shared path. Never put credentials,
  tokens, private keys or access-control bypasses in any file, test, eval,
  commit message or pull request body. A plugin reads credentials from files
  or the environment and never logs them.
- **No site facts, anywhere:** the `_site/` rule above covers every file in
  the repository, not only skills: tests, fixtures, evals, examples, READMEs,
  commit messages and pull request bodies too. A new skill's tests and evals
  are part of the skill and follow the same rule (see "Tests, evals and
  examples hold no real data" in `skills/skill-creator/SKILL.md`); write them
  from invented data, not from what a real run returned. Do not copy values from
  `_site/`, a live service, a log or a host into the repository. Use made-up
  values instead: the documentation address ranges (`192.0.2.0/24`,
  `198.51.100.0/24`, `203.0.113.0/24`, `2001:db8::/32`), hosts under
  `example.nsls2.bnl.gov`, `xf00id1-ws1` style workstation names, `OU=Users`
  style directory names, and invented switch, building, account and group
  names. People in fixtures are invented (`Alice Example`,
  `alice@example.org`), never a real colleague or yourself, and IDs are
  obvious placeholders, never a real tenant, channel, proposal or meeting ID.
  The `check-site-facts` pre-commit hook
  (`scripts/check_site_facts.py`) refuses any host under `.bnl.gov` or
  `.bnl.local` that is not an example or on its allowlist and, where the
  deployed site files can be read (any NSLS-II host), every address, host,
  directory name, ID and device name they hold. Run it on an NSLS-II host
  before pushing: CI has no site files, so there it checks host names only.
  The script holds no site facts itself; never add one to it or to its tests.
  Fix a finding by changing the value, never by adding a real host to the
  allowlist or excluding a file; a public page or a deliberately
  public endpoint may go on the allowlist only with a comment saying why.
  Removing a fact in a later commit does not remove it from the history, so
  keep it out of every commit.
- **Secret scanning:** gitleaks runs in pre-commit and, over every commit of
  a pull request, in CI. `.gitleaks.toml` keeps all default rules and allows
  only the fake secrets that the masking tests of `satellite-read` need
  (`tests/test_satellite_read.py`, and only those values). Do not widen it:
  write test fixtures so that they do not look like secrets where you can, and
  never add a real one. A finding in an earlier commit of a pull request
  cannot be fixed by a later commit; the config is read at scan time, so it
  applies to the whole range.
- **Ownership:** [`CODEOWNERS`](CODEOWNERS) assigns reviewers. The DSSI change
  advisory board owns everything by default; a new beamline needs its
  `CODEOWNERS` line in the same pull request as its first skill.
- **Licence:** BSD 3-Clause (see [LICENSE](LICENSE)) unless a skill is derived
  from work under another licence; then keep the upstream licence and credit
  the source, as the `code-safety` skill does for its ALS source.

## AI disclosure

[AI_DISCLOSURE.md](AI_DISCLOSURE.md) describes how AI is used here. Update
`models-used` and `last-updated` when a new model materially contributes.
