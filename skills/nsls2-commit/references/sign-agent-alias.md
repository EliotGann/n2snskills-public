# The `git sign-agent` alias

Agents commit unsigned. This optional alias lets the user sign all of an
agent's commits on a branch with one command. Only the user adds it; an
agent must never change git config. The agent hands over signing commands
only when `commit.gpgsign` is true for the repository
(`git config --type=bool --get commit.gpgsign`); otherwise it gives the user
review and push commands only.

## What it does

`git sign-agent [BASE]`:

1. Uses BASE, or by default the branch's tracking upstream when that is an
   ancestor of `HEAD`, which normally limits the rewrite to commits not
   pushed yet. This uses **local refs only** (the alias never fetches), so a
   stale tracking ref can include commits that are already published. Without
   a tracking upstream (a branch pushed without `-u`, a new branch, or one
   already rewritten) it falls back to the point where the branch left
   `upstream/main` (or `origin/main`), which can include commits you already
   pushed. Always read the listing in step 4.
2. Rejects a BASE that does not resolve to a commit or is not an ancestor of
   `HEAD` (a rebase onto it would move the branch onto other history).
3. Refuses to run with uncommitted changes (a modified submodule does not
   count), and stops if there is nothing to sign or every commit after
   BASE already carries a signature.
4. Lists the commits since BASE with their signature status and author.
5. Asks for confirmation. Answer `n` if the list holds commits that are not
   yours to re-sign: the rebase rewrites and re-signs every listed commit.
6. Runs `git rebase --no-ff BASE` with signing on, so every listed commit
   is rewritten and signed, then lists them again (expect `G`).
7. Removes the `rebase-merge` directory if the rebase left it behind empty
   (happens on NFS homes, where a hidden `.nfs*` file can linger for a
   second or two, so it retries for up to five seconds). A rebase that
   stopped keeps its directory, because it is not empty.

The listings use `git --no-pager`, so the prompt appears straight away.

Rewriting changes the commit IDs, so sign before pushing. When the range
holds only commits you have not pushed, a plain `git push` works. The default
BASE does not guarantee that: it comes from local refs, so review the listing
before confirming. If it includes a commit that is already published (a stale
or missing tracking ref, or an explicit BASE such as `git merge-base HEAD
main`), rewriting it changes its ID and the push then needs a lease on the
checked commit, `--force-with-lease=<branch>:<SHA>` (never `--force` and
never a bare `--force-with-lease`; see "After signing: the push command" in
`SKILL.md`). Merge commits on the branch are
dropped by the rebase; agent branches have none.

## Install

Add to the `[alias]` section of your git config (for example
`~/.gitconfig`, or the dotfiles copy that is linked to it):

```ini
[alias]
  # Sign the unsigned commits an agent made on this branch:
  #   git sign-agent [BASE]
  # BASE defaults to the branch's tracking upstream when that is an ancestor of
  # HEAD (normally only unpushed commits), else to where the branch left
  # upstream/main (or origin/main). It uses local refs only, so the range can
  # include already-pushed commits: read the listing. Rewriting a pushed commit
  # needs --force-with-lease=<branch>:<checked SHA> on the next push.
  sign-agent = "!f() { \
    base=$1; \
    if [ -z \"$base\" ]; then \
      up=$(git rev-parse -q --verify '@{upstream}' 2>/dev/null); \
      if [ -n \"$up\" ] && git merge-base --is-ancestor \"$up\" HEAD; then base=$up; \
      else base=$(git merge-base HEAD upstream/main 2>/dev/null || git merge-base HEAD origin/main 2>/dev/null); fi; \
    fi; \
    [ -n \"$base\" ] || { echo 'sign-agent: no upstream, upstream/main or origin/main; give BASE' >&2; return 1; }; \
    git rev-parse -q --verify \"$base^{commit}\" >/dev/null || { echo \"sign-agent: BASE '$base' is not a commit\" >&2; return 1; }; \
    git merge-base --is-ancestor \"$base\" HEAD || { echo \"sign-agent: BASE '$base' is not an ancestor of HEAD\" >&2; return 1; }; \
    { git -c diff.ignoreSubmodules=all diff --quiet && git -c diff.ignoreSubmodules=all diff --cached --quiet; } || { echo 'sign-agent: commit or stash changes first' >&2; return 1; }; \
    [ -n \"$(git rev-list \"$base\"..HEAD)\" ] || { echo 'sign-agent: nothing to sign'; return 0; }; \
    unsigned=0; for c in $(git rev-list \"$base\"..HEAD); do git cat-file commit \"$c\" | awk '/^$/{exit} /^gpgsig(-sha256)? /{f=1} END{exit !f}' || unsigned=1; done; \
    [ $unsigned -eq 1 ] || { echo \"sign-agent: every commit after $(git rev-parse --short \"$base\") is already signed\"; return 0; }; \
    git --no-pager log --format='%h %G? %an  %s' \"$base\"..HEAD; \
    printf 'Sign these commits (all are rewritten)? [y/N] '; read a; \
    [ \"$a\" = y ] || return 1; \
    git -c commit.gpgsign=true rebase --no-ff \"$base\"; rc=$?; \
    d=$(git rev-parse --git-path rebase-merge); \
    for i in 1 2 3 4 5; do [ -d \"$d\" ] || break; rmdir \"$d\" 2>/dev/null || sleep 1; done; \
    [ $rc -eq 0 ] && git --no-pager log --format='%h %G? %s' \"$base\"..HEAD; return $rc; \
  }; f"
```

