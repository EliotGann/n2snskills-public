# AAP API notes

What `scripts/ansible_read.py` calls, the fields it prints and what it leaves
out. Source: the Red Hat documentation of the automation controller API in
Ansible Automation Platform 2.6 (controller 4.7), and the live controller
(4.7.8, behind platform gateway 2.6). The commands were run against the live
controller through the HAProxy route on 18 November 2026; "Checked against the
live controller" lists what that showed and "Still not checked" what it did not.

The skill talks to `/api/controller/v2/` only. AAP 2.6 also serves it as the
legacy `/api/v2/`, which Red Hat deprecates; the platform gateway paths
(`/api/gateway/v1/`) hold users, teams, tokens and authenticators and are not
used.

## Paths (all `GET`)

| Command | Path | Parameters the script sends |
| --- | --- | --- |
| `status` | `/ping/` | none |
| `jobs` | `/jobs/` | `order_by=-id`, `page_size`, and from the options `status__in`, `job_template`, `name__icontains`, `limit__icontains`, `created_by__username`, `created__gt` |
| `job` | `/jobs/<id>/` | none |
| `job-events` | `/jobs/<id>/job_events/` | `event__in=runner_on_failed,runner_on_unreachable,runner_item_on_failed,runner_on_async_failed,error`, `order_by=counter`, `page_size` |
| `job-hosts` | `/jobs/<id>/job_host_summaries/` | default (two requests): `failed=true`, `order_by=host_name`, `page_size` for the problem hosts, then `page_size=1` for the total; with `--all` (one request): `order_by=host_name`, `page_size=200` |
| `job-stdout` | `/jobs/<id>/stdout/` | `format=json`, `start_line`, `end_line` (one or two requests: line 0 to 1 to learn the length, then the window, unless the probe already holds the whole output; a tail window starts 100 lines above the lines asked for, so that a private key that starts above them is seen whole and masked) |
| `workflow-job` | `/workflow_jobs/<id>/` and `/workflow_jobs/<id>/workflow_nodes/` | `order_by=id`, `page_size=200` |
| `host` | `/hosts/` then `/hosts/<id>/job_host_summaries/` | `name=<exact>` with `order_by=id` (else `name__icontains`), then `order_by=-id`, `page_size`; a name found in several inventories is said, and the first is shown |
| `templates` | `/job_templates/` or `/workflow_job_templates/` | `order_by=name`, `name__icontains`, `page_size` |
| `template` | `/job_templates/<id>/` or `/workflow_job_templates/<id>/` | none |
| `schedules` | `/schedules/` | `order_by=next_run`, `enabled=true` (not with `--all`), `page_size` |
| `projects` | `/projects/` | `order_by=name`, `name__icontains`, `page_size` |
| `project-updates` | `/project_updates/` | `order_by=-id`, `project`, `status__in`, `page_size` |
| `inventory-sources` | `/inventory_sources/` | `order_by=name`, `name__icontains`, `page_size` |
| `instances` | `/instances/` | `order_by=hostname`, `page_size=200` |

The script's `ALLOWED` list and the `path_reg` list of the gateway's access rule
for this skill (named in the site notes) are the same list. Change both
together:

```text
^/api/controller/v2/ping/$
^/api/controller/v2/jobs/$
^/api/controller/v2/jobs/[0-9]{1,10}/$
^/api/controller/v2/jobs/[0-9]{1,10}/(job_events|job_host_summaries|stdout)/$
^/api/controller/v2/workflow_jobs/[0-9]{1,10}/$
^/api/controller/v2/workflow_jobs/[0-9]{1,10}/workflow_nodes/$
^/api/controller/v2/(job_templates|workflow_job_templates)/$
^/api/controller/v2/(job_templates|workflow_job_templates)/[0-9]{1,10}/$
^/api/controller/v2/(schedules|projects|project_updates|inventory_sources|hosts|instances)/$
^/api/controller/v2/hosts/[0-9]{1,10}/job_host_summaries/$
```

Not published, on purpose:

