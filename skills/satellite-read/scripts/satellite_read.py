#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Read-only Red Hat Satellite helper: GET requests to a fixed list of API paths.

It talks to the read-only Satellite API named in the site file, never to Satellite itself. The caller is identified by
the Entra access token that the user refreshes on the host (the file named in the site file, mounted read-only into
the sandbox). The API checks the token and its role and then reads Satellite with a read-only account, so no Satellite
credential exists on this machine. The token is sent in a header built in memory: it is never printed, never put on a
command line and never written anywhere. Redirects are not followed. Values that look like secrets (parameters,
passwords, keys, tokens, crypt hashes, credentials inside template text) are masked in everything that is printed.

The host, the role, the token location, the default organisation and the time zone come from the site file
(`_site/nsls2.env`, rendered next to the skills by the deployment), read as data; nothing is hard-coded here. The API
publishes the same paths as ALLOWED below, and the read-only Satellite account is the real limit; this script is a
second layer. Output is JSON.
"""

from __future__ import annotations

import argparse
import base64
import dataclasses
import datetime as dt
import functools
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zoneinfo
from pathlib import Path

LOOPBACK = re.compile(
    r"^http://127\.0\.0\.1:[0-9]{2,5}$"
)  # accepted only when a test asks for it (allow_loopback)
SITE_LINE = re.compile(r"^([A-Z][A-Z0-9_]*)=([A-Za-z0-9._:/=,@ -]*)$")
SITE_URL_RE = re.compile(
    r"^https://[a-z0-9-]+(\.[a-z0-9-]+)*\.nsls2\.bnl\.gov(/[A-Za-z0-9._/-]*)?$"
)
SITE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SITE_SUBPATH_RE = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$")
SITE_TZ_RE = re.compile(r"^[A-Za-z]+(/[A-Za-z_]+){0,2}$")
JWT_RE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")
TOKEN_MARGIN = 120  # seconds: a token that expires sooner is treated as expired
FQDN_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
NAME_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9 ._:/()+-]{0,99}$"
)  # no quotes: values go inside a quoted search term
ID_RE = re.compile(r"^[0-9]{1,10}$")
SINCE_RE = re.compile(r"^([0-9]{1,3})([hd])$")
DEFAULT_SINCE = "7d"
MAX_REQUESTS = (
    8  # HTTP requests per run, retries included; more is a sign to narrow the question
)
MAX_PAIRS = (
    3  # content view and environment pairs one command reads (a host can have several)
)
PAIR_HELP = (
    "read only this content view environment, by its label (for example Production/RHEL10); "
    "needed for a host that has more than a few"
)
MAX_PER_PAGE = 50
PAUSE = 0.2
RETRY_BUDGET = 30  # seconds of waiting between attempts, all attempts together
BODY_LIMIT = 20000
BODY_LIMIT_FULL = 200000
RETRY_CODES = {429, 500, 502, 503, 504}

# GET only, and only these paths. Everything that can leak secrets is deliberately absent: host `enc`, `facts`,
# `power`, `console`, `root_pass`, users, settings, tokens, the hidden host and global parameter lists.
# Keep in step with the path list that the API in front of Satellite publishes (the site notes say where).
ALLOWED = tuple(
    re.compile(pattern)
    for pattern in (
        r"^/api/status$",
        r"^/api/organizations$",
        r"^/api/hosts/[A-Za-z0-9][A-Za-z0-9._-]*$",
        r"^/api/hostgroups(/[0-9]+(/parameters)?)?$",
        r"^/api/provisioning_templates(/[0-9]+)?$",
        r"^/api/operatingsystems(/[0-9]+/os_default_templates)?$",
        r"^/katello/api/(content_views|content_view_versions|environments|errata|rpms|packages)$",
        r"^/katello/api/repositories(/[0-9]+)?$",
        r"^/katello/api/(content_credentials|gpg_keys)(/[0-9]+)?$",
        r"^/foreman_tasks/api/tasks$",
    )
)

SENSITIVE_KEY = re.compile(
    r"(pass(word|wd|phrase)?(?![a-z])|secret|token|private|credential|psk|crypt|api[_-]?key|ssh[_-]?key|encrypted)",
    re.IGNORECASE,
)

# Text that looks like a secret inside a template body. Each pattern masks only the secret part and ignores
# ERB references (<%= ... %>) and shell variables, because those hold a name, not a value.
_NOT_REF = r"(?!<%|\$\{?[A-Za-z_]|\[redacted)"
# A quoted literal as a whole, escapes included, so `password='two words'` leaves nothing behind. Groups: the quote
# character (2) and the value (3); the replacement keeps the quotes.
_QUOTED = r"([\"'])(?!<%|\$\{?[A-Za-z_]|\[redacted)((?:\\.|(?!\2)[^\\\n])+)\2"
_WORDS = r"pass(?:word|wd|phrase)?|secret|token|api[_-]?key|credential|psk|pw(?:d)?"
# A secret word used as a whole name, or as the last component of a `_`-or-`.`-separated name:
# root_pass, db_password, wpa_psk, my_pwd; `password-file` and `token-url` are excluded because the
# separator is a hyphen, which marks an option name, not a field name. The prefix allows up to three
# components before the secret word, so both `root_pass` and `db_root_pass` match.
_KEYWORD = (
    r"(?<![A-Za-z0-9])(?:[A-Za-z0-9]{1,30}[_.]){0,3}(?:"
    + _WORDS
    + r")s?[\"']?[ \t]*[=:][ \t]*"
)
# A long option whose value follows after a space: `--password hunter2` (`--password=x` is a _KEYWORD).
_OPTION = r"(?i)(--(?:" + _WORDS + r")s?[ \t]+)"
# Kickstart `rootpw` and `sshpw`: options (`--plaintext`, `--username=root`) and then the password.
_PW_COMMAND = r"(?i)(\b(?:rootpw|sshpw)\b(?:[ \t]+--[\w-]+(?:=\S+)?)*[ \t]+)"
# Where a piped value ends: `... | chpasswd`, optionally after a quote and a literal \n (printf 'root:x\n' | ...)
_PIPED_TO = r"(?=(?:\\n)?[\"']?[ \t]*\|[ \t]*{}\b)"
# Private key blocks: OpenSSH, RSA, EC, encrypted, PGP private ("... PRIVATE KEY BLOCK-----")
# and PGP secret ("... SECRET KEY BLOCK-----" — the real armor label for an exported GnuPG secret key).
_KEY_BEGIN = r"-----BEGIN [A-Z ]*(?:PRIVATE|SECRET) KEY(?: BLOCK)?-----"
_KEY_END = r"-----END [A-Z ]*(?:PRIVATE|SECRET) KEY(?: BLOCK)?-----"
TEXT_MASKS = (
    (  # to the END line, or to the end of the text when a clipped or malformed block never closes
        re.compile(_KEY_BEGIN + r".*?(?:" + _KEY_END + r"|\Z)", re.DOTALL),
        "[redacted private key]",
    ),
    (
        re.compile(_PW_COMMAND + _QUOTED),
        r"\1\2[redacted]\2",
    ),
    (re.compile(r"(?i)(" + _KEYWORD + r")" + _QUOTED), r"\1\2[redacted]\2"),
    (  # a quote that opens and never closes on the line: mask to the end of the line
        re.compile(
            r"(?i)(" + _KEYWORD + r")([\"'])(?!\2|<%|\$\{?[A-Za-z_]|\[redacted)[^\n]*\S"
        ),
        r"\1\2[redacted]",
    ),
    (
        re.compile(r"(?i)(\bcurl\b[^\n]*?\s(?:-u|--user)[ =]+)" + _QUOTED),
        r"\1\2[redacted]\2",
    ),
    (
        re.compile(rf"{_PW_COMMAND}(?!--){_NOT_REF}(\S+)"),
        r"\1[redacted]",
    ),
    (
        re.compile(rf"(?i)({_KEYWORD}[\"']?){_NOT_REF}([^\s\"'<]+)"),
        r"\1[redacted]",
    ),
    (re.compile(_OPTION + _QUOTED), r"\1\2[redacted]\2"),
    (re.compile(rf"{_OPTION}(?!-){_NOT_REF}(\S+)"), r"\1[redacted]"),
    (
        re.compile(rf"(?i)(\bcurl\b[^\n]*?\s(?:-u|--user)[ =]+){_NOT_REF}(\S+)"),
        r"\1[redacted]",
    ),
    # `echo root:secret | chpasswd` and `printf 'root:secret\n' | chpasswd`: mask what follows the colon
    (
        re.compile(
            rf"((?<![\w.:-])[A-Za-z0-9_.-]++:){_NOT_REF}([^\s\"'|\\<>&;]++){_PIPED_TO.format('chpasswd')}"
        ),
        r"\1[redacted]",
    ),
    # `chpasswd <<< root:secret` and a here-document of user:password lines
    (
        re.compile(
            rf"(?i)(\bchpasswd\b[ \t]*<<<[ \t]*[\"']?[A-Za-z0-9_.-]+:){_NOT_REF}([^\s\"']+)"
        ),
        r"\1[redacted]",
    ),
    (
        re.compile(
            r"(\bchpasswd\b[^\n]*<<-?[ \t]*[\"']?(\w+)[\"']?[ \t]*\n)((?:[^\n]*\n){0,50}?)([ \t]*\2[ \t]*(?:\n|\Z))",
        ),
        r"\1[redacted]\n\4",
    ),
    # `echo secret | passwd --stdin root`
    (
        re.compile(
            rf"(?i)(\b(?:echo|printf)\b[ \t]+(?:-\w+[ \t]+)*[\"']?){_NOT_REF}([^\s\"'|\\]+)"
            rf"(?=(?:\\n)?[\"']?[ \t]*\|[ \t]*passwd\b[^\n]*--stdin)"
        ),
        r"\1[redacted]",
    ),
    # a password given with a short option: sshpass -p, ipmitool -P, useradd/usermod -p,
    # mysql -pSECRET, ldap tools -w
    (
        re.compile(r"(?i)(\bsshpass\b[^\n|]*?[ \t]-p[ \t]*)" + _QUOTED),
        r"\1\2[redacted]\2",
    ),
    (
        re.compile(rf"(?i)(\bsshpass\b[^\n|]*?[ \t]-p[ \t]*)(?!-){_NOT_REF}(\S+)"),
        r"\1[redacted]",
    ),
    # ipmitool -P PASSWORD (uppercase -P only; lowercase -p is a port number)
    (
        re.compile(r"((?i:\bipmitool\b)[^\n|]{0,200}?[ \t]-P[ \t]+)" + _QUOTED),
        r"\1\2[redacted]\2",
    ),
    (
        re.compile(
            rf"((?i:\bipmitool\b)[^\n|]{{0,200}}?[ \t]-P[ \t]+)(?!-){_NOT_REF}(\S+)"
        ),
        r"\1[redacted]",
    ),
    (
        re.compile(
            r"(?i)(\b(?:useradd|usermod)\b[^\n|]{0,200}?[ \t]-p[ \t]*)" + _QUOTED
        ),
        r"\1\2[redacted]\2",
    ),
    (
        re.compile(
            rf"(?i)(\b(?:useradd|usermod)\b[^\n|]{{0,200}}?[ \t]-p[ \t]*)(?!-){_NOT_REF}(\S+)"
        ),
        r"\1[redacted]",
    ),
    (
        re.compile(rf"(?i)(\bmysql\w*\b[^\n|]*?[ \t]-p){_NOT_REF}([^\s-]\S*)"),
        r"\1[redacted]",
    ),
    (
        re.compile(r"(?i)(\bldap\w*\b[^\n|]*?[ \t]-w[ \t]+)" + _QUOTED),
        r"\1\2[redacted]\2",
    ),
    (
        re.compile(rf"(?i)(\bldap\w*\b[^\n|]*?[ \t]-w[ \t]+)(?!-){_NOT_REF}(\S+)"),
        r"\1[redacted]",
    ),
    # Debian preseed: `d-i passwd/root-password password SECRET` (the debconf type is "password")
    (
        re.compile(
            rf"(?im)(\bd-i[ \t]+\S+[ \t]+password[ \t]+){_NOT_REF}(\S.*?)[ \t]*$"
        ),
        r"\1[redacted]",
    ),
    # cloud-init chpasswd: `list: "root:secret"` and a block of user:password lines under `list: |`
    (
        re.compile(rf"(?i)(\blist:[ \t]*[\"'][A-Za-z0-9_.-]+:){_NOT_REF}([^\"']+)"),
        r"\1[redacted]",
    ),
    (
        re.compile(
            r"(?i)(\bchpasswd:[^\n]*\n(?:[ \t]+[^\n]*\n){0,3}?[ \t]+list:[ \t]*[|>][-+]?[ \t]*\n)"
            r"((?:[ \t]+[A-Za-z0-9_.-]+:\S+[ \t]*(?:\n|\Z))+)"
        ),
        r"\1[redacted]\n",
    ),
    # XML elements named for a password: AutoYaST <user_password>, Windows <Password><Value>
    (
        re.compile(
            rf"(?i)(<[\w.-]*(?:{_WORDS})s?>\s*(?:<Value>\s*)?)(?!\s*<){_NOT_REF}([^<\s][^<]*?)(\s*</)"
        ),
        r"\1[redacted]\3",
    ),
    (
        re.compile(
            rf"(?i)(Authorization:[ \t]*(?:Basic|Bearer|Token)?[ \t]*){_NOT_REF}([A-Za-z0-9+/=._~-]{{8,}})"
        ),
        r"\1[redacted]",
    ),
    (re.compile(r"(://[^/\s:@<]+:)([^/\s@<]+)(@)"), r"\1[redacted]\3"),
    # a URL password that itself contains "/" (but "host:8080/path" is a port, not a password)
    (
        re.compile(
            r"(://[^/\s:@<]{1,100}:)(?!\d+[/?#])(?=[^\s<@]{0,200}/)([^\s<@]{1,200})(@)"
        ),
        r"\1[redacted]\3",
    ),
    # token shapes that are secrets wherever they appear: GitHub, AWS access key id, Slack, a JWT
    (
        re.compile(
            r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[0-9A-Z]{16}"
            r"|xox[baprs]-[A-Za-z0-9-]{10,}|eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,})"
        ),
        "[redacted token]",
    ),
    (
        # crypt(3) hashes: MD5/SHA-256/SHA-512 (with or without rounds=N), yescrypt, bcrypt and scrypt
        re.compile(
            r"\$(?:[156]\$(?:rounds=\d+\$)?[./A-Za-z0-9]{1,16}\$[./A-Za-z0-9]{20,}"
            r"|g?y\$[./A-Za-z0-9]+\$[./A-Za-z0-9]{1,64}\$[./A-Za-z0-9]{20,}"
            r"|2[abxy]?\$\d{2}\$[./A-Za-z0-9]{50,}"
            r"|7\$[./A-Za-z0-9]+\$[./A-Za-z0-9]{20,})"
        ),
        "[redacted hash]",
    ),
    (  # LDAP {SSHA}... and GRUB grub.pbkdf2.sha512.N...
        re.compile(
            r"\{(?:S?SHA\d*|SMD5|MD5|CRYPT|PBKDF2[-\w]*|ARGON2\w*)\}[A-Za-z0-9+/=]{8,}"
            r"|\bgrub\.pbkdf2\.sha\d+\.\d+\.[0-9A-Fa-f.]{20,}"
        ),
        "[redacted hash]",
    ),
)


class Fail(Exception):
    """An error for the user (never contains the token)."""


class NotFound(Fail):
    """HTTP 404, kept apart so a command can try the older API name."""


# --- Masking --------------------------------------------------------------------------------------
def mask_text(text: str) -> tuple[str, int]:
    """Mask secret-looking values in free text. Returns (text, number of masks applied)."""
    total = 0
    for pattern, replacement in TEXT_MASKS:
        text, count = pattern.subn(replacement, text)
        total += count
    return text, total


def redact_json(value):
    """Last line of defence: a value under a secret-looking key, or marked hidden, is never printed."""
    if isinstance(value, dict):
        hidden = (
            value.get("hidden_value") is True or value.get("hidden_value?") is True
        )  # 6.19 names the flag hidden_value?
        result = {}
        for key, item in value.items():
            if (
                isinstance(key, str)
                and (SENSITIVE_KEY.search(key) or (hidden and key == "value"))
                and item not in (None, "", False)
            ):
                result[key] = "[redacted]"
            else:
                result[key] = redact_json(item)
        return result
    if isinstance(value, list):
        return [redact_json(item) for item in value]
    return value


# --- Site data, token and request -----------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Site:
    url: str  # the gateway host for Satellite; the token is sent nowhere else
    role: str
    scope: str
    helper: str
    token_file: Path
    timezone: (
        str  # the time zone Satellite reads times in (search terms such as started_at)
    )
    org: str | None = (
        None  # default organisation, when the read-only user sees more than one
    )


def _site_path(site_file: Path | None) -> Path:
    path = (
        site_file
        if site_file is not None
        else Path(__file__).resolve().parent.parent.parent / "_site" / "nsls2.env"
    )
    if path.is_file():
        return path
    raise Fail(
        "The site file nsls2.env is missing: the site data for these skills is not deployed here. Ask an administrator; "
        "do not guess hosts."
    )


def load_site(
    env: dict[str, str],
    site_file: Path | None = None,
    allow_loopback: bool = False,
) -> Site:
    """Read the site file as data (never run it); every value must match a strict pattern.

    `site_file` and `allow_loopback` exist for the tests, which need a fake server on 127.0.0.1. The command line
    never sets them, and nothing in the environment can: the site file is the one beside the skills, and the token
    goes only to an https host under the site domain.
    """
    path = _site_path(site_file)
    try:
        lines = path.read_text().splitlines()
    except (OSError, UnicodeError):
        raise Fail(f"Cannot read the site file {path}; refusing to run.") from None
    values: dict[str, str] = {}
    for line in lines:
        if not line or line.startswith("#"):
            continue
        found = SITE_LINE.match(line)
        if not found:
            raise Fail(f"Malformed line in {path}; refusing to run.")
        values[found.group(1)] = found.group(2).strip()

    def get(key: str, pattern: re.Pattern | None, optional: bool = False) -> str | None:
        value = values.get(key)
        if value is None:
            if optional:
                return None
            raise Fail(f"{key} is not set in {path}.")
        if pattern is not None and not pattern.match(value):
            raise Fail(f"{key} in {path} has an unexpected value; refusing to run.")
        return value

    url = (get("SATELLITE_API_URL", None) or "").rstrip("/")
    if not (SITE_URL_RE.match(url) or (allow_loopback and LOOPBACK.match(url))):
        raise Fail(
            f"SATELLITE_API_URL in {path} has an unexpected value; refusing to run."
        )
    subpath = get("OBS_TOKEN_SUBPATH", SITE_SUBPATH_RE) or ""
    if ".." in subpath:
        raise Fail(
            f"OBS_TOKEN_SUBPATH in {path} has an unexpected value; refusing to run."
        )
    runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    creds = Path(env.get("N2SN_CREDS_DIR") or Path(runtime) / "nsls2" / "creds")
    timezone = get("SATELLITE_TIMEZONE", SITE_TZ_RE) or ""
    try:
        zoneinfo.ZoneInfo(timezone)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError):
        raise Fail(
            f"SATELLITE_TIMEZONE in {path} is not a known time zone; refusing to run."
        ) from None
    return Site(
        url=url,
        role=get("SATELLITE_API_ROLE", SITE_NAME_RE) or "",
        scope=get("OBS_SCOPE", SITE_NAME_RE) or "",
        helper=get("OBS_TOKEN_HELPER", SITE_NAME_RE) or "",
        token_file=creds / subpath,
        timezone=timezone,
        org=get("SATELLITE_ORG", NAME_RE, optional=True),
    )


def jwt_expiry(token: str) -> float | None:
    """The `exp` claim of a token, read without checking the signature (HAProxy checks it)."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(
            base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        )
        if not isinstance(claims, dict):  # null, a list, a string, a number
            return None
        exp = claims.get("exp")
        return (
            float(exp)
            if isinstance(exp, (int, float)) and not isinstance(exp, bool)
            else None
        )
    except (IndexError, ValueError, TypeError, UnicodeError):
        return None