Signing needs your signing key loaded (for SSH signing, `ssh-add -L`
lists it).

## Verifying signatures (`%G?`)

For SSH signatures git needs an allowed-signers file. Without it `%G?`
prints an error and `N` even for signed commits; with a file that does not
list the signing key it prints `U` (good signature, unknown key). Build the
file from your GitHub signing keys, so a local `G` means the same as
"Verified" on GitHub:

```bash
dir=~/.config/git
mkdir -p "$dir"
# Follow a symlink (for example into your dotfiles) so the file it points to is
# the one that is updated; this is just the plain path if there is no link.
target=$(readlink -f "$dir/allowed_signers")
tmp=$(mktemp -d "$(dirname "$target")/.signers.XXXXXX")
curl -fsS "https://api.github.com/users/<github-user>/ssh_signing_keys" -o "$tmp/keys.json" \
  && python3 -c 'import sys,json
keys = json.load(open(sys.argv[1]))
assert isinstance(keys, list), "unexpected response from GitHub"
for k in keys:
    print("<email>", k["key"], k.get("title", ""))' "$tmp/keys.json" > "$tmp/allowed_signers" \
  && mv "$tmp/allowed_signers" "$target"
rm -rf "$tmp"
git config --global gpg.ssh.allowedSignersFile "$dir/allowed_signers"
```

The file is built in a temporary directory next to the real file (the target
of the symlink, if you link it into your dotfiles) and moved into place only
after the download and the conversion both succeed. An API error (for example
a rate limit) therefore leaves your existing file untouched instead of
emptying it, and the symlink is kept instead of being replaced by a plain
file. If you have removed all your signing keys on GitHub, the API returns an
empty list and the file is rewritten empty, so no key stays trusted locally;
only a response that is not a list is rejected.

Use the e-mail address you commit with. Keeping this file in your
dotfiles (linked to `~/.config/git/allowed_signers`) makes it follow you
between machines. Regenerate it when you add or remove a signing key on
GitHub.

## Root commits

The alias needs a BASE that is an ancestor of `HEAD`, so it cannot sign a
repository's root commit (the first commit of a newly initialized repository,
which has no parent). For a lone root commit amend it, and when the whole
history is the agent's unsigned commits rebase from the root:

```bash
git commit --amend --no-edit -S        # one commit, which is the root
git rebase --root --no-ff -S           # several commits, all unsigned and the agent's
```

`--root` rewrites and re-signs **every** commit, including a human's root
commit, so check `git log --format='%h %an %s'` first. `--no-ff` is required;
without it nothing is rewritten and nothing is signed.

## Without the alias

```bash
git rebase -i --no-ff --gpg-sign BASE   # interactive; save to sign every commit
git rebase --exec 'git commit --amend --no-edit -S' BASE   # non-interactive
git -C <repo-path> push origin <branch>              # your fork, explicit branch
```
