"""Shared code for the NSLS-II skill scripts: site file, token, HTTP, times and output.

A script imports it from the directory beside the skills, which is published with them:

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
    import n2sn_skills as lib

Standard library only, so a script that uses it still declares `dependencies = []`.

What it guarantees, so that a script does not have to:

- The site file (`_site/nsls2.env`) is read as data, never run. Every line must be KEY=value with a strict character
  set, and every URL must be an https host under .nsls2.bnl.gov, so a token cannot be sent anywhere else even if a
  local copy of the file is edited.
- The token is read from its file, checked for its expiry, held in memory and sent in a header. It is never printed,
  put on a command line or written anywhere.
- Only GET requests are made, to paths the script allows. Redirects are not followed and no proxy is used. Every
  request has an overall time limit, and an answer is read in pieces so that a slow trickle cannot outlast it.
- One HTTPS connection is kept for all of a command's requests, and answers are requested compressed.
"""

from __future__ import annotations

import base64
import json
import math
import os
import re
import sys
import time
import zlib
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, NoReturn
from urllib.parse import urlencode, urlsplit

if TYPE_CHECKING:
    import http.client

# --- Limits ----------------------------------------------------------------------------------------------------
REQUEST_TIMEOUT = 60  # seconds allowed for one request, the whole answer included
MAX_BODY = 100 * 2**20  # bytes read from one answer, and from it once decompressed
MIN_GAP_NS = 100_000_000  # the shared services get at least 0.1 s between requests of one command, ...
FREE_REQUESTS = 2  # ... but the first two go back to back, so a command that needs two is not slowed down
RETRYABLE = frozenset({500, 502, 503, 504})
TOKEN_MARGIN = 120  # seconds: a token that expires sooner counts as expired
UNIT_NS = {"s": 10**9, "m": 60 * 10**9, "h": 3600 * 10**9, "d": 86400 * 10**9}
EASTERN = "America/New_York"


# --- Stopping --------------------------------------------------------------------------------------------------
class Exit(Exception):
    """Stop the command with an exit code and, optionally, a message for stderr."""

    def __init__(self, code: int, message: str | None = None):
        super().__init__(message or "")
        self.code = code
        self.message = message


def die(message: str, code: int = 1) -> NoReturn:
    raise Exit(code, message)


def warn(message: str) -> None:
    sys.stdout.flush()  # keep the order of standard output and standard error when both go to one place
    print(message, file=sys.stderr)


class Unreachable(Exit):
    """The service could not be reached, or its answer did not arrive complete. A command may try again before
    giving up. `seen` is the HTTP status the server had already sent (0 if none), so a command can tell an answer
    that was cut short from one that never came."""

    def __init__(self, message: str, seen: int = 0):
        super().__init__(1, message)
        self.seen = seen


def run_main(main: Callable[[], int]) -> NoReturn:
    """Run a script's main function and exit with its code; an Exit prints its message first."""
    try:
        code = main()
    except Exit as exc:
        if exc.message:
            print(exc.message, file=sys.stderr)
        code = exc.code
    except BrokenPipeError:
        code = 0
    sys.exit(code)


class Clock:
    """The real clock. The tests replace it with one that only moves when told to sleep."""

    def now_ns(self) -> int:
        return time.time_ns()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


# --- Site data -------------------------------------------------------------------------------------------------
SITE_LINE = re.compile(r"([A-Z][A-Z0-9_]*)=([A-Za-z0-9._:/=,@ -]*)")
URL_RE = re.compile(
    r"https://[a-z0-9-]+(\.[a-z0-9-]+)*\.nsls2\.bnl\.gov(/[A-Za-z0-9._/-]*)?"
)
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
SUBPATH_RE = re.compile(r"[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*")


def default_site_file() -> Path:
    """`_site/nsls2.env` beside the skills. This module is in <skills>/_lib; links are resolved first."""
    return Path(__file__).resolve().parent.parent / "_site" / "nsls2.env"


