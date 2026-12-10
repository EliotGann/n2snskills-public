---
name: profile-collection-change
description: >
  Change a beamline's bluesky profile collection from a bla beamline-agent
  session and push it to GitHub. The agent checks the live checkout is clean,
  clones the repository over HTTPS into the agent directory, makes the change,
  runs the checks, shows the diff, and after the user agrees commits and
  pushes to main with the host's short-lived push token; the operator then
  pulls to make it live. Use whenever the user in a bla session asks to
  change, fix, add to or update the profile collection, startup files, plans
  or devices of the beamline ("make the following change to the profile
  collection", "edit the startup file", "add this plan", "push it"). This is
  the only place an agent may push. It never force-pushes, pushes tags or
  another branch or repository, touches .github/, or opens pull requests.
  Outside a bla session, or for any other repository, use nsls2-commit, where
  the agent never pushes.
---

# Profile collection change

In a `bla` session the agent may change the beamline's profile collection and
push the change to `main` itself. A push runs nothing at the beamline: the
change goes live only when the operator pulls it into the live checkout, so a
person still decides when it takes effect.

Everywhere else the `nsls2-commit` skill applies unchanged, and there the
agent never pushes. This skill is the single exception, so check the guard
below before anything else, and when any part of it fails, follow
`nsls2-commit` instead.

## Guard: is this a bla session with a push token?

Run this once. It prints the path of the live profile collection only when
every condition holds:

```bash
[ "${N2SN_CREDS_DIR:-}" = /run/nsls2/agent/creds ] &&
    test -s "$N2SN_CREDS_DIR/github-push/token" &&
    git config --get bla.profileCollection
```

- That credentials directory is what `bla` sets up; a personal sandbox does
  not have it. Do not test the account name: the agent account comes from the
  site directory, which the sandbox cannot query, so `id -un` finds no name.
- `test -s` says whether the push token is there without showing it. The root
  minter on the host rewrites the file every 15 minutes, and a token is valid
  for at most one hour.
- `bla.profileCollection` is written by `bla` into the session's git config.
  It is the **live path**: the checkout that IPython loads. `bla.caller` is the
  operator account the session runs for.

If it prints nothing, this skill does not apply. Say which condition failed
(for a missing or empty token: the host mints no push token yet, or it has not
been refreshed) and continue under `nsls2-commit`: make the change on a branch
and hand the commands to the user.

Then find the repository from the live checkout, not from the request:

```bash
git -C <live-path> remote get-url origin
```

The URL is usually an SSH alias such as
`git@github.com-NSLS2-<tla>-profile-collection:NSLS2/<tla>-profile-collection.git`.
Take the last two parts, `<owner>/<repo>`. Continue only when the owner is
`NSLS2` and the name ends in `-profile-collection`; the push token is minted
for that one repository and nothing else. The clone URL is
`https://github.com/NSLS2/<repo>.git`. For any other repository, follow
`nsls2-commit`.

## The push token

- Git finds it by itself: `bla` configured a credential helper that answers
  only for `https://github.com`. There is nothing to pass to `git clone` or
  `git push`.
- **Use it without reading it.** Git reads the file inside its own process
  and sends the token to GitHub; a clone or a push prints nothing of it, so
  the token never enters the conversation. Nothing in this workflow needs to
  see it.
- The file can still be read from the session, because git runs as the same
  account. So never `cat`, echo, copy or print it, never run
  `git credential fill`, never turn on git's HTTP tracing (`GIT_TRACE_CURL`,
  `GIT_CURL_VERBOSE`, `GIT_TRACE_REDACT=0`), and never put the token in a URL,
  a command line, an environment variable or git config. Anything that prints
  it puts it in the conversation and the logs.
- If the token does appear in any output, stop and tell the user at once, and
  say where it appeared. It is valid for at most an hour, and they can decide
  whether to wait or have it revoked.
- It is not the read-only token `github/token` in the same directory, which
  the `github-pat` skill uses for lookups. Do not give either token to `gh`:
  this skill needs no `gh` command.
- If a clone or push is refused for authentication, the token may have been
  empty for a moment while the minter rewrote it, or it expired. Wait a
  minute, check `test -s` again and retry once. If it still fails, stop and
  tell the user; do not look for another credential.

## Workflow

