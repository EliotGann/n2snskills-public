# satellite-read: commands, API requests and permissions

Every call is a `GET` to the read-only Satellite API (`SATELLITE_API_URL` in
`_site/nsls2.env`) with `Authorization: Bearer <Entra access token>`. The API
checks the token and the role named by `SATELLITE_API_ROLE`, then calls
Satellite with a read-only account, so no Satellite credential is on this
machine. Foreman's API is under `/api/`, Katello's content API under
`/katello/api/`, and tasks under `/foreman_tasks/api/`. A command makes one to
four requests; the script stops at eight HTTP requests, **retries included**,
and pauses 0.2 s between requests. `per_page` is at most 50. Retries (at most
three attempts per call, and 30 s of waiting before retries for the whole
command) happen only for 429, 500, 502, 503, 504 and connection errors.

Checked against Satellite **6.19.5** (Foreman 3.18.0.14) on 2026-11-04, with a
read-only user: the host shape, the errata and task queries and the repository
fields below. Differences found then are listed under "Satellite 6.19".

## Two layers of access control

1. **The API in front of Satellite** (the site notes say where it runs and where
   its configuration is kept): valid Entra token, the required role, `GET` only,
   and only a list of path patterns. Anything else is a `404` or `405` from the
   API, a missing or bad token a `401` with `{"error":"invalid_token"}`, a
   missing role a `403` with the JSON body `{"error":"forbidden"}` (a Satellite
   `403` has an `error` object instead, which is how the script tells them
   apart).
2. **This script**: the same path list (`ALLOWED` in
   `scripts/satellite_read.py`). Keep the two lists identical: the API's
   configuration and this file are changed together.

## Permissions (Viewer role)

All commands need only read permissions that the built-in **Viewer** role
includes (`view_hosts`, `view_hostgroups`, `view_provisioning_templates`,
`view_operatingsystems`, `view_organizations`, the Katello `view_*` permissions,
`view_foreman_tasks`). A Satellite 403 names the missing permission. If
`template` or `hostgroup` give 403, the role was narrowed too far for the
provisioning questions; widen it rather than using a more powerful user. A user
can see several organisations; `SATELLITE_ORG` in the site file names the
default, `--org` overrides it, and the environment never chooses one. A name
that matches more than one organisation (one's name is another's title) is
refused with the ids instead of picking the first.

## Commands