class SiteFile:
    """The values of the site file, with the standard checks and messages."""

    def __init__(self, path: Path | None = None):
        self.path = path or default_site_file()
        try:
            text = self.path.read_text()
        except OSError:
            die(
                f"Site file {self.path} is missing: the site data for these skills is not deployed here. "
                "Ask an administrator; do not guess hosts."
            )
        self.values: dict[str, str] = {}
        for line in text.splitlines():
            if not line or line.startswith("#"):
                continue
            match = SITE_LINE.fullmatch(line)
            if match is None:
                die(f"Malformed line in {self.path}; refusing to run.")
            self.values[match.group(1)] = match.group(2)

    def get(self, key: str, pattern: re.Pattern[str] = NAME_RE) -> str:
        value = self.values.get(key)
        if value is None:
            die(f"{key} is not set in {self.path}.")
        if pattern.fullmatch(value) is None:
            die(f"{key} in {self.path} has an unexpected value; refusing to run.")
        return value

    def optional(self, key: str, pattern: re.Pattern[str] = NAME_RE) -> str | None:
        return self.get(key, pattern) if key in self.values else None

    def url(self, key: str, pattern: re.Pattern[str] = URL_RE) -> str:
        """An https URL under the site domain (or the domain `pattern` allows), without a trailing slash."""
        return self.get(key, pattern).rstrip("/")


class Endpoint(NamedTuple):
    """Where a skill sends its requests, and what it needs to send the token."""

    base: str  # https URL without a trailing slash
    role: str  # the role named in a 403 message
    scope: str
    ask_user: str  # "Ask the user to run <helper> on the host"
    token_file: Path | None  # None for a service that takes no token


def endpoint(
    site: SiteFile,
    url_key: str,
    role_key: str = "",
    token: bool = True,
    url_pattern: re.Pattern[str] = URL_RE,
    subpath_key: str = "OBS_TOKEN_SUBPATH",
    helper_key: str = "OBS_TOKEN_HELPER",
    scope_key: str = "OBS_SCOPE",
) -> Endpoint:
    """The Endpoint for a URL key of the site file. With token=False nothing about the token is read. The keys
    that name the token file, its helper and its scope are those of the observability token unless given."""
    base = site.url(url_key, url_pattern)
    if not token:
        return Endpoint(base, "", "", "", None)
    subpath = site.get(subpath_key, SUBPATH_RE)
    if ".." in subpath:
        die(f"{subpath_key} in {site.path} has an unexpected value; refusing to run.")
    creds = os.environ.get("N2SN_CREDS_DIR") or os.path.join(
        os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}",
        "nsls2",
        "creds",
    )
    return Endpoint(
        base=base,
        role=site.get(role_key) if role_key else "",
        scope=site.get(scope_key) if scope_key else "",
        ask_user=f"Ask the user to run {site.get(helper_key)} on the host",
        token_file=Path(creds) / subpath,
    )


# --- Token -----------------------------------------------------------------------------------------------------
TOKEN_RE = re.compile(r"^[^.]+\.[^.]+\.[^.]+$")


def read_token(path: Path) -> str | None:
    """The token in a file, or None if there is no well-formed one there."""
    try:
        text = "".join(path.read_text().split())
    except (OSError, UnicodeDecodeError):
        return None
    return text if TOKEN_RE.match(text) else None


