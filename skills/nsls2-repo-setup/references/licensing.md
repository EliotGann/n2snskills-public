# LICENSE

Template: `assets/LICENSE.bsd-3-clause`, saved as `LICENSE` at the repository
root. Fill `__YEAR__` and `__COPYRIGHT_HOLDER__` with `scripts/fill.py`
(`YEAR=<current year>`, `COPYRIGHT_HOLDER=Brookhaven Science Associates, LLC`
unless the user says otherwise).

## Rule

BNL uses the **BSD 3-Clause** licence unless the code is **derived from work
under another licence**. Then the upstream licence and its notices are kept.

| Situation | Action |
| --- | --- |
| New repository, no upstream code | Add `LICENSE` from the template |
| Repository already has a `LICENSE` | Keep it; do not replace or relicense it. Report it if it is not BSD-3-Clause |
| Derived from, forked from or copying code under another licence | Keep that licence and its copyright notices; add attribution to the source. Ask the user how the combined work is licensed |
| Code or text copied from a source with **no** licence | Do not copy it. Rewrite it and credit the source |
| Existing repository with no `LICENSE` | Ask whether it is derived from other work; if not, add the template |

Never invent the copyright holder or year, never relicense existing code
without asking, and never strip upstream notices.

## SPDX headers

Only add `SPDX-License-Identifier: BSD-3-Clause` headers if the repository
already uses them (or the user asks). Check the existing headers before adding
code: a file that carries another identifier keeps it.

## Mention it

State the licence in the README (a short "Licence" section linking `LICENSE`)
and, if the repository has one, in `AGENTS.md`.
