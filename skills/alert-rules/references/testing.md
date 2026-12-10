# Testing alert rules

Three checks, in this order: unit test, replay on real data, routing.

## Unit test (`promtool test rules`)

One test file per rule file, in the repository's test directory. Paths in
`rule_files:` are relative to the test file. Cover four cases per alert, and
in the healthy case assert every alert in the file quiet.

```yaml
rule_files:
  - ../rules/example_rules.yml
evaluation_interval: 1m

tests:
  # Fires: every instance down for longer than `for:`.
  - input_series:
      - series: 'up{job="example", env="prod", instance="a"}'
        values: '0x20'
      - series: 'up{job="example", env="prod", instance="b"}'
        values: '0x20'
    alert_rule_test:
      - eval_time: 10m
        alertname: ExampleDown
        exp_alerts:
          - exp_labels: {severity: critical, env: prod}
            exp_annotations:
              summary: Example is down in prod

  # Quiet: healthy, and one of two instances restarting. Repeat the
  # alert_rule_test entry for every alert in the file.
  - input_series:
      - series: 'up{job="example", env="prod", instance="a"}'
        values: '1x20'
      - series: 'up{job="example", env="prod", instance="b"}'
        values: '1 1 0 0 1x16'
    alert_rule_test:
      - eval_time: 3m   # during the restart
        alertname: ExampleDown
        exp_alerts: []
      - eval_time: 10m
        alertname: ExampleDown
        exp_alerts: []
```

- Add a case where the rule's series are missing (`_` samples, or only an
  unrelated series) and assert what the rule does. An `absent()` result carries
  the selector's equality labels.
- Add a case for another environment that must not fire.
- Assert the labels the routing depends on, and the rendered annotations.
- Run the repository's check command, not `promtool` by hand; it also runs the
  linters.

## Replay on real data

Use the `mimir-metrics` skill, read-only, with bounded windows.

- **Is the signal real?** Run the selector alone; read the labels and a few
  minutes of raw samples of one series. A counter that goes down between
  scrapes (several worker processes behind one target) is useless with
  `rate()`. Check the normal value is one you can explain. Look for a bad
  period in the replay window (the service's error counters, its callers' error
  logs, every occurrence the replay finds, however short), read the other
  series and the logs at that minute, and report what it was (one client, a
  deploy, a dependency) and what each alert did. Zero firings from a signal
  that cannot move proves nothing.
- **How far back?** As far as the data is kept; ask the stores, metrics and
  logs separately (the earliest sample of the series, the earliest line of
  the stream). Two quiet weeks say little: incidents and planned work are
  weeks apart. When a subquery over months is too heavy, range-query the
  rule's complete expressions (not the raw series: `rate()` needs every
  scrape) at the evaluation interval, in chunks, and count the consecutive
  true evaluations per label set, carrying a run across chunk boundaries.
- **What was each occurrence?** For every run long enough to fire, read the
  logs of that time where they are still kept (failing paths, clients, status
  and duration), otherwise the per-member series, and ask the owner which
  were planned work. Say which you could not explain; do not call them noise.
- **How often would it have fired?** As an instant query, for `for: 10m`:
  `max_over_time(count_over_time((EXPR)[11m:1m])[14d:1m])` is the longest run
  of true evaluations per label set, for a group evaluated every minute. It
  fired only if that is 11. In general the step is the group's evaluation
  interval, the inner window is `for:` plus one interval, and it fired only
  if the run reaches `for:` divided by the interval, plus one. List the true
  evaluations with a range query to find each episode.
- **Would it have caught a past incident?** List when the service's
  critical alerts fired, or when the owner says it failed, and check whether
  the new expression was true then. If it would have caught none, say so
  plainly and say what the alert is for instead.
- **A signal with no history** (a limit just switched from reporting to
  refusing, a new exporter): replay the nearest thing that was recorded, such
  as the report-only mark, and call it a stand-in in the hand-over. Name the
  date to review the threshold on real data.
- **Let the owner choose the hold.** When the right `for:` is a matter of
  taste, give the count of firings for several values (none, 5, 10 and 15
  minutes) with the busiest day, and recommend one.
- **Log rules** have no unit tests; replay them as
  [log-rules.md](log-rules.md) describes.

Report the numbers in the hand-over table.

## Routing

The route decides who is notified, so check it with the rule's real labels.

- If the routing repository's Alertmanager file can be rendered locally, run
  `amtool config routes test --config.file=FILE label=value ...` and `amtool
  check-config FILE`.
- Otherwise read the route tree with the labels in hand.
- State the receivers reached. If a catch-all pages for everything, say so
  plainly: a lower severity does not stop a page unless a route does.

### The routing change

- **One pull request to the routing repository holds all of it and nothing
  else:** the route, its receiver, the site's record of the routes, and the
  secret, which the person adds to the same branch. The site file has the
  recipe. Keep helper scripts and longer documentation out of it: a reviewer
  should see a few dozen lines.
- **Who it sends to:** the responding team's on-call list, shared by that
  team's systems, not a new list per service. Propose a destination only for
  a system that has, or is about to get, alerts of its own; a system's own
  cache or database goes with the system.
- **A person creates the paging service or channel and adds its secret.**
  Offer to walk them through the site file's setup steps, one at a time with
  the names filled in, and check each is done before the next (who is on the
  first level of the on-call list is the one most often missed). Never ask for
  the secret or for a screenshot that shows it.
- **It must not be merged before the secret is in place:** the configuration
  does not render without it. Say so in the hand-over.
- **A route that stops at the new destination has no fallback:** a wrong
  secret or an empty on-call list means the alert reaches nobody. After it is
  deployed, have the person send a test to each new destination and confirm
  who is notified, before the rules rely on it.
