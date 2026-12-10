---
name: satellite-read
description: >
  Read-only lookups in Red Hat Satellite (Foreman and Katello) through a read-only Satellite API, with the user's own
  Entra token: a host's OS, host group, content view and version, lifecycle environment and last check-in; which
  repositories a host sees and which signing key each uses; a repository's download policy; whether a package version
  is offered to a host; errata; content views and their versions; synced repositories and kickstart trees; content
  credentials; host groups and their parameters; provisioning templates and the kickstart an OS uses; recent sync and
  publish tasks. Use whenever the user asks what Satellite or Foreman holds, why a host builds or updates the way it
  does, which kickstart, template or GPG key is configured, whether a package or tree is synced, why a listed package
  cannot be downloaded, or why a publish failed, even if they only say "check Satellite". It never changes anything.
---

# satellite-read

Read-only access to Red Hat Satellite (Foreman and Katello), so you can answer
questions about hosts, content and provisioning from the real configuration
instead of guessing. `scripts/satellite_read.py` sends only `GET` requests, to a
fixed list of API paths, to a read-only Satellite API. That API checks the
user's Entra token and its role and then reads Satellite with a read-only
account, so **no Satellite credential exists on this machine**.

Prerequisite is [uv](https://docs.astral.sh/uv/); the script uses only the
Python standard library. Run it from the skill directory:

```bash
scripts/satellite_read.py --help
scripts/satellite_read.py status
scripts/satellite_read.py host HOSTNAME
scripts/satellite_read.py host-repos HOSTNAME
scripts/satellite_read.py installable HOSTNAME PACKAGE
scripts/satellite_read.py repo REPOSITORY
scripts/satellite_read.py kickstart-repos
scripts/satellite_read.py os-templates 'OS TITLE'
scripts/satellite_read.py template 'TEMPLATE NAME'
```

Run `status` first in a session: a 200 proves the token and its role work, and
shows the Satellite version, the organisations and when the token expires.
Output is JSON; list commands return `next_page` (pass it back with `--page`).
The Satellite objects behind each command, the fields returned, the Satellite
6.19 differences and the limits are in [references/api.md](references/api.md).

## Site data

Nothing about the site is in this skill. The API address, the role it needs, the
token file, the default organisation and the time zone Satellite reads times in
come from `../_site/nsls2.env` (the `SATELLITE_*` keys and the `OBS_*` token
keys), and the explanation, including who holds the role and how the read-only
account is renewed, is in `../_site/nsls2.md`, section "Red Hat Satellite". The
script reads the file as data, resolves its own path through symbolic links
first, and sends the token only to a host under the site domain. If the file or
a key is missing, say so: do not guess hosts.

## Which command answers what

| Question | Command |
| --- | --- |
| What is this host (OS, host group, content view and version, environment, last check-in, errata counts)? | `host HOSTNAME` |
| Which repositories and signing keys does this host's content offer? | `host-repos HOSTNAME` |
| Is version X of a package offered to this host? | `installable HOSTNAME PACKAGE [--version V]` |
| What security fixes apply to the host, and how many can it install? | `errata HOSTNAME [--type security]` |
| What is published, and where? | `content-views`, `cv-versions VIEW`, `lifecycle-envs` |
| Is a repository or kickstart tree synced, and with which key? | `repos [--name T] [--product P]`, `kickstart-repos` |
| Why can a listed package not be downloaded? (download policy) | `repo REPOSITORY` |
| Which signing keys does Satellite hold? Does one contain a given key? | `content-credentials`, `content-credential NAME` |
| How is a host group set up? | `hostgroups`, `hostgroup TITLE [--page N]` (50 parameters per page) |
| Which kickstart and finish templates does an OS use? What do they do? | `os-templates OS`, `templates`, `template NAME` |
| Did a sync or publish fail, or is one running? | `tasks [--result error] [--state running] [--since 24h]` |

## Rules

- **Read-only, one API.** There is no way to create, edit, sync, publish,
  promote, reboot, run a remote job or delete, and none must be added. If the
  user wants a change, write the exact steps (or a hammer or API command) for
  them to run themselves. The script refuses any path off its list and takes the
  host only from the site file. Never try a host's `enc`, facts, users, settings
  or tokens, and never call Satellite directly.
- **Never print the token** or put it on a command line. It is in the file named
  by the site data under `${N2SN_CREDS_DIR:-$XDG_RUNTIME_DIR/nsls2/creds}`; do
  not `cat` it. Do not ask the user to paste it, and never try to create or
  refresh one yourself.
- **Secrets are masked, not absent.** Parameter values, passwords, tokens, crypt
  hashes and credentials inside template text are replaced by `[redacted]` on a
  best-effort basis. If a value still looks like a secret, do not repeat it:
  tell the user and say where it is (template name and line).
- **Templates are provisioning internals.** Read one only to answer the question
  (for example what `%post` does). Summarise instead of pasting a whole
  template, and do not copy template text into public repositories.
- **Keep it small.** Each command makes one to four requests and the script
  stops at eight, retries included, with at most 30 seconds of waiting before
  retries in all. Start with `status`, `host` or a name filter, not a full
  listing; do not loop over many hosts or pages without the user's agreement.
  `--limit` caps a page at 50. The API limits each source address as well.
- **Hosts with several content views.** A Satellite 6.19 host can have more than
  one content view and environment pair. `host-repos` and `installable` read
  every pair (up to three) and answer per pair under
  `content_view_environments`. A host with more is refused, never answered in
  part: name one with `--pair LABEL` (labels are in the refusal and in `host`).
- **Check what the answer is.** `installable` and `host-repos` describe what the
  host's content view and environment *offer*, not what is installed or what the
  host's repo files say. A package that is *listed* may still fail to download:
  look at `repo REPOSITORY` (`download_policy: on_demand` with
  `mirroring_policy: additive` keeps listing packages the upstream has removed)
  and at the promoted content view version (`host`). `last_checkin` is the last
  time the host contacted Satellite. Say which one you used.
- **Content goes to the model.** Hostnames, IP addresses and configuration are
  internal; the NSLS-II AI policy still applies. Use only what the question
  needs.

## Errors

- **Token missing, unreadable or expired:** the message names the helper the
  user runs on the host (from the site file). The token lasts about an hour; ask
  for a refresh, do not try to sign in, and restart the command afterwards.
- **401 "Token rejected":** the token is invalid or expired; same remedy.
- **401 "Satellite refused the credential that the API uses":** the read-only
  account behind the API has an expired credential. The user's own token is fine
  and refreshing it will not help. Tell the user; an administrator renews it.
- **403 "your account lacks the ... role":** the signed-in user does not hold
  the role named in the site file. Report it; retrying will not help, and do not
  look for a way round it.
- **403 "lacks the ... scope":** the token is not a user token for the API;
  refresh it.
- **403 "Satellite denied this request":** the read-only account's role does not
  cover that object. Report it.
- **404:** the name is wrong, the object is in another organisation, or the path
  is not one the API publishes.
- **Several organisations:** the site file sets a default; pass `--org NAME` for
  another one.
- **503 or a connection error:** the API or Satellite is down or restarting. Say
  so; do not hammer it.
- **Some Katello endpoints changed names between Satellite versions** (`rpms`
  and `packages`, `content_credentials` and `gpg_keys`). The script tries the
  new name first and falls back on a 404. A command that fails with an
  unexpected field or path is likely a version difference: note it in
  `references/api.md`.

## Self-Improvement

After using this skill:

1. **If a command failed against the real server** (a field, path or search
   syntax that differs on this Satellite version): fix
   `scripts/satellite_read.py`, add a test with the real shape in
   `tests/test_satellite_read.py`, and record the version in
   `references/api.md`.
2. **If a question needed a lookup the commands cannot do**: add a command only
   if it is a safe `GET` on an object that holds no secrets, add its path to
   `ALLOWED` **and to the list of paths that the API in front of Satellite
   publishes** (the site notes say where that list is kept; the two must stay
   identical), and add a test that proves nothing else opened up.
3. **If a secret got through the masking**: add its pattern to `TEXT_MASKS` or
   `SENSITIVE_KEY` with a test, and tell the user so the secret can be rotated.
4. **If a workaround was needed**: write it next to the guidance it changes.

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
