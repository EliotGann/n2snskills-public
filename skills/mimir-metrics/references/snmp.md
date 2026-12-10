# Network switch metrics from SNMP

The network Prometheus (`--target neteng`) holds SNMP data for the network
switches: interface status, speed, traffic counters, errors and discards. Run
every query below with `scripts/mimir.py --target neteng` (`query` for a current
value, `range` for a time series). Put the PromQL in **single quotes** so the
shell leaves `{}` and `"` alone.

## Site-dependent values

Job names, how switches are named and how ports are named differ between
deployments, so they are not fixed in this skill. They are in the "Network
Prometheus (SNMP) layout" part of the "Observability" section of
`../_site/nsls2.md`, relative to the skill directory. Read it before building a
selector. If it is missing, stop and tell the user the site data is not
deployed here; do not guess label names or values. In the queries below these
placeholders stand for the values given there:

| Placeholder | Meaning |
| --- | --- |
| `SNMP_JOB` | the scrape job that polls the switches |
| `SWITCH` | the full `instance` value of one switch |
| `SHORT` | the switch's short name, when `instance` is a fully qualified name |
| `PORT` | the `ifName` of one port |
| `PO_RE` | regular expression matching Port-Channel (LAG) interface names |
| `MEMBER_RE` | regular expression matching physical port names |

## What the data looks like

- It is IF-MIB data plus `sysName` and `sysUpTime`. Per port you get status
  (`ifOperStatus`, `ifAdminStatus`), speed (`ifHighSpeed`, in Mb/s), traffic
  (`ifHCInOctets`, `ifHCOutOctets`, packet counters), `ifInErrors`,
  `ifOutErrors`, `ifInDiscards`, `ifOutDiscards` and `ifLastChange`.
- A port is one series per `instance` and `ifIndex`. Join different metrics on
  `on (instance, ifIndex)`. `ifName` is the port name and `ifAlias` is the
  description configured on the switch, which usually names what is connected.
  Write the join as `on (instance, ifIndex) group_left()`: without
  `group_left()` the result keeps only `instance` and `ifIndex`, and the port
  name and description are lost.
- `ifOperStatus` values: 1 up, 2 down, 6 not present (empty slot), 7
  lowerLayerDown (for example a Port-Channel with no working members).
  `ifAdminStatus`: 1 enabled, 2 disabled.
- A counter such as `ifHCInOctets` is only useful through `rate(...[5m])`.
  Multiply by 8 for bits. "In" and "Out" are from the switch's side: "Out" is
  traffic sent to the connected device.
- The `Vlan*` interfaces are routed (layer-3) VLAN interfaces. They show which
  VLANs a switch routes, not which VLAN a port is in.
- **Not collected:** LACP (LAG-MIB), LLDP neighbours, VLAN membership per port
  (access or trunk), the switch configuration and hardware model data. Do not
  claim any of these from this data; say that it is not collected. `ifAlias` is
  the only hint about what is on the other end of a port, and it is only as
  good as the descriptions people entered.
- The SNMP job has a very large number of series (hundreds of switches, tens of
  thousands of ports). Never select by metric name alone across the fleet, or
  with `{__name__=~".+"}`. Use `count by`, `topk` or a threshold, and a
  `SWITCH` selector for one switch.
- Show results on the screen only: process them with `jq` on standard output.
  Do not write query results to files.
- `values LABEL [START] [END]` takes no selector. To list what matches a
  selector use `series` with a narrow selector and explicit start and end.

## Which switches are monitored and up?

```bash
mimir.py --target neteng query 'count by (job) (up)'
mimir.py --target neteng query 'up{job="SNMP_JOB"} == 0'      # switches not answering
mimir.py --target neteng query 'topk(5, scrape_duration_seconds{job="SNMP_JOB"})'
```

A scrape that takes about 10 seconds usually timed out: look at that switch
first. `up == 0` means the exporter could not poll it, not necessarily that the
switch is down.

## Port status

```bash
# Ports that are enabled but down, switches with the most first
mimir.py --target neteng query 'topk(10, count by (instance) (ifOperStatus{job="SNMP_JOB"} == 2 and on (instance, ifIndex) ifAdminStatus == 1))'

# Ports that are up on one switch, with their descriptions in the ifAlias label
mimir.py --target neteng query 'ifOperStatus{instance=~"SHORT\\..*",ifName=~"MEMBER_RE"} == 1'
```

Many access switches have unused ports that are enabled but not connected, so a
high count of enabled-but-down ports is often normal.

## Utilisation

Percent of the link speed over 5 minutes. Run the "In" and "Out" forms
separately, and keep the threshold high enough to give a short list.

```bash
mimir.py --target neteng query 'round(100 * rate(ifHCOutOctets{job="SNMP_JOB"}[5m]) * 8 / 1e6 / on (instance, ifIndex) group_left() (ifHighSpeed > 0), 0.1) >= 50'
mimir.py --target neteng query 'round(100 * rate(ifHCInOctets{job="SNMP_JOB"}[5m]) * 8 / 1e6 / on (instance, ifIndex) group_left() (ifHighSpeed > 0), 0.1) >= 50'
```

