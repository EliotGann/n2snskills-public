# Flow data panels (Elasticsearch)

Flow records are ElastiFlow documents in an Elasticsearch datasource. The site
file names the datasource, the flow streams, the exporters (vantage points) and
their sampling. Read it first. The neteng-flow skill explains the data; this
page is about putting it in a dashboard.

## Make every query safe and fast

- **Pin the stream and the exporter.** The datasource has no index pattern, so
  without a filter a query searches every index. Add an `_index` filter for the
  flow stream and `host.name` with the exporter's full name in quotes.
- **Use the exact host name, not a prefix wildcard.** A wildcard such as
  `host.name:name*` made the same query about three times slower over several
  days. The cost is that an exporter that is renamed shows no data until the
  generator is updated: say so in the hand-over.
- **Keep nested terms small.** Three nested terms with 10 buckets each are far
  slower than 5 each over a long range. A table of conversations does not need
  more.
- **Avoid a terms aggregation on `host.name`** over long ranges. For a panel per
  exporter, add one query per exporter, each filtered to that name.
- **Long ranges are slow.** One exporter exports about a billion unsampled
  records a week. A panel can take 30 to 40 seconds over 7 days, and the Grafana
  default limit is 30 seconds, so panels error. Either keep the default range
  short (24 hours or less), or ask the user to raise the datasource timeout, and
  say which you did.

## Stat panels need a time histogram

A stat panel on Elasticsearch is rejected if its query has only a metric. Give
the query a date histogram bucket, and let the stat add the buckets up:

```json
{"bucketAggs": [{"type": "date_histogram", "field": "@timestamp", "id": "2",
                 "settings": {"interval": "auto", "min_doc_count": "0"}}],
 "metrics": [{"type": "sum", "field": "network.bytes", "id": "1"}]}
```

Set the stat's reduce calculation to `sum`. The total then equals a plain sum
over the range: check that once.

## Rates and totals

- **Rate:** sum the bytes per bucket, then divide by the bucket length in a
  `bucket_script` metric, `(params.bytes * 1000) / $__interval_ms`, with no
  multiplication by 8, and use unit `Bps`.
- **Edge buckets can read low.** With an ordinary range such as the last 24
  hours, the first and last buckets are often only partly covered, but the
  divisor is the whole bucket length. A steady 100 B/s seen for the last 10
  seconds of a 60 second bucket shows as about 17 B/s. Either align the query
  bounds to the bucket size, or tell the reader in the panel description that
  the first and last points can dip. For a rate that must be right at the edges,
  use the counters on the Prometheus datasource, whose rate function handles the
  edges.
- **Headline totals:** prefer the exact counters on the Prometheus datasource. A
  flow total from a sampled exporter is an uncertain estimate. It can differ
  from the counters in either direction, and a difference can also come from a
  different filter, time range or vantage point, so check those before blaming
  sampling. Mark it as an estimate and do not say which way it is off.

## Vantage points and sampling

- The same traffic is counted at every device it passes. Never add figures from
  different exporters, and say which one a panel uses in its description.
- Some exporters are sampled (one packet in many). Their byte counts are scaled
  estimates, so put "(estimate)" in the title.
- Two switches of a redundant pair may see the same traffic. Draw them as
  separate series, or say in the description that adding them may count some
  traffic twice.
- Match on address ranges from the site file, not on the subnet-name labels in
  the records, which can be set on one end only.
- An AS label can hold several networks on one record, so slices in a ranking
  can overlap and one flow can appear twice. Say so in the description. To hide
  a slice (for example the upstream provider's label), use a `filterByValue`
  transformation that excludes it, and say that the totals still include it.
  This is untested in Grafana until the user opens the dashboard.

## What the data cannot show

What a panel can name depends on the vantage point you chose. Check in the site
file whether it sees traffic before or after address translation (NAT), and
which directions it exports.

- **After NAT:** traffic coming back from the Internet to internal computers
  arrives at the shared translated addresses, and an address there cannot be
  mapped back to one internal computer. A "top receivers" panel on such a
  vantage can only list hosts that have their own public addresses.
- **Before NAT:** internal addresses are visible, so a ranking of internal
  computers works, but only in the direction the exporter sends. Some exporters
  record one direction only, so an empty result in the other direction does not
  mean there is no traffic.

If the panel you want is not possible on any available vantage, say so in the
panel description instead of leaving the gap unexplained.
