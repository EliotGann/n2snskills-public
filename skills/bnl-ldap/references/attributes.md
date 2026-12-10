# BNL Active Directory attributes

Which `extensionAttributeN` holds the department code, building, type of person,
guest e-mail, account office notes and SSH key is a site fact: see the attribute
table in the "BNL Active Directory" section of `../_site/nsls2.md`, relative to
the skill directory. `bnl_ldap.py` reads the attribute names from
`../_site/nsls2.env`.

Standard Active Directory attributes:

| Attribute | Meaning | Shown by `user` |
| --- | --- | --- |
| `sAMAccountName` | Account or group name | yes |
| `displayName` | Full name ("Last, First") | yes |
| `employeeID` | The **life number** for staff or **guest number** for guests (the same field; both names are used) | yes |
| `mail` | E-mail address | yes |
| `description` | Free text; for accounts it repeats the department code, so it is used as a fallback | used as a fallback |
| `department` | Department name as a string | yes |
| `userAccountControl` | Account flags; bit `2` set means the account is disabled | yes, as "disabled: yes/no", or "unknown" if not returned |
| `pwdLastSet` | When the password was last changed (`0`: must change at next login) | yes, as "password set" |
| `accountExpires` | When the account expires (`0` or the largest 64-bit number: never) | yes |
| `lockoutTime` | When the account was locked out, or `0`. Replicated between domain controllers. Not cleared when the lockout ends; AD resets it at the next successful login | yes, per controller; shown as context for "account locked" |
| `badPwdCount`, `badPasswordTime` | Failed-login count and the time of the last failure. **Kept by each domain controller separately** (not replicated) | yes, per controller |
| `lockoutThreshold`, `lockoutDuration`, `lockOutObservationWindow` | Domain default lockout policy, on the domain root object: failed logins that lock, how long a lockout lasts and how long failures are counted. Durations are negative counts of 100 ns; the smallest 64-bit number or `0` means an administrator must unlock | yes, as "domain policy" |
| `uidNumber`, `gidNumber`, `unixHomeDirectory`, `loginShell` | Unix account attributes | yes, as "unix" lines |
| `msDS-User-Account-Control-Computed` | Computed account flags. Bit 16 (`UF_LOCKOUT`) is set while the account is locked out, with the domain policy or any fine-grained password policy for the account already applied. Readable anonymously (checked 2026-11-03) | yes, decides "account locked" |
| `manager`, `directReports` | `manager` is the DN of the account's manager; `directReports` is its back-link on the manager's own account (not used by this skill). `manager` was readable by an anonymous bind on 2026-11-12. The directory records the reporting line as people maintain it, so it can lag a reorganisation | `user` shows `manager` as "Name (username)"; `reports` lists the accounts whose `manager` is a given person, one level only |
| `memberOf` | Groups the account is directly in; AD range-limits it above 1500 values (`memberOf;range=0-1499`) | no; `user` lists the site's groups with a `member=<user DN>` group search instead |

## Terms

- "Life number", "guest number" and "employee ID" all mean `employeeID`. Look
  someone up by it with `bnl_ldap.py user --id NUMBER`.
- AD times (`pwdLastSet`, `lockoutTime`, ...) count 100 ns steps since
  1601-01-01 UTC. All of these attributes were readable by an anonymous bind on
  2026-11-03.
- "Users" at NSLS-II and CFN are visiting researchers, not staff; see "Facility
  users vs staff" in [department-codes.md](department-codes.md).
