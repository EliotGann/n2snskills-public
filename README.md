# N2SN Skills

AI instructions for NSLS2 specific tasks.

## Scope

This repo is for **portable, reusable best practices**: skills that apply
across many repos and contexts, not to a single project. A skill belongs here
if someone could install it and use it in any of their own repos.

Skills for a single beamline are also in scope. They are named
`nsls2-<beamline>-<topic>` (see [Adding New Skills](#adding-new-skills)).

One repository-specific skill is an accepted exception: `n2sndocs-writing`,
for authoring the shared NSLS-II documentation site (`NSLS2/n2sndocs`). Staff
start documentation work from any repository, where n2sndocs' own `AGENTS.md`
is not loaded, so the skill has to be available site-wide. It points to that
repository's `AGENTS.md` and `CONTRIBUTING.md` for the detailed rules rather
than copying them. A further exception needs the same approval, in the pull
request that adds it.

The repository also holds a small number of **OpenCode 2 plugins** in
[`opencode/plugins/`](opencode/plugins/), for behaviour that a skill cannot
provide, such as sending a credential that changes while a session runs. They
are code that runs inside every OpenCode 2 process, so they follow stricter
rules, listed in [`opencode/plugins/README.md`](opencode/plugins/README.md) and
reviewed by the change advisory board: inert unless the launcher or the user's
own configuration asks for them (`nsls2-agents` creates the shared agents below
only when a user names them), no dependencies, no connections or programs, no
secrets.

The repository also holds shared **OpenCode 2 agents** in
[`opencode/agents/`](opencode/agents/): subagents such as a read-only change
reviewer (`code-critic`), a talk planner (`presentation-plan`) and a docs writer.
They are published into the `nsls2-agents` plugin, so that each user can still
change their mode and model. Every agent is opt-in: the plugin creates only the
agents a user names in its options. An agent carries
shell and edit permissions for everyone who loads it, so it follows the
guidelines in
[`opencode/agents/README.md`](opencode/agents/README.md) (`mode: subagent`, no
model, least-privilege permissions, no personal paths) and the change advisory
board reviews every change.

A skill does **not** belong here if it only makes sense inside one specific
repo (for example, instructions tied to that repo's file layout, build
commands, or deployment config). Those belong in that repo itself, typically
in its `AGENTS.md` or docs. If you're asked to add a repo-specific skill here,
say so and point the user to put it in the relevant repo instead.

## Available Skills

Each skill has its own directory under [`skills/`](skills/), holding a
`SKILL.md`. The `description` at the top of that file says what the skill does
and when an agent uses it. Directories whose names start with `_` (`_lib`,
`_site`) are shared files, not skills.

## Available Agents

Listed with their rules in
[`opencode/agents/README.md`](opencode/agents/README.md):
`code-critic`, `presentation-plan` and `docs-writer`. None exists until you
name it in the `nsls2-agents` plugin's options in your own `opencode.json`. Each
is a subagent any agent can start; to switch to one yourself, set `"mode": "all"`
for it there (see that file).

## Usage

- **Install** using one of the methods below so OpenCode, GitHub Copilot CLI,
  Codex CLI or Claude Code discovers the skills
- **Copy-paste** the contents of a SKILL.md file directly into your AI prompt
  for one-time use

This repo is **private (INTERNAL)**: cloning or installing requires NSLS2
GitHub org access. The CLIs auto-discover skills from their supported
locations below; no `opencode.json` changes are needed.

## Install locally

Choose a personal skills directory for the CLI you use. Each directory
contains one subdirectory per skill, with its `SKILL.md` and supporting files.

| CLI | Personal skills directory | Also reads |
| --- | --- | --- |
| OpenCode | `~/.config/opencode/skills` | `~/.claude/skills`, `~/.agents/skills` |
| GitHub Copilot CLI | `~/.copilot/skills` | `~/.agents/skills` |
| Codex CLI | `~/.agents/skills` | |
| Claude Code | `~/.claude/skills` | |

For OpenCode, Copilot and Codex together, a single install in
`~/.agents/skills` is sufficient. For Claude Code as well, also link the
skills into `~/.claude/skills`. Avoid installing duplicate copies into
multiple locations read by the same CLI.

### Option 1: Symlink (no dependencies)

Clone the repo, then from the repo root select a destination from the table
and symlink every skill into it. For example, for Copilot, Codex and OpenCode:

```bash
skills_dir="$HOME/.agents/skills"
if [ -L "$skills_dir" ]; then
  echo "$skills_dir is a symlink to $(readlink "$skills_dir"); replace it with a real directory first" >&2
else
  mkdir -p "$skills_dir"
  for d in "$PWD"/skills/*/; do
    ln -sfn "$d" "$skills_dir/$(basename "$d")"
  done
fi
```

The guard matters because a symlinked skills directory (for example one that
points at a shared install) would make the loop write through it into the
shared tree, or fail on a read-only one.

For Claude Code, run the same block with
`skills_dir="$HOME/.claude/skills"` instead. For OpenCode-only or
Copilot-only installations, use the corresponding personal directory in
the table. Keep the clone in place: the links refer to it. Updating the
checkout updates existing linked skills; re-run the block to link new ones.
Check existing destinations before running: `ln -sfn` replaces matching
files or symlinks.

### Option 2: openskills (managed install/update)

[openskills](https://github.com/numman-ali/openskills) installs into
`~/.claude/skills`, which Claude Code and OpenCode read directly. This repo
is private, so use the SSH git URL (openskills' documented form for private
repos):

```bash
npx openskills install git@github.com:NSLS2/n2snskills.git --global
npx openskills update
```

For Copilot and Codex, link the installed skills into `~/.agents/skills`:

```bash
mkdir -p "$HOME/.agents/skills"
for d in "$HOME"/.claude/skills/*/; do
  [ -f "$d/SKILL.md" ] || continue
  ln -sfn "$d" "$HOME/.agents/skills/$(basename "$d")"
done
```

This links all skills installed in `~/.claude/skills`; re-run it after
installing additional skills. Matching files or symlinks are replaced.
Choose this method or the clone-based method, not both for the same skill.
Do **not** use `--universal`: it targets `.agent/skills` (singular), not
the `.agents/skills` directory used for native discovery here.

### Verify discovery

Start a new CLI session after installation. In Copilot, use `/skills list`
(or `/skills reload` in an existing session); in Codex, use `/skills`; in
Claude Code, type `/` to find the skills. In OpenCode, ask which skills are
available.

See the official documentation for
[OpenCode](https://opencode.ai/docs/skills),
[Copilot CLI](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-skills),
[Codex](https://developers.openai.com/codex/skills) and
[Claude Code](https://code.claude.com/docs/en/skills).

## Install to a shared path

Publish `skills/` once to a shared directory that many hosts read, so each host
does not need its own clone. Any process that makes the shared directory an
exact copy of `skills/` works, for example `rsync -r --delete` from a validated
checkout, with `scripts/validate_skills.py` run first and the site files (see
[Site-specific facts](#site-specific-facts-_site)) kept out of the sync.

- The published directory is an exact copy of `skills/`: new and changed skills
  are copied, and skills that no longer exist in the repository are removed.
  Do not publish anything else into it.
- Point the personal skills directories in the table above at it. For
  example, if those directories do not already exist:

  ```bash
  # Replace /path/to/shared/skills with the published directory.
  mkdir -p "$HOME/.agents" "$HOME/.claude"
  ln -s /path/to/shared/skills "$HOME/.agents/skills"
  ln -s /path/to/shared/skills "$HOME/.claude/skills"
  ```

  These two links cover all four CLIs. If a directory already contains
  other skills, link each skill from the shared directory into it instead, as
  in Option 1. Do not replace an existing skills directory wholesale.

### Root-installed skills (Linux)

An administrator can publish a root-owned, user-readable tree, such as
`/path/to/shared/skills`, and expose it to each CLI as follows. Root ownership
does not by itself make a directory discoverable; do not install into
`/root/.claude/skills` or `/root/.agents/skills` for ordinary users.

| CLI | System-wide path or configuration |
| --- | --- |
| OpenCode | `/etc/opencode/skills`, explicitly loaded by the managed configuration shown below; alternatively use `OPENCODE_CONFIG_DIR=/etc/opencode` or a personal discovery link. |
| GitHub Copilot CLI | No system-wide skill directory is documented. Link `~/.copilot/skills` or `~/.agents/skills` to the root-owned shared tree. |
| Codex CLI | `/etc/codex/skills` is the native administrator skills directory. |
| Claude Code | `/etc/claude-code/.claude/skills` is the enterprise skills directory on Linux. |

Each skills directory must contain `<name>/SKILL.md` and the skill's
supporting files, just like the personal installation. Administrators can
link the system-wide skills directories to the shared tree instead of
maintaining separate copies. For Copilot, create the personal link for each
user; a root-owned `/etc/copilot/skills` is not a documented discovery path.

OpenCode's `/etc/opencode/opencode.json` is a managed **configuration**
location; do not assume that placing skills beside it automatically enables
their discovery. A managed configuration can explicitly load the directory:

```json
{
  "skills": {
    "paths": ["/etc/opencode/skills"]
  }
}
```

Alternatively, `OPENCODE_CONFIG_DIR` selects that directory as an additional
configuration directory, including skills.
See [OpenCode configuration](https://opencode.ai/docs/config/) and
[Claude Code managed settings](https://code.claude.com/docs/en/managed-settings)
for configuration-directory details.

Keep the published tree and its parent directories readable/traversable by
users, but writable only by administrators. Users should run the CLIs as
themselves, not as root. Skill availability is not policy enforcement:
the agent still decides when to load a skill.

## Naming

Skills are flat under `skills/` (agents only look one level deep), so the name
says who a skill is for:

| Name | For |
| --- | --- |
| `nsls2-smi-*`, `nsls2-chx-*`, ... | one beamline (`nsls2-<beamline>-<topic>`) |
| `nsls2-accelerator-*` | the accelerator |
| anything else | facility-wide |

### Site-specific facts (`_site/`)

Keep facts that are specific to one deployment out of skills: internal
hostnames and endpoints, directory layout, and attribute meanings. Put them in a
`_site/` directory in the same directory as the skills, which the deployment
renders when it publishes. It is not in this repository (`skills/_site/` is
gitignored, so a local copy for testing is never committed).

- `_site/nsls2.md` holds prose for people and agents; `_site/nsls2.env` holds
  data for scripts, one `KEY=value` per line. Structured data that does not fit
  a `KEY=value` line goes in `_site/<scope>.json` (see
  [Structured site data](#structured-site-data)).
- A skill refers to them relative to its own directory (`../_site/nsls2.md`),
  never by an absolute path: the same tree can be reached through different
  directories (system links, a sandbox's bind mounts, or a personal skills
  directory).
- `_site/` is in the directory that physically holds the skills. A script
  resolves its own path through symbolic links (`cd -P`, or `Path.resolve()` in
  Python) before looking for it, so a link into a checkout or a published tree
  still finds it.
- Scripts read the `.env` file as data and never `source` it. They check every
  value against a pattern, for example an allowlist of host suffixes so a bearer
  token cannot be sent to another host, and stop with a clear message if the
  file is missing or malformed. They never guess a value.
- Neither file holds secrets.
- SMI workstation context, a source catalog and diagnostic mappings share
  `_site/smi.json`. The offline lookup returns reviewed signals for the
  requested endstation and reports omissions. Concrete identities, paths and
  service bindings remain Ansible-owned.
- The publish step must not delete or overwrite `_site/` when it syncs
  `skills/`.
- A directory whose name starts with `_` is not a skill; the CLIs ignore it
  because it has no `SKILL.md`, and `scripts/validate_skills.py` skips it.

Facts from public sources (for example the public BNL department-code list or
an upstream API's documentation) may stay in a skill. Public does not cover
internal hosts, endpoints or the layout of the internal directory.

The same holds for tests, evals and examples: use made-up values, such as the
documentation address ranges (`192.0.2.0/24`, `198.51.100.0/24`,
`2001:db8::/32`) and hosts under `example.nsls2.bnl.gov`. The `check-site-facts`
pre-commit hook (`scripts/check_site_facts.py`) refuses any host under
`.bnl.gov` or `.bnl.local` that is not an example or on its allowlist. Where the
deployed site files can be read (`skills/_site/` in the checkout, or
`/etc/opencode/skills/_site/` on an NSLS-II host) it also refuses every address
inside a range they name and every host, directory name, ID and device name they
hold; without them (in CI) that part is skipped.

### Structured site data

A skill that needs more than `KEY=value` pairs (for example a beamline's list of
services or paths) keeps the **code and the schema in this repository** and
asks the deployment for **data only**. The rules:

- **Format.** One file `_site/<scope>.json`, where `<scope>` is `nsls2` or a
  beamline "tla" or endstation name (`_site/smi.json`). It is a UTF-8 JSON
  object with an integer `schema_version`, holds no secrets and is small. Keep
  it plain data: no commands, no code and no templates.
- **The skill owns the schema.** The skill documents the keys in its own
  references and validates the file every time it reads it: duplicate keys, an
  unknown `schema_version`, wrong types and values that fail a pattern or
  allowlist are rejected, as for `nsls2.env`. If the file is missing or
  invalid, the skill says exactly what is wrong and carries on with what it can
  do without it. The deployment does not validate it, so a skill never relies on
  a check made elsewhere.
- **The deployment only renders data.** The data lives in Ansible variables and
  is rendered to `_site/` by `deploy_skills.yml`. A skill's pull request lists
  the file name, the keys and a synthetic example, and asks for that data to be
  added. It never needs scripts, validators, tests, pixi or pre-commit changes,
  or edits to roles that run on every host (`base`, `compliance`) in the
  Ansible repository, and a skill must never be able to make a baseline run
  fail.
- **Host-specific facts are found at run time.** `_site/` is one tree shared
  by every host, so it cannot carry a value per host. A skill works out the
  host name, the account, home directories and similar facts itself when it
  runs (for example with `socket.gethostname()` and `pwd`), and uses `_site/`
  for what is the same everywhere.
- **One copy of the code.** A skill's scripts, schema and tests live only in
  this repository. Do not add generated, vendored or "synced" copies to another
  repository: they drift apart and each needs its own review.
- **No edits to the facility instructions.** A skill is selected by its
  `description`; it does not add text to `/etc/opencode/AGENTS.md`, which DSSI
  manages for every user and every session. If a beamline wants default
  context for one account or one project, put it in that account's or
  project's own `AGENTS.md`. Any host-level mechanism is a DSSI decision made
  outside the skill's pull request.
- **Keep pull requests reviewable.** Send a new skill's core (`SKILL.md`,
  scripts, tests) first and large reference material, such as a generated
  knowledge base, in later pull requests, so each can be read in full.

The Ansible repository has no generic step for these files yet. Until it does,
adding one is a small, data-only change there made with the DSSI deployment
owners; do not work around it by putting deployment logic in the skill.

### Scripts in skills

Write scripts in Python. Use a shell script only when one is really needed, and
keep it short.

- **Python by default.** Argument parsing, JSON, API calls, loops, error
  handling and anything else with real logic is Python. A shell script is for a
  few lines of glue, such as running one command with a fixed environment. Do
  not write long bash: no hand-written option parsing, no JSON or TOML handling
  in `sed` or `awk`, no nested conditionals and no parallel arrays standing in
  for a data structure. A shell script that grows past about 30 lines, or that
  needs any of these, is rewritten in Python.
- **Run Python with `uv` or with pixi.** Do not depend on the system `python3`:
  it is 3.6 on RHEL 8, 3.9 on RHEL 9 and 3.12 on RHEL 10. The `base` role
  installs both tools on every managed host (`uv` from an RPM where the
  repositories have one and from a pinned release otherwise, as for
  `n2c-token`). Use `uv` unless you need conda packages.

**`uv run --script`: the default.** One file, no wrapper. The script starts with
a shebang and inline metadata (PEP 723), is made executable and is run directly:

```python
#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []   # standard library only; otherwise "<package>==<tested version>"
# ///
```

Set `requires-python` to the oldest Python you tested. `uv` picks a Python that
satisfies it, and downloads one on the first run when the host has none.
`skills/satellite-read/scripts/satellite_read.py` is an example. Pin every
dependency with `==`.

**`pixi exec`: when you need conda packages.** Use it for packages that are
hard to install from PyPI, such as OpenCV or other compiled libraries. A short
wrapper such as `skills/image-enhancer/scripts/image-enhance` ends with:

```bash
exec pixi exec --quiet \
  -s "python=3.13" -s "pillow==13.0.0" -s "opencv==5.0.0" \
  -- python "$here/enhance.py" "$@"
```

Pin every package to the version the skill was tested with, including the ones
the Python script imports. For one-off use,
`pixi exec -s python=3.12 -s <package> python script.py` is enough.

For both:

- **Pin versions** and do not use `pip`, user site-packages or a `venv` made by
  hand.
- **Do not fall back.** If `uv` or `pixi` is missing or the download fails, print
  what failed and exit non-zero; never switch to whatever `python3` is
  installed.
- **Expect a slow first run.** The first run on a host downloads packages (and
  a Python for `uv` where needed), so the host needs outbound access. A skill
  does not set `UV_CACHE_DIR`, `PIXI_CACHE_DIR` or the other `PIXI_CACHE_*`
  variables: where they point is the user's or the site's choice. pixi keeps
  some caches on the host's local disk when `$HOME` is on NFS; to silence its
  warning that it moved a cache, a user can set `PIXI_CACHE_REPODATA_DIR` and
  `PIXI_CACHE_EXEC_ENVIRONMENTS_DIR` to node-local directories.
- **The shared library.** `skills/_lib/n2sn_skills.py` holds what every script
  that talks to a service needs: the site file reader, the token, an HTTP client
  and time parsing (see its docstring). The deployment publishes it with the
  skills (a directory whose name starts with `_` is not a skill), so a script
  imports it from `../../_lib` relative to itself, found the same way as
  `_site`. A skill copied elsewhere on its own needs `_lib` beside it as it
  needs `_site`. Change the library in its own commit, with tests, and keep what
  a function already does: every script uses it.
- **Keep scripts fast.** Use the library's client (one connection, compressed
  answers), make only the requests a command needs, and import heavy modules
  (`asyncio`, `zoneinfo`, `websockets`) only in the command that uses them. A
  test checks that `--help` loads none of them. The `skill-creator` skill lists
  the rules.
- **Existing scripts** that do not follow these rules are brought into line
  the next time they change substantially, not in a separate sweep. The scripts
  that predate the library (`satellite-read`, `neteng-nedi`,
  `archiver-appliance`, `epics-pv-live`, `bnl-ldap`) still carry their own copy
  of the site file and token code.

## Testing

Clone the repo and link it into your skills directory with
[Option 1](#option-1-symlink-no-dependencies), for example:

```bash
git clone git@github.com:NSLS2/n2snskills.git ~/Projects/n2snskills
cd ~/Projects/n2snskills   # then run the Option 1 block with your skills_dir
```

Skills that need site facts look for `_site` in the directory that holds the
skills, which for a checkout is `skills/`. Get the rendered site files from your
deployment and copy them there; the folder is gitignored:

```bash
mkdir -p skills/_site
cp /path/to/deployed/skills/_site/nsls2.md /path/to/deployed/skills/_site/nsls2.env \
   skills/_site/
```

Run the Option 1 block afterwards: it links every directory under `skills/`
into `$skills_dir`, including `_site`, so the CLI's own reads of `../_site/...`
from a linked skill find it too. A `_site` directory has no `SKILL.md`, so the CLIs
ignore it as a skill. A managed copy of the same skills elsewhere has the same
names, so check the "Base directory" the skill tool prints to see which copy
loaded.

## Ownership and review

The DSSI change advisory board (`@nsls2/dssi-change-advisory-board`) owns this
repository by default through [`CODEOWNERS`](CODEOWNERS), including the
scripts, workflows and top-level files. Skills for a single beamline
(`skills/nsls2-<beamline>-*/`) are delegated to that beamline's GitHub team,
so its lead scientists approve changes to their own skills.

SMI skills list `@EliotGann` and the board as code owners. GitHub requires the
individual to have repository Write access. An organisation name alone is not
a code owner; a team would need a specific, eligible `@org/team` identity.

Everything merged to `main` is published to every NSLS-II host, so review is
change control. The board also owns `opencode/` (plugins and agents): a plugin runs
inside every OpenCode 2 process and an agent holds shell and edit permissions,
so every change to either is reviewed by the board.

- Open a pull request; do not push to `main`.
- To add a beamline, name its skills `nsls2-<beamline>-<topic>`, make sure its
  team has Write access to the repository, and add its `CODEOWNERS` line in the
  same pull request as its first skill. The board approves that pull request.
- Never put credentials, tokens or private keys in a skill: published skills
  are readable by anyone who can read the shared path.

An organisation admin must protect `main`: require a pull request and Code
Owner review, and block direct and force pushes. These settings are not part
of this repository's files.

## Development

### SMI diagnostic mappings

The [SMI skill](skills/nsls2-smi-knowledge/SKILL.md) includes an offline
reader for [site-owned diagnostic mappings](skills/nsls2-smi-knowledge/references/site-data.md).
The full scientific graph and source evidence remain in the upstream knowledge
project. Run the synthetic lookup tests without site data or network access:

```bash
uv run --no-project --python 3.11 -- python -m unittest discover -s tests -p 'test_smi_site_lookup.py'
```

Pre-commit runs these checks when SMI skill files or tests change.

### Repository lint

Linting uses [pre-commit](https://pre-commit.com) with tool versions pinned
through [pixi](https://pixi.sh) (`pixi.toml` and the committed `pixi.lock`).
The same hooks run in CI on every pull request.

```bash
# One-time per clone: install the dev environment and activate the hooks
pixi install -e dev
pixi run -e dev pre-commit install

# Lint specific files, or everything
pixi run -e dev lint-files <files>
pixi run -e dev lint
```

## Adding New Skills

Before adding a skill, confirm it's in scope (see [Scope](#scope)): portable
best practices or a single beamline's skills, not repo-specific instructions.

1. Create a folder directly under `skills/` with a `SKILL.md` file. Agents only
   look one level deep, so never nest skills. The folder name must equal the
   frontmatter `name` (1-64 lowercase letters, digits and single hyphens), and
   the `description` must be 1-1024 characters. Run
   `scripts/validate_skills.py` to check.
2. Name beamline skills `nsls2-<beamline>-<topic>`, for example
   `nsls2-smi-saxs-reduction`.
3. Include a Self-Improvement section at the end of the skill, ending with the
   "Proposing the change" paragraph (copy it word for word from
   `skill-creator`; it is repeated in every skill on purpose): the
   installed copy of a skill is read-only, so the agent proposes the change and
   encourages a pull request to this repository instead of editing the copy.
4. If the skill needs site data, follow
   [Structured site data](#structured-site-data); if it has scripts, follow
   [Scripts in skills](#scripts-in-skills).
5. Test it locally (see [Testing](#testing)).

Use the `skill-creator` skill (included in this repo) when creating new skills.

## AI use and licence

See [AI_DISCLOSURE.md](AI_DISCLOSURE.md) for how AI tools are used in this
repository. The repository is released under the BSD 3-Clause licence (see
[LICENSE](LICENSE)); a skill derived from work under another licence keeps
that licence and credits its source.
