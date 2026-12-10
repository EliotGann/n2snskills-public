# Writing dashboard JSON

## Starting point

Take `schemaVersion` from a dashboard exported from the same Grafana (the site
file records the value seen when it was written). Do not guess it. A small
dashboard has these top-level keys: `uid`, `title`, `description`, `tags`,
`schemaVersion`, `refresh`, `time`, `templating`, `annotations`, `panels`. Give
it a fixed `uid` so a second import replaces the first one instead of making a
copy. Use lower-case tags, and reuse tags the user already has. Leave `refresh`
off unless the panels are cheap: a 5 minute refresh on a long range keeps a
shared cluster busy.

## Datasources

Hard-code the standard datasource in every panel and every target, by UID:

```json
{"type": "prometheus", "uid": "UID-FROM-THE-SITE-FILE"}
```

Use the type and UID the site file gives for the datasource you need. A
datasource variable is only worth adding when a person must switch between
datasources, which is rare for the standard ones.

## Units

Use bytes, not bits, unless the user asks for bits.

- **Data rate:** unit `Bps` (bytes per second, decimal). Query
  `rate(ifHCInOctets{...}[$__rate_interval])` without a multiplier. Use
  `$__rate_interval`, not a fixed window, so the graph stays correct when the
  user zooms.
- **Totals, pies and bars:** unit `decbytes` (decimal: 1 GB is a billion bytes
  and 1 TB is a thousand GB). The plain `bytes` unit is binary (GiB), so a total
  of 1,000 GB would show as about 931 GiB and disagree with other tools.
- **Percent:** unit `percent`.

## Panels that worked for network links

- **In and out on one graph:** draw one direction above zero and the other
  below, and say which in the panel description. Keep both queries positive and
  draw the lower one with the field override `custom.transform` set to
  `negative-Y`, with the axis centred on zero (`axisCenteredZero`). The legend
  and tooltip then show plain figures. Multiplying a query by `-1` shows a
  negative number there. Give the two series different colours (the accent for
  one, light grey for the other).
- **Smooth a busy link:** a 5 minute average drawn every 2 minutes was too spiky
  to read in a small panel. Use a 15 minute average and set the panel and target
  `interval` to `15m`, so there is one point per 15 minutes.
- **A total over the time picker:** a `stat` panel with an instant query,
  `sum(increase(ifHCOutOctets{...}[$__range]))`, unit `decbytes`. The counters
  are exact and the query answers in milliseconds over any range. For a flow
  total, see the Elasticsearch reference.
- **How busy a link is:** the busiest five minutes in the range as a percentage
  of capacity:

  ```text
  100 * max_over_time((
    sum(rate(ifHCInOctets{SEL}[5m])) / (sum(ifHighSpeed{SEL}) * 1e6 / 8)
  )[$__range:5m])
  ```

  `SEL` is the same selector, naming the link's member ports, in the counter and
  in `ifHighSpeed`. Scope both parts to the same ports: an unscoped `ifHighSpeed`
  adds up every port on the datasource and dilutes the result (a 1 Gb/s link
  carrying 500 Mb/s would show about 5 percent, not 50). Use the busier of the in
  and out directions. Name it "busiest moment", not "utilisation", so it is not
  read as an average.

- **Do not add series together** unless you know they are distinct traffic. A
  device seen from two switches, or a Port-Channel and its members, would be
  counted twice. Add the members of one link together, but draw links on
  different routes as separate series or sections, and explain this in the panel
  description.
- **Legends:** shorten long names with `label_replace`, for example
  `label_replace(EXPR, "sw", "$1", "instance", "([^.]+)\\..*")`. In the JSON
  file the backslashes are doubled again, so generate the file from a script or
  check the result in the query editor.
- **Joins:** when a query joins two metrics with `on (instance, ifIndex)`, use
  `group_left()` or the port labels are lost (see the mimir-metrics SNMP
  reference).

## Single-number tiles

- Use a `stat` panel with `colorMode` `value`. For an ordinary figure set
  `fieldConfig.defaults.color.mode` to `fixed` with the accent colour. For a
  number that can mean a problem (a count of faults, say), set the colour mode to
  `thresholds` instead, with an accent-coloured base step and a red problem step.
  A threshold step has no effect while the colour mode is `fixed`, so the number
  would stay in the accent colour even past the problem threshold.