`<live-path>` is the path the guard printed. `<agent-dir>` is the agent
directory, the one directory in the caller's home the agent can write; read
it with `git config --get bla.agentDir`. It is not `~/agent`: `$HOME` in the
sandbox is the session's own directory. `<clone>` is `<agent-dir>/<task>`,
with `<task>` a short name for this change. Write real paths into every
command, with no placeholder left in.

1. **Check the live checkout is clean and on `main`.**

   ```bash
   git -C <live-path> status --short --branch
   ```

   Anything listed, tracked or untracked, means someone has work in progress
   there, and a later pull could collide with it. Do not stash, restore or
   clean it; it is not the agent's. Give the user the commands to commit and
   push it themselves, with the paths from the status output and a message
   that describes what the diff does, then **wait** until they confirm:

   ```bash
   git -C <live-path> add -- <path> <path>
   git -C <live-path> commit -m "<type>(<scope>): <summary>"
   git -C <live-path> push origin main
   ```

   If the live checkout is on another branch, stop and ask: the agent pushes
   to `main` only, and a pull would not bring the change to that branch.

2. **Clone into the agent directory.** Not `/tmp`, which is lost with the
   sandbox, and not a worktree of the live checkout, whose `.git` the agent
   account cannot write.

   ```bash
   git clone --branch main --single-branch \
       https://github.com/NSLS2/<repo>.git <clone>
   ```

   Name `main`: a plain clone checks out the repository's default branch,
   and if that were another branch its commits would be pushed to `main`
   along with the change.

   If `<clone>` already exists, pick another `<task>` name; do not reuse or
   delete a directory this session did not make.

3. **Check the clone is what the beamline runs.** Compare the two commits:

   ```bash
   git -C <live-path> rev-parse HEAD
   git -C <clone> rev-parse HEAD
   ```

   If they are equal, go on. If not, stop and tell the user which case it is:

   - `git -C <clone> merge-base --is-ancestor <live-HEAD> HEAD` succeeds: the
     live checkout is **behind** GitHub. The pull at the end would also bring
     in the other commits (`git -C <clone> log --oneline <live-HEAD>..HEAD`).
     Show them and ask whether to go on or whether they pull first.
   - It fails, or the clone does not have that commit: the live checkout has
     commits that were **never pushed**. Ask the user to push them
     (`git -C <live-path> push origin main`), then bring the clone itself up
     to date and compare again. A fetch alone moves only `origin/main` and
     would leave the files to be edited at the old commit:

     ```bash
     git -C <clone> fetch origin
     git -C <clone> merge --ff-only origin/main
     ```

     Nothing has been changed in the clone yet, so this can only move it
     forward. If it refuses, remove nothing: clone again under a new
     `<task>` name.

4. **Make the change** in `<clone>`, on `main`. Keep it to what was asked.
   Leave `.github/` alone: the token cannot change workflows, and a push that
   tries is rejected whole.

5. **Run the repository's checks.** If it has a `.pre-commit-config.yaml`,
   run its hooks on the changed files (see the `precommit-verify` skill) and
   fix what they report; never skip a hook. In every case, compile each
   changed Python file, because a syntax error in a startup file stops the
   beamline's IPython from starting.

   Compile with the Python version the profile runs under, not the system
   `python3`, which can be much older and reject valid code. Take the
   version from the repository (`python = ...` in `pixi.toml`, or
   `requires-python` in `pyproject.toml`) and let `uv` supply that
   interpreter:

   ```bash
   uv run --no-project --python <version> python -c \
       'import sys; compile(open(sys.argv[1], "rb").read(), sys.argv[1], "exec")' \
       <clone>/<changed-file.py>
   ```

   - This needs only the interpreter, which `uv` fetches once into its
     cache. Do not install the repository's pixi or conda environment for
     it: that is the whole beamline stack, for a check that imports nothing.
   - It compiles in memory. `python -m py_compile` would write a
     `__pycache__` directory into the clone, which then shows in
     `git status` and fails the clean-tree check before the push.
   - If the repository names no version, or `uv` is missing or cannot fetch
     the interpreter, run the same `python -c` with `python3` and report
     `python3 --version`. A syntax error from an older interpreter on code
     that is valid for the beamline's Python is not a finding: say the file
     could not be checked, and do not rewrite working code to suit it.

   Say what could not be checked. Nothing here imports the profile or talks
   to hardware, so the first real test is the operator's restart.

