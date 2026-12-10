# Log (Loki) alert rules

Use a log rule only for a failure no metric shows. A metric rule is cheaper,
has unit tests and counts events exactly; check for one first, including the
service's own error counters and what its callers and balancer count. A
metric shows the failure only if it moved during a real occurrence: a unit
state or `up` series shows a job that stopped, not one that runs and fails
every time. If a metric does show it, the alert is a metric rule: write it in
the same change or list it in the hand-over as missing. A series with no
alert on it covers nothing.

The rule checker only parses the expression. It accepts a rule that matches
every line or nothing, so the replay below is the test.

## Find the signature

1. List the streams of one host (`series`) and find every unit the service's
   roles install: workers, timers, helper jobs. Read a few hours of each, and
   the source for the message text. Tally the lines that name a failure (the
   last line of a traceback, a log message), not the lines around them, and
   note the line a healthy run writes.
2. Sort what you find. Most error output is one request, one user or one bad
   input, and is not an alert. Keep a failure of the service itself: a
   dependency it cannot reach, a resource it has run out of, a crash loop, a
   background job that fails while its unit stays active. The one exception
   is a limit that keeps refusing a client for a sustained time: that is a
   warning (design reference), counted over a window, not per request.
3. Pick the one line that names it and is written once per occurrence, never
   a level, "Traceback" or a pattern like `error|fail`.

## Write the rule

```logql
sum by (host) (count_over_time(
  {service_name="example"}
    |= "exact text from the source"
  [10m])) > 3
```

- **Narrow selector first, literal filter second.** Select the stream by its
  indexed labels as tightly as they allow, with values read from the stream
  (a selector that matches nothing passes the checker), then filter with `|=`
  on a literal. Add a parser or a regular expression only if the literal
  cannot do it. The ruler runs the query every minute for as long as the rule
  exists.
- **Aggregate to the labels a person needs** (`sum by (host)`). Every other
  label set is a separate alert, so never keep a request, user or file label
  unless one alert per value is wanted.
- **Set the threshold above normal operation.** A restart, a deploy or a
  failover writes alarming lines too (a stopped service logs a failure).
  Replay across one and set the count so it stays quiet. With no matching
  line the expression returns nothing, not 0: `> N` works and resolves by
  itself; `< N` and `== 0` never fire.
- **The window is the hold time.** The alert fires while the window still
  contains enough matches, so `[10m]` with `for: 0m` clears at most ten
  minutes after the last one. Add `for:` only to require that the failure
  continues. Each evaluation reads the whole window of the selected streams;
  for a window
  of hours give the rule group a longer `interval:` (`5m`).
- **Silence is not health.** A failure that stops the lines never fires a
  count, and clears one that was firing. Where a healthy run writes a line at
  a steady rate, alert on its absence instead; that also covers a job that
  hangs or stops:
  `absent_over_time({host="HOST", service_name="example"} |= "success text" [W])`,
  with W the longest normal gap in the replay plus the failed runs you
  tolerate. Its labels are the selector's `=` matchers, so write one selector
  per host, not a regex. It also fires when the host's logs stop arriving.
  Otherwise say in the hand-over what the rule cannot see.
- In the description, give the query that shows the lines.

## Replay

Every query, here and in the search above, covers one host and at most one
day; `stats SELECTOR START END` gives its size first. Tally several patterns
in one query (`|~ "a|b" | regexp "(?P<k>a|b)"` with `sum by (k)`), not one
query each.

- **Find the days.** Run the rule's inner expression as an instant query at
  the end of each day: `sum by (host) (count_over_time(SELECTOR FILTER [1d]))`.
- **Then test the rule itself.** A daily total does not say whether it fires:
  four matches in four minutes and four an hour apart count the same. For
  each burst, run the rule's own expression with its own window as an instant
  query at the time of the burst's last line. It fires only if that returns a
  value. With `for:`, repeat the query at every evaluation interval across
  the hold period: it fires only if each one returns the same label set.
- **Absence rules.** Fetch each day's success lines (`range`, with a limit
  above the day's count: a truncated or `incomplete` result invents gaps),
  join them across the days and take the longest gap between consecutive
  timestamps, counting the gaps before the first success and from the last
  one to the end of the replay: a job that stopped has no later line to
  close it.

Then:

- For every day with matches, read the lines and say what each burst was.
- Check a day with a known failure (it must match) and a day with a deploy
  or restart (it must stay under the threshold).
- Report matches per day, the threshold, and how many alerts that gives.
