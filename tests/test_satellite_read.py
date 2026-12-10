"""Unit tests for skills/satellite-read/scripts/satellite_read.py, against a fake Satellite API on 127.0.0.1.

No network and no real credentials; standard library only, so pre-commit runs them with:

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

import base64
import contextlib
import datetime as dt
import http.server
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import zoneinfo
from pathlib import Path
from typing import ClassVar
from unittest import mock

if not hasattr(dt, "UTC"):  # added in Python 3.11
    raise unittest.SkipTest(
        "satellite_read.py needs Python 3.11 or newer; "
        "run: uv run --python 3.12 python -m unittest discover -s tests"
    )

_SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "skills"
    / "satellite-read"
    / "scripts"
    / "satellite_read.py"
)
_spec = importlib.util.spec_from_file_location("satellite_read", _SCRIPT)
sr = importlib.util.module_from_spec(_spec)
sys.modules["satellite_read"] = sr  # dataclasses look their module up by name
_spec.loader.exec_module(sr)


def make_jwt(exp: float | None = None, **claims) -> str:
    def part(data: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    payload = {"exp": time.time() + 3600 if exp is None else exp, **claims}
    return f"{part({'alg': 'RS256', 'typ': 'JWT'})}.{part(payload)}.c2lnbmF0dXJlLXRlc3Q"


TOKEN = make_jwt(upn="someone@example.org")
HELPER = "token-helper.sh"
ORG = {"id": 1, "name": "NSLS-II", "title": "NSLS-II"}

# Built at run time: a literal key header in the test source makes gitleaks' private-key rule match across the
# following lines, up to the next key header, and an allowlisted fake value must lie inside that match to be skipped.
DASHES = "-" * 5
PRIVATE_KEY = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n-----END OPENSSH PRIVATE KEY-----"
TEMPLATE_BODY = "\n".join(
    [
        "rootpw --iscrypted <%= root_pass %>",
        "rootpw --iscrypted $6$saltsalt$" + "A" * 40,
        "curl -u admin:hunter2 https://example.org/x",
        'curl -H "Authorization: Bearer abcdef0123456789" https://example.org/y',
        "password=SuperSecret1",
        "password='alpha beta'",
        'secret: "gamma delta"',
        'curl -u "admin:pass word" https://example.org/z',
        "password=<%= @host.param('x') %>",
        "wget https://svc:topsecret@repo.example.org/file",
        PRIVATE_KEY,
        "dnf -y update redhat-release",
    ]
)

ROUTES: dict[str, object] = {}


class Handler(http.server.BaseHTTPRequestHandler):
    log: ClassVar[list[dict]] = []

    def log_message(self, *args):  # silence
        pass

    def _serve(self):
        path, _, query = self.path.partition("?")
        Handler.log.append(
            {
                "method": self.command,
                "path": path,
                "query": query,
                "auth": self.headers.get("Authorization"),
            }
        )
        route = ROUTES.get(path)
        if callable(route):
            route = route(query)
        if route is None:
            route = (404, {"error": {"message": "not found"}})
        if isinstance(route, list):  # a sequence of replies, one per request
            ROUTES[path] = route[1:] or route
            route = route[0]
        code, body = route if isinstance(route, tuple) else (200, route)
        headers = {}
        if isinstance(body, dict) and "_headers" in body:
            headers = body.pop("_headers")
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _serve


def listing(items, **extra):
    return {
        "total": len(items),
        "subtotal": len(items),
        "page": 1,
        "per_page": 20,
        "results": items,
        **extra,
    }


SITE = """# test site file
SATELLITE_API_URL={url}
SATELLITE_API_ROLE=Satellite.Read
SATELLITE_TIMEZONE=America/New_York
OBS_TOKEN_SUBPATH=observability/token
OBS_TOKEN_HELPER={helper}
OBS_SCOPE=access_as_user
{extra}"""


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        ROUTES.clear()
        Handler.log = []
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        directory = Path(self.tmp.name) / "observability"
        directory.mkdir()
        self.token_file = directory / "token"
        self.token_file.write_text(TOKEN + "\n")
        self.token_file.chmod(0o600)
        self.site_file = Path(self.tmp.name) / "nsls2.env"
        self.write_site()
        self.env = {"N2SN_CREDS_DIR": self.tmp.name}
        self.sleeps: list[float] = []

    def write_site(self, url: str | None = None, extra: str = "") -> None:
        self.site_file.write_text(
            SITE.format(
                url=f"http://127.0.0.1:{self.port}" if url is None else url,
                helper=HELPER,
                extra=extra,
            )
        )

    def client(self) -> sr.Client:
        site = sr.load_site(self.env, self.site_file, allow_loopback=True)
        return sr.Client(
            site, TOKEN, time.time() + 3600, self.env, sleep=self.sleeps.append
        )

    def run_cli(self, *argv, env=None, allow_loopback=True):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sr.main(
                list(argv),
                env if env is not None else self.env,
                sleep=self.sleeps.append,
                site_file=self.site_file,
                allow_loopback=allow_loopback,
            )
        self.assertNotIn(
            TOKEN, out.getvalue() + err.getvalue(), "the token leaked into output"
        )
        return code, out.getvalue(), err.getvalue()

    def ok(self, *argv):
        code, out, err = self.run_cli(*argv)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def paths(self):
        return [r["path"] for r in Handler.log]


class TestSafety(Base):
    def test_only_get_with_a_bearer_token(self):
        ROUTES["/api/status"] = {
            "satellite_version": "6.19.5",
            "result": "ok",
            "status": 200,
        }
        ROUTES["/api/organizations"] = listing([ORG])
        result = self.ok("status")
        self.assertEqual(result["satellite_version"], "6.19.5")
        self.assertEqual(result["organizations_visible"], ["NSLS-II"])
        self.assertTrue(result["valid_until"].endswith("UTC"))
        self.assertTrue(all(r["method"] == "GET" for r in Handler.log))
        self.assertTrue(all(r["auth"] == f"Bearer {TOKEN}" for r in Handler.log))

    def test_no_basic_auth_or_personal_access_token_code_is_left(self):
        source = Path(sr.__file__).read_text()
        for word in ("b64encode", "Basic ", "SATELLITE_USER"):
            self.assertNotIn(word, source, word)

    def test_allow_list_blocks_secret_bearing_and_write_paths(self):
        client = self.client()
        for path in (
            "/api/hosts/x.example.org/enc",
            "/api/hosts/x/facts",
            "/api/hosts/x/power",
            "/api/users",
            "/api/settings",
            "/api/hosts",
            "/api/hosts/x/../users",
            "/api/personal_access_tokens",
            "/katello/api/organizations/1/download_debug_certificate",
            "/api/hostgroups/1/enc",
            "/api/provisioning_templates/1/export",
            "/etc/passwd",
            "/api/hosts/x/errata",
            "/api/hosts/-x",
            "/katello/api/errata/1",
            "/katello/api/repositories/x",
        ):
            with self.assertRaises(sr.Fail, msg=path):
                client.get(path)
        self.assertEqual(Handler.log, [])
        for path in (
            "/api/hosts/x.example.org",
            "/katello/api/errata",
            "/katello/api/repositories/5",
        ):
            ROUTES[path] = {}
            client.get(path)

    def test_no_request_methods_other_than_get_exist(self):
        source = Path(sr.__file__).read_text()
        for method in ("POST", "PUT", "DELETE", "PATCH"):
            self.assertNotIn(f'method="{method}"', source)

    def test_bad_arguments_are_refused_before_any_request(self):
        for argv in (
            ("host", "../etc"),
            ("host", "a b"),
            ("template", 'x" or 1=1'),
            ("repos", "--name", 'a"b'),
            ("installable", "h.example.org", "x;y"),
            ("tasks", "--since", "soon"),
            ("repo", 'x" or 1=1'),
        ):
            code, _, _err = self.run_cli(*argv)
            self.assertEqual(code, 1, argv)
        self.assertEqual(self.paths(), [])

    def test_redirect_is_not_followed(self):
        ROUTES["/api/status"] = (
            302,
            {"_headers": {"Location": "http://127.0.0.1:1/steal"}},
        )
        code, _, err = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("redirect", err)
        self.assertEqual(self.paths(), ["/api/status"])

    def test_request_cap(self):
        ROUTES["/api/hosts/h.example.org"] = {"name": "h.example.org"}
        client = self.client()
        for _ in range(sr.MAX_REQUESTS):
            client.get("/api/hosts/h.example.org")
        with self.assertRaises(sr.Fail):
            client.get("/api/hosts/h.example.org")
        self.assertEqual(len(Handler.log), sr.MAX_REQUESTS)
        self.assertTrue(all(s == sr.PAUSE for s in self.sleeps))


class TestSite(Base):
    def test_values_come_from_the_site_file_and_the_environment_cannot_override_them(
        self,
    ):
        ROUTES["/api/status"] = {"result": "ok"}
        ROUTES["/api/organizations"] = listing([ORG])
        env = {
            **self.env,
            "SATELLITE_API_URL": "https://evil.example.org",
            "SATELLITE_URL": "https://evil.example.org",
        }
        self.assertEqual(self.run_cli("status", env=env)[0], 0)
        self.assertEqual(self.paths(), ["/api/status", "/api/organizations"])

    def test_the_token_is_only_sent_to_a_site_host(self):
        for url in (
            "https://evil.example.org",
            "http://nsls2.bnl.gov",
            "https://x.nsls2.bnl.gov.evil.org",
            "http://127.0.0.1:9/x",
            "https://user@api.example.nsls2.bnl.gov",
            "ftp://api.example.nsls2.bnl.gov",
            "",
        ):
            self.write_site(url=url)
            code, _, err = self.run_cli("status")
            self.assertEqual(code, 1, url)
            self.assertIn("SATELLITE_API_URL", err)
        self.assertEqual(self.paths(), [])
        self.write_site(url="https://api.example.nsls2.bnl.gov")
        self.assertEqual(
            sr.load_site(self.env, self.site_file).url,
            "https://api.example.nsls2.bnl.gov",
        )

    def test_the_command_line_refuses_a_loopback_url(self):
        # A site file naming http://127.0.0.1 must not make the real token travel over http: only a test can allow it.
        self.write_site()  # the fake server on loopback
        code, _, err = self.run_cli("status", allow_loopback=False)
        self.assertEqual(code, 1)
        self.assertIn("SATELLITE_API_URL", err)
        self.assertEqual(self.paths(), [])
        with self.assertRaises(sr.Fail):
            sr.load_site(self.env, self.site_file)

    def test_missing_site_file_says_so_and_does_not_guess(self):
        self.site_file.unlink()
        code, _, err = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("do not guess hosts", err)
        self.assertEqual(self.paths(), [])

    def test_malformed_missing_and_odd_values_are_refused(self):
        for text, needle in (
            (
                "SATELLITE_API_URL=http://127.0.0.1:12345\nthis is not a setting\n",
                "Malformed",
            ),
            ("SATELLITE_API_URL=http://127.0.0.1:12345\n", "is not set"),
            (
                SITE.format(url="http://127.0.0.1:12345", helper="a;b", extra=""),
                "Malformed",
            ),
            (
                SITE.format(
                    url="http://127.0.0.1:12345", helper="n2c-token", extra=""
                ).replace("observability/token", "../x/token"),
                "OBS_TOKEN_SUBPATH",
            ),
            (
                SITE.format(
                    url="http://127.0.0.1:12345", helper="n2c-token", extra=""
                ).replace("America/New_York", "Mars/Olympus"),
                "time zone",
            ),
        ):
            self.site_file.write_text(text)
            code, _, err = self.run_cli("status")
            self.assertEqual(code, 1, text)
            self.assertIn(needle, err)
        self.assertEqual(self.paths(), [])

    def test_site_file_is_data_and_is_never_run(self):
        marker = Path(self.tmp.name) / "ran"
        self.write_site(extra=f"X=$(touch {marker})\n")
        self.run_cli("status")
        self.assertFalse(marker.exists())

    def published(self, site_text: str | None):
        """The script as the deployment lays it out: <root>/satellite-read/scripts and <root>/_site."""
        root = Path(self.tmp.name) / "published"
        skill = root / "satellite-read"
        (skill / "scripts").mkdir(parents=True)
        (root / "_site").mkdir()
        (skill / "scripts" / "satellite_read.py").write_text(_SCRIPT.read_text())
        if site_text is not None:
            (root / "_site" / "nsls2.env").write_text(site_text)
        link = Path(self.tmp.name) / "agent-skills-link"
        link.symlink_to(skill)  # an agent install links the skill directory
        spec = importlib.util.spec_from_file_location(
            "satellite_read_linked", link / "scripts" / "satellite_read.py"
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules["satellite_read_linked"] = module
        spec.loader.exec_module(module)
        self.addCleanup(sys.modules.pop, "satellite_read_linked", None)
        return module, root

    def test_the_site_file_is_found_beside_the_skills_even_through_a_symlink(self):
        text = SITE.format(
            url="https://api.example.nsls2.bnl.gov", helper=HELPER, extra=""
        )
        module, root = self.published(text)
        site = module.load_site({"N2SN_CREDS_DIR": self.tmp.name})
        self.assertEqual(site.url, "https://api.example.nsls2.bnl.gov")
        # without a site file beside the skills there is no fallback location
        (root / "_site" / "nsls2.env").unlink()
        with self.assertRaises(module.Fail):
            module.load_site({"N2SN_CREDS_DIR": self.tmp.name})

    def test_nothing_in_the_environment_can_name_another_site_file_or_host(self):
        module, _ = self.published(None)  # a published tree with no site file
        self.write_site()  # a file that names the loopback fake server
        env = {
            "N2SN_CREDS_DIR": self.tmp.name,
            "SATELLITE_SITE_FILE": str(self.site_file),
            "SATELLITE_API_URL": "https://evil.example.org",
        }
        with self.assertRaises(module.Fail) as raised:
            module.load_site(env)
        self.assertIn("do not guess hosts", str(raised.exception))

    def test_a_site_file_that_cannot_be_read_is_a_normal_error(self):
        self.site_file.write_bytes(b"\xff\xfe not text \x00")
        code, _, err = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("Cannot read the site file", err)

    def test_the_default_organisation_comes_from_the_site_file(self):
        self.write_site(extra="SATELLITE_ORG=NSLS-II\n")
        ROUTES["/api/organizations"] = listing([ORG, {"id": 2, "name": "Other"}])
        ROUTES["/katello/api/environments"] = listing([{"id": 3, "name": "Production"}])
        self.assertEqual(self.ok("lifecycle-envs")["items"][0]["name"], "Production")
        self.assertIn("organization_id=1", Handler.log[-1]["query"])


class TestOrganisation(Base):
    ORGS: ClassVar[list[dict]] = [
        {"id": 1, "name": "NSLS-II", "title": "NSLS-II"},
        {"id": 2, "name": "Other", "title": "Other"},
    ]

    def envs(self):
        ROUTES["/katello/api/environments"] = listing([{"id": 3, "name": "Production"}])

    def test_the_organisation_is_not_taken_from_the_environment(self):
        ROUTES["/api/organizations"] = listing(self.ORGS)
        self.envs()
        env = {
            **self.env,
            "SATELLITE_ORG": "NSLS-II",
        }  # must not choose one: there is no site default here
        code, _, err = self.run_cli("lifecycle-envs", env=env)
        self.assertEqual(code, 1)
        self.assertIn("--org", err)

    def test_org_option_beats_the_site_default(self):
        self.write_site(extra="SATELLITE_ORG=NSLS-II\n")
        ROUTES["/api/organizations"] = listing(self.ORGS)
        self.envs()
        self.ok("lifecycle-envs", "--org", "Other")
        self.assertIn("organization_id=2", Handler.log[-1]["query"])

    def test_a_name_that_matches_two_organisations_is_refused(self):
        ROUTES["/api/organizations"] = listing(
            [{"id": 1, "name": "A", "title": "B"}, {"id": 2, "name": "B", "title": "C"}]
        )
        code, _, err = self.run_cli("lifecycle-envs", "--org", "b")
        self.assertEqual(code, 1)
        self.assertIn("matches several", err)
        self.assertIn("1, 2", err)
        self.assertNotIn("/katello/api/environments", self.paths())

    def test_one_organisation_that_matches_by_name_or_by_title_is_fine(self):
        ROUTES["/api/organizations"] = listing(
            [
                {"id": 7, "name": "nsls2", "title": "NSLS-II"},
                {"id": 8, "name": "infra", "title": "Infra"},
            ]
        )
        self.envs()
        for reference in ("NSLS2", "nsls-ii"):
            self.ok("lifecycle-envs", "--org", reference)
            self.assertIn("organization_id=7", Handler.log[-1]["query"])


class TestToken(Base):
    def test_missing_token_names_the_helper_and_waits_once_in_case_it_is_being_rewritten(
        self,
    ):
        self.token_file.unlink()
        code, _, err = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn(f"Ask the user to run {HELPER}", err)
        self.assertIn("missing", err)
        self.assertEqual(self.sleeps, [0.2])
        self.assertEqual(self.paths(), [])

    def test_symlinked_token_is_refused(self):
        real = Path(self.tmp.name) / "real"
        real.write_text(TOKEN)
        self.token_file.unlink()
        self.token_file.symlink_to(real)
        code, _, _ = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertEqual(self.paths(), [])

    def test_garbage_token_is_refused(self):
        self.token_file.write_text("short\n")
        code, _, err = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("unreadable", err)
        self.assertNotIn("short", err)

    def test_an_old_personal_access_token_is_not_a_token(self):
        self.token_file.write_text("pat_Zk3Q9xLm2VbN7cTr8WdYh5Ja\n")
        code, _, _err = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertEqual(self.paths(), [])

    def test_expired_or_nearly_expired_token_is_refused_before_any_request(self):
        for exp in (time.time() - 10, time.time() + sr.TOKEN_MARGIN - 5):
            self.token_file.write_text(make_jwt(exp=exp))
            code, _, err = self.run_cli("status")
            self.assertEqual(code, 1)
            self.assertIn("expired", err)
            self.assertIn(HELPER, err)
        self.assertEqual(self.paths(), [])

    def test_token_without_an_expiry_is_refused(self):
        def part(data: dict) -> str:
            return (
                base64.urlsafe_b64encode(json.dumps(data).encode())
                .rstrip(b"=")
                .decode()
            )

        self.token_file.write_text(f"{part({'alg': 'RS256'})}.{part({'a': 1})}.c2ln")
        code, _, err = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("unreadable", err)
        self.assertEqual(self.paths(), [])

    def test_401_from_satellite_is_the_api_credential_not_the_users_token(self):
        ROUTES["/api/status"] = (
            401,
            {"error": {"message": "Unable to authenticate user"}},
        )
        code, _, err = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("personal access token has probably expired", err)
        self.assertNotIn(HELPER, err)  # refreshing the user's token would not help
        ROUTES["/api/status"] = (
            401,
            {},
        )  # a non-JSON body (an HTML error page) is treated the same way
        self.assertIn("personal access token", self.run_cli("status")[2])
        self.assertEqual(len(Handler.log), 2)

    def test_401_tells_the_user_what_to_do_and_does_not_retry(self):
        ROUTES["/api/status"] = (
            401,
            {
                "error": "invalid_token",
                "error_description": "Bearer token validation failed",
            },
        )
        code, _, err = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("Token rejected", err)
        self.assertIn(HELPER, err)
        self.assertEqual(len(Handler.log), 1)

    def test_403_from_haproxy_names_the_missing_role_or_scope(self):
        ROUTES["/api/status"] = (
            403,
            {
                "error": "forbidden",
                "error_description": "A required app role is missing",
            },
        )
        code, _, err = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("lacks the Satellite.Read role", err)
        ROUTES["/api/status"] = (403, {"error": "insufficient_scope"})
        code, _, err = self.run_cli("status")
        self.assertIn("lacks the access_as_user scope", err)
        self.assertEqual(len(Handler.log), 2)  # no retries

    def test_403_from_satellite_is_reported_as_the_read_only_users_limit(self):
        ROUTES["/api/status"] = {"result": "ok"}
        ROUTES["/api/organizations"] = (
            403,
            {
                "error": {
                    "message": "Missing one of the required permissions: view_organizations"
                }
            },
        )
        code, _, err = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("view_organizations", err)
        self.assertIn("read-only user", err)
        self.assertEqual(self.paths().count("/api/organizations"), 1)


class TestTokenFile(Base):
    def test_a_token_file_that_cannot_be_read_is_the_normal_error(self):
        site = sr.load_site(self.env, self.site_file, allow_loopback=True)
        with (
            mock.patch.object(Path, "read_text", side_effect=PermissionError),
            self.assertRaises(sr.Fail) as raised,
        ):
            sr.load_token(site, sleep=self.sleeps.append)
        self.assertIn("unreadable", str(raised.exception))
        self.assertIn(HELPER, str(raised.exception))

    @unittest.skipIf(os.geteuid() == 0, "root can read any file")
    def test_a_token_file_without_read_permission_gives_no_traceback(self):
        self.token_file.chmod(0)
        self.addCleanup(self.token_file.chmod, 0o600)
        code, _, err = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("unreadable", err)
        self.assertIn(HELPER, err)
        self.assertEqual(self.paths(), [])

    def test_a_token_file_that_is_not_text_gives_no_traceback(self):
        self.token_file.write_bytes(b"\xff\xfe\x00 not utf-8 \x80")
        code, _, err = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("unreadable", err)
        self.assertEqual(self.paths(), [])

    def test_a_token_payload_that_is_not_an_object_is_the_normal_error(self):
        def part(raw: bytes) -> str:
            return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

        for payload in (b"null", b"[]", b'["exp", 9999999999]', b'"text"', b"12345"):
            self.token_file.write_text(f"{part(b'{}')}.{part(payload)}.c2ln")
            code, _, err = self.run_cli("status")
            self.assertEqual(code, 1, payload)
            self.assertIn("unreadable", err, payload)
            self.assertIn(HELPER, err, payload)
        self.assertEqual(self.paths(), [])
        self.assertIsNone(sr.jwt_expiry(f"{part(b'{}')}.{part(b'null')}.c2ln"))

    def test_a_token_file_that_cannot_be_inspected_is_not_a_crash(self):
        site = sr.load_site(self.env, self.site_file, allow_loopback=True)
        with (
            mock.patch.object(Path, "is_file", side_effect=PermissionError),
            mock.patch.object(Path, "exists", side_effect=PermissionError),
            self.assertRaises(sr.Fail) as raised,
        ):
            sr.load_token(site, sleep=self.sleeps.append)
        self.assertIn(HELPER, str(raised.exception))


class TestRetry(Base):
    def test_5xx_is_retried_then_succeeds(self):
        ROUTES["/api/status"] = [(503, {}), (503, {}), (200, {"result": "ok"})]
        ROUTES["/api/organizations"] = listing([ORG])
        self.assertEqual(self.ok("status")["result"], "ok")
        self.assertEqual(self.paths().count("/api/status"), 3)
        self.assertIn(3.0, self.sleeps)
        self.assertIn(6.0, self.sleeps)

    def test_gives_up_after_three_attempts(self):
        ROUTES["/api/status"] = (500, {"error": {"message": "boom"}})
        code, _, _err = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertEqual(self.paths().count("/api/status"), 3)

    def test_retry_after_is_capped_and_budget_holds(self):
        ROUTES["/api/status"] = [
            (429, {"_headers": {"Retry-After": "9999"}}),
            (429, {"_headers": {"Retry-After": "9999"}}),
            (200, {"result": "ok"}),
        ]
        code, _, _err = self.run_cli("status")
        self.assertEqual(
            code, 1
        )  # 30 s + 30 s exceeds the budget, so it gives up instead of waiting
        self.assertLessEqual(
            sum(s for s in self.sleeps if s > sr.PAUSE), sr.RETRY_BUDGET
        )

    def test_404_is_not_retried(self):
        code, _, _ = self.run_cli("host", "nohost.example.org")
        self.assertEqual(code, 1)
        self.assertEqual(self.paths(), ["/api/hosts/nohost.example.org"])


class TestBudgets(Base):
    PATH = "/api/hosts/h.example.org"

    def test_every_retry_counts_toward_the_request_cap(self):
        # two 503s before each success: four calls would be 12 requests if only calls were counted
        ROUTES[self.PATH] = [(503, {}), (503, {}), (200, {"name": "h"})] * 4
        client = self.client()
        client.get(self.PATH)
        client.get(self.PATH)
        self.assertEqual(client.requests, 6)
        with self.assertRaises(sr.Fail) as raised:
            client.get(self.PATH)  # 7th and 8th request fail, a 9th is refused
        self.assertIn("retries count", str(raised.exception))
        self.assertEqual(len(Handler.log), sr.MAX_REQUESTS)
        self.assertEqual(client.requests, sr.MAX_REQUESTS)

    def test_the_wait_budget_is_shared_by_all_calls_of_a_command(self):
        ROUTES[self.PATH] = [
            (503, {"_headers": {"Retry-After": "20"}}) for _ in range(6)
        ]
        client = self.client()
        with self.assertRaises(sr.Fail):
            client.get(self.PATH)  # waits 20 s once; a second 20 s would pass 30 s
        self.assertEqual(client.waited, 20)
        self.assertEqual(len(Handler.log), 2)
        with self.assertRaises(sr.Fail):
            client.get(self.PATH)  # no waiting left for a retry: one request only
        self.assertEqual(len(Handler.log), 3)
        self.assertEqual(client.waited, 20)
        waits = [x for x in self.sleeps if x > sr.PAUSE]
        self.assertEqual(sum(waits), 20)
        self.assertLessEqual(sum(waits), sr.RETRY_BUDGET)


HOST = {
    "id": 7,
    "name": "host1.example.org",
    "organization_id": 1,
    "organization_name": "NSLS-II",
    "operatingsystem_name": "RedHat 10.1",
    "hostgroup_title": "base/services",
    "root_pass": "hunter2",
    "ip": "192.0.2.5",
    "content_facet_attributes": {
        "content_view": {"id": 11, "name": "RHEL10", "composite": False},
        "lifecycle_environment": {"id": 3, "name": "Production"},
        "content_view_version": "65.0",
        "content_view_version_id": 2529,
        "content_view_version_latest": True,
        "content_view_environments": [
            {
                "label": "Production/RHEL10",
                "id": 1,
                "content_view": {"id": 11, "name": "RHEL10"},
                "lifecycle_environment": {"id": 3, "name": "Production"},
            }
        ],
        "kickstart_repository_name": "RHEL 10 Kickstart 10.1",
        "errata_counts": {"security": 4, "total": 9, "nested": {"x": 1}},
    },
    "subscription_facet_attributes": {
        "last_checkin": "2026-11-04T22:00:00Z",
        "release_version": "10",
        "uuid": "abc",
    },
}
HOST_FLAT = {
    **HOST,
    "content_facet_attributes": {
        "content_view_id": 12,
        "content_view_name": "OLD",
        "lifecycle_environment_id": 4,
        "lifecycle_environment_name": "Testing",
    },
}
REPO = {
    "id": 90,
    "name": "Red Hat Enterprise Linux 10 for x86_64 - AppStream RPMs",
    "content_type": "yum",
    "product": {"name": "RHEL for x86_64"},
    "gpg_key": {"id": 2, "name": "GPG-RedHat-Release"},
    "url": "https://user:pw@cdn.example.org/content",
    "last_sync": {
        "state": "stopped",
        "result": "success",
        "ended_at": "2026-11-04T10:00:00Z",
    },
}


class TestCommands(Base):
    def test_host_shapes_and_drops_secrets(self):
        ROUTES["/api/hosts/host1.example.org"] = HOST
        result = self.ok("host", "host1.example.org")
        self.assertEqual(
            result["content"]["content_view"], {"id": 11, "name": "RHEL10"}
        )
        self.assertEqual(
            result["content"]["lifecycle_environment"], {"id": 3, "name": "Production"}
        )
        self.assertEqual(result["content"]["content_view_version"], "65.0")
        self.assertTrue(result["content"]["content_view_version_latest"])
        self.assertNotIn(
            "content_view_environments", result["content"]
        )  # only shown when a host has several
        self.assertEqual(
            result["content"]["errata_counts"], {"security": 4, "total": 9}
        )
        self.assertEqual(result["subscription"]["release_version"], "10")
        self.assertNotIn("root_pass", result)
        self.assertNotIn("hunter2", json.dumps(result))

    def test_host_with_several_content_views_lists_them(self):
        facet = {
            **HOST["content_facet_attributes"],
            "content_view_environments": [
                {
                    "label": "Production/RHEL10",
                    "content_view": {"id": 11, "name": "RHEL10"},
                    "lifecycle_environment": {"id": 3, "name": "Production"},
                },
                {
                    "label": "Production/Extra",
                    "content_view": {"id": 13, "name": "Extra"},
                    "lifecycle_environment": {"id": 3, "name": "Production"},
                },
            ],
        }
        ROUTES["/api/hosts/h.example.org"] = {**HOST, "content_facet_attributes": facet}
        self.assertEqual(
            self.ok("host", "h.example.org")["content"]["content_view_environments"],
            ["Production/RHEL10", "Production/Extra"],
        )

    def test_older_satellite_flat_content_fields_still_work(self):
        ROUTES["/api/hosts/h.example.org"] = HOST_FLAT
        ROUTES["/katello/api/repositories"] = listing([REPO])
        self.assertEqual(
            self.ok("host", "h.example.org")["content"]["content_view"],
            {"id": 12, "name": "OLD"},
        )
        result = self.ok("host-repos", "h.example.org")
        self.assertEqual(result["content_view"], "OLD")
        self.assertIn("content_view_id=12", Handler.log[-1]["query"])

    def test_host_without_content_says_so(self):
        ROUTES["/api/hosts/h.example.org"] = {
            "id": 1,
            "name": "h.example.org",
            "content_facet_attributes": {},
        }
        code, _, err = self.run_cli("installable", "h.example.org", "uv")
        self.assertEqual(code, 1)
        self.assertIn("no content view", err)

    def test_installable_refuses_a_host_whose_content_view_version_is_unknown(self):
        ROUTES["/api/hosts/h.example.org"] = HOST_FLAT
        code, _, err = self.run_cli("installable", "h.example.org", "uv")
        self.assertEqual(code, 1)
        self.assertIn("content view version", err)
        self.assertEqual(self.paths(), ["/api/hosts/h.example.org"])

    def test_host_repos_shows_signing_key_and_masks_url_credentials(self):
        ROUTES["/api/hosts/host1.example.org"] = HOST
        ROUTES["/katello/api/repositories"] = listing([REPO])
        result = self.ok("host-repos", "host1.example.org")
        self.assertEqual(result["items"][0]["gpg_key"], "GPG-RedHat-Release")
        self.assertEqual(
            result["items"][0]["url"], "https://user:[redacted]@cdn.example.org/content"
        )
        query = Handler.log[-1]["query"]
        self.assertIn("content_view_id=11", query)
        self.assertIn("environment_id=3", query)
        self.assertNotIn("pw", json.dumps(result))

    def test_installable_falls_back_from_rpms_to_packages(self):
        ROUTES["/api/hosts/host1.example.org"] = HOST
        ROUTES["/katello/api/packages"] = listing(
            [
                {
                    "id": 1,
                    "nvra": "libnbd-1.24.1-1.el10.x86_64",
                    "name": "libnbd",
                    "version": "1.24.1",
                },
                {
                    "id": 2,
                    "nvra": "libnbd-1.22.2-3.el10_1.x86_64",
                    "name": "libnbd",
                    "version": "1.22.2",
                },
            ]
        )
        result = self.ok(
            "installable", "host1.example.org", "libnbd", "--version", "1.24.1"
        )
        self.assertEqual(
            [r["nvra"] for r in result["items"]],
            ["libnbd-1.24.1-1.el10.x86_64", "libnbd-1.22.2-3.el10_1.x86_64"],
        )
        self.assertIn("/katello/api/rpms", self.paths())
        self.assertIn("/katello/api/packages", self.paths())
        self.assertIn(
            "search=name%20%3D%20%22libnbd%22%20and%20version%20%3D%20%221.24.1%22",
            Handler.log[-1]["query"],
        )
        # one pair that lists no version of its own uses the host's own (flat) one
        self.assertIn("content_view_version_id=2529", Handler.log[-1]["query"])
        self.assertEqual(result["content_view_version"], "65.0")

    def test_org_is_picked_when_there_is_one_and_required_when_there_are_several(self):
        ROUTES["/api/organizations"] = listing([ORG])
        ROUTES["/katello/api/environments"] = listing(
            [{"id": 3, "name": "Production", "prior": {"name": "Library"}}]
        )
        self.assertEqual(self.ok("lifecycle-envs")["items"][0]["prior"], "Library")
        self.assertIn("organization_id=1", Handler.log[-1]["query"])
        ROUTES["/api/organizations"] = listing([ORG, {"id": 2, "name": "Other"}])
        code, _, err = self.run_cli("lifecycle-envs")
        self.assertEqual(code, 1)
        self.assertIn("--org", err)
        self.assertEqual(
            self.ok("lifecycle-envs", "--org", "NSLS-II")["items"][0]["name"],
            "Production",
        )

    def test_paging(self):
        ROUTES["/api/hostgroups"] = {
            "total": 120,
            "subtotal": 120,
            "page": 1,
            "per_page": 50,
            "results": [{"id": 1, "title": "a"}],
        }
        result = self.ok("hostgroups", "--limit", "999")
        self.assertEqual(result["next_page"], 2)
        self.assertIn("per_page=50", Handler.log[-1]["query"])

    def test_kickstart_repos_search(self):
        ROUTES["/api/organizations"] = listing([ORG])
        ROUTES["/katello/api/repositories"] = listing(
            [
                {
                    **REPO,
                    "name": "Red Hat Enterprise Linux 10 for x86_64 - BaseOS Kickstart 10.1",
                    "minor": "10.1",
                }
            ]
        )
        result = self.ok("kickstart-repos")
        self.assertEqual(result["items"][0]["minor"], "10.1")
        self.assertIn("Kickstart", Handler.log[-1]["query"])

    def test_content_credentials_list_falls_back_and_hides_content(self):
        ROUTES["/api/organizations"] = listing([ORG])
        ROUTES["/katello/api/gpg_keys"] = listing(
            [
                {
                    "id": 2,
                    "name": "GPG-RedHat-Release",
                    "content_type": "gpg_key",
                    "content": "-----BEGIN PGP PUBLIC KEY BLOCK-----",
                }
            ]
        )
        result = self.ok("content-credentials")
        self.assertNotIn("content", result["items"][0])
        self.assertEqual(result["items"][0]["name"], "GPG-RedHat-Release")

    def test_content_credential_counts_blocks(self):
        block = "-----BEGIN PGP PUBLIC KEY BLOCK-----\nabc\n-----END PGP PUBLIC KEY BLOCK-----\n"
        ROUTES["/api/organizations"] = listing([ORG])
        ROUTES["/katello/api/content_credentials"] = listing(
            [{"id": 2, "name": "GPG-RedHat-Release"}]
        )
        ROUTES["/katello/api/content_credentials/2"] = {
            "id": 2,
            "name": "GPG-RedHat-Release",
            "content_type": "gpg_key",
            "content": block * 2,
        }
        result = self.ok("content-credential", "GPG-RedHat-Release")
        self.assertEqual(result["pgp_public_key_blocks"], 2)
        self.assertNotIn("content", result)
        self.assertEqual(len(result["content_sha256"]), 64)
        self.assertIn(
            "BEGIN PGP",
            self.ok("content-credential", "GPG-RedHat-Release", "--show-content")[
                "content"
            ],
        )

    def test_content_credential_with_a_private_key_is_withheld(self):
        ROUTES["/api/organizations"] = listing([ORG])
        ROUTES["/katello/api/content_credentials"] = listing(
            [{"id": 2, "name": "oops"}]
        )
        ROUTES["/katello/api/content_credentials/2"] = {
            "id": 2,
            "name": "oops",
            "content": PRIVATE_KEY,
        }
        result = self.ok("content-credential", "oops", "--show-content")
        self.assertIn("withheld", result["content"])
        self.assertNotIn("b3BlbnNz", json.dumps(result))

    def test_shown_credential_content_is_masked_before_it_is_cut(self):
        ROUTES["/api/organizations"] = listing([ORG])
        ROUTES["/katello/api/content_credentials"] = listing([{"id": 2, "name": "odd"}])
        ROUTES["/katello/api/content_credentials/2"] = {
            "id": 2,
            "name": "odd",
            "content": "-----BEGIN PGP PUBLIC KEY BLOCK-----\nabc\n-----END PGP PUBLIC KEY BLOCK-----\n"
            "# fetched with wget https://svc:topsecret@repo.example.org/key\n",
        }
        shown = self.ok("content-credential", "odd", "--show-content")["content"]
        self.assertIn("BEGIN PGP PUBLIC KEY BLOCK", shown)
        self.assertNotIn("topsecret", shown)

    def test_an_error_message_that_echoes_the_input_is_masked(self):
        ROUTES["/api/operatingsystems"] = listing([])
        code, out, err = self.run_cli("os-templates", "password:Hunter2xyz")
        self.assertEqual(code, 1)
        self.assertIn("no operating system matches", err)
        self.assertNotIn("Hunter2xyz", err + out)

    def test_a_pgp_private_key_credential_is_withheld(self):
        pgp = (
            "-----BEGIN PGP PRIVATE KEY BLOCK-----\nlQOYBF8SECRETBASE64==\n=abcd\n"
            "-----END PGP PRIVATE KEY BLOCK-----"
        )
        ROUTES["/api/organizations"] = listing([ORG])
        ROUTES["/katello/api/content_credentials"] = listing(
            [{"id": 2, "name": "oops"}]
        )
        ROUTES["/katello/api/content_credentials/2"] = {
            "id": 2,
            "name": "oops",
            "content": "-----BEGIN PGP PUBLIC KEY BLOCK-----\nabc\n-----END PGP PUBLIC KEY BLOCK-----\n"
            + pgp,
        }
        result = self.ok("content-credential", "oops", "--show-content")
        self.assertIn("withheld", result["content"])
        self.assertNotIn("SECRETBASE64", json.dumps(result))

    def test_a_pgp_secret_key_credential_is_withheld(self):
        # GnuPG exports secret keys with armor label "PGP SECRET KEY BLOCK", not "PRIVATE KEY BLOCK".
        pgp_secret = (
            "-----BEGIN PGP SECRET KEY BLOCK-----\nlQOYBF8SECRETBASE64==\n=wxyz\n"
            "-----END PGP SECRET KEY BLOCK-----"
        )
        ROUTES["/api/organizations"] = listing([ORG])
        ROUTES["/katello/api/content_credentials"] = listing(
            [{"id": 2, "name": "oops"}]
        )
        ROUTES["/katello/api/content_credentials/2"] = {
            "id": 2,
            "name": "oops",
            "content": pgp_secret,
        }
        for flags in ((), ("--show-content",)):
            result = self.ok("content-credential", "oops", *flags)
            self.assertIn("withheld", result["content"])
            self.assertNotIn("SECRETBASE64", json.dumps(result))

    def test_hostgroup_masks_parameters(self):
        ROUTES["/api/hostgroups"] = listing([{"id": 5, "title": "base/services"}])
        ROUTES["/api/hostgroups/5"] = {
            "id": 5,
            "title": "base/services",
            "operatingsystem_name": "RedHat 10.1",
            "kickstart_repository_name": "K10.1",
        }
        ROUTES["/api/hostgroups/5/parameters"] = listing(
            [
                {"name": "kickstart_pkgs", "value": "vim git"},
                {"name": "ad_join_password", "value": "p4ss"},
                {"name": "innocent", "value": "x", "hidden_value": True},
                {"name": "url", "value": "https://a:b@h.example.org/"},
                {"name": "innocent_619", "value": "y6", "hidden_value?": True},
            ]
        )
        result = self.ok("hostgroup", "base/services")
        values = {p["name"]: p["value"] for p in result["parameters"]}
        self.assertEqual(values["kickstart_pkgs"], "vim git")
        self.assertEqual(values["ad_join_password"], "[redacted]")
        self.assertEqual(values["innocent"], "[redacted]")
        self.assertEqual(
            values["innocent_619"], "[redacted]"
        )  # Satellite 6.19 calls the flag hidden_value?
        self.assertEqual(values["url"], "https://a:[redacted]@h.example.org/")
        self.assertNotIn("p4ss", json.dumps(result))

    def test_os_templates_needs_one_match(self):
        ROUTES["/api/operatingsystems"] = listing(
            [{"id": 1, "title": "RedHat 10.1"}, {"id": 2, "title": "RedHat 10.2"}]
        )
        self.assertEqual(
            self.ok("os-templates", "RedHat 10")["candidates"],
            ["RedHat 10.1", "RedHat 10.2"],
        )
        ROUTES["/api/operatingsystems"] = listing([{"id": 1, "title": "RedHat 10.1"}])
        ROUTES["/api/operatingsystems/1/os_default_templates"] = listing(
            [
                {
                    "template_kind_name": "provision",
                    "provisioning_template_name": "Kickstart default",
                }
            ]
        )
        self.assertEqual(
            self.ok("os-templates", "RedHat 10.1")["templates"],
            [{"kind": "provision", "template": "Kickstart default"}],
        )

    def test_templates_list_excludes_snippets_by_default(self):
        ROUTES["/api/provisioning_templates"] = listing(
            [
                {
                    "id": 1,
                    "name": "Kickstart default",
                    "template_kind_name": "provision",
                    "snippet": False,
                    "template": "SHOULD NOT BE LISTED",
                }
            ]
        )
        result = self.ok("templates")
        self.assertIn("snippet%20%3D%20false", Handler.log[-1]["query"])
        self.assertNotIn("SHOULD NOT", json.dumps(result))
        self.ok("templates", "--snippets")
        self.assertNotIn("snippet", Handler.log[-1]["query"])

    def test_template_body_is_masked(self):
        ROUTES["/api/provisioning_templates"] = listing(
            [{"id": 3, "name": "Kickstart default"}]
        )
        ROUTES["/api/provisioning_templates/3"] = {
            "id": 3,
            "name": "Kickstart default",
            "template_kind_name": "provision",
            "snippet": False,
            "template": TEMPLATE_BODY,
        }
        result = self.ok("template", "Kickstart default")
        body = result["body"]
        for secret in (
            "hunter2",
            "SuperSecret1",
            "topsecret",
            "abcdef0123456789",
            "b3BlbnNz",
            "A" * 40,
            "saltsalt",
            "alpha",
            "beta",
            "gamma",
            "delta",
            "pass word",
        ):
            self.assertNotIn(secret, body, secret)
        self.assertIn(
            "rootpw --iscrypted <%= root_pass %>", body
        )  # references to variables stay
        self.assertIn("password=<%= @host.param('x') %>", body)
        self.assertIn("dnf -y update redhat-release", body)
        self.assertGreaterEqual(result["masked_values"], 6)

    def test_template_long_body_is_cut_unless_full(self):
        ROUTES["/api/provisioning_templates/3"] = {
            "id": 3,
            "name": "big",
            "template": "echo hi\n" * 5000,
        }
        result = self.ok("template", "3")
        self.assertTrue(result["truncated"])
        self.assertFalse(self.ok("template", "3", "--full")["truncated"])

    def _search(self) -> str:
        return urllib.parse.parse_qs(Handler.log[-1]["query"])["search"][0]

    def test_tasks_are_filtered_by_the_server_in_its_own_time_zone(self):
        ROUTES["/foreman_tasks/api/tasks"] = listing(
            [
                {
                    "id": "a",
                    "label": "Actions::Katello::Repository::Sync",
                    "state": "stopped",
                    "result": "error",
                    "started_at": "2026-11-04 21:00:00 -0500",
                    "humanized": {"action": "Synchronize", "input": "repo x"},
                }
            ]
        )
        result = self.ok("tasks", "--result", "error", "--since", "6h")
        query = Handler.log[-1]["query"]
        self.assertIn("order=started_at%20DESC", query)
        search = self._search()
        self.assertIn("result = error", search)
        cutoff = search.split('started_at > "')[1].rstrip('"')
        expected = dt.datetime.now(
            zoneinfo.ZoneInfo("America/New_York")
        ) - dt.timedelta(hours=6)
        stamp = dt.datetime.strptime(cutoff, "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=zoneinfo.ZoneInfo("America/New_York")
        )
        self.assertLess(
            abs((stamp - expected).total_seconds()), 120
        )  # Eastern time, not UTC (4 to 5 hours apart)
        self.assertEqual(
            len(result["items"]), 1
        )  # the server filtered; nothing is dropped here
        self.assertIn("America/New_York", result["note"])

    def test_tasks_default_to_seven_days_and_a_bound_on_started_at(self):
        ROUTES["/foreman_tasks/api/tasks"] = listing([])
        result = self.ok("tasks")
        ny = zoneinfo.ZoneInfo("America/New_York")
        stamp = dt.datetime.strptime(
            self._search().split('started_at > "')[1].rstrip('"'), "%Y-%m-%d %H:%M:%S"
        ).replace(tzinfo=ny)
        age = (
            dt.datetime.now(dt.UTC) - stamp
        )  # exact instants: the clocks change between now and 7 days ago
        self.assertLess(abs(age.total_seconds() - 7 * 86400), 120)
        self.assertIn("7d", result["note"])

    def test_errata_uses_the_host_id_and_reports_installable_ones(self):
        ROUTES["/api/hosts/h.example.org"] = HOST
        ROUTES["/katello/api/errata"] = [
            listing(
                [
                    {"errata_id": "RHSA-1", "issued": "2026-01-01"},
                    {"errata_id": "RHSA-2", "issued": "2026-10-01"},
                ]
            ),
            listing([], subtotal=0),
        ]
        result = self.ok("errata", "h.example.org", "--type", "security")
        self.assertEqual(
            [e["errata_id"] for e in result["items"]], ["RHSA-2", "RHSA-1"]
        )
        applicable, installable = [
            r for r in Handler.log if r["path"] == "/katello/api/errata"
        ]
        self.assertIn("host_id=7", applicable["query"])
        self.assertIn("errata_restrict_applicable=true", applicable["query"])
        self.assertIn("type%20%3D%20security", applicable["query"])
        self.assertIn("errata_restrict_installable=true", installable["query"])
        self.assertNotIn("errata_restrict_applicable", installable["query"])
        self.assertEqual(result["installable_matching"], 0)
        self.assertNotIn("/api/hosts/h.example.org/errata", self.paths())

    def test_repo_shows_download_policy_from_the_single_repository(self):
        ROUTES["/api/organizations"] = listing([ORG])
        ROUTES["/katello/api/repositories"] = listing(
            [{"id": 4242, "name": "repo-one"}]
        )
        ROUTES["/katello/api/repositories/4242"] = {
            "id": 4242,
            "name": "repo-one",
            "content_type": "yum",
            "product": {"name": "EPEL"},
            "download_policy": "on_demand",
            "mirroring_policy": "additive",
            "gpg_key": None,
            "url": "https://mirror.example.org/pub/repo-one/",
            "last_sync": {"state": "stopped", "result": "success"},
        }
        result = self.ok("repo", "repo-one")
        self.assertEqual(
            (result["download_policy"], result["mirroring_policy"], result["product"]),
            ("on_demand", "additive", "EPEL"),
        )
        self.assertIn("/katello/api/repositories/4242", self.paths())
        self.assertIn("search=name%20%3D%20%22repo-one%22", Handler.log[1]["query"])
        self.assertEqual(
            self.ok("repo", "4242")["name"], "repo-one"
        )  # an id skips the search


def host_with_pairs(*pairs):
    """A host with the given (label, view id, view name, env id, env name) content view environments."""
    entries = [
        {
            "id": n,
            "label": label,
            "content_view": {
                "id": view,
                "name": view_name,
                "content_view_version_id": 1000 + view,
                "content_view_version": f"{n}.0",
            },
            "lifecycle_environment": {"id": env, "name": env_name},
        }
        for n, (label, view, view_name, env, env_name) in enumerate(pairs, 1)
    ]
    facet = {
        **HOST["content_facet_attributes"],
        "content_view": entries[0]["content_view"],
        "lifecycle_environment": entries[0]["lifecycle_environment"],
        "content_view_environments": entries,
    }
    return {**HOST, "content_facet_attributes": facet}


TWO = (
    ("Production/RHEL10", 11, "RHEL10", 3, "Production"),
    ("Production/Extra", 13, "Extra", 3, "Production"),
)


class TestSeveralContentViews(Base):
    H = "host1.example.org"

    def host(self, *pairs):
        ROUTES[f"/api/hosts/{self.H}"] = host_with_pairs(*pairs)

    def asked(self, path):
        """The (content_view_id, environment_id) of every request to PATH."""
        out = []
        for entry in Handler.log:
            if entry["path"] == path:
                query = urllib.parse.parse_qs(entry["query"])
                out.append((query["content_view_id"][0], query["environment_id"][0]))
        return out

    def asked_versions(self, path):
        """The content_view_version_id of every request to PATH."""
        return [
            urllib.parse.parse_qs(entry["query"])["content_view_version_id"][0]
            for entry in Handler.log
            if entry["path"] == path
        ]

    def test_host_repos_reads_every_pair_of_the_host(self):
        self.host(*TWO)
        ROUTES["/katello/api/repositories"] = listing([REPO])
        result = self.ok("host-repos", self.H)
        self.assertEqual(
            self.asked("/katello/api/repositories"), [("11", "3"), ("13", "3")]
        )
        self.assertNotIn("items", result)  # not one flat list that hides the other pair
        groups = result["content_view_environments"]
        self.assertEqual(
            [g["content_view_environment"] for g in groups],
            ["Production/RHEL10", "Production/Extra"],
        )
        self.assertEqual([g["content_view"] for g in groups], ["RHEL10", "Extra"])
        self.assertTrue(all(g["items"] for g in groups))

    def test_a_host_with_one_pair_keeps_the_flat_reply(self):
        self.host(TWO[0])
        ROUTES["/katello/api/repositories"] = listing([REPO])
        result = self.ok("host-repos", self.H)
        self.assertEqual(result["content_view"], "RHEL10")
        self.assertIn("items", result)
        self.assertNotIn("content_view_environments", result)
        self.assertNotIn("content_view_environment", result)

    def test_a_host_with_too_many_pairs_is_refused_not_answered_in_part(self):
        many = tuple(
            (f"Production/V{n}", 20 + n, f"V{n}", 3, "Production")
            for n in range(sr.MAX_PAIRS + 1)
        )
        self.host(*many)
        for argv in (("host-repos", self.H), ("installable", self.H, "uv")):
            code, _, err = self.run_cli(*argv)
            self.assertEqual(code, 1, argv)
            self.assertIn("--pair", err)
            self.assertIn("Production/V0", err)  # it names what the host has
        self.assertEqual(self.paths(), [f"/api/hosts/{self.H}"] * 2)  # nothing listed

    def test_pair_reads_one_pair_and_rejects_an_unknown_label(self):
        self.host(*TWO)
        ROUTES["/katello/api/repositories"] = listing([REPO])
        result = self.ok("host-repos", self.H, "--pair", "Production/Extra")
        self.assertEqual(self.asked("/katello/api/repositories"), [("13", "3")])
        self.assertEqual(result["content_view"], "Extra")
        code, _, err = self.run_cli("host-repos", self.H, "--pair", "Nope/Nothing")
        self.assertEqual(code, 1)
        self.assertIn("Production/RHEL10", err)

    def test_installable_reads_every_pair_and_remembers_the_package_endpoint(self):
        self.host(*TWO)
        ROUTES["/katello/api/packages"] = listing(
            [{"id": 1, "nvra": "foo-1-1.x86_64", "name": "foo", "version": "1"}]
        )
        result = self.ok("installable", self.H, "foo")
        self.assertEqual(self.asked_versions("/katello/api/packages"), ["1011", "1013"])
        self.assertEqual(
            self.paths().count("/katello/api/rpms"), 1
        )  # one 404, not one per pair
        groups = result["content_view_environments"]
        self.assertEqual([g["content_view_version"] for g in groups], ["1.0", "2.0"])

    def test_installable_filters_by_version_not_by_the_ignored_view_and_environment(
        self,
    ):
        # Katello's package list ignores content_view_id, and environment_id only
        # narrows the Library: sending them listed every package of the organisation.
        self.host(TWO[0])
        ROUTES["/katello/api/packages"] = listing([])
        self.ok("installable", self.H, "foo")
        query = urllib.parse.parse_qs(Handler.log[-1]["query"])
        self.assertEqual(query["content_view_version_id"], ["1011"])
        self.assertNotIn("content_view_id", query)
        self.assertNotIn("environment_id", query)

    def test_installable_refuses_a_pair_without_a_version_rather_than_list_everything(
        self,
    ):
        self.host(*TWO)
        for entry in ROUTES[f"/api/hosts/{self.H}"]["content_facet_attributes"][
            "content_view_environments"
        ]:
            del entry["content_view"]["content_view_version_id"]
        code, _, err = self.run_cli("installable", self.H, "foo")
        self.assertEqual(code, 1)
        self.assertIn("content view version", err)
        self.assertIn("Production/RHEL10", err)  # it names the pair
        self.assertEqual(self.paths(), [f"/api/hosts/{self.H}"])  # nothing listed

    def test_installable_returns_the_paging_envelope(self):
        self.host(TWO[0])
        ROUTES["/katello/api/packages"] = {
            "total": 400,
            "subtotal": 45,
            "results": [
                {"id": n, "nvra": f"foo-{n}-1.x86_64", "name": "foo", "version": str(n)}
                for n in range(20)
            ],
        }
        result = self.ok("installable", self.H, "foo", "--limit", "20")
        self.assertEqual(
            (result["total"], result["matching"], result["page"], result["per_page"]),
            (400, 45, 1, 20),
        )
        self.assertEqual(result["next_page"], 2)
        self.assertEqual(len(result["items"]), 20)
        self.assertEqual(
            self.ok("installable", self.H, "foo", "--limit", "20", "--page", "3")[
                "next_page"
            ],
            None,
        )

    def test_installable_page_is_passed_on_to_satellite(self):
        self.host(TWO[0])
        ROUTES["/katello/api/packages"] = listing([])
        self.ok("installable", self.H, "foo", "--limit", "7", "--page", "2")
        query = urllib.parse.parse_qs(Handler.log[-1]["query"])
        self.assertEqual((query["per_page"], query["page"]), (["7"], ["2"]))


class TestApiText(Base):
    def test_the_text_of_an_api_error_is_masked(self):
        for status, body in (
            (
                400,
                {
                    "error": {
                        "message": "bad repository https://user:pw@cdn.example.org/x"
                    }
                },
            ),
            (500, {"error": {"message": "failed with password=hunter2 for the sync"}}),
            (422, {"displayMessage": "token='two words here' was refused"}),
            (
                403,
                {"error": {"message": "denied for https://svc:s3cret@h.example.org/"}},
            ),
        ):
            ROUTES["/api/status"] = (status, body)
            code, _, err = self.run_cli("status")
            self.assertEqual(code, 1, status)
            for secret in ("pw@", "hunter2", "two words", "here", "s3cret"):
                self.assertNotIn(secret, err, f"{status}: {secret}")
            self.assertIn("[redacted]", err, status)
            self.sleeps.clear()
            Handler.log.clear()

    def test_a_secret_is_masked_before_the_message_is_cut(self):
        # a URL credential needs its closing "@" to be recognised: cut at 200 characters first and the
        # "@" is gone, so the password would be printed unmasked
        message = "x" * 180 + " see https://user:SUPERSECRET@cdn.example.org/path"
        self.assertNotIn("@", message[:200])  # the cut falls inside the credential
        ROUTES["/api/status"] = (400, {"error": {"message": message}})
        code, _, err = self.run_cli("status")
        self.assertEqual(code, 1)
        for fragment in ("SUPER", "SECRET", "user:S"):
            self.assertNotIn(fragment, err)


class TestFreeText(Base):
    """Text that people typed in Satellite is masked wherever it reaches the output."""

    def test_a_task_summary_is_masked_before_it_is_cut(self):
        task_input = "x" * 165 + " https://user:SUPERSECRET@cdn.example.org/repo"
        joined = "Synchronize " + task_input
        # the premise: the cut at 200 characters falls inside the password, before the "@"
        self.assertIn("SUPER", joined[:200])
        self.assertNotIn("@", joined[:200])
        ROUTES["/foreman_tasks/api/tasks"] = listing(
            [
                {
                    "id": "a",
                    "label": "Actions::Katello::Repository::Sync",
                    "state": "stopped",
                    "result": "error",
                    "started_at": "2026-11-04 21:00:00 -0500",
                    "humanized": {"action": "Synchronize", "input": task_input},
                }
            ]
        )
        result = self.ok("tasks")
        summary = result["items"][0]["summary"]
        for fragment in ("SUPER", "SECRET", "user:S"):
            self.assertNotIn(fragment, summary)

    def test_task_inputs_with_quoted_secrets_are_masked(self):
        ROUTES["/foreman_tasks/api/tasks"] = listing(
            [
                {
                    "id": "a",
                    "humanized": {
                        "action": "Update",
                        "input": "upstream password='alpha beta' for repo",
                    },
                }
            ]
        )
        summary = self.ok("tasks")["items"][0]["summary"]
        self.assertNotIn("alpha", summary)
        self.assertNotIn("beta", summary)

    def test_descriptions_and_names_are_masked(self):
        ROUTES["/api/organizations"] = listing([ORG])
        ROUTES["/katello/api/environments"] = listing(
            [
                {
                    "id": 3,
                    "name": "Production",
                    "description": "synced with token='two words'",
                    "prior": {"name": "Library"},
                }
            ]
        )
        env = self.ok("lifecycle-envs")["items"][0]
        self.assertNotIn("two", env["description"])
        self.assertNotIn("words", env["description"])
        ROUTES["/katello/api/content_views"] = listing([{"id": 54, "name": "RH-10"}])
        ROUTES["/katello/api/content_view_versions"] = listing(
            [
                {
                    "id": 1,
                    "version": "65.0",
                    "description": "promoted https://svc:s3cret@h.example.org/x",
                }
            ]
        )
        version = self.ok("cv-versions", "RH-10")["items"][0]
        self.assertNotIn("s3cret", version["description"])
        self.assertEqual(version["version"], "65.0")  # ordinary values are untouched

    def test_ordinary_text_is_left_alone(self):
        text = "Red Hat Enterprise Linux 10 for x86_64 - BaseOS Kickstart 10.1"
        self.assertEqual(sr.text_of(text), text)
        self.assertEqual(sr.text_of(42), 42)
        self.assertIsNone(sr.text_of(None))
        self.assertEqual(sr.name_of({"name": "Production"}), "Production")


class TestPackageOrder(Base):
    # cases from rpm's own test suite for rpmvercmp (tests/rpmvercmp.at)
    CASES = (
        ("1.0", "1.0", 0),
        ("1.0", "2.0", -1),
        ("2.0", "1.0", 1),
        ("2.0.1", "2.0.1", 0),
        ("2.0", "2.0.1", -1),
        ("2.0.1", "2.0", 1),
        ("2.0.1a", "2.0.1a", 0),
        ("2.0.1a", "2.0.1", 1),
        ("2.0.1", "2.0.1a", -1),
        ("5.5p1", "5.5p2", -1),
        ("5.5p10", "5.5p1", 1),
        ("10xyz", "10.1xyz", -1),
        ("10.1xyz", "10xyz", 1),
        ("xyz10", "xyz10.1", -1),
        ("xyz.4", "xyz.4", 0),
        ("xyz.4", "8", -1),
        ("8", "xyz.4", 1),
        ("1.0~rc1", "1.0", -1),
        ("1.0", "1.0~rc1", 1),
        ("1.0~rc1", "1.0~rc2", -1),
        ("1.0^", "1.0", 1),
        ("1.0", "1.0^", -1),
        ("1.0^git1", "1.0^git2", -1),
        ("1.0^git1", "1.01", -1),
        ("1.9", "1.10", -1),
        ("1.010", "1.10", 0),
    )

    def test_rpmvercmp_matches_rpm(self):
        for a, b, want in self.CASES:
            self.assertEqual(sr.rpmvercmp(a, b), want, f"{a} vs {b}")
            self.assertEqual(sr.rpmvercmp(b, a), -want, f"{b} vs {a}")

    def test_installable_is_newest_first_by_epoch_version_and_release(self):
        ROUTES["/api/hosts/h.example.org"] = HOST
        names = [
            ("0", "1.9", "1.el10"),
            ("0", "1.10", "1.el10"),
            ("0", "1.10", "10.el10"),
            ("0", "1.10", "2.el10"),
            ("1", "0.5", "1.el10"),
            ("0", "1.2~rc1", "1.el10"),
        ]
        ROUTES["/katello/api/packages"] = listing(
            [
                {
                    "id": n,
                    "name": "foo",
                    "epoch": e,
                    "version": v,
                    "release": r,
                    "nvra": f"foo-{v}-{r}.x86_64",
                }
                for n, (e, v, r) in enumerate(names)
            ]
        )
        result = self.ok("installable", "h.example.org", "foo")
        order = [(i["epoch"], i["version"], i["release"]) for i in result["items"]]
        self.assertEqual(
            order,
            [
                ("1", "0.5", "1.el10"),  # the epoch outranks every version
                ("0", "1.10", "10.el10"),  # 10 is newer than 2, not older
                ("0", "1.10", "2.el10"),
                ("0", "1.10", "1.el10"),
                ("0", "1.9", "1.el10"),  # 1.9 is older than 1.10
                ("0", "1.2~rc1", "1.el10"),
            ],
        )
        self.assertIn("newest first", result["note"])


class TestHostGroupParameters(Base):
    def group(self, total):
        ROUTES["/api/hostgroups"] = listing([{"id": 5, "title": "base/services"}])
        ROUTES["/api/hostgroups/5"] = {"id": 5, "title": "base/services"}
        ROUTES["/api/hostgroups/5/parameters"] = {
            "total": total,
            "subtotal": total,
            "results": [{"name": f"p{n}", "value": "x"} for n in range(50)],
        }

    def test_more_than_one_page_of_parameters_is_reported_not_hidden(self):
        self.group(120)
        result = self.ok("hostgroup", "base/services")
        self.assertEqual(len(result["parameters"]), 50)
        self.assertEqual(result["parameters_total"], 120)
        self.assertEqual(result["parameters_next_page"], 2)
        self.assertIn("pass --page", result["note"])
        self.assertIn("page=1", Handler.log[-1]["query"])

    def test_page_reaches_the_rest(self):
        self.group(120)
        result = self.ok("hostgroup", "base/services", "--page", "3")
        self.assertIn("page=3", Handler.log[-1]["query"])
        self.assertEqual(result["parameters_page"], 3)
        self.assertIsNone(result["parameters_next_page"])
        self.assertNotIn("pass --page", result["note"])

    def test_a_short_list_has_no_next_page(self):
        self.group(12)
        result = self.ok("hostgroup", "base/services")
        self.assertEqual(result["parameters_total"], 12)
        self.assertIsNone(result["parameters_next_page"])


class TestMasking(unittest.TestCase):
    def test_redact_json_by_key_and_hidden_flag(self):
        self.assertEqual(
            sr.redact_json({"value": "v", "hidden_value?": True})["value"], "[redacted]"
        )
        data = {
            "name": "x",
            "root_pass": "a",
            "nested": [
                {"api_key": "k", "ok": "fine"},
                {"value": "v", "hidden_value": True},
            ],
            "gpg_key": "GPG-RedHat",
            "empty_password": "",
        }
        out = sr.redact_json(data)
        self.assertEqual(out["root_pass"], "[redacted]")
        self.assertEqual(out["nested"][0], {"api_key": "[redacted]", "ok": "fine"})
        self.assertEqual(out["nested"][1]["value"], "[redacted]")
        self.assertEqual(out["gpg_key"], "GPG-RedHat")
        self.assertEqual(out["empty_password"], "")

    def test_every_common_crypt_hash_form_is_masked_without_a_keyword(self):
        b64 = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789./"
        hashes = (
            "$1$" + "salt1234$" + b64[:22],  # MD5
            "$5$" + "saltsalt$" + b64[:43],  # SHA-256
            "$5$rounds=1000$" + "saltsalt$" + b64[:43],
            "$6$" + "saltsalt$" + b64 + b64[:22],  # SHA-512
            "$6$rounds=656000$" + "saltsalt$" + b64 + b64[:22],
            "$y$j9T$" + "saltsalt1234$" + b64[:43],  # yescrypt
            "$gy$j9T$" + "saltsalt1234$" + b64[:43],
            "$2b$12$" + b64[:53],  # bcrypt
            "$2y$10$" + b64[:53],
            "$7$C6..../....SodiumChloride$" + b64[:43],  # scrypt
        )
        for h in hashes:
            for text in (h, f"root:{h}:19000:0:99999:7:::", f"user = {h} end"):
                masked, count = sr.mask_text(text)
                self.assertGreaterEqual(count, 1, text)
                self.assertNotIn("abcdefghij", masked, text)
                self.assertNotIn("saltsalt", masked, text)

    def test_text_with_dollar_signs_that_is_not_a_hash_is_left_alone(self):
        for text in (
            "price is $5 or $6 each",
            "cost $1$2$3",
            "echo $6$HOME",
            "$y$ is not a hash",
            "awk '{print $2$3}'",
        ):
            self.assertEqual(sr.mask_text(text), (text, 0), text)

    def test_quoted_literals_are_masked_as_a_whole(self):
        cases = (
            "password='alpha beta'",
            'password="alpha beta"',
            "password = 'alpha beta gamma'",
            'password="alpha \\"beta\\" gamma"',  # an escaped quote inside the literal
            "password='alpha \\'beta\\' gamma'",
            'secret: "two words"',
            "token='one two three'",
            '{"password": "alpha beta"}',
            'curl -u "admin:alpha beta" https://example.org/',
            "curl --user 'admin:alpha beta' https://example.org/",
            'rootpw --plaintext "alpha beta"',
            "password='alpha beta",  # opened and never closed: masked to the end of the line
            'secret: "alpha beta gamma',
        )
        for text in cases:
            masked, count = sr.mask_text(text)
            self.assertGreaterEqual(count, 1, text)
            for word in ("alpha", "beta", "gamma", "two", "words", "one", "three"):
                self.assertNotIn(word, masked.replace("[redacted]", ""), text)
            self.assertIn("[redacted]", masked, text)
        self.assertEqual(
            sr.mask_text("password='alpha beta'")[0], "password='[redacted]'"
        )

    def test_private_key_blocks_of_every_kind_are_masked(self):
        block = "-----BEGIN {0} PRIVATE KEY{1}-----\nlQOYBF8SECRETBASE64==\n=abcd\n-----END {0} PRIVATE KEY{1}-----"
        for kind, tail in (
            ("OPENSSH", ""),
            ("RSA", ""),
            ("EC", ""),
            ("ENCRYPTED", ""),
            ("PGP", " BLOCK"),  # a PGP block ends "KEY BLOCK-----", not "KEY-----"
            ("", ""),
        ):
            text = "echo before\n" + block.format(kind, tail) + "\necho after\n"
            masked, count = sr.mask_text(text)
            self.assertNotIn("SECRETBASE64", masked, kind)
            self.assertIn("echo before", masked)
            self.assertIn("echo after", masked)
            self.assertEqual(count, 1, kind)
        # a public block is not a secret
        public = "-----BEGIN PGP PUBLIC KEY BLOCK-----\nabc\n-----END PGP PUBLIC KEY BLOCK-----"
        self.assertEqual(sr.mask_text(public), (public, 0))

    def test_a_private_key_block_that_never_closes_is_masked_to_the_end(self):
        for header in ("RSA PRIVATE KEY", "PGP PRIVATE KEY BLOCK"):
            text = f"echo before\n-----BEGIN {header}-----\nSECRETBASE64\nmore lines"
            masked, count = sr.mask_text(text)
            self.assertNotIn("SECRETBASE64", masked, header)
            self.assertNotIn("more lines", masked, header)
            self.assertTrue(masked.startswith("echo before"), header)
            self.assertEqual(count, 1, header)

    def test_two_blocks_in_one_text_are_both_masked(self):
        one = "-----BEGIN RSA PRIVATE KEY-----\nAAA\n-----END RSA PRIVATE KEY-----"
        two = "-----BEGIN PGP PRIVATE KEY BLOCK-----\nBBB\n-----END PGP PRIVATE KEY BLOCK-----"
        masked, count = sr.mask_text(f"{one}\nkeep me\n{two}\n")
        self.assertEqual((count, "AAA" in masked, "BBB" in masked), (2, False, False))
        self.assertIn("keep me", masked)

    def test_options_with_the_value_after_a_space_are_masked(self):
        cases = (
            "useradd --password hunter2 bob",
            "gpg --passphrase hunter2 --batch",
            "gpg --passphrase=hunter2 --batch",
            "passphrase: hunter2",
            'x --password "alpha beta" y',
            "x --secret 'alpha beta' y",
            "tool --api-key hunter2",
            "tool --token hunter2",
        )
        for text in cases:
            masked, count = sr.mask_text(text)
            self.assertGreaterEqual(count, 1, text)
            for word in ("hunter2", "alpha", "beta"):
                self.assertNotIn(word, masked, text)
        masked = sr.mask_text("gpg --passphrase hunter2 --batch")[0]
        self.assertIn("--batch", masked)  # the next option is not eaten

    def test_options_that_only_name_a_file_or_flag_are_left_alone(self):
        for text in (
            "x --password-file /etc/secret.txt",
            "x --token-file /run/token",
            "x --secret-name foo",
            "x --password --verbose",
            "x --password <%= @pw %>",
            "x --password $PW",
        ):
            self.assertEqual(sr.mask_text(text), (text, 0), text)

    def test_well_known_token_shapes_are_masked_anywhere(self):
        for secret in (
            "ghp_" + "a1B2c3D4e5" * 4,
            "github_pat_" + "a1B2c3D4e5" * 4,
            "AKIAIOSFODNN7EXAMPLE",
            "xoxb-1234567890-abcdefghij",
            "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJlLXRlc3Q",
        ):
            masked, count = sr.mask_text(
                f"curl --silent https://x.example.org/{secret}/y"
            )
            self.assertNotIn(secret, masked, secret)
            self.assertEqual(count, 1, secret)
        text = "Red Hat Enterprise Linux 10 for x86_64 - BaseOS Kickstart 10.1"
        self.assertEqual(sr.mask_text(text), (text, 0))

    # the many shapes in which a root or user password turns up in a kickstart, preseed, cloud-init or shell snippet
    PW = "Hunter2Value"
    HIDDEN = (
        "rootpw --plaintext {PW}",
        "rootpw {PW}",
        'rootpw --plaintext "{PW} two"',
        "user --name=bob --password={PW} --plaintext",
        "sshpw --username=root {PW} --plaintext",
        "bootloader --password={PW}",
        'echo "root:{PW}" | chpasswd',
        "echo root:{PW} | chpasswd",
        'chpasswd <<< "root:{PW}"',
        "printf 'root:{PW}\\n' | chpasswd",
        "chpasswd <<EOF\nroot:{PW}\nbob:{PW}2\nEOF\necho after",
        "echo {PW} | passwd --stdin root",
        'echo "{PW}" | passwd --stdin root',
        "usermod --password {PW} root",
        "useradd -p {PW} bob",
        "usermod -p '{PW} x' root",
        "ipmitool -H bmc -U admin -P {PW} power status",
        "sshpass -p {PW} ssh root@host",
        "sshpass -p '{PW} x' ssh root@host",
        "mysql -uroot -p{PW} -e 'select 1'",
        "ldapsearch -x -D cn=admin -w {PW}",
        "ldapsearch -w '{PW} y'",
        "export ROOT_PASSWORD={PW}",
        "ROOT_PASS='{PW} x'",
        "root_pass: {PW}",
        "DB_PASSWORD: {PW}",
        "db-password={PW}",
        "my.secret={PW}",
        "wpa_psk={PW}",
        "d-i passwd/root-password password {PW}",
        "d-i passwd/root-password-again password {PW}",
        "d-i passwd/user-password password {PW} with space",
        "password: {PW}",
        "chpasswd:\n  list: |\n    root:{PW}\n    bob:{PW}\n  expire: false",
        'chpasswd: {{ list: "root:{PW}", expire: False }}',
        "<user_password>{PW}</user_password>",
        "<Password>\n<Value>{PW}</Value>\n</Password>",
        "<Password><Value>{PW}</Value></Password>",
    )
    # ordinary text that merely mentions these words must come through unchanged
    PLAIN = (
        "passwd -l root",
        "chpasswd --crypt-method SHA512 < /root/list",
        "echo 'hello world' | tee /etc/motd",
        "usermod -L root",
        "bypass=yes",
        "compass: north",
        "password-file: /etc/x",
        "token_file=/run/t",
        "PASSWORD_FILE=/etc/p",
        "d-i passwd/make-user boolean true",
        "d-i passwd/root-login boolean false",
        "<password_policy>strong</password_policy>",
        "<Passwords></Passwords>",
        "ssh -p 22 host",
        "ipmitool -H bmc -p 623 power status",
        "mysql -u root -e 'select 1'",
        "mysql -h db -P 3306",
        "ldapsearch -x -b dc=x",
        "sshpass -V",
        "rootpw --lock",
        "rootpw --iscrypted <%= root_pass %>",
        "password=<%= @x %>",
        "password: $PASS",
        "echo $USER | chpasswd",
        "list: [a, b]",
        "Red Hat Enterprise Linux 10 for x86_64 - BaseOS Kickstart 10.1",
    )

    def test_a_password_in_any_common_provisioning_form_is_masked(self):
        for template in self.HIDDEN:
            text = template.format(PW=self.PW)
            masked, count = sr.mask_text(text)
            self.assertNotIn("Hunter2", masked, text)
            self.assertGreaterEqual(count, 1, text)

    def test_ordinary_provisioning_text_is_left_alone(self):
        for text in self.PLAIN:
            self.assertEqual(sr.mask_text(text), (text, 0), text)

    def test_the_text_around_a_masked_password_survives(self):
        pw = self.PW
        cases = (
            (f'echo "root:{pw}" | chpasswd', 'echo "root:[redacted]" | chpasswd'),
            (f"chpasswd <<< 'root:{pw}'", "chpasswd <<< 'root:[redacted]'"),
            (
                f"echo {pw} | passwd --stdin root",
                "echo [redacted] | passwd --stdin root",
            ),
            (
                f"d-i passwd/root-password password {pw}",
                "d-i passwd/root-password password [redacted]",
            ),
            (f"export ROOT_PASSWORD={pw}", "export ROOT_PASSWORD=[redacted]"),
            (
                f"<user_password>{pw}</user_password>",
                "<user_password>[redacted]</user_password>",
            ),
            (
                f"sshpw --username=root {pw} --plaintext",
                "sshpw --username=root [redacted] --plaintext",
            ),
        )
        for text, want in cases:
            self.assertEqual(sr.mask_text(text)[0], want, text)
        heredoc = f"echo before\nchpasswd <<EOF\nroot:{pw}\nbob:{pw}\nEOF\necho after\n"
        masked = sr.mask_text(heredoc)[0]
        self.assertEqual(
            masked, "echo before\nchpasswd <<EOF\n[redacted]\nEOF\necho after\n"
        )
        cloud = f"chpasswd:\n  list: |\n    root:{pw}\n  expire: false\nruncmd: []\n"
        self.assertEqual(
            sr.mask_text(cloud)[0],
            "chpasswd:\n  list: |\n[redacted]\n  expire: false\nruncmd: []\n",
        )

    def test_adversarial_text_cannot_make_the_masking_slow(self):
        # patterns that rescan the rest of the text from every match are quadratic: the first versions of the
        # chpasswd here-document and `user:password | chpasswd` patterns were. A very generous bound, so that
        # only a real regression (seconds, not milliseconds) fails it.
        shapes = (
            "chpasswd <<EOF\nroot:x\n" * 8000,
            "a:" * 30000,
            "echo a | b | c | passwd\n" * 8000,
            "chpasswd:\n  list: |\n    a:b\n" * 8000,
            f"{DASHES}BEGIN RSA PRIVATE KEY{DASHES}\nabc\n" * 8000,
            f"{DASHES}BEGIN PGP SECRET KEY BLOCK{DASHES}\nabc\n" * 8000,
            ("password='" + "a b " * 20 + "'\n") * 4000,
            "ipmitool -H bmc -U admin -P " * 8000,
            "useradd -p " * 8000,
            "https://user:" * 8000,
        )
        for text in shapes:
            started = time.perf_counter()
            sr.mask_text(text)
            self.assertLess(time.perf_counter() - started, 5.0, text[:40])

    def test_passphrase_is_a_secret_key_name(self):
        out = sr.redact_json({"passphrase": "x", "gpg_passphrase": "y", "name": "z"})
        self.assertEqual(
            out,
            {"passphrase": "[redacted]", "gpg_passphrase": "[redacted]", "name": "z"},
        )

    def test_quoted_references_and_empty_values_are_left_alone(self):
        for text in (
            "password=\"<%= @host.param('x') %>\"",
            'password="$PASS"',
            "token='${TOKEN}'",
            'password=""',
            "password='[redacted]'",
        ):
            self.assertEqual(sr.mask_text(text), (text, 0), text)

    def test_mask_text_keeps_references(self):
        text = "password=<%= x %>\nrootpw --plaintext $PASS\ntoken=${TOKEN}\n"
        self.assertEqual(sr.mask_text(text), (text, 0))

    def test_pgp_secret_key_block_is_masked(self):
        # GnuPG exports secret keys as "PGP SECRET KEY BLOCK", not "PRIVATE KEY BLOCK".
        # Both with and without an END line must be masked.
        for content in (
            "-----BEGIN PGP SECRET KEY BLOCK-----\nlQOYBF8SECRETBASE64==\n-----END PGP SECRET KEY BLOCK-----",
            "-----BEGIN PGP SECRET KEY BLOCK-----\nlQOYBF8SECRETBASE64==",  # no END line
        ):
            masked, count = sr.mask_text(content)
            self.assertNotIn("SECRETBASE64", masked, content)
            self.assertGreaterEqual(count, 1, content)
        # a PGP public key block must still be left alone
        public = "-----BEGIN PGP PUBLIC KEY BLOCK-----\nabc\n-----END PGP PUBLIC KEY BLOCK-----"
        self.assertEqual(sr.mask_text(public), (public, 0))

    def test_ipmitool_and_useradd_short_option_passwords_are_masked(self):
        for text in (
            "ipmitool -H bmc -U admin -P hunter2 power status",
            "ipmitool -H bmc -U admin -P 'hunter2 x' power status",
            "useradd -p hunter2 bob",
            "useradd -m -p 'hunter2' bob",
            "usermod -p hunter2 root",
        ):
            masked, count = sr.mask_text(text)
            self.assertNotIn("hunter2", masked, text)
            self.assertGreaterEqual(count, 1, text)
        # ipmitool's lowercase -p is a port number, not a password
        for text in (
            "ipmitool -H bmc -p 623 power status",
            "useradd -m bob",
        ):
            self.assertEqual(sr.mask_text(text), (text, 0), text)

    def test_url_credential_password_containing_a_slash_is_masked(self):
        for text, secret in (
            ("https://user:pa/ss@host/x", "pa/ss"),
            ("git clone https://svc:top/secret@repo.example.org/f", "top/secret"),
            ("https://user:pa:ss@host/x", "pa:ss"),  # colon in password
        ):
            masked, _count = sr.mask_text(text)
            self.assertNotIn(secret, masked, text)
            self.assertIn("@", masked, text)
        # host:port/path must not be treated as a credential
        for text in (
            "https://host:8080/path?e=a@b.com",
            "mailto:me@example.org",
        ):
            self.assertEqual(sr.mask_text(text), (text, 0), text)

    def test_psk_and_pwd_are_treated_as_secret_names(self):
        for text in (
            "wpa_psk=hunter2",
            "psk: hunter2",
            "my_pwd=hunter2",
        ):
            masked, count = sr.mask_text(text)
            self.assertNotIn("hunter2", masked, text)
            self.assertGreaterEqual(count, 1, text)

    def test_ldap_and_grub_hashes_are_masked(self):
        for hashed in (
            "{SSHA}abcdefghijklmnop==",
            "{SHA256}abcdefghijklmnop==",
            "{SMD5}abcdefghijklmnop==",
            "grub.pbkdf2.sha512.10000." + "AB12" * 20,
        ):
            masked, _count = sr.mask_text(f"userPassword: {hashed}")
            self.assertNotIn(hashed[6:16], masked, hashed)
            self.assertIn("[redacted hash]", masked, hashed)


if __name__ == "__main__":
    unittest.main()
