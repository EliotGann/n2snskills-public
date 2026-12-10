# Bluesky logs in Loki

Beamline workstations and Queue Server hosts that call
`nslsii.configure_bluesky_json_logging` write two JSON-lines files per Python
process. The Alloy log collector ships them to their own Loki tenant. Use this
to answer "what runs did this workstation make", "did one fail or get
aborted", "what errors were logged", and "what did process N do". Run the
commands with `scripts/loki.py`; they always read `--target bluesky`
(role `BlueskyLogs.Read`).

Which hosts ship their files, how the tenant is fed and when it starts are
facts about the deployment: they are in the Loki bluesky row of the
"Observability" section of `../_site/nsls2.md`. Read it before the first
query. A host appears only if it writes the files **and** runs Alloy, so an
empty result for a host is not proof that nothing ran (see Pitfalls).

## The streams

| Label | Value |
| ----- | ----- |
| `service` | `bluesky` |
| `log_type` | `log` (Python log records) or `documents` (RunEngine document summaries) |
| `host` | the host name, for example `xf00id1-ws4.nsls2.bnl.local` |

The file name, such as `/var/log/bluesky/xf31id-2259656.log.jsonl`, is
structured metadata called `filename`, not a label, so a process is not a
stream. The name is `<user>-<pid>.log.jsonl` or `<user>-<pid>.documents.jsonl`.
Filter on it after the selector with `| filename=~"..."` (the `session`
command does). Loki adds a `detected_level` field; ignore it for documents. The
`session` of `loki.py` output is the file name without its directory and
suffix, `user-pid`.

## Line formats

The fields are written by `nslsii/_json_log.py` (nslsii 0.12.0). Every line is
one JSON object, and `time` is ISO 8601 in UTC with microseconds.

**`log_type="log"`** (INFO and above of the `bluesky`, `ophyd`, `ophyd_async`
and `nslsii` loggers):

| Field | Meaning |
| ----- | ------- |
| `time`, `level`, `logger`, `message` | when, `INFO`, `WARNING`, `ERROR`..., the logger name, the text |
| `traceback` | the exception and stack text, newlines escaped, `""` if none |
| `module`, `lineno`, `process`, `thread` | where it was logged |
| `run_uids` | the uids of the runs open at that moment, one string separated by spaces, `""` if none |

**`log_type="documents"`** holds a summary of each document, not the data. The
fields kept per document are `start` (`uid`, `scan_id`), `descriptor` (`uid`,
`run_start`, `name`), `event` (`uid`, `descriptor`, `seq_num`), `stop` (`uid`,
`run_start`, `exit_status`, `reason`), the resource and datum types (uids and
links, `data_key`, `mimetype`), and on every line `document` (the type), `time`
and `run_uids`. Data, metadata and file paths are not logged: for those use
Tiled. A `stop` carries `run_start`, the uid of its `start`, so the two join on
that.

`exit_status` of a stop is `success`, `abort` or `fail`; `reason` is the text
given when the run was stopped or aborted.

## What the commands do

```bash
LOKI=skills/loki-logs/scripts/loki.py
$LOKI bluesky runs   HOST START END        # one row per run
$LOKI bluesky errors HOST START END        # WARNING, ERROR, CRITICAL lines
$LOKI bluesky session HOST PID START END   # every line of one process
```

`HOST` is a full host name, a name without the domain (`xf00id1-ws4` also
matches `xf00id1-ws4.nsls2.bnl.local`), or `all`. `PID` is the process id, or
`user-pid`. All three read in windows (`--window`, default 3 hours) and take
`--limit` (default 1000 lines) and `--max-time`; they warn when the limit is
reached, and the result is then cut off, so narrow the range. Times in the
output are UTC with the Eastern time beside them.

| Command | Query behind it |
| ------- | --------------- |
| `runs` | `{service="bluesky", log_type="documents", host=~...} \|~ "document": ?"(start\|stop)"` |
| `errors` | `{service="bluesky", log_type="log", host=~...} \|~ "level": ?"(WARNING\|ERROR\|CRITICAL)"` |
| `session` | the same selector with `\| filename=~".*-PID\.log\.jsonl"`, or `--type documents` |

