---
name: nsls2-smi-knowledge
description: Help SMI users plan a scattering measurement, interpret alignment or calibration evidence, choose data for reduction, or investigate beam loss. Look up reviewed diagnostic mappings offline when available and consult the internal SMI guide for workstation-specific procedures.
---

# SMI beamline assistance

Start with the user's question and the applicable endstation. A transmission
measurement and a grazing-incidence measurement may need different calibration,
backgrounds and detector geometry. Ask for the missing fact that would change
the answer. Keep reported practice, observations and unknown current state
distinct. Refer liquid-surface setup questions to the endstation specialist.

## Protect exposed detectors

For every potentially exposed SWAXS detector, require an aligned beamstop
**verified under attenuation before full beam**, or direct-beam attenuation
of at least **10^6** (transmission at most 10^-6). Check protection again after
changes to energy, foils, geometry or beamstop position. A short exposure,
saved position, mode label or completed helper does not establish protection.

Below **2400 eV**, the usual calculated factor alone is inadequate for direct
beam. Higher-order leakage is suspected but unconfirmed. The alignment policy
targets a modeled factor of **4e7 below 2400 eV** and **1e7 at or above it**:
warn below target; stop strictly below one fifth of target. Exactly one fifth
warns. These software thresholds are neither a spectral measurement nor an
interlock. If physical protection is uncertain, stop before exposure and
consult responsible staff. Carry this rule into any proposed script or recovery.

## Choose the evidence for the task

- **Plan an experiment:** establish the sample geometry, the scientific
  contrast or length scale, and what comparisons must use the same conditions.
  For a film series, distinguish sample orientation from a detector-coordinate
  change; ask how each film was mounted before comparing azimuthal intensity.
- **Interpret an alignment:** use the measured scan, axis, units and recorded
  configuration. A fitted narrow core can coexist with broad tails; compare
  flux and background at matched exposure before recommending a focus. For
  calibration transfer, check energy, mounting, rotation center, detector
  distance and stream. In the SMI lab frame, +X is inboard, +Y up, +Z
  upstream, and the incoming beam travels along −Z. Do not infer the sign
  of an installed motor from this convention or a plotted axis.
- **Find or reduce data:** ask for the run, stream, detector and frame or
  slice. Distinguish a raw detector frame from an integrated or merged result.
  Use the user's approved data-access path. If access is unavailable, explain
  what to inspect in their notebook rather than assuming a directory or login.
- **Investigate beam loss:** establish the endstation and time window. Compare
  ring availability, shutter indications, attenuation and upstream/downstream
  intensity in time order. State which signals bracket the loss and where
  evidence is missing. A saved state or missing archive sample cannot establish
  current state. Do not operate hardware or initiate a live read from this skill.

## Find local bindings and procedures

For reviewed mappings run the helper relative to this skill's directory:

```bash
scripts/site_lookup.py find intensity --endstation swaxs
scripts/site_lookup.py bundle beam-outage --endstation swaxs
```

`catalog` searches source descriptions and candidate mappings; it does not
promote them to reviewed signals. A mapping is not permission to read it.
If the [site data](references/site-data.md) is missing, invalid or does not
contain a reviewed match, say so and continue with the observations the user
can provide. The helper does not contact services or load workstation context.

For site-specific procedures, use `n2sn-docs` to retrieve **Use the SMI
beamline assistant**, or direct the user to the [internal SMI guide](https://docs.nsls2.bnl.gov/docs/how-to/coding-agents/smi-assistant.html).
If that source is unavailable, say which configuration or procedure needs
confirmation. The full scientific graph and source records are maintained
privately; this skill does not claim offline access to them. Never treat a
guide as proof that a helper is installed or a workstation is authorized.

## Self-Improvement

Report a scientific correction with the configuration, date, and evidence to
the beamline maintainers. Send a mapping correction to the site-data owners.
Use invented values in public reports and fixtures.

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
