# Host metrics from node_exporter

Most NSLS-II hosts run Prometheus `node_exporter`, so CPU, memory, disk,
network, systemd and uptime for a host are in Mimir. Run every query below with
`scripts/mimir.py` (`query` for a current value, `range` for a time series). Put
the PromQL in **single quotes** so the shell leaves `{}` and `"` alone.

## Site-dependent values

How scrape jobs are named, how `instance` is written, and which labels group
hosts differ between deployments, so they are not fixed in this skill. They are
in the "Mimir (node_exporter) layout" part of the "Observability" section of
`../_site/nsls2.md`, relative to the skill directory. Read it before building a
selector. If it is missing, stop and tell the user the site data is not
deployed here; do not guess label names or values. In the queries below these
placeholders stand for the values given there:

| Placeholder | Meaning |
| --- | --- |
| `JOB_RE` | regular expression matching the node_exporter scrape jobs |
| `HOST` | the full `instance` value of one host |
| `SHORT` | the host's short name, when `instance` is a fully qualified name |
| `GROUP_LABEL`, `GROUP` | a label that groups hosts, and a regular expression for its value |

## What the data looks like

- `up` also holds series from other exporters, so always select the
  node_exporter targets by job (`job=~"JOB_RE"`). List the scrape jobs with
  `mimir.py values job`.
- Select one host with `instance="HOST"`. If you only know the short name, match
  it with `instance=~"SHORT\\..*"` where `instance` is a fully qualified name.
- Hosts carry labels that group them (for example a host group or a location).
  Use `mimir.py labels` and `mimir.py values LABEL` to see which exist, and the
  site file for what they mean.
- Exporter versions can differ between hosts, so a metric can be missing on some
  of them. Check how many hosts have a metric before drawing conclusions about
  the fleet: `count by (version) (node_exporter_build_info)`.
- A counter such as `node_cpu_seconds_total` is only useful through
  `rate(...[5m])`.

Replace `HOST` below with the full `instance` value.

## Is the host monitored and up?

```bash
mimir.py query 'up{job=~"JOB_RE",instance="HOST"}'            # 1 = up, 0 = down
mimir.py query 'up{job=~"JOB_RE",instance=~"SHORT\\..*"}'     # when only the short name is known
mimir.py query 'up{job=~"JOB_RE",GROUP_LABEL=~"GROUP"} == 0'
```

No result means the host is not scraped by node_exporter, not that it is
healthy.

## CPU, memory, disk, load

```bash
# CPU used, percent
mimir.py query '100 * (1 - avg by (instance) (rate(node_cpu_seconds_total{mode="idle",instance="HOST"}[5m])))'

# Memory used, percent
mimir.py query '100 * (1 - node_memory_MemAvailable_bytes{instance="HOST"} / node_memory_MemTotal_bytes{instance="HOST"})'

# Disk used, percent per mount point
mimir.py query '100 * (1 - node_filesystem_avail_bytes{instance="HOST",fstype!~"tmpfs|overlay|squashfs"} / node_filesystem_size_bytes{instance="HOST",fstype!~"tmpfs|overlay|squashfs"})'

# Free space on / in GiB
mimir.py query 'node_filesystem_avail_bytes{instance="HOST",mountpoint="/"} / 1024^3'

# Receive rate in bytes/s per interface. Do not sum them: a bond or bridge
# (bond0, br0) carries its member interfaces' traffic, so adding them counts it twice.
mimir.py query 'sum by (instance, device) (rate(node_network_receive_bytes_total{instance="HOST",device!~"lo|veth.*|docker.*|cni.*|virbr.*|br-.*"}[5m]))'

# Load average over the last hour (range query: START END STEP)
mimir.py range 'node_load1{instance="HOST"}' 2026-10-16T11:00:00Z 2026-10-16T12:00:00Z 300
```

## Uptime, kernel, failed services, clock

```bash
mimir.py query '(time() - node_boot_time_seconds{instance="HOST"}) / 86400'     # days since boot
mimir.py query 'node_uname_info{instance="HOST"}'                               # kernel in the "release" label
mimir.py query 'node_systemd_unit_state{instance="HOST",state="failed"} == 1'   # names are in the "name" label
mimir.py query 'abs(node_time_seconds{instance="HOST"} - timestamp(node_time_seconds{instance="HOST"}))'   # clock offset, seconds
```

## Across hosts

Keep these bounded with `topk` and a group filter. Fleet-wide results change
daily, so run the query instead of quoting numbers.

```bash
mimir.py query 'topk(10, 100 * (1 - node_filesystem_avail_bytes{fstype!~"tmpfs|overlay|squashfs|nfs.*|fuse.*"} / node_filesystem_size_bytes{fstype!~"tmpfs|overlay|squashfs|nfs.*|fuse.*"}))'
mimir.py query 'topk(10, node_load1{job=~"JOB_RE"})'
mimir.py query 'count(up{job=~"JOB_RE"} == 0)'              # targets currently down
mimir.py query 'count by (job) (up{job=~"JOB_RE"})'         # hosts per scrape job
mimir.py query 'count(node_uname_info)'                              # hosts reporting
```

`up == 0` can include decommissioned hosts that are still in the scrape list,
and some mounts (NFS, read-only images) are always full. Check the host before
calling it a fault.

## Finding other metrics

```bash
mimir.py values __name__ | jq -r '.data[] | select(startswith("node_filesystem"))'
```

`mimir.py metadata` returns nothing here because no metric help text is stored,
so use the [node_exporter](https://github.com/prometheus/node_exporter)
documentation for what each metric means.