def token_claims(token: str) -> dict[str, Any] | None:
    """The claims of a token, read without checking the signature (the service checks it), or None."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(
            base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        )
    except (
        ValueError,
        IndexError,
    ):  # never chain or print: the cause could quote claims
        return None
    return claims if isinstance(claims, dict) else None


def token_messages(label: str) -> dict[str, str]:
    """The messages of load_token. `{ask}` stands for the sentence that asks the user to run the helper."""
    return {
        "missing": f"{label} token missing. {{ask}} (do not try to sign in yourself).",
        "unreadable": f"{label} token unreadable. {{ask}} (do not try to sign in yourself).",
        "expired": f"{label} token expired or about to expire. {{ask}}.",
    }


def load_token(
    where: Endpoint,
    clock: Clock,
    label: str = "Observability",
    messages: dict[str, str] | None = None,
) -> str:
    """Return a well-formed, unexpired token. It never prints the token or its claims. `messages` replaces the
    standard texts (see token_messages)."""
    path = where.token_file
    if path is None:
        die("This service takes no token.")
    text = messages or token_messages(label)
    ask = where.ask_user
    if not path.exists():
        die(text["missing"].format(ask=ask))
    token = read_token(path)
    if token is None:
        clock.sleep(
            0.2
        )  # the host-side refresh rewrites the file in place; it may have been mid-write
        token = read_token(path)
    if token is None:
        what = "unreadable" if path.exists() and path.stat().st_size else "missing"
        die(text[what].format(ask=ask))
    claims = token_claims(token)
    exp = claims.get("exp") if claims else None
    if (
        isinstance(exp, bool)
        or not isinstance(exp, (int, float))
        or not math.isfinite(exp)
    ):
        die(text["unreadable"].format(ask=ask))
    if exp - clock.now_ns() / 1e9 < TOKEN_MARGIN:
        die(text["expired"].format(ask=ask))
    return token


# --- GitHub token ------------------------------------------------------------------------------------------------
GITHUB_TOKEN_RE = re.compile(r"^[A-Za-z0-9_]{20,255}$")
SUFFIX_RE = re.compile(r"^[A-Za-z0-9_]+$")
APP_TOKEN = "app"  # `--token app` names the token file of the read-only GitHub App


class GitHubTokenError(Exception):
    """No usable GitHub token. The message is safe to print (it never holds a token)."""


def github_token_suffixes(environ: dict[str, str] | None = None) -> list[str]:
    """The suffixes of the GH_TOKEN_<SUFFIX> variables (names only, never values)."""
    environ = os.environ if environ is None else environ
    return sorted(k[len("GH_TOKEN_") :] for k in environ if k.startswith("GH_TOKEN_"))


def github_token_file(environ: dict[str, str] | None = None) -> Path:
    """Where `github-token` (on the host) keeps the read-only GitHub App token that a sandbox mounts."""
    environ = os.environ if environ is None else environ
    creds = environ.get("N2SN_CREDS_DIR")
    if creds:
        return Path(creds) / "github" / "token"
    runtime = environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return Path(runtime) / "nsls2" / "creds" / "github" / "token"


def read_github_token(path: Path) -> str | None:
    """The token in a file, or None if there is no well-formed one there. The host rewrites the file in place, so a
    read can catch it empty: try once more."""
    for attempt in range(2):
        try:
            text = "".join(path.read_text().split())
        except (OSError, UnicodeDecodeError):
            text = ""
        if GITHUB_TOKEN_RE.match(text):
            return text
        if attempt == 0:
            time.sleep(0.2)
    return None


def github_env(
    suffix: str | None = None,
    allow_file: bool = True,
    environ: dict[str, str] | None = None,
) -> tuple[dict[str, str], str]:
    """The environment for a `gh` child process and where its token came from.

    The token goes into the child's environment only, never into this process's, a command line or the output.

      --token SUFFIX   $GH_TOKEN_<SUFFIX>
      --token app      the App token file (a read-only token: refused when allow_file is False)
      nothing, and GH_TOKEN is set         that token
      nothing, inside a sandbox (BWRAP_SANDBOX), a token in the file         the file
      nothing otherwise                    gh's own login (the host user)

    The file is never taken on its own on the host: a script that may also write, for example to post a reply with
    the user's own login, must not get a read-only token there. Pass allow_file=False for such a step.
    """
    environ = dict(os.environ if environ is None else environ)
    path = github_token_file(environ)
    child = dict(environ)

    def from_file(why: str) -> tuple[dict[str, str], str]:
        token = read_github_token(path)
        if token is None:
            raise GitHubTokenError(
                f"no GitHub token in {path} ({why}). On the host run: github-token login; start the sandbox with "
                "--n2c-token github"
            )
        child["GH_TOKEN"] = token
        return child, "the read-only GitHub App token"

    if suffix == APP_TOKEN:
        if not allow_file:
            raise GitHubTokenError(
                "--token app is a read-only token and cannot be used for this step"
            )
        return from_file("asked for with --token app")
    if suffix:
        if not SUFFIX_RE.match(suffix):
            raise GitHubTokenError(
                f"--token must be '{APP_TOKEN}' or a suffix of letters, digits and underscores, got: {suffix}"
            )
        value = environ.get(f"GH_TOKEN_{suffix}", "")
        if not value:
            names = ", ".join(github_token_suffixes(environ)) or "none found"
            raise GitHubTokenError(
                f"$GH_TOKEN_{suffix} is not set or is empty. Available: {names} (or '{APP_TOKEN}' for the App token)"
            )
        child["GH_TOKEN"] = value
        return child, f"$GH_TOKEN_{suffix}"
    if environ.get("GH_TOKEN"):
        return child, "$GH_TOKEN"
    if (
        allow_file
        and environ.get("BWRAP_SANDBOX")
        and path.is_file()
        and read_github_token(path)
    ):
        return from_file("sandbox default")
    return child, "gh's own login"


# --- HTTP ------------------------------------------------------------------------------------------------------
class AnswerCutShort(ConnectionError):
    """The server sent a status and headers, then the body did not arrive complete. `status` is what it sent."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


