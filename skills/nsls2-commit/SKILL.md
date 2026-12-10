---
name: nsls2-commit
description: >
  How an AI agent stages and commits in NSLS-II repositories, and the
  commit message format. Conventional Commits with a mandatory
  Assisted-by trailer, per the NSLS-II AI Coding Assistant Policy. The
  agent may commit UNSIGNED on a feature branch or worktree and may fetch
  remote-tracking refs with the read-only token, but never signs, pushes,
  pulls, merges or tags; after committing it gives the
  user the command to sign, if they have commit.gpgsign enabled. It also
  covers pull requests: the agent never opens one, it writes the body from
  the repository's template and hands over the gh pr create command. Use
  before ANY git add, git commit, git rm, git mv or other change to git
  state, and whenever the user says "commit", "write a commit", "commit
  message", "stage this", "sign the commits", "open a PR", "pull request",
  "PR command", "fetch" or "/nsls2-commit". Supersedes caveman-commit for NSLS-II
  repos.
---

# NSLS-II commits

This skill is the single source of truth for how an agent stages and
commits. A repository's own `AGENTS.md` may be **stricter** (for example
"never commit"); if it is, follow it and only stage.

**Paths in the commands below.** `<repo-path>` stands for the absolute path of
the repository or worktree, wherever the user keeps it (read it with
`git rev-parse --show-toplevel`). Not everyone uses a `~/Projects` directory,
so never assume one: write the real path into every command you hand over,
with no placeholder left in it.

## What the agent may and may not do

The agent has **no signing key and no SSH credentials**. The GitHub tokens in
the sandbox, the `GH_TOKEN_*` variables and the read-only GitHub App token file
(`github-token`), are **read-only by design**: they cannot push and must never be
used to try.

**The one exception** is a beamline's profile collection in a `bla`
beamline-agent session, where the host mints a short-lived push token for
that single repository. There, and only when its guard passes, follow the
`profile-collection-change` skill, which says what it replaces in the rules
below. Nowhere else may an agent push.

Allowed:

- Read-only git: `status`, `diff`, `log`, `show`, `blame`, `ls-files`,
  `branch`, `remote -v`, `worktree list`.
- Staging: `git add`, `git rm`, `git mv`, `git restore`, `git stash`.
- Branches and worktrees: `git switch -c`,
  `git worktree add <path> -b <branch> <remote>/<default branch>`, where
  `<remote>` is `upstream` if the clone has one, otherwise `origin` (see
  "Where to commit").
- **Fetching remote-tracking refs** with the skill's `agent_fetch.py` (see
  "Fetching with the read-only token"): only `refs/remotes/<remote>/*` change,
  never a local branch, a tag, the index or the working tree.
- **Unsigned commits** on a feature branch or worktree:
  `git -c commit.gpgsign=false commit ...`.
- `git -c commit.gpgsign=false commit --amend` on **its own** unsigned
  commits that have not been pushed.

Forbidden:

- Signing anything (`-S`, `--gpg-sign`, `commit.gpgsign=true`), or adding
  `Signed-off-by` or any other certification trailer.
- `git push`, `git pull`, `git merge`, `git tag`, and any fetch other than
  `agent_fetch.py` (a plain `git fetch`, a credential helper on the command
  line, a token in a URL or in git config).
- Merge commits, `rebase`, `cherry-pick`, `revert`, `reset --hard`, or any
  other history rewrite (except amending its own unpushed commit).
- `--no-verify` or skipping pre-commit hooks (`SKIP=...`).
- Changing git config (`git config ...`, editing `~/.gitconfig`).
- Committing on `main`, `master` or another default branch.
- Any `gh` or GitHub API command that writes: `gh pr create` (also with
  `--dry-run`, which can push), `gh pr edit`, `gh pr merge`, `gh pr comment`,
  `gh pr review`, `gh pr ready`, `gh pr close`, `gh issue create`, `gh api`
  with a method other than GET. The agent hands these over as a command for the
  user to run, like the git commands (see "Opening a pull request"). It may
  make read-only lookups with the read-only token, as the `github-pat` skill
  describes.

## Fetching with the read-only token

A clone whose remote-tracking refs are old gives a stale base for a new
branch or worktree, a wrong guess of what was pushed, and a pull request that
conflicts. The agent may bring them up to date itself, with the script in this
skill and nothing else:

```bash
<skill base directory>/scripts/agent_fetch.py <repo-path> <remote>
```

It fetches `https://github.com/<owner>/<repo>.git`, taken from the remote's
fetch URL, into `refs/remotes/<remote>/*`, over HTTPS (the sandbox has no SSH)
with the read-only GitHub App token file (see the `github-pat` skill), removes
the refs of branches deleted on GitHub, and prints what moved. It writes
nothing else: no local branch, tag, index, working tree or `FETCH_HEAD`. If the
remote pushes to a different repository, it says so: its refs then describe
the fetch repository, not what was pushed.

