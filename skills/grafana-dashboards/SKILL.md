---
name: grafana-dashboards
description: Write Grafana dashboard JSON for NSLS-II to a file for the dashboards repository or a person to import, using the site's standard datasources, links, wording and NSLS-II banner, with every query checked first (mimir-metrics for Prometheus, neteng-flow for flow data). Use when asked to make, draft, extend, brand or fix a Grafana dashboard or panel, including pages for non-experts and adding the NSLS-II banner to a dashboard. It does not access Grafana, upload or push dashboards or handle tokens.
---

# Grafana Dashboards

Write dashboard JSON to a file. A person puts it in the dashboards repository or
imports it. This skill has no scripts and never talks to Grafana.

## Site facts

The Grafana address and version, the standard datasources and their UIDs, the
links worth measuring, the folders, the words and definitions for pages meant
for non-experts, and where finished dashboards live are in the "Grafana" part of
the "Observability" section of `../_site/nsls2.md`, relative to this skill's
directory. Read it before building a dashboard. If it is missing, stop and tell
the user the site data is not deployed here; do not guess names or UIDs.

Those names change when people edit Grafana. If a datasource or folder named
there is not what the user sees, ask them to open Connections, then Data
sources, in the Grafana web interface and tell you the name and UID. Do not ask
for, accept, store or use a token, password or any other credential, and do not
call the Grafana API.

## Choose the datasource

Use only the standard datasources in the site file, and hard-code the UID in
every panel and query target. Pick by the question:

- **Totals and data rates on a link:** the Prometheus datasource that holds the
  switch counters. The counters are exact, so use them for headline numbers.
- **Who and where** (which computers, networks, ports): the Elasticsearch flow
  datasource. Read [references/elasticsearch.md](references/elasticsearch.md).
- **Host metrics:** the Mimir datasource.

## Workflow

1. Agree what each panel shows, its unit and its time range. Ask if it is not
   clear which devices, links or hosts are meant. For a page for non-experts,
   read [references/plain-pages.md](references/plain-pages.md) first.
2. Find the data. Use the `mimir-metrics` skill for Prometheus
   (`--target neteng` for the switch counters) and the `neteng-flow` skill for
   flow data. Check each Prometheus expression by running it. For flow data the
   `neteng-flow` helper runs only its own fixed searches, so use it to check
   that the filters and groups you chose return data and plausible numbers. It
   cannot replay a panel's own nested aggregations or bucket script, and it
   forbids query bodies of your own. Do not put a query in a dashboard that you
   have not checked as far as these tools allow.
3. Generate the JSON from a short script, not by hand, so a layout or wording
   change is one edit. Write it to a scratch directory the user names, never
   `/tmp`. Follow [references/authoring.md](references/authoring.md). Give the
   dashboard the standard banner at the top, as
   [references/branding.md](references/branding.md) describes.
4. Check it: `jq empty FILE`, only the standard UIDs, no overlapping panels, and
   every Prometheus expression run read-only with the bounds in the authoring
   reference. Say plainly which flow panels were checked only through the helper
   and which panel queries were not replayed (see the authoring reference). A
   query that fails or returns nothing is fixed before handover.
5. Hand over the file and say where it goes, as the site file describes: a
   branch of the dashboards repository for a finished dashboard, or the draft
   folder under a draft UID. Say what you could not check (see the end of the
   authoring reference).

## The dashboards repository

Finished dashboards are files in a repository that Grafana Git Sync applies. The
site file names the repository, the path and the conventions for drafts and
UIDs, so read them there. The repository's own `AGENTS.md` holds its rules for
dashboard files, including what must never change, what must not appear in a
dashboard and how it is linted: read it before you write a file for it, and
follow it instead of any copy of its rules here. Do not push, open the pull
request or merge it: the user does that.

## Branding

Every NSLS-II dashboard has the standard banner, and a product dashboard adds
the product's badges and definition cards. Read
[references/branding.md](references/branding.md) for the look, the banner, how
to add it (the kit dashboard in Grafana, or the tool in the dashboards
repository) and the limits of text panels, including why the logos must be PNG
and not SVG. Add the banner with the tool or the kit, not by writing the HTML
again. When you move an existing dashboard, keep its chart colours and add only
the banner.

## What not to do

- Do not import or upload a dashboard, change or delete a live one, or create
  folders, datasources, service accounts or tokens. Decline, and say a person
  does these in the Grafana web interface or by pull request.
- Do not copy another team's dashboard wholesale. Take its conventions, and
  write the queries from the data you checked.
- Do not add figures from different flow vantage points, or from links on
  different routes.

## Self-Improvement

When this skill is used, capture reusable corrections, panel patterns that
worked, and Grafana facts that were missing from the site file, and propose an
update to this skill so future uses benefit. Keep examples free of credentials
and sensitive output.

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
