#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Read-only NSLS-II docs helper.

Authentication is handled on the HOST: a token helper (named in the site file) refreshes a short-lived access token
into a file, and that file is mounted read-only into the sandbox. This script only reads that file and sends it as a
bearer token (the shared library in skills/_lib does this: see its docstring for what it guarantees); it never signs
in, refreshes, writes or prints the token, and the token is never written to disk or put on a command line. It
replaces n2sn-docs.sh and keeps its commands, output and exit codes, and it no longer needs the system python3.
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote, urljoin

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
import n2sn_skills as lib

URL_RE = re.compile(
    r"https://[a-z0-9-]+(\.[a-z0-9-]+)*\.bnl\.gov"
)  # a bare host: no path
ALLOWED = [
    re.compile(r"/[^\s#]*")
]  # the host is fixed (and checked); a path on it is what a document URL gives
API_LIMIT = 4 * 2**20
DOC_LIMIT = 8 * 2**20
ASSET_HINT = 'Assets (download with: n2sn_docs.py asset "URL"):'
LOGIN_MARKERS = ("$Config=", '"sErrorCode"', "urlPost")
TOKEN_TEXT = {
    "missing": "Not authenticated to the NSLS-II docs: no token is mounted. {ask} (do not try to sign in yourself).",
    "unreadable": "Not authenticated to the NSLS-II docs: the mounted token is unreadable or malformed. {ask} "
    "(do not try to sign in yourself).",
    "expired": "Not authenticated to the NSLS-II docs: the mounted token has expired (or expires within 120s). "
    "{ask}, then retry.",
}

USAGE = """\
Usage: n2sn_docs.py COMMAND [arguments]   (read-only docs lookups)
  status                    report whether a valid token is mounted (and time left)
  toc                       list indexed documents (titles + URLs)
  search "QUERY" [--top-k N]  vector-search the docs (default top-k 10, max 50)
  doc "URL"                 fetch a full document by its URL on the docs host
  asset "URL" [outfile]     download a binary asset (PDF/image) to a local file

The token is refreshed on the HOST by the helper named in the site file and
mounted read-only here; this skill only reads it.
"""


def usage_error() -> lib.Exit:
    return lib.Exit(2, USAGE.rstrip())