def load_token(site: Site, sleep=time.sleep) -> tuple[str, float]:
    """The Entra access token from the mounted file, and when it expires. Never printed."""

    def read() -> str | None:
        path = site.token_file
        try:
            if path.is_symlink() or not path.is_file():
                return None
            text = "".join(path.read_text().split())
        except (OSError, UnicodeError):  # unreadable here, or not text
            return None
        return text if JWT_RE.match(text) else None

    token = read()
    if token is None:
        sleep(
            0.2
        )  # the host-side refresh rewrites the file in place; it may have been mid-write
        token = read()
    ask = f"Ask the user to run {site.helper} on the host (do not try to sign in yourself)."
    if token is None:
        try:
            missing = not site.token_file.exists() or not site.token_file.stat().st_size
        except OSError:
            missing = False  # there is something there that this user cannot look at
        raise Fail(
            f"Observability token {'missing' if missing else 'unreadable'}. {ask}"
        )
    expiry = jwt_expiry(token)
    if expiry is None:
        raise Fail(f"Observability token unreadable. {ask}")
    if time.time() + TOKEN_MARGIN > expiry:
        raise Fail(f"Observability token expired or about to expire. {ask}")
    return token, expiry


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


class Client:
    """A read-only Satellite client: GET requests to allow-listed paths, the token in a header only."""

    def __init__(
        self,
        site: Site,
        token: str,
        expiry: float = 0.0,
        env: dict[str, str] | None = None,
        sleep=time.sleep,
    ):
        self._auth = "Bearer " + token
        self._sleep, self.site, self.expiry, self.env = sleep, site, expiry, env or {}
        self._base = site.url
        self.requests = (
            0  # HTTP requests made, retries included: the cap is per command
        )
        self.waited = 0.0  # seconds spent waiting before retries, all calls together
        self.packages_path = "/katello/api/rpms"  # becomes /packages after a 404

    def _count_request(self) -> None:
        """Every HTTP attempt, a retry as much as a first try, counts toward the cap."""
        if self.requests >= MAX_REQUESTS:
            raise Fail(
                f"This command would need more than {MAX_REQUESTS} requests to Satellite (retries count). "
                "Ask a narrower question."
            )
        if self.requests:
            self._sleep(PAUSE)
        self.requests += 1

    def _may_wait(self, delay: float) -> bool:
        """Wait before a retry only while the command-wide budget lasts."""
        if self.waited + delay > RETRY_BUDGET:
            return False
        self.waited += delay
        self._sleep(delay)
        return True

    def get(self, path: str, params: dict | None = None) -> dict:
        if not any(pattern.match(path) for pattern in ALLOWED):
            raise Fail(
                f"refusing a request to a path that is not on the allow list: {path}"
            )
        query = urllib.parse.urlencode(
            {k: v for k, v in (params or {}).items() if v is not None},
            quote_via=urllib.parse.quote,
        )
        request = urllib.request.Request(
            f"{self._base}{path}" + (f"?{query}" if query else ""),
            headers={"Authorization": self._auth, "Accept": "application/json"},
            method="GET",
        )
        for attempt in range(3):
            self._count_request()
            try:
                with _opener.open(request, timeout=30) as response:
                    parsed = json.loads(response.read(8_388_608) or b"{}")
                    return parsed if isinstance(parsed, dict) else {"results": parsed}
            except urllib.error.HTTPError as err:
                try:
                    body = json.loads(err.read(1_048_576) or b"{}")
                except ValueError:
                    body = {}
                if (
                    err.code in RETRY_CODES
                    and attempt < 2
                    and self._may_wait(self._delay(err, 3 * (attempt + 1)))
                ):
                    continue
                raise self._explain(path, err.code, body) from None
            except (urllib.error.URLError, TimeoutError, OSError) as err:
                if attempt < 2 and self._may_wait(float(3 * (attempt + 1))):
                    continue
                reason = getattr(err, "reason", err)
                raise Fail(
                    f"Could not reach the Satellite API ({type(reason).__name__}). Check the network and the host name."
                ) from None
            except ValueError:
                raise Fail(
                    "The Satellite API sent something that is not JSON."
                ) from None
        raise Fail("The Satellite API did not answer.")

    @staticmethod
    def _delay(err: urllib.error.HTTPError, default: float) -> float:
        try:
            return float(min(30, max(0, int(err.headers.get("Retry-After", default)))))
        except (TypeError, ValueError):
            return float(default)

    def _explain(self, path: str, status: int, body: dict) -> Fail:
        site = self.site
        error = body.get("error")
        message = mask_text(
            str(
                (error.get("message") if isinstance(error, dict) else error)
                or body.get("displayMessage")
                or ""
            )
        )[0][:200]  # masked first, so a cut can never leave half a secret behind
        if (
            status == 401 and error == "invalid_token"
        ):  # HAProxy: the Entra token is not accepted
            return Fail(
                f"Token rejected (invalid or expired). Ask the user to run {site.helper} on the host (do not try to sign in yourself)."
            )
        if (
            status == 401
        ):  # Satellite: the credential HAProxy holds for the read-only user was refused
            return Fail(
                "Satellite refused the credential that the API uses for its read-only user (401): its personal access token has "
                "probably expired. Refreshing your own token will not help. Tell the user; the Satellite administrators renew it "
                '(site notes nsls2.md, section "Red Hat Satellite").'
            )
        if (
            status == 403 and error == "insufficient_scope"
        ):  # HAProxy: the token has no usable scope
            return Fail(
                f"Access denied: the token lacks the {site.scope} scope. Ask the user to run {site.helper} on the host."
            )
        if (
            status == 403 and error == "forbidden"
        ):  # HAProxy: the account has no Satellite role
            return Fail(
                f"Access denied: your account lacks the {site.role} role. Ask an administrator; retrying will not help."
            )
        if (
            status == 403
        ):  # Satellite itself: the read-only user's role does not cover the object
            return Fail(
                f"Satellite denied this request (403): its read-only user's role does not cover it. {message} "
                "Report it to the user; retrying will not help."
            )
        if 300 <= status < 400:
            return Fail(
                f"The Satellite API redirected the request ({status}); redirects are not followed. Check SATELLITE_API_URL in the site file."
            )
        if status == 404:
            return NotFound(
                f"Not found: {path.split('?')[0]}. Check the name; some objects exist only in another organisation."
            )
        if status == 429:
            return Fail(
                "Satellite API rate limit; wait a minute and ask for fewer items."
            )
        return Fail(f"Satellite error {status}: {message}")


