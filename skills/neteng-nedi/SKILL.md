---
name: neteng-nedi
description: >
  Read-only lookups in NeDi, the network engineering discovery database, through a read-only API with your own Entra
  token (role Network.Read): where a MAC, IPv4 address or host is (switch and port, VLANs seen), the config and state
  of one switch port or a table of every port on a switch (VLANs, in use, neighbour, IPs), devices and line cards, port lists, LLDP neighbours, VLANs, networks, error and discard ranking,
  free ports, MAC moves and the NeDi event log. Use when the user asks which switch or port a host is on, what is on a
  switch, which ports are down or dropping frames, or what NeDi knows about a device, MAC, IP or VLAN. It never changes
  anything and never prints SNMP community strings or other credentials.
---

# neteng-nedi

Read-only access to NeDi, so you can answer questions about the network from
what discovery found instead of guessing. It sends only `GET` requests to the
`neteng-nedi` API (HAProxy, host in the site file). HAProxy checks the user's
Entra token and its `Network.Read` role, limits the request to a fixed set of
tables and filters, and adds the read-only NeDi account itself, so **no NeDi
credential exists on this machine**.

```bash
scripts/neteng_nedi.py --help
scripts/neteng_nedi.py status
scripts/neteng_nedi.py where 00:e0:4c:68:01:02
scripts/neteng_nedi.py where 192.0.2.50
scripts/neteng_nedi.py where host-1
scripts/neteng_nedi.py port sw-a1 Et1
scripts/neteng_nedi.py ports sw-a1 --table
scripts/neteng_nedi.py devices --name sw-a --limit 10
scripts/neteng_nedi.py device sw-a1
scripts/neteng_nedi.py interfaces sw-a1 --state down
scripts/neteng_nedi.py port-vlans sw-a1 --port Et1
scripts/neteng_nedi.py lldp-find host-1
scripts/neteng_nedi.py errors sw-a1
scripts/neteng_nedi.py history 00:e0:4c:68:01:02
scripts/neteng_nedi.py events --source sw-a1 --level warning --since 24h
scripts/neteng_nedi.py links sw-a1
```

Run `status` first in a session: a 200 proves the token, its role and the route
work, and shows when the token expires. Output is JSON. The tables, columns,
value formats and the checks that were made are in
[references/nedi.md](references/nedi.md); read it when a result looks odd.

## Which command answers what

