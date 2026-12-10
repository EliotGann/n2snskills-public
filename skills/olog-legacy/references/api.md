# Legacy Olog read API

What `scripts/olog.py` relies on. The service is the legacy Olog
([Olog/olog-service](https://github.com/Olog/olog-service), MIT licence, a Java
EE application on GlassFish), not the newer Phoebus Olog. All paths are under
`<OLOG_URL>/resources`, where `OLOG_URL` is from `../_site/nsls2.env`. A
beamline logbook has the same paths under its own address (`OLOG_URL_<BL>`) or
its token route (`OLOG_API_URL_<BL>`, see below).

"Confirmed" means checked with a small request against the accelerator server,
or, where a row says so, against the token route of a beamline.
"Source" means read in the upstream code (`LogResource.java`, `LogManager.java`,
`AttachmentResource.java`) but not tried on the server.

## Read routes used

| Path | Returns | Status |
| --- | --- | --- |
| `GET /logbooks` | `{"logbook": [{id, name, owner, state}]}` | confirmed |
| `GET /tags` | `{"tag": [{id, name, state}]}` | confirmed |
| `GET /properties` | `{"property": [{id, name, attributes: {NAME: null}}]}` | confirmed |
| `GET /logs?...` | JSON array of entries, or XML `<logs count="N">` | confirmed |
| `GET /logs/ID` | one entry as a JSON object | confirmed |
| `GET /attachments/ID` | attachment list; use XML (see below) | confirmed |

Send `Accept: application/json` or `application/xml`. The attachment download
route (`/attachments/ID/FILE`) exists but the script only prints its URL.

## Entry fields (JSON)

`id`, `version`, `owner`, `source` (client IP), `level`, `state`,
`createdDate`, `modifiedDate`, `eventStart`, `eventEnd` (epoch milliseconds),
`description` (free text), `logbooks`, `tags`, `properties` (each with
`attributes` as a name to value map) and `attachments`.

- The JSON form of an entry's `attachments` is a list of empty objects: it
  gives the number of attachments only. `GET /attachments/ID` as XML has
  `contentType`, `fileName` and `fileSize`. (Confirmed.)
- XML times carry a local offset (`-04:00`); JSON times are epoch milliseconds.
  The script prints UTC.

## `GET /logs` query parameters

| Parameter | Meaning | Status |
| --- | --- | --- |
| `limit`, `page` | page size and page number from 1; offset is `(page-1)*limit`. `page` is ignored without `limit` | confirmed |
| `logbook` | logbook name; `*` and `?` are wildcards | confirmed |
| `tag` | tag name; wildcards allowed | confirmed |
| `search` | entry text; matched with SQL LIKE against the whole text, ignoring case, so wrap plain words as `*word*` | confirmed |
| `property` | entries with this property; wildcards allowed | confirmed |
| `PROP.ATTR=VALUE` | any unknown parameter with a dot is a property-attribute filter | confirmed |
| `owner` | owner user name | confirmed (see below) |
| `start`, `end` | window in epoch **seconds**; a missing end means now, a missing start means 1970 (the script always sends `end`, because with neither the server adds no time test and `sort=eventStart` would match future event times) | seconds confirmed; the defaults for a missing end or start are source |
| `sort` | `created` (default), `modified`, `eventStart`; sets the order and the field `start`/`end` apply to | all three accepted; effect on the field filtered is source |
| `id`, `source` | entry id or client IP | source |
| `history=audit\|event` | returns all saved versions of an entry | source, not used |
| `empty` | returns no entries | source, not used |

### How filters combine (important)

- `logbook`, `property`, `PROP.ATTR` and `start`/`end` are ANDed.
- `tag`, `search`, `owner`, `source` and `id` are ORed with each other. Confirmed:
  `tag=Start Shift&search=*injection*` returned entries tagged `Summary` or
  untagged that match only the text. `olog.py` therefore allows one of
  `--tag`, `--text`, `--owner` per query.
- `owner` is matched against every saved version of an entry. Confirmed: an
  entry created by one user and edited by another is returned for the first
  user, and its `owner` field shows the last editor. A local filter on the
  returned `owner` therefore finds fewer entries than `owner=`.

### Limits and errors

- There is **no server-side maximum**: without `limit` every match is returned
  (the cap in the source is commented out). The Operations logbook has over
  120,000 entries, so `olog.py` always sends `limit` (at most 200).
- The XML form of `/logs` has a `count` attribute with the total matches, even
  with `limit=1`. The JSON form does not. (Confirmed.) `olog.py count` uses it.
- A match-less query returns `[ ]` (JSON) or `<logs count="0"/>`.
- Bad parameters, such as a non-numeric `start`, return HTTP 400
  ("Bad Parameters Exception"). An ID that does not exist returns HTTP 500
  ("Null Entry"); a non-numeric ID returns 404. (Confirmed.)
- The script accepts only a 2xx status. A redirect (3xx), such as a login page
  in front of a logbook, is refused rather than read as an empty answer.
- Values starting with `%` or containing `_` are passed to LIKE, so `_` also
  matches any single character. Not an issue for ordinary words.

## Beamline logbooks

| Route | Access | Status |
| --- | --- | --- |
| `OLOG_URL_<BL>` | the beamline's own network only; any other address gets HTTP 302 to the BNL login | confirmed for 302 from outside (SMI, 2026-11-19) |
| `OLOG_API_URL_<BL>` | `Authorization: Bearer` with an Entra token (`OLOG_API_TOKEN`) and the role `OLOG_API_ROLE`; GET and HEAD only | confirmed for SMI on 2026-11-19: `logbooks`, `tags`, `count`, `search` (count as XML, then entries as JSON), `get` and `attachments` |

The token route has the same `/resources` paths, answers and error pages as the
direct one. A missing, invalid or unauthorised token gets HTTP 401 or 403 with a
JSON body, never a login page. The attachment URLs that `olog.py` prints for it
are on the route's host and need the same token. The other beamline logbooks
were not tried one by one; they share the route's configuration.

## Write routes (never used)

The service also accepts POST, PUT and DELETE on `/logs`, `/logbooks`,
`/tags`, `/properties` and `/attachments`. `olog.py` sends only GET, and the
skill declines requests to write.

## Not covered

The Phoebus Olog has a different API and is not used. The beamline web pages
(`<bl>_logbook`) are behind the BNL login and are not used. The "Olog (legacy)"
section of `../_site/nsls2.md` names these servers.
