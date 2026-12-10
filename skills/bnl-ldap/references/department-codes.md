# BNL department codes

A person's department code is in the department-code attribute named in the site
file (and the same value in `description`). `scripts/bnl_ldap.py` reads the
table below to turn a code into a name, so keep the `| CODE | Organization |`
row format. A code that is not on this public list is looked up in the site's
local codes (`LDAP_LOCAL_DEPT_CODES` in `../_site/nsls2.env`) and labelled
"(local)"; if it is in neither it is reported as "not on the BNL list".

## Official codes

Source: <https://www.bnl.gov/bnlweb/admin/deptcodes.php>, fetched 2026-10-17.
The list changes; re-check the page if a name looks wrong.

| Code | Organization |
| --- | --- |
| AD | Accelerator Division |
| AE | Department of Energy |
| AF | Accelerator Facilities Division |
| AO | Information Technology Division |
| BB | Business Operations Office |
| BI | Biology Division |
| BU | Budget Office |
| CC | Computational Science |
| CD | Campus Development Office |
| CF | Scientific Computing and Data Facilities |
| CI | Counterintelligence |
| CO | Chemistry Division |
| DB | Fundamental Interactions and Particles Directorate |
| DC | Energy and Photon Sciences Directorate |
| DF | Facilities and Operations Directorate |
| DH | Environment, Safety and Health Directorate |
| DI | Business Services Directorate |
| DO | Director's Office |
| DS | Computing & Data Sciences Directorate |
| DT | Innovation, Science, and Security Directorate |
| EC | Electron-Ion Collider Project |
| EE | Environment and Energy Division |
| EM | Emergency Services |
| ES | Environmental Protection Division |
| EU | Energy & Utilities Division |
| FI | Field Intelligence Element |
| FM | Integrated Facility Management |
| FO | Fiscal Services Division |
| HP | Safety & Health Services Division |
| IA | Internal Audit Office |
| IM | Site Planning & Infrastructure Management |
| IO | Instrumentation Division |
| IP | Isotope Research & Production Division |
| LG | Legal Office |
| LP | Laboratory Protection Division |
| MP | Modernization Project Office |
| NA | National Security Program Office |
| NC | Center for Functional Nanomaterials |
| NS | Nuclear Safety Program Division |
| NX | Nuclear Science & Security Division |
| OE | Workforce Development & Science Education |
| PA | Stakeholders Relations Office |
| PE | Human Resources Directorate |
| PL | Operations Support and Planning Division |
| PM | Condensed Matter Physics and Materials Science Department |
| PO | Physics Division |
| PQ | Planning, Performance & Quality Management Office |
| PR | Procurement & Property Management Division |
| PS | National Synchrotron Light Source II |
| RP | Radiological Control Division |
| RS | Research Security Program Office |
| SI | Production Division |
| SP | Office of Research Partnerships and Technology Transfer |
| SS | Guest Services Division |
| TD | Technical Division |
| WM | Waste Management and Work Control Division |

## Local codes and users versus staff

Codes that are not on the list above, and which codes mean facility users or
staff at this site, are directory observations and are not kept in this skill.
They are in the "BNL Active Directory" section of `../_site/nsls2.md`, relative
to the skill directory.

A department code alone does not say whether someone is staff or a visiting
user. Combine it with the type of person (the attribute is named in the site
file): `Employee`, `Other Guest`, `Licensed Guest`, `Student`, ...
`bnl_ldap.py dept CODE` prints the breakdown by type of person.
