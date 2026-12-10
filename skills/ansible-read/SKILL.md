---
name: ansible-read
description: >
  Read-only lookups in the NSLS-II Ansible Automation Platform (AAP) through a read-only API with the user's own Entra
  token: which jobs ran, failed or are running, why a job failed (the failed tasks and hosts, the end of the console
  output), what a host's recent runs were, which templates, schedules, projects and inventory sources exist and when
  they last synced, and the state of the execution nodes. Use whenever the user asks what AAP ran or is running, why a
  baseline, update or deploy job failed, whether a host was reached, when something runs next, or whether a project
  sync failed, even if they only say "check AAP" or "look at the job". It never launches, relaunches, cancels or
  changes anything. Limited to system administrators for now. For the playbook source use the ansible repository.
---

# ansible-read

Read-only access to AAP (automation controller), so you can answer "what ran,
what failed and why?" from the real job records instead of guessing.
`scripts/ansible_read.py` sends only `GET` requests, to a fixed list of
controller API paths, to a read-only API that checks the user's Entra token and
its role before anything reaches AAP. AAP itself sees one read-only user: a
local account that holds only a read role, with a token whose scope is `read`.
The role is the boundary (see references/api.md).

Prerequisite is [uv](https://docs.astral.sh/uv/); the script uses only the
Python standard library. Run it from the skill directory:

```bash
scripts/ansible_read.py --help
scripts/ansible_read.py status
scripts/ansible_read.py jobs --failed --since 24h
scripts/ansible_read.py jobs --template 17 --max 10
scripts/ansible_read.py job 12345
scripts/ansible_read.py job-events 12345
scripts/ansible_read.py job-hosts 12345
scripts/ansible_read.py job-stdout 12345 --lines 80
scripts/ansible_read.py workflow-job 12340
scripts/ansible_read.py host xf00id1-ws2.nsls2.bnl.local
scripts/ansible_read.py templates --search baseline
scripts/ansible_read.py template 17
scripts/ansible_read.py schedules
scripts/ansible_read.py projects
scripts/ansible_read.py project-updates --failed
scripts/ansible_read.py inventory-sources
scripts/ansible_read.py instances
```

Run `jobs --max 1` first in a session: an answer proves the token, its role, the
API and the read-only user's access to AAP (`status` alone only shows that AAP
answers). Output is text, with times in US Eastern; add `--json` (before or
after the command) for the same fields as JSON. The fields, the filters and the
limits are in [references/api.md](references/api.md).

## Site data

Nothing about the site is in this skill. The API address, the role it needs, the
token file and its helper come from `../_site/nsls2.env` (the `AAP_*` keys and
the `OBS_*` token keys); the explanation, including who holds the role, is in
`../_site/nsls2.md`, section "Ansible Automation Platform". The script reads the
file as data and sends the token only to a host under the site domain. If the
file or a key is missing, say so: do not guess hosts.

## Which command answers what

| Question | Command |
| --- | --- |
| Is AAP up, and which nodes run jobs? | `status` (version, nodes, capacity and heartbeat). `instances` adds consumed capacity and errors only where the role may list instances; for the read-only user it is empty |
| What failed lately? | `jobs --failed --since 24h` |
| What is running or waiting now? | `jobs --running` |
| Why did job N fail? | `job N` (explanation, host counts), `job-events N` (the failed tasks), `job-hosts N` (the failed and unreachable hosts; `--all` for every host), `job-stdout N` (the end of the console output) |
| Did the baseline reach host X, and how did it end? | `host NAME` (its recent results). `jobs --host X` only finds jobs whose own limit names it |
| Which job template runs what? | `templates --search TEXT`, then `template ID` |
| When does something run next? | `schedules` |
| Why did a workflow stop part way? | `workflow-job N` (each node, its type and how it ended), then by the type of a failed node: `job N` for a `job`, `workflow-job N` again for a nested `workflow_job`, `project-updates` for a `project_update`, and the web interface for an inventory update, an approval or anything else |
| Is the playbook source current? | `projects`, `project-updates --failed` (a failed sync leaves jobs running old playbooks) |
| Is the inventory current? | `inventory-sources` |

Filters on `jobs` are `--status` (repeatable), `--failed`, `--running`,
`--template ID`, `--name TEXT`, `--host TEXT`, `--user NAME` and
`--since 6h|2d`. Everything else a command accepts is in `--help`.

## Rules

- **Read-only, one API.** There is no way to launch, relaunch, cancel, schedule,
  create or edit anything, and none must be added. If the user wants a job run,
  give the template and the limit and tell them to launch it in AAP. The script
  refuses any path off its list and takes the host only from the site file.
  Nothing under the platform gateway (users, tokens, settings) and no
  credential, setting, activity stream or host facts path is on the list.
