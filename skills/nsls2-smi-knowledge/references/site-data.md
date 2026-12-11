# Offline SMI diagnostic mappings

The deployment supplies `_site/smi.json`. Required top-level keys are
`schema_version` (1 or 2), `site`, `signals` and `bundles`. Version 2 also
allows `catalog` and `workstation_context`. This reader validates catalog
families before searching them. It ignores the contents of workstation
context: it cannot authorize a session or make service requests.

Each signal has an ID, review status, role, PV name, Archiver target,
endstation scope, description, source and limitations. A reviewed signal
also requires a reviewer and an ISO review date. A bundle references up to
20 distinct signals. Candidates and signals outside the requested endstation
are omitted with reasons. An empty list is a valid result.

Synthetic example:

```json
{
  "schema_version": 2,
  "site": "smi",
  "signals": [{
    "id": "example-monitor", "status": "candidate", "role": "intensity",
    "pv": "EXAMPLE:MONITOR", "archiver": null, "endstations": ["swaxs"],
    "description": "Invented monitor", "source": "Example only",
    "limitations": "No physical mapping"
  }],
  "bundles": [{"id": "example-group", "signals": ["example-monitor"]}]
}
```

To inspect an example saved to `sample.json`, run
`scripts/site_lookup.py bundle example-group --site sample.json`. Expect zero
reviewed signals and one omission. Never paste the deployed file into a public
issue or replace missing bindings with example values.