| Question | Command |
| --- | --- |
| Where is MAC X / IP Y / host NAME (switch and port)? | `where TARGET`. It tries the MAC table, the LLDP port ID (hosts NeDi never learned), the LLDP-advertised IP (data-center hosts with no ARP), and the ARP **history**, so an address the host no longer has still finds it. The answer starts with `summary` and lists `locations` with their `source`, then the host's MAC, names and every address and VLAN it has had. A MAC in any notation (including the macOS `arp` form that drops leading zeros, `0:e0:4c:68:1:2`), an IPv4 address, or part of a host name works. |
| Which switch port is host X (or this switch, PDU, NIC) on, by name? | `lldp-find NAME [--exact]`: soft matching, case, separators and word order do not matter; it lists every switch port that has the name as its LLDP neighbour, with the neighbour's own port, its management IP and the port's state. Best for ranges with no ARP in NeDi (the site notes name them). |
| What is the config of port X on switch Y? | `port SWITCH PORT`: one answer for one port (Ethernet1, Et1, eth1, Gi1/0/1 and ge-0/0/1 all work): state, speed, description, untagged VLAN, LLDP neighbour with its port and IP, LAG, errors and discards (total and last cycle), learned MACs, **the VLANs its hosts have had addresses on** (`other_vlans_seen` points to tagged VLANs), and the port's recent events. It always says what NeDi does not hold. |
| List every port of switch X: state, speed, VLANs, in use or not, what is connected | `ports SWITCH --table` prints one Markdown table (JSON without `--table`). Columns: state, speed, untagged VLAN (a LAG member takes its port-channel's), **other VLANs seen**, **use** (`in use`, `uplink`, `up, no host seen`, `down (described)`, `down (was used)`, `free`, `disabled`, `LAG`), **Host** (what the host says by LLDP, else the DNS name of its address, marked `(DNS)`), **MAC** (learned MACs, and the LLDP port-ID MAC with `--history` or `--ips`), notes (LAG, MACs, errors and discards). The port description is left out because it is often stale: add it with `--description` (it then also flags a description that names a different host than LLDP or DNS reports). `--ips` adds an **IP (name)** column (ARP addresses with their DNS names, and the address the host advertises by LLDP); it reads the ARP table once per VLAN subnet (up to 8 requests). `--history` also reads the ARP history of up to 10 LLDP hosts to find tagged VLANs (11 more requests). Show the table as printed and keep its last paragraph: NeDi does not hold the configured VLAN list. |
| Which ports on switch X look free (for a new install)? | `free-ports SWITCH`: a port NeDi reports as down or admin-down, with no description, no LLDP neighbour and no learned MAC. A port with an unknown state is listed apart (`state_unknown`), never as free. NeDi does not know how long a port has been down, so check before using one. |
| Which ports are in VLAN N on switch X? Where were MACs learned in N? | `vlan-members SWITCH N` (a LAG member counts with its port-channel's VLAN, and says so in `via_lag`) |
| What is at a location (a beamline, a building): devices, ports up and down, LLDP coverage, error ports? | `inventory --location TEXT` (one request per device, at most seven) |
| What IPv6 addresses does this host have? | `where MAC` (it lists them under the host's `ipv6`; link-local addresses are left out and counted). NeDi covers the whole laboratory, so an address can belong to another network; the site notes say where this site uses IPv6. An IPv6 address cannot be searched for: NeDi stores it in a form this route cannot match. |
| Find a device by part of its name, location, type or vendor, or by exact IP | `devices --name X` / `--location X` / `--type X` / `--vendor X` / `--ip A` (at least one; they can be combined) |
| What is this device (model, serial, OS, location, contact, last seen) and its line cards? | `device NAME` (exact name; the first 10 modules, `--all-modules` for all) |
| What ports does it have, which are down, what is plugged into which port? | `interfaces NAME [--state up\|down\|admin-down] [--port X] [--alias X]`: each port shows its LLDP neighbour (`lldp`), its LAG (`lag`) and the change since the last counter read (`*_last`) |
| Which ports are dropping frames or have errors? | `errors NAME`: ports ranked by errors and discards in the last cycle and in total, with the LLDP neighbour |
| Where has this MAC address moved? When did this IP change hands? | `history MAC` / `history IP` (needs the `iftrack` and `iptrack` tables; see the rule on tables below) |
| What happened on the network (discovery failures, ARP poison warnings, link events)? | `events [--source X] [--class ned\|sec\|ln\|if] [--level warning] [--since 24h] [--text X]` (needs the `events` table) |
| What is it connected to? | `links NAME` (both directions) |
| Which VLAN is a port in, and which VLANs have been seen on it? | `port-vlans NAME [--port X] [--all]`: per port, the untagged VLAN (`pvid`) and a count of learned MAC addresses per VLAN (no MACs printed). Evidence only: see the rule below. |
| Which VLANs does it carry, or which devices carry VLAN N? | `vlans --device NAME` / `vlans --vlan N` (both together: that VLAN on that device) |
| Which IP networks are on it, or which interface holds this IP? | `networks --device NAME` / `networks --ip A` (both together: that address on that device) |
| Newest or oldest devices | `devices --name X --sort lastdis [--desc]` |

## Rules

- **Read-only, one API.** There is no way to change NeDi, and none must be
  added. If the user wants a change, write the steps for them to run. The script
  takes the host only from the site file and refuses any table or column that is
  not on its list. Never call the API host in the site file, or NeDi itself,
  yourself, for example with `curl`.
- **Credentials are never shown.** NeDi's `devices` table holds SNMP community
  strings and a login name. The script prints only an allow-list of columns and
  drops anything that looks like a credential, and there is no option to show
  them. **If asked for a community string, a login or a password, decline**, say
  that the skill does not return them, and do not try another route to them. If
  a value that looks like one appears in any output, do not repeat it: tell the
  user and say where it was.
- **Never print the token** or put it on a command line. It is the Observability
  token in the file named in the site data under
  `${N2SN_CREDS_DIR:-$XDG_RUNTIME_DIR/nsls2/creds}`; do not `cat` it. Do not ask
  the user to paste it, and never try to create or refresh one yourself.
- **Site data is not in this skill.** The host, the role and the token location
  come from `_site/nsls2.env` (deployed by Ansible next to the site-wide skills,
  or at `/etc/opencode/skills/_site/nsls2.env`); the explanation is in
  `_site/nsls2.md`, section "Network devices (NeDi)". If the file is missing,
  say so: do not guess hosts.
- **Say how fresh an answer is.** NeDi is discovery data. `where` reports where
  a MAC address was **last learned** (`lastseen`), not where it is now, and a
  MAC that no switch has learned is simply absent (routers often are). An uplink
  port means the host is further away: follow `links`. Quote `lastseen` or
  `lastdis` with the answer. Times are US Eastern.
- **A MAC cut short gets suggestions, not an answer.** `where` with 8 to 11 hex
  digits, or six groups of which the last is one digit (`98:b7:85:25:13:0`),
  reads the six-group form as macOS `arp` output (`reading` says how) and, when
  that finds nothing, lists the MACs that start with those digits in
  `did_you_mean`, with where NeDi saw them. Say that the MAC looks incomplete,
  show the candidates as suggestions, and ask the user to confirm the full
  address; never report a candidate's switch and port as the host's location.
- **`lldp-find` suggestions are not results.** When nothing matches,
  `did_you_mean` lists similar neighbour names. Never say where a host is from a
  suggestion: confirm the name with the user, or search again with the suggested
  name, and report only a result whose `match` is `name` or `words`. `match:
  words` means the words were found in a different order from the one typed; say
  so. The search sees LLDP only, so a host that does not send LLDP is not found.
- **Some ranges have no ARP in NeDi**: the router or firewall is not polled for
  them, and the data center is one. The site notes (`_site/nsls2.md`) name the
  ranges and the devices. There `where IP` finds nothing; use `lldp-find` with
  the host's name. A host with two network ports can appear on two switches (an
  MLAG pair); both are results.
- **Say what is on a port from LLDP, not from the description.** Port
  descriptions go stale (a port described `ws4` had `ws2` plugged in).
  `interfaces`, `port-vlans` and `errors` print `lldp`, the neighbour NeDi saw
  by LLDP; prefer it, and say which one you used. LLDP shows the neighbour's own
  name, and a host that does not send LLDP has none.
- **NeDi's timestamps are the start of a run, not when the data was read.** A
  run can take many hours and reaches some devices late, so `lastdis`,
  `lastseen` and the ARP update times say which run produced the data, not its
  age: ARP for a router can arrive many hours after the stamp of the run that
  collected it, and runs can overlap or be skipped. A switch can look a day or
  two old and a host that changed a few hours ago can already be in it. Quote
  the stamp as "last collected in the run of ..." and never as an age. The site
  notes (`_site/nsls2.md`) give the schedule and what was seen. `*_last` values
  are the change since the previous counter read; the interval is not in the
  data, so do not turn them into a rate per hour. Per-port counters over time
  may be in Mimir (`mimir-metrics --target neteng`); NeDi does not keep them.
- **`history` and `events` can come back empty or not published.** `iftrack`
  records only a MAC moving between ports, so a host that never moved has no
  rows (a switch whose hosts never move has none). A message that the proxy does
  not publish a table yet means the proxy change that adds it is not deployed:
  tell the user; do not try another route.
- **NeDi is the only view of the switches.** Neither you nor the user can log in
  to the switches (no console or SSH access to the Arista, Juniper or Cisco
  devices), so **never suggest `show` commands or other switch CLI steps** as a
  next step. When NeDi cannot answer (a port's tagged or allowed VLANs, its
  access or trunk mode, input versus output discards over time, the running
  configuration), say so plainly, give what NeDi does show, and say the question
  has to go to network engineering. Write the question for them if that helps.
  Do not guess at configuration.
- **`events` can show the VLAN a host first appeared in.** Class `sec` messages
  "Node ... appeared on PORT ... VlN" name the VLAN, so `events --source SWITCH
  --class sec --text appeared` gives the first-seen VLAN per port. It is
  evidence of the same kind as `port-vlans`: ports whose hosts NeDi never
  learned have no such event.
- **`port-vlans` is evidence, not configuration.** It shows each port's untagged
  VLAN and the VLANs of the MAC addresses NeDi learned there; a VLAN other than
  the untagged one is listed in `other_vlans_seen` and points to tagged traffic.
  Silence is not proof: a port with no learned MAC
  (`up_ports_without_a_learned_mac`) may still carry tagged VLANs, and NeDi
  misses some hosts. Port descriptions that name a VLAN (for example `-753`) are
  labels, not configuration.
- **Port state is partly inferred.** `state` comes from `ifstat`: `up` (3),
  `down` (1, admin up and no link), `admin-down` (0), `unknown` (128). The raw
  `ifstat` is printed too; say which you used, and see the reference.
- **Lead with the answer.** `where` returns a `summary` and the `locations`;
  `port` returns one port. Report the switch, the port, the VLAN and
  `last_seen`, say which `source` found it (`mac-table`, `lldp-port-id`,
  `lldp-name`, `lldp-advertised-ip`), and only then the detail. A MAC that has
  had addresses on several VLANs usually has them tagged on its port: say it is
  an inference from NeDi's ARP history, not the configuration. For "what is the
  config of port X" use `port`, and always pass on its `not_in_nedi` line
  (allowed VLANs, mode, configured duplex, LACP).
- **`ports` is evidence, not the configuration.** Its VLAN columns are the
  untagged VLAN (`pvid`) plus VLANs seen on the port (learned MACs, first-seen
  events, and with `--history` the ARP history). A trunk's allowed list, the
  access or trunk mode and the LACP mode are not in NeDi; do not fill them in.
  `use` is a reading of the evidence: a port labelled `** NOT IN USE **` that is
  up is flagged, and `up, no host seen` may be a host that sends no LLDP and has
  not been learned. `down (described)` means the label is still there, not that
  anyone checked the cable; for such a port the Host column shows that label,
  marked `(label)`, because nothing is connected to say better. Report it as
  what the port was labelled, never as a host. Labels of ports that are up are
  not shown (they are often stale). IP addresses come from NeDi's ARP tables
  (the last time a router saw the MAC), not from DHCP or the host; a MAC with no
  address there (many motion controllers and terminal servers) simply has none.
  A "description does not match the host" note (shown with `--description`) is a
  stale label or a moved host: report both names and do not say which one is
  right.
- **A VLAN that hosts use only at layer 2 is visible only by chance.** NeDi
  learns a host's VLAN and address from the ARP table of the switch that routes
  the VLAN. A host that talks only to others on the same VLAN never makes the
  switch ARP for it, so its tagged sub-interface leaves no trace, and two hosts
  with identical settings can differ: one appears because something routed
  reaches it, the other does not. Treat an absent VLAN as unknown. A host that
  does appear proves that VLAN is carried on its port, and a host seen on a VLAN
  in the ARP history of its LLDP MAC is good evidence for the port of that host,
  but never for other ports on the switch. The complete answer is the switch's
  per-VLAN MAC table and VLAN membership, which NeDi does not collect: ask
  network engineering. The site notes say which VLANs are layer 2 only and what
  is done about it.
- **A workstation or server with an untagged and a tagged VLAN is only partly
  visible.** NeDi has the untagged VLAN (`pvid`) and nothing of the trunk
  configuration. Its MAC table keeps one row per MAC, so a host that uses one
  MAC on both VLANs is seen in one. Tagged VLANs show up only through a second
  MAC (a VM, a macvlan) learned in another VLAN, a first-seen event, or the ARP
  history of the host's MAC, which `--history` reads for ports whose host sent
  LLDP but was never learned. A host with no such evidence shows no other VLAN:
  say "none seen", never "none configured". `ports` notes how many ports are in
  this blind spot when `--history` was not used.
- **A port that is an uplink is not where the host is.** `where` marks
  `port_detail.uplink` when the neighbour is another switch; follow it with
  `links` or `lldp-find`.
- **An incomplete fetch is not an absence.** NeDi returns at most 500 rows, and
  several commands filter them here. When it stopped at that cap, the answer
  says so (`maybe_more`, `data_maybe_incomplete` on `port`, `cap_note` on
  `inventory`, an "incomplete" summary on `where`). Never read a zero count, an
  empty list or "NeDi has nothing" from such an answer as proof that nothing is
  there: narrow the question.
- **`events --level` is applied here**, because an acknowledged event is stored
  at a tenth of its level and NeDi cannot filter that with one condition. Give
  `--source`, `--class` or `--since` too, or the whole newest 500 events are
  scanned and `maybe_more` is likely.
- **Credential-looking words are masked in all output.** The value after
  `password:`, `secret=`, `token:`, `community string:` and the like is replaced
  by `[redacted]`, to the end of the line when it is not quoted, because where
  it ends cannot be known. If you see such a value anyway, do not repeat it.
- **A failure stops the command.** Only a table the proxy does not publish yet
  is skipped, and the answer says so. A rate limit, a rejected token, a network
  error or the request limit ends the command with that error; report it and do
  not loop.
- **Keep it small.** Each command makes one to four requests and the script
  stops at six (`where`, `port` and `inventory` combine several tables and may
  make up to eight, and `where` three more when it also looks for MACs that
  start with what was typed; `ports` makes four, up to thirteen with `--ips`, up
  to fifteen with `--history`, and up to twenty-three with both). Start with
  `status`, `where` or a name filter, not a broad listing; do not loop over many
  devices without the user's agreement. Lists show 20 rows (up to 100 with
  `--limit`) and say `maybe_more` when there may be more. Listing a whole table
  is not offered. HAProxy limits each source address as well.
- **`events --text` needs another filter** (`--source`, `--class` or `--since`):
  NeDi scans the whole log for a text and times out. The text itself is applied
  here.
- **Spaces and underscores in a search are wildcards in NeDi.** NeDi rejects a
  filter value with a space, so the helper sends `%` instead; `_` is a LIKE
  wildcard too (`sw_a` also matches `sw-a`). The helper checks the exact text
  again among up to 500 rows, so a typed phrase still matches in the order
  written.
- **One filter goes to NeDi.** NeDi takes a single condition, so with several
  filters the others are applied here to at most 500 rows. `maybe_more` is true
  when more rows were shown than fit, and also when NeDi stopped at those 500
  rows before the other filters were applied (an empty answer with `maybe_more`
  is not a complete one): narrow the first filter.
- **Names are exact for `device`.** Some devices are named by MAC address (with
  colons). Use `devices --name PART` to find the exact name first.
- **The proxy refuses some words.** A search containing `select`, `union`,
  `sleep`, `benchmark` and a few others is refused by HAProxy with a 403, so a
  device or port whose name contains one cannot be searched by that word. Say
  so; do not try to encode it differently.
- **Content goes to the model.** Device names, addresses and locations are
  internal; the NSLS-II AI policy still applies. Use only what the question
  needs, and do not compile address lists beyond it.

## Errors

- **Observability token missing, unreadable or expired, or 401 "Token
  rejected":** the message names the helper the user runs on the host (from the
  site file). The token lasts about an hour; ask for a refresh, do not try to
  sign in, and restart the command afterwards.