- Set `options.text.valueSize` (in pixels) to the same value on every
  single-number tile. Left on automatic, a tile without a curve shows a number
  about twice as large as its neighbours. Leave it automatic on a tile that shows
  two numbers or long text, where a fixed size could be clipped on a narrow
  screen.
- Set `graphMode` to `none` for a tile with no curve, and make its query instant
  (`instant` true, `range` false), so it asks for the latest value and not a
  range.
- Give a missing value a visible text with `noValue`, so an empty query is not
  shown as a blank tile. Use "No data", never "0".
- **Never end a count of problems with a bare `or vector(0)`.** It makes "no
  problems" read 0, but it also returns 0 when there is no data at all: the
  browser's clock is ahead, so the query time is in the future, or the
  collection failed. The tile then says "0 problems" when it knows nothing.
  Write `(count(PROBLEM) or vector(0)) and on() count(METRIC)`, where `METRIC`
  is the metric the count is made from. With no data the result is empty and the
  tile shows "No data". For a ratio, put the `or vector(0)` round the numerator
  only, so an empty denominator leaves the whole result empty.
- A range query does not make a tile safe against a wrong clock. Near the end of
  the data, a point sees only the series that were scraped in the last five
  minutes, so a count can read low (783 instead of 1,045 in one test). An instant
  query uses the same lookback, so it can undercount in the same way when only
  some series are visible; the guard above catches only the case where none are.
  Use an instant query so a tile with no data shows "No data", and where the
  number of series is known, add a floor such as `and on() (count(METRIC) >= N)`
  so a partial result also shows "No data".
- Test the tile by running the instant query at a time 55 minutes ahead (the
  `mimir-metrics` helper takes the time after the query). It should return
  nothing, and at the current time it should return the real figure. This tests
  only total absence, not a partial result.

## Layout

Build the page from a script, with a helper that places panels in rows.

- A time series or a bar gauge is the full width of the page (24 columns). A pie
  or a table is half (12 columns), and two sit side by side. Never leave a line
  half empty: pair pies so every line is full.
- Put the headline totals in a row of `stat` panels at the top, then the rate
  chart, then the breakdowns. A panel placed above the time picker is not
  possible; the first row of the page is the top.
- A panel's height in pixels is `h * 30 + (h - 1) * 8` for `h` grid rows (a row
  is 30 px and the gap between rows is 8 px). Use it to check that a text panel's
  content fits: a banner of 4 rows is 144 px, a stat of 5 rows is 182 px.
- Keep the same shape in every section, so a reader who understood the first one
  can read the rest.

## Checking before you hand over

```bash
jq empty FILE.json
jq -r '[.. | objects | select(has("uid") and has("type")) | .uid] | unique[]' FILE.json
```

The second command should print only the standard UIDs from the site file. Check
that no two panels share a position and that every line is full.

Then check the queries, one at a time, and read the result:

- **Prometheus:** run each expression through the `mimir-metrics` skill,
  replacing `$__rate_interval` with `5m` and `$__range` with a real range such
  as `24h`. This replays the panel's own query.
- **Flow data:** the `neteng-flow` helper offers fixed `top` and `bandwidth`
  searches and forbids query bodies of your own, so it cannot replay a panel's
  nested aggregations, histogram or bucket script. Use it to check the parts you
  can: that the stream, exporter and address groups you chose return data, at a
  short range and at 24 hours, and that the figures are plausible. Then say at
  handover that the panel queries themselves were not replayed and are untested
  until the user opens the dashboard, unless a guarded replay interface exists.
- Compare the numbers with a source you trust: a total against the counters, and
  a sum of parts against its total.

Checks like these have caught real faults: wrong field names, a stat panel with
no aggregation, a prefix wildcard that was three times slower, and a total that
counted the same traffic at two exporters. Say which checks you ran, and which
you could not. A panel that returns nothing in Grafana is usually a wrong
datasource, a selector that matches nothing, or an expired credential on the
datasource.

## What you cannot check

You cannot open the dashboard in Grafana. Say so, and name what is untested
there: how stat panels and mixed datasources render, any value substitution, and
transformations such as hiding a slice. Give the user the check to run: open the
dashboard and confirm each panel shows data and the titles read as intended.
