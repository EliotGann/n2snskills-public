# SPDX-License-Identifier: BSD-3-Clause
"""Offline site facts and status dependency contract tests."""

import copy
import datetime as dt
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

if not hasattr(dt, "UTC"):  # added in Python 3.11
    raise unittest.SkipTest("site_lookup.py needs Python 3.11 or newer")

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/nsls2-smi-knowledge"


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


site = load_module("smi_site_lookup", SKILL / "scripts/site_lookup.py")


def signal(name="current", status="reviewed", pv="EXAMPLE:CURRENT"):
    data = {
        "id": name,
        "status": status,
        "role": "current",
        "pv": pv,
        "archiver": "acc",
        "endstations": ["shared"],
        "description": "Synthetic current",
        "source": "fixture",
        "limitations": "Synthetic; not a facility PV",
    }
    if status == "reviewed":
        data["review"] = {"reviewer": "fixture reviewer", "date": "2026-01-01"}
    return data


class SiteLookupTests(unittest.TestCase):
    def test_cli_reads_only_diagnostic_sections(self):
        data = self.catalog_fixture()
        data["workstation_context"] = {"example": "unrelated-section"}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "site.json"
            command = [
                sys.executable,
                str(SKILL / "scripts/site_lookup.py"),
                "find",
                "current",
                "--site",
                str(path),
            ]
            missing = subprocess.run(command, capture_output=True, check=False)
            self.assertNotEqual(missing.returncode, 0)
            path.write_text(json.dumps(data))
            output = subprocess.check_output(command)
            self.assertEqual(json.loads(output)["total_reviewed"], 1)
            self.assertNotIn(b"unrelated-section", output)
            path.write_text('{"site":"example","site":"example"}')
            duplicate = subprocess.run(command, capture_output=True, check=False)
            self.assertNotEqual(duplicate.returncode, 0)
            self.assertIn(b"duplicate", duplicate.stderr)

    def fixture(self):
        return {
            "schema_version": 1,
            "site": "smi",
            "signals": [
                signal(),
                signal("candidate", "candidate", "EXAMPLE:CANDIDATE"),
            ],
            "bundles": [{"id": "beam-outage", "signals": ["current", "candidate"]}],
        }

    def catalog_fixture(self):
        data = self.fixture()
        data["schema_version"] = 2
        data["catalog"] = {
            "review": {
                "reviewer": "Fixture",
                "date": "2026-01-01",
                "scope": "Selection only",
            },
            "sources": [{"id": "fixture", "sha256": "a" * 64, "status": "Synthetic"}],
            "families": [
                {
                    "id": "motor",
                    "component": "test",
                    "label": "Motor",
                    "role": "candidate-readback",
                    "source": "fixture",
                    "basis": "Synthetic",
                    "pattern": "EXAMPLE:%AXIS%.RBV",
                    "values": {"AXIS": ["X", "Y"]},
                },
                {
                    "id": "pump-command",
                    "component": "test",
                    "label": "Pump command",
                    "role": "command-value-not-readback",
                    "source": "fixture",
                    "basis": "Not running status",
                    "pattern": "EXAMPLE:PUMP-Cmd",
                },
                {
                    "id": "calculated",
                    "component": "test",
                    "label": "Calculated",
                    "role": "derived",
                    "source": "fixture",
                    "basis": "No PV",
                    "dependencies": ["motor"],
                },
            ],
        }
        return data

    def test_catalog_search_is_bounded_and_separate_from_diagnostics(self):
        data = self.catalog_fixture()
        result = site.query(data, "catalog", "EXAMPLE:Y.RBV")
        self.assertEqual([x["id"] for x in result["families"]], ["motor"])
        self.assertEqual(result["families"][0]["expressions"], ["EXAMPLE:Y.RBV"])
        result = site.query(data, "catalog", "pump")
        self.assertEqual(result["families"][0]["role"], "command-value-not-readback")
        self.assertIn("not live state", result["scope"])
        result = site.query(data, "catalog", "EXAMPLE:CANDIDATE")
        self.assertEqual(result["diagnostics"][0]["status"], "candidate")
        result = site.query(data, "catalog", "EXAMPLE:CURRENT")
        self.assertEqual(result["diagnostics"][0]["status"], "reviewed")
        self.assertNotIn(
            "EXAMPLE:CANDIDATE", json.dumps(site.query(data, "bundle", "beam-outage"))
        )
        data["catalog"]["families"] *= 0
        for i in range(25):
            data["catalog"]["families"].append(
                {
                    "id": f"item-{i}",
                    "component": "test",
                    "label": "Many",
                    "role": "session-only",
                    "source": "fixture",
                    "basis": "Synthetic",
                }
            )
        result = site.query(data, "catalog", "Many")
        self.assertEqual(result["total_families"], 25)
        self.assertEqual(len(result["families"]), 20)
        self.assertTrue(result["truncated"])

    def test_catalog_rejects_bad_expansions_and_references(self):
        for mutation in (
            lambda c: c["families"][0]["values"].update(AXIS=["bad;command"]),
            lambda c: c["families"][0]["values"].update(OTHER=["x"]),
            lambda c: c["families"][0].update(pattern="EXAMPLE:%MISSING%"),
            lambda c: c["families"][0].update(role="invented"),
            lambda c: c["families"][2].update(dependencies=["unknown"]),
            lambda c: c["families"][2].update(values=[]),
            lambda c: c["families"][0].update(unrecognized=True),
            lambda c: c["sources"][0].update(sha256="bad"),
            lambda c: c["families"][0].update(
                values={"AXIS": [str(i) for i in range(101)]}
            ),
        ):
            data = self.catalog_fixture()
            mutation(data["catalog"])
            with self.assertRaises((ValueError, TypeError)):
                site.validate(data)
        old = copy.deepcopy(self.fixture())
        with self.assertRaisesRegex(ValueError, "unavailable"):
            site.query(old, "catalog", "motor")

    def test_catalog_validates_optional_signal_reviews(self):
        for status in ("candidate", "retired"):
            data = self.catalog_fixture()
            item = data["signals"][1]
            item["status"] = status
            valid = {"reviewer": "Example reviewer", "date": "2020-01-01"}
            for review in (None, {}, {**valid, "unrecognized": {"nested": True}}):
                with self.subTest(status=status, review=review):
                    item["review"] = review
                    with self.assertRaises(ValueError):
                        site.query(data, "catalog", "EXAMPLE:CANDIDATE")
            item["review"] = valid
            result = site.query(data, "catalog", "EXAMPLE:CANDIDATE")
            self.assertEqual(result["total_diagnostics"], int(status == "candidate"))
            self.assertEqual(
                site.query(data, "bundle", "beam-outage")["total_reviewed"], 1
            )

    def test_candidate_not_exposed_and_missing_is_explicit(self):
        result = site.query(self.fixture(), "bundle", "beam-outage")
        self.assertEqual([x["id"] for x in result["signals"]], ["current"])
        self.assertEqual(
            result["omitted"], [{"id": "candidate", "reason": "not-reviewed"}]
        )
        self.assertNotIn("EXAMPLE:CANDIDATE", json.dumps(result))
        self.assertIn("no service was contacted", result["scope"])

    def test_opls_scope_and_review_required(self):
        data = self.fixture()
        data["signals"][0]["endstations"] = ["swaxs"]
        result = site.query(data, "bundle", "beam-outage", "opls")
        self.assertFalse(result["signals"])
        self.assertEqual(result["omitted"][0]["reason"], "endstation-mismatch")
        del data["signals"][0]["review"]
        with self.assertRaisesRegex(ValueError, "reviewer"):
            site.validate(data)

    def test_unknown_fields_and_command_pvs_rejected(self):
        for value in (
            "EXAMPLE:OPEN-Cmd",
            "EXAMPLE:VALVE-SP",
            "EXAMPLE:MOTOR.VAL",
            "EXAMPLE:ACT.PROC",
        ):
            data = self.fixture()
            data["signals"][0]["pv"] = value
            with self.assertRaises(ValueError):
                site.validate(data)
        data = self.fixture()
        data["signals"][0]["token"] = "MUST_NOT_SURFACE"
        with self.assertRaisesRegex(ValueError, "unrecognized"):
            site.validate(data)

    def test_rejects_duplicate_and_oversized_bundle(self):
        data = self.fixture()
        data["bundles"][0]["signals"] = ["current"] * 21
        with self.assertRaises(ValueError):
            site.validate(data)
        data = self.fixture()
        data["signals"][1]["pv"] = data["signals"][0]["pv"]
        with self.assertRaisesRegex(ValueError, "duplicate PV"):
            site.validate(data)