6. **Stage, show the whole diff and ask.** Stage exactly the files of this
   task, by path, then show what is staged and that nothing else is left:

   ```bash
   git -C <clone> add -- <path> <path>
   git -C <clone> diff --cached
   git -C <clone> status --short
   ```

   The staged diff is what will be pushed, including new files and anything
   a hook already staged, which a plain `git diff` leaves out. Every line of
   the status output must be a staged file of this task; if something else
   is listed, deal with it before asking. Show the diff and the commit
   message you propose, and say plainly that agreeing means the agent pushes
   to `main` of `NSLS2/<repo>`. **Wait for a clear yes**; a request to make
   the change is not yet a request to push it.

7. **Commit** what is staged, unsigned, with the message format and
   `Assisted-by` trailer that `nsls2-commit` defines ("Commit message
   format"). `bla` has set the commit identity; do not change git config.

   ```bash
   git -C <clone> -c commit.gpgsign=false commit \
       -m "<type>(<scope>): <summary>" \
       -m "Assisted-by: <agent>:<model>"
   ```

8. **Push to `main`, without force.** First check where the push goes and
   what it carries:

   ```bash
   git -C <clone> remote get-url --push --all origin
   git -C <clone> diff --name-only origin/main..HEAD
   git -C <clone> status --short
   ```

   The only URL must be `https://github.com/NSLS2/<repo>.git`, no path may be
   under `.github/`, and the status must print nothing, so that the commit
   holds exactly the tree that was checked and shown. Then:

   ```bash
   git -C <clone> push origin HEAD:main
   ```

   If it is rejected because `main` moved, someone else pushed in the
   meantime. Bring their work in:

   ```bash
   git -C <clone> fetch origin
   git -C <clone> rebase origin/main
   ```

   The result is a tree nobody has checked: their change and yours can each
   be fine and still fail together. **Run step 5 again** on it. If a hook
   rewrote a file or a failure needed a fix, that change is not in a commit
   yet: go through steps 6 and 7 again for it, as a new commit. Then make
   sure nothing is left outside the commits, show what the push now carries
   and ask again before the second push:

   ```bash
   git -C <clone> status --short
   git -C <clone> diff origin/main..HEAD
   ```

   The status must print nothing. Otherwise what was checked is not what
   `HEAD` holds, and `HEAD` is what gets pushed.

   On a rebase conflict, stop and show it to the user; do not guess a
   resolution for code another person just changed. A rejection for any other
   reason (a ruleset, a protected path) is reported, not worked around.

9. **Confirm and hand over.** Check that GitHub has the commit:

   ```bash
   git -C <clone> rev-parse HEAD
   git -C <clone> ls-remote origin refs/heads/main
   ```

   Then give the operator the command that makes it live, and say that it
   takes effect when IPython is restarted or the profile is reloaded, not
   before:

   ```bash
   git -C <live-path> pull --ff-only
   ```

   The agent does not run it: the live checkout belongs to the operator
   account, and when a change reaches a running beamline is their decision.
   Report the commit, what was checked and what was not.

## What this skill replaces in nsls2-commit, and what it does not

Only inside `<clone>`, the agent may do what `nsls2-commit` otherwise forbids:
commit on `main`, run a plain `git clone`, `git fetch` and `git push` against
that one repository, fast-forward the clone before it has changed anything,
and rebase its own unpushed commits onto `origin/main` after a rejected push.
Everything else there still holds: unsigned commits, no `Signed-off-by`, no
skipped hooks, no git config changes, the message format and the trailer.

Not allowed, even when the token would permit it:

- `--force`, `--force-with-lease`, or any rewrite (amend, rebase, reset) of a
  commit that has been pushed. Fix a mistake with a new commit.
- Pushing a tag, another branch, or deleting a branch. The only refspec is
  `HEAD:main`.
- Any change under `.github/`.
- Pushing to any other repository, including another beamline's profile
  collection and the user's other projects in the agent directory. Those
  follow `nsls2-commit`.
- Opening, editing or merging a pull request, or any other GitHub API write.
- Writing in the live checkout, or running the pull there.

## Self-Improvement

When this skill is used, capture what would have made the change safer or
quicker: a check that a profile collection needs before it is pushed, a
repository whose name or branch does not fit the rules above, a push
rejection this workflow does not explain.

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
