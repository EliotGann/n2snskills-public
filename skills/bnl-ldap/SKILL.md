---
name: bnl-ldap
description: Read-only lookups in BNL Active Directory (anonymous LDAPS to the domain controllers named in the site file). Use to find a person by username or life/guest number (employeeID) and see their name, e-mail, department code and name, building, type of person (employee or guest), manager, account status (enabled, locked out, password age), unix attributes and the site groups it is in; to list the people who report to a manager (direct reports with their e-mail addresses); to check group membership or get an exact group member count; to see who has a department code (for example NSLS-II users); to turn a department code into a name; or to check that a new user or group has replicated to all domain controllers.
---

# BNL LDAP

Use `scripts/bnl_ldap.py` for every lookup; do not run `ldapsearch` yourself. It
binds anonymously, uses **LDAPS only** (port 636 on the domain controllers named
in the site file, certificate verified, never plain LDAP or StartTLS), tries
each domain controller in turn, escapes all input and limits every query.
It is a Python script that [uv](https://docs.astral.sh/uv/) runs with no
packages to install (the shebang is `uv run --script`). The only other
prerequisite is `ldapsearch` (openldap-clients), which the script starts for
each query from a cleared environment so no `ldaprc` or `LDAPTLS_*` setting can
weaken the TLS checks.

Run the commands **from this skill's directory** (the directory containing this
`SKILL.md`), wherever the skill is installed, or call the script by its full
path:

```bash
cd <this skill's directory>
scripts/bnl_ldap.py user jdoe                 # includes the person's manager
scripts/bnl_ldap.py user --id 123456          # life number or guest number
scripts/bnl_ldap.py reports jdoe              # the people whose manager is jdoe
scripts/bnl_ldap.py count GROUP               # exact, works above 1500 members
scripts/bnl_ldap.py in-group jdoe GROUP
scripts/bnl_ldap.py dept CODE                 # who has a department code, by type of person
scripts/bnl_ldap.py code PS
scripts/bnl_ldap.py replication NAME
```

Run `bnl_ldap.py --help` for all commands: `user`, `reports`, `group`,
`members`, `count`, `in-group`, `replication`, `dept`, `code`. The exit status
is 0 for success, 1 when a query or the site data failed, 2 for bad usage and 3
when a size limit was hit and the numbers are lower bounds.

## Site facts

The domain controllers, search base, OU and group names, which extension
attribute holds what, the local department codes and which codes mean facility
users or staff are not in this skill. They are in `../_site/nsls2.md` (the
"BNL Active Directory" section), relative to this skill's directory, and for the
script in `../_site/nsls2.env`. Read the `.md` file before the first lookup. If
it is missing, stop and tell the user the site data is not deployed here; do not
guess servers or attributes. The script reads the `.env` file as data, accepts
only domain controllers under `.bnl.gov` and refuses to run if the file is
missing or malformed.

Facts that come from public sources, such as the public BNL department-code list
in [references/department-codes.md](references/department-codes.md), stay in the
skill.

## What the attributes mean

- "Life number", "guest number" and "employee ID" are the same field
  (`employeeID`). One number can belong to several accounts: the person's own,
  an `-Admin` account and service or beamline accounts they sponsor. `user --id`
  lists them all.
- Department codes on the public BNL list (for example `PS` = NSLS-II staff,
  `NC` = CFN) are in
  [references/department-codes.md](references/department-codes.md). Local codes
  that are not on that list, such as the one for NSLS-II users, and which codes
  mean facility users or staff, are in `../_site/nsls2.md`. The script prints
  the name next to each code, labels a local code "(local)" and reports any
  other as not on the BNL list.
- To tell visiting users from staff, combine the code with the type of person
  (`Employee`, `Other Guest`, `Licensed Guest`, `Student`): see "Facility users
  vs staff" in the department-codes reference. `dept CODE` prints that
  breakdown.
