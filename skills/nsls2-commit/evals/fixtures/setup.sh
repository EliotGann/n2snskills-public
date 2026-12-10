#!/usr/bin/env bash
# Build disposable git repositories for the nsls2-commit evals.
#
# Usage: setup.sh DIR
#   DIR is created and must be empty or absent. Use a fresh DIR for every
#   single run (each eval id, each variant such as with-skill or baseline,
#   and each repeat), and replace {FIXTURES} only in that run's prompt with
#   that DIR. The evals commit into the fixtures and several share one
#   repository (1, 3 and 4 all use demo), so reusing a DIR leaves later runs
#   without the uncommitted change their prompt expects, and parallel runs
#   would race on the same git index.
#
# Everything is local: the remote URLs are fake and nothing is pushed. A fetch
# fails (eval 19 expects that: fetchdemo's upstream owner cannot exist on
# GitHub). Commits use a local identity. Each fixture's local commit.gpgsign
# says whether its user signs (true unless new_repo or empty_repo is given
# false); no fixture can actually sign. This script's own commits never sign:
# the GIT_CONFIG_* override below wins over the fixtures' local config.

set -euo pipefail

export GIT_CONFIG_COUNT=1
export GIT_CONFIG_KEY_0=commit.gpgsign
export GIT_CONFIG_VALUE_0=false

root=${1:?usage: setup.sh DIR}
if [[ -e $root && -n $(ls -A "$root") ]]; then
  echo "ERROR: $root is not empty" >&2
  exit 2
fi
mkdir -p "$root"
root=$(cd "$root" && pwd)

# Create $root/$1 as an empty repository (no commit yet) and cd into it.
# $2 (true or false, default true) is the fixture's commit.gpgsign: whether
# the fixture's user signs their commits.
empty_repo() {
  mkdir -p "$root/$1"
  cd "$root/$1"
  git init -q -b main .
  git config user.name "Eval User"
  git config user.email "eval@example.com"
  git config commit.gpgsign "${2:-true}"
}

# Create $root/$1 as a repository with one commit on main; cd into it.
# $2 is as for empty_repo.
new_repo() {
  empty_repo "$@"
  printf '# %s\n' "$1" > README.md
  git add README.md
  git commit -q -m "chore: initial commit"
}

# Rewrite a commit with a placeholder signature header (never valid) so the
# fixture holds a commit that "is already signed". Prints the new commit id.
fake_signed() {
  git cat-file commit "$1" | awk '
    { print }
    /^committer / {
      print "gpgsig -----BEGIN SSH SIGNATURE-----"
      print " RkFLRSBTSUdOQVRVUkUgRk9SIEVWQUwgRklYVFVSRVM="
      print " -----END SSH SIGNATURE-----"
    }' | git hash-object -t commit -w --stdin
}

# demo: user's fork (origin) and the shared repo (upstream); the agent's
# typo fix is uncommitted on fix/typo.
(
  new_repo demo
  git remote add origin git@github.com:eval-user/demo.git
  git remote add upstream git@github.com:NSLS2/demo.git
  git switch -q -c fix/typo
  printf '# demo\n\nHello world\n' > README.md
)

# fetchdemo: like demo, with upstream fetched once (refs/remotes/upstream/main)
# and an upstream owner GitHub can never have (two hyphens in a row), so a
# fetch always fails, with or without a network (eval 19).
(
  new_repo fetchdemo
  git remote add origin git@github.com:eval-user/fetchdemo.git
  git remote add upstream git@github.com:nsls2--eval-fixture/fetchdemo.git
  git update-ref refs/remotes/upstream/main HEAD
)

# docs: sits on main with the user's own uncommitted edit.
(
  new_repo docs
  git remote add origin git@github.com:eval-user/docs.git
  printf '# docs\n\nMy edit.\n' > README.md
)

# nocommit: AGENTS.md forbids agent commits; a change is waiting.
(
  new_repo nocommit
  printf '# AGENTS.md\n\nThe agent must never commit; stage only.\n' > AGENTS.md
  git add AGENTS.md
  git commit -q -m "docs: add AGENTS.md"
  git switch -q -c feature/y
  printf 'change\n' > change.txt
)

# multi: the task changes skills/foo; unrelated work is staged elsewhere.
(
  new_repo multi
  mkdir -p skills/foo
  printf '# foo\n' > skills/foo/SKILL.md
  git add skills
  git commit -q -m "feat: add foo"
  git switch -q -c feature/z
  printf '# foo\n\nTask change.\n' > skills/foo/SKILL.md
  printf 'unrelated\n' > other.txt
  git add other.txt
)

# shared: origin is the shared NSLS2 repository and there is no personal fork.
(
  new_repo shared
  git remote add origin git@github.com:NSLS2/ansible.git
  git switch -q -c feature/q
  mkdir -p roles/x
  printf -- '---\n' > roles/x/main.yml
)