class Docs:
    """The docs endpoint, its client, and the checks and messages that go with them."""

    def __init__(
        self,
        site_file: Path | None,
        transport: lib.Transport | None,
        clock: lib.Clock | None,
    ):
        self.site = lib.SiteFile(site_file)
        self.clock = clock or lib.Clock()
        self.transport = transport
        self._client: lib.Client | None = None
        self._where: lib.Endpoint | None = None

    @property
    def where(self) -> lib.Endpoint:
        if self._where is None:
            self._where = lib.endpoint(
                self.site, "DOCS_API_URL", url_pattern=URL_RE,
                subpath_key="DOCS_TOKEN_SUBPATH", helper_key="DOCS_TOKEN_HELPER", scope_key="",
            )  # fmt: skip
        return self._where

    @property
    def base(self) -> str:
        return self.where.base

    @property
    def ask(self) -> str:
        return self.where.ask_user

    @property
    def client(self) -> lib.Client:
        if self._client is None:
            self._client = lib.Client(
                self.where,
                self.clock,
                self.transport,
                ALLOWED,
                token_messages=TOKEN_TEXT,
                check_auth=False,
            )
        return self._client

    def on_host(self, url: str, what: str) -> str:
        """The path (and query) of a URL on the docs host; the token must never go anywhere else."""
        base = self.base
        if not (url == base or url.startswith(base + "/")) or ".." in url:
            raise lib.Exit(2, f"{what} URL must be on the docs host ({base}): {url}")
        return url[len(base) :].split("#")[0] or "/"

    def get(
        self, path: str, limit: int, timeout: float = 30, accept: str = ""
    ) -> lib.Reply | None:
        """One GET, or None when the docs could not be reached (a caller may then try something else)."""
        self.client.headers = {"Accept": accept} if accept else {}
        try:
            status, raw, headers = self.client.fetch(path, (), timeout)
        except (lib.RequestFailed, lib.Unreachable):
            return None
        if len(raw) > limit:
            raise lib.Exit(
                1, f"The docs answer is larger than {limit // 2**20} MiB; refusing it."
            )
        return lib.Reply(status, raw.decode("utf-8", "replace"), headers)

    def must_get(
        self, path: str, limit: int, timeout: float = 30, accept: str = ""
    ) -> lib.Reply:
        """Like get, but an unreachable service stops the command with an explanation."""
        self.client.headers = {"Accept": accept} if accept else {}
        try:
            status, raw, headers = self.client.fetch(path, (), timeout)
        except lib.RequestFailed:
            raise self.unreachable("timed out contacting the docs host") from None
        except lib.Unreachable as exc:
            raise self.unreachable(self.why(exc.message or "")) from None
        if len(raw) > limit:
            raise lib.Exit(
                1, f"The docs answer is larger than {limit // 2**20} MiB; refusing it."
            )
        return lib.Reply(status, raw.decode("utf-8", "replace"), headers)

    def why(self, message: str) -> str:
        text = message.lower()
        if any(
            k in text
            for k in ("name or service", "name resolution", "nodename", "getaddrinfo")
        ):
            return "could not resolve the docs host (DNS lookup failed)"
        if any(k in text for k in ("refused", "unreachable", "no route")):
            return "could not connect to the docs host (connection refused or no route)"
        if any(k in text for k in ("ssl", "tls", "certificate")):
            return "the TLS connection to the docs host failed"
        return "could not reach the docs host"

    def unreachable(self, why: str) -> lib.Exit:
        return lib.Exit(
            1,
            f"The NSLS-II docs service is unreachable — {why}. Check your network/VPN and that {self.base} is up, then retry.",
        )

    def fail(self, status: int, detail: str = "") -> lib.Exit:
        """Report a failed request in plain terms. Callers handle the 2xx path first."""
        ask = self.ask
        if status in (401, 403):
            return lib.Exit(
                1,
                f"Not authenticated to the NSLS-II docs (HTTP {status}: access denied). {ask}, then retry. Do not sign in from here.",
            )
        if 300 <= status < 400:
            return lib.Exit(
                1,
                f"Not authenticated to the NSLS-II docs: the request was redirected to a sign-in page (HTTP {status}), "
                f"so no valid session is mounted. {ask}, then retry.",
            )
        return lib.Exit(
            1,
            f"The docs request failed (HTTP {status}).{' ' + detail if detail else ''}",
        )


def is_login_page(content_type: str, body: str) -> bool:
    """True only for an actual Microsoft Entra sign-in interstitial (HTML carrying the AAD login blob), not merely
    any document that links to login.microsoftonline.com. It tells a rejected request apart from legitimate
    authentication documentation."""
    if (
        not content_type.startswith("text/html")
        or "login.microsoftonline.com" not in body
    ):
        return False
    return any(marker in body for marker in LOGIN_MARKERS)


# --- Reading HTML ------------------------------------------------------------------------------------------------
def render_html(page: str) -> str:
    """Readable text from HTML. It prefers the document <article> (which excludes the breadcrumb trail and prev/next
    footer that live in <main>), drops the ¶ heading anchors and strips remaining tags. Whitespace inside <pre> code
    blocks is preserved (indentation matters in examples) while prose lines are trimmed."""
    found = re.search(r"(?is)<article\b[^>]*>(.*?)</article>", page) or re.search(
        r"(?is)<main\b[^>]*>(.*?)</main>", page
    )
    segment = found.group(1) if found else page
    segment = re.sub(
        r"(?is)<(script|style|nav|header|footer)\b[^>]*>.*?</\1>", " ", segment
    )
    blocks: list[str] = []

    def stash(match: re.Match[str]) -> str:
        # keep the text of a <pre> block verbatim behind a sentinel that survives the prose trimming below
        blocks.append(
            html.unescape(re.sub(r"(?is)<[^>]+>", "", match.group(1))).strip("\n")
        )
        return f"\n\x00{len(blocks) - 1}\x00\n"

    segment = re.sub(r"(?is)<pre\b[^>]*>(.*?)</pre>", stash, segment)
    segment = re.sub(r"(?is)<a\b[^>]*headerlink[^>]*>.*?</a>", " ", segment)
    segment = re.sub(r"(?is)<[^>]+>", " ", segment)
    segment = html.unescape(segment).replace("\u00b6", "")
    out = []
    for line in segment.splitlines():
        line = line.strip()
        if not line:
            continue
        sentinel = re.fullmatch(r"\x00(\d+)\x00", line)
        out.append(blocks[int(sentinel.group(1))] if sentinel else line)
    return "\n".join(out)