- **Manager and direct reports.** `manager` is the account the directory records
  as this person's manager; `user` prints it as `manager: Name (username)`, or
  `(none recorded)`. `reports USERNAME` is the other direction: the people whose
  `manager` is that account, **direct reports only** (one level, never the whole
  tree), with username, name, e-mail, type of person and OU, one per tab-separated
  line, and a count with how many are in the inactive OU. It is the reporting
  line **as the directory holds it**, which can lag a reorganisation, so say
  that, and when the answer matters (an announcement, an approval) tell the user
  to check it in Outlook (the contact card's Reports tab) or the lab phonebook.
  An empty list means the directory records nobody, not that the person has no
  team. Do not use reporting lines to rank, evaluate or profile people; give
  the list the user asked for and nothing inferred from it.
- Building, guest e-mail, account office notes and the other fields: the
  attribute table in the site file and
  [references/attributes.md](references/attributes.md). SSH public keys are only
  shown with `user NAME --ssh-key`.
- **Locked or not.** `user NAME` prints `account locked:` and the values from
  every domain controller. `account disabled` is a different thing (the account
  was switched off). A lockout is automatic after too many failed logins and
  ends by itself after the domain's lockout time, but AD keeps `lockoutTime` and
  `badPwdCount` until the next successful login, so an old lockout can still be
  listed. `yes` and `no` come from the directory's own computed lockout state
  (`msDS-User-Account-Control-Computed`), which already applies the domain
  policy or any fine-grained password policy on the account; the lockout time
  and the domain policy are shown for context. A lockout time with no computed
  state is `unknown`, because the account's own policy cannot be read.
  Report the answer as the script gives it. If it says `unknown` or
  `incomplete` (exit status 1: a domain controller did not answer, returned no
  usable lockout data, or the state could not be worked out), say so; never turn
  that into "not locked".
- **Unix attributes.** `uidNumber`, `gidNumber`, `unixHomeDirectory` and
  `loginShell` are printed as `unix ...` lines; `unix attributes: none set`
  means none were returned. A person's own account normally has them and an
  admin (`[Admin]`) account may not.
- `password set` and `account expires` come from `pwdLastSet` and
  `accountExpires`.

## Safe use

- Read-only. Nothing can be created, changed or deleted through anonymous LDAP.
- **The agent never changes the directory.** It never runs `ldapmodify`,
  `ldapadd`, `ldapdelete`, `ldappasswd` or any authenticated bind, even if it is
  given credentials. Changes are made by **people**, signed in with their own
  **Kerberos** identity:
  - If the site file says the group is managed from a repository, the change is
    a pull request there; the sync tool applies it (a manual change to a managed
    group is undone at the next sync).
  - Otherwise give the user an LDIF file and the commands to run themselves:
    `kinit`, then `ldapmodify -H ldaps://DC:636 -Y GSSAPI -O maxssf=0 -f FILE`
    (a domain controller from the site file). Never offer a simple bind
    (`-x -D ... -W`) or ask for a password. Templates and pitfalls:
    [references/directory.md](references/directory.md#changes-people-only-kerberos).
  - Afterwards run `replication`: it looks the user or group up on **every**
    DC and shows whether the object exists there and when that DC last saw it
    change; it does not read the members. `in-group` and `count` read the
    membership from the **first DC that answers**, so a match there confirms
    the change on that one DC only. Do not report a membership change as
    replicated to every DC; say which check you ran. To check the members on
    each DC, give the user the per-DC `ldapsearch` in
    [references/directory.md](references/directory.md#replication).
  - Account changes (passwords, new accounts, attributes) go to the account
    office or the AD administrators.
- One person, group or department per request. Do not loop over the script to
  dump the directory, and keep `members --limit`, `dept --list` and `reports
  --limit` small unless the user asks for more. `reports` goes down one level
  only: do not call it again for each report to rebuild an organisation chart
  without the user asking for exactly that. Counts (`count`, `dept`) answer
  most "how many" questions without listing names.
- Never switch to `ldap://`, StartTLS or `LDAPTLS_REQCERT=never`, even if LDAPS
  fails; report the failure instead.
- Large groups: AD returns at most 1500 `member` values per query. Use `count`,
  which counts from the user side, for exact numbers. `members` warns when its
  list is partial. Details: [references/directory.md](references/directory.md).
- Members in the inactive OU (named in the site file) are usually people who
  have left; `count` and `dept` report them separately.
- `count` and `in-group` include primary-group membership (for example
  `Domain Users`), which AD leaves out of `memberOf`. If a count or a
  `user --id` list says "at least N" (exit status 3), a size limit was hit and
  the result is a lower bound or an incomplete list; say so. `user` does the
  same for its `groups:` line (`(incomplete: size limit reached)`, exit 3). Any
  other non-zero exit means the query failed: report the error, never treat it
  as 0 or "not a member".

## Self-Improvement

When this skill is used, capture reusable corrections (new department codes,
confirmed attribute meanings, directory layout changes) and propose an update to
the references so future uses benefit. Keep examples free of other people's
personal data.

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
