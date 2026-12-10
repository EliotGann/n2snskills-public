"""Tests for image-generation against a fake gateway. No network, no real key.

`urllib.request.urlopen` is replaced by a function that answers from a table and
records every request, so the tests can check what was sent as well as what was
printed. Standard library only, so pre-commit runs them with:

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import zlib
from base64 import b64decode, b64encode
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import ClassVar
from unittest import mock

_SCRIPTS = (
    Path(__file__).resolve().parent.parent / "skills" / "image-generation" / "scripts"
)
_spec = importlib.util.spec_from_file_location(
    "image_generation", _SCRIPTS / "image_generation.py"
)
ig = importlib.util.module_from_spec(_spec)
sys.modules["image_generation"] = ig
_spec.loader.exec_module(ig)

KEY = "test-key-not-a-secret-0123456789"
HOST = "gateway.example.test"


def png(width=2, height=2) -> bytes:
    def chunk(kind, body):
        crc = zlib.crc32(kind + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)

    raw = b"".join(b"\x00" + b"\x00\x00\x00" * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


class Response:
    def __init__(self, body: bytes):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def http_error(code, body=b"", headers=None):
    return urllib.error.HTTPError(
        "http://x", code, "err", headers or {}, io.BytesIO(body)
    )


class GatewayCase(unittest.TestCase):
    """Fake gateway: `answers` maps a path to a list of responses (bytes or an exception)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.requests: list[dict] = []
        self.answers: dict[str, list] = {}
        env = {"AIFAPIM_HOST": HOST, "AIFAPIM_API_KEY": KEY, "HOME": str(self.dir)}
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        opener = mock.patch.object(ig, "_open", self._urlopen)
        opener.start()
        self.addCleanup(opener.stop)

    def _urlopen(self, req, timeout=None):
        path = req.full_url.split(HOST, 1)[1].split("?", 1)[0]
        self.requests.append(
            {
                "url": req.full_url,
                "path": path,
                "method": req.get_method(),
                "key": req.get_header("X-api-key"),
                "content_type": req.get_header("Content-type"),
                "body": req.data,
            }
        )
        queue = self.answers.get(path)
        if not queue:
            raise http_error(404)
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return Response(item)

    def main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ig.main(argv)
        return code, out.getvalue(), err.getvalue()

    def image_answer(self, data=None):
        return json.dumps(
            {"data": [{"b64_json": b64encode(data or png()).decode()}]}
        ).encode()


