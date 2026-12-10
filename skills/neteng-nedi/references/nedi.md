# NeDi API notes

What the `neteng-nedi` helper talks to, what was checked against the production
server (2026-11-06) and what is inferred. Read this when a command returns
something unexpected, or before adding a command.

## The route

```text
skill ── Bearer <Entra token, role from the site file> ──▶ HAProxy (host in the site file)
                                                      │ checks the token, removes it, adds the read-only NeDi account
                                                      ▼
                                              NeDi (Apache, PHP, query.php)
```

The HAProxy rule (`neteng-nedi`; the site notes say where it is kept) allows
`GET /query.php` only, with these parameters and nothing else (a parameter given
twice is refused):

| Parameter | Meaning | Allowed by the proxy |
| --- | --- | --- |
| `t` | table | `devices`, `interfaces`, `nodes`, `nodarp`, `links`, `modules`, `vlans`, `networks`, and, from a later ansible change, `iftrack`, `iptrack`, `nodnd` and `events`. Until that change is deployed the proxy answers 403 for those four, and the helper says so. |
| `q` | one filter | up to 200 characters of letters, digits and `_ . : = < > * + \|`, or percent-encoded printable ASCII (`%20` to `%7E`). Refused if the decoded text contains `union`, `select`, `sleep`, `benchmark`, `information_schema`, `load_file`, `outfile`, `(`, `;`, `--`, `/*` or `#`. |
| `o` | sort column | `-?[a-z0-9_]{1,32}`, a leading `-` for descending |
| `l` | limit | `N` or `N,OFFSET` |

Everything else, such as `t=users`, `t=configs`, `m=csv` or an unknown
parameter, gets `403` from the proxy. The helper's table and column lists
(`TABLES` in `neteng_nedi.py`) are kept inside this list; if the rule changes,
change both.

## Query syntax (checked)

- **One condition**: `column OP value`, with **spaces** around the operator.
  Operators: `=`, `LIKE`, `<`, `>`.
- `device=sw1` (no spaces) gives `ERR400:Invalid query!` **with HTTP 200**.
- Quotes are part of the value: `device LIKE 'sw%'` matches nothing. Do not
  quote.
- **A value with a space is rejected** (`ERR400`), for example `location LIKE
  %Network Room%`; `%Network%Room%` works. The helper turns a space in LIKE text
  into `%` and re-checks the exact text. `_` is a one-character wildcard too, so
  `sw_a` matches `sw-a1`; the exact text is re-checked here for it as well.
- `LIKE` takes `%` as the wildcard (sent as `%25`); `*` is not a wildcard. `=`
  and `LIKE` ignore case.
- `and`, `or` and a second condition are refused (`ERR400`). The helper applies
  extra filters itself.