class BodyTimeout(TimeoutError):
    """The time ran out while the body was being read. `status` is what the server had sent."""

    def __init__(self, status: int):
        super().__init__()
        self.status = status


class AnswerTooLarge(ConnectionError):
    """An answer is longer than MAX_BODY, or a compressed one would be: it is refused, never cut short."""


LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})


class Transport:
    """GET requests over one kept-alive connection per host. It never follows a redirect and uses no proxy.

    `tls=False` exists for the tests, which talk to a server on 127.0.0.1: it is refused for any other host, and the
    site file can only ever give https URLs, so nothing a user can set reaches it.
    """

    def __init__(self, tls: bool = True):
        self.tls = tls
        self._connections: dict[str, http.client.HTTPConnection] = {}

    def close(self) -> None:
        for connection in self._connections.values():
            connection.close()
        self._connections.clear()

    def __call__(
        self,
        url: str,
        headers: dict[str, str],
        timeout: float,
        body: bytes | None = None,
    ) -> tuple[int, bytes, dict[str, str]]:
        """Returns (status, body, headers with lower-case names); raises TimeoutError or ConnectionError."""
        import http.client  # loaded when the first request is made, not for --help

        parts = urlsplit(url)
        if parts.scheme != ("https" if self.tls else "http") or not parts.hostname:
            raise ConnectionError("refusing a URL that is not https")
        if not self.tls and parts.hostname not in LOOPBACK:
            raise ConnectionError("refusing plain http to a host that is not this one")
        deadline = time.monotonic() + timeout
        target = parts.path + (f"?{parts.query}" if parts.query else "")
        send = {"Accept-Encoding": "gzip", **headers}
        for attempt in (0, 1):
            reused = parts.netloc in self._connections
            connection = self._connection(parts, timeout)
            try:
                connection.request("GET", target, body=body, headers=send)
                response = connection.getresponse()
                try:
                    body = self._read(response, connection, deadline)
                    reply = {k.lower(): v for k, v in response.getheaders()}
                    if reply.get("content-encoding") == "gzip":
                        body = self._gunzip(body)
                except TimeoutError:
                    raise BodyTimeout(response.status) from None
                except AnswerTooLarge:
                    raise
                except (OSError, http.client.HTTPException, zlib.error) as exc:
                    # the status is known: say so, so that a 404 with half a body is not taken for no answer
                    raise AnswerCutShort(
                        str(exc) or type(exc).__name__, response.status
                    ) from None
                if response.will_close:
                    self._drop(parts.netloc)
                return response.status, body, reply
            except (AnswerCutShort, BodyTimeout):
                self._drop(parts.netloc)
                raise
            except TimeoutError:
                self._drop(parts.netloc)
                raise TimeoutError from None
            except (
                http.client.RemoteDisconnected,
                BrokenPipeError,
                ConnectionResetError,
            ) as exc:
                self._drop(parts.netloc)
                if reused and attempt == 0:
                    continue  # a kept-alive connection the server closed meanwhile: connect again once
                raise ConnectionError(str(exc) or type(exc).__name__) from None
            except AnswerTooLarge:
                self._drop(parts.netloc)
                raise
            except (
                ValueError,
                http.client.InvalidURL,
            ):  # a character the request cannot carry: say nothing of its value
                self._drop(parts.netloc)
                raise ConnectionError(
                    "the request could not be sent as it is"
                ) from None
            except (OSError, http.client.HTTPException, zlib.error) as exc:
                self._drop(parts.netloc)
                raise ConnectionError(str(exc) or type(exc).__name__) from None
        raise ConnectionError("no answer")  # not reached

    def _connection(self, parts: Any, timeout: float) -> http.client.HTTPConnection:
        import http.client
        import ssl

        connection = self._connections.get(parts.netloc)
        if connection is None:
            if self.tls:
                connection = http.client.HTTPSConnection(
                    parts.hostname,
                    parts.port,
                    timeout=timeout,
                    context=ssl.create_default_context(),
                )
            else:
                connection = http.client.HTTPConnection(
                    parts.hostname, parts.port, timeout=timeout
                )
            self._connections[parts.netloc] = connection
        elif connection.sock is not None:
            connection.sock.settimeout(timeout)
        return connection

    def _drop(self, netloc: str) -> None:
        connection = self._connections.pop(netloc, None)
        if connection is not None:
            connection.close()

    @staticmethod
    def _gunzip(body: bytes) -> bytes:
        """Decompress a gzip answer; one that is cut short or would pass MAX_BODY is refused."""
        inflater = zlib.decompressobj(31)
        out = inflater.decompress(body, MAX_BODY)
        if inflater.unconsumed_tail:
            raise AnswerTooLarge(
                f"the answer is larger than {MAX_BODY // 2**20} MiB once decompressed"
            )
        if not inflater.eof:
            raise ConnectionError("the compressed answer is incomplete")
        return out

    @staticmethod
    def _read(
        response: http.client.HTTPResponse,
        connection: http.client.HTTPConnection,
        deadline: float,
    ) -> bytes:
        """Read the body one piece at a time, each read limited to the time that is left."""
        chunks: list[bytes] = []
        size = 0
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError
            if connection.sock is not None:
                connection.sock.settimeout(left)
            chunk = response.read1(65536)
            if not chunk:
                if (
                    response.length
                ):  # the server said how long the body is and closed early
                    raise ConnectionError("the answer ended before its stated length")
                return b"".join(chunks)
            chunks.append(chunk)
            size += len(chunk)
            if size > MAX_BODY:
                raise AnswerTooLarge(
                    f"the answer is larger than {MAX_BODY // 2**20} MiB"
                )