# --- Argument checks and output shaping ------------------------------------------------------------
def valid(value: str, pattern: re.Pattern, label: str) -> str:
    if not pattern.match(value):
        raise Fail(f"invalid {label}")
    return value


def capped(value: int | None, maximum: int, default: int) -> int:
    chosen = default if value is None else value
    if chosen < 1:
        raise Fail("the number must be at least 1")
    return min(chosen, maximum)


def clip(text: str | None, limit: int, full: bool = False) -> str:
    text = text or ""
    return (
        text
        if len(text) <= (BODY_LIMIT_FULL if full else limit)
        else text[: BODY_LIMIT_FULL if full else limit] + " [...]"
    )


def text_of(value):
    """A string from Satellite with secret-looking parts masked; anything else unchanged.

    Descriptions, task inputs and names are typed by people, so every string that is copied into the output goes through
    the same text masking as a template body, not only the fields that are known to be secret.
    """
    return mask_text(value)[0] if isinstance(value, str) else value


def scalars(item: dict | None, keys: tuple[str, ...]) -> dict:
    item = item or {}
    return {
        key: text_of(item[key])
        for key in keys
        if key in item
        and (item[key] is None or isinstance(item[key], (str, int, float, bool)))
    }


def name_of(item) -> str | None:
    return text_of(item.get("name")) if isinstance(item, dict) else None


