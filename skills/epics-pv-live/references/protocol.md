# PVWS message format

`scripts/pvws.py` speaks the public PVWS protocol from
[ornl-epics/pvws](https://github.com/ornl-epics/pvws) (release R4). The
service documents its own messages on the built-in page at `/pvws`; that page is
not reachable through the NSLS-II endpoint, so the relevant parts are here.

## What the client sends

Only these three, as JSON text frames (the script refuses to send anything else):

| Message | Meaning |
| --- | --- |
| `{"type":"subscribe","pvs":["A","B"]}` | Start monitoring |
| `{"type":"clear","pvs":["A","B"]}` | Stop monitoring (sent before closing) |
| `{"type":"echo","body":"text"}` | The service sends the same message back |

PVWS also understands `write`, `list` and `ping`. The script never sends them and
the service has writing switched off.

## What the service sends

Updates: `{"type":"update","pv":"NAME", ...}`. The first update for a PV
carries the complete metadata. Later ones carry only what changed, usually
`value`, `seconds` and `nanos`. The script merges them, so every line it prints
is complete.

| Field | Meaning |
| --- | --- |
| `vtype` | `VDouble`, `VInt`, `VEnum`, `VString`, `VByteArray`, `VDoubleArray`, ... |
| `value` | Number; for an enum the state index. Not-a-number is the string `"NaN"` |
| `text` | State name of an enum, or the text of a string PV |
| `b64dbl` `b64flt` `b64srt` `b64byt` `b64int` | Array, little-endian, base64: 8-byte double, 4-byte float, 2-byte short, 1-byte, 4-byte int |
| `severity` | `NONE`, `MINOR`, `MAJOR`, `INVALID` |
| `units`, `precision`, `description` | Display metadata, sent once |
| `min` `max` `warn_low` `warn_high` `alarm_low` `alarm_high` | Limits, sent once |
| `labels` | Enum state names, sent once |
| `seconds`, `nanos` | Timestamp of the PV (Unix epoch) |
| `readonly` | Always `true` here |

Errors: `{"type":"error","message":"..."}` (the script prints it to stderr).

## Behaviour to know

- **No value means not available.** An update with no `value`, `text` or array is
  sent for a PV that is not connected. The service does not say why, so a misspelt
  name, a PV that is not served, and a dead IOC look identical.
- **First update is sent twice** with the same time and value; the script drops
  the repeat.
- **Throttling.** Updates are throttled to the latest value about once a second,
  and arrays about every ten seconds, so a watch is not an event log.
- **Long strings.** A PV name ending in `$` (for example `OP{1}Message.VAL$`)
  is a character array; the script decodes it to text up to the first NUL byte.
- **Frame size.** The script rejects frames over 2 MiB.
- **Names.** Plain PV names only. `sim://`, `loc://`, `pva://` and other prefixes
  are refused by the script.

## Examples

Captured from a live service (values change):

```json
{"type":"update","pv":"SR:03-MG{PS:D}Energy-I","vtype":"VDouble","units":"GeV","precision":2,"severity":"NONE","value":3.0011174629790043,"readonly":true,"seconds":1792935749,"nanos":197822530}
{"type":"update","pv":"SR:03-MG{PS:D}Energy-I","value":3.001017885098145,"seconds":1792935750,"nanos":301725409}
{"type":"update","pv":"NOT:A:REAL:PV","readonly":true,"seconds":1792935749,"nanos":318954801}
```

The third is the not-connected case.