class RequestFailed(Exception):
    """The service answered with an error, or did not answer in time. `status` is 0 for a time out."""

    def __init__(
        self,
        status: int,
        body: str = "",
        exit_code: int = 22,
        served_by: str = "",
        seen: int = 0,
    ):
        super().__init__(f"HTTP {status}")
        self.status = status
        self.seen = (
            seen  # for a time out: the status the server had already sent, if any
        )
        self.body = body
        self.exit_code = exit_code
        self.served_by = served_by  # the node that answered, if it says

    @property
    def retryable(self) -> bool:
        return self.status in RETRYABLE or self.status == 0

    def describe(self) -> str:
        return "a time out" if self.status == 0 else f"HTTP {self.status}"


class Reply(NamedTuple):
    status: int
    body: str
    headers: dict[str, str]  # lower-case names


class Client:
    """GET requests to one endpoint, with the token in a header, a time limit and a pause between requests."""

    def __init__(
        self,
        where: Endpoint,
        clock: Clock | None = None,
        transport: Callable[..., tuple[int, bytes, dict[str, str]]] | None = None,
        allow: Iterable[re.Pattern[str]] | None = None,
        token_label: str = "Observability",
        headers: dict[str, str] | None = None,
        forbidden_note: str = "",
        token_messages: dict[str, str] | None = None,
        check_auth: bool = True,
    ):
        self.where = where
        self.clock = clock or Clock()
        self.transport = transport or Transport()
        self.allow = tuple(allow) if allow is not None else None
        self.token_label = token_label
        self.token_messages = (
            token_messages  # the texts of load_token, if they are not the standard ones
        )
        self.check_auth = check_auth  # False: the caller judges a 401 or 403 itself
        self.headers = headers or {}  # sent with every request, such as Accept
        self.forbidden_note = forbidden_note  # added to the 403 message, such as ", or this host is not allowed"
        self.deadline_ns: int | None = (
            None  # a windowed command sets an overall time limit
        )
        self._token: str | None = None
        self._last_ns = 0
        self._requests = 0

    def time_left(self) -> float | None:
        return (
            None
            if self.deadline_ns is None
            else (self.deadline_ns - self.clock.now_ns()) / 1e9
        )

    def _auth(self) -> dict[str, str]:
        if self.where.token_file is None:
            return dict(self.headers)
        if self._token is None:
            self._token = load_token(
                self.where, self.clock, self.token_label, self.token_messages
            )
        # Built for every request, so a header the caller changes between requests (Accept) is sent.
        return {**self.headers, "Authorization": f"Bearer {self._token}"}

    def get(
        self,
        path: str,
        params: Iterable[tuple[str, str]] = (),
        timeout: float | None = None,
        body: bytes | None = None,
    ) -> Reply:
        """GET one path, with a JSON body for a service that takes its search that way. Auth problems stop the
        command; a time out raises RequestFailed with status 0 and a failed connection raises Unreachable. Any
        other status comes back for the caller to judge."""
        status, raw, headers = self.fetch(path, params, timeout, body)
        return Reply(status, raw.decode("utf-8", "replace"), headers)

    def fetch(
        self,
        path: str,
        params: Iterable[tuple[str, str]] = (),
        timeout: float | None = None,
        body: bytes | None = None,
    ) -> tuple[int, bytes, dict[str, str]]:
        """Like get, but the answer is bytes: for a file."""
        if self.allow is not None and not any(p.fullmatch(path) for p in self.allow):
            die(
                f"refusing a request to a path that is not on the allow list: {path}", 2
            )
        query = urlencode(list(params))
        url = f"{self.where.base}{path}" + (f"?{query}" if query else "")
        base, target = urlsplit(self.where.base), urlsplit(url)
        # The token goes only to the endpoint's own host: a path such as `@evil.example/x` would move the host.
        if not path.startswith("/") or (target.scheme, target.netloc) != (
            base.scheme,
            base.netloc,
        ):
            die(f"refusing a request that would not go to {base.netloc}: {path}", 2)
        headers = self._auth()
        if body is not None:
            headers = {**headers, "Content-Type": "application/json"}
        wait = MIN_GAP_NS - (self.clock.now_ns() - self._last_ns)
        if self._requests >= FREE_REQUESTS and wait > 0:
            self.clock.sleep(wait / 1e9)
        self._requests += 1
        limit = REQUEST_TIMEOUT if timeout is None else timeout
        left = self.time_left()
        if left is not None:
            limit = min(limit, max(1.0, left))
        self._last_ns = self.clock.now_ns()
        try:
            if body is None:
                status, raw, reply = self.transport(url, headers, limit)
            else:
                status, raw, reply = self.transport(url, headers, limit, body)
        except BodyTimeout as exc:
            raise RequestFailed(0, "", 28, seen=exc.status) from None
        except TimeoutError:
            raise RequestFailed(0, "", 28) from None
        except AnswerCutShort as exc:
            raise Unreachable(
                f"Could not read the answer from {target.netloc}: {exc}",
                seen=exc.status,
            ) from None
        except AnswerTooLarge as exc:
            raise Exit(
                1, f"The answer from {target.netloc} was refused: {exc}."
            ) from None
        except ConnectionError as exc:
            raise Unreachable(f"Could not reach {target.netloc}: {exc}") from None
        if self.check_auth and status in (401, 403):
            self._check_auth(status, raw.decode("utf-8", "replace"))
        return status, raw, reply

    def get_json(
        self,
        path: str,
        params: Iterable[tuple[str, str]] = (),
        timeout: float | None = None,
    ) -> Any:
        """GET one path and return the decoded JSON; anything but a JSON answer below 300 raises RequestFailed."""
        status, body, reply = self.get(path, params, timeout)
        served_by = reply.get("served-by", "")
        if status >= 300:
            raise RequestFailed(status, body, served_by=served_by)
        try:
            data = json.loads(body)
        except ValueError:
            raise RequestFailed(status, body, 1, served_by) from None
        if isinstance(data, dict) and data.get("status") == "error":
            raise RequestFailed(status, body, 1, served_by)
        return data

    def _check_auth(self, status: int, body: str) -> None:
        if self.where.token_file is None:
            return
        if status == 401:
            die(f"Token rejected (invalid or expired). {self.where.ask_user}.")
        if status == 403:
            try:
                error = json.loads(body).get("error")
            except (ValueError, AttributeError):
                error = None
            if error == "insufficient_scope":
                die(f"Access denied: the token lacks the {self.where.scope} scope.")
            die(
                f"Access denied: your account lacks the {self.where.role} role{self.forbidden_note}."
            )


