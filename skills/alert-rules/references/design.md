# Designing alerts

Read this before choosing what to alert on. The repository's own README wins
on names, labels and annotations.

## What deserves an alert

| Outcome | When |
| --- | --- |
| Page (highest severity) | Users are affected now, or will be within hours, and a person must act |
| Notify (lower severity) | A person must act, but in working hours is soon enough |
| No alert | Nobody would do anything; put it on a dashboard |

Fill in the candidate's row of the hand-over table (SKILL.md, step 7) in
words a person paged at night understands. If a cell is weak, or another
alert already tells the same people the same thing, lower the severity or
drop it.

## Severity

Use the repository's severity names; where they are `critical` and `warning`:

| Severity | Use it when | Examples |
| --- | --- | --- |
| `critical` | Users are failing now, or will be within hours, and a person must act before the next working day | No member of the service is available; a large share of requests fail; the database or cache cannot accept writes; a disk that will be full tonight |
| `warning` | Nothing fails for users yet and the next working day is soon enough | Redundancy lost (one replica or worker short); a failover happened; memory, disk or CPU getting tight; a client refused by a rate limit for a sustained time |

- One failure has one severity. A warning for the milder state of a failure
  is silent while the critical for it fires (test that).
- Check what the destination does with each severity (site file). A warning
  that pages like a critical is a critical.
- If the owner states the level ("a warning"), use it. A still lower level
  (`info`) is for a record nobody is notified of; if the routing would
  notify someone anyway, write no alert.

## What a service usually needs

Start from this list and drop what the deployment cannot do or the owner
does not want. It is a starting point, not a quota.

| Part | Critical | Warning |
| --- | --- | --- |
| The service, at the balancer or public name | Nothing available (needs no traffic); a large share of requests failing (needs traffic) | Capacity lost but still serving |
| Its own database, cache or queue (a cluster) | Cannot accept writes: no primary, or too few replicas for the configured write rule | A replica lost while writes still work; a failover happened |
| Its hosts | (the general host rules) | Memory, disk or CPU getting tight, earlier than the general host rules and with the service's routing label |
| A limit enforced in front of it (rate limit, quota) | | Clients refused for a sustained time |
| A background job | | No success for longer than its normal gap |

- **A failover** shows as a counter that goes up at each promotion, or a role
  label that moves to another member. For a counter, compare with the value
  some minutes earlier (`offset 30m`), or use `increase()` if it can restart
  from zero, which hides a promotion from a comparison. For a role label, ask
  whether today's primary held the replica role at any time in the window
  (`max_over_time(...{role="replica"}[30m])`): comparing two points in time
  misses a failover that fails back inside the window. Either way the alert is
  true for that long after the event and clears by itself. It also fires on a
  planned switchover; say so.
- **Host resources.** When general host rules already cover the hosts, say
  where those notify and keep them. Add service rules only if the owners are
  not among those notified, or need to hear earlier. Take thresholds from the
  hosts' normal levels in the data.
- **A refused client is not a failing service.** An alert on rate-limit
  responses tells the owner that someone is held back. Do not present it as
  a health alert, and check it against past incidents before claiming it
  would have caught one.

## Who an alert notifies

Decide this for every new alert, by the same rules for every system on the
site, whichever team owns it. The label and receiver names are the site's
(site file); `service` is used here.

1. **Name the system.** Every new alert carries the routing label of the
   system a person would say is broken: the service its users know, not the
   software it runs on or the host.
2. **One destination per system, one on-call list per team.** A system has
   its own paging service. Its escalation policy is the owning team's, shared
   by all that team's systems; do not make an on-call list per system.
3. **Dependencies.** One used by a single system takes that system's label.
   One used by several systems gets its own label and destination, owned by
   the team that runs it, and its descriptions name the systems that depend
   on it. Decide from what is deployed (which clients connect), not from who
   asked for the alert.
4. **Host resources.** The general host rules cover a system's hosts. Add
   host rules with the system's label only when its owners are not among the
   people those rules notify, or need to hear earlier.
5. **No label means everyone.** An alert without the routing label reaches
   the site-wide on-call. Use that only for a failure anyone on that rota can
   act on.

When the owner asks for a destination these rules would not give, follow the
owner and say in the hand-over what differs and why. When the system has no
destination yet, that is the routing change (see the testing reference).

## Symptoms before causes

- Start from what users see: the service unreachable, requests failing,
  requests slow. Measure it as close to the user as the data allows.
- "Symptoms first" decides what pages. A warning exists to give someone time
  to act before users are affected, so a cause is a good warning when it
  predicts trouble and someone can act on it: a disk filling, a certificate
  expiring, lost redundancy, a quota.
- A notice of something that already happened and recovered (a failover) is
  worth a warning only if someone will look into why.
- A cause that usually needs no action (busy CPUs on their own) belongs on a
  dashboard, unless the owner asks for it or it has come before trouble here.
- A dependency gets its alerts once, not once per service that uses it. One
  that serves a single system (its own cache or database) is part of that
  system: its alerts carry the system's routing label and reach the same
  people. Only a dependency that several systems share is alerted and routed
  under its own name. Find out which it is from what is deployed and
  monitored, not from the kind of software.

## Is this the established way to detect it

Before settling on a signal, look up how the failure is normally detected,
and use that unless the data here says otherwise.

- **The vendor's guidance.** The product's own page on monitoring or health
  checks (a health endpoint, the units it says to watch), and the exporter's
  documentation for what each metric means. Do not take a metric's meaning
  from its name.
- **A public rule collection** for the exporter in use. Compare the signal
  and the shape of the expression, not the threshold.