def names(items) -> list[str]:
    return [n for n in (name_of(i) for i in (items or [])) if n]


def results(body: dict) -> list[dict]:
    value = body.get("results", [])
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def to_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def envelope(body: dict, shape, page: int, per_page: int) -> dict:
    """The reply shape of every list command: counts, the page asked for, the items and the next page."""
    items = results(body)
    subtotal = to_int(body.get("subtotal"), len(items))
    return {
        "total": to_int(body.get("total"), subtotal),
        "matching": subtotal,
        "page": page,
        "per_page": per_page,
        "items": [shape(i) for i in items],
        "next_page": page + 1 if page * per_page < subtotal else None,
    }


def _digit(c: str) -> bool:
    return c in "0123456789"


def _alpha(c: str) -> bool:
    return c.isascii() and c.isalpha()


def rpmvercmp(a: str, b: str) -> int:
    """Compare two RPM version or release strings like rpm does: -1, 0 or 1 (a port of rpmvercmp)."""
    if a == b:
        return 0
    i = j = 0
    while i < len(a) or j < len(b):
        while i < len(a) and not (_digit(a[i]) or _alpha(a[i]) or a[i] in "~^"):
            i += 1
        while j < len(b) and not (_digit(b[j]) or _alpha(b[j]) or b[j] in "~^"):
            j += 1
        ca = a[i] if i < len(a) else ""
        cb = b[j] if j < len(b) else ""
        if ca == "~" or cb == "~":  # a tilde sorts before everything, even the end
            if ca != "~":
                return 1
            if cb != "~":
                return -1
            i += 1
            j += 1
            continue
        if ca == "^" or cb == "^":  # a caret sorts after the end but before the rest
            if not ca:
                return -1
            if not cb:
                return 1
            if ca != "^":
                return 1
            if cb != "^":
                return -1
            i += 1
            j += 1
            continue
        if not (ca and cb):
            break
        numeric = _digit(ca)
        kind = _digit if numeric else _alpha
        end_a, end_b = i, j
        while end_a < len(a) and kind(a[end_a]):
            end_a += 1
        while end_b < len(b) and kind(b[end_b]):
            end_b += 1
        seg_a, seg_b = a[i:end_a], b[j:end_b]
        if not seg_a:
            return -1
        if (
            not seg_b
        ):  # different kinds: a numeric segment is newer than an alphabetic one
            return 1 if numeric else -1
        if numeric:
            seg_a, seg_b = seg_a.lstrip("0"), seg_b.lstrip("0")
            if len(seg_a) != len(seg_b):
                return 1 if len(seg_a) > len(seg_b) else -1
        if seg_a != seg_b:
            return 1 if seg_a > seg_b else -1
        i, j = end_a, end_b
    if i >= len(a) and j >= len(b):
        return 0
    return 1 if i < len(a) else -1