For anything else, use `range` with these selectors and filter the JSON in
LogQL (`| json | level="ERROR"`) or with `--output jsonl`.

### Reading `runs`

Each row has `scan_id`, `run_uid`, `start`, `stop`, `duration_s`,
`exit_status`, `reason` and a `state`:

- `success`, `abort` or `fail`: the stop document's `exit_status`.
- `no_stop_seen`: the run is still going, or its stop is after the end of the
  range (or was never written, for example after a crash). It says nothing
  else.
- `start_outside_range`: the stop is in the range and its start is before it.
- `unknown_read_incomplete`: the reading stopped early (see below), so the stop
  may exist but was not read.

The result also has `complete`, `incomplete` (windows read when the time ran
out) and `limit_reached`. When `complete` is false, say so and narrow the
range; a run list that is not complete is not a list of every run.

### Reading `errors`

Each record has a `kind`:

- `abort`: an `ERROR` `Run aborted` whose traceback ends in `RequestAbort`.
  The RunEngine aborted the run. Usually a person asked for it (`RE.abort()`),
  but the log does not say who or why, and automatic aborts exist (for example
  a suspender that trips when there is no checkpoint to resume from). It is not
  a crash. It is the one pattern verified so far, on a test session (a run
  paused, then aborted).
- `abort_side_effect`: the `WARNING` `No open traces left to close!` that
  follows an abort in that session.
- `error` and `warning`: everything else. An `ERROR` whose message is
  `Run aborted` but whose traceback is not a `RequestAbort` stays an `error`.

The `traceback_tail` shows the last lines of the traceback without the caret
marker lines; use `--traceback-lines` for more, and `session` for the lines
around it.

## Telling a fault from normal operation

- A run that was paused and then aborted, or a stop with `exit_status`
  `abort`, is an abort, not a crash. Report it as an abort. Say that a person
  asked for it only if something shows it (for example the pause before it, or
  a logbook entry); the log lines do not say who or why.
- A `fail` stop, or an `ERROR` that is not a `RequestAbort`, is a fault in the
  plan or a device. Quote the `message` and the last traceback line. The log
  says what raised, not why the beamline was in that state.
- Do not state a cause that no line gives. If the user wants a reason, look for
  a logbook entry (the `olog-legacy` skill) and what the beam and the devices
  did (the `archiver-appliance` skill), and say that the cause is not in these
  logs.
- `run_uids` on a log line says which runs were open then, so a line can be
  tied to a run. A line logged after the stop has an empty `run_uids` (the
  `Run aborted` error is one).
- The documents show that data was produced, not that it was stored. For the
  data, use Tiled.

## Pitfalls

- An empty result means one of: the host does not write the files (the profile
  does not call `configure_bluesky_json_logging`, or `/var/log/bluesky` is not
  writable by the session's user), the host does not run Alloy, the window is
  before the tenant starts, or nothing ran. Check the Observability section of
  the site file for the date and hosts, then `find` over a longer range to see
  when any stream exists:
  `$LOKI --target bluesky find '{service="bluesky"}' now-7d now --window 12h`.
- The older bluesky lines that reach the main tenant through syslog have no
  JSON and a different shape (`app="bluesky"`); they are not read by these
  commands.
- A new file is read from its start, and a file idle for 7 days is forgotten by
  Alloy and read again from the start when it is next written, so a very old
  session can reappear with its old `time` values.
- The line timestamp is the JSON `time`, not the time Loki received the line.
- `run_uids` is a string of uids separated by spaces; the commands return it as
  a list.
- A host name with a dot is matched exactly; one without a dot also matches the
  full name. `all` reads every host, so keep the range short.
- Read at most a few hours at a time with `range` (the commands do this for
  you). If Loki answers HTTP 500 with `no space left on device`, the fault is on
  the Loki server (see `SKILL.md`): stop and report it.