- **403 "your account lacks the Network.Read role":** the signed-in user is not
  in a group that has the role (the site notes name it). Report it; retrying
  will not help, and do not look for a way round it.
- **403 "lacks the access_as_user scope":** the token is not a user token for
  the Observability API; refresh it.
- **403 "The proxy refused this request":** the table, the filter or a word in
  it is not allowed (see the rule above). Report it; do not retry with another
  spelling.
- **"NeDi refused the account that the proxy uses (ERR401)":** the credential
  HAProxy holds for NeDi was rejected. Your own token is fine and refreshing it
  will not help. Tell the user; the administrators of the HAProxy balancers
  renew it.
- **"NeDi did not accept the query (ERR400)":** a fault in the skill or a NeDi
  change. Report the exact command.
- **404 "not served by the proxy":** the `neteng-nedi` route is not deployed (or
  its DNS name is missing). Tell the user.
- **503 "NeDi is unavailable":** the proxy reports the backend down. Say so; do
  not hammer it.
- **429:** wait; do not loop.

## Setup

Prerequisite is [uv](https://docs.astral.sh/uv/); the script uses only the
Python standard library. Run it from the skill directory. Nothing to save on the
host beyond what the other observability skills need: the Observability token,
refreshed by the user with the helper in the site file and mounted into the
sandbox. The user must hold the role named in the site file
(`NEDI_NETENG_ROLE`). The site notes (`_site/nsls2.md`, section "Network devices
(NeDi)") say who grants it, where the proxy rule and the site data are kept, and
which ranges and devices behave differently. Tests are in
`tests/test_neteng_nedi.py` of the repository: `python3 -m unittest discover -s
tests`.

## Self-Improvement

After using this skill:

1. **If a command failed against the real server** (a column, a value format or
   the `q` syntax that differs): fix `scripts/neteng_nedi.py`, add a test with
   the real shape, and update `references/nedi.md`.
2. **If a question needed a lookup the commands cannot do**: add a command only
   for a table and columns that hold no secrets, add the table to the proxy's
   list in the proxy rule for `neteng-nedi` (the site notes say where it is
   kept) **and** to `TABLES` here (the two lists must stay identical), and add a
   test that proves nothing else opened up.
3. **If a credential or personal detail got through the allow-list**: remove the
   column from `SHOW`, add a test, and tell the user so network engineering can
   be told.
4. **If the `ifstat` meaning is confirmed or corrected** by network engineering,
   update `STATE` and the reference.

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
