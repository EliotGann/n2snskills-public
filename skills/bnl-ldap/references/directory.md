# BNL Active Directory layout and pitfalls

## Domain controllers and layout

The domain controllers allow anonymous bind and anonymous search. This skill
only uses **LDAPS** (port 636) and requires a valid certificate, which the
system trust store already contains. The controllers give the same answers
except while a change is still replicating.

Anonymous access is read-only: nothing can be changed through this skill.

Which servers exist, the search base and where accounts and groups live (active
users, inactive accounts, administrative accounts, service accounts, the
facility's groups) are site facts: see the "BNL Active Directory" section of
`../_site/nsls2.md`, relative to the skill directory. Groups are found by
`sAMAccountName`, which is the group name.

## The large-group trap

AD returns at most 1500 values of a group's `member` attribute per query. For a
bigger group it returns `member;range=0-1499` instead of `member`, so a naive
count reports 1500, or 0 if the tool only looks for `member:`.

`bnl_ldap.py count` avoids this by searching from the user side
(`memberOf=<group DN>`), which has no such limit. `bnl_ldap.py members` warns
when it receives a truncated page. `bnl_ldap.py user` lists the groups with the
site's name prefixes (see the site file) of an account the same way, with a
filtered group search (`member=<user DN>`), because a user's own `memberOf` can
be range-limited too (`memberOf;range=0-1499`) and would silently hide groups.

Counting from the user side also counts only user accounts. Groups nested inside
the group are reported separately by `count`, and `--nested` counts users
reached through nested groups as well.

## One life number, many accounts

Admin accounts and sponsored service or beamline accounts carry the sponsor's
`employeeID`. `user --id NUMBER` therefore lists every account with that number
and marks the personal one by its OU (the active-users OU in the site file) and
type of person.

## Primary groups

AD does not list a user's primary group (`primaryGroupID`, usually
`Domain Users`, RID 513) in `memberOf` or in the group's `member` attribute, and
recursive `memberOf` searches do not follow it either. `count` and `in-group`
add these members by matching `primaryGroupID` against the group's RID (the last
part of its `objectSid`), including through nested groups. A `primaryGroupID` is
a RID in the user's own domain, so the primary group's SID is built from the
user's `objectSid`; Builtin groups such as `Users` (`S-1-5-32-545`) are never a
primary group but can contain one (`in-group jdoe Users` finds Domain Users
nested inside it). `members` lists the `member` attribute only and says so.
Without this, `count "Domain Users"` would report 0. If the `objectSid` of a
group or user, or a user's `primaryGroupID`, cannot be read (for example because
anonymous access does not return it), `count` and `in-group` stop with an error
instead of reporting a count or "no" that leaves primary-group members out.

## Exact counts and size limits

Every counting query allows up to 100,000 entries, far above the directory size.
If a limit is ever reached, `count` and `dept` print "at least N", warn, and
exit with status 3, so a partial total is never shown as exact. Any other LDAP
error stops the script with a non-zero status rather than printing 0 or "no".

## Inactive accounts

Members in the inactive OU (named in the site file) usually belong to people who
have left. `count` reports them separately so totals are not inflated.

## Changes (people only, Kerberos)

The agent never writes to AD. It prepares an LDIF file and gives the user the
commands; the user runs them with their own Kerberos ticket. Groups that the
site file lists as managed from a repository are changed by pull request there
instead.

```bash
kinit USER@REALM
ldapmodify -H ldaps://DC:636 -Y GSSAPI -O maxssf=0 -f change.ldif
```

`REALM` is the Kerberos realm and `DC` a domain controller; both are in the site
file.

- `-O maxssf=0` is required. Without it GSSAPI adds its own encryption layer on
  top of TLS (`SASL SSF: 256`), AD drops the connection on the first change and
  `ldapmodify` reports `ldap_result: Can't contact LDAP server (-1)`. With it
  the output shows `SASL SSF: 0`; the session is still protected by TLS.
- Never use a simple bind (`-x -D ... -W`) or put a password in a command or
  file.
- Use full DNs. Escape a comma in a name as `\,` (`CN=Smith\, Reid,...`); look
  DNs up first rather than guessing them.
- A modify fails as a whole if any listed value is already there (adding) or is
  missing (removing): check current members first and list only the differences.
- Write the file to a persistent place the user can find (not `/tmp`).

Add members (users or groups) to a group:

```ldif
dn: CN=target-group,OU=GROUPS-OU,DC=example,DC=org
changetype: modify
add: member
member: CN=Smith\, Reid,OU=USERS-OU,DC=example,DC=org
member: CN=other-group,OU=GROUPS-OU,DC=example,DC=org
```

Remove a member: the same with `delete: member`.

Delete a group (cannot be undone unless the AD recycle bin is on): first save a
copy with an anonymous
`ldapsearch ... '(sAMAccountName=NAME)' '*' > backup.ldif`, and check nothing
grants access by the group's SID (file shares, GPOs, vCenter); removing the
group also removes it from every group it was in.

```ldif
dn: CN=old-group,OU=GROUPS-OU,DC=example,DC=org
changetype: delete
```

After the change, check it. `bnl_ldap.py replication NAME` shows on every DC
whether the object exists and when that DC last saw it change; it does not read
the members. `in-group` and `count` read the membership from the first DC that
answers, so they confirm it on that one DC only. Do not report a membership
change as replicated to every DC from these checks (see "Replication"); a
domain controller can lag by a few minutes.

## Replication

A change made on one DC can take a while to appear on the others.
`bnl_ldap.py replication NAME` looks the user or group up on every DC and shows
whether it exists and when each DC last saw it change. If any DC does not
answer, it says so and exits with status 1, so an incomplete check is never
reported as a success.

It checks only that the object exists and when each DC last saw it change, not
group membership. `in-group` and `count` ask the first DC that answers, and
the script has no option to choose a DC. To see whether a user is a direct
member on each DC, run this against each DC from the site file (an entry means
the user is a member on that DC; no output means not, or not yet replicated
there). It does not cover primary-group membership, which `memberOf` does not
show (see above):

```bash
ldapsearch -x -LLL -H ldaps://DC:636 -b BASE \
  '(&(sAMAccountName=USER)(memberOf=GROUP-DN))' dn
```