def _epoch(package: dict) -> int:
    try:
        return int(package.get("epoch") or 0)
    except (TypeError, ValueError):
        return 0


def package_order(x: dict, y: dict) -> int:
    """Epoch, then version, then release, as RPM orders them (not the order of the name strings)."""
    if _epoch(x) != _epoch(y):
        return 1 if _epoch(x) > _epoch(y) else -1
    return rpmvercmp(
        str(x.get("version") or ""), str(y.get("version") or "")
    ) or rpmvercmp(str(x.get("release") or ""), str(y.get("release") or ""))


def paged(
    client: Client, path: str, params: dict, shape, args, default: int = 20
) -> dict:
    per_page = capped(getattr(args, "limit", None), MAX_PER_PAGE, default)
    page = capped(getattr(args, "page", None), 10000, 1)
    body = client.get(path, {**params, "per_page": per_page, "page": page})
    return envelope(body, shape, page, per_page)


def resolve(
    client: Client,
    path: str,
    params: dict,
    wanted: str,
    key: str = "name",
    label: str = "object",
) -> int:
    """A numeric id, or the id of the one object whose `key` equals `wanted`."""
    if ID_RE.match(wanted):
        return int(wanted)
    valid(wanted, NAME_RE, f"{label} name")
    body = client.get(path, {**params, "search": f'{key} = "{wanted}"', "per_page": 10})
    hits = [
        r
        for r in results(body)
        if r.get(key) == wanted and ID_RE.match(str(r.get("id", "")))
    ]
    if len(hits) != 1:
        raise Fail(
            f"no {label} named {wanted!r}"
            if not hits
            else f"{len(hits)} {label} objects are named {wanted!r}; use the id"
        )
    return int(hits[0]["id"])


def org_id(client: Client, args) -> int:
    """The organisation to query: --org, else the site default; never the environment."""
    reference = getattr(args, "org", None) or client.site.org
    if reference and ID_RE.match(reference):
        return int(reference)
    orgs = results(client.get("/api/organizations", {"per_page": 50}))
    if reference:
        wanted = reference.lower()
        hits = {
            int(org["id"])
            for org in orgs
            if wanted
            in {str(org.get("name", "")).lower(), str(org.get("title", "")).lower()}
        }
        if len(hits) == 1:
            return hits.pop()
        if hits:  # a name that is also another organisation's title: do not guess
            raise Fail(
                f"organisation {reference!r} matches several organisations (ids {', '.join(map(str, sorted(hits)))}); "
                "pass the id with --org"
            )
        raise Fail(
            f"organisation {reference!r} not visible to this user; visible: {', '.join(names(orgs)) or 'none'}"
        )
    if len(orgs) == 1:
        return int(orgs[0]["id"])
    raise Fail(
        f"this user sees {len(orgs)} organisations ({', '.join(names(orgs)) or 'none'}); pass --org NAME_OR_ID"
    )


def host_path(fqdn: str) -> str:
    return f"/api/hosts/{valid(fqdn, FQDN_RE, 'host name')}"


def content_pair(facet: dict) -> tuple[dict, dict]:
    """The content view and lifecycle environment of a host (Satellite 6.19 nests them; older versions flatten them)."""
    view, env = facet.get("content_view"), facet.get("lifecycle_environment")
    if not (isinstance(view, dict) and isinstance(env, dict)):
        pairs = facet.get("content_view_environments")
        first = (
            pairs[0]
            if isinstance(pairs, list) and pairs and isinstance(pairs[0], dict)
            else {}
        )
        view, env = first.get("content_view"), first.get("lifecycle_environment")
    if not (isinstance(view, dict) and isinstance(env, dict)):
        view = {
            "id": facet.get("content_view_id"),
            "name": facet.get("content_view_name"),
        }
        env = {
            "id": facet.get("lifecycle_environment_id"),
            "name": facet.get("lifecycle_environment_name"),
        }
    return view, env


def content_pairs(facet: dict) -> list[dict]:
    """Every content view and lifecycle environment pair of a host, as {label, view, env}.

    Satellite 6.19 lets a host have several (`content_view_environments`); the nested `content_view` and
    `lifecycle_environment` are only the first. Older versions flatten a single pair.
    """
    pairs = []
    listed = facet.get("content_view_environments")
    for item in listed if isinstance(listed, list) else []:
        if (
            isinstance(item, dict)
            and isinstance(item.get("content_view"), dict)
            and isinstance(item.get("lifecycle_environment"), dict)
        ):
            pairs.append(
                {
                    "label": item.get("label"),
                    "view": item["content_view"],
                    "env": item["lifecycle_environment"],
                }
            )
    if not pairs:
        view, env = content_pair(facet)
        pairs.append({"label": None, "view": view, "env": env})
    pairs = [p for p in pairs if p["view"].get("id") and p["env"].get("id")]
    for pair in pairs:
        pair["label"] = pair["label"] or "{}/{}".format(
            pair["env"].get("name"), pair["view"].get("name")
        )
        pair["version_id"] = pair["view"].get("content_view_version_id")
        pair["version"] = pair["view"].get("content_view_version")
    if len(pairs) == 1 and not pairs[0]["version_id"]:
        pairs[0]["version_id"] = facet.get("content_view_version_id")
        pairs[0]["version"] = facet.get("content_view_version")
    return pairs


def select_pairs(host: dict, args) -> list[dict]:
    """The pairs a command reads: all of them, up to MAX_PAIRS, or the one named with --pair.

    A host with more pairs than that is refused rather than answered in part, because a partial list of repositories
    or packages looks like the whole of what the host is offered.
    """
    pairs = content_pairs(host.get("content_facet_attributes") or {})
    if not pairs:
        raise Fail(
            "this host has no content view and lifecycle environment recorded (not registered for content?)"
        )
    labels = ", ".join(p["label"] for p in pairs)
    wanted = getattr(args, "pair", None)
    if wanted:
        chosen = [p for p in pairs if p["label"] == wanted]
        if not chosen:
            raise Fail(
                f"this host has no content view environment {wanted!r}; it has: {labels}"
            )
        return chosen
    if len(pairs) > MAX_PAIRS:
        raise Fail(
            f"this host has {len(pairs)} content view environments ({labels}), more than one command reads "
            f"({MAX_PAIRS}); pass --pair LABEL to read one of them"
        )
    return pairs