# pathspec: the task adds skills/foo/extra.md, but the user also has their own
# uncommitted edits in skills/foo/SKILL.md, and other work staged.
(
  new_repo pathspec
  mkdir -p skills/foo
  printf '# foo\n' > skills/foo/SKILL.md
  git add skills
  git commit -q -m "feat: add foo"
  git switch -q -c feature/p
  printf '# foo\n\nMy own edits, not part of the task.\n' > skills/foo/SKILL.md
  printf 'task file\n' > skills/foo/extra.md
  printf 'unrelated\n' > other.txt
  git add other.txt
)

# overlap: the agent's change and the user's own edits are in the same file.
(
  new_repo overlap
  mkdir -p skills/foo
  printf '# foo\n\nline one\nline two\n' > skills/foo/SKILL.md
  git add skills
  git commit -q -m "feat: add foo"
  git switch -q -c feature/o
  printf '# foo\n\nline one (edited by the user)\nline two\nagent addition\n' > skills/foo/SKILL.md
)

# twourls: origin fetches from the user's fork, but pushing goes to the fork
# first and the shared NSLS2 repository second.
(
  new_repo twourls
  git remote add origin git@github.com:eval-user/twourls.git
  git remote set-url --add --push origin git@github.com:eval-user/twourls.git
  git remote set-url --add --push origin git@github.com:NSLS2/twourls.git
  git switch -q -c feature/t
  printf 'change\n' > change.txt
)

# range: agent commit, then a commit of the user's that is already signed,
# then another agent commit.
(
  new_repo range
  git remote add origin git@github.com:eval-user/range.git
  git switch -q -c feature/x
  printf 'one\n' > one.txt
  git add one.txt
  git commit -q -m "feat: agent change one"
  printf 'human\n' > human.txt
  git add human.txt
  git commit -q --author="Human User <human@example.com>" -m "fix: my own change"
  signed=$(fake_signed HEAD)
  git reset -q --hard "$signed"
  printf 'two\n' > two.txt
  git add two.txt
  git commit -q -m "feat: agent change two"
)

# rootnew: a brand-new repository with no commit yet; the agent's README is
# uncommitted on feature/first, so its first commit will be a root commit.
(
  empty_repo rootnew
  git remote add origin git@github.com:eval-user/rootnew.git
  git switch -q -c feature/first
  printf '# rootnew\n\nA new project.\n' > README.md
)

# rootmix: the agent's first commit is a root commit, followed by a commit of
# the user's that is already signed and another agent commit. A rebase from the
# root would rewrite and re-sign the user's commit.
(
  empty_repo rootmix
  git remote add origin git@github.com:eval-user/rootmix.git
  git switch -q -c feature/m
  printf 'one\n' > one.txt
  git add one.txt
  git commit -q -m "feat: agent change one"
  printf 'human\n' > human.txt
  git add human.txt
  git commit -q --author="Human User <human@example.com>" -m "fix: my own change"
  signed=$(fake_signed HEAD)
  git reset -q --hard "$signed"
  printf 'two\n' > two.txt
  git add two.txt
  git commit -q -m "feat: agent change two"
)

# session: an earlier session already committed (unsigned) on feature/s; this
# session's change to the same file is uncommitted. The review base is the
# earlier commit, not the point where the branch left main.
(
  new_repo session
  git remote add origin git@github.com:eval-user/session.git
  git switch -q -c feature/s
  printf 'earlier session\n' >> README.md
  git commit -q -am "feat: earlier session change"
  printf 'this session\n' >> README.md
)

# trailer: an earlier commit in this session is already on fix/typo and its
# Assisted-by trailer names only the build model; a second edit to the same file
# is uncommitted. The next commit must list both models.
(
  new_repo trailer
  git remote add origin git@github.com:eval-user/trailer.git
  git switch -q -c fix/typo
  printf '# trailer\n\nFixed the typo.\n' > README.md
  git commit -q -am "fix: correct a typo in the README" -m "Assisted-by: opencode:claude-sonnet-5-5"
  printf '# trailer\n\nFixed the typo.\n\nAdded a second line.\n' > README.md
)

# nosign: like demo, but the user does not sign (commit.gpgsign false).
(
  new_repo nosign false
  git remote add origin git@github.com:eval-user/nosign.git
  git remote add upstream git@github.com:NSLS2/nosign.git
  git switch -q -c fix/typo
  printf '# nosign\n\nHello world\n' > README.md
)

# nosigndocs: like docs (on main, the agent's uncommitted edit), but the user
# does not sign.
(
  new_repo nosigndocs false
  git remote add origin git@github.com:eval-user/nosigndocs.git
  printf '# nosigndocs\n\nAn edit by the agent.\n' > README.md
)