- Everything that writes: `POST` to `.../launch/`, `.../relaunch/`,
  `.../cancel/`, `.../schedules/` and every other collection, `PATCH`, `PUT` and
  `DELETE`. The API passes `GET` only. Behind it, the AAP user holds only a read
  role and its token has the `read` scope. The role is the boundary: a token
  scope alone did not stop a write on a gateway older than 2.6.20260106
  (CVE-2025-14025, RHSA-2026:0360: a read-scoped token could write to the
  controller as far as the user's role allowed), so the gateway has to be at or
  after that patch and the user must hold no role above read.
- `/api/gateway/` (users, teams, tokens, authenticators, role assignments,
  settings, activity stream).
- `/credentials/`, `/credential_types/`, `/users/`, `/teams/`,
  `/organizations/`, `/settings/`, `/activity_stream/`, `/ad_hoc_commands/`,
  `/inventories/`, `/notification_templates/`.
- `/hosts/<id>/`, `/hosts/<id>/ansible_facts/`, `/hosts/<id>/variable_data/`:
  host variables and facts hold values that no skill question needs. The
  `/hosts/` list does carry `variables` in each record; the script does not
  print it.
- Detail paths of projects, schedules and inventory sources (a project URL can
  hold a user name and password, schedules hold `extra_data`, inventory sources
  hold `source_vars`): the lists give what the questions need.

## Fields printed (a whitelist)

Every command prints fields named in the script, never the raw record. What the
controller returns and the script drops: `extra_vars`, `job_env`, `job_args`,
`artifacts`, `survey_spec`, `webhook_key`, `scm_url` user information, host
`variables`, schedule `extra_data`, `source_vars`, credential references beyond
their names.

| Object | Printed |
| --- | --- |
| Job | `id`, `name`, `status`, `failed`, `started`, `finished`, `elapsed`, `launch_type`, `job_type`, `limit`; for one job also `playbook`, `scm_branch`, `scm_revision`, `execution_node`, `controller_node`, `forks`, `verbosity`, `job_explanation`, `result_traceback` (masked, cut at 2000 characters), the host counts (`summary_fields.host_status_counts`, or the top-level field of that name), the workflow that started it (`summary_fields.source_workflow_job`, or `workflow_job_id`), and from `summary_fields` the names of the template, inventory, project, instance group and the launching user |
| Job event | `counter`, `event`, `host_name`, `play`, `role`, `task`, `event_data.ignore_errors`, whether the result was censored by `no_log`, and from `event_data.res` only `rc`, `msg` and `stderr` (masked, cut at 300 characters). For an `error` event with no result, the event's own output (masked, cut) stands for `msg`. Only `runner_on_failed`, `runner_on_unreachable`, `runner_item_on_failed`, `runner_on_async_failed` and `error` are kept, whatever the controller answered |
| Host summary | `host_name`, `failed`, `dark` (unreachable), `ok`, `changed`, `failures`, `skipped`; for `host`, also the job's `id`, `name` and `status` from `summary_fields.job` and the time the result was recorded (`created` or `modified` of the summary: the summary's job record has no finish time). The unreachable state comes before failed |
| Workflow node | `id`, the template name and type, the job `id`, `status` and `elapsed` from `summary_fields.job`, whether the node was not run |
| Template | `id`, `name`, `description`, `job_type`, `playbook`, `limit`, `status`, `last_job_run`, `last_job_failed`, `next_job_run`, inventory and project names; for one template also `forks`, `verbosity`, `become_enabled`, `survey_enabled`, `ask_*_on_launch`, `timeout`, credential names and labels |
| Schedule | `id`, `name`, `enabled`, `next_run`, `rrule` (cut at 160 characters), the template name and type |
| Project | `id`, `name`, `scm_type`, `scm_branch`, `status`, `last_job_run`, `last_job_failed`, `scm_url` without user information, the first 12 characters of `scm_revision` |
| Project update | `id`, `name`, `status`, `failed`, `started`, `finished`, `elapsed`, `job_explanation`, project name |
| Inventory source | `id`, `name`, `source`, `status`, `last_updated`, `last_job_failed`, inventory name |
| Instance | `id`, `hostname`, `node_type`, `enabled`, `capacity`, `consumed_capacity`, `percent_capacity_remaining`, `jobs_running`, `version`, `errors` |

Masked text: passwords, secrets, tokens, API keys, credentials and PSKs given as
`name=value` or `"name": "value"`, with a prefix or a short suffix on the name
(`AWS_SECRET_ACCESS_KEY`, `DB_PWD`, `password_confirm`) and with escaped JSON
quotes; a quoted value is masked up to its closing quote, spaces included, and
any other value up to the next white space. Also `Bearer` and `Authorization`
values, JWT-shaped strings, private key blocks, Ansible Vault blocks, the
password (or a token alone) in `scheme://user:password@host`, and a password
given as `--password VALUE`, `sshpass -p VALUE` or `curl -u USER:PASSWORD`, also
when a failed task printed the command as a list (the whole element after the
option is masked, spaces included). Terminal colour and other control codes are
removed. The same masking is applied to every string printed, in text and in
`--json`, and to the part of an error answer that is printed (on standard
error).