| Command | Requests | Notes |
| --- | --- | --- |
| `status` | `/api/status`, `/api/organizations` | version, visible organisations and when the token expires; proves the token and its role work |
| `host HOSTNAME` | `/api/hosts/HOSTNAME` | allow-listed fields only; content view, environment and version from the nested `content_view`, `lifecycle_environment` and `content_view_version` of `content_facet_attributes`; `subscription` block |
| `host-repos HOSTNAME [--pair LABEL]` | host, then `/katello/api/repositories?organization_id&content_view_id&environment_id` once per content view environment of the host | repositories of the host's content view in its environment, with `gpg_key`; a host with several pairs is answered per pair under `content_view_environments`, and one with more than three is refused unless `--pair` names one |
| `installable HOSTNAME PKG [--version V] [--pair LABEL]` | host, then `/katello/api/rpms` (falls back to `/katello/api/packages`, remembered for the rest of the command) with `content_view_version_id` of the pair and `search=name = "PKG"`, once per pair | the packages of the host's content view version in its environment, so the list holds only what the host is offered; each pair reports its `content_view_version`, and a pair without a version id is refused rather than listed without a filter; the paging envelope (`total`, `matching`, `page`, `per_page`, `next_page`) like every list command, sorted newest first within a page by RPM order (epoch, then version, then release, compared as rpm does, so 1.10 is newer than 1.9) |
| `errata HOSTNAME [--type T]` | host (for its id), `/katello/api/errata?host_id=ID&errata_restrict_applicable=true`, and the same with `errata_restrict_installable=true` and `per_page=1` | applicable errata, newest first within the page, and how many are installable from the host's content view |
| `content-views` | `/api/organizations` (if no `--org` or site default), `/katello/api/content_views?nondefault=true` | |
| `cv-versions VIEW` | organisations, `content_views?search=name = "VIEW"` (skipped for an id), `content_view_versions?content_view_id=` | |
| `lifecycle-envs` | organisations, `/katello/api/environments` | |
| `repos [--name T] [--product P]` | organisations, `/katello/api/repositories?search=` | `name ~ "T"`, `product = "P"`, joined by `and`; the list shows `mirroring_policy` but not `download_policy` |
| `repo NAME` | organisations, list (to find the id, skipped for an id), `/katello/api/repositories/ID` | one repository with `download_policy` (`on_demand`, `immediate` or `streamed`), `mirroring_policy`, upstream URL (credentials masked) and last sync |
| `kickstart-repos` | organisations, `/katello/api/repositories?search=name ~ "Kickstart"` | the trees installs boot from |
| `content-credentials` | organisations, `/katello/api/content_credentials` (falls back to `/gpg_keys`) | names, ids and types only |
| `content-credential NAME [--show-content]` | organisations, list (to find the id), `/content_credentials/ID` | reports the number of `BEGIN PGP PUBLIC KEY BLOCK` blocks and a SHA-256 of the text; the text only with `--show-content`; withheld if it holds a private key marker |
| `hostgroups` | `/api/hostgroups` | |
| `hostgroup TITLE [--page N]` | `/api/hostgroups?search=title = "TITLE"` (skipped for an id), `/api/hostgroups/ID`, `/api/hostgroups/ID/parameters` (50 per page) | parameter values masked when the name looks secret or the parameter is hidden; `parameters_total` and `parameters_next_page` say when there are more than one page, and the note says so, so an absent setting is never concluded from page 1 alone |
| `os-templates OS` | `/api/operatingsystems?search=title ~ "OS"`, `/api/operatingsystems/ID/os_default_templates` | one match needed, otherwise it lists candidates |
| `templates [--kind K] [--name T] [--snippets]` | `/api/provisioning_templates?search=` | list only (names and kinds); snippets hidden unless asked |
| `template NAME` | `/api/provisioning_templates?search=name = "NAME"` (skipped for an id), `/api/provisioning_templates/ID` | body cut at 20000 characters unless `--full` (at most 200000); secret-looking values masked; works for snippets too |
| `tasks [--result R] [--state S] [--since 6h]` | `/foreman_tasks/api/tasks?order=started_at DESC&search=started_at > "CUTOFF" ...` | `--since` is a search term, default `7d`; `CUTOFF` is in `SATELLITE_TIMEZONE`; tasks that never started are not listed |

## Satellite 6.19

- **Host content view.** `content_facet_attributes` has no flat
  `content_view_id` or `content_view_name` any more. It holds `content_view` and
  `lifecycle_environment` (objects with `id` and `name`), `content_view_version`
  (for example `"65.0"`) with `content_view_version_id` and
  `content_view_version_latest`, and a list `content_view_environments` (one
  entry per content view and environment pair, `label` such as
  `Production/RHEL10`; a host can have several). The script reads the nested
  fields first and falls back to the flat ones of older versions. `host` lists
  the pairs only when a host has more than one. The nested `content_view` is
  only the first pair, so `host-repos` and `installable` use the whole list: a
  query for the first pair alone would silently leave out what the other pairs
  offer.
- **Errata.** `/api/hosts/<name>/errata` answers `404` for a name, and `200`
  with nothing for an id. The working call is
  `/katello/api/errata?host_id=<id>`; `errata_restrict_applicable=true` lists
  what applies to the host and `errata_restrict_installable=true` what its
  content view and environment offer (zero when the content is behind). The type
  filter is `search=type = security`; a plain `type=security` parameter is
  ignored.
- **Tasks.** `order` is honoured only together with a `search`. Without one,
  tasks that never started come first and the newest are far away. A bound on
  `started_at` removes those. Satellite reads the time in the search term in its
  own time zone (`SATELLITE_TIMEZONE` in the site file), not UTC: a UTC cutoff
  matches nothing recent.