- **Never print the token** or put it on a command line. It is in the file named
  by the site data under `${N2SN_CREDS_DIR:-$XDG_RUNTIME_DIR/nsls2/creds}`; do
  not `cat` it. Do not ask the user to paste it, and never try to create or
  refresh one yourself.
- **Only the fields the script prints.** The controller returns `extra_vars`,
  `job_env`, `job_args` and host `variables` in the same records, and the script
  drops them: do not try to read them another way. Free text (task messages,
  console output, explanations, tracebacks) is masked for values that look like
  passwords, tokens, private keys, vault blocks and URL credentials. That is a
  convenience, not a guarantee: if you still see something that looks like a
  secret, do not repeat it, and tell the user so it can be rotated.
- **Console output is a window, not the log.** `job-stdout` reads the last 100
  lines by default (`--lines` up to 1000, `--head` for the start) and says how
  many lines the job has. Look at `job-events` first: it names the failed task,
  host and role. Do not page through a long job. A job whose output is larger
  than the controller's display limit cannot be read this way: the command says
  so, and `job-events` is the way in.
- **Say what the answer is.** A job record is what AAP kept. Job events are
  removed by AAP's cleanup, so an old job may have none. A job with `failed`
  hosts is not the same as a job with the status `failed`. `job-events` marks a
  failure that the playbook ignored as "(ignored)"; a failure that a `rescue`
  block handled still shows as failed, so read the task before calling it the
  cause. A `no_log` task shows "result hidden by no_log": say the cause is
  hidden, do not guess it. A host name is unique only inside one inventory: if
  `host` says several hosts have the name, say which one you looked at. For the
  state of the host itself use the other skills (`mimir-metrics`, `loki-logs`);
  AAP only shows what Ansible saw.
- **Report times in Eastern**, as the script prints them. Say "created" or
  "started" as the column says: a job that waited in the queue has an earlier
  creation time.
- **Keep it small.** Each command makes one or two requests. `--max` (at most
  200; the default is 25 for a list of jobs, templates, schedules, projects or
  sources, and each command's `--help` gives its own) caps a list; add a filter
  before raising it. Do not loop over many jobs or poll a running one: the API
  counts the requests of each source address and, once it enforces the limit,
  will refuse them.
- **Content goes to the model.** Job names, hosts, task messages and console
  output are internal; the NSLS-II AI policy still applies. Use only what the
  question needs.
- **Limited to system administrators for now.** The role is held by the sysadmin
  group only. If the user lacks it, say so and stop; do not look for a way round
  it.

## Errors

- **Token missing, unreadable or expired:** the message names the helper the
  user runs on the host (from the site file). The token lasts about an hour; ask
  for a refresh, do not try to sign in, and restart the command afterwards.
- **401 "Token rejected":** your token is invalid or expired; same remedy.
- **401 "AAP refused the credential ... read-only user":** the long-lived token
  the API holds for AAP has expired. Refreshing your own token will not help;
  tell the user, the AAP administrators renew it.
- **403 "your account lacks the ... role":** the signed-in user does not hold
  the role named in the message (from the site file). Report it; retrying will
  not help.
- **403 "the token lacks the ... scope":** the token is not a user token for the
  API; refresh it.
- **403 "AAP denied this request ... roles do not cover it":** the read-only
  user has no read role on that object (for example another organisation's
  template). Report it to the user; retrying will not help.
- **404:** an ID that does not exist or that the read-only user cannot see, a
  path the API does not publish, or the API is not deployed (or its DNS name
  does not exist) yet; the message says which.
- **429:** the API's rate limit; wait a minute and ask for less.
- **503 or a connection error:** the API or AAP is down or restarting. Say so;
  do not hammer it.

## Self-Improvement

After using this skill:

1. **If a command failed against the real server** (a field, filter or shape
   that differs): fix `scripts/ansible_read.py`, add a test with the real shape
   in `tests/test_ansible_read.py`, and record the controller version in
   `references/api.md`. The items listed there under "Still not checked" are the
   likeliest.
2. **If a question needed a lookup the commands cannot do**: add a command only
   if it is a safe `GET`, add its path to `ALLOWED` **and to the `path_reg` list
   of the API in front of AAP** (the site notes say where that list is kept; the
   two must stay identical), print only fields that are named in the script, and
   add a test that proves nothing else opened up.
3. **If a secret got through the masking**: add the pattern to `MASKS` with a
   test whose value is put together while the test runs (so that no file holds a
   secret), and tell the user to rotate the value.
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
