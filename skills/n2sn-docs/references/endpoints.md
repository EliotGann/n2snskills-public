# n2sn-docs endpoints and auth

Route details for `scripts/n2sn_docs.py`. The service host and the token
location are site facts in `../_site/nsls2.md` / `../_site/nsls2.env`, not here.

## Lookups

All lookups are `GET` and require a valid bearer token (see Authentication).

### `toc` — table of contents

- `GET /chat/api/v1/search/toc`
- Response: `{ "count": N, "entries": [ { "title", "url" } ] }`.
- One entry per indexed, processed document. `title` falls back to the filename
  when a document has no title; `url` is the public docs URL.
- Use at the start of a session to see which topics have documented guidance.

### `search` — vector search

- `GET /chat/api/v1/search/?query=QUERY&top_k=N`
- `query` is required (non-empty); `top_k` defaults to 10 and must be 1..50.
- Response: `{ "query": "...", "count": N, "results": [ {
  "content", "title", "section_title", "section_path", "source",
  "source_url", "score" }, ... ] }`
- `source_url` deep-links to the matched section. `score` is the relevance
  score. Phrase `query` as the problem being solved, not bare keywords.

### `doc` — full document

- There is no API endpoint that returns a document's full body. `doc` fetches
  the document directly from a `url` (`toc`) or `source_url` (`search`),
  restricted to the docs host (same host as `DOCS_API_URL`), so the token is
  never sent elsewhere. Redirects are not followed: an unauthenticated request
  is a `3xx` and is reported as an error.
- **Markdown preferred.** For an `.html` doc page, `doc` first requests the
  Markdown source at `/docs/<path>.html` → `/docs/_sources/<path>.md.txt` (any
  `#fragment` and a single trailing `/` are dropped first) and prints it verbatim
  — cleaner for reading and for proposing edits. An already-resolved `.md.txt`
  source URL is accepted directly (its `.html` page is used for the `Source:`
  line). If no source is available it falls back to the rendered HTML returned as
  readable text (the `<article>` body only, with breadcrumbs, prev/next footer,
  and `¶` anchors removed).
- Either way the output is preceded by a `Source:` line with the **HTML** page
  URL for the user to open. If a request is rejected and the service answers
  `200` with a Microsoft Entra sign-in interstitial (HTML carrying the AAD
  `$Config=` login blob), that is detected and reported — the user should open
  the URL in a browser instead. The check keys on that sign-in structure, not the
  mere presence of a `login.microsoftonline.com` link, so documentation that
  legitimately references the hostname still renders.
- **Embedded assets.** If the page references downloadable files (an embedded
  PDF/slide deck under `/assets/`, page images under `_images/`, or `_downloads/`
  files), `doc` lists their absolute URLs under an `Assets:` heading after the
  body. Because the Markdown source names assets only by relative filename, the
  rendered HTML is fetched once (only when the body hints at assets) to resolve
  those URLs. Site chrome under `_static/` (CSS/JS/logos) is excluded.

### `asset` — download a binary asset

- `asset "URL" [outfile]` downloads a binary asset (a PDF/slide deck, image, or
  `_downloads/` file) from the docs host to a local file, restricted to the docs
  host like `doc`, so the token is never sent elsewhere. Pass a URL from a `doc`
  `Assets:` list.
- The bytes are written straight to a file (staged beside it and renamed into place
  on success, so a failed download never truncates an existing file) and never printed
  — a binary can't corrupt this session and a token can't leak into it. It prints
  the saved path and the detected file type (`file`), nothing else.
- With no `outfile` it saves in a private (mode 0700) temp directory using the
  URL's basename. A redirect (3xx) or an HTML response (e.g. a login page) is
  reported as an error rather than saved. The machine is headless, so don't
  download a file just to display it to the user — give them its URL as a
  labeled Markdown link instead. Do use `asset` when you need the file's
  contents yourself (e.g. reading an image or PDF to answer a question) or when
  the user asks for a local copy.

## Authentication (host-managed token file)

The skill is agnostic about how the token is produced; it only reads a file.

- **Refresh is on the host, not here.** A token helper on the host — named by
  `DOCS_TOKEN_HELPER` in the site file — refreshes a short-lived docs access
  token into a file. Whatever credential it uses (device-code flow, service
  principal, etc.) stays on the host and is never mounted into the sandbox.
- **The skill only reads a mounted token file.** The file is at
  `$N2SN_CREDS_DIR/$DOCS_TOKEN_SUBPATH` (creds dir defaults to
  `${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/nsls2/creds`), bind-mounted read-only
  (`--ro-path`). The script reads it, checks the token's expiry, and sends it
  in an `Authorization` header held in memory — never written to the sandbox
  filesystem, never onto a command line, into the process list or on stdout.
  Because nothing is persisted, there is no temp-file copy that a crash or
  `SIGKILL` could leave behind.
- **Token shape.** The access token's `aud` is the docs app, and it carries the
  `chat.read` role claim that Apache's `Require claim roles:chat.read` and the
  backend check. The exposed scope and any pre-authorization are configured on
  the docs app registration out of band; this skill does not depend on which
  host helper mints the token.
- `status` reports whether a valid token is mounted and how long it has left,
  and names the host helper to run if it is missing or expired.

### Error handling (unauthenticated vs. unreachable)

The skill distinguishes the two failures a user most needs told apart:

- **Not authenticated.** If no token is mounted, or the mounted token is
  unreadable/malformed or expired, every command fails before any request with a
  message that starts `Not authenticated to the NSLS-II docs:` and names the host
  helper to run. If a request does go out but the service answers `401`/`403` or
  **redirects** (a `3xx`, since redirects are not followed) to the Entra sign-in
  page, that is also reported as `Not authenticated to the NSLS-II docs` — the
  remedy is to refresh the token on the host, not to retry blindly. The skill
  never signs in itself.
- **Docs unreachable.** If the script gets no HTTP response at all (DNS failure,
  connection refused, TLS handshake failure, or timeout), the
  message starts `The NSLS-II docs service is unreachable —` with the specific
  reason, and advises checking the network/VPN and that the host is up.
- Any other non-2xx HTTP status is reported with the API's error detail when
  present.

## Deliberately excluded

- No write, index, delete, or admin routes. The skill is read-only against the
  docs; propose doc changes as a pull request the user reviews.
- No client secret or password is ever requested — the token is refreshed on
  the host by the helper named in the site file; the skill only reads the
  mounted token file.