- **The monitoring system's own guidance** on what to alert on.
- **Then test it on this deployment.** An established rule can be wrong
  here. One written for an exporter on every member misreads a cluster where
  only one member is scraped; a linear forecast misreads disk use that grows
  in steps. Run it against the data before adopting it, and before
  rejecting it.
- **When the established signal does not exist here** (no probe reaches the
  hosts, an exporter is missing), use the nearest one and name the missing
  signal as the next change.

In the hand-over, say for each alert which source its method follows, or
where it differs and the evidence. Name the sources that were checked: a
comparison with a few pages is not "best practice" in general.

## Expressions

- **Ratios need a traffic guard**, and count only requests users make: health
  checks and scrapes always succeed and can outnumber real traffic. `errors /
  total > 0.05` fires on one failed request at 3 a.m.; add `and total > N`, or
  use a longer window. Count how often the guard is false: the alert is blind
  then, so a full outage needs a rule that needs no traffic (no member
  available). Set the threshold above what one client retrying a bad request
  reaches in the replay, and below what a real incident in the replay reached.
  Do not assume a failed dependency gives 100% errors: only the requests that
  use it fail.
- **Measure what the service needs, not what is connected.** A replica that
  is connected but too far behind, or a member that is up but not accepting
  work, counts as present in the simplest series. Read the limits in the
  service's configuration and use the series that reflects them (lag, state,
  eligible members).
- **Know what a counter leaves out.** Per-backend counters of a balancer may
  not include what its front end answers itself, and a count of active members
  may leave out standby ones that are serving. The site file says which.
- **Use `for:`** so a blip does not notify: long enough to outlast a restart or
  one missed scrape, short enough to be useful. Take typical values from the
  existing rules.
- **One failure, one alert.** For a redundant set (replicas, a cluster,
  workers) alert on what the set can no longer do: no primary, too few members
  to accept work or to fail over (`count(up == 0) / count(up) > 0.25`). Compute
  it across the set, keeping only the labels people need. One member down is at
  most a notification. A fixed number of members is wrong after the set is
  resized: use a share of a total the data gives, or name the number to change
  in the rule's comment.
- **Missing data is not healthy.** A rule on a metric goes silent when the
  series disappears. If that can happen without a reviewed change, cover it in
  the same rule (`EXPR or absent(SELECTOR)`), not as a second alert.
  `absent()` is true only when every matching series is gone: to notice one
  member vanishing while others remain, compare the count with the number
  expected (`count(up{...}) < N`) and test that case. A series used as the
  guard can vanish in the failure it guards: an exporter that cannot reach its
  service drops the service's series and reports only that it is down. Guard
  on the series that survives, and test the service down with its exporter
  answering.
- Match the environment in the selector.
- Keep a rule cheap: it is evaluated every interval, for ever. Select the
  few series it needs, not a whole job or a broad regular expression.

## Log (Loki) rules

Use a log rule only for a failure no metric shows, and read
[log-rules.md](log-rules.md) before writing one.

## Annotations

Write for a person woken at night who did not write the rule and may not know
the service.

- **Find out where the text is shown first.** Read the notification
  templates in the routing repository. The title of a page may be built from
  the alert name and one annotation, not from the summary, so the name must
  read as a plain statement and that annotation must be what a person would
  search for.
- **The summary** is one line that states the condition and names the thing
  affected.
- **The description** is at most about five short sentences, in this order:
  1. what is wrong and where, with the current value and its unit;
  2. what it means for users now: "users cannot ...", or "nothing is failing
     yet" for a warning;
  3. the likely causes, most likely first;
  4. the first thing to check, as a command or query with the hosts and
     units filled in;
  5. what else to know: how to tell a real failure from a monitoring fault,
     which other alert to look at, when it clears by itself, and whether
     planned work fires it.
- **Plain words.** No metric names, label names or query syntax, except one
  query a person can paste to see the evidence. Explain a name the reader may
  not know (what a backend serves, which hosts are behind it).
- **Longer material** (history, a full procedure) goes in a runbook or
  dashboard, linked if the repository has a convention for it.
- Address a person: no agent skills or helper scripts.
- **Read it back.** Take the rendered text from the unit test and read it as
  it will appear in the notification. Could someone outside the team start on
  it? If not, rewrite it.

An example for a warning:

> The Redis cache of Example has had only 1 of its 2 replicas in sync for 15
> minutes. Writes still work; losing the other replica makes the primary
> refuse them. A replica is down or resyncing after a restart. Check
> `systemctl status redis` on cache1 to cache3. It clears when both replicas
> are back, and also fires while a cache host is patched.

## The pull request description

Write it for a reviewer who did not follow the work and for the person who
later asks what an alert is for. Lead with what the alerts do; the evidence
comes last.

1. **What the change adds**, in a sentence or two, and who is notified: which
   destination, and whether it pages or only notifies.
2. **Each alert**, under its name and severity:
   - what it tells you, in the words of the summary;
   - how it works: what is measured, the threshold, the hold and when it
     clears, in plain words with no query text;
   - the first thing to do.
3. **What to expect:** alerts that fire on deploy, on planned work or often,
   known gaps, and questions left for the owner.
4. **The evidence**, under a collapsed heading (`<details>`): replay counts,
   assumptions, limits and tests.

Keep expressions, selectors and replay numbers out of the first three parts;
a reader who wants them opens the last one or the diff.

## Comments on a rule

Keep the comment above a rule to one or two lines. Say only what a person
changing the rule cannot see in the expression or read in the description
annotation: why the signal was chosen, or what the rule is silent on. Do not
repeat the description. Replay counts, dates, incidents and how the threshold
was chosen go in the pull request, not in the rule file. Existing rules with
long comments are not a reason to write another.
