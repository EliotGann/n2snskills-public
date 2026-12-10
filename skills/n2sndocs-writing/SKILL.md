---
name: n2sndocs-writing
description: Write, update and maintain pages of the NSLS-II documentation site (the n2sndocs repository, a Sphinx and MyST project). Use whenever the user wants to document something for NSLS-II staff, add or edit a how-to, debugging guide, explanation, reference or getting-started page, fix or refresh an existing docs page, add an acronym to the glossary, add a diagram or screenshot, move or rename a page, or prepare a docs pull request, even from another repository and even if they only say "put this in the docs". Covers choosing the page type, writing to the site's conventions, the fast build and lint checks, and the hand-off. Does not cover deleting pages, site configuration or build internals.
---

# Writing NSLS-II docs (n2sndocs)

`NSLS2/n2sndocs` is the source of the NSLS-II documentation site. Everyone on
staff is encouraged to improve it. The site is built with Sphinx and MyST
Markdown, and the build treats every warning as an error, so most conventions
below exist to keep that build green. This skill gets a contributor from
"I know how this works" to a reviewable pull request.

## The repository's own rules win

The checkout carries its own `AGENTS.md` (conventions for agents) and
`CONTRIBUTING.md` (conventions for people). Read the sections that match the
task before writing. This skill is a map: when it disagrees with those files,
or with a newer copy of them, follow the repository and say so to the user.
Section names below point at where each rule lives.

Commit with the `nsls2-commit` skill: the agent commits unsigned on a feature
branch or worktree, and a person reviews the change, signs the commits and
pushes. The agent never signs or pushes. If the checkout's `AGENTS.md` still
forbids agent commits (an older checkout), follow it: stage only and give the
user the signed commit command that `nsls2-commit` describes under "Staging
only".

## Out of scope

Deleting pages, `conf.py`, `_ext/`, `_templates/`, build and CI changes, and
access-control design. If the task needs one of these, stop and tell the user
it needs a maintainer or a separate change. Adding a page to its section's
index, and moving or renaming a page (below), are normal authoring and are in
scope.

## Workflow

1. **Get a clone and a branch.** Use an existing clone if the user has one;
   otherwise they fork `NSLS2/n2sndocs` (CONTRIBUTING §3) and clone the fork
   with `upstream` pointing at `NSLS2/n2sndocs`. Work on a feature branch or
   worktree made from `upstream/main`, never on `main`. If you cannot reach a
   clone, produce the Markdown and tell the user where it belongs.
2. **Gather the facts.** Pages are only useful if correct. Take commands,
   hostnames, paths, versions and behaviour from the user, the code, or the
   system itself; never invent them. Where something is unknown, ask or leave
   a clearly marked gap for the user, not a plausible guess.
3. **Pick the page type and place** (next section).
4. **Read the neighbours.** Open the section's `index.md` and one or two
   sibling pages and match their structure, heading depth and tone.
5. **Write or edit** following the conventions below.
6. **Check** with the fast build and the linters (see Checks). Fix what they
   report.
7. **Hand off** (see Hand-off).

## Page type and location

Choose the section by what the reader needs (CONTRIBUTING §1):

| Section | Directory | Use for |
| --- | --- | --- |
| Getting Started | `getting-started/` | Orientation every newcomer needs before their first day |
| How-to Guides | `how-to/<topic>/` | Task recipes. Most contributions go here |
| Debugging | `debugging/` | Diagnosing a known failure mode |
| Reference | `reference/` | Neutral facts, inventories, lookup tables |
| Explanations | `explanations/<topic>/` | Background and the reasons behind a design |

If two fit, pick the one matching the reader's goal (do something, fix
something, look something up, understand something). If still unsure, say so
in the PR description; reviewers can re-classify. Archive is rarely right.
`tutorials/` is an empty placeholder: do not add pages there.

Prefer an existing topic directory over a new one. Page skeletons for each
type are in [references/page-skeletons.md](references/page-skeletons.md).

### New page checklist

- Filename: lowercase words joined by hyphens (`outbound-nat.md`). No
  underscores; they are reserved for generated role pages.
- Start with a single `#` title, then a short paragraph saying what the page
  covers and who it is for. Pages normally have no front matter.
