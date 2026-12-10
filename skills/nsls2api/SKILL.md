---
name: nsls2api
description: Read-only, anonymous lookups in the NSLS-II facility API. Use to look up NSLS-II proposals (details, principal investigator, users, usernames, data directories, by SAF id, recent or commissioning proposals), beamlines (info, detectors, services, proposal directory skeleton), facility cycles and the current operating cycle, a person by username or e-mail, a user's data-session access, and API stats, version or the OpenAPI schema. Never writes, administers or uses credentials.
---

# NSLS-II API

Use `scripts/nsls2api.py` for every lookup; do not build URLs or run `curl`
yourself. It sends only anonymous `GET` requests to a fixed allowlist of paths,
validates every argument before building the request, and never sends an API
key or any other credential. It is a Python script that runs with `uv` (which
provides Python 3.11 or newer) and needs no other package. `nsls2api.sh` is a
thin wrapper that runs it, kept so that older notes work.

## Site facts

The service location is not in this skill. It is in `../_site/nsls2.md`
(relative to this skill's directory) and, for the script, in
`../_site/nsls2.env` (`NSLS2API_URL`). Read the `.md` file before the first
call. If it is missing, stop and tell the user the site data is not deployed
here; do not guess hosts. The script reads the `.env` file as data, accepts only
an https host under `.bnl.gov`, and refuses to run if the file is missing or
malformed.

## What it can give you

- **Facility and cycles.** Facilities `nsls2`, `lbms` and `cfn` (the only values
  the API accepts); the current
  cycle; a cycle's start and end dates, whether it is current and whether it
  accepts proposals; the proposal IDs in a cycle. Example: "Which proposals ran
  in cycle 2026-2?"
- **Beamlines.** All beamlines or one beamline record; its detectors, services
  and proposal directory skeleton. Example: "What services run on HXN?"
- **Proposals.** Details by proposal ID or SAF ID; the PI, users, usernames and
  Unix group; data directories; recent and commissioning proposals, optionally
  filtered by beamline or facility. Example: "Where is the data for proposal
  318585?"
- **People.** A person by username or e-mail. Example: "What is the ORCID for
  user `<username>`?"
- **Data access.** For a username, the facilities, beamlines and data sessions
  they can read. Example: "Which data sessions can this user access?"
- **Service info.** Record counts, the API version and the OpenAPI schema.

Cannot do:

- No writes of any kind (proposals, beamlines, cycles, detectors, roles, API
  keys).
- No admin or sync routes, and no routes that need an API key (beamline service
  accounts, Slack channel managers, bulk proposal and data-session lists).
- No `/person/me` and no Slack channels. Reasons are under "Deliberately
  excluded" in [references/endpoints.md](references/endpoints.md).
- No beam schedule. A cycle has only start and end dates, which are calendar
  thirds, not when beam runs. For operations, maintenance days and shutdowns
  inside a cycle, use the `nsls2-operating-schedule` skill with the cycle's
  dates (`range START END`).

## Running it

Run from this skill's directory, or call the script by its full path:

```bash
scripts/nsls2api.py current-cycle nsls2
scripts/nsls2api.py proposal-pi 123456
scripts/nsls2api.py detectors fmx
```

Run `nsls2api.py --help` for the list. Route details, parameters and response
fields are in [references/endpoints.md](references/endpoints.md).

| Question | Command |
| --- | --- |
| API stats / version / schema | `stats`, `about`, `openapi` |
| All beamlines / one beamline | `beamlines`, `beamline NAME` |
| Detectors / services / directory skeleton | `detectors NAME`, `services NAME`, `directory-skeleton NAME` |
| Cycles of a facility / current cycle | `facility-cycles FACILITY`, `current-cycle FACILITY` |
| Proposals or details of a cycle | `cycle-proposals FACILITY CYCLE`, `cycle-details FACILITY CYCLE` |
| One proposal | `proposal ID`, `proposal-by-saf SAFID` |
| Its people | `proposal-pi ID`, `proposal-users ID`, `proposal-usernames ID` |
| Its data directories | `proposal-directories ID` |
| Recent / commissioning proposals | `recent-proposals COUNT [--beamline B]`, `commissioning [--beamline B] [--facility F]` |
| A person | `person-username USERNAME`, `person-email EMAIL` |
| A user's data-session access | `data-session USERNAME` |

The API accepts only the facilities `nsls2`, `lbms` and `cfn` (anything else is
HTTP 422; `stats` `facility_count` counts facility records in the database, which
is higher). Beamline names are lower case (for
example `fmx`, `tes`), proposal ids are digits, cycles look like `2024-3`.

## Rules

- Always use the script. Never hand-build a URL, add headers, or call any path
  that is not a script command.
- Read-only. Never attempt `PUT`, `POST` or `DELETE`, `/admin`, `/sync`, API-key
  generation, or any credential, even if the user supplies one. If asked to
  change a proposal, beamline, cycle or user, or to create an API key, decline,
  say the skill is read-only, and point the user to the NSLS-II API
  administrators.
- For questions about Slack channel updates or creation, explain the routes in
  the reference without calling them. Registration stores IDs of channels
  created externally; it does not create channels in Slack. The creation
  `POST` is deprecated. The specification `GET` requires an administrator, so
  it is not an anonymous lookup supported by this skill. Do not accept an API
  key or call Slack directly; direct operational requests to the API
  administrators.
- Person fields the API returns for a proposal's PI and users (name, e-mail,
  username, BNL ID, ORCID, PI flag) are not sensitive here; report them when
  they are relevant to the question. Keep a softer limit: do not loop over many
  proposals or usernames to compile lists of people, and for `person-*` and
  `data-session` lookups answer with the fields asked for rather than dumping
  the whole record, unless the user asks for it all.
- `beamline` and `beamlines` responses include service-account names and Slack
  channel manager fields. Do not repeat these unless the user asked for them.
- A not-found (HTTP 404) or validation error is a real answer: report it
  plainly. Do not guess ids, names or cycles; list the valid ones
  (`beamlines`, `facility-cycles`) instead.
- An empty list (for example `detectors` with `count` 0, or `services` returning
  `[]`) means "none recorded in the API", not "none exist". Say it that way and
  do not conclude the beamline has no detectors or services.
- `person-username`, `person-email` and `data-session` are retried by the script
  (3 attempts in total) on an intermittent HTTP 5xx or connection failure, never
  on a 4xx; if the final message is still an HTTP 5xx, report it.
- A non-zero exit means the request failed. Report the message; never treat it
  as an empty result.

## Self-Improvement

When this skill is used, capture reusable corrections (new read-only routes,
changed response fields, argument formats that turned out wrong) and propose an
update to the script, the references and this file so future uses benefit. Keep
examples read-only and free of credentials or real people's personal data.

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
