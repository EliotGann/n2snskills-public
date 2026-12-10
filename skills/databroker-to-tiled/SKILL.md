---
name: databroker-to-tiled
description: Migrate Python code from databroker Header API to tiled BlueskyRun API. Use when updating code that uses databroker's `db` or `h` Header object to use tiled's BlueskyRun object. Triggers on requests involving databroker migration, converting h.table() or h.data() calls to tiled's run["stream"]["data"] pattern, or updating beamline profile collections from legacy databroker to tiled.
---

# Databroker to Tiled Migration

## Quick Reference

| OLD (databroker)                                      | NEW (tiled)                                              |
|-------------------------------------------------------|----------------------------------------------------------|
| `from databroker import Broker`                       | `from tiled.client import from_profile`                  |
| `db = Broker.named("bl")`                             | `db = from_profile("nsls2")["bl"]["raw"]`                |
| `h = db[scan_id]`                                     | `run = db[scan_id]`                                      |
| `h.table(fill=True)`                                  | `run["primary"]["data"]`                                 |
| `h.table("stream_name")`                              | `run["stream_name"]["data"]`                             |
| `tbl["field"]`                                        | `ds["field"].read()`                                     |
| `h.data("field", stream_name="primary", fill=True)`   | `run["primary"]["data"]["field"].read()`                 |
| `h.table("baseline")["motor"][1]`                     | `run["baseline"]["data"]["motor"][1].item()`             |
| `tbl.keys()`                                          | `list(ds.keys())`                                        |

## Naming Conventions

- `h` (header) → `run` (BlueskyRun)
- `tbl` (table) → `ds` (dataset)

## Patterns

### Client Setup (Reading)

```python
# OLD
from databroker import Broker
db = Broker.named("beamline")

# NEW
from tiled.client import from_profile
db = tiled_reading_client = from_profile("nsls2")["beamline"]["raw"]
```

### Client Setup (Writing)

```python
# NEW - writing client uses API key
import os
from tiled.client import from_profile
tiled_writing_client = from_profile("nsls2", api_key=os.environ["TILED_BLUESKY_WRITING_API_KEY_BL"])["bl"]["raw"]

def post_document(name, doc):
    tiled_writing_client.post_document(name, doc)

RE.subscribe(post_document)
```

### Remove Old Databroker Subscription

```python
# NEW - remove old databroker subscription after configure_base
RE.unsubscribe(0)
```

### Remove Handler Registration

```python
# OLD
db.reg.register_handler("AD_HDF5", Handler, overwrite=True)

# NEW - not needed, comment out or remove
# db.reg.register_handler("AD_HDF5", Handler, overwrite=True)
```

### Data Access

```python
# OLD
tbl = h.table(fill=True)
value = tbl["field"]

# NEW
ds = run["primary"]["data"]
value = ds["field"].read()
```

### Reading Fields from SQL-Backed Catalogs (Performance)

Every `[...]` on a tiled client is an HTTP request to the server, and on the
central server each one can take hundreds of milliseconds. The `["data"]`
pattern above is the layout of MongoDB-backed catalogs. For SQL-backed catalogs
(for example `iss/migration`), `catalog[uid]` returns a `BlueskyRunV3`. On it,
open a field with a single tuple key instead of chained lookups. The tuple
is joined into one path (`run[stream, field]` is the same as
`run[f"{stream}/{field}"]`):

```python
# NEW - SQL-backed catalog (run is a BlueskyRunV3)
value = run[stream, field].read()            # 2 requests: field metadata + data

# Slower on the same run
value = run[stream][field].read()            # 5 requests
```

Code that still goes through a databroker `Broker` gets the v2 compatibility
client (`h.v2` is a `BlueskyRunV2SQL`), which builds the `"data"` level on the
client side. Use `.v3` to get the `BlueskyRunV3` for the same run; it makes
no extra request:

