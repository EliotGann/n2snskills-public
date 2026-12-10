"""Unit tests for skills/epics-pv-naming/scripts/pvname.py (standard library only)."""

import argparse
import contextlib
import importlib.util
import io
import pathlib
import sys
import unittest

_SCRIPT = (
    pathlib.Path(__file__).resolve().parents[1]
    / "skills"
    / "epics-pv-naming"
    / "scripts"
    / "pvname.py"
)
_spec = importlib.util.spec_from_file_location("pvname", _SCRIPT)
pvname = importlib.util.module_from_spec(_spec)
sys.modules["pvname"] = pvname
_spec.loader.exec_module(pvname)


def errors(pv):
    return pvname.analyse(pv).errors()


class TestStrictNames(unittest.TestCase):
    def test_valid_names_have_no_issue(self):
        for pv in (
            "SR:C03-VA:G2{IP}P-I",
            "SR-VA{IP:1-IP:2}P-I",
            "V:1-SR:C01-MG:G04B{Sext:M2}Fld-I",
        ):
            with self.subTest(pv=pv):
                self.assertEqual(pvname.analyse(pv).issues, [])

    def test_repeated_element_in_a_part_is_an_error(self):
        for pv, part in (
            ("SR-VA{IP:1-IP:1}P-I", "device part"),
            ("SR-SR{IP}P-I", "system part"),
        ):
            with self.subTest(pv=pv):
                self.assertTrue(
                    any(part in e and "repeated" in e for e in errors(pv)), errors(pv)
                )

    def test_same_code_with_different_instances_is_not_a_repeat(self):
        self.assertFalse(any("repeated" in e for e in errors("SR-VA{IP:1-IP:2}P-I")))

    def test_virtual_marker_is_not_a_primary_system(self):
        for pv in ("V:1{IP}P-I", "V{IP}P-I"):
            with self.subTest(pv=pv):
                self.assertTrue(
                    any("virtual code, not a primary" in e for e in errors(pv)),
                    errors(pv),
                )

    def test_check_strict_exit_status(self):
        args = argparse.Namespace(pv=["SR-VA{IP:1-IP:1}P-I"], strict=True)
        with contextlib.redirect_stdout(io.StringIO()):
            status = pvname.run(args, full=False)
        self.assertEqual(status, 1)


if __name__ == "__main__":
    unittest.main()