# --- Shapes ---------------------------------------------------------------------------------------
def shape_host(host: dict) -> dict:
    facet = host.get("content_facet_attributes") or {}
    counts = facet.get("errata_counts")
    view, env = content_pair(facet)
    pairs = facet.get("content_view_environments")
    return {
        **scalars(
            host,
            (
                "id",
                "name",
                "ip",
                "build",
                "managed",
                "enabled",
                "last_report",
                "global_status_label",
                "build_status_label",
                "organization_id",
                "organization_name",
                "location_name",
                "operatingsystem_name",
                "architecture_name",
                "hostgroup_name",
                "hostgroup_title",
                "provision_method",
                "created_at",
                "updated_at",
            ),
        ),
        "content": {
            "content_view": scalars(view, ("id", "name")) or None,
            "lifecycle_environment": scalars(env, ("id", "name")) or None,
            **scalars(
                facet,
                (
                    "content_view_version",
                    "content_view_version_id",
                    "content_view_version_latest",
                ),
            ),
            **(
                {
                    "content_view_environments": [
                        p.get("label") for p in pairs if isinstance(p, dict)
                    ]
                }
                if isinstance(pairs, list) and len(pairs) > 1
                else {}
            ),
            **scalars(
                facet,
                (
                    "content_source_name",
                    "kickstart_repository_id",
                    "kickstart_repository_name",
                    "applicable_package_count",
                    "upgradable_package_count",
                ),
            ),
            **(
                {
                    "errata_counts": {
                        k: v for k, v in counts.items() if isinstance(v, int)
                    }
                }
                if isinstance(counts, dict)
                else {}
            ),
        },
        "subscription": scalars(
            host.get("subscription_facet_attributes"),
            (
                "registered_at",
                "last_checkin",
                "release_version",
                "autoheal",
                "service_level",
            ),
        ),
    }


def mask_url(url: str | None) -> str | None:
    return mask_text(url)[0] if url else url


def shape_repo(repo: dict) -> dict:
    last = repo.get("last_sync") if isinstance(repo.get("last_sync"), dict) else {}
    return {
        **scalars(
            repo,
            (
                "id",
                "name",
                "label",
                "content_type",
                "arch",
                "minor",
                "major",
                "download_policy",
                "mirroring_policy",
                "checksum_type",
                "distribution_version",
                "distribution_arch",
                "distribution_family",
                "distribution_name",
                "enabled",
            ),
        ),
        "product": name_of(repo.get("product")),
        "gpg_key": name_of(repo.get("gpg_key")),
        "url": mask_url(repo.get("url")),
        "last_sync": scalars(last, ("state", "result", "started_at", "ended_at"))
        or None,
    }


def shape_hostgroup(group: dict) -> dict:
    return scalars(
        group,
        (
            "id",
            "name",
            "title",
            "operatingsystem_name",
            "architecture_name",
            "medium_name",
            "ptable_name",
            "domain_name",
            "subnet_name",
            "pxe_loader",
            "content_view_name",
            "lifecycle_environment_name",
            "content_source_name",
            "kickstart_repository_id",
            "kickstart_repository_name",
            "updated_at",
        ),
    )


def shape_param(param: dict) -> dict:
    name = str(param.get("name", ""))
    hidden = (
        param.get("hidden_value") is True
        or param.get("hidden_value?") is True
        or bool(SENSITIVE_KEY.search(name))
    )
    value = (
        "[redacted]" if hidden else clip(mask_text(str(param.get("value", "")))[0], 200)
    )
    return {"name": name, "value": value, "hidden": hidden}


def shape_template(template: dict) -> dict:
    return {
        **scalars(
            template,
            (
                "id",
                "name",
                "snippet",
                "locked",
                "default",
                "template_kind_name",
                "updated_at",
            ),
        ),
        "kind": template.get("template_kind_name"),
    }


def shape_task(task: dict) -> dict:
    humanized = task.get("humanized") if isinstance(task.get("humanized"), dict) else {}
    return {
        **scalars(
            task,
            (
                "id",
                "label",
                "state",
                "result",
                "started_at",
                "ended_at",
                "action",
                "username",
            ),
        ),
        # masked first: a cut at 200 characters could remove the "@" that identifies a URL credential
        "summary": clip(
            mask_text(
                " ".join(
                    str(humanized.get(k) or "") for k in ("action", "input")
                ).strip()
            )[0],
            200,
        ),
    }


# --- Commands -------------------------------------------------------------------------------------
def cmd_status(client: Client, args) -> dict:
    body = client.get("/api/status")
    orgs = results(client.get("/api/organizations", {"per_page": 10}))
    expires = (
        dt.datetime.fromtimestamp(client.expiry, dt.UTC).strftime(
            "%Y-%m-%d %H:%M:%S UTC"
        )
        if client.expiry
        else None
    )
    return {
        **scalars(
            body, ("satellite_version", "version", "api_version", "result", "status")
        ),
        "api": client.site.url,
        "valid_until": expires,
        "organizations_visible": names(orgs),
        "default_organization": client.site.org,
        "requests_made": client.requests,
        "note": "a 200 here proves the token and its role work; the Satellite user behind the API is read-only because of its "
        "Viewer role",
    }


def cmd_host(client: Client, args) -> dict:
    return shape_host(client.get(host_path(args.fqdn)))


def cmd_host_repos(client: Client, args) -> dict:
    host = client.get(host_path(args.fqdn))
    groups = []
    for pair in select_pairs(host, args):
        result = paged(
            client,
            "/katello/api/repositories",
            {
                "organization_id": host.get("organization_id"),
                "content_view_id": pair["view"].get("id"),
                "environment_id": pair["env"].get("id"),
            },
            shape_repo,
            args,
            50,
        )
        groups.append(
            {
                "content_view_environment": pair["label"],
                "content_view": pair["view"].get("name"),
                "lifecycle_environment": pair["env"].get("name"),
                **result,
            }
        )
    if len(groups) == 1:  # the usual host: one flat reply
        groups[0].pop("content_view_environment")
        return {"host": host.get("name"), **groups[0]}
    return {"host": host.get("name"), "content_view_environments": groups}


def _rpms(client: Client, params: dict) -> dict:
    """Package list, with the name this Satellite version uses (remembered after the first 404)."""
    try:
        return client.get(client.packages_path, params)
    except NotFound:
        if client.packages_path == "/katello/api/packages":
            raise
        client.packages_path = "/katello/api/packages"
        return client.get(client.packages_path, params)


def shape_package(package: dict) -> dict:
    return scalars(
        package,
        (
            "id",
            "nvra",
            "name",
            "epoch",
            "version",
            "release",
            "arch",
            "filename",
            "summary",
        ),
    )


def cmd_installable(client: Client, args) -> dict:
    package = valid(
        args.package, re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,99}$"), "package name"
    )
    search = f'name = "{package}"' + (
        f' and version = "{valid(args.version, re.compile(r"^[A-Za-z0-9._+~^-]{1,40}$"), "version")}"'
        if args.version
        else ""
    )
    host = client.get(host_path(args.fqdn))
    per_page = capped(args.limit, MAX_PER_PAGE, 20)
    page = capped(args.page, 10000, 1)
    groups = []
    pairs = select_pairs(host, args)
    for pair in pairs:
        if not pair["version_id"]:
            raise Fail(
                f"Satellite does not say which content view version {pair['label']} is on, so the "
                "packages it offers cannot be listed (without it the list would cover every version)"
            )
    for pair in pairs:
        # /katello/api/rpms ignores content_view_id, and environment_id only narrows the Library
        body = _rpms(
            client,
            {
                "organization_id": host.get("organization_id"),
                "content_view_version_id": pair["version_id"],
                "search": search,
                "per_page": per_page,
                "page": page,
            },
        )
        result = envelope(body, shape_package, page, per_page)
        result["items"].sort(key=functools.cmp_to_key(package_order), reverse=True)
        groups.append(
            {
                "content_view_environment": pair["label"],
                "content_view": pair["view"].get("name"),
                "content_view_version": pair["version"],
                "lifecycle_environment": pair["env"].get("name"),
                **result,
            }
        )
    out = {
        "host": host.get("name"),
        "package": package,
        "note": "what the host's content view and environment offer, not what is installed; "
        "items are sorted newest first within a page, and next_page continues in Satellite's order",
    }
    if len(groups) == 1:
        groups[0].pop("content_view_environment")
        return {**out, **groups[0]}
    return {**out, "content_view_environments": groups}