- **Hidden parameters.** The flag is `hidden_value?` (with the question mark);
  the older `hidden_value` is gone. The script reads both. Satellite masks a
  hidden parameter's value (all asterisks) for a user without `edit_params`, and
  the script redacts it as well. A parameter that is not hidden is returned in
  full to anyone with `view_params`, whatever its name; the script masks
  secret-looking names, a direct API caller gets no such help.
- **Package list filters.** `/katello/api/rpms` (and `/packages`) ignores
  `content_view_id`, and `environment_id` narrows the list only for the Library
  environment. Sent alone with the organisation, they list every package of the
  organisation, including builds for other major releases than the host's. The
  parameter that works is `content_view_version_id`, which `content_view` of
  each pair carries (and the host's own `content_view_version_id` for a single
  flat pair). Checked on 3 December 2026 against Katello's
  `RepositoryContentController` and Satellite 6.19.5.
  `/katello/api/repositories` does honour `content_view_id` and
  `environment_id`, so `host-repos` is unaffected.
- **Repositories.** The list reply has `mirroring_policy` (`additive` keeps
  packages that the upstream has removed listed) but not `download_policy`; only
  `/katello/api/repositories/<id>` has it. A repository served `on_demand` lists
  packages that are downloaded only when a host first asks, so a listed package
  can answer `404` when the upstream has dropped it.

## Paging

List commands return `total`, `matching` (Foreman's `subtotal`), `page`,
`per_page`, `items` and `next_page` (`null` on the last page). Pass `--page N`.
`--limit` is the page size, up to 50.

## Masking

1. Field level: only chosen fields are copied from each reply, never whole
   objects.
2. Key level (everything printed): a value under a key matching `password`,
   `passwd`, `secret`, `token`, `private`, `credential`, `psk`, `crypt`,
   `api_key`, `ssh_key` or `encrypted`, or beside `hidden_value: true`, is
   `[redacted]`. (A key such as `token_expires` is therefore masked too; the
   output uses `valid_until`.)
3. Text level (`template` bodies, parameter values, repository URLs, and every
   string copied into the output): private key blocks of every kind, PGP (`...
   PRIVATE KEY BLOCK`) included, and a block that never closes is masked to the
   end of the text; `rootpw` values; `password=`, `passphrase=`, `token=` and
   `secret=` values, and the same words as long options with the value after a
   space (`--password x`); `curl -u user:pass`; `Authorization:` header values;
   `://user:pass@` credentials; crypt hashes (`$6$salt$...`); and token shapes
   that are secrets wherever they appear (GitHub, AWS access key ids, Slack,
   JWTs). The shapes in which a password turns up in a kickstart, preseed,
   cloud-init or shell snippet are covered: `rootpw` and `sshpw`, names such as
   `ROOT_PASSWORD=` and `db-password:`, `echo root:x | chpasswd` (also `<<<` and
   here-documents), `passwd --stdin`, `sshpass -p`, `mysql -pX`, `ldapsearch
   -w`, `d-i passwd/... password X`, a cloud-init `chpasswd` list, and XML
   elements such as `<user_password>`. A quoted literal is masked as a whole
   (several words, escaped quotes, or a quote that never closes). ERB references
   (`<%= ... %>`) and shell variables are kept, since they name a value rather
   than hold one. This is best effort: a secret in an unusual form can pass.
4. The text of an API error message is masked too, before it is cut to 200
   characters and printed.
5. Every string copied from Satellite into the output (names, descriptions, task
   summaries) goes through the same text masking, because people type them. A
   task summary is masked before it is cut, so the cut cannot remove the `@`
   that identifies a URL credential.

Masking happens in this script only. Someone calling the API directly sees
whatever the read-only account's role allows, which is why the role that opens
the API is held by few people (the site notes say who).

## Allow list

The script only accepts paths matching `ALLOWED` in `scripts/satellite_read.py`,
and the API in front of Satellite publishes the same patterns (the site notes
say where they are kept). Left out on purpose: host `enc`, `facts`, `power`,
`console`, `parameters` of hosts (they can hold secrets), users, personal access
tokens, settings, and every non-`GET` route. A test checks each of these is
refused.