- Failures arrive as HTTP **200** with a body that starts `ERR`: `ERR401:Invalid
  credentials!` (the proxy's NeDi account is wrong), `ERR400:Invalid query!`,
  `ERR500:JSON - Table ... doesn't exist`. A JSON array is success.
- The answer is a JSON array. **The first element describes the NeDi host**
  (`machine`, `nedi`, `nodename`, `release`, `sysname`, `version`); the rows
  follow. The `nedi` field holds the placeholder `%VERSION%` here.

## Value formats (checked)

| Data | Stored as |
| --- | --- |
| IPv4 address (`devices.devip`, `nodarp.nodip`, `networks.ifip`) | an **integer** (`192.0.2.1` is `3221225985`); `0` means unknown. IPv6 is kept elsewhere (`ifip6`) and is not supported. |
| MAC address (`nodes.mac`, `nodarp.mac`) | 12 hex digits, no separators; matched ignoring case |
| Times (`firstdis`, `lastdis`, `firstseen`, `lastseen`, `lastchg`, `ipupdate`, `time`, `cfgchange`) | epoch seconds, `0` means never; the helper prints Eastern time |
| `interfaces.speed` | bits per second (`1000000000` is 1 Gb/s); `0` when down or unknown |
| `interfaces.duplex` | `-` on every row seen |
| `links.bandwidth` | bits per second; `linktype` was `LLDP` on every row seen |
| Device names | not always host names: some are MAC addresses written with colons (`1c:28:af:...`) |

## Tables and the columns the helper prints

The server returns every column. The helper prints only these (an allow-list, so
a column NeDi adds later is not shown), and drops any column whose name looks
like a credential in any case.

| Table | One row is | Printed columns |
| --- | --- | --- |
| `devices` | a discovered device | `device`, `devip`, `type`, `vendor`, `devos`, `location`, `serial`, `devgroup`, `firstdis`, `lastdis`; `device NAME` adds `bootimage`, `description`, `contact`, `sysobjid`, `snmpversion`, `stack`, `cfgstatus`, `cfgchange`, `cpu`, `temp`, `totmac`, `totarp` |
| `interfaces` | a port | `ifname`, `alias`, `ifstat` (and `state`), `speed`, `duplex`, `pvid`, `iftype`, `poe`, `inerr`, `outerr`, `indis`, `outdis`, `lastchg`; derived: `lldp` (from `comment`, only when it starts `LLDP:`), `lag` (the port-channel whose `ifidx` equals `lagidx`), and `in_bytes_last`, `out_bytes_last`, `in_errors_last`, `out_errors_last`, `in_discards_last`, `out_discards_last` (the `d*` columns) |
| `nodes` | a MAC address and the switch port it was last learned on | `mac`, `device`, `ifname`, `vlanid`, `oui`, `nodesc`, `firstseen`, `lastseen` |
| `nodarp` | a MAC to IP mapping from an ARP table | `mac`, `nodip`, `aname`, `arpdevice`, `arpifname`, `srvos`, `ipupdate` |
| `links` | a CDP or LLDP neighbour | `device`, `ifname`, `neighbor`, `nbrifname`, `bandwidth`, `linktype`, `linkdesc`, `nbrvlanid`, `time` |
| `modules` | a line card, power supply or optic | `device`, `slot`, `modclass`, `moddesc`, `model`, `serial`, `hw`, `fw`, `sw` |
| `vlans` | a VLAN on a device | `device`, `vlanid`, `vlanname` |
| `networks` | an IP network on a layer 3 interface | `device`, `ifname`, `ifip`, `prefix`, `vrfname` |
| `iftrack` | a MAC address moving to a switch port | `mac`, `device`, `ifname`, `vlanid`, `ifupdate` |
| `iptrack` | an IP address changing hands in ARP | `mac`, `nodip`, `arpdevice`, `arpifname`, `ipupdate` |
| `nodnd` | an IPv6 neighbour | `mac`, `nodip6`, `aaaaname`, `nddevice`, `ndifname`, `srv6os`, `ip6update`; read by MAC only (see below) |
| `events` | an entry of the NeDi event log | `time`, `level` (and `level_name`), `class`, `source`, `device`, `info` (credential-looking words masked, cut at 300 characters) |

### Never printed

- **`devices.readcomm`, `devices.writecomm` and `devices.login`** hold SNMP
  community strings and a login name. On the production server `readcomm` was
  filled in on 60 of 400 devices sampled (15%); `writecomm` and `login` were
  empty in the sample. They are readable by anyone with `Network.Read` through
  the proxy (network engineering was to be told), but this skill never prints,
  saves or repeats them, and there is no option to.
- Also skipped: `devices.cuslabel` and `cusvalue` (free text), `nodes.noduser`
  (a person's name), and every column not in the table above.

## `interfaces.ifstat`

A bit field. The NeDi guide says 0 is admin down and 128 is unknown (an access
point that is not polled). The data supports the rest: on one switch, `3` had
link speed on 59 of 78 ports and `1` on none of 3, so **3 is up (admin up and
link up)** and **1 is admin up with no link**. The helper's `state` is `up` (3),
`down` (1), `admin-down` (0), `unknown` (128) and `other(N)` for anything else,
such as 2 (4 of 40 rows sampled, never with a speed). `ifstat` is always printed
as well, so say which one you used. This is inferred; confirm with network
engineering before relying on `down`.

## What NeDi does not hold

There is no login to the switches from here. These were checked on 2026-11-06
(directly on NeDi from a host with the read-only account, and in the network
Prometheus), and they go to network engineering:

- A port's **tagged or allowed VLANs** and whether it is an access or trunk
  port. `interfaces.pvid` is the untagged (native) VLAN only, and `vlans` lists
  VLANs per device, not per port. The only place NeDi could keep them is
  `configs`, which has **0 rows** (`cfgstatus` is `--` on all 500 devices, so no
  configuration is backed up), and it is not published through the proxy.
- **Configured speed and duplex.** `speed` is the operating speed; `duplex` is
  `-` on almost every row.
- **LACP mode and state, and STP state.** NeDi keeps LAG membership (`lagidx`)
  only; the NeDi screens read the rest from the switch live.
- **History of VLANs on a port.** `iftrack` records a MAC moving between ports.
  On a switch whose hosts do not move it has no rows.
- Error and discard **rates over time**. The `d*` columns are the change since
  the previous counter read, one value per port; the interval is not stored and
  there is no time series (NeDi's graphs come from RRD files, not the database).
  The network Prometheus has per-port `ifInErrors`, `ifOutDiscards` and the rest
  as time series (`mimir-metrics --target neteng`), but not VLAN membership,
  LACP, duplex or configuration.
- Some hosts. On the access switches checked, several hosts whose ARP entries
  were present had no `nodes` row (no switch port), while other MACs on the same
  switches did. An empty `where` is not proof that a host is offline. Uplink
  ports show no MACs.

A way to get these items without a switch login is for network engineering to
add Q-BRIDGE-MIB (`dot1qPvid`, `dot1qVlanCurrentEgressPorts`,
`dot1qVlanCurrentUntaggedPorts`), IEEE8023-LAG-MIB and EtherLike-MIB to the SNMP
exporter that feeds the network Prometheus. Until then, say so and send the
question to them.

## Other NeDi tables (checked directly, not through the proxy)

| Table | State on 2026-11-06 |
| --- | --- |
| `configs` | exists, **0 rows**, so it is not worth publishing |
| `iftrack`, `iptrack`, `nodnd`, `events`, `wlan` | have rows. `wlan` holds only a MAC and a time and is not published. |
| `monitoring`, `incidents`, `policies`, `inventory`, `locations` | exist and are empty |
| `nodetrack`, `nodiplog`, `devdel`, `stock`, `dns` | do not exist on this server |
| `users`, `system`, `chat` | not checked and never published (`users` holds password hashes) |

## LLDP

`lldp-find NAME` searches both places below with one `LIKE` per table
(`links.neighbor` and `interfaces.comment`), using the longest word of the name
as the filter, and applies the rest of the matching here: separators (space . _
: / -) are interchangeable, case does not matter, and word order does not matter
(`match` says which). With no result it makes one more request, for neighbour
names that start with the same three letters, and ranks them by similarity as
`did_you_mean`. `LIKE` treats `%` and `_` as wildcards, so the filter is a
superset and the exact test is made here. A neighbour port can be a name
(`eno1`, `Et0/0/3`) or, for hosts that send the MAC as the port ID, a MAC
address.

NeDi stores LLDP twice. On the port, `interfaces.comment` is `LLDP:<neighbour
name>` and `linktype` is `LLDD` (`MAC` for a port-channel). In `links`, each row
has the neighbour, its port, its bandwidth and, in `linkdesc`, its management IP
and system description (for example `IP:192.0.2.1 Arista Networks EOS version
...`). `links.nbrvlanid` was empty on every row, so LLDP here carries no VLAN. A
port with more than one neighbour has several `LLDP:` entries in the one comment
(a host and a MAC, for example); the helper shows them as a list. A neighbour
that sends no name is shown by its chassis ID or a hardware string (a server's
UUID or a NIC model). Use LLDP to say what is on a port: on one switch, port
descriptions named the wrong host on two ports and none on four.

## Ranges with no ARP in NeDi

Some routed ranges have no ARP in NeDi, because the router or firewall that
holds the ARP table is not polled for them. `where IP` finds nothing there;
`lldp-find` with the host's name does, because most hosts there send LLDP. The
MLAG partner switches of a pair show no learned MACs, and 1G management ports
often send no LLDP. The site notes (`_site/nsls2.md`) name the ranges, the
devices and how many ports had an LLDP neighbour when they were checked.

## IPv6 (`nodnd`)

`nodnd.nodip6` is printed as standard compressed lowercase text
(`2001:db8::50`), but **it cannot be searched**: `nodip6 = <the exact stored
text>`, upper case, exploded and hex forms all return no rows, so the column is
presumably binary in the database. Filtering by `mac` works, so the helper lists
a host's IPv6 addresses through its MAC (`where MAC`, and `where IP` after it
finds the MAC), and `where IPv6` explains this instead of searching.

In a sample of 500 entries about half were link-local (`fe80::`) and the rest
were in prefixes elsewhere in the laboratory, because NeDi covers all of it. The
helper therefore leaves link-local addresses out (and says how many) and adds a
note to any address it prints. The site notes say where this site uses IPv6.

## The event log (`events`)

Columns: `time`, `level`, `class`, `source`, `device`, `info` (the text).
**`source` is always set**: a device name, or an IP address for something NeDi
does not know (279 of 500 events were IPs). `device` is empty for those and,
when set, is identical to `source` (220 of 220), so the helper filters on
`source`. Levels, from the NeDi guide: 30 other, 50 info, 100 notice, 150
warning, 200 alert, 250 critical; an **acknowledged** event has its level
divided by 10, so a level below 30 means acknowledged and the helper restores it
(none was acknowledged in the sample). Classes by prefix (from the NeDi source):
`ned` discovery, `mon` monitoring, `cfg` configuration, `ln` links, `if`
interfaces, `sec` security, `sp` policy, `usr` user, plus `trap`, `dev` and
`node` for syslog. Meanings seen on this server, from the message text:

| Class | Message |
| --- | --- |
| `nedn` | `SNMP failed with No response from remote host` (a device that did not answer a poll; the largest group) |
| `nedq` | `LLDP sees NAME,MAC with unusable IP on PORT` (a neighbour advertising no usable address; recurring, so not new) |
| `nedj` | `IP/prefix on INTERFACE is configured on DEV, DEV, ...` (an address on several devices; seen for router interfaces) |
| `nedd`, `nedo`, `neds` | new device found, new optic or sensor module found, device type changed |
| `nedm`, `nedc` | available memory below, CPU load above, a threshold |
| `nede` | `CLI Bridge Fwd error: no valid users`: NeDi has no switch logins, which matches `configs` being empty |
| `bugn` | NeDi's own warning, for example `PID ... took longer than 0.9 times rrdstep` |
| `secn` | `Node MAC (vendor) appeared on PORT DESC VlN (network)`: **names the VLAN the node was first seen in** |
| `secj` | `Existing node MAC changed IP to ... and name ...` |
| `secp`, `secf` | more than 9 IP addresses for a MAC (ARP poison), more MAC entries than a threshold on a device or port |
| `lnc` | `PORT (DESC) changed type to LLDD speed from 0 to 1G` (a link changed type or speed) |
| `ifop`, `lnop` | `PORT went down, previous status change on DATE` |

No credential was found in the latest 2000 events (one match of a
credential-looking pattern was part of a neighbour name). The helper masks the
value after a credential-looking word as a second layer, in every string it
prints: after `password:`, `secret=` or `community string:` the rest of the line
(or the quoted value, where a backslash escapes a quote), and after the word
alone the next word. `login:` is masked the same way. Masking twice changes
nothing.

An **acknowledged** event is stored at a tenth of its level (15 for a warning),
so `events --level` compares the level here after undoing that, and NeDi cannot
be asked for it with one condition.

On the access switches checked, every port with a `secn` event shows one VLAN,
equal to its untagged VLAN, and ports whose descriptions mention a second VLAN
have none.

`iftrack` and `iptrack` are busy elsewhere (500 MAC moves and 500 address
changes across the campus in the last day) but empty for switches whose hosts do
not move, so `history` has nothing to say for those hosts.

## Time and age

NeDi runs several times a day and stamps what it reads with the **start time of
the run**, not with the time it read the device. Observed on 2026-11-06 to
11-08:

- A run takes many hours. ARP data for a router can arrive about a day after the
  stamp of the run that collected it: the ARP history of a host that first
  answered on 2026-11-07 carried the stamp of the run that started on
  2026-11-06, and ARP updates for a group of routers were absent from a run's
  stamp when checked the next morning, then present a day later.
- Runs overlap, and an expected run can be missing (the third daily run was
  absent two days running). Which devices a run fully re-reads rotates: a
  device's `lastdis` is stamped by the run that last did.
- On the switches checked, `nodes.lastseen`, `lastdis` and the interface
  counters usually carry the same stamp, while the ARP update times of the
  router differ.

So no stamp is the age of the data. `devices.lastdis` is the run that fully
discovered the device, `nodes.lastseen` and `nodarp.ipupdate` the run that last
saw a MAC or an address, and the `*_last` counters are the change since the
previous read, of unknown length. A freshness warning built on the stamps would
be wrong in both directions, so the tools print the stamp as "collected in the
run of", and the site notes keep the schedule and what was seen.

## Layer-2 VLANs and what NeDi can see

NeDi learns the VLAN and address of a host on a tagged sub-interface only from
the ARP table of the switch that routes that VLAN (`nodarp`, `iptrack`, the
`arpifname` of the router, `Vl<id>`). A VLAN used only at layer 2, with no
traffic between its hosts and the switch, gives the switch nothing to learn:

- A host with an untagged VLAN and a tagged sub-interface on such a VLAN shows
  only its untagged VLAN. It uses one MAC for both, and the MAC table keeps one
  row per MAC.
- Two hosts set up identically can differ. One appeared on the VLAN in the ARP
  history for a month, because something routed reaches its address on that VLAN
  and so the switch has its entry (the neighbour table of the host held the
  switch's own address); the other appeared only after something sent it ARP
  requests to the VLAN's gateway on a timer.
- ARP is therefore evidence about the hosts that talk to the switch, not about
  the port: it shows the VLAN for the port of that host. The `nodarp` entry
  holds one address per MAC; the history (`iptrack`) holds all of them.
- A host's own neighbour table, which an operator can read, names the MACs it
  talks to on the VLAN, and those MACs found in `nodes` or `links` show which
  other ports carry it. NeDi alone could not.

The switch's per-VLAN MAC table and the VLAN membership of each port (the
Q-BRIDGE-MIB: `dot1qTpFdbTable`, `dot1qVlanCurrentEgressPorts`) would show every
host on its VLAN from its traffic alone. NeDi does not collect them here, so ask
network engineering. The site notes say which VLANs are layer 2 only, which
hosts were checked, and what the `network` role of the site does about it.

### `port-vlans`: what it can and cannot show

It joins two tables for one device (two requests): `interfaces` (the untagged
VLAN, `pvid`) and `nodes` (the VLAN each learned MAC was seen on). It prints,
per port, `untagged_vlan`, `learned_vlans` (VLAN to MAC count) and `macs` (a
count; **no MAC address is printed**). `other_vlans_seen` lists learned VLANs
that differ from the untagged one; that is the only sign of tagged traffic NeDi
gives. Ports that are down with no MAC are left out unless `--all` is given. A
port with an untagged VLAN of 0 is a port-channel, SVI or other virtual
interface. `nodes_capped` is true when 500 MAC rows were fetched, so a busy
switch may show only part of its MACs.

## Where a host is: what `where` combines

Four sources, because each misses hosts the others find. On 2026-11-06 a test of
the first version of `where` failed on a server NIC that NeDi knew well:

| Source | Table | Finds | Misses |
| --- | --- | --- | --- |
| MAC table | `nodes` (`mac`) | the port a MAC was last learned on, and its VLAN | hosts the switches never learned (about half of those on the access switches checked) |
| LLDP port ID | `links` (`nbrifname = MAC`) | hosts that send their MAC as the LLDP port ID (most Linux servers): switch and port | hosts that send no LLDP |
| ARP, current | `nodarp` (`mac`, `nodip`, `aname`) | one address and name per MAC | other addresses of the same MAC, and any range with no ARP in NeDi |
| ARP, history | `iptrack` (`mac`, `nodip`) | **every** address a MAC has had, with the VLAN of the interface that learned it (`Vl759`) | a host whose address never changed leaves no history |
| LLDP description | `links` (`linkdesc LIKE IP:addr%`) | the neighbour that advertises this management IP, which finds hosts in ranges with no ARP | hosts without LLDP |

Example: the NIC of a server that sends LLDP has no row in `nodes`, and its
current ARP entry is one of three. Its ARP history shows addresses on three
VLANs (about 20 sightings each, the three names alternating every cycle). One
MAC answering on three VLANs behind one port usually means those VLANs are
tagged there. It is evidence, not the configuration.

Reading the answer: `nodes` gives where the MAC was **last learned**, so an
uplink port means the host is further away (`port_detail.uplink`). The result is
the state at `last_seen`, not now. `nodarp` keeps one address per MAC and says
so only through `iptrack`; use the history, not the current entry, to list a
host's addresses. A name search uses `nodarp.aname` and the LLDP neighbour name
together.

## A MAC address that is not 12 digits

`where` reads three shapes besides a full MAC. Six groups of one or two hex
digits separated by `:` or `-` are macOS `arp` output, which drops leading zeros
(`0:e0:4c:68:1:2` is `00:e0:4c:68:01:02`): each group is padded and the result
is looked up. A MAC cut short (8 to 11 hex digits, with or without separators)
is looked up as a prefix in `nodes.mac`, `nodarp.mac` and `links.nbrifname`
(three requests) and the MACs that start that way are returned as
`did_you_mean`. The macOS reading and the cut-short reading can both be true of
one input (`98:b7:85:25:13:0` is `...:13:00` to macOS but was a truncated
`...:13:0c`), so when the padded MAC finds nothing the candidates are listed
too. Nothing is chosen for the user. Fewer than 8 digits is not treated as a
MAC, and an input that matches no MAC prefix is searched for as a host name. The
three prefix queries are counted on top of `where`'s usual 8 requests, so a host
whose name only looks like hex (`deadbeef`) is still answered.

## `ports`: one table for a whole switch

Four requests: `interfaces`, `nodes` (learned MACs and their VLANs), `events`
(class `secn`: "Node MAC appeared on Et23 name Vl752 (203.0.113.0/24)", which gives
the VLAN a host was first seen in) and `vlans` (the VLAN names, which on this
site are the subnets, so the same name drives `--ips`). With `--history`,
`links` and one `iptrack` per LLDP host that has no learned MAC (at most 10
ports).

| Column | Source |
| --- | --- |
| State, speed | `interfaces.ifstat`, `speed` |
| Which interfaces | Ethernet (`iftype` 6) and LAGs (161, or a `Po`/`ae` name); VLAN, loopback, tunnel and internal interfaces only with `--all` |
| Untagged VLAN | `interfaces.pvid`; a LAG member (`lagidx`) takes the `pvid` of its port-channel, because the VLAN is configured there |
| Other VLANs seen | learned MACs (`nodes.vlanid`), first-seen events, and with `--history` the ARP history (`Vl760`) of the LLDP host's MAC |
| Use | `ifstat` plus the `** NOT IN USE **` label, the LLDP neighbour, learned MACs, and whether the counters ever moved |
| Host | the `LLDP:` comment of the port; failing that, the DNS name of the address ARP has for the port's MAC (marked DNS). The port description is not used: it is often stale |
| MAC | the MACs learned on the port (`nodes`), and the LLDP neighbour's port-ID MAC when the links were read (`--history` or `--ips`); at most 4 are listed |
| IP (name), with `--ips` | `nodarp` rows for the MACs on the port (learned MACs and the LLDP port-ID MAC). One request per VLAN whose name is an IPv4 subnet (`nodip > first address - 1`, sorted by `nodip`, then filtered here), not one per MAC; hosts on a VLAN whose name is not a subnet (or on no VLAN) are looked up one by one afterwards, with all ARP reads capped at 8 together, and a note names the hosts that did not fit. `LLDP a.b.c.d` is the management address in the port's LLDP description, shown when it differs from the ARP address |
| Description does not match the host (shown only with `--description`) | a host-like word in the description (it has a digit or a hyphen) that is none of the host's names (LLDP name, DNS name without the domain), allowing the VLAN suffix (`ioc1` and `ioc1-751`). Checked on one access switch: five stale labels, no false positives |

For a port that is down the Host column shows its label, marked `(label)`: no
LLDP or ARP exists to say what belongs there, so the label is the only clue and
is shown as one. Labels of ports that are up are not shown.

A free port can carry a label such as `** NOT IN USE **` (the site notes say
whether and how this site does), and the description of an uplink can name the
far end and its port-channel. `ever_carried_traffic` is `inoct + outoct > 0`
since the counters were last reset, so a down port with no description and
traffic in the past is `down (was used)`. With `--history`, the VLANs of a
server NIC that the MAC table never learned were found from its ARP history.
With `--ips`, ports with a learned MAC but no ARP entry (mostly motion
controllers and terminal servers) show no address; one with an LLDP management
address shows that. The site notes keep the figures from the switches that were
checked.

## `port`: what it gathers

One port, from `interfaces`, `links`, `nodes`, `iptrack` (for up to three MACs:
the learned ones and the LLDP neighbour's MAC port ID) and `events` (the
switch's recent events, filtered to this port by name so `Et1` does not pick up
`Et10`). It states what NeDi does not hold. Port names are compared after
normalising the vendor prefixes (`Ethernet`, `eth` to `Et`; `GigabitEthernet` to
`Gi`; `Port-Channel` to `Po`; `Vlan` to `Vl`).

## Sizes

A `devices` row is about 1 KB and a busy switch has 80 or more ports, so the
helper fetches at most 500 rows when it has to filter itself, prints at most
100, and refuses answers over 4 MB. Asking for a whole table is not offered.

## If NeDi changes

- A new column is not shown until it is added to `SHOW` in `neteng_nedi.py`; add
  a test with the real shape. Never add a column that could hold a secret.
- If a command fails with `ERR400`, the `q` syntax changed: re-check the rules
  above with one request and fix the helper, not the caller.
- If `dns` appears (it does not exist here), it would also need adding to the
  proxy list.
