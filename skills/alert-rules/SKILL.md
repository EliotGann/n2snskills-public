---
name: alert-rules
description: Add or change alerts for a service, as Prometheus (PromQL) and Loki (LogQL) alert rules with unit tests, plus the Alertmanager routing that decides who is notified, written to a branch of the site's rules and routing repositories for a person to review. Use when asked to add alerting, alarms or monitoring for a service or host, to make an alert less noisy, to change who an alert notifies, to review alert rules, or after an outage that nobody was told about. It keeps alerts few and actionable, tests every rule and checks where it will be routed before proposing it. It does not push, open pull requests, reload Prometheus or Alertmanager, or create or expire silences.
---

# Alert Rules

Write alert rules and their tests to a branch; a person reviews, merges and
deploys. Alerts that nobody acts on teach people to ignore the ones that
matter, so deciding what not to alert on is half of the work.

## Site facts

The rules repository, the routing repository, what the rule evaluators can
see, how labels reach receivers and how a merged rule is deployed are in the
"Alert rules" section of `../_site/nsls2.md`, relative to this skill's
directory. Read it first. If it is missing, stop and tell the user the site
data is not deployed here; do not guess repositories, labels or receivers.

Each repository holds its own conventions (file layout, labels, annotations,
checks, pull request rules) in its `README.md` or `AGENTS.md`. Read them
before writing a file, and follow them instead of any copy of them here.

## Workflow

1. **Scope with the owner.** Ask what failure must not go unnoticed, in which
   environments, and who acts on it. To propose who is notified, list the
   people who maintain the service's files (`git shortlog -sne HEAD -- PATHS`
   in your checkout of the repository that deploys it; it needs no network) and
   let the owner confirm or correct the list. If the owner cannot be asked,
   hand the list over as a proposal, marked unconfirmed.
2. **Find how it fails, then the signals.** Read how the service is deployed
   (its plays, roles and configuration templates, with every timer and helper
   unit they install) and how its users reach it. Where the service calls a
   database, cache or queue, or is one, read what the calling code does when a
   call fails. List the failures this configuration allows: what makes it
   refuse, lose or delay work, what fails over, what fills up. Then look at
   real data with the `mimir-metrics` and `loki-logs` skills for a series that
   shows each one, as near the user as possible (balancer, public name, the
   caller's errors). Use only series the rule evaluator can see (site file).
   Search the rules repository for rules that already cover the same job or
   hosts, or would if the service were added to an existing target list; extend
   those instead of writing new rules. Ask the owner what else already notifies
   for this service outside that repository (a probe or a job that calls the
   paging tool itself), and say in the hand-over where it overlaps.
3. **Choose few alerts.** Read [references/design.md](references/design.md).
   Page on what users feel; warn on a cause when it predicts trouble and
   someone can act on it before users are affected. For each failure, check how
   the vendor and the community detect it ("Is this the established way to
   detect it" in the design reference), and test that method on this deployment
   before using or rejecting it. For a failure only the logs show, read
   [references/log-rules.md](references/log-rules.md).
4. **Write each rule with a unit test** in the repository's layout. The test
   shows the alert firing on the failure, staying quiet when healthy and
   during a rolling restart or failover (an alert that reports the failover
   itself fires on it instead, including one that fails back quickly), and
   doing what you intend when its data is missing (firing, where absence is
   the failure). Patterns are in
   [references/testing.md](references/testing.md). Write the summary and
   description as "Annotations" in the design reference says, and read the
   rendered text back before going on.
5. **Check.** Run the repository's own checks (see the `precommit-verify`
   skill). Replay every expression, and every existing rule the hand-over
   relies on, against production as far back as the data is kept (log rules a
   day per query, as their reference says) and count how often it would have
   fired. Find out what each occurrence was: an incident, planned work or
   noise. One that would have fired without anyone needing to act gets a
   higher threshold, a longer `for:`, a lower severity, or is dropped.
6. **Check the routing.** Choose the routing label by "Who an alert
   notifies" in the design reference. Work out which receivers the rule's
   labels reach
   (site file, and the routing test in the testing reference). Each alert gets
   one of three outcomes: it pages and is worth waking someone for; a routing
   change (a separate pull request to the routing repository, deployed before
   the rule) sends it only to the people named in step 1; or it is dropped. "No
   routing change" is not an outcome for an alert below the top severity that
   pages. If the owner cannot be asked, write the routing change, as "The
   routing change" in the testing reference describes.
7. **Hand over.** Give one table with a row for each failure listed in step 2,
   including those left without an alert: the failure, the alert or why none
   (with the count that shows it; a failure that only an alert not yet written
   would catch is uncovered, so write that alert or name it as the next
   change), the source its detection method follows or where it differs and
   why, who acts (names from step 1), how often it would have fired and
   what each occurrence was, the receivers it reaches and the outcome from step
   6. Then the pull requests, through the `nsls2-commit` skill. Say what you
   could not check and what you assumed in place of an owner's answer, and
   which alerts fire when the service is taken down on purpose, so that
   planned work gets a silence. For each alert, say in plain words when it
   starts firing and when a person hears of it: nothing while the condition
   is pending; firing once it has held for `for:`; the notification after
   the matched route's grouping delay, and again at its repeat interval,
   unless a silence or an inhibition holds it; and how long a counting
   window keeps it firing after the last event.

   Write the pull request description as "The pull request description" in
   the design reference says: what the alerts do and how they work first,
   in plain words, and the evidence last.
8. **After it is deployed**, check, or ask the person who can:
   - Each Prometheus server, and the Loki ruler for log rules, lists the new
     rules and evaluates them without error. A rule that failed to load looks
     the same as a quiet one in Alertmanager.
   - A person sends a test alert with each new alert's routing labels, marked
     as a test, and confirms who is notified, whether or not the destination
     is new.
   - Nothing fires that should not (the `alertmanager-read` skill). Name the
     alerts that will fire by themselves soon (something already over a
     threshold, the next planned switchover) and check that those arrive.

## Worked example

The alerts for Tiled at NSLS-II were added with this skill. Read these pull
requests for the shape of a finished change: the table of failures, the
replay counts and what was left without an alert.

- [nsls2/prometheus-config#30](https://github.com/NSLS2/prometheus-config/pull/30):
  metric rules with unit tests for a service behind a balancer and for its own
  cache and database, and a log rule on the absence of a success line.
- [NSLS2/ansible#5144](https://github.com/NSLS2/ansible/pull/5144): the
  routing change that sends a system's alerts to its own paging service.
- [nsls2/prometheus-config#32](https://github.com/NSLS2/prometheus-config/pull/32):
  a log rule for what no metric shows (the 429s a balancer answers itself),
  with a threshold from a replay of the period when the limit only reported.
- [nsls2/prometheus-config#34](https://github.com/NSLS2/prometheus-config/pull/34):
  warnings for a failover, a lost replica and host resources getting tight.

## What not to do

- Do not push, open or merge a pull request, reload a server, or create, change
  or expire a silence. A person does these.
- Do not propose an expression you have not run, a metric or label you have not
  seen in the data, or a reason for no alert you have not checked.
- Do not copy a public alert collection wholesale. Take a rule from one only
  when the failure matters here, and test it against this deployment.
- Do not add, decrypt or replace a secret. Name the one a person must add.

## Self-Improvement

When this skill is used, capture reusable corrections: a rule pattern that
tested well, a noise trap, a site fact that was missing. Propose an update to
this skill so future uses benefit. Keep examples free of credentials, host
names and sensitive output.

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
