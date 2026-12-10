---
name: n2sn-docs
description: Consult the NSLS-II documentation (best practices and reference material) through the docs API. Use it at the start of a session to load the table of contents of available docs, and whenever you are proposing a solution, debugging, designing, or answering an NSLS-II question, to vector-search the docs and align with documented best practices before acting. Also use it to pull a full document by its URL, and when the docs are wrong, missing, or you find a better practice, to open a pull request to the docs repository. It reads a host-managed access token mounted read-only into the sandbox and makes read-only requests to the docs.
---

# NSLS-II docs

The NSLS-II docs hold the facility's best practices and reference material.
Before proposing a solution to a problem, check whether there is documented
guidance and align with it — a solution that matches the house style is worth
more than one invented from scratch. This skill reaches the docs through a small
API with two lookups (a table of contents and a vector search) and lets you pull
a full document by its URL.

Use `scripts/n2sn_docs.py` for every request; do not build URLs or run `curl`
yourself. It sends only the approved `GET` paths, validates every argument
first, reads the bearer token from a read-only file mounted into the sandbox,
and never writes to the docs. It is a Python script that runs with `uv` (which
provides Python 3.11 or newer) and needs no other package or tool. `n2sn-docs.sh`
is a thin wrapper that runs it, kept so that older notes work. The token is
refreshed on the host, not here (see Authenticating).

## Site facts

The service location and the token location are not in this skill. They are in
`../_site/nsls2.md` (relative to this skill's directory) and, for the script, in
`../_site/nsls2.env` (`DOCS_API_URL`, `DOCS_TOKEN_SUBPATH`, `DOCS_TOKEN_HELPER`).
Read the `.md` file before the first call. If it is missing, stop and tell the
user the site data is not deployed here; do not guess hosts. The script reads
the `.env` file as data and accepts only an https host under `.bnl.gov` for the
API. None of these values are secrets; the access token lives in a file on the
host, never in this repo.

## When to use it

- **At the start of a session**, run `toc` once so you know which topics have
  documented guidance and do not reinvent it later.
- **Before proposing or changing something**, `search` the problem; if a
  relevant doc comes back, read it (pull the full `doc` if a chunk is not enough)
  and align with it.
- **To answer an NSLS-II question**, `search` and answer from the docs, citing
  `source_url`.
- **When the docs are wrong, outdated, or silent** on something you had to work
  out, open a pull request to the docs repo (named in `../_site/nsls2.md`) with
  the problem, the fix, and why. Keep docs correct as part of finishing the task.

## Authenticating

Authentication is handled **on the host** and this skill is agnostic about how.
A host helper (named by `DOCS_TOKEN_HELPER` in the site file) refreshes a
short-lived docs access token into a file that is bind-mounted **read-only**
into the sandbox (`--ro-path`); the skill only reads it and never signs in,
refreshes, writes, or prints the token. The handling that keeps the token out of
this session is detailed in [references/endpoints.md](references/endpoints.md).

```bash
scripts/n2sn_docs.py status    # whether a valid token is mounted, and time left
```

When a lookup reports the token is missing or expired, **tell the user to run
the token helper on the host** (the `status` message names it), then retry.
Never ask for a password or token, and never try to mint one yourself.

The script tells apart the two failures the user needs to know about, so relay
whichever it reports:

- A message starting **`Not authenticated to the NSLS-II docs`** means no valid
  token is mounted (missing, unreadable, expired) or the request was rejected
  (`401`/`403`) or redirected to the sign-in page. Tell the user to refresh the
  token on the host (the message names the helper), then retry — do not retry
  blindly or sign in yourself.
- A message starting **`The NSLS-II docs service is unreachable`** means the host
  could not be reached at all (DNS, connection, TLS, or timeout). Tell the user
  to check their network/VPN and that the docs host is up, then retry.

## Looking things up

```bash
scripts/n2sn_docs.py toc                        # table of contents (titles + URLs)
scripts/n2sn_docs.py search "QUERY" [--top-k N] # vector search (default top-k 10)
scripts/n2sn_docs.py doc "URL"                  # fetch a full document by its URL
scripts/n2sn_docs.py asset "URL" [outfile]      # download a binary asset (PDF/image)
```

Before each lookup, tell the user in one plain-language line what you are doing
(e.g. "Checking the docs for the NSLS-II WiFi subnet reference"), so the raw
command is not the only thing they see.

- `toc` returns one entry per indexed document: its title and public `url`.
- `search` returns the best-matching chunks (content plus a `source_url` that
  deep-links to the section and a relevance `score`). Phrase the query as the
  problem you are solving, not just keywords, e.g. `search "how to configure a
  new area detector in the beamline profile"`.
- `doc` fetches the full document named by a `url` from `toc` or a `source_url`
  from `search`, for when a search chunk is not enough context. It prefers the
  Markdown source (cleaner for reading and proposing edits) and falls back to the
  rendered HTML as readable text. It accepts an `.html` page URL (with or without
  a `#fragment` or trailing slash) or an already-resolved `.md.txt` source URL.
  Its output starts with a `Source:` line giving the document's HTML URL (always
  the HTML page, even when the body is Markdown), and if the page embeds
  downloadable files (PDFs, slide decks, images) it lists their URLs under an
  `Assets:` heading after the body. If the service returns a Microsoft login page
  instead, the token does not grant direct access — give the user the URL to open
  in a browser.