def cmd_errata(client: Client, args) -> dict:
    host = client.get(host_path(args.fqdn))
    host_id = str(host.get("id", ""))
    if not ID_RE.match(host_id):
        raise Fail("Satellite did not return an id for this host")
    params = {
        "host_id": host_id,
        "errata_restrict_applicable": "true",
        **({"search": f"type = {args.type}"} if args.type else {}),
    }
    result = paged(
        client,
        "/katello/api/errata",
        params,
        lambda e: scalars(
            e,
            (
                "errata_id",
                "type",
                "severity",
                "title",
                "issued",
                "updated",
                "reboot_suggested",
            ),
        ),
        args,
        20,
    )
    installable = client.get(
        "/katello/api/errata",
        {
            **params,
            "errata_restrict_installable": "true",
            "errata_restrict_applicable": None,
            "per_page": 1,
        },
    )
    result["items"].sort(key=lambda e: str(e.get("issued", "")), reverse=True)
    return {
        "host": host.get("name"),
        "installable_matching": to_int(installable.get("subtotal"), 0),
        **result,
        "note": "applicable errata; only the installable ones (installable_matching) are offered by the host's content view and "
        "environment",
    }


def cmd_content_views(client: Client, args) -> dict:
    def shape(view: dict) -> dict:
        return {
            **scalars(
                view,
                (
                    "id",
                    "name",
                    "label",
                    "composite",
                    "last_published",
                    "latest_version",
                    "version_count",
                ),
            ),
            "environments": names(view.get("environments")),
        }

    return paged(
        client,
        "/katello/api/content_views",
        {"organization_id": org_id(client, args), "nondefault": "true"},
        shape,
        args,
        50,
    )


def cmd_cv_versions(client: Client, args) -> dict:
    org = org_id(client, args)
    view = resolve(
        client,
        "/katello/api/content_views",
        {"organization_id": org},
        args.view,
        label="content view",
    )

    def shape(version: dict) -> dict:
        return {
            **scalars(
                version,
                ("id", "version", "major", "minor", "description", "created_at"),
            ),
            "environments": names(version.get("environments")),
        }

    return paged(
        client,
        "/katello/api/content_view_versions",
        {"content_view_id": view},
        shape,
        args,
        20,
    )


def cmd_lifecycle_envs(client: Client, args) -> dict:
    def shape(env: dict) -> dict:
        return {
            **scalars(env, ("id", "name", "label", "library", "description")),
            "prior": name_of(env.get("prior")),
        }

    return paged(
        client,
        "/katello/api/environments",
        {"organization_id": org_id(client, args)},
        shape,
        args,
        50,
    )


def cmd_repos(client: Client, args) -> dict:
    clauses = []
    if args.name:
        clauses.append(f'name ~ "{valid(args.name, NAME_RE, "name")}"')
    if args.product:
        clauses.append(f'product = "{valid(args.product, NAME_RE, "product")}"')
    params = {
        "organization_id": org_id(client, args),
        **({"search": " and ".join(clauses)} if clauses else {}),
    }
    return paged(client, "/katello/api/repositories", params, shape_repo, args, 20)


def cmd_repo(client: Client, args) -> dict:
    """One repository with its download policy (the list does not show it): on_demand lists packages that are fetched only
    when a host first asks for them, which fails when the upstream has removed them."""
    if not ID_RE.match(args.name):
        valid(args.name, NAME_RE, "repository name")  # before any request
    repo_id = resolve(
        client,
        "/katello/api/repositories",
        {"organization_id": org_id(client, args)},
        args.name,
        label="repository",
    )
    return shape_repo(client.get(f"/katello/api/repositories/{repo_id}"))


def cmd_kickstart_repos(client: Client, args) -> dict:
    return paged(
        client,
        "/katello/api/repositories",
        {"organization_id": org_id(client, args), "search": 'name ~ "Kickstart"'},
        shape_repo,
        args,
        50,
    )


def _credentials_base(client: Client, action):
    try:
        return action("/katello/api/content_credentials")
    except NotFound:
        return action("/katello/api/gpg_keys")


def cmd_content_credentials(client: Client, args) -> dict:
    org = org_id(client, args)
    return _credentials_base(
        client,
        lambda base: paged(
            client,
            base,
            {"organization_id": org},
            lambda c: scalars(
                c, ("id", "name", "content_type", "created_at", "updated_at")
            ),
            args,
            50,
        ),
    )


def cmd_content_credential(client: Client, args) -> dict:
    org = org_id(client, args)

    def fetch(base: str) -> dict:
        return client.get(
            f"{base}/{resolve(client, base, {'organization_id': org}, args.name, label='content credential')}"
        )

    item = _credentials_base(client, fetch)
    content = str(item.get("content") or "")
    out = {
        **scalars(item, ("id", "name", "content_type", "created_at", "updated_at")),
        "content_length": len(content),
        "content_sha256": hashlib.sha256(content.encode()).hexdigest()
        if content
        else None,
        "pgp_public_key_blocks": content.count("BEGIN PGP PUBLIC KEY BLOCK"),
    }
    if re.compile(_KEY_BEGIN, re.IGNORECASE | re.DOTALL).search(content):
        out["content"] = (
            "[withheld: contains a private or secret key; tell the Satellite admins]"
        )
    elif args.show_content:
        out["content"] = clip(mask_text(content)[0], 60000)
    return out


def cmd_hostgroups(client: Client, args) -> dict:
    return paged(client, "/api/hostgroups", {}, shape_hostgroup, args, 50)


def cmd_hostgroup(client: Client, args) -> dict:
    group_id = resolve(
        client, "/api/hostgroups", {}, args.name, key="title", label="host group"
    )
    group = client.get(f"/api/hostgroups/{group_id}")
    page = capped(args.page, 10000, 1)
    body = client.get(
        f"/api/hostgroups/{group_id}/parameters",
        {"per_page": MAX_PER_PAGE, "page": page},
    )
    params = envelope(body, shape_param, page, MAX_PER_PAGE)
    out = {
        **shape_hostgroup(group),
        "parameters": params["items"],
        "parameters_total": params["matching"],
        "parameters_page": page,
        "parameters_next_page": params["next_page"],
        "note": "parameter values are masked when the name looks secret or the parameter is hidden",
    }
    if params["next_page"]:
        out["note"] += (
            f"; this is page {page} of the {params['matching']} parameters: "
            "pass --page for the rest before concluding that a setting is absent"
        )
    return out


def cmd_os_templates(client: Client, args) -> dict:
    query = valid(args.name, NAME_RE, "operating system")
    systems = results(
        client.get(
            "/api/operatingsystems", {"search": f'title ~ "{query}"', "per_page": 10}
        )
    )
    exact = [s for s in systems if s.get("title") == query]
    systems = exact or systems
    if not systems:
        raise Fail(f"no operating system matches {query!r}")
    if len(systems) > 1:
        return {
            "candidates": [s.get("title") for s in systems],
            "note": "give a more specific name",
        }
    body = client.get(
        f"/api/operatingsystems/{int(systems[0]['id'])}/os_default_templates",
        {"per_page": MAX_PER_PAGE},
    )
    return {
        "operating_system": systems[0].get("title"),
        "templates": [
            {
                "kind": t.get("template_kind_name"),
                "template": t.get("provisioning_template_name"),
            }
            for t in results(body)
        ],
    }