class Models(GatewayCase):
    def test_a_gateway_without_the_catalog_uses_the_built_in_list_and_says_so(self):
        code, out, _ = self.main(["models"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["catalog_source"], "built-in")
        self.assertIn("built-in list", data["note"])
        self.assertIn("FLUX.1-Kontext-pro", [m["id"] for m in data["models"]])

    def test_the_gateway_catalog_is_used_when_it_answers(self):
        catalog = [
            {
                "id": "FLUX-1.1-pro",
                "name": "FLUX 1.1",
                "create": True,
                "routes": {"create": {"method": "POST", "path": "/x"}},
            }
        ]
        self.answers["/catalog/images"] = [json.dumps(catalog).encode()]
        _, out, _ = self.main(["models"])
        data = json.loads(out)
        self.assertEqual(data["catalog_source"], "gateway")
        self.assertEqual([m["id"] for m in data["models"]], ["FLUX-1.1-pro"])
        self.assertEqual(self.requests[0]["key"], KEY)

    def test_a_refused_key_is_an_error_that_does_not_show_the_key(self):
        self.answers["/catalog/images"] = [http_error(401)]
        code, out, err = self.main(["models"])
        self.assertEqual(code, 1)
        self.assertIn("refused the key", err)
        self.assertNotIn(KEY, out + err)


class Environment(unittest.TestCase):
    def test_missing_host_or_key_is_reported_by_name(self):
        for env in ({}, {"AIFAPIM_HOST": HOST}, {"AIFAPIM_API_KEY": KEY}):
            with mock.patch.dict(os.environ, env, clear=True):
                err = io.StringIO()
                with (
                    contextlib.redirect_stderr(err),
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    code = ig.main(["models"])
            self.assertEqual(code, 1)
            self.assertIn(
                "AIFAPIM_HOST and AIFAPIM_API_KEY must both be set", err.getvalue()
            )


class Generate(GatewayCase):
    def test_dry_run_sends_nothing_but_the_catalog_request(self):
        code, out, _ = self.main(["generate", "calm teal light", "--dry-run"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["request"]["prompt"], "calm teal light")
        self.assertEqual([r["path"] for r in self.requests], ["/catalog/images"])

    def test_a_picture_carries_its_credit_and_a_sidecar_and_the_key_stays_out_of_the_output(
        self,
    ):
        route = ig.resolve_model(ig.BUILT_IN_CATALOG, "kontext")["routes"]["create"][
            "path"
        ]
        self.answers[route] = [self.image_answer()]
        out_dir = self.dir / "pics"
        code, out, err = self.main(
            ["generate", "calm teal light", "--out", str(out_dir)]
        )
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        entry = result["files"][0]
        picture = Path(entry["image"])
        self.assertTrue(picture.is_file())
        self.assertIn(b"AI-generated image, ", picture.read_bytes())
        sidecar = json.loads(Path(entry["sidecar"]).read_text())
        self.assertEqual(sidecar["prompt"], "calm teal light")
        self.assertIn("AI-generated", json.dumps(sidecar))
        self.assertNotIn(KEY, out + err + json.dumps(sidecar))
        post = [r for r in self.requests if r["method"] == "POST"]
        self.assertEqual(len(post), 1)
        self.assertEqual(post[0]["key"], KEY)

    def test_an_existing_picture_is_not_overwritten_without_force(self):
        prov = {"model": "m", "prompt": "p"}
        first = ig.write_image(
            self.dir,
            "pic",
            png(),
            prov,
            "AI-generated image, M via the NSLS-II AI gateway",
            False,
        )
        self.assertTrue(Path(first["image"]).is_file())
        with self.assertRaises(ig.ImageError) as ctx:
            ig.write_image(self.dir, "pic", png(), prov, "credit", False)
        self.assertIn("already exists", str(ctx.exception))
        ig.write_image(self.dir, "pic", png(), prov, "credit", True)

    def test_a_blocked_prompt_is_reported_not_worked_around(self):
        route = ig.resolve_model(ig.BUILT_IN_CATALOG, "kontext")["routes"]["create"][
            "path"
        ]
        self.answers[route] = [json.dumps({"data": []}).encode()]
        code, _, err = self.main(["generate", "x", "--out", str(self.dir)])
        self.assertEqual(code, 1)
        self.assertIn("content filter", err)

    def test_a_global_model_carries_the_residency_warning(self):
        model = ig.resolve_model(ig.BUILT_IN_CATALOG, "flare")
        self.assertEqual(model["residency"], "Global")
        self.assertIn("warning", ig.result_header(model))

    def test_the_number_of_pictures_is_limited(self):
        code, _, err = self.main(["generate", "x", "--n", "5", "--dry-run"])
        self.assertEqual(code, 1)
        self.assertIn("--n must be between 1 and 4", err)

    def test_an_unknown_model_lists_the_known_ones(self):
        code, _, err = self.main(["generate", "x", "--model", "nope", "--dry-run"])
        self.assertEqual(code, 1)
        self.assertIn("unknown model", err)
        self.assertIn("FLUX.1-Kontext-pro", err)


class Limits(unittest.TestCase):
    def model(self, name):
        return ig.resolve_model(ig.BUILT_IN_CATALOG, name)

    def test_size_rules_per_family(self):
        ig.check_size(self.model("kontext"), "1024x1024")
        ig.check_size(self.model("mai"), "1024x1024")
        for name, size in (
            ("kontext", "1536x1024"),
            ("kontext", "1000x1000"),
            ("mai", "512x512"),
            ("kontext", "wide"),
        ):
            with self.assertRaises(ig.ImageError, msg=(name, size)):
                ig.check_size(self.model(name), size)

    def test_quality_is_only_for_the_gpt_image_models(self):
        with self.assertRaises(ig.ImageError):
            ig.create_request(self.model("kontext"), "x", "1024x1024", "low")
        _path, body, _ = ig.create_request(self.model("flare"), "x", "1024x1024", "low")
        self.assertEqual(json.loads(body)["quality"], "low")

    def test_an_overlong_prompt_is_refused(self):
        with self.assertRaises(ig.ImageError):
            ig.check_prompt("x" * (ig.MAX_PROMPT_CHARS + 1))


class Retry(GatewayCase):
    def post(self, path="/p"):
        waits: list[float] = []
        return waits, lambda: ig.post(path, b"{}", "application/json", waits.append)

    def test_429_and_503_wait_and_retry(self):
        for code in (429, 503):
            self.requests.clear()
            self.answers["/p"] = [http_error(code, headers={"Retry-After": "2"}), b"{}"]
            waits, call = self.post()
            self.assertEqual(call(), {})
            self.assertEqual(waits, [2.0])
            self.assertEqual(len(self.requests), 2)

    def test_other_errors_are_not_sent_again_and_the_key_is_redacted(self):
        for code in (400, 500, 502, 504):
            self.requests.clear()
            self.answers["/p"] = [http_error(code, f"bad {KEY}".encode())]
            waits, call = self.post()
            with self.assertRaises(ig.ImageError) as ctx:
                call()
            self.assertEqual((len(self.requests), waits), (1, []), code)
            self.assertNotIn(KEY, str(ctx.exception))
            self.assertIn("REDACTED", str(ctx.exception))

    def test_a_timeout_or_a_reset_is_not_sent_again(self):
        for failure in (
            TimeoutError("timed out"),
            urllib.error.URLError(TimeoutError("timed out")),
            ConnectionResetError("reset"),
            urllib.error.URLError(ConnectionResetError("reset")),
        ):
            self.requests.clear()
            self.answers["/p"] = [failure, b"{}"]
            waits, call = self.post()
            with self.assertRaises(ig.ImageError) as ctx:
                call()
            self.assertEqual((len(self.requests), waits), (1, []), repr(failure))
            self.assertIn("may have made and billed", str(ctx.exception))

    def test_a_connection_that_never_opened_is_tried_again(self):
        for reason in (
            ConnectionRefusedError("refused"),
            socket.gaierror("no such host"),
        ):
            self.requests.clear()
            self.answers["/p"] = [urllib.error.URLError(reason), b"{}"]
            waits, call = self.post()
            self.assertEqual(call(), {})
            self.assertEqual((len(self.requests), waits), (2, [5]), repr(reason))

    def test_the_retries_are_limited(self):
        self.answers["/p"] = [http_error(429)]
        _waits, call = self.post()
        with self.assertRaises(ig.ImageError):
            call()
        self.assertEqual(len(self.requests), 4)


class Catalog(GatewayCase):
    def test_only_a_404_uses_the_built_in_list(self):
        self.answers["/catalog/images"] = [http_error(404)]
        self.assertEqual(ig.load_catalog()[1], "built-in")

    def test_other_failures_are_reported_not_hidden_by_the_built_in_list(self):
        failures = [
            http_error(429),
            http_error(500),
            http_error(503),
            urllib.error.URLError("down"),
            TimeoutError("slow"),
            b"not json",
            json.dumps([]).encode(),
            json.dumps([{"id": "x"}]).encode(),
        ]
        for failure in failures:
            self.answers["/catalog/images"] = [failure]
            with self.assertRaises(ig.ImageError, msg=repr(failure)):
                ig.load_catalog()

    def test_generate_does_not_go_on_with_stale_routes_when_the_catalog_fails(self):
        self.answers["/catalog/images"] = [http_error(500)]
        code, _, err = self.main(["generate", "x", "--out", str(self.dir)])
        self.assertEqual(code, 1)
        self.assertIn("HTTP 500", err)
        self.assertEqual([r["method"] for r in self.requests], ["GET"])


class RetryAfter(unittest.TestCase):
    def test_seconds_are_used_and_bounded(self):
        self.assertEqual(ig.retry_wait("2", 0), 2.0)
        self.assertEqual(ig.retry_wait(" 2.5 ", 0), 2.5)
        self.assertEqual(ig.retry_wait("600", 0), 60.0)
        self.assertEqual(ig.retry_wait("-5", 0), 0.0)

    def test_an_http_date_is_the_time_until_then(self):
        from email.utils import formatdate

        wait = ig.retry_wait(formatdate(time.time() + 20, usegmt=True), 0)
        self.assertTrue(15 <= wait <= 20, wait)
        self.assertEqual(
            ig.retry_wait(formatdate(time.time() - 3600, usegmt=True), 0), 0.0
        )
        self.assertEqual(
            ig.retry_wait(formatdate(time.time() + 3600, usegmt=True), 0), 60.0
        )

    def test_anything_else_gives_a_bounded_back_off(self):
        for value in (
            None,
            "",
            "  ",
            "soon",
            "nan",
            "inf",
            "-inf",
            "Mon, 99 Foo 2026 25:61:61 GMT",
        ):
            self.assertEqual(ig.retry_wait(value, 0), 5.0, value)
            self.assertEqual(ig.retry_wait(value, 2), 15.0, value)


class RetryAfterInAPost(GatewayCase):
    def test_a_429_with_an_http_date_retries_instead_of_a_traceback(self):
        from email.utils import formatdate

        header = formatdate(time.time() + 3, usegmt=True)
        self.answers["/p"] = [http_error(429, headers={"Retry-After": header}), b"{}"]
        waits: list[float] = []
        self.assertEqual(ig.post("/p", b"{}", "application/json", waits.append), {})
        self.assertEqual(len(waits), 1)
        self.assertLessEqual(waits[0], 3.0)


class CatalogValidation(GatewayCase):
    ROUTE: ClassVar[dict] = {"method": "POST", "path": "/x/y", "body": "json"}

    def entry(self, **kw):
        base = {
            "id": "m",
            "name": "M",
            "create": True,
            "edit": False,
            "routes": {"create": dict(self.ROUTE)},
        }
        base.update(kw)
        return base

    def test_the_built_in_catalog_and_a_plain_entry_are_valid(self):
        self.assertEqual(ig.validate_catalog(ig.BUILT_IN_CATALOG), ig.BUILT_IN_CATALOG)
        ig.validate_catalog([self.entry()])
        ig.validate_catalog(
            [
                self.entry(
                    edit=True,
                    routes={
                        "create": dict(self.ROUTE),
                        "edit": dict(self.ROUTE, body="multipart", query="a=b"),
                    },
                )
            ]
        )

    def test_malformed_entries_are_refused(self):
        bad = [
            self.entry(routes={"create": {}}),
            self.entry(routes={"create": {"path": "no-slash"}}),
            self.entry(routes={"create": {"path": "/a b"}}),
            self.entry(routes={"create": {"path": 5}}),
            self.entry(routes={"create": dict(self.ROUTE, query=3)}),
            self.entry(routes={}),
            self.entry(routes=[]),
            self.entry(id=5),
            self.entry(id=" "),
            self.entry(name=3),
            self.entry(edit=True),
            self.entry(
                edit=True, routes={"create": dict(self.ROUTE), "edit": {"path": "/e"}}
            ),
            self.entry(
                edit=True,
                routes={
                    "create": dict(self.ROUTE),
                    "edit": dict(self.ROUTE, body="xml"),
                },
            ),
            "text",
            None,
        ]
        for entry in bad:
            with self.assertRaises(ValueError, msg=repr(entry)):
                ig.validate_catalog([entry])

    def test_generate_reports_a_malformed_gateway_catalog_as_a_clean_error(self):
        catalog = [{"id": "FLUX.1-Kontext-pro", "routes": {"create": {}}}]
        self.answers["/catalog/images"] = [json.dumps(catalog).encode()]
        code, _, err = self.main(["generate", "x", "--out", str(self.dir)])
        self.assertEqual(code, 1)
        self.assertIn("image catalog is not valid", err)
        self.assertNotIn("Traceback", err)
        self.answers["/catalog/images"] = [
            json.dumps([{"id": 7, "routes": {"create": self.ROUTE}}]).encode()
        ]
        self.assertEqual(self.main(["models"])[0], 1)


class Answers(GatewayCase):
    """A 200 that is not what the gateway should send: one clean error, and the billed request is not repeated."""

    def route(self):
        return ig.resolve_model(ig.BUILT_IN_CATALOG, "kontext")["routes"]["create"][
            "path"
        ]

    def posts(self):
        return [r for r in self.requests if r["method"] == "POST"]

    def test_an_answer_that_is_not_json_is_an_error_and_is_not_sent_again(self):
        for body in (b"<html>bad gateway</html>", b"", b"\xff\xfe", b'{"data": [}'):
            self.requests.clear()
            self.answers[self.route()] = [body]
            code, _, err = self.main(["generate", "x", "--out", str(self.dir)])
            self.assertEqual(code, 1, body)
            self.assertIn("not with JSON", err)
            self.assertNotIn("Traceback", err)
            self.assertEqual(len(self.posts()), 1, body)

    def test_an_answer_that_is_not_an_object_is_an_error(self):
        for body in (b"[]", b"null", b'"text"', b"3", b'[{"b64_json": "x"}]'):
            self.requests.clear()
            self.answers[self.route()] = [body]
            code, _, err = self.main(["generate", "x", "--out", str(self.dir)])
            self.assertEqual(code, 1, body)
            self.assertIn("not an object", err)
            self.assertEqual(len(self.posts()), 1, body)

    def test_an_object_without_a_usable_picture_is_an_error(self):
        cases = [
            {},
            {"data": None},
            {"data": []},
            {"data": "x"},
            {"data": [None]},
            {"data": ["x"]},
            {"data": [{}]},
            {"data": [{"b64_json": ""}]},
            {"data": [{"b64_json": 5}]},
            {"data": [{"b64_json": "not base64!!"}]},
        ]
        for answer in cases:
            self.requests.clear()
            self.answers[self.route()] = [json.dumps(answer).encode()]
            code, _, err = self.main(["generate", "x", "--out", str(self.dir)])
            self.assertEqual(code, 1, answer)
            self.assertNotIn("Traceback", err)
            self.assertEqual(len(self.posts()), 1, answer)

    def test_a_picture_with_line_breaks_in_its_base64_is_still_read(self):
        text = b64encode(png()).decode()
        broken = "\n".join(text[i : i + 20] for i in range(0, len(text), 20))
        self.answers[self.route()] = [
            json.dumps({"data": [{"b64_json": broken}]}).encode()
        ]
        code, _, err = self.main(["generate", "x", "--out", str(self.dir)])
        self.assertEqual(code, 0, err)


class Host(unittest.TestCase):
    def gateway(self, host):
        with mock.patch.dict(
            os.environ, {"AIFAPIM_HOST": host, "AIFAPIM_API_KEY": KEY}
        ):
            return ig.gateway()[0]

    def test_plain_http_only_for_exact_loopback_names(self):
        for host in (
            "127.0.0.1",
            "127.0.0.1:8000",
            "localhost",
            "LOCALHOST:9",
            "[::1]:8000",
        ):
            self.assertTrue(self.gateway(host).startswith("http://"), host)
        for host in (
            "localhost.example.org",
            "127.0.0.1.example.org",
            "127.0.0.10",
            "mylocalhost:8000",
            "gateway.example.test",
            "gateway.example.test:8443",
        ):
            self.assertTrue(self.gateway(host).startswith("https://"), host)

    def test_a_scheme_a_path_or_credentials_in_the_host_are_refused(self):
        for host in (
            "http://127.0.0.1",
            "gateway.example.test/path",
            "user@gateway.example.test",
            "a b",
            "gw:80:90",
        ):
            with self.assertRaises(ig.ImageError, msg=host):
                self.gateway(host)


class Redirects(unittest.TestCase):
    """The real opener against two small servers: the key must not follow a redirect."""

    def serve(self, handler):
        server = HTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def setUp(self):
        seen = self.seen = []

        class Target(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(dict(self.headers))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"[]")

            do_POST = do_GET

            def log_message(self, *args):
                pass

        target = self.serve(Target)
        location = f"http://127.0.0.1:{target.server_port}/elsewhere"

        class Gateway(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(307)
                self.send_header("Location", location)
                self.end_headers()

            do_POST = do_GET

            def log_message(self, *args):
                pass

        gateway = self.serve(Gateway)
        patcher = mock.patch.dict(
            os.environ,
            {
                "AIFAPIM_HOST": f"127.0.0.1:{gateway.server_port}",
                "AIFAPIM_API_KEY": KEY,
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_catalog_request_does_not_follow_a_redirect(self):
        with self.assertRaises(ig.ImageError) as ctx:
            ig.load_catalog()
        self.assertIn("not following it", str(ctx.exception))
        self.assertEqual(self.seen, [])

    def test_the_post_does_not_follow_a_redirect(self):
        with self.assertRaises(ig.ImageError) as ctx:
            ig.post("/p", b"{}", "application/json", lambda s: None)
        self.assertIn("not following it", str(ctx.exception))
        self.assertEqual(self.seen, [])
        self.assertNotIn(KEY, str(ctx.exception))


class Edit(GatewayCase):
    def setUp(self):
        super().setUp()
        self.source_bytes = png(4, 4)
        self.source = self.dir / "in.png"
        self.source.write_bytes(self.source_bytes)

    def edit(self, model, *extra):
        route = ig.resolve_model(ig.BUILT_IN_CATALOG, model)["routes"]["edit"]["path"]
        self.answers[route] = [self.image_answer()]
        code, out, err = self.main(
            [
                "edit",
                str(self.source),
                "make it blue",
                "--model",
                model,
                "--out",
                str(self.dir / "out"),
                *extra,
            ]
        )
        self.assertEqual(code, 0, err)
        post = [r for r in self.requests if r["method"] == "POST"]
        self.assertEqual(len(post), 1)
        self.assertEqual(post[0]["path"], route)
        self.assertEqual(post[0]["key"], KEY)
        entry = json.loads(out)["files"][0]
        sidecar = json.loads(Path(entry["sidecar"]).read_text())
        self.assertEqual(sidecar["source_image"], "in.png")
        self.assertEqual(
            sidecar["source_sha256"], hashlib.sha256(self.source_bytes).hexdigest()
        )
        self.assertEqual(sidecar["prompt"], "make it blue")
        self.assertTrue(Path(entry["image"]).is_file())
        return post[0]

    def fields(self, post):
        """The text fields and the uploaded file of a multipart body."""
        body, boundary = (
            post["body"],
            post["content_type"].split("boundary=")[1].encode(),
        )
        names = {}
        for part in body.split(b"--" + boundary)[1:-1]:
            head, _, value = part.partition(b"\r\n\r\n")
            name = head.split(b'name="')[1].split(b'"')[0].decode()
            names[name] = value[:-2]  # drop the CRLF before the next boundary
        return names

    def test_kontext_sends_the_prompt_and_the_picture_only(self):
        post = self.edit("kontext")
        self.assertTrue(post["content_type"].startswith("multipart/form-data"))
        fields = self.fields(post)
        self.assertEqual(
            sorted(fields), ["image", "prompt"]
        )  # no model and no n on this route
        self.assertEqual(fields["image"], self.source_bytes)
        self.assertEqual(fields["prompt"], b"make it blue")
        self.assertIn("api-version=2025-04-01-preview", post["url"])

    def test_gpt_image_sends_the_model_prompt_picture_and_quality(self):
        fields = self.fields(self.edit("flare", "--quality", "low"))
        self.assertEqual(sorted(fields), ["image", "model", "prompt", "quality"])
        self.assertEqual(
            (fields["model"], fields["quality"]), (b"gpt-image-2.5-flare", b"low")
        )
        self.assertEqual(fields["image"], self.source_bytes)

    def test_mai_sends_the_model_prompt_and_picture(self):
        fields = self.fields(self.edit("mai"))
        self.assertEqual(sorted(fields), ["image", "model", "prompt"])
        self.assertEqual(fields["model"], b"MAI-Image-2.6")
        self.assertEqual(fields["image"], self.source_bytes)

    def test_flux2_sends_json_with_the_picture_and_an_optional_size(self):
        post = self.edit("flux2", "--size", "1024x768")
        body = json.loads(post["body"])
        self.assertEqual(post["content_type"], "application/json")
        self.assertEqual(b64decode(body["input_image"]), self.source_bytes)
        self.assertEqual(
            (body["model"], body["prompt"], body["width"], body["height"]),
            ("FLUX.2-pro", "make it blue", 1024, 768),
        )
        self.requests.clear()
        self.assertNotIn("width", json.loads(self.edit("flux2", "--force")["body"]))

    def test_a_model_that_cannot_edit_is_refused_before_anything_is_sent(self):
        code, _, err = self.main(
            [
                "edit",
                str(self.source),
                "x",
                "--model",
                "flux1.1",
                "--out",
                str(self.dir),
            ]
        )
        self.assertEqual(code, 1)
        self.assertIn("cannot edit", err)
        self.assertEqual([r for r in self.requests if r["method"] == "POST"], [])

    def test_size_and_quality_only_where_the_model_takes_them(self):
        for extra in (
            ["--model", "kontext", "--size", "512x512"],
            ["--model", "kontext", "--quality", "low"],
        ):
            code, _, err = self.main(
                ["edit", str(self.source), "x", *extra, "--out", str(self.dir)]
            )
            self.assertEqual(code, 1, extra)
            self.assertIn("only used", err)

    def test_an_input_that_is_not_a_picture_is_refused_before_anything_is_sent(self):
        src = self.dir / "note.txt"
        src.write_text("not a picture")
        code, _, err = self.main(
            ["edit", str(src), "make it blue", "--out", str(self.dir)]
        )
        self.assertEqual(code, 1)
        self.assertTrue(err)
        self.assertEqual([r for r in self.requests if r["method"] == "POST"], [])

    def test_a_missing_input_is_an_error(self):
        code, _, err = self.main(["edit", str(self.dir / "none.png"), "x"])
        self.assertEqual(code, 1)
        self.assertIn("input image not found", err)


class StartUp(unittest.TestCase):
    def test_help_needs_no_key_and_no_network(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as ctx:
                ig.main(["--help"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("generate", out.getvalue())


if __name__ == "__main__":
    unittest.main()