A brief burst is not a problem. To see whether a link is full for long
stretches, average over a day with a subquery (the `[24h:5m]` part), and look at
the maximum as well. Do this for one switch at a time, taking the candidates
from the queries above: a subquery over the whole fleet computes utilisation for
every port at every 5 minute step, and a threshold only filters the final
result, so it can run into sample limits or the 60 second timeout. Scope both
metrics, the counter and `ifHighSpeed`, to the switch:

```bash
mimir.py --target neteng query 'round(100 * avg_over_time((rate(ifHCOutOctets{instance="SWITCH"}[5m]) * 8 / 1e6 / on (instance, ifIndex) group_left() (ifHighSpeed{instance="SWITCH"} > 0))[24h:5m]), 0.1) >= 70'
mimir.py --target neteng query 'round(100 * max_over_time((rate(ifHCOutOctets{instance="SWITCH",ifName="PORT"}[5m]) * 8 / 1e6 / on (instance, ifIndex) group_left() (ifHighSpeed{instance="SWITCH"} > 0))[24h:5m]), 0.1)'
```

A port that is both heavily used and dropping packets (next section) is a real
bottleneck. 100 Mb/s and 1 Gb/s edge ports reaching their limit are common and
usually only mean that one host is moving a lot of data.

## Errors and discards

```bash
mimir.py --target neteng query 'topk(10, rate(ifInErrors{job="SNMP_JOB"}[1h]) + on (instance, ifIndex) group_left() rate(ifOutErrors{job="SNMP_JOB"}[1h]) > 0)'
mimir.py --target neteng query 'topk(10, rate(ifOutDiscards{job="SNMP_JOB"}[1h]) > 0)'
```

Input errors point at the cable, optic or the device on the other end. Output
discards on a busy port mean the link is congested.

## Ports that flap

Use two signals, because they miss different things. `ifLastChange` moves
whenever the switch changes the port state, even for a bounce shorter than the
scrape interval. `ifOperStatus` only shows a change that lasted long enough to
be scraped.

```bash
mimir.py --target neteng query 'topk(25, changes(ifLastChange{job="SNMP_JOB",ifName=~"MEMBER_RE|PO_RE"}[24h]) > 2 and on (instance, ifIndex) ifAdminStatus == 1)'
mimir.py --target neteng query 'topk(25, changes(ifOperStatus{job="SNMP_JOB",ifName=~"MEMBER_RE|PO_RE"}[24h]) > 2)'
```

Call a port flapping when both agree. A port that only shows up in
`ifLastChange` is not proven: that counter can keep changing on a disabled port,
so check `ifAdminStatus` and the current `ifOperStatus`. A few changes a day on
a workstation or kiosk port is normal (the device sleeps or is switched off). A
switch reboot also resets `ifLastChange`: check
`resets(sysUpTime{instance="SWITCH"}[24h])`. The reason for a flap is in the
switch log, which is not in this data.

## Port-Channels that look like LACP fallback

LACP state is not collected, so this is an inference. A Port-Channel that is
down (`ifOperStatus` 7) while a physical port with the same `ifAlias` on the
same switch is up suggests the device on the other end never formed the bond,
and the switch is using the port on its own.

```bash
mimir.py --target neteng query 'ifOperStatus{job="SNMP_JOB",ifName=~"MEMBER_RE"} == 1 and on (instance, ifAlias) (ifOperStatus{job="SNMP_JOB",ifName=~"PO_RE",ifAlias!=""} == 7)'
```

Limits:

- It depends on the member port and the Port-Channel having the same
  description. A member with a different or empty description is missed, and two
  unrelated ports with the same description would match.
- A bond configured with a static fallback shows the Port-Channel as up with one
  member, so it does not appear here at all.
- Check the traffic on the member ports (see Utilisation). A member that is up
  but carries almost nothing fits a device that is not using the bond.
- Confirm on the switch (`show port-channel detailed` or similar) before acting.

## Checking the other end in Mimir

The description often names a host. Resolve it in DNS and look for that host as
an `instance` in Mimir (the default target, so leave `--target` out):

```bash
mimir.py query 'up{instance=~"HOST.*"}'
mimir.py query 'node_network_up{instance="HOST",device!~"lo|veth.*|docker.*"}'
mimir.py query 'node_network_info{instance="HOST",device!~"lo|veth.*|docker.*"}'
mimir.py query 'node_bonding_slaves{instance="HOST"}'
mimir.py query 'node_bonding_active{instance="HOST"}'
```

A host with `node_bonding_active` lower than `node_bonding_slaves` has a
degraded bond.

A host with no `node_bonding_*` series is inconclusive, not proof that it has no
bond. The exporter may not report bonding on that host, and aggregation may use
teaming or Open vSwitch instead of a Linux bond. First check that the host
reports other `node_network_*` series, then look at its current network
configuration on the host before saying that no LACP bond is set up. Telemetry
cannot show whether LACP was ever configured. Devices without node_exporter
(hypervisors, instruments, appliances) are not in Mimir and have to be checked
on the device.