def show_failure(exc: RequestFailed, service: str = "Loki", hint: str = "") -> NoReturn:
    """Print what the service said (it explains a bad request in the body) and stop. `hint` is added after."""
    if exc.status == 0:
        warn(f"{service} request timed out.")
    else:
        warn(f"{service} request failed (HTTP {exc.status}).")
    if exc.served_by:
        warn(f"Answered by {service} node: {exc.served_by}.")
    if hint:
        warn(hint)
    if exc.body:
        try:
            dump(json.loads(exc.body))
        except ValueError:
            print(exc.body)
    raise Exit(exc.exit_code)


# --- Times -----------------------------------------------------------------------------------------------------
RFC3339 = re.compile(
    r"(\d{4})-(\d\d)-(\d\d)[Tt](\d\d):(\d\d):(\d\d)(?:\.(\d{1,9}))?(Z|z|[+-]\d\d:\d\d)"
)
RELATIVE = re.compile(r"now(?:-(\d+)([smhd]))?")
DURATION = re.compile(r"(\d+)([smhd])")


def parse_time(text: str, now_ns: int) -> int:
    """A time as Unix nanoseconds: RFC 3339, `now`, `now-2h`, integer nanoseconds or float Unix seconds."""
    match = RELATIVE.fullmatch(text)
    if match:
        return now_ns - (
            int(match.group(1)) * UNIT_NS[match.group(2)] if match.group(1) else 0
        )
    match = RFC3339.fullmatch(text)
    if match:
        year, month, day, hour, minute, second, frac, zone = match.groups()
        zone = "+00:00" if zone in ("Z", "z") else zone
        try:
            moment = datetime.fromisoformat(
                f"{year}-{month}-{day}T{hour}:{minute}:{second}{zone}"
            )
        except ValueError:
            die(f"Invalid time: {text}", 2)
        return int(moment.timestamp()) * 10**9 + int((frac or "0").ljust(9, "0"))
    if re.fullmatch(r"\d+", text):
        value = int(text)
        if value < 10**15:
            warn(
                f"Time {text} looks like Unix seconds, but Loki reads an integer as nanoseconds (a 1970 date). "
                "Use RFC 3339 or now-2h."
            )
        return value
    if re.fullmatch(r"\d+\.\d+", text):
        return round(float(text) * 1e9)
    die(
        f"Invalid time: {text} (use RFC 3339 such as 2026-01-01T00:00:00Z, or now-2h)",
        2,
    )


def parse_duration(text: str, option: str, allow_zero: bool = False) -> int:
    """A duration such as 30m, 3h or 1d, in nanoseconds."""
    if allow_zero and text == "0":
        return 0
    match = DURATION.fullmatch(text)
    if not match or int(match.group(1)) == 0:
        die(
            f"{option} must be a duration such as 30m, 3h or 1d{' (or 0)' if allow_zero else ''}: {text}",
            2,
        )
    return int(match.group(1)) * UNIT_NS[match.group(2)]


def iso_sec(ns: int) -> str:
    return datetime.fromtimestamp(ns // 10**9, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_to_datetime(text: Any) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def eastern(moment: datetime) -> str | None:
    """The time in US Eastern with the zone written out, or None on a host without time zone data."""
    try:
        from zoneinfo import ZoneInfo  # loaded only when needed

        return moment.astimezone(ZoneInfo(EASTERN)).strftime("%Y-%m-%d %H:%M:%S %Z")
    except (ImportError, KeyError, ValueError, OSError):
        return None


# --- Output ----------------------------------------------------------------------------------------------------
def dump(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def dump_line(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False))