```python
# OLD - v2 compatibility view: ~7 requests per field
value = h.v2[stream]["data"][field].read()

# NEW - 2 requests per field
value = h.v2.v3[stream, field].read()
```

`.v3` raises `NotImplementedError` for MongoDB-backed runs; keep the `["data"]`
pattern there. Measured on an ISS fly scan with two fields
(NSLS2/issxas#19): post-scan processing went from 19 requests (17 s) to 9
(about 7 s), with identical output.

### Fluorescence/Array Data (Simplified)

```python
# OLD - complex ndim checks
d = np.array(tbl[fluor_key])[0]
if (d.ndim == 1):
    d = np.array(tbl[fluor_key])
d = np.stack(d)
if (d.ndim == 2):
    d = np.sum(d[:, bin_low:bin_high], axis=1)
elif (d.ndim == 3):
    d = np.sum(d[:, :, bin_low:bin_high], axis=(1, 2))

# NEW - simplified with xarray
d = ds["fluor"][..., bin_low:bin_high].sum(axis=(-2, -1)).squeeze()
```

### Named Streams

```python
# OLD
tbl = h.table("stream0", fill=True)
E = h.table("energy_bins")["E_centers"][1]

# NEW
ds = run["stream0"]["data"]
E = run["energy_bins"]["data"]["E_centers"].read()[0]
```

### Baseline Scalars

```python
# OLD
baseline_val = h.table("baseline")["motor_z"][1]

# NEW
baseline_val = run["baseline"]["data"]["motor_z"][1].item()  # .item() for scalars
```

### Key Existence Checking (Improved Pattern)

```python
# OLD
try:
    I0 = np.array(tbl['i0'])[0]
except KeyError:
    I0 = np.array(tbl['sclr_i0'])

# NEW - check keys explicitly
ds_keys = list(ds.keys())
if 'i0' in ds_keys:
    I0 = ds['i0'].read().squeeze()
elif 'sclr_i0' in ds_keys:
    I0 = ds['sclr_i0'].read().squeeze()
else:
    raise KeyError("Neither 'i0' nor 'sclr_i0' found")
```

### Authentication Helpers (New)

```python
# NEW - tiled authentication
def whoami():
    print(f"Logged in as: {db.context.whoami()['identities'][0]['id']}")

def login():
    db.login()

def logout():
    db.logout()
    from tiled.client.context import clear_default_identity
    clear_default_identity(db.context.api_uri)
```

## Field Name Changes

Some field names may change to avoid conflicts:

- `fluor` → `xs_fluor` (detector-prefixed)
- `time` → `zebra_time` or `sis_time` (source-prefixed)

## Critical Gotchas

1. **Always call `.read()`** - `run["stream"]["data"]["field"]` is lazy;
   call `.read()` to load
2. **Use `.item()` for scalars** - Extract Python scalars from xarray with `.item()`
3. **No `fill=True`** - Tiled fills automatically
4. **Use `.squeeze()`** - Remove singleton dimensions; replaces complex
   `ndim` checks
5. **Index after `.read()`** - `ds["field"].read()[0]` not `ds["field"][0].read()`
6. **Check keys with list()** - `ds_keys = list(ds.keys())` then
   `if "field" in ds_keys`
7. **Remove handler registration** - `db.reg.register_handler()` calls not needed
8. **Field names may change** - Check for detector/source prefixes on field names
9. **Use one key on SQL-backed runs** - `run[stream, field]` costs
   2 requests per field; chaining `[...]` or `h.v2[...]["data"]` costs 5-7

## Reference PRs

- TES: <https://github.com/NSLS2/tes-profile-collection/pull/43>
- SRX: <https://github.com/NSLS2/srx-profile-collection/pull/49>
- ISS (field read performance): <https://github.com/NSLS2/issxas/pull/19>

## Self-Improvement

When this skill is used, capture reusable corrections, such as a Header call
that has no BlueskyRun equivalent yet or a slow access pattern, and propose an
update to this skill so future uses benefit.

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