The token is read-only but still opens every private repository it can read,
so the script keeps it to a verified `https://github.com`. It refuses a remote
that is not on github.com and a clone whose git config (local, worktree or
included) has any setting that could change where or how it connects
(`http.*`, `url.*`, `credential.*`, `protocol.*`, includes, core proxy,
askpass or ssh commands). It reads no system or global git config, rebuilds
the environment from a short list (no `GIT_*`, TLS or CA variable, no tracing,
a home directory that does not exist, so no `.netrc`), keeps TLS verification
on and allows https only. Its own credential helper answers only a request for
`https://github.com`, so a redirect to another host or a proxy that asks for
credentials gets nothing; a proxy is only a tunnel, because TLS runs to
github.com. Hooks, automatic maintenance, submodule recursion and prompts are
off, no cookie file is read or written, and the token goes to git on a pipe,
never on a command line, in a URL, in git config or in the output. Refusals
name only the kind of setting, and URLs with credentials in git's messages are
redacted.

- **Use the script, never a hand-written fetch.** Not `git fetch origin` (SSH,
  and the remote's own settings), not a credential helper typed on the command
  line, not a token in a URL, not `git config`.
- **Only in a repository the user works in.** Do not fetch in a repository
  downloaded for inspection: the script checks the settings that matter for
  the token, not everything a hostile clone could hold.
- **Fetch only.** After fetching, the agent may use the refs as a base
  (`git worktree add <path> -b <branch> upstream/main`), compare
  (`git log upstream/main..HEAD`) and check what was pushed. It never merges or
  rebases onto them: bringing the user's branch up to date is a command for the
  user, like a push.
- **If it fails** (exit 1: no token file, an expired token, a repository the
  App is not installed on, which answers like a missing one; exit 2: refused
  before the network fetch), say so and give the user the plain fetch the
  script prints, or `git -C <repo-path> fetch <remote>` when it prints none (an
  unknown remote or a path that is not a repository), to run on the host. Say
  that the refs may be stale; do not present them as current. Do not try
  another token or another way to fetch.

## Where to commit

- Before creating a branch or worktree for the task, fetch the remote it is
  based on (see "Fetching with the read-only token"), so the base is current.
- Commit only on a feature branch or in a worktree created for the task.
  Never on the default branch, and never on a branch someone else is
  working on unless the user asks.
- If the work is on the default branch (for example a docs repo the user
  keeps on `main`), **stage only** and give the commit command instead
  (see "Staging only").
- Before the first commit of a session, note the full SHA of the commit the
  branch is on (`git -C <repo-path> rev-parse HEAD`): the
  **REVIEW_BASE** the user needs to see this session's changes (see "After
  committing: review the changes").
- Before committing, run the repository's pre-commit hooks on the changed
  files and fix failures; never bypass them.
- Commit only what the task changed. If the user has other uncommitted
  work in the tree, commit with an explicit pathspec so it stays
  uncommitted. Never include the user's other staged or unstaged changes
  without asking. A pathspec commit takes the **whole working-tree state**
  of each named file, so first check that `git diff HEAD -- <paths>` shows
  only the agent's changes; if the user has edits in the same files, stop
  and ask what to do:

  ```bash
  git -C <repo-path> -c commit.gpgsign=false commit \
      -m "type(scope): summary" \
      -m "Assisted-by: opencode:<model>" \
      -- path/one path/two
  ```

  The pathspec goes **after** every `-m`; `--` before an `-m` turns the
  `-m` itself into a pathspec.

## Is commit signing configured?

Hand over signing commands only if the user signs their commits. Before the
first hand-over of a session, check the repository's effective setting (with
`-C`, so repository-local and `includeIf` settings count):

```bash
git -C <repo-path> config --type=bool --get commit.gpgsign
```

- Prints `true`: **signing is on**. Follow every section below as written.
- Anything else (`false`, or nothing because it is unset): **signing is
  off**. Give no signing step at all: no `sign-agent`, no signing rebase, no
  `-S`, and no root-history amend. Do not remark on it.

Either way the agent itself still commits with `git -c commit.gpgsign=false
commit`; with signing off the flag changes nothing. Never change the setting.

With signing off the hand-over has two steps, review and push:

```bash
# 1. review
git -C <repo-path> diff --stat <REVIEW_BASE> <branch> --
git -C <repo-path> diff <REVIEW_BASE> <branch> --

# 2. push
git -C <repo-path> push origin <branch>
```

REVIEW_BASE, the root-history empty tree, the `--` after the branch and the
push checks are the same as with signing on (see the sections below). Nothing
is rewritten, so there is no `&&` between the steps, no stash around a
signing step, and no `--force-with-lease` because of signing. Without a safe
remote give step 1 only and ask which remote to use. A range that holds
commits that are not the agent's needs no special care for signing, but the
review still uses `git show` for each of the agent's commits instead of a
range diff. For "Staging only", see that section.

## After committing: review the changes

This section and the next one describe the hand-over with **signing on**;
for signing off see "Is commit signing configured?".

The user wants to read what the agent changed before signing it. After every
unsigned commit, hand over **one code block with three numbered steps, always
in this order**: review, then sign, then push. Fill in **REVIEW_BASE** as a
full 40-character SHA, and BASE as described under "After committing: the
signing command":