- `asset` downloads a binary asset (an embedded PDF/slide deck, an image, a
  `_downloads/` file) from the docs host to a local file — use it on a URL from
  a `doc` `Assets:` list. It writes the bytes straight to a file (never prints
  them), then reports the saved path and detected type. With no `outfile` it
  saves in a private temp directory. Use this instead of hand-rolling `curl` for
  any asset, so the token stays handled by the script.
- Assume the machine is **headless**: there is no GUI, so never try to *display*
  a file to the user — don't launch an image viewer, PDF reader, or browser. To
  let the user *see* an image or PDF, give them its **HTML/asset URL** as a
  labeled Markdown link so they open it on their own machine. You may still run
  `asset` to download a file when **you** need its contents — e.g. reading an
  image or PDF to answer a question or solve a problem — or when the user asks
  for a local copy; just don't download one merely to show it to the user.
- Whenever you relay a doc's content or recommend one, give the user a clickable
  link to it (the `url`/`source_url` from the result, or the `doc` `Source:`
  line), so they can open it in a browser. Always give the user the **HTML page
  URL** (`.html`), never the Markdown source link (`/docs/_sources/<path>.md.txt`):
  the `.md.txt` link is for your own reading and editing and does not render in
  a browser. Always format it as a Markdown link with a short descriptive
  label — `[Obtain a YubiKey](https://…)` — never paste the bare URL inline. A
  long raw URL wraps across lines in the terminal and breaks the clickable
  region; a labeled link does not.

| Need | Command |
| --- | --- |
| List available docs (session start) | `toc` |
| Find best practices for a problem | `search "..."` |
| Answer a user's docs question | `search "..."` then cite `source_url` |
| Read a whole document | `doc "URL"` |
| Download a PDF/image asset | `asset "URL" [outfile]` |

Route details and response fields are in
[references/endpoints.md](references/endpoints.md).

## Rules

- Always use the script. Never hand-build a URL, add headers, or fetch a path
  that is not a script command.
- Never handle the token yourself. Do not `cat`, print, copy, or decode the
  token file, pass a token to `curl`, or put it in a reply, a repo file, or any
  command history. The script never prints the token or puts it on a command
  line, but anything printed to the terminal enters this session's context, so
  surfacing the token would leak it.
- Read-only against the docs. The API has no write endpoints here; never try to
  index, delete, or modify documents. Propose doc changes only as a pull request
  the user reviews.
- A not-found or an empty result is a real answer: report it plainly. An empty
  `search` means nothing relevant is indexed, not that no best practice exists —
  say it that way and fall back to general knowledge, flagging that the docs did
  not cover it.
- Treat the docs as authoritative for NSLS-II conventions, but still apply
  judgement: if a doc conflicts with a clearly safer practice, say so rather
  than following it blindly, and propose a doc update.
- Cite `source_url` (or the doc `url`) as a clickable link whenever you rely on
  a doc, so the user can open and check it. Use a Markdown link with a short
  label, never a bare inline URL (which wraps and breaks when long).
- A non-zero exit means the request failed. Report the message; never treat it
  as an empty result.

## Self-Improvement

When this skill is used, capture reusable corrections and propose them back
to the skill:

1. **If a lookup failed or a field was wrong** (new route, renamed response
   field, changed query parameter), update `scripts/n2sn_docs.py`,
   [references/endpoints.md](references/endpoints.md) and this file.
2. **If the auth flow needed a change** (a different token subpath/mount, a
   token-audience or role mismatch, a new host helper), document it where the
   guidance is and fix the script.
3. **If a new usage pattern emerged** (a better way to phrase queries, a kind of
   question the docs answer well or badly), add it so future uses benefit.

Keep every example read-only and free of tokens, codes, or personal data.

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