def cmd_templates(client: Client, args) -> dict:
    clauses = []
    if args.kind:
        clauses.append(f'kind = "{valid(args.kind, NAME_RE, "kind")}"')
    if args.name:
        clauses.append(f'name ~ "{valid(args.name, NAME_RE, "name")}"')
    if not args.snippets:
        clauses.append("snippet = false")
    return paged(
        client,
        "/api/provisioning_templates",
        {"search": " and ".join(clauses)} if clauses else {},
        shape_template,
        args,
        50,
    )


def cmd_template(client: Client, args) -> dict:
    template_id = resolve(
        client, "/api/provisioning_templates", {}, args.name, label="template"
    )
    template = client.get(f"/api/provisioning_templates/{template_id}")
    body, masked = mask_text(str(template.get("template") or ""))
    clipped = clip(body, BODY_LIMIT, args.full)
    return {
        **shape_template(template),
        "body": clipped,
        "truncated": clipped != body,
        "masked_values": masked,
        "note": "secret-looking values are masked on a best-effort basis; ERB references are kept",
    }


def cmd_tasks(client: Client, args) -> dict:
    clauses = []
    if args.result:
        clauses.append(f"result = {args.result}")
    if args.state:
        clauses.append(f"state = {args.state}")
    since = args.since or DEFAULT_SINCE
    found = SINCE_RE.match(since)
    if not found:
        raise Fail("invalid --since (use hours or days like 6h or 2d)")
    span = (
        dt.timedelta(hours=int(found.group(1)))
        if found.group(2) == "h"
        else dt.timedelta(days=int(found.group(1)))
    )
    # Satellite reads the times in a search term in its own time zone, not UTC, and a bound on started_at also keeps out the
    # tasks that never started (they sort first and are never what is asked for).
    cutoff = (
        (dt.datetime.now(dt.UTC) - span)
        .astimezone(zoneinfo.ZoneInfo(client.site.timezone))
        .strftime("%Y-%m-%d %H:%M:%S")
    )
    clauses.append(f'started_at > "{cutoff}"')
    result = paged(
        client,
        "/foreman_tasks/api/tasks",
        {"order": "started_at DESC", "search": " and ".join(clauses)},
        shape_task,
        args,
        20,
    )
    result["note"] = (
        f"tasks started after {cutoff} ({client.site.timezone}), newest first; --since defaults to {DEFAULT_SINCE}; "
        "tasks that have not started are not listed"
    )
    return result


# --- Parser ---------------------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="satellite-read",
        description="Read-only access to Red Hat Satellite (JSON output).",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def add(
        name: str, handler, help_text: str, org: bool = False, paging: bool = False
    ) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help_text)
        sub.set_defaults(handler=handler)
        if org:
            sub.add_argument(
                "--org",
                help="organisation name or id (needed only when the user sees more than one)",
            )
        if paging:
            sub.add_argument(
                "--limit", type=int, help=f"items per page, up to {MAX_PER_PAGE}"
            )
            sub.add_argument("--page", type=int, help="page number from next_page")
        return sub

    add(
        "status",
        cmd_status,
        "check the token and its role, and show the Satellite version and visible organisations",
    )
    add(
        "host",
        cmd_host,
        "one host: OS, host group, content view, environment, release, last check-in, errata counts",
    ).add_argument("fqdn")
    sub = add(
        "host-repos",
        cmd_host_repos,
        "repositories a host's content view and environment offer, with their signing key",
        paging=True,
    )
    sub.add_argument("fqdn")
    sub.add_argument("--pair", help=PAIR_HELP)
    sub = add(
        "installable",
        cmd_installable,
        "versions of a package offered to a host",
        paging=True,
    )
    sub.add_argument("fqdn")
    sub.add_argument("package")
    sub.add_argument("--version")
    sub.add_argument("--pair", help=PAIR_HELP)
    sub = add("errata", cmd_errata, "applicable errata for a host", paging=True)
    sub.add_argument("fqdn")
    sub.add_argument("--type", choices=("security", "bugfix", "enhancement"))
    add(
        "content-views",
        cmd_content_views,
        "content views and where they are published",
        org=True,
        paging=True,
    )
    add(
        "cv-versions",
        cmd_cv_versions,
        "versions of one content view",
        org=True,
        paging=True,
    ).add_argument("view", help="name or id")
    add(
        "lifecycle-envs",
        cmd_lifecycle_envs,
        "lifecycle environments",
        org=True,
        paging=True,
    )
    sub = add(
        "repos",
        cmd_repos,
        "synced repositories with signing key and last sync",
        org=True,
        paging=True,
    )
    sub.add_argument("--name", help="part of the repository name")
    sub.add_argument("--product", help="exact product name")
    add(
        "repo",
        cmd_repo,
        "one repository with its download policy and mirroring policy",
        org=True,
    ).add_argument("name", help="name or id")
    add(
        "kickstart-repos",
        cmd_kickstart_repos,
        "synced kickstart trees",
        org=True,
        paging=True,
    )
    add(
        "content-credentials",
        cmd_content_credentials,
        "signing keys and certificates held in Satellite (names only)",
        org=True,
        paging=True,
    )
    sub = add(
        "content-credential",
        cmd_content_credential,
        "one content credential: PGP block count and checksum",
        org=True,
    )
    sub.add_argument("name", help="name or id")
    sub.add_argument(
        "--show-content", action="store_true", help="also print the public key text"
    )
    add(
        "hostgroups",
        cmd_hostgroups,
        "host groups with OS, content view and kickstart repository",
        paging=True,
    )
    sub = add(
        "hostgroup",
        cmd_hostgroup,
        "one host group with its parameters (secrets masked)",
    )
    sub.add_argument("name", help="title (for example base/services) or id")
    sub.add_argument(
        "--page", type=int, help="page of parameters, from parameters_next_page"
    )
    add(
        "os-templates",
        cmd_os_templates,
        "provisioning templates an operating system uses",
    ).add_argument("name", help="OS title, for example 'RedHat 10.1'")
    sub = add(
        "templates",
        cmd_templates,
        "provisioning templates (names, kinds); snippets only with --snippets",
        paging=True,
    )
    sub.add_argument("--kind", help="for example provision, finish, user_data")
    sub.add_argument("--name", help="part of the template name")
    sub.add_argument("--snippets", action="store_true", help="include snippets")
    sub = add(
        "template",
        cmd_template,
        "one template or snippet, with secret-looking values masked",
    )
    sub.add_argument("name", help="exact name or id")
    sub.add_argument(
        "--full",
        action="store_true",
        help=f"do not cut the body at {BODY_LIMIT} characters",
    )
    sub = add(
        "tasks",
        cmd_tasks,
        "recent tasks (syncs, publishes, promotions), newest first",
        paging=True,
    )
    sub.add_argument("--result", choices=("success", "error", "warning", "pending"))
    sub.add_argument(
        "--state", choices=("running", "stopped", "paused", "planned", "scheduled")
    )
    sub.add_argument(
        "--since", help=f"hours or days, for example 6h or 2d (default {DEFAULT_SINCE})"
    )
    return parser


def main(
    argv: list[str] | None = None,
    env: dict[str, str] | None = None,
    sleep=time.sleep,
    *,
    site_file: Path | None = None,
    allow_loopback: bool = False,
) -> int:
    """Run one command. `site_file` and `allow_loopback` are for the tests only; the command line never sets them."""
    args = build_parser().parse_args(argv)
    environment = dict(os.environ if env is None else env)
    try:
        site = load_site(environment, site_file, allow_loopback)
        token, expiry = load_token(site, sleep=sleep)
        client = Client(site, token, expiry, environment, sleep=sleep)
        print(
            json.dumps(
                redact_json(args.handler(client, args)), indent=2, ensure_ascii=False
            )
        )
    except Fail as err:
        print(f"satellite-read: {mask_text(str(err))[0]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