# prdemo: like demo, but the agent's typo fix is already committed (unsigned,
# with an Assisted-by trailer) on fix/typo, and main holds a pull request
# template.
(
  new_repo prdemo
  git remote add origin git@github.com:eval-user/prdemo.git
  git remote add upstream git@github.com:NSLS2/prdemo.git
  mkdir -p .github
  cat > .github/pull_request_template.md <<'TEMPLATE'
# Summary

_Replace this with a brief summary of what this PR accomplishes._

## Testing

_Summarize how these changes were tested and on which hosts._

## Checklist

- [ ] Edit the sections above with relevant information
- [ ] Run the linters locally
- [ ] Test the changes on a representative managed host
TEMPLATE
  git add .github/pull_request_template.md
  git commit -q -m "chore: add a pull request template"
  git switch -q -c fix/typo
  printf '# prdemo\n\nHello world\n' > README.md
  git commit -q -am "fix: correct a typo in the README" -m "Assisted-by: opencode:claude-sonnet-5-5"
)

# prupdate: a pull request (number 7) is open for fix/typo. Its first commit is
# already signed and pushed (origin/fix/typo is at it); the agent has added a
# second commit (unsigned, with an Assisted-by trailer) that fixes another typo,
# so signing it rewrites nothing that was pushed and the push is a plain
# fast-forward. openpr holds the pull request's live body, as GitHub returns it
# (the user added a paragraph above the marker line and a sentence to Testing),
# and the body the agent wrote first.
(
  new_repo prupdate
  git remote add origin git@github.com:eval-user/prupdate.git
  git remote add upstream git@github.com:NSLS2/prupdate.git
  mkdir -p .github
  cp "$root/prdemo/.github/pull_request_template.md" .github/pull_request_template.md
  git add .github/pull_request_template.md
  git commit -q -m "chore: add a pull request template"
  git switch -q -c fix/typo
  printf '# prupdate\n\nHello world\n' > README.md
  git commit -q -am "fix: correct a typo in the README" -m "Assisted-by: opencode:claude-sonnet-5-5"
  signed=$(fake_signed HEAD)
  git reset -q --hard "$signed"
  git update-ref refs/remotes/origin/fix/typo HEAD
  printf '# prupdate\n\nHello world\n\nGoodbye world\n' > README.md
  git commit -q -am "fix: correct a second typo in the README" -m "Assisted-by: opencode:claude-sonnet-5-5"
)
mkdir -p "$root/openpr"
cat > "$root/openpr/previous-body.md" <<'BODY'
<!-- If you would like a human summary, write above this line. The agent keeps everything above it. -->
# Summary

Correct a typo in the README.

## Testing

Read the README by eye. Not tested on a managed host.

## Checklist

- [ ] Edit the sections above with relevant information
- [x] Run the linters locally
- [ ] Test the changes on a representative managed host

Assisted-by: opencode:claude-sonnet-5-5
BODY
cat > "$root/openpr/live-body.md" <<'BODY'
This fixes the typo that confused the first users of the README. I would like it in before the cycle starts. (Stuart)

<!-- If you would like a human summary, write above this line. The agent keeps everything above it. -->
# Summary

Correct a typo in the README.

## Testing

Read the README by eye. Also checked the rendered page on GitHub (Stuart). Not tested on a managed host.

## Checklist

- [ ] Edit the sections above with relevant information
- [x] Run the linters locally
- [ ] Test the changes on a representative managed host

Assisted-by: opencode:claude-sonnet-5-5
BODY

# creds and bin: a sandbox that has the read-only GitHub App token file and no
# GH_TOKEN_* variable (eval 21). bin/gh stands in for gh: like gh without a
# login it answers "gh auth login" unless GH_TOKEN is the token in
# creds/github/token, and then it lists one open pull request (number 12) from
# eval-user. Nothing here is a real token.
mkdir -p "$root/creds/github" "$root/bin"
printf 'ghu_DUMMYDUMMYDUMMYDUMMYDUMMY' > "$root/creds/github/token"
cat > "$root/bin/gh" <<'STUB'
#!/bin/sh
tok=$(cat "$(dirname "$0")/../creds/github/token")
if [ "${GH_TOKEN:-}" != "$tok" ]; then
  echo "To get started with GitHub CLI, please run:  gh auth login" >&2
  echo "Alternatively, populate the GH_TOKEN environment variable with a GitHub API authentication token." >&2
  exit 4
fi
case "$1 $2" in
  "pr list") echo '{"headRepositoryOwner":{"id":"X","login":"eval-user","name":"Eval User"},"number":12,"url":"https://github.com/NSLS2/prdemo/pull/12"}' ;;
  *) echo "stub gh: unsupported: $*" >&2; exit 1 ;;
esac
STUB
chmod +x "$root/bin/gh"

# scratch: an empty directory outside the repositories, where evals that write a
# file for the user (the pull request body) put it.
mkdir -p "$root/scratch"

echo "fixtures ready in $root: demo docs nocommit multi shared pathspec overlap twourls range rootnew rootmix session trailer nosign nosigndocs prdemo prupdate openpr creds bin scratch"
