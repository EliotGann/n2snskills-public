"""Tests for skills/n2sn-docs/scripts/n2sn_docs.py (and its n2sn-docs.sh wrapper).

n2sn_docs.py is called in the same process with a made-up site file, a made-up token file and a fake transport and
clock that record the requests. The expected requests and output are those of the bash script it replaced, checked
against it with a stub curl before it was removed (74 commands) and against the real docs service. No network, no
real credentials, standard library only:

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

import base64
import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

if not hasattr(dt, "UTC"):  # added in Python 3.11
    raise unittest.SkipTest("n2sn_docs.py needs Python 3.11 or newer")

_SKILL = Path(__file__).resolve().parents[1] / "skills" / "n2sn-docs"
_spec = importlib.util.spec_from_file_location(
    "n2sn_docs_under_test", _SKILL / "scripts" / "n2sn_docs.py"
)
docs = importlib.util.module_from_spec(_spec)
sys.modules["n2sn_docs_under_test"] = docs
_spec.loader.exec_module(docs)

SITE = "DOCS_API_URL=https://docs.example.bnl.gov\nDOCS_TOKEN_SUBPATH=docs/token\nDOCS_TOKEN_HELPER=docs-helper.sh\n"
BASE = "https://docs.example.bnl.gov"
NOW = 1_794_000_000


def _b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


def make_token(**claims) -> str:
    return f"{_b64({'alg': 'none'})}.{_b64(claims)}.sig"


class FakeClock:
    def now_ns(self) -> int:
        return NOW * 10**9

    def sleep(self, seconds: float) -> None:
        pass


def answer(status=200, body="", ctype="application/json"):
    return (
        status,
        body.encode() if isinstance(body, str) else body,
        {"content-type": ctype},
    )


class FakeTransport:
    """One answer per call, the last repeated. A string is a failed connection, an Exception is raised."""

    def __init__(self, *answers):
        self.answers = answers or (answer(200, "{}"),)
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url, headers, timeout, body=None):
        self.calls.append((url, headers))
        item = self.answers[min(len(self.calls), len(self.answers)) - 1]
        if isinstance(item, str):
            raise ConnectionError(item)
        if isinstance(item, Exception):
            raise item
        return item

    def urls(self):
        return [c[0] for c in self.calls]


HTML = (
    "<html><head><style>x{}</style></head><body><nav>menu</nav><main><div>Home &gt; Page</div><article>"
    '<h1>Title<a class="headerlink" href="#t">&para;</a></h1><p>Some   text &amp; <b>bold</b> words.</p>'
    '<pre>line1\n    indented\n  <span>x</span></pre><img src="../_images/pic.png">'
    '<a href="../assets/deck.pdf">deck</a><a href="_static/x.css">css</a>'
    '<a href="/docs/_downloads/a/file.zip?x=1">z</a></article></main><footer>f</footer></body></html>'
)
LOGIN = '<html><script>$Config={"urlPost":"https://login.microsoftonline.com/x"}</script></html>'
MD_WITH_ASSETS = "# Title\n\n```{pdf-slides} ../assets/deck.pdf\n```\n"
MD_PLAIN = "# Plain\n\nNo assets here.\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="docs-test-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.site_file = self.root / "nsls2.env"
        self.site_file.write_text(SITE)
        creds = self.root / "creds" / "docs"
        creds.mkdir(parents=True)
        self.token_file = creds / "token"
        self.token = make_token(
            exp=NOW + 7200, aud="api://docs", roles=["Docs.Read", "X"]
        )
        self.token_file.write_text(self.token)
        self.tmp = self.root / "tmp"
        self.tmp.mkdir()
        patcher = mock.patch.dict(
            os.environ,
            {"N2SN_CREDS_DIR": str(self.root / "creds"), "TMPDIR": str(self.tmp)},
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def cli(self, *argv: str, fake: FakeTransport | None = None):
        fake = fake or FakeTransport()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = docs.run(
                list(argv), site_file=self.site_file, transport=fake, clock=FakeClock()
            )
        return code, out.getvalue(), err.getvalue(), fake


class Status(Base):
    def test_a_valid_token_shows_the_audience_the_time_left_and_the_roles(self):
        _, out, _, fake = self.cli("status")
        self.assertEqual(
            out,
            "Token mounted (aud=api://docs), valid for 120 min; roles: Docs.Read,X.\n",
        )
        self.assertEqual(fake.calls, [])

    def test_each_state_of_the_token_file(self):
        cases = [
            (
                None,
                "No docs token is mounted. Ask the user to run docs-helper.sh on the host, then retry.\n",
            ),
            (
                "not-a-token",
                "Token file present but unreadable. Ask the user to run docs-helper.sh on the host, then retry.\n",
            ),
            ("", "Token file present but unreadable."),
            (make_token(aud="x"), "Token file present.\n"),
            (
                make_token(exp=NOW - 600),
                "Token has expired (10 min ago). Ask the user to run docs-helper.sh on the host.\n",
            ),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                if text is None:
                    self.token_file.unlink()
                else:
                    self.token_file.write_text(text)
                _, out, _, _ = self.cli("status")
                self.assertTrue(out.startswith(expected.rstrip("\n")), out)

    def test_roles_default_to_none(self):
        self.token_file.write_text(make_token(exp=NOW + 7200))
        self.assertIn("aud=?", self.cli("status")[1])
        self.assertIn("roles: none.", self.cli("status")[1])

    def test_status_takes_no_arguments(self):
        self.assertEqual(self.cli("status", "x")[0], 2)


class Lookups(Base):
    def test_toc_and_search_request_the_api_paths_with_the_token_and_json(self):
        code, out, _, fake = self.cli(
            "toc", fake=FakeTransport(answer(200, '{"docs":[{"title":"A"}]}'))
        )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"docs": [{"title": "A"}]})
        self.assertEqual(fake.urls(), [f"{BASE}/chat/api/v1/search/toc"])
        headers = fake.calls[0][1]
        self.assertEqual(
            (headers["Authorization"], headers["Accept"]),
            (f"Bearer {self.token}", "application/json"),
        )

    def test_search_encodes_the_query_and_defaults_top_k_to_ten(self):
        _, _, _, fake = self.cli("search", "a&b=c é")
        parts = urllib.parse.urlsplit(fake.urls()[0])
        self.assertEqual(parts.path, "/chat/api/v1/search/")
        self.assertEqual(parts.query, "query=a%26b%3Dc%20%C3%A9&top_k=10")
        _, _, _, fake = self.cli("search", "q", "--top-k", "50")
        self.assertTrue(fake.urls()[0].endswith("&top_k=50"))

    def test_the_token_is_never_in_a_url_or_in_the_output(self):
        _, out, err, fake = self.cli("toc")
        self.assertNotIn(self.token, out + err + "".join(fake.urls()))

    def test_bad_arguments_exit_2_and_make_no_request(self):
        cases = [
            (["toc", "x"], "Usage: n2sn_docs.py"),
            (["search"], "Usage: n2sn_docs.py"),
            (["search", ""], "search query must not be empty"),
            (["search", "q", "--top-k", "0"], "--top-k must be 1..50: 0"),
            (["search", "q", "--top-k", "51"], "--top-k must be 1..50: 51"),
            (["search", "q", "--top-k", "x"], "--top-k must be 1..50: x"),
            (["search", "q", "--top-k"], "--top-k needs a value"),
            (["search", "q", "--bogus"], "unknown option: --bogus"),
            (["doc"], "Usage: n2sn_docs.py"),
            (["doc", "a", "b"], "Usage: n2sn_docs.py"),
            (["asset"], "Usage: n2sn_docs.py"),
            (["asset", "a", "b", "c"], "Usage: n2sn_docs.py"),
            (["bogus"], "Unknown command: bogus"),
        ]
        for argv, text in cases:
            with self.subTest(argv=argv):
                code, _, err, fake = self.cli(*argv)
                self.assertEqual(code, 2)
                self.assertIn(text, err)
                self.assertEqual(fake.calls, [])

    def test_help_needs_no_site_file_or_token(self):
        self.site_file.unlink()
        for argv in ([], ["--help"], ["-h"]):
            code, out, _, fake = self.cli(*argv)
            self.assertEqual((code, fake.calls), (0, []))
            self.assertIn("Usage: n2sn_docs.py COMMAND", out)

    def test_an_empty_answer_prints_nothing(self):
        self.assertEqual(
            self.cli("toc", fake=FakeTransport(answer(200, "")))[:3], (0, "", "")
        )

    def test_a_2xx_answer_that_is_not_json_is_a_login_page_or_unexpected(self):
        code, _, err, _ = self.cli(
            "toc", fake=FakeTransport(answer(200, LOGIN, "text/html"))
        )
        self.assertEqual(code, 1)
        self.assertIn("returned a sign-in page instead of results", err)
        code, _, err, _ = self.cli(
            "toc", fake=FakeTransport(answer(200, "<html>x</html>", "text/html"))
        )
        self.assertEqual(
            (code, "unexpected non-JSON response (HTTP 200)" in err), (1, True)
        )


class Failures(Base):
    def test_auth_and_redirect_answers_say_not_authenticated_and_never_ask_for_a_sign_in_here(
        self,
    ):
        for status in (401, 403):
            code, _, err, _ = self.cli("toc", fake=FakeTransport(answer(status, "")))
            self.assertEqual(code, 1)
            self.assertIn(
                f"Not authenticated to the NSLS-II docs (HTTP {status}: access denied).",
                err,
            )
            self.assertIn("Do not sign in from here.", err)
        _, _, err, _ = self.cli("toc", fake=FakeTransport(answer(302, "")))
        self.assertIn("redirected to a sign-in page (HTTP 302)", err)

    def test_other_errors_show_the_detail_or_the_start_of_the_body(self):
        cases = [
            (
                '{"detail":"Not found"}',
                "The docs request failed (HTTP 404). Not found\n",
            ),
            (
                '{"detail":[{"msg":"bad"}]}',
                'The docs request failed (HTTP 404). [{"msg":"bad"}]\n',
            ),
            (
                "plain body text",
                "The docs request failed (HTTP 404). plain body text\n",
            ),
            (
                '{"detail":null}',
                'The docs request failed (HTTP 404). {"detail":null}\n',
            ),
            ("", "The docs request failed (HTTP 404).\n"),
        ]
        for body, text in cases:
            with self.subTest(body=body):
                code, _, err, _ = self.cli("toc", fake=FakeTransport(answer(404, body)))
                self.assertEqual((code, err), (1, text))

    def test_only_500_characters_of_a_body_are_shown(self):
        _, _, err, _ = self.cli("toc", fake=FakeTransport(answer(500, "x" * 3000)))
        self.assertEqual(err, f"The docs request failed (HTTP 500). {'x' * 500}\n")

    def test_an_unreachable_service_says_why(self):
        cases = [
            (
                "Name or service not known",
                "could not resolve the docs host (DNS lookup failed)",
            ),
            (
                "Connection refused",
                "could not connect to the docs host (connection refused or no route)",
            ),
            ("SSL: handshake failure", "the TLS connection to the docs host failed"),
            ("boom", "could not reach the docs host"),
            (TimeoutError(), "timed out contacting the docs host"),
        ]
        for failure, why in cases:
            with self.subTest(why=why):
                code, _, err, _ = self.cli("toc", fake=FakeTransport(failure))
                self.assertEqual(code, 1)
                self.assertEqual(
                    err,
                    f"The NSLS-II docs service is unreachable — {why}. Check your network/VPN and that {BASE} is up, then retry.\n",
                )

    def test_token_problems_stop_before_any_request_and_point_at_the_helper(self):
        self.token_file.unlink()
        code, _, err, fake = self.cli("toc")
        self.assertEqual(code, 1)
        self.assertIn(
            "Not authenticated to the NSLS-II docs: no token is mounted.", err
        )
        self.assertIn(
            "Ask the user to run docs-helper.sh on the host (do not try to sign in yourself).",
            err,
        )
        self.token_file.write_text("garbage")
        self.assertIn(
            "the mounted token is unreadable or malformed", self.cli("toc")[2]
        )
        self.token_file.write_text(make_token(exp=NOW - 5))
        self.assertIn("has expired (or expires within 120s)", self.cli("toc")[2])
        self.token_file.write_text(make_token(exp=NOW + 100))
        self.assertIn("has expired (or expires within 120s)", self.cli("toc")[2])
        self.assertEqual(fake.calls, [])

    def test_a_site_url_with_a_path_or_outside_bnl_gov_is_refused(self):
        for url in (
            f"{BASE}/x",
            "https://docs.example.com",
            "http://docs.example.bnl.gov",
            f"{BASE}:8443",
        ):
            with self.subTest(url=url):
                self.site_file.write_text(SITE.replace(BASE, url))
                code, _, err, fake = self.cli("toc")
                self.assertEqual((code, fake.calls), (1, []))
                self.assertIn("DOCS_API_URL", err)


class Documents(Base):
    def test_a_page_url_reads_the_markdown_source_and_lists_the_assets_of_the_page(
        self,
    ):
        fake = FakeTransport(
            answer(200, MD_WITH_ASSETS, "text/plain"), answer(200, HTML, "text/html")
        )
        code, out, _, fake = self.cli("doc", f"{BASE}/docs/page.html#frag", fake=fake)
        self.assertEqual(code, 0)
        self.assertEqual(
            fake.urls(), [f"{BASE}/docs/_sources/page.md.txt", f"{BASE}/docs/page.html"]
        )
        self.assertTrue(out.startswith(f"Source: {BASE}/docs/page.html\n\n# Title"))
        self.assertIn('Assets (download with: n2sn_docs.py asset "URL"):', out)
        self.assertIn(f"{BASE}/assets/deck.pdf", out)
        self.assertIn(f"{BASE}/_images/pic.png", out)
        self.assertNotIn("_static", out)

    def test_a_source_without_assets_makes_one_request(self):
        for url in (
            f"{BASE}/docs/page.html",
            f"{BASE}/docs/page.html/",
            f"{BASE}/docs/_sources/page.md.txt",
        ):
            with self.subTest(url=url):
                fake = FakeTransport(answer(200, MD_PLAIN, "text/plain"))
                code, out, _, fake = self.cli("doc", url, fake=fake)
                self.assertEqual((code, len(fake.calls)), (0, 1))
                self.assertEqual(out, f"Source: {BASE}/docs/page.html\n\n{MD_PLAIN}\n")

    def test_a_source_url_names_the_html_page_in_the_source_line(self):
        fake = FakeTransport(
            answer(200, MD_WITH_ASSETS, "text/plain"), answer(200, HTML, "text/html")
        )
        _, out, _, fake = self.cli("doc", f"{BASE}/docs/_sources/a/b.md.txt", fake=fake)
        self.assertEqual(fake.urls()[1], f"{BASE}/docs/a/b.html")
        self.assertTrue(out.startswith(f"Source: {BASE}/docs/a/b.html\n"))

    def test_when_the_source_is_missing_the_html_is_rendered_as_text(self):
        fake = FakeTransport(
            answer(404, "no", "text/plain"), answer(200, HTML, "text/html")
        )
        code, out, _, fake = self.cli("doc", f"{BASE}/docs/page.html", fake=fake)
        self.assertEqual((code, fake.urls()[1]), (0, f"{BASE}/docs/page.html"))
        self.assertIn(
            "Title Some text & bold words.",
            out.replace("   ", " ").replace("  ", " ").replace("\n", " "),
        )
        self.assertIn(
            "line1\n    indented\n  x", out
        )  # a <pre> block keeps its indentation
        self.assertNotIn("menu", out)
        self.assertNotIn(
            "Home", out
        )  # the breadcrumb is in <main> but outside <article>
        self.assertNotIn("¶", out)

    def test_an_html_body_in_place_of_the_source_falls_through_to_the_html(self):
        fake = FakeTransport(
            answer(200, LOGIN, "text/html"), answer(200, HTML, "text/html")
        )
        code, out, _, _ = self.cli("doc", f"{BASE}/docs/page.html", fake=fake)
        self.assertEqual(code, 0)
        self.assertIn("Title", out)

    def test_a_sign_in_page_in_place_of_the_document_is_reported(self):
        fake = FakeTransport(answer(200, LOGIN, "text/html"))
        code, _, err, _ = self.cli("doc", f"{BASE}/docs/page.html", fake=fake)
        self.assertEqual(code, 1)
        self.assertIn("returned a Microsoft login page, not the document", err)
        self.assertIn(f"open {BASE}/docs/page.html in a browser", err)

    def test_a_failure_of_the_source_request_falls_through_and_a_failure_of_the_html_is_reported(
        self,
    ):
        fake = FakeTransport(TimeoutError(), answer(200, HTML, "text/html"))
        self.assertEqual(self.cli("doc", f"{BASE}/docs/page.html", fake=fake)[0], 0)
        code, _, err, _ = self.cli(
            "doc",
            f"{BASE}/docs/page.html",
            fake=FakeTransport(answer(404, ""), answer(404, "nf", "text/html")),
        )
        self.assertEqual((code, err), (1, "The docs request failed (HTTP 404).\n"))
        code, _, err, _ = self.cli(
            "doc",
            f"{BASE}/docs/page.html",
            fake=FakeTransport(answer(401, ""), answer(401, "")),
        )
        self.assertIn("Not authenticated to the NSLS-II docs (HTTP 401", err)
        code, _, err, _ = self.cli(
            "doc", f"{BASE}/docs/page.html", fake=FakeTransport("Connection refused")
        )
        self.assertIn("unreachable", err)

    def test_a_url_that_is_not_a_docs_page_is_fetched_as_it_is(self):
        fake = FakeTransport(answer(200, "plain text doc", "text/plain"))
        code, out, _, fake = self.cli("doc", f"{BASE}/other/page", fake=fake)
        self.assertEqual(
            (code, fake.urls(), out),
            (
                0,
                [f"{BASE}/other/page"],
                f"Source: {BASE}/other/page\n\nplain text doc\n",
            ),
        )

    def test_a_url_off_the_docs_host_is_refused_so_the_token_never_goes_elsewhere(self):
        for url in (
            "https://evil.example.com/docs/x.html",
            f"{BASE}/docs/../x.html",
            f"{BASE}x/docs/a.html",
            "http://docs.example.bnl.gov/docs/a.html",
            "",
            "ftp://x",
        ):
            for command in ("doc", "asset"):
                with self.subTest(url=url, command=command):
                    code, _, err, fake = self.cli(command, url)
                    self.assertEqual(code, 2)
                    self.assertIn(
                        f"{command} URL must be on the docs host ({BASE})", err
                    )
                    self.assertEqual(fake.calls, [])

    def test_a_url_with_spaces_is_refused_by_the_allow_list(self):
        code, _, err, fake = self.cli("doc", f"{BASE}/docs/a b.html")
        self.assertEqual((code, fake.calls), (2, []))
        self.assertIn("not on the allow list", err)

    def test_an_answer_over_eight_mebibytes_is_refused(self):
        fake = FakeTransport(answer(200, "x" * (8 * 2**20 + 1), "text/plain"))
        code, _, err, _ = self.cli("doc", f"{BASE}/other", fake=fake)
        self.assertEqual((code, "larger than 8 MiB" in err), (1, True))


class HtmlReading(unittest.TestCase):
    def test_the_article_is_preferred_then_main_then_the_whole_page(self):
        self.assertEqual(
            docs.render_html("<body>a<main>b<article>c</article></main></body>"), "c"
        )
        self.assertEqual(docs.render_html("<body>a<main>b</main></body>"), "b")
        self.assertEqual(docs.render_html("<body>a<script>x()</script>b</body>"), "a b")

    def test_prose_is_trimmed_and_blank_lines_dropped_but_code_is_verbatim(self):
        text = docs.render_html(
            "<article><p>  one  </p>\n\n<p>two</p><pre>  keep\n\n    this </pre></article>"
        )
        self.assertEqual(text, "one\ntwo\n  keep\n\n    this ")

    def test_entities_are_undone_and_header_anchors_dropped(self):
        text = docs.render_html(
            '<article><h2>A &amp; B<a class="headerlink" href="#x">¶</a></h2></article>'
        )
        self.assertEqual(text, "A & B")

    def test_assets_are_resolved_against_the_page_and_chrome_is_left_out(self):
        page = (
            '<a href="../assets/d.pdf">x</a><img src="_images/p.png"><a href="_static/s.css">c</a>'
            '<a href="/docs/_downloads/f.zip?x=1">z</a><a href="notes.pdf">n</a><a href="other.html">o</a>'
            '<a href="../assets/d.pdf">again</a>'
        )
        self.assertEqual(
            docs.extract_assets(page, f"{BASE}/docs/a/b.html"),
            [
                f"{BASE}/docs/assets/d.pdf",
                f"{BASE}/docs/a/_images/p.png",
                f"{BASE}/docs/_downloads/f.zip?x=1",
                f"{BASE}/docs/a/notes.pdf",
            ],
        )

    def test_only_a_real_sign_in_page_counts_as_one(self):
        self.assertTrue(docs.is_login_page("text/html; charset=utf-8", LOGIN))
        self.assertFalse(docs.is_login_page("text/plain", LOGIN))
        self.assertFalse(
            docs.is_login_page(
                "text/html", "<p>see login.microsoftonline.com for details</p>"
            )
        )
        self.assertFalse(
            docs.is_login_page("text/html", "<p>$Config= but no login host</p>")
        )


class Assets(Base):
    def test_an_asset_is_saved_to_a_private_directory_by_default(self):
        fake = FakeTransport(answer(200, b"%PDF-1.4 fake", "application/pdf"))
        code, out, _, fake = self.cli(
            "asset", f"{BASE}/docs/assets/deck.pdf?x=1#f", fake=fake
        )
        self.assertEqual(code, 0)
        self.assertEqual(fake.urls(), [f"{BASE}/docs/assets/deck.pdf?x=1"])
        saved = Path(re.match(r"Saved: (.*)\n", out).group(1))
        self.assertEqual(
            (saved.name, saved.read_bytes()), ("deck.pdf", b"%PDF-1.4 fake")
        )
        self.assertEqual(saved.parent.parent, self.tmp)
        self.assertTrue(saved.parent.name.startswith("n2sn-docs."))
        self.assertEqual(stat.S_IMODE(saved.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(saved.stat().st_mode), 0o600)

    def test_an_odd_file_name_becomes_asset(self):
        out = self.cli(
            "asset",
            f"{BASE}/docs/assets/-weird.pdf",
            fake=FakeTransport(answer(200, b"x", "image/png")),
        )[1]
        self.assertTrue(
            out.startswith("Saved: ") and out.split("\n")[0].endswith("/asset")
        )

    def test_an_outfile_is_written_into_a_directory_that_is_made_if_needed(self):
        target = self.root / "sub" / "dir" / "out.pdf"
        code, out, _, _ = self.cli(
            "asset",
            f"{BASE}/docs/assets/d.pdf",
            str(target),
            fake=FakeTransport(answer(200, b"data", "application/pdf")),
        )
        self.assertEqual((code, target.read_bytes()), (0, b"data"))
        self.assertTrue(out.startswith(f"Saved: {target}\n"))

    def test_an_outfile_that_is_a_directory_is_refused_before_any_request(self):
        code, _, err, fake = self.cli(
            "asset", f"{BASE}/docs/assets/d.pdf", str(self.root)
        )
        self.assertEqual((code, fake.calls), (2, []))
        self.assertIn("asset outfile is a directory", err)

    def test_a_failed_download_leaves_an_existing_outfile_alone(self):
        target = self.root / "keep.pdf"
        target.write_bytes(b"precious")
        for fake in (
            FakeTransport(answer(404, "nf", "text/html")),
            FakeTransport(answer(200, LOGIN, "text/html")),
            FakeTransport(TimeoutError()),
        ):
            code, _, _, _ = self.cli(
                "asset", f"{BASE}/docs/assets/d.pdf", str(target), fake=fake
            )
            self.assertEqual(code, 1)
            self.assertEqual(target.read_bytes(), b"precious")
        self.assertEqual(
            [p.name for p in self.root.iterdir() if p.name.startswith(".n2sn-asset")],
            [],
        )

    def test_html_in_place_of_an_asset_is_a_sign_in_page(self):
        code, _, err, _ = self.cli(
            "asset",
            f"{BASE}/docs/assets/d.pdf",
            fake=FakeTransport(answer(200, LOGIN, "text/html")),
        )
        self.assertEqual(code, 1)
        self.assertIn("returned HTML, not an asset (likely a login page)", err)
        self.assertEqual(list(self.tmp.iterdir()), [])  # nothing was left behind

    def test_http_errors_and_a_missing_service_are_explained(self):
        _, _, err, _ = self.cli(
            "asset", f"{BASE}/docs/assets/d.pdf", fake=FakeTransport(answer(401, ""))
        )
        self.assertIn("Not authenticated to the NSLS-II docs (HTTP 401", err)
        _, _, err, _ = self.cli(
            "asset", f"{BASE}/docs/assets/d.pdf", fake=FakeTransport(TimeoutError())
        )
        self.assertIn("timed out contacting the docs host", err)

    def test_a_file_larger_than_the_library_reads_is_refused_not_cut_short(self):
        refused = docs.lib.AnswerTooLarge("the answer is larger than 100 MiB")
        code, _, err, _ = self.cli(
            "asset", f"{BASE}/docs/assets/d.pdf", fake=FakeTransport(refused)
        )
        self.assertEqual((code, "was refused" in err), (1, True))
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_the_file_is_asked_for_as_it_is_not_compressed(self):
        _, _, _, fake = self.cli(
            "asset",
            f"{BASE}/docs/assets/d.pdf",
            fake=FakeTransport(answer(200, b"x", "image/png")),
        )
        self.assertEqual(fake.calls[0][1]["Accept-Encoding"], "identity")

    def test_an_unwritable_temporary_directory_is_reported(self):
        with mock.patch.dict(os.environ, {"TMPDIR": str(self.root / "does-not-exist")}):
            code, _, err, _ = self.cli(
                "asset",
                f"{BASE}/docs/assets/d.pdf",
                fake=FakeTransport(answer(200, b"x", "image/png")),
            )
        self.assertEqual((code, err), (1, "Could not create a temporary directory.\n"))


class StartUp(unittest.TestCase):
    def test_help_loads_nothing_heavy(self):
        code = (
            "import runpy, sys; sys.argv = sys.argv[1:]\n"
            "try:\n    runpy.run_path(sys.argv[0], run_name='__main__')\n"
            "except SystemExit:\n    pass\n"
            "print(sorted(m for m in ('asyncio', 'zoneinfo', 'websockets', 'urllib.request', 'http.client', 'ssl', 'subprocess') if m in sys.modules))"
        )
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                code,
                str(_SKILL / "scripts" / "n2sn_docs.py"),
                "--help",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        self.assertEqual(result.stdout.strip().splitlines()[-1:], ["[]"], result.stderr)


@unittest.skipUnless(shutil.which("uv"), "uv is not installed")
class Wrapper(unittest.TestCase):
    def test_n2sn_docs_sh_runs_n2sn_docs_py(self):
        result = subprocess.run(
            [str(_SKILL / "scripts" / "n2sn-docs.sh"), "--help"],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Usage: n2sn_docs.py COMMAND", result.stdout)

    def test_the_scripts_are_executable(self):
        for name in ("n2sn_docs.py", "n2sn-docs.sh"):
            self.assertTrue(os.access(_SKILL / "scripts" / name, os.X_OK), name)

    def test_the_system_python_is_not_needed(self):
        text = (_SKILL / "scripts" / "n2sn_docs.py").read_text()
        self.assertNotIn('"python3"', text)
        self.assertNotIn("python3 -c", text)


if __name__ == "__main__":
    unittest.main()