```bash
# 1. review
git -C <repo-path> diff --stat <REVIEW_BASE> <branch> --
git -C <repo-path> diff <REVIEW_BASE> <branch> --

# 2. sign (the push below runs only if this succeeds)
git -C <repo-path> sign-agent <BASE> &&

# 3. push
git -C <repo-path> push origin <branch>
```

End both review commands with `--` after the branch. Without it git stops with
"both revision and filename" when the branch has the same name as a path in the
working tree (a branch `docs` next to a `docs/` folder), and the user sees no
diff.

**No safe remote.** If `origin` does not exist, or any of its push URLs is not
the user's fork (checked as in "After signing: the push command"), do not give
step 3 and do not end step 2 with `&&`: hand over steps 1 and 2 only, and ask
the user which remote to push to. A push command that cannot be run safely, or
a dangling `&&`, is worse than none.

Never put the signing or push commands before the review commands. **Always
end step 2 with `&&`**, so the push runs only if signing succeeded: pasted as
a block the lines run one after another, and without the `&&` the push would
still run after `sign-agent` returned 1 because the user answered no, and
would publish unsigned commits. This holds for every variant of step 2 below.

The variants go inside their own step: the plain rebase commands replace
`sign-agent` in step 2 when the user has no alias (end whichever one is used
with `&&`), and `--force-with-lease=<branch>:<SHA>` replaces the plain push in
step 3 when the branch was pushed before (see "After signing: the push
command"). When the
user's own uncommitted work has to be set aside, restore it only when no
rebase is left open, and make the push depend on both the signing and the
restore, so a successful `stash pop` cannot hide a failed signing:

```bash
# 2. sign (your work is set aside and restored once no rebase is open; push only if all worked)
git -C <repo-path> stash push &&
{ git -C <repo-path> sign-agent <BASE>; rc=$?
  if ( cd <repo-path> && { [ -d "$(git rev-parse --git-path rebase-merge)" ] || [ -d "$(git rev-parse --git-path rebase-apply)" ]; } ); then
    echo "A rebase is still open: your work stays in the stash. Finish or abort the rebase, then run: git -C <repo-path> stash pop --index" >&2; false
  else git -C <repo-path> stash pop --index && [ "$rc" -eq 0 ]; fi; } &&

# 3. push
git -C <repo-path> push origin <branch>
```

A signing step can stop with a rebase still open (a conflict, or a signer that
fails during `rebase --exec`). Restoring the stash then would put the user's
unrelated staged work inside that unfinished rebase, where a later `git commit
--amend` or `rebase --continue` can include it. So the block leaves the stash
intact, withholds the push and tells the user to finish or abort the rebase and
restore it themselves. An empty `rebase-merge` directory left behind on NFS
(see below) has the same effect; `rmdir` it first.

- **REVIEW_BASE** is the commit the branch was on before the agent's first
  commit of this session (noted under "Where to commit"). If it was not noted,
  it is `git rev-parse <first>^`. Never use `HEAD~N`: it moves with every new
  commit and means something else after a rebase.
- Name the **branch**, not the agent's tip SHA, as the end of the range.
  Signing rewrites the agent's commits, so the old tip SHA is no longer on the
  branch, while the branch name shows the same changes before and after
  signing.
- REVIEW_BASE differs from the signing BASE when the branch already holds
  commits from an earlier session: the diff then shows only this session's
  changes.
- **Root history** (the agent's first commit has no parent): use git's empty
  tree as the start, `4b825dc642cb6eb9a060e54bf8d69288fbee4904`, in place of
  REVIEW_BASE (still ending both commands with `--`).
- **A commit that is not the agent's inside the range** (see below) would be
  part of a range diff. In step 1 give `git -C <repo-path> show --stat
  <SHA> --` and `git -C <repo-path> show <SHA> --` for each of the
  agent's commits instead, with full SHAs; they are valid until the commits are
  signed.
  Do not give a range-wide signing command then; say what is in the range and
  ask the user how to proceed, as below.
- This is for reading the changes, not a verification step: the rule below
  against adding a `git log` check to the signing commands still applies.

## After committing: the signing command

Skip this whole section when signing is off (see "Is commit signing
configured?").

The user signs and pushes. This section is step 2 of the hand-over in "After
committing: review the changes", which comes after the review step and before
the push. Tell the user how to sign the agent's commits, with the real **BASE**
filled in: the commit just before the agent's first commit on this branch
(`git rev-parse <first>^`).
Always give an explicit BASE, and make sure it is an ancestor of `HEAD`. The
one exception is a root history (see below), where the agent's first commit
has no parent and so there is no BASE.
A rebase over `BASE..HEAD` rewrites and re-signs **every** commit in the
range, so before recommending any signing command list it:

```bash
git log --format='%h %an <%ae> %s' <BASE>..HEAD
```

If the range holds anything other than the agent's own unsigned commits (for
example a human commit, signed or not, between two agent commits, or a commit
by another author), do not give a range-wide rebase. Say what is in the
range and ask the user how to proceed.

### Exception: root history (no BASE)

In a newly initialized repository the agent's first commit is a root commit:
it has no parent, so `git rev-parse <first>^` fails and there is no BASE. The
`sign-agent` alias cannot help either (without a BASE it looks for an
upstream, `upstream/main` or `origin/main`, which a new repository does not
have), and a rebase over `BASE..HEAD` can never include the root commit. This
case is an exception to the mandatory BASE and to the alias hand-off below:
**do not give `sign-agent` or a BASE-based rebase.** It applies when the
agent's first commit on the branch is a root commit:

```bash
git -C <repo-path> rev-list --max-parents=0 HEAD
```

Before recommending anything, list the whole history and look for merges:

```bash
git -C <repo-path> --no-pager log --format='%h %an <%ae> %s' HEAD
git -C <repo-path> rev-list --merges HEAD
```

Then, with nothing staged and the tree otherwise clean:

- **One commit** (`HEAD` is the root): the user signs it by amending it.

  ```bash
  git -C <repo-path> commit --amend --no-edit -S
  ```

- **More commits**, when there is exactly one root, no merges, and every
  commit is one the agent made in this session and is still unsigned (see the
  signature-header check below): the user signs the whole chain.

  ```bash
  git -C <repo-path> rebase --root --no-ff -S
  ```

  `--no-ff` is needed here as well: without it `rebase --root` keeps every
  commit as it is and signs nothing.
- **Anything else** (a commit that is not the agent's, signed or not, a
  second root, or a merge): do not give a root rebase. `--root` rewrites and
  re-signs every commit, including a human's root commit. Say what the history
  holds and ask the user how to proceed.

These are step 2 of the hand-over, so end them with `&&` before the push like
every other step 2. These commands rewrite commits, so the user signs before
pushing; the push command is the same as for any branch (see "After signing:
the push command").

Signing needs a clean tree: `sign-agent` and a plain rebase both refuse to run
with uncommitted changes to tracked files. After committing, check what is
left:

```bash
git -C <repo-path> status --porcelain --untracked-files=no
```

If anything is listed (for example the user's own work left behind by a
pathspec commit), tell the user to put it aside before signing and restore it
afterwards, with `git stash push` before the signing command and
`git stash pop --index` after it. Never stash, restore or touch that work
yourself. Untracked files do not block signing.

Unless this is a root history (above), first check whether the user has the
`sign-agent` alias (the agent reads the same git config, but must never add
the alias itself):

```bash
git config --get alias.sign-agent
```

If it exists, step 2 is:

```bash
git -C <repo-path> sign-agent <BASE>
```

Otherwise step 2 is the plain commands:

```bash
# Interactive: review, drop or reword, then save to sign
git -C <repo-path> rebase -i --no-ff --gpg-sign <BASE>
# Or non-interactive
git -C <repo-path> rebase --exec 'git commit --amend --no-edit -S' <BASE>
```

Do not add a `git log` check to the commands you hand over: the user does not
want it. The `sign-agent` alias already lists each commit with its signature
status when it finishes, and the user checks signatures themselves before
pushing.

`--no-ff` makes rebase rewrite every commit, and `--gpg-sign` (or the `-S`
in `--exec`) signs them; without it the rewritten commits are only signed if
the user's `commit.gpgsign` is already on. Rewriting is safe because the
agent never pushes. On NFS homes the rebase can end with
"error: could not remove '.../rebase-merge'" after succeeding: the commits
are signed, but the empty directory must be removed before the next
rebase with `rmdir "$(git rev-parse --git-path rebase-merge)"` (the
`sign-agent` alias does this itself). Never remove it if it is not empty;
then a rebase is really in progress. To set up the alias, point the user
to [references/sign-agent-alias.md](references/sign-agent-alias.md).

Signatures are verified **on the host only**. In the sandbox `%G?`
cannot verify (no `ssh-keygen`, no allowed-signers file). To tell whether
a commit is still unsigned, check for the signature header instead:

```bash
git cat-file -p <commit> \
  | awk '/^$/{exit} /^gpgsig(-sha256)? /{f=1} END{exit !f}' && echo signed || echo unsigned
```

The `awk` stops at the first blank line, so only the commit headers are
checked; a commit message line that merely starts with `gpgsig` does not count
as a signature.

## After signing: the push command

The agent never pushes (the single exception is the `profile-collection-change`
skill, in a `bla` session). Step 3 of the hand-over (after the review and
signing steps) is the push command, always with `-C`, an explicit remote and an
explicit branch:

```bash
git -C <repo-path> push origin <branch>
```

- `<branch>` is the current branch (`git branch --show-current`); never rely
  on push defaults such as `push.default` or `push.autoSetupRemote`.
- `origin` must be the user's personal fork. `git push origin <branch>` pushes
  to **every** push URL configured for the remote, so check all of them with
  `git -C <repo-path> remote get-url --push --all origin` and require
  every one to be the user's fork. If any of them points at the shared NSLS2
  repository, or `origin` does not exist, say so and ask which remote to use;
  never suggest pushing to the shared repository.
- Give the push command without a `git log` verification step. The user
  checks the signature status that `sign-agent` prints (or their own tooling)
  before pushing; do not add a `git log --format='%h %G? %s'` line.
- Signing rewrites commits (this applies only when signing is on). If the
  branch was pushed before it was signed or re-signed, the push needs a lease
  on the exact commit that was checked (never `--force`, and never a bare
  `--force-with-lease`, which trusts whatever `origin/<branch>` holds when the
  user runs it):

  1. Fetch `origin` (see "Fetching with the read-only token"). `origin/<branch>`
     tracks the fetch URL, so check that every push URL
     (`git -C <repo-path> remote get-url --push --all origin`) names the same
     repository as the fetch URL (`git -C <repo-path> remote get-url origin`);
     the script also prints a note when they differ. If they differ, the
     tracking ref says nothing about the fork's branch: **stop**, give no force
     push, and ask the user.
  2. If `origin/<branch>` does not exist, the branch was never pushed: give the
     plain push.
  3. Otherwise read its full SHA once, `git -C <repo-path> rev-parse
     origin/<branch>`, and check that commit, not the ref: `git -C <repo-path>
     merge-base --is-ancestor <SHA> <branch>` (before signing). If it is not an
     ancestor, someone pushed work the local branch never had: **stop**, show
     it (`git -C <repo-path> log <branch>..<SHA>`) and ask; a force push would
     delete it.
  4. If it is, give a lease on that same SHA, so anything pushed after the
     check is not overwritten:

     ```bash
     git -C <repo-path> push --force-with-lease=<branch>:<SHA> origin <branch>
     ```

  If the fetch failed, nothing is known about the remote branch: say so, give
  no force push, and ask the user to fetch on the host (the script prints the
  command) so the check can be made.

The same applies after the user makes a commit the agent only staged.

## Opening a pull request

When the user asks for a pull request (or the task is to deliver one), the
agent **never opens it**. It writes the pull request body to a file and hands
the user a `gh pr create` command as the **last step** of the hand-over, after
the push, the same way it hands over the git commands. Everything that writes
to GitHub is the user's to run (see "What the agent may and may not do").

**One block the user can paste.** From the first commit to the pull request,
hand over a single code block with every step in order, so the user copies it
once and pastes it into the shell. With signing on and the agent's commit made,
that is four steps: review, sign, push, open the pull request.

```bash
# 1. review
git -C <repo-path> diff --stat <REVIEW_BASE> <branch> --
git -C <repo-path> diff <REVIEW_BASE> <branch> --

# 2. sign (the push below runs only if this succeeds)
git -C <repo-path> sign-agent <BASE> &&

# 3. push (the pull request below is opened only if it succeeds)
git -C <repo-path> push origin <branch> &&

# 4. open the pull request
gh pr create --repo <upstream-owner>/<repo> --base <default-branch> \
    --head <fork-owner>:<branch> --title '<subject>' \
    --body-file <body-file>
```

- **Paste-ready.** Every value is filled in (SHAs, branch, paths, owners, the
  body file); no placeholder is left for the user to edit. Each command is
  complete, so a line continued with `\` has no text after the backslash, and no
  line starts with a prompt character (`$`). It runs in zsh as written. Put
  every filled-in value that can hold free text (the title above all, which
  comes from a commit subject) in single quotes, and write a `'` inside it as
  `'\''`: in double quotes the shell would expand a `$` and run backticks or
  `$(...)` from the subject when the user pastes the block. Give
  nothing the user must run outside the block, and keep explanations outside it
  (above or below), not as extra lines inside it.
- **Chained with `&&`.** Step 2 (signing) ends with `&&` and the push ends with
  `&&`, so a declined signing stops the push and a failed push stops the pull
  request. The review commands run unconditionally. The variants of step 2
  and 3 in the sections above (the plain rebase when the user has no
  `sign-agent` alias, `--force-with-lease`, the stash around signing) go
  inside their own step and keep the chain.
- **Same block when the agent only stages** (see "Staging only"): nothing is
  committed yet, so step 2 is always the user's commit command (with `-S` when
  signing is on, without it when signing is off), followed by the push and the
  pull request: still one block and four steps. The only block without a second
  step that signs or commits is the one where the agent already committed and
  the user does not sign: it has no signing step, so the steps are renumbered
  in order (review, push, open the pull request).
- **No pull request wanted:** the block stops at the push, as before.

- **Explicit repository, base and head.** `gh` has no `-C`, but with `--repo`
  and `--head` the command works from any directory, so it needs no `cd`.
  `<upstream-owner>/<repo>` is the `upstream` remote (the shared repository),
  `<fork-owner>` is the owner in the `origin` URL, and `<default-branch>` is
  the base the branch was made from. Read them with
  `git -C <repo-path> remote -v` and apply the same safe-remote checks as
  for the push. If the clone has no `upstream`, say so and ask where the pull
  request goes.
- **No token on the command line.** The user's own `gh` login runs it. Never
  write `GH_TOKEN=...` into the command, and never print a token.
- **Draft only when asked.** Add `--draft` only if the user said draft.
- **Reviewers.** NSLS-II repositories request the Copilot review
  automatically, so give no reviewer option. To read its comments afterwards,
  use the `copilot-review` skill; replying to them is the user's.
- **Is there one already?** Before giving the command, look for an **open**
  pull request from the user's fork with a read-only lookup. Use the token the
  `github-pat` skill picks, through that skill's `scripts/gh.py`, which gives
  the token to that one `gh` process and puts none on the command line. In a
  sandbox that is the read-only GitHub App token file, which `github-pat` prefers
  (`gh_pr_status.py --list-tokens` names what is available, and `gh` is not
  logged in, so a bare `gh pr list` fails):

  ```bash
  <github-pat base directory>/scripts/gh.py pr list \
      --repo <upstream-owner>/<repo> --head <branch> --base <default-branch> --state open \
      --json number,url,headRepositoryOwner \
      --jq '.[] | select((.headRepositoryOwner.login | ascii_downcase) == ("<fork-owner>" | ascii_downcase))'
  ```

  With a personal access token, put `--token <SUFFIX>` before `pr` (see
  `github-pat`). An unset or empty `GH_TOKEN_*` variable is not a reason to
  skip the lookup, and not proof that there is no token: try the App token file
  first. If the lookup cannot run, say what was tried and what `gh` answered
  (the token source and the error text, never the token), give the lookup as a
  command for the user, and do not say "there is no token".

  `--head` matches only the branch name, so the `select` keeps a pull request
  whose head is in the user's fork and ignores one from another fork with the
  same branch name. GitHub owner names ignore case, and the `origin` URL may
  be written differently from the login GitHub returns, so the `select`
  lowercases both sides. `--base` limits the lookup to pull requests into the
  branch this one is meant for: an open pull request from the same branch into
  another base does not replace the `gh pr create` for `<default-branch>`.
  Closed and merged pull requests do not count: pushing does not reopen them,
  so the user still needs `gh pr create`. If an open one exists, say so with
  its number: the push updates it, and no `gh pr create` is needed. If the new
  commits change what its body says, follow "Updating the body of an open pull
  request".
- **Title.** The subject of the commit when the branch has one commit;
  otherwise a Conventional Commits summary of the whole change.

### The body

Write the body to a file and name it in the hand-over, so the user can read it
before running the command. Put the file outside the repository, so it cannot
be committed by accident, in a scratch directory that survives the session
(the user's `AGENTS.md` says which, if any); if there is none, ask where it
should go, and do not assume `~/Projects/Scratch` or any other layout.
If in a sandbox place the file someplace the user can see on the host. A file
that is not under the repository is also not covered by the pre-commit hooks,
so check it by eye for secrets and personal data: the body is published.

**Writing the file needs a mode that can write.** In a read-only mode (for
example OpenCode's Plan mode) the agent cannot create the file. Do not hand
over a `--body-file` that does not exist, and do not paste the whole body into
the `gh` command either. Show the body in the conversation, say that it cannot
be saved from this mode, and suggest that the user switch to build mode (or
whichever mode can write files) so you can save it as the file. Give the
commands once it exists.

- **Start with the marker line.** The first line of every new body is this
  comment, exactly:

  ```markdown
  <!-- If you would like a human summary, write above this line. The agent keeps everything above it. -->
  ```

  GitHub does not show it, and it is a comment, not a section, so the
  template's sections stay exactly as they are. The user may write a summary of
  their own above it; "Updating the body of an open pull request" says how that
  is kept.
- **Follow the repository's template, always.** Look for a pull request
  template in the repository. GitHub reads a single template named
  `pull_request_template.md` (the case does not matter) in the repository root,
  in `docs/` or in `.github/`, or several templates in a
  `PULL_REQUEST_TEMPLATE/` directory in any of those three places. Check all
  six locations. Read it before
  writing the body. Keep its headings, their order and its checklist, and
  replace the placeholder text under each heading. Do not drop a section, add
  one the template lacks, or invent a different layout. If there are several
  templates, ask which one applies. Only if the repository has none, use a
  short Summary, Description and Testing body.
- **Tick only what was done.** A checklist item is ticked when it was actually
  carried out (for example the hooks passed). Leave the rest unticked: do not
  tick "tested on a managed host" because the code looks right. In a Testing
  section say what was tested, where, and what was not tested.
- **Say what is open.** Put design questions for reviewers under the
  template's heading for them. If it has none, put them in the section that
  describes the change (Summary, Description or the closest match) and add no
  heading: the body keeps exactly the template's sections. Only the fallback
  body used when there is no template has a Description section.
- **No secrets, and no host data that the template says to leave out.** Tokens,
  keys, internal addresses beyond what the change needs, and personal data do
  not go in.
- **Attribution, like a commit.** The body carries the same `Assisted-by`
  lines as the commits it describes, one per model that materially
  contributed (see "Assisted-by trailer"; with several commits, the union).
  Put them on their own lines at the end of the body. If the template has an
  AI-use or disclosure section, put them there instead.

### After the pull request exists

Replying to comments, `gh pr ready`, merging and closing are all commands for
the user. When asked to look at Copilot's or a person's comments, read them
(`copilot-review`, `github-pat`), make the changes as ordinary commits on the
branch, and hand over the review, sign and push steps again; a push to the
branch updates the pull request. If the new commits change what the body says,
see the next section.

### Updating the body of an open pull request

The body of an open pull request is the user's as much as the agent's: they edit
it on GitHub, most often with a short summary of their own at the top. Never
write the replacement from your earlier body file or from memory, which drops
those edits. Read the live body and change that.

1. **Read the live body and save it unchanged**, next to the earlier body file,
   with a read-only lookup. Give it the token as in "Is there one already?": the
   App token file in a sandbox, where a bare `gh` is not logged in and writes an
   empty file:

   ```bash
   <github-pat base directory>/scripts/gh.py pr view <number> \
       --repo <upstream-owner>/<repo> --json body --jq .body \
       > <scratch>/pr-<repo>-<number>-body-current.md
   ```

   If the command fails or the saved file is empty, stop: the read failed (even
   an empty body is saved as a newline), and the script refuses an empty copy.
   Do not use `gh_pr_status.py view` for this: it prints a summary, converts
   line endings and wraps the body in markers, so it is not the exact text. If
   `file` says the saved copy has CRLF line endings (a body edited in the
   browser can), write the new body with CRLF too, or the review diff shows
   every line as changed.
2. **Copy it to `<scratch>/pr-<repo>-<number>-body-new.md` and edit the copy.**
   Do not write a new body.
   - Everything above the marker line is the user's: keep it word for word, and
     keep the marker line. If the live body has no marker, everything above the
     template's first heading is the user's; keep it and put the marker line
     directly under it.
   - Below the marker, change only the lines the new commits make untrue or
     incomplete: what the change is, Testing, open points and the
     `Assisted-by` lines (the union with the new commits).
   - If the earlier body file still exists, a line that differs between it and
     the live body was edited by a person. Keep it. If it now contradicts the
     new commits, keep it anyway and say so in the hand-over; the user decides.
   - Keep every checklist box as it is: tick one only for something done in
     this update, and untick none.
   - If you are unsure whether a passage is the user's, keep it and say so.
   - Change the title only if the new commits change what the pull request is
     for; say so, and give the new title in the command.
3. **Hand over the body change as steps of the same block** (see "Opening a
   pull request"): a `diff -u` of the two files in the review step, then, after
   the push, the skill's script, which updates the body only if the body on
   GitHub is still byte for byte the copy that was read:

   ```zsh
   # 1. review (add this line to the review step)
   diff -u <scratch>/pr-<repo>-<number>-body-current.md <scratch>/pr-<repo>-<number>-body-new.md

   # 4. update the body (after the push, which ends with &&)
   <skill base directory>/scripts/pr_body_update.py <upstream-owner>/<repo> <number> \
       <scratch>/pr-<repo>-<number>-body-current.md <scratch>/pr-<repo>-<number>-body-new.md
   ```

   Add `--title '<new title>'` only when the title changes. If the body
   changed on GitHub since it was read, the script changes nothing, prints what
   changed and exits 3: read the body again (step 1) and redo the edit. The
   check is best effort, not a lock: the read and the edit are two requests,
   and `gh pr edit` cannot make the write depend on the old body, so a body
   saved on GitHub in the moment between them is overwritten. Say this in the
   hand-over when other people edit the pull request, and ask the user to tell
   them first. With no
   new commit to sign or push, the block is the diff and the script. Give the
   script's real path on the host, as for any script the user runs: the skill's
   installed directory or, for a skill not yet deployed, its directory in the
   worktree.

The agent never runs `gh pr edit` or the script (see "What the agent may and may
not do"; the script also refuses to run in the agent sandbox), and the command
carries no token: the user's own `gh` login runs it.

## Staging only

When the repository forbids agent commits, or the work is on the default
branch, stage the changes and give a ready-to-run commit command for the user
to run. The command is for the user, so the command signs with `-S` when
signing is on (see "Is commit signing configured?"); the agent never runs it
itself. It is
step 2 of the hand-over at the end of this section, after the review step.
With signing on, its form is:

```bash
git -C <repo-path> commit -S \
    -m "type(scope): summary" \
    -m "Optional body." \
    -m "Assisted-by: opencode:<model>"
```

If the user has unrelated changes staged too, say so and keep them out of
the commit with a pathspec. With signing on, give the user a signed command; in
either case do not copy the
agent's unsigned `-c commit.gpgsign=false` form from "Where to commit":

```bash
git -C <repo-path> commit -S \
    -m "type(scope): summary" \
    -m "Assisted-by: opencode:<model>" \
    -- path/one path/two
```

Use the pathspec form only when every edit in the named files belongs to the
task: it commits each file's whole working-tree state, so if the user's own
edits share a file, stop and ask them to commit or stash those first. Include
the unrelated staged work only if the user asks.

Nothing is committed yet, so the changes to review are the staged ones. Hand
the user one code block with the same three steps, in this order, and the same
pathspec in step 1 if there is one: the changes to review come first, the
user's signed commit second, the push third (see "After signing: the push
command"):

```bash
# 1. review
git -C <repo-path> diff --cached --stat [-- path/one path/two]
git -C <repo-path> diff --cached [-- path/one path/two]

# 2. sign (the user's own signed commit; the push below runs only if it succeeds)
git -C <repo-path> commit -S \
    -m "type(scope): summary" \
    -m "Assisted-by: opencode:<model>" [-- path/one path/two] &&

# 3. push
git -C <repo-path> push origin <branch>
```

End the commit command with `&&` here too: a failed `commit -S` (no signing
key, or the user cancels) would otherwise still let the push publish commits
that were not pushed before. Without a safe remote (see "After committing:
review the changes"), give steps 1 and 2 only, with no trailing `&&`, and ask
which remote to use.

With signing off (see "Is commit signing configured?"), step 2 is the same
commit without `-S`, still ended with `&&` so a failed commit stops the push:

```bash
# 2. commit (the push below runs only if it succeeds)
git -C <repo-path> commit \
    -m "type(scope): summary" \
    -m "Assisted-by: opencode:<model>" [-- path/one path/two] &&
```

## Commit message format

```text
<type>(<scope>): <imperative summary>

<body, only when the "why" is not obvious from the subject>

Assisted-by: <agent>:<model>
```

### Subject line

- `<type>(<scope>): <summary>`; `<scope>` is optional.
- Types: `feat`, `fix`, `refactor`, `perf`, `docs`, `test`, `chore`,
  `build`, `ci`, `style`, `revert`.
- Imperative mood: "add", "fix", "remove", not "added" or "adds".
- 50 characters when possible, hard cap 72. No trailing period.
- Match the project's convention for capitalisation after the colon.

### Body

- Omit it when the subject is self-explanatory.
- Add it only for a non-obvious *why*, breaking changes, migration notes
  or linked issues.
- Wrap at 72 characters; bullets use `-`.
- Issue and PR references at the end: `Closes #42`, `Refs #17`.

### Assisted-by trailer

**Always include** it when an AI agent materially contributed: wrote or
substantially rewrote code or documentation in the commit, or generated a
patch applied directly or with minor edits. Omit it only when the agent
did not contribute (for example it only answered a question or searched).

```text
Assisted-by: <agent>:<model>
```

- `<agent>`: the tool, `opencode`, `claude-code`, `codex` or `copilot`.
- `<model>`: a model from a `CURRENT_MODEL_ANNOUNCEMENT`, injected each
  turn by the `opencode-model-announcer` plugin. Use only the `modelID`
  part (from `hermes-anthropic/claude-opus-5-5` use `claude-opus-5-5`). The
  announcement changes when the user switches between plan and build mode, so
  it names only the model of the current turn. Keep a running list of every
  model announced in a turn that worked on the task, from the session's first
  turn, and use that list, not just the current announcement. If there is no
  announcement, find out the model first; if it truly cannot be determined,
  say the model is unknown rather than leaving the trailer out.
- Do not list routine tools (git, editors, linters, formatters) and do
  not use marketing phrases ("Generated with...",
  "Co-authored-by: Claude").

List **every** model that contributed to the change: the plan model, the
build model, and a critic, review or implementing subagent whose output
shaped the commit (a search does not count). Add **one line per model** in
order of first contribution, usually plan before build, all in **one** `-m`
(separate `-m` flags insert a blank line and break the trailer block).

```bash
git -C <repo-path> -c commit.gpgsign=false commit \
    -m "type(scope): summary" \
    -m "Assisted-by: opencode:claude-opus-4-8
Assisted-by: opencode:claude-sonnet-4-6"
```

Once a commit is made, its trailer stands. Do not tell the user that an
earlier commit's attribution was wrong or incomplete, do not offer to amend
it, and do not comment on model switches between plan and build mode; answer
only if the user asks. A later commit lists the full set known at that point.
While planning, do not predict which models a future commit will name: work
the trailer out when the commit is made.

### Keep AI_DISCLOSURE.md current

If the repository has an `AI_DISCLOSURE.md`, check it whenever a commit
carries an `Assisted-by` trailer. If a model in the trailer is not listed in
its `models-used` front matter (or its provider is missing from `providers`):

- add the model (and provider), one list item each;
- set `last-updated` to today (`YYYY-MM-DD`);
- include `AI_DISCLOSURE.md` in the same commit.

Never rewrite the `scope` statements or the input-data statement without
asking the user. If the repository has no `AI_DISCLOSURE.md` and AI has
contributed to it, tell the user and point to concrete setup material: the
`nsls2-repo-setup` skill (NSLS2/n2snskills, `skills/nsls2-repo-setup`, which
fills in the template) or the template and policy in n2sndocs
(`AI_DISCLOSURE.md` and `explanations/policies/ai-coding-policy.md`). The file
has front matter with `tools-used`, `models-used`, `providers`, `scope`
(human-authored and AI-assisted) and `last-updated`, followed by the
disclosure text. Ask the user for the scope and for earlier models; do not
invent them.

### What never goes in

- "This commit does X", "I", "we", "now", "currently": the diff says what.
- "As requested by...": use `Co-authored-by` for human collaborators.
- `Signed-off-by` or any certification trailer; the human adds those.
- Marketing attribution strings, and emoji unless the project uses them.
- The filename when the scope already says it.

## Policy reference

The full NSLS-II AI coding assistant policy (human responsibility,
review, attribution, licensing) is `how-to/coding-agents/ai-coding-policy`
in n2sndocs.

## Self-Improvement

When this skill is used, capture reusable corrections (a repository's own commit
conventions, new forbidden operations, better signing instructions) and propose
an update to this skill so future uses benefit.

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