Every string in the answer is masked once more when it is printed (lists and
objects in `--json` too), so a field that a command passed on as it was cannot
carry a secret out. A window of console output that starts inside a private key
block or an Ansible Vault block has the part at its start masked too: a key
whose BEGIN line is within 100 lines above the window, a block end with no
start, a vault block's leading lines, and three or more leading lines of base64
(the body of a key whose start is further up and whose end has not been printed
yet). That is a heuristic: a key body shorter than three lines, or one that
begins in the middle of a window, is not found. The masking is by pattern, not
by understanding: a secret that is not named (a bare token on a line of its own,
a secret in a password-manager format) is not found either. That is why the role
is limited to administrators.

In `job-stdout` masking keeps the number of lines: a block that spans several
lines becomes one marker line for each line it took, so `--lines N` is the last
N lines of the output and not the last N lines after masking.

## Limits

- `page_size` is at most 200 (the controller's own limit); the first page only
  is read, and the script says how many more exist.
- `job-stdout`: at most 1000 lines (plus 100 read above a tail window for the
  masking), each cut at 500 characters with a mark, and the length is learned
  first so that a long job is never read whole. AAP itself reads the stored
  output of the job for each request, so the second request can be slow for a
  very long job; a request that takes over 60 s ends with a time-out message.
- The shared library refuses an answer over 100 MiB, makes at most one request
  per 0.1 s after the first two, and gives each request 60 s.
- The API counts the requests of each source address (`rate_limit: 100` per 10
  s). The first rollout runs in report mode, as for the other read-only APIs: it
  logs and marks a request over the limit and does not refuse it yet.

## Checked against the live controller

Run on 18 November 2026 with the user's Entra token through HAProxy, and with
the probe that signs in as the read-only user. The read-only user holds only the
Organization Audit role on the `NSLS2` organization (nine permissions, all
`view_*` or `audit_organization`), is not a superuser and not a system auditor,
and has one token with the scope `read`.

- **Filters work:** `status__in` and `order_by` on jobs, `created__gt` with an
  ISO 8601 time, `limit__icontains`, `created_by__username`, `status__in` on
  project updates, `enabled` on schedules, `name__icontains` on job templates
  and `name` on hosts. `job-events` with `event__in` returns the failed tasks.
- **Console output:** `format=json` with `start_line` and `end_line` gives
  `range.absolute_end` and `content`. A tail window of five lines of a 58 line
  job returned five lines, and the head and tail windows of other jobs matched
  their line counts. A large job (a certificate renewal) was refused with the
  "standard output too large" text that the script maps to its own message.
- **Roles:** Organization Audit covers job events, host summaries, console
  output, workflow nodes, `project_updates`, schedules, inventory sources and
  hosts. `instances` is **not** covered: `/instances/` answers 200 with no
  nodes, so `instances` prints "0 nodes" and says so. `status` lists the nodes
  from `ping/`, which works.
- **Shapes:** a job record carries `summary_fields` with the host counts (the
  command prints `hosts: failures N`), `source_workflow_job` or
  `workflow_job_id` for a job started by a workflow (printed as "part of
  workflow job N"), and `extra_vars` and `artifacts`, which the script drops.
  Workflow nodes carry `summary_fields.job` (with `elapsed` and `status`) and
  `unified_job_template`; a node of type `project_update` has no job.
- **`no_log`:** a task whose result `no_log` hides shows as "result hidden by
  no_log".
- **IDs:** the `(workflow)` tag in the jobs list means that the job was started
  by a workflow, and its ID is a job ID. Give `workflow-job` the workflow's own
  ID (`part of workflow job N` in `job` output); a job ID gives "Not found".
- **Route:** HAProxy accepts the Entra token and role, sends the read-only
  user's token to AAP with the `Host` header rewritten, and the gateway accepts
  it. Without a token HAProxy answers `401` with a JSON `invalid_token` body.
- **What else the user can see:** the probe lists, for information, 63
  credentials, 120 users, 1 organization, 15 inventories and 102 gateway users
  (the gateway also lists other people's tokens: names and scopes, not values).
  None of these paths is published by HAProxy, and the activity stream answers
  `503`. This is why the Entra role stays limited to administrators.

## Still not checked

1. That ignored task failures and the `error` event appear among the events that
   `event__in` returns (the AWX source says a failure that the playbook ignores
   keeps the event type `runner_on_failed`).
2. That `failed=true` on host summaries finds unreachable hosts as well as
   failed ones (AWX sets `failed` when a host failed or was unreachable), and
   that `dark` is the unreachable count. No job with an unreachable host was
   read.
3. The shape of AAP's own `401` and `403` bodies (a JSON body with `detail`) for
   a token that AAP, and not HAProxy, refuses. It matters when the read-only
   token expires (18 November 2027): the script reads a `401` without `detail`
   as the user's own token being refused.
4. Whether AAP answers `ping/` without a token directly. Through HAProxy it
   always needs the Entra token, so `status` shows that the route works and
   `jobs --max 1` shows that the read-only token works.