- Add the page to the `toctree` in its section's `index.md`. A page that is
  in no toctree is a build warning, and so a failure.
- Wrap prose at 80 columns (markdownlint MD013). Tables and code blocks are
  exempt.
- Prefer MyST Markdown. Inline HTML is rejected by the linter (MD033); use the
  role or directive equivalent.

## Writing conventions

- **Voice.** Neutral and practical. The Hitchhiker's Guide pastiche is
  reserved for a few front-matter pages named in `AGENTS.md`
  ("Adams pastiche"); do not add jokes or callbacks anywhere else.
- **Plain prose.** Open a page with how the thing works, not a list of its
  benefits. No em-dashes, no filler ("Basically", "It is important to").
  When you edit a page, fix these in the paragraphs you touch; do not reword
  the rest of the page.
- **Lists.** Start every item with a capital letter. Items that are fragments
  take no full stop; items that are sentences all take one. Do not mix the two
  in one list.
- **Tables** are for values to compare. When the cells would be sentences,
  write short paragraphs that start with a bold label (**Size:**, **Load:**).
- **Long examples.** Keep the explanation sections short and put full
  configurations in their own section at the end of the page, linked with a
  `{ref}` target.
- **Example names.** Use the same hostnames, addresses and values all through
  a page. Where a page needs invented ones (a pattern for other sites, not an
  NSLS-II system), use `example.org`, `192.0.2.0/24` and `2001:db8::/32`,
  never `mysite.org`, `192.168.x.x` or a real host.