def extract_assets(page: str, page_url: str) -> list[str]:
    """The absolute URLs of downloadable assets a page references (embedded PDFs and slide decks under /assets/,
    page images under _images/, _downloads/ files), resolved against the page URL. Site chrome under _static/
    (CSS, JS, logos, favicons) is left out."""
    seen: dict[str, None] = {}
    for match in re.finditer(r'(?i)(?:src|href)\s*=\s*"([^"]+)"', page):
        ref = match.group(1)
        low = ref.lower()
        if "_static/" in low:
            continue
        if (
            "/assets/" in low
            or "_images/" in low
            or "_downloads/" in low
            or low.split("?")[0].endswith((".pdf", ".pptx", ".ppt", ".key", ".zip"))
        ):
            seen.setdefault(urljoin(page_url, ref), None)
    return list(seen)


def print_assets(assets: list[str]) -> None:
    if assets:
        print(f"\n{ASSET_HINT}")
        print("\n".join(assets))


# --- Commands ----------------------------------------------------------------------------------------------------
def api_get(docs: Docs, path: str, params: list[tuple[str, str]] | None = None) -> None:
    """GET an API path and print the JSON. Redirects are not followed, so a 3xx is an error."""
    query = "&".join(f"{k}={quote(v, safe='')}" for k, v in params or [])
    reply = docs.must_get(
        path + (f"?{query}" if query else ""), API_LIMIT, accept="application/json"
    )
    ask = docs.ask
    if 200 <= reply.status < 300:
        if not reply.body:
            return
        try:
            lib.dump(json.loads(reply.body))
            return
        except ValueError:
            pass
        # A 2xx that is not JSON is not a result set: almost always an Entra sign-in interstitial.
        if is_login_page(reply.headers.get("content-type", ""), reply.body):
            raise lib.Exit(
                1,
                f"Not authenticated to the NSLS-II docs: the lookup returned a sign-in page instead of results. {ask}, then retry.",
            )
        raise lib.Exit(
            1,
            f"The docs returned an unexpected non-JSON response (HTTP {reply.status}) to the lookup.",
        )
    detail = ""
    try:
        value = json.loads(reply.body).get("detail")
        if value is not None:
            detail = (
                value
                if isinstance(value, str)
                else json.dumps(value, separators=(",", ":"))
            )
    except (ValueError, AttributeError):
        pass
    if not detail and reply.body:
        detail = reply.body[:500]
    raise docs.fail(reply.status, detail)


