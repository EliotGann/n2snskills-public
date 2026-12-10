# Endpoints used by `nsls2api.py`

Paths are relative to the service base URL in `../../_site/nsls2.env`. All are
anonymous `GET`. Everything is under `/v1` except `openapi`. Source of truth:
the service's route modules (`api/v1/*.py`) and models (`api/models/*.py`).

| Command | Path | Notable response fields |
| --- | --- | --- |
| `stats` | `/v1/stats` | `facility_count`, `proposal_count`, `beamline_count`, `commissioning_proposal_count`, `*_data_health`, `*_proposals_per_cycle` |
| `about` | `/v1/about` | `description`, `version` |
| `openapi` | `/openapi.json` (root) | OpenAPI schema; `paths` lists every route |
| `beamlines` | `/v1/beamlines` | list of beamlines |
| `beamline NAME` | `/v1/beamline/{name}` | beamline record (404 if unknown) |
| `detectors NAME` | `/v1/beamline/{name}/detectors` | `detectors[]` (`name`, `description`, `directory_name`, `granularity`, `manufacturer`), `count`; the list can be empty (`count` 0), for example `fmx` and `hxn` at the time of checking |
| `services NAME` | `/v1/beamline/{name}/services` | bare JSON list (not an object) of services (`name`, `host`, `port`, `uri`, `used_in_production`); `[]` is common, for example `hxn` and `tes` at the time of checking (404 if unknown) |
| `directory-skeleton NAME` | `/v1/beamline/{name}/directory-skeleton` | `directory_count`, `directories[]` (`path`, `owner`, `group`, `users`, `groups`) |
| `facility-cycles F` | `/v1/facility/{f}/cycles` | `facility`, `cycles[]` |
| `current-cycle F` | `/v1/facility/{f}/cycles/current` | `facility`, `cycle` |
| `cycle-proposals F C` | `/v1/facility/{f}/cycle/{c}/proposals` | `cycle`, `count`, `proposals[]` (ids) |
| `cycle-details F C` | `/v1/facility/{f}/cycle/{c}/details` | `start_date`, `end_date`, `is_current_operating_cycle`, `accepting_proposals` |
| `proposal ID` | `/v1/proposal/{id}` | `proposal` (title, state, cycles, instruments, ...) |
| `proposal-users ID` | `/v1/proposal/{id}/users` | `proposal_id`, `count`, `users[]` (`first_name`, `last_name`, `email`, `bnl_id`, `username`, `is_pi`, `orcid`) |
| `proposal-pi ID` | `/v1/proposal/{id}/principal-investigator` | `{proposal_id, user: {first_name, last_name, email, bnl_id, username, is_pi, orcid}}` |
| `proposal-usernames ID` | `/v1/proposal/{id}/usernames` | `proposal_id`, `usernames[]` (strings), `groupname` (Unix group), `count` |
| `proposal-directories ID` | `/v1/proposal/{id}/directories` | `directory_count`, `directories[]` |
| `proposal-by-saf SAFID` | `/v1/proposal/saf/{id}` | `proposal` |
| `recent-proposals N [--beamline B]` | `/v1/proposals/recent/{n}?beamline=` | `count`, `proposals[]` (`proposal_id`, `title`, `updated`, `instruments`) |
| `commissioning [--beamline B] [--facility F]` | `/v1/proposals/commissioning?beamline=&facility=` | `count`, `commissioning_proposals[]`; a beamline filter overrides the facility |
| `person-username U` | `/v1/person/username/{u}` | `firstname`, `lastname`, `email`, `username`, `institution`, `bnl_id`, `cyber_agreement_signed`, `bnl_employee` (can be null or absent); intermittent HTTP 500 (the script retries) |
| `person-email E` | `/v1/person/email/{e}` | same record (`bnl_employee` may be absent); `@` is percent-encoded by the script |
| `data-session U` | `/v1/data-session/{u}` | `facility_all_access[]`, `beamline_all_access[]`, `data_sessions[]` (strings such as `pass-<id>`) |

## Argument formats

- Facility: one of `nsls2`, `lbms`, `cfn` (the `FacilityName` enum in the
  service and in the OpenAPI schema; the script only checks the general name
  format and the server rejects others with HTTP 422). `cfn` currently has no
  cycles. `stats` `facility_count` is the number of facility records in the
  database (5 at the time of checking), not the size of this enum, so it is
  larger than the three accepted values.
- Beamline, cycle, username: `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`, no `..`.
- Proposal and SAF id: 1 to 10 digits. Recent-proposals count: 1 to 4 digits.
- E-mail: `[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+`.

## Notes

- `person-username`, `person-email` and `data-session` intermittently return
  HTTP 500 on the first call and succeed on a retry. The script makes up to 3
  attempts (1 second apart) for these three commands only, and only after an
  HTTP 5xx or a connection failure, including one that drops after a 2xx
  answer started; a 3xx or 4xx is reported immediately, even if its body was cut
  short. Every other command makes a single
  attempt.
- Redirects are not followed. Any answer that is not 2xx, including a 3xx
  redirect, is reported as `HTTP <code> from the API.` and exits 1.
- Empty lists are normal: `detectors` can return `count` 0 and `services` can
  return `[]`. Report this as "none recorded in the API", not "none exist".
- The proposal and `proposals/*` routes carry an optional API-key dependency;
  without a key the caller is treated as anonymous and the routes listed above
  work. The script never sends a key.
- Deprecated aliases (`proposal-directory-skeleton`, `/data_session/...`) exist
  but are not used.

## Deliberately excluded

| Route group | Why |
| --- | --- |
| Any `PUT`, `POST`, `DELETE` | The skill is read-only. |
| `/v1/admin/*` | Administrator role required; includes API-key generation and locking. |
| `/v1/sync/*`, `/v1/jobs/*` | Triggers background jobs. |
| `/v1/beamline/{name}/service-accounts`, `/slack-channel-managers` | Require an API key. |
| `/v1/proposals/`, `/v1/proposals/data-sessions` | Admin-only bulk listings of personal data. |
| `/v1/person/me` | Trusts a client-supplied identity header; unsafe to call as an agent. |
| `/v1/proposal/{id}/slack-channels/spec` | Admin-only; documented above, not an anonymous script command. |
| `/v1/proposal/{id}/slack-channels` | `GET` calls Slack and remains out of scope; `PUT` registration and deprecated `POST` creation require an admin and write data. |
| Deprecated aliases | Superseded by the routes above. |
| `/metrics` and diagnostics pages | Operational, not facility data. |