- **Dated figures.** Say once when figures were taken ("as of November
  2026") and round them. Leave out plans and status that go stale within
  months.
- **Code fences** always carry a valid Pygments tag, or the build fails:
  `bash` (commands only), `console` (prompt plus output), `text` (output,
  trees, fingerprints), `ini`, `powershell`, `python`, `yaml`, `json`,
  `toml`. Never `shell`, `sh` or a bare fence. A table is in `AGENTS.md`
  ("Code block language tags").
- **Inline roles** instead of ad-hoc backticks where the meaning fits:
  `` {kbd}`Ctrl` ``, `` {guilabel}`OK` ``, `` {menuselection}`File --> Save` ``,
  `` {file}`/etc/hosts` ``, `` {command}`ls` ``. Not inside headings or code
  fences. See `AGENTS.md` ("MyST roles for inline semantics").
- **Acronyms.** Tag the first prose occurrence on each page with
  `` {term}`EPICS` ``, not in headings, code, link text or paths. The term
  must exist in the `{glossary}` in `reference/acronyms.md`; add it there
  first if missing (format in `AGENTS.md`, "Acronyms and glossary"), because a
  `:term:` with no entry fails the build. Mark an expansion you are unsure of
  as the file describes rather than guessing.
- **Diagrams** use a bare `mermaid` fence (not `` ```{mermaid} ``), quoted
  node labels, and no caption or theme directives (`AGENTS.md`, "Mermaid
  diagrams").
- **Images** go in `images-<page-stem>/` beside the page, referenced with a
  relative path; create the directory only when the first image is added. New
  files over 500 KB fail the large-file hook: quantise screenshots as
  described in `AGENTS.md` ("Large image assets"). Slide decks and other large
  binaries live in the separate `n2sndocs-assets` repository, not here
  (`AGENTS.md`, "Embedding presentations").
- **Brand.** Figures and diagrams use the BNL palette; do not alter the logo
  (`AGENTS.md`, "BNL brand"). The `bnl-branding` skill has the tokens.
- **No secrets.** The site is published. Never put credentials, tokens,
  private keys or personal data in a page; use a placeholder and name where
  the real value is kept. The `code-safety` skill has the rules.
- **Restricted pages.** Some content needs an OIDC claim (`required_claim`
  front matter). Do not invent claims or decide access yourself: ask the user
  which claim applies. Every page in one directory must share the same claim,
  so a restricted page goes in its own subdirectory (conventionally
  `internal/`). See CONTRIBUTING §10.

## Updating an existing page

- Read the whole page and its section index first.
- Make the smallest edit that makes the page correct. Do not reflow or
  restyle untouched text; it hides the real change from the reviewer.
- Replace stale statements instead of appending a contradicting one. Check
  commands, paths, versions and names against the source of truth.
- Keep the existing structure and headings unless the task is to change them.
  Renaming a heading changes its anchor, so search for links to the old one
  (`git grep -n '#old-anchor'`) and update them.
- Do not hand-edit generated content: `roles/`, the generated tables in
  `reference/network/`, and anything under `_build/` (`AGENTS.md`,
  "Generated directories"). Fix the source named there, usually in another
  repository, and tell the user.

## Moving or renaming a page

The build catches a stale toctree entry or a broken link, so a move is safe if
you update every reference and then build.

1. Use `git mv` so the file keeps its history. Keep the hyphenated filename
   rule for the new name.
2. If the page has an `images-<old-stem>/` directory, `git mv` it to
   `images-<new-stem>/` and fix the image paths. A move to a different depth
   changes every relative path in the page.
3. Take the page out of the old section's `index.md` toctree and add it to the
   new one.
4. Find every reference to the old path across the repository, for example
   `git grep -n 'old-stem'`: relative links, `{doc}` references and absolute
   `/section/...` links, in pages and in index files. Update them all.
5. Check access claims. The page must match the claim of the directory it
   lands in (CONTRIBUTING §10); if they differ, ask the user.
6. Run the Checks below. The fast build must pass with no broken references.
7. In the PR description list each old URL and its new URL (source
   `foo/bar.md` is served as `/docs/foo/bar.html`), so reviewers can see
   which addresses changed.

Deleting a page is different: it can leave readers with a dead address and
lose content, so ask the user first and say what links to it.

## Checks

Run these before handing off. Both are slow on first use, so run each once,
on the final content.

1. **Build.** From the repo root, the fast warnings-as-errors build:

   ```bash
   pixi run -e local build-local-fast
   ```

   If `pixi` is not on the path, look in `../_site/nsls2.md` (relative to this
   skill's directory) for where it is installed; if it is not listed there,
   ask the user. The build can run for minutes with no output; that is
   normal, not a hang. A failure prints only "N warnings". To see them,
   build once with the sphinx command and `-w <logfile>` shown in
   `AGENTS.md` ("Warnings are errors"), then read the log. Do not rebuild in
   a loop to find warnings.
2. **Lint** only the changed files:

   ```bash
   pixi install -e dev
   pixi run -e dev lint-files -- path/to/page.md path/to/index.md
   ```

   Hooks such as markdownlint `--fix` edit files and then report failure.
   Accept the fixes, run the same hooks again, and tell the user which files
   changed. Never skip a hook (`SKIP=...`, `--no-verify`). If a hook cannot
   run, report it and stop.

Then read the rendered page, or the Markdown, as the reader would: do the
steps work in order, and is anything assumed that the page never says?

## Hand-off

1. Before committing, check the repository's `AI_DISCLOSURE.md`. If a model
   the commit will name is not in `models-used`, update that file as
   `nsls2-commit` describes, and lint it with the other changed files, so it
   goes into the same commit.
2. Commit only the files the task changed (including `AI_DISCLOSURE.md` when
   it was updated), after the Checks above pass, with a Conventional Commits
   subject such as `docs(how-to): add ...` and the `Assisted-by` trailer in
   the format and with the agent and model names that `nsls2-commit`
   specifies.
3. Give the user the review, sign and push steps from `nsls2-commit`
   ("After committing"). Do not sign or push.
4. Give a PR description and walk through the PR checklist in CONTRIBUTING §8
   (right section, build and lint clean, page reachable from its index, clear
   description). Tick `AGENTS.md` only if the change touched build, lint,
   generated files or conventions, which ordinary pages do not.
5. Remind the user that they own the content: they must read and verify
   every line before submitting, as the NSLS-II AI policy requires. The CI
   build and the **Lint Documentation** workflow must pass before a reviewer
   looks at it.

## Self-Improvement

After using this skill:

1. If a repository rule changed or a pointer above no longer matches
   `AGENTS.md` or `CONTRIBUTING.md`, fix the pointer here; do not copy the
   rule text in.
2. If a build or lint failure surprised you, add the cause and fix to the
   relevant section.
3. If a task fell outside the scope above and keeps coming up, say so in the
   PR so the scope can be revisited.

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