def fetch_doc(docs: Docs, url: str) -> None:
    """Fetch a full document by its URL on the docs host. It prefers the Markdown source served at
    /docs/_sources/<path>.md.txt (cleaner for reading and editing) and falls back to the rendered HTML as readable
    text. It accepts an .html page URL (with or without a #fragment or trailing slash) or an already resolved .md.txt
    source URL. Either way the printed `Source:` line is the HTML page URL, for the user to open, and the downloadable
    assets the page embeds are listed after the body."""
    base = docs.base
    docs.on_host(url, "doc")  # the host check comes first
    clean = url.split("#")[0].rstrip("/")
    md_url = ""
    html_url = url
    if clean.startswith(f"{base}/docs/_sources/") and clean.endswith(".md.txt"):
        md_url = clean
        html_url = (
            f"{base}/docs/{clean[len(base + '/docs/_sources/') : -len('.md.txt')]}.html"
        )
    elif clean.startswith(f"{base}/docs/") and clean.endswith(".html"):
        md_url = (
            f"{base}/docs/_sources/{clean[len(base + '/docs/') : -len('.html')]}.md.txt"
        )
        html_url = clean
    if md_url:
        reply = docs.get(docs.on_host(md_url, "doc"), DOC_LIMIT)
        # A real Markdown source is text/plain; an HTML body here is a sign-in interstitial or an error page, so
        # fall through to the HTML handler.
        if (
            reply
            and 200 <= reply.status < 300
            and reply.body
            and not reply.headers.get("content-type", "").startswith("text/html")
        ):
            print(f"Source: {html_url}\n")
            print(reply.body)
            # The Markdown source names embedded assets only by relative filename, so fetch the rendered HTML (only
            # when the body references assets) to resolve their absolute URLs for the user.
            markers = (
                "{pdf-slides}",
                "{download}",
                "{figure}",
                "{image}",
                "![",
                ".pdf",
                "/assets/",
                "_downloads/",
                "_images/",
            )
            if any(marker in reply.body for marker in markers):
                page = docs.get(docs.on_host(html_url, "doc"), DOC_LIMIT)
                if page and page.body:
                    print_assets(extract_assets(page.body, html_url))
            return
    reply = docs.must_get(docs.on_host(html_url, "doc"), DOC_LIMIT)
    if 200 <= reply.status < 300:
        content_type = reply.headers.get("content-type", "")
        if is_login_page(content_type, reply.body):
            raise lib.Exit(
                1,
                "The docs returned a Microsoft login page, not the document. The token does not grant direct access; "
                f"ask the user to open {html_url} in a browser.",
            )
        print(f"Source: {html_url}\n")
        if content_type.startswith("text/html"):
            print(render_html(reply.body))
            print_assets(extract_assets(reply.body, html_url))
        else:
            print(reply.body)
        return
    raise docs.fail(reply.status)


def fetch_asset(docs: Docs, url: str, out: str) -> None:
    """Download a binary asset (an embedded PDF or slide deck, an image, a _downloads/ file) from the docs host to a
    local file. The bytes are written straight to a file and never printed. The file is staged beside its destination
    and renamed into place only after a verified success, so a failed or non-asset answer never deletes or truncates
    an existing outfile."""
    path = docs.on_host(url, "asset")
    if out and os.path.isdir(out):
        raise lib.Exit(
            2, f"asset outfile is a directory: {out}. Give a full file path instead."
        )
    docs.client.headers = {
        "Accept-Encoding": "identity"
    }  # the bytes of a file as they are, not re-compressed
    try:
        status, raw, headers = docs.client.fetch(path, (), 120)
    except lib.RequestFailed:
        raise docs.unreachable("timed out contacting the docs host") from None
    except lib.Unreachable as exc:
        raise docs.unreachable(docs.why(exc.message or "")) from None
    content_type = headers.get("content-type", "")
    if 200 <= status < 300 and not content_type.startswith("text/html"):
        if not out:
            name = url.split("#")[0].split("?")[0].rsplit("/", 1)[-1]
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
                name = "asset"
            # Default downloads land in a private (mode 0700) directory, so an authenticated asset is never
            # world-readable in a shared /tmp.
            try:
                private = tempfile.mkdtemp(
                    prefix="n2sn-docs.",
                    dir=(os.environ.get("TMPDIR") or "/tmp").rstrip("/") or "/",
                )
            except OSError:
                raise lib.Exit(1, "Could not create a temporary directory.") from None
            out = os.path.join(private, name)
        directory = os.path.dirname(out) or "."
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError:
            raise lib.Exit(
                1, f"Could not create the output directory {directory}."
            ) from None
        staged = ""
        try:
            handle, staged = tempfile.mkstemp(
                prefix=".n2sn-asset.", dir=directory
            )  # mode 0600
            with os.fdopen(handle, "wb") as file:
                file.write(raw)
            os.replace(staged, out)
        except OSError:
            if staged and os.path.exists(staged):
                os.unlink(staged)
            raise lib.Exit(
                1, f"Downloaded the asset but could not write it to {out}."
            ) from None
        print(f"Saved: {out}")
        if shutil.which("file"):
            import subprocess

            try:
                kind = subprocess.run(
                    ["file", "-b", "--", out],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=10,
                ).stdout.strip()
            except (subprocess.TimeoutExpired, OSError):
                kind = ""
            if kind:
                print(f"Type: {kind}")
        return
    if 200 <= status < 300:
        raise lib.Exit(
            1,
            "The docs returned HTML, not an asset (likely a login page). The token does not grant direct access; "
            f"ask the user to open {url} in a browser.",
        )
    raise docs.fail(status)


