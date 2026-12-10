"""Unit tests for skills/nsls2-repo-setup/scripts (fill.py and latest_versions.py).

They run offline: the version lookups are replaced by canned answers.
"""

import contextlib
import importlib.util
import io
import pathlib
import tempfile
import unittest
from unittest import mock

_SCRIPTS = (
    pathlib.Path(__file__).resolve().parents[1]
    / "skills"
    / "nsls2-repo-setup"
    / "scripts"
)


def _load(name):
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fill = _load("fill")
latest = _load("latest_versions")


def _run(func, *args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rc = func(*args)
        except SystemExit as exc:
            rc = exc.code
    return rc, out.getvalue(), err.getvalue()


class FillTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = pathlib.Path(self._tmp.name)

    def _fill(self, values, template_name, template_text):
        (self.dir / "values.env").write_text(values, encoding="utf-8")
        (self.dir / template_name).write_text(template_text, encoding="utf-8")
        return _run(
            fill.main, [str(self.dir / "values.env"), str(self.dir / template_name)]
        )

    def test_fills_placeholders(self):
        rc, out, err = self._fill("REV=v1.2.3\n# c\n\n", "cfg.yaml", "rev: __REV__\n")
        self.assertEqual((rc, out, err), (0, "rev: v1.2.3\n", ""))

    def test_empty_value_exits_2_and_writes_nothing(self):
        rc, out, err = self._fill("REV=\n", "cfg.yaml", "rev: __REV__\n")
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("fill.py: empty value: REV", err)

    def test_unfilled_placeholder_exits_2_and_writes_nothing(self):
        rc, out, err = self._fill("A=1\n", "cfg.yaml", "a: __A__\nb: __B__\n")
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("fill.py: unfilled: B", err)

    def test_toml_values_are_escaped(self):
        rc, out, _ = self._fill('V=a"b\\c\n', "pixi.toml.new", 'x = "__V__"\n')
        self.assertEqual((rc, out), (0, 'x = "a\\"b\\\\c"\n'))

    def test_markdown_long_lines_are_rewrapped(self):
        words = " ".join(["word"] * 30)
        rc, out, _ = self._fill(
            f"T={words}\n", "A.md.tmpl", "- item __T__\n\n```\n__T__\n```\n"
        )
        self.assertEqual(rc, 0)
        body, code = out.split("```\n", 1)
        self.assertTrue(all(len(line) <= 80 for line in body.splitlines()))
        self.assertIn("  word", body)
        self.assertIn(words, code)

    def test_usage(self):
        rc, out, err = _run(fill.main, [])
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("usage:", err)


class LatestVersionsTests(unittest.TestCase):
    def _answers(self, conda=None):
        def get_json(url, github=False):
            if url.startswith("https://api.anaconda.org/"):
                if conda is not None:
                    return conda(url)
                return {"latest_version": "1.2.3"}
            if url == "https://nodejs.org/dist/index.json":
                return [
                    {"version": "v27.0.0", "lts": False},
                    {"version": "v26.13.0", "lts": "Krypton"},
                ]
            if "/git/ref/tags/" in url:
                return {"object": {"type": "tag", "sha": "a" * 40}}
            if "/git/tags/" in url:
                return {"object": {"sha": "b" * 40}}
            if url.endswith("/tags?per_page=1"):
                return [{"name": "v0.11.0.1"}]
            return {"tag_name": "v3.4.5"}

        return get_json

    def test_prints_every_pin(self):
        with mock.patch.object(latest, "get_json", self._answers()):
            rc, out, err = _run(latest.main)
        lines = dict(line.split("=", 1) for line in out.splitlines())
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual(lines["NODE_VERSION"], "26.13.0")
        self.assertEqual((lines["NODE_MAJOR"], lines["NODE_NEXT_MAJOR"]), ("26", "27"))
        self.assertEqual(lines["SETUP_PIXI_SHA"], "b" * 40)
        self.assertEqual(lines["ACTIONS_CHECKOUT_MAJOR"], "3")
        self.assertEqual(lines["VER_RUFF"], "1.2.3")
        self.assertEqual(lines["REV_SHELLCHECK_PY"], "v0.11.0.1")

    def test_failed_lookup_prints_nothing(self):
        def conda(url):
            if url.endswith("/ruff"):
                raise OSError("HTTP Error 500")
            return {"latest_version": "1.2.3"}

        with mock.patch.object(latest, "get_json", self._answers(conda)):
            rc, out, err = _run(latest.main)
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("latest_versions.py: lookup failed for VER_RUFF", err)

    def test_malformed_value_prints_nothing(self):
        for bad in ("", "1.0 beta", "$(id)"):
            with (
                self.subTest(bad=bad),
                mock.patch.object(
                    latest,
                    "get_json",
                    self._answers(lambda url, b=bad: {"latest_version": b}),
                ),
            ):
                rc, out, err = _run(latest.main)
            self.assertEqual((rc, out), (1, ""))
            self.assertIn("lookup failed for VER_RUFF", err)


if __name__ == "__main__":
    unittest.main()