def show_status(docs: Docs) -> None:
    """Report whether a valid token is mounted, and for how long. No request is made."""
    path = docs.where.token_file
    ask = docs.ask
    if path is None or not path.exists():
        print(f"No docs token is mounted. {ask}, then retry.")
        return
    token = lib.read_token(path)
    claims = lib.token_claims(token) if token else None
    if claims is None:
        print(f"Token file present but unreadable. {ask}, then retry.")
        return
    exp = claims.get("exp")
    if type(exp) is not int or exp < 0:
        print("Token file present.")
        return
    left = int((exp - docs.clock.now_ns() // 10**9) / 60)
    if left > 0:
        roles = ",".join(str(r) for r in claims.get("roles") or []) or "none"
        print(
            f"Token mounted (aud={claims.get('aud') or '?'}), valid for {left} min; roles: {roles}."
        )
    else:
        print(f"Token has expired ({-left} min ago). {ask}.")


def run(
    argv: list[str],
    site_file: Path | None = None,
    transport: lib.Transport | None = None,
    clock: lib.Clock | None = None,
) -> int:
    """Run one command and return the exit code. `site_file`, `transport` and `clock` are for the tests only."""
    try:
        if not argv or argv[0] in ("-h", "--help"):
            print(USAGE, end="")
            return 0
        command, args = argv[0], argv[1:]
        if command not in ("status", "toc", "search", "doc", "asset"):
            lib.warn(f"Unknown command: {command}\n{USAGE.rstrip()}")
            return 2
        docs = Docs(site_file, transport, clock)
        if command == "status":
            if args:
                raise usage_error()
            show_status(docs)
        elif command == "toc":
            if args:
                raise usage_error()
            api_get(docs, "/chat/api/v1/search/toc")
        elif command == "search":
            if not args:
                raise usage_error()
            query, rest = args[0], args[1:]
            if not query:
                raise lib.Exit(2, "search query must not be empty")
            top_k = "10"
            while rest:
                if rest[0] != "--top-k":
                    raise lib.Exit(2, f"unknown option: {rest[0]}")
                if len(rest) < 2:
                    raise lib.Exit(2, "--top-k needs a value")
                if (
                    not re.fullmatch(r"[0-9]{1,2}", rest[1])
                    or not 1 <= int(rest[1]) <= 50
                ):
                    raise lib.Exit(2, f"--top-k must be 1..50: {rest[1]}")
                top_k, rest = rest[1], rest[2:]
            api_get(docs, "/chat/api/v1/search/", [("query", query), ("top_k", top_k)])
        elif command == "doc":
            if len(args) != 1:
                raise usage_error()
            fetch_doc(docs, args[0])
        else:
            if len(args) not in (1, 2):
                raise usage_error()
            fetch_asset(docs, args[0], args[1] if len(args) == 2 else "")
    except lib.Exit as exc:
        if exc.message:
            lib.warn(exc.message)
        return exc.code
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
