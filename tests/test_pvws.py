"""Unit tests for skills/epics-pv-live/scripts/pvws.py.

The tests need the websockets package, which the script itself pins through its
PEP 723 header. Run them with:

    uv run --with websockets==17.3 python -m unittest discover -s tests

Without websockets this module is skipped, so the plain
``python3 -m unittest discover -s tests`` run by pre-commit still passes.
"""

import argparse
import asyncio
import base64
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import struct
import sys
import tempfile
import time
import unittest
from http import HTTPStatus
from unittest import mock

try:
    from websockets.asyncio.server import serve
except ImportError:
    raise unittest.SkipTest(
        "websockets is not installed; run: "
        "uv run --with websockets==17.3 python -m unittest discover -s tests"
    ) from None

_SCRIPT = (
    pathlib.Path(__file__).resolve().parents[1]
    / "skills"
    / "epics-pv-live"
    / "scripts"
    / "pvws.py"
)
_spec = importlib.util.spec_from_file_location("pvws", _SCRIPT)
pvws = importlib.util.module_from_spec(_spec)
sys.modules["pvws"] = pvws
_spec.loader.exec_module(pvws)

# Messages captured from a live PVWS (status-dev) on 2026-10-25.
FIRST_ENERGY = {
    "type": "update",
    "pv": "SR:03-MG{PS:D}Energy-I",
    "vtype": "VDouble",
    "units": "GeV",
    "description": None,
    "precision": 2,
    "min": 0.0,
    "max": 0.0,
    "warn_low": 2.9,
    "warn_high": 3.2,
    "alarm_low": 2.8,
    "alarm_high": 3.3,
    "severity": "NONE",
    "value": 3.0011174629790043,
    "readonly": True,
    "seconds": 1792935749,
    "nanos": 197822530,
}
NEXT_ENERGY = {
    "type": "update",
    "pv": "SR:03-MG{PS:D}Energy-I",
    "value": 3.001017885098145,
    "seconds": 1792935750,
    "nanos": 301725409,
}
EMPTY = {
    "type": "update",
    "pv": "NOT:A:REAL:PV",
    "readonly": True,
    "seconds": 1792935749,
    "nanos": 318954801,
}
READY = {
    "type": "update",
    "pv": "SR:OPS{}Beam:Ready-Sts",
    "vtype": "VEnum",
    "severity": "NONE",
    "labels": ["Not Ready", "Ready"],
    "value": 1,
    "text": "Ready",
    "readonly": True,
    "seconds": 1792935749,
    "nanos": 0,
}


def b64(code: str, values) -> str:
    return base64.b64encode(struct.pack(f"<{len(values)}{code}", *values)).decode()


def make_token(exp: float) -> str:
    def part(obj) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    return f"{part({'alg': 'none'})}.{part({'exp': exp})}.sig"


def run_quietly(coro):
    """Run a function (or coroutine); return its result or SystemExit, stdout and stderr."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = asyncio.run(coro) if asyncio.iscoroutine(coro) else coro()
        except SystemExit as exc:
            code = exc
    return code, out.getvalue(), err.getvalue()


class PvNames(unittest.TestCase):
    def test_accepts_real_names(self):
        for name in (
            "SR:OPS-BI{DCCT:1}I:Real-I",
            "OP{1}Message.VAL$",
            "SR:P5-PPS:B{HMI}Data[6][]-Sts_.B7",
            "SR-RF{CFC:D-Cav}E:Avg-I",
        ):
            self.assertEqual(pvws.valid_pv(name), name)

    def test_rejects_urls_and_odd_names(self):
        for name in (
            "sim://sine",
            "pva://x",
            "ca://x",
            "",
            "-x",
            "a b",
            "a;b",
            "a" * 129,
        ):
            with self.assertRaises(argparse.ArgumentTypeError, msg=name):
                pvws.valid_pv(name)


class Conditions(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(pvws.parse_condition("value < 300"), ("value", "<", 300.0))
        self.assertEqual(pvws.parse_condition("value>=2.5"), ("value", ">=", 2.5))
        self.assertEqual(pvws.parse_condition("text == On"), ("text", "==", "On"))
        self.assertEqual(
            pvws.parse_condition("text != 'Not Ready'"), ("text", "!=", "Not Ready")
        )
        self.assertEqual(pvws.parse_condition("severity == MAJOR")[2], "MAJOR")

    def test_text_and_severity_operands_stay_strings(self):
        self.assertEqual(pvws.parse_condition("text == 1"), ("text", "==", "1"))
        self.assertEqual(pvws.parse_condition("text != 0"), ("text", "!=", "0"))
        self.assertEqual(pvws.parse_condition("text == '2.5'"), ("text", "==", "2.5"))
        self.assertEqual(pvws.parse_condition("severity == 1"), ("severity", "==", "1"))
        self.assertEqual(pvws.parse_condition("value == 1"), ("value", "==", 1.0))
        self.assertEqual(pvws.parse_condition("value == On"), ("value", "==", "On"))

    def test_ordering_is_only_for_value(self):
        for text in ("text < 3", "text >= 1", "severity > 0"):
            with self.assertRaises(argparse.ArgumentTypeError, msg=text):
                pvws.parse_condition(text)

    def test_numeric_looking_text_matches(self):
        state = {"connected": True, "text": "1", "value": 1}
        self.assertTrue(pvws.condition_met(pvws.parse_condition("text == 1"), state))
        self.assertFalse(pvws.condition_met(pvws.parse_condition("text == 2"), state))
        self.assertTrue(pvws.condition_met(pvws.parse_condition("text != 2"), state))

    def test_parse_rejects(self):
        for text in (
            "value < abc",
            "value < nan",
            "__import__('os') == 1",
            "value",
            "units == V",
            "value ~ 1",
        ):
            with self.assertRaises(argparse.ArgumentTypeError, msg=text):
                pvws.parse_condition(text)

    def test_met(self):
        state = {"connected": True, "value": 5.0, "text": "On", "severity": "NONE"}
        self.assertTrue(pvws.condition_met(("value", ">", 3.0), state))
        self.assertFalse(pvws.condition_met(("value", "<", 3.0), state))
        self.assertTrue(pvws.condition_met(("text", "==", "On"), state))
        self.assertTrue(pvws.condition_met(("severity", "!=", "MAJOR"), state))

    def test_not_met_without_data(self):
        self.assertFalse(
            pvws.condition_met(("value", ">", 0.0), {"connected": False, "value": 9})
        )
        self.assertFalse(pvws.condition_met(("value", ">", 0.0), {"connected": True}))
        self.assertFalse(
            pvws.condition_met(("value", ">", 0.0), {"connected": True, "value": "NaN"})
        )


class Arrays(unittest.TestCase):
    def test_every_encoding(self):
        cases = {
            "b64dbl": ("d", [1.5, -2.25]),
            "b64flt": ("f", [0.5, 4.0]),
            "b64srt": ("h", [-3, 7]),
            "b64byt": ("b", [-1, 0, 65]),
            "b64int": ("i", [123456, -9]),
        }
        for key, (code, values) in cases.items():
            self.assertEqual(pvws.decode_array(key, b64(code, values)), values, key)

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            pvws.decode_array("b64dbl", base64.b64encode(b"123").decode())
        with self.assertRaises(ValueError):
            pvws.decode_array("b64int", "not base64!!")


class Merge(unittest.TestCase):
    def test_metadata_survives_partial_updates(self):
        state = {"pv": "SR:03-MG{PS:D}Energy-I", "connected": False}
        pvws.merge(state, FIRST_ENERGY)
        pvws.merge(state, NEXT_ENERGY)
        rec = pvws.record(state)
        self.assertTrue(rec["connected"])
        self.assertEqual(rec["units"], "GeV")
        self.assertEqual(rec["precision"], 2)
        self.assertEqual(rec["value"], 3.001017885098145)
        self.assertEqual(rec["time"], "2026-10-25T13:42:30.301Z")

    def test_empty_update_means_no_value(self):
        state = {"pv": "NOT:A:REAL:PV", "connected": False}
        pvws.merge(state, EMPTY)
        rec = pvws.record(state)
        self.assertFalse(rec["connected"])
        self.assertIn("allowlist", rec["note"])
        self.assertNotIn("time", rec)
        self.assertNotIn("value", rec)

    def test_disconnect_after_connect(self):
        state = {"pv": "SR:03-MG{PS:D}Energy-I", "connected": False}
        pvws.merge(state, FIRST_ENERGY)
        pvws.merge(state, {"type": "update", "pv": state["pv"], "readonly": True})
        rec = pvws.record(state)
        self.assertFalse(rec["connected"])
        self.assertEqual(rec["note"], "disconnected")

    def test_long_string_text_is_kept_for_conditions(self):
        pv = "OP{1}Message.VAL$"
        state = {"pv": pv, "connected": False}
        msg = {
            "type": "update",
            "pv": pv,
            "vtype": "VByteArray",
            "b64byt": b64("b", list(b"Ready\0junk")),
        }
        pvws.merge(state, msg)
        self.assertEqual(state["text"], "Ready")
        self.assertTrue(pvws.condition_met(("text", "==", "Ready"), state))
        self.assertFalse(pvws.condition_met(("text", "==", "Busy"), state))
        self.assertEqual(pvws.record(state)["text"], "Ready")

    def test_plain_byte_array_has_no_text(self):
        state = {"pv": "A:bytes", "connected": False}
        pvws.merge(
            state, {"type": "update", "pv": "A:bytes", "b64byt": b64("b", [1, 2])}
        )
        self.assertNotIn("text", state)

    def test_a_new_type_drops_the_old_payload(self):
        state = {"pv": "A:x", "connected": False}
        wave = {
            "type": "update",
            "pv": "A:x",
            "vtype": "VDoubleArray",
            "b64dbl": b64("d", [1.0, 2.0]),
        }
        pvws.merge(state, wave)
        pvws.merge(
            state, {"type": "update", "pv": "A:x", "vtype": "VDouble", "value": 7.0}
        )
        rec = pvws.record(state)
        self.assertEqual(rec["vtype"], "VDouble")
        self.assertEqual(rec["value"], 7.0)
        self.assertNotIn("length", rec)
        self.assertNotIn("array", state)

    def test_a_new_type_drops_cached_metadata(self):
        state = {"pv": FIRST_ENERGY["pv"], "connected": False}
        pvws.merge(state, FIRST_ENERGY)
        self.assertEqual(state["units"], "GeV")
        pvws.merge(
            state,
            {
                "type": "update",
                "pv": FIRST_ENERGY["pv"],
                "vtype": "VEnum",
                "value": 1,
                "text": "On",
            },
        )
        rec = pvws.record(state)
        for key in ("units", "precision", "min", "max", "warn_high"):
            self.assertNotIn(key, state, key)
        self.assertEqual((rec["vtype"], rec["value"], rec["text"]), ("VEnum", 1, "On"))
        self.assertNotIn("units", rec)
        self.assertNotIn("precision", rec)
        self.assertTrue(rec["connected"])

    def test_a_new_type_drops_stale_enum_text(self):
        state = {"pv": READY["pv"], "connected": False}
        pvws.merge(state, READY)
        self.assertEqual(state["text"], "Ready")
        pvws.merge(
            state,
            {"type": "update", "pv": READY["pv"], "vtype": "VDouble", "value": 3.0},
        )
        self.assertNotIn("text", state)
        self.assertFalse(
            pvws.condition_met(pvws.parse_condition("text == Ready"), state)
        )

    def test_same_type_keeps_metadata_and_partial_updates(self):
        state = {"pv": FIRST_ENERGY["pv"], "connected": False}
        pvws.merge(state, FIRST_ENERGY)
        pvws.merge(state, {**NEXT_ENERGY, "vtype": "VDouble"})
        self.assertEqual(pvws.record(state)["value"], NEXT_ENERGY["value"])
        self.assertEqual(state["units"], "GeV")

    def test_enum(self):
        state = {"pv": READY["pv"], "connected": False}
        pvws.merge(state, READY)
        rec = pvws.record(state)
        self.assertEqual((rec["value"], rec["text"]), (1, "Ready"))
        self.assertNotIn("labels", rec)

    def test_meta_flag_drops_static_fields(self):
        state = {"pv": FIRST_ENERGY["pv"], "connected": False}
        pvws.merge(state, FIRST_ENERGY)
        rec = pvws.record(state, meta=False)
        for key in ("vtype", "units", "precision"):
            self.assertNotIn(key, rec)
        self.assertIn("severity", rec)


class Records(unittest.TestCase):
    def state(self, pv, **fields):
        return {"pv": pv, "connected": True, "vtype": "VDoubleArray", **fields}

    def test_small_array_is_listed(self):
        rec = pvws.record(self.state("A:wf", array=[1.0, 2.0, 3.0]))
        self.assertEqual(rec["value"], [1.0, 2.0, 3.0])
        self.assertEqual(rec["length"], 3)

    def test_big_array_is_summarised_unless_full(self):
        data = [float(i) for i in range(500)]
        rec = pvws.record(self.state("A:wf", array=data))
        self.assertNotIn("value", rec)
        self.assertEqual(rec["length"], 500)
        self.assertEqual(rec["array_summary"]["min"], 0.0)
        self.assertEqual(rec["array_summary"]["max"], 499.0)
        self.assertEqual(len(rec["array_summary"]["first"]), 10)
        self.assertEqual(
            len(pvws.record(self.state("A:wf", array=data), True)["value"]), 500
        )

    def test_full_is_capped(self):
        data = list(range(pvws.FULL_MAX + 5))
        rec = pvws.record(self.state("A:wf", array=data), True)
        self.assertEqual(len(rec["value"]), pvws.FULL_MAX)
        self.assertTrue(rec["truncated"])

    def test_long_string_stops_at_nul(self):
        raw = list(b"Shutters Disabled\0junk")
        rec = pvws.record(self.state("OP{1}Message.VAL$", array=raw))
        self.assertEqual(rec["text"], "Shutters Disabled")
        self.assertNotIn("value", rec)

    def test_non_finite_numbers_stay_valid_json(self):
        rec = pvws.record(self.state("A:wf", array=[float("nan"), float("inf"), 1.0]))
        self.assertEqual(rec["value"], ["NaN", "Infinity", 1.0])
        json.dumps(rec, allow_nan=False)

    def test_bad_timestamps_are_omitted(self):
        for seconds in (0, -5, 10**15):
            state = self.state("A:x", value=1, seconds=seconds, nanos=0)
            self.assertNotIn("time", pvws.record(state))


SITE = {
    "PVWS_URL": "https://pvws.example.nsls2.bnl.gov",
    "PVWS_ROLE": "PV.Read",
    "PVWS_SCOPE": "access_as_user",
    "PVWS_TOKEN_HELPER": "n2c-token",
    "PVWS_TOKEN_SUBPATH": "epics/token",
}


class Targets(unittest.TestCase):
    def test_direct_only_accepts_bnl_pvws_urls(self):
        url = "wss://pvws-dev.example.nsls2.bnl.gov/pvws/pv"
        self.assertEqual(pvws.resolve_target(url).uri, url)
        self.assertIsNone(pvws.resolve_target(url).token)
        for bad in (
            "wss://evil.example.com/pvws/pv",
            "ws://pvws-dev.example.nsls2.bnl.gov/pvws/pv",
            "wss://pvws-dev.example.nsls2.bnl.gov.evil.com/pvws/pv",
            "wss://pvws-dev.example.nsls2.bnl.gov/pvws/info",
        ):
            code, _, _ = run_quietly(lambda bad=bad: pvws.resolve_target(bad))
            self.assertIsInstance(code, SystemExit, bad)

    def with_site(self, **overrides):
        values = {**SITE, **overrides}
        return mock.patch.object(pvws, "site_values", return_value=values)

    def test_site_target_uses_wss_and_token(self):
        with tempfile.TemporaryDirectory() as creds:
            path = pathlib.Path(creds, "epics")
            path.mkdir()
            token = make_token(time.time() + 3600)
            (path / "token").write_text(token + "\n")
            env = {"N2SN_CREDS_DIR": creds}
            with self.with_site(), mock.patch.dict(os.environ, env):
                target = pvws.resolve_target(None)
        self.assertEqual(target.uri, "wss://pvws.example.nsls2.bnl.gov/pvws/pv")
        self.assertEqual(target.token, token)
        self.assertEqual(target.role, "PV.Read")

    def test_site_url_must_be_bnl(self):
        with self.with_site(PVWS_URL="https://evil.example.com"):
            _, _, err = run_quietly(lambda: pvws.load_site())
        self.assertIn("unexpected value", err)

    def test_missing_site_key(self):
        values = {k: v for k, v in SITE.items() if k != "PVWS_ROLE"}
        with mock.patch.object(pvws, "site_values", return_value=values):
            code, _, err = run_quietly(lambda: pvws.load_site())
        self.assertIsInstance(code, SystemExit)
        self.assertIn("PVWS_ROLE is not set", err)

    def test_site_needs_its_own_pvws_token_keys(self):
        for key in ("PVWS_TOKEN_SUBPATH", "PVWS_SCOPE", "PVWS_TOKEN_HELPER"):
            values = {k: v for k, v in SITE.items() if k != key}
            with mock.patch.object(pvws, "site_values", return_value=values):
                code, _, err = run_quietly(lambda: pvws.load_site())
            self.assertIsInstance(code, SystemExit, key)
            self.assertIn(f"{key} is not set", err)

    def test_observability_keys_are_not_used(self):
        values = {
            **SITE,
            "OBS_TOKEN_SUBPATH": "observability/token",
            "OBS_SCOPE": "other",
            "OBS_TOKEN_HELPER": "n2sn-obs-token.sh",
        }
        with mock.patch.object(pvws, "site_values", return_value=values):
            site = pvws.load_site()
        self.assertEqual(site["subpath"], "epics/token")
        self.assertEqual(site["scope"], "access_as_user")
        self.assertIn("n2c-token", site["ask_user"])

    def test_observability_token_is_never_read(self):
        with tempfile.TemporaryDirectory() as creds:
            obs = pathlib.Path(creds, "observability")
            obs.mkdir()
            (obs / "token").write_text(make_token(time.time() + 3600) + "\n")
            env = {"N2SN_CREDS_DIR": creds}
            with self.with_site(), mock.patch.dict(os.environ, env):
                code, _, err = run_quietly(lambda: pvws.resolve_target(None))
        self.assertIsInstance(code, SystemExit)
        self.assertIn("EPICS token missing", err)

    def test_token_subpath_must_stay_inside_the_creds_directory(self):
        with self.with_site(PVWS_TOKEN_SUBPATH="../x/token"):
            code, _, err = run_quietly(lambda: pvws.load_site())
        self.assertIsInstance(code, SystemExit)
        self.assertIn("unexpected value", err)

    def token_error(self, write):
        with tempfile.TemporaryDirectory() as creds:
            path = pathlib.Path(creds, "t")
            if write is not None:
                path.write_text(write)
            code, _, err = run_quietly(lambda: pvws.load_token(path, "Ask the user"))
        self.assertIsInstance(code, SystemExit)
        return err

    def test_token_problems_never_echo_the_token(self):
        self.assertIn("EPICS token missing", self.token_error(None))
        self.assertIn("unreadable", self.token_error("garbage"))
        expired = make_token(time.time() - 10)
        err = self.token_error(expired)
        self.assertIn("expired", err)
        self.assertNotIn(expired, err)
        about = make_token(time.time() + 30)
        self.assertIn("about to expire", self.token_error(about))
        self.assertIn("unreadable", self.token_error("a.!!!.c"))


@contextlib.asynccontextmanager
async def fake_server(handler, process_request=None):
    async with serve(
        handler, "127.0.0.1", 0, process_request=process_request
    ) as server:
        port = next(iter(server.sockets)).getsockname()[1]
        yield f"ws://127.0.0.1:{port}/pvws/pv"


def scripted(replies, received, close_after=False):
    async def handler(ws):
        auth = ws.request.headers.get("Authorization")
        received.append(("headers", {"Authorization": auth}))
        async for raw in ws:
            message = json.loads(raw)
            received.append(("message", message))
            if message["type"] == "subscribe":
                for reply in replies:
                    await ws.send(json.dumps(reply))
                if close_after:
                    await ws.close()
            elif message["type"] == "echo":
                await ws.send(raw)

    return handler


def lines(out: str) -> list[dict]:
    return [json.loads(line) for line in out.splitlines()]


class FakeServer(unittest.IsolatedAsyncioTestCase):
    async def run_cmd(self, coro):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = await coro
            except SystemExit as exc:
                code = exc
        return code, out.getvalue(), err.getvalue()

    def sent(self, received):
        return [m for kind, m in received if kind == "message"]

    async def test_get_merges_and_clears(self):
        received = []
        replies = [FIRST_ENERGY, NEXT_ENERGY, READY]
        async with fake_server(scripted(replies, received)) as uri:
            code, out, _ = await self.run_cmd(
                pvws.cmd_get(
                    pvws.Target(uri),
                    [FIRST_ENERGY["pv"], READY["pv"]],
                    timeout=3,
                    full=False,
                )
            )
        self.assertEqual(code, 0)
        recs = {r["pv"]: r for r in lines(out)}
        self.assertEqual(recs[FIRST_ENERGY["pv"]]["units"], "GeV")
        self.assertEqual(recs[READY["pv"]]["text"], "Ready")
        kinds = [m["type"] for m in self.sent(received)]
        self.assertEqual(kinds, ["subscribe", "clear"])

    async def test_get_reports_unconnected_pv(self):
        received = []
        async with fake_server(scripted([FIRST_ENERGY, EMPTY], received)) as uri:
            code, out, err = await self.run_cmd(
                pvws.cmd_get(
                    pvws.Target(uri),
                    [FIRST_ENERGY["pv"], EMPTY["pv"]],
                    timeout=0.5,
                    full=False,
                )
            )
        self.assertEqual(code, pvws.EXIT_NOT_CONNECTED)
        recs = {r["pv"]: r for r in lines(out)}
        self.assertTrue(recs[FIRST_ENERGY["pv"]]["connected"])
        self.assertFalse(recs[EMPTY["pv"]]["connected"])
        self.assertIn(EMPTY["pv"], err)

    async def test_only_subscribe_clear_echo_are_sent(self):
        received = []
        async with fake_server(scripted([FIRST_ENERGY], received)) as uri:
            await self.run_cmd(
                pvws.cmd_get(pvws.Target(uri), [FIRST_ENERGY["pv"]], 2, False)
            )
            await self.run_cmd(pvws.cmd_ping(pvws.Target(uri)))
        kinds = {m["type"] for m in self.sent(received)}
        self.assertLessEqual(kinds, {"subscribe", "clear", "echo"})
        with self.assertRaises(ValueError):
            await pvws.send(None, "write", ["A"])

    async def test_bearer_header_is_sent_only_with_a_token(self):
        for token, expected in (("a.b.c", "Bearer a.b.c"), (None, None)):
            received = []
            async with fake_server(scripted([FIRST_ENERGY], received)) as uri:
                await self.run_cmd(
                    pvws.cmd_get(
                        pvws.Target(uri, token=token), [FIRST_ENERGY["pv"]], 2, False
                    )
                )
            headers = next(v for kind, v in received if kind == "headers")
            self.assertEqual(headers.get("Authorization"), expected)

    async def test_watch_stops_after_max_updates(self):
        received = []
        replies = [FIRST_ENERGY, NEXT_ENERGY] + [
            {**NEXT_ENERGY, "value": 3.0 + i / 100, "nanos": i} for i in range(10)
        ]
        async with fake_server(scripted(replies, received)) as uri:
            code, out, err = await self.run_cmd(
                pvws.cmd_watch(
                    pvws.Target(uri), [FIRST_ENERGY["pv"]], 5, 3, None, False, False
                )
            )
        self.assertEqual(code, 0)
        self.assertEqual(len(lines(out)), 3)
        self.assertIn("reached 3 updates", err)

    async def test_watch_prints_metadata_once_and_skips_exact_repeats(self):
        received = []
        repeat = {k: v for k, v in FIRST_ENERGY.items() if k not in ("vtype", "units")}
        replies = [FIRST_ENERGY, repeat, NEXT_ENERGY]
        async with fake_server(scripted(replies, received, close_after=True)) as uri:
            code, out, _ = await self.run_cmd(
                pvws.cmd_watch(
                    pvws.Target(uri), [FIRST_ENERGY["pv"]], 5, 50, None, False, False
                )
            )
        recs = lines(out)
        self.assertEqual(code, 1)
        self.assertEqual(len(recs), 2)
        self.assertIn("units", recs[0])
        self.assertNotIn("units", recs[1])

    async def test_watch_changes_skips_same_value_new_time(self):
        received = []
        same = {**NEXT_ENERGY, "value": FIRST_ENERGY["value"], "seconds": 1792935760}
        replies = [FIRST_ENERGY, same, NEXT_ENERGY]
        async with fake_server(scripted(replies, received, close_after=True)) as uri:
            _, out, _ = await self.run_cmd(
                pvws.cmd_watch(
                    pvws.Target(uri), [FIRST_ENERGY["pv"]], 5, 50, None, True, False
                )
            )
        self.assertEqual(
            [r["value"] for r in lines(out)],
            [FIRST_ENERGY["value"], NEXT_ENERGY["value"]],
        )

    async def test_watch_reprints_metadata_when_units_change(self):
        received = []
        moved = {
            **NEXT_ENERGY,
            "value": FIRST_ENERGY["value"],
            "units": "MeV",
            "precision": 3,
        }
        replies = [FIRST_ENERGY, moved]
        async with fake_server(scripted(replies, received, close_after=True)) as uri:
            _, out, _ = await self.run_cmd(
                pvws.cmd_watch(
                    pvws.Target(uri), [FIRST_ENERGY["pv"]], 5, 50, None, True, False
                )
            )
        recs = lines(out)
        self.assertEqual(len(recs), 2)  # same value, but the metadata changed
        self.assertEqual((recs[0]["units"], recs[0]["precision"]), ("GeV", 2))
        self.assertEqual((recs[1]["units"], recs[1]["precision"]), ("MeV", 3))

    async def test_watch_reprints_metadata_when_the_type_changes(self):
        received = []
        enum = {
            "type": "update",
            "pv": FIRST_ENERGY["pv"],
            "vtype": "VEnum",
            "value": 1,
            "text": "Ready",
            "seconds": 1792935760,
            "nanos": 0,
        }
        replies = [FIRST_ENERGY, enum]
        async with fake_server(scripted(replies, received, close_after=True)) as uri:
            _, out, _ = await self.run_cmd(
                pvws.cmd_watch(
                    pvws.Target(uri), [FIRST_ENERGY["pv"]], 5, 50, None, False, False
                )
            )
        recs = lines(out)
        self.assertEqual(recs[1]["vtype"], "VEnum")
        self.assertNotIn("units", recs[1])
        self.assertEqual(recs[1]["text"], "Ready")

    async def test_watch_until(self):
        received = []
        low = {**NEXT_ENERGY, "value": 1.0}
        high = {**NEXT_ENERGY, "value": 400.0, "nanos": 1}
        later = {**NEXT_ENERGY, "value": 500.0, "nanos": 2}
        cond = pvws.parse_condition("value > 300")
        async with fake_server(
            scripted([FIRST_ENERGY, low, high, later], received)
        ) as uri:
            code, out, err = await self.run_cmd(
                pvws.cmd_watch(
                    pvws.Target(uri), [FIRST_ENERGY["pv"]], 5, 50, cond, False, False
                )
            )
        self.assertEqual(code, 0)
        self.assertEqual(lines(out)[-1]["value"], 400.0)
        self.assertIn("condition met", err)

    async def test_watch_until_not_met_has_its_own_exit_code(self):
        received = []
        cond = pvws.parse_condition("value > 300")
        async with fake_server(scripted([FIRST_ENERGY], received)) as uri:
            code, _, err = await self.run_cmd(
                pvws.cmd_watch(
                    pvws.Target(uri), [FIRST_ENERGY["pv"]], 0.5, 50, cond, False, False
                )
            )
        self.assertEqual(code, pvws.EXIT_NOT_MET)
        self.assertIn("elapsed", err)

    async def test_server_error_message_is_reported_not_fatal(self):
        received = []
        replies = [{"type": "error", "message": "Unknown message type"}, FIRST_ENERGY]
        async with fake_server(scripted(replies, received)) as uri:
            code, out, err = await self.run_cmd(
                pvws.cmd_get(pvws.Target(uri), [FIRST_ENERGY["pv"]], 2, False)
            )
        self.assertEqual(code, 0)
        self.assertIn("PVWS error: Unknown message type", err)
        self.assertTrue(lines(out)[0]["connected"])

    async def test_array_update_is_decoded(self):
        received = []
        wave = {
            "type": "update",
            "pv": "A:wf",
            "vtype": "VDoubleArray",
            "severity": "NONE",
            "b64dbl": b64("d", [1.0, 2.0, 3.0]),
            "seconds": 1792935749,
            "nanos": 0,
        }
        async with fake_server(scripted([wave], received)) as uri:
            _, out, _ = await self.run_cmd(
                pvws.cmd_get(pvws.Target(uri), ["A:wf"], 2, False)
            )
        self.assertEqual(lines(out)[0]["value"], [1.0, 2.0, 3.0])

    async def test_watch_until_text_on_a_long_string_pv(self):
        pv = "OP{1}Message.VAL$"

        def update(text, nanos):
            return {
                "type": "update",
                "pv": pv,
                "vtype": "VByteArray",
                "severity": "NONE",
                "b64byt": b64("b", list(text.encode() + b"\0")),
                "seconds": 1792935749,
                "nanos": nanos,
            }

        cond = pvws.parse_condition("text == Ready")
        received = []
        replies = [update("Busy", 0), update("Ready", 1), update("Later", 2)]
        async with fake_server(scripted(replies, received)) as uri:
            code, out, err = await self.run_cmd(
                pvws.cmd_watch(pvws.Target(uri), [pv], 3, 50, cond, False, False)
            )
        self.assertEqual(code, 0)
        self.assertEqual([r["text"] for r in lines(out)], ["Busy", "Ready"])
        self.assertIn("condition met", err)

    async def test_get_fails_when_a_pv_loses_its_value_again(self):
        received = []
        lost = {"type": "update", "pv": FIRST_ENERGY["pv"], "readonly": True}
        replies = [FIRST_ENERGY, lost, READY]
        async with fake_server(scripted(replies, received)) as uri:
            code, out, err = await self.run_cmd(
                pvws.cmd_get(
                    pvws.Target(uri),
                    [FIRST_ENERGY["pv"], READY["pv"]],
                    timeout=0.5,
                    full=False,
                )
            )
        self.assertEqual(code, pvws.EXIT_NOT_CONNECTED)
        recs = {r["pv"]: r for r in lines(out)}
        self.assertFalse(recs[FIRST_ENERGY["pv"]]["connected"])
        self.assertTrue(recs[READY["pv"]]["connected"])
        self.assertIn(FIRST_ENERGY["pv"], err)

    async def test_get_succeeds_when_a_pv_that_lost_its_value_comes_back(self):
        received = []
        lost = {"type": "update", "pv": FIRST_ENERGY["pv"], "readonly": True}
        replies = [FIRST_ENERGY, lost, NEXT_ENERGY, READY]
        async with fake_server(scripted(replies, received)) as uri:
            code, out, _ = await self.run_cmd(
                pvws.cmd_get(
                    pvws.Target(uri),
                    [FIRST_ENERGY["pv"], READY["pv"]],
                    timeout=2,
                    full=False,
                )
            )
        self.assertEqual(code, 0)
        recs = {r["pv"]: r for r in lines(out)}
        self.assertEqual(recs[FIRST_ENERGY["pv"]]["value"], NEXT_ENERGY["value"])

    def wave(self, values, nanos=0):
        return {
            "type": "update",
            "pv": "A:wf",
            "vtype": "VDoubleArray",
            "severity": "NONE",
            "b64dbl": b64("d", values),
            "seconds": 1792935749,
            "nanos": nanos,
        }

    async def watch_waves(self, updates, changes=True, full=False):
        received = []
        async with fake_server(scripted(updates, received, close_after=True)) as uri:
            _, out, _ = await self.run_cmd(
                pvws.cmd_watch(pvws.Target(uri), ["A:wf"], 5, 50, None, changes, full)
            )
        return lines(out)

    async def test_watch_changes_sees_a_change_the_summary_does_not_show(self):
        base = [float(i) for i in range(500)]
        moved = list(base)
        moved[50] = 50.5  # not in first-10, min or max
        recs = await self.watch_waves([self.wave(base), self.wave(moved, 1)])
        self.assertEqual(len(recs), 2)
        self.assertEqual(recs[0]["array_summary"], recs[1]["array_summary"])

    async def test_watch_changes_sees_a_change_beyond_the_full_cap(self):
        size = pvws.FULL_MAX + 5
        base = [0.0] * size
        moved = list(base)
        moved[size - 1] = 1.0  # past the printed 10000 elements
        recs = await self.watch_waves([self.wave(base), self.wave(moved, 1)], full=True)
        self.assertEqual(len(recs), 2)
        self.assertTrue(recs[0]["truncated"])

    async def test_watch_changes_still_skips_an_identical_array(self):
        base = [float(i) for i in range(500)]
        recs = await self.watch_waves([self.wave(base), self.wave(base, 1)])
        self.assertEqual(len(recs), 1)

    async def test_watch_long_string_ignores_bytes_after_the_terminator(self):
        pv = "OP{1}Message.VAL$"

        def update(tail, nanos):
            return {
                "type": "update",
                "pv": pv,
                "vtype": "VByteArray",
                "b64byt": b64("b", list(b"Ready\0" + tail)),
                "seconds": 1792935749,
                "nanos": nanos,
            }

        received = []
        replies = [update(b"aaa", 0), update(b"bbb", 1)]
        async with fake_server(scripted(replies, received, close_after=True)) as uri:
            _, out, _ = await self.run_cmd(
                pvws.cmd_watch(pvws.Target(uri), [pv], 5, 50, None, True, False)
            )
        self.assertEqual(len(lines(out)), 1)

    async def test_ping(self):
        async with fake_server(scripted([], [])) as uri:
            code, out, _ = await self.run_cmd(pvws.cmd_ping(pvws.Target(uri)))
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])


class Handshake(unittest.IsolatedAsyncioTestCase):
    async def fail_with(self, status, body, **kw):
        def process_request(connection, request):
            response = connection.respond(status, body)
            for name, value in kw.items():
                response.headers[name.replace("_", "-")] = value
            return response

        async def handler(ws):
            raise AssertionError("handshake should not complete")

        target = pvws.Target(
            "",
            token="a.b.c",
            role="PV.Read",
            scope="access_as_user",
            ask_user="Ask the user to run n2c-token on the host",
        )
        async with fake_server(handler, process_request) as uri:
            target = pvws.Target(
                uri, "a.b.c", "PV.Read", "access_as_user", target.ask_user
            )
            err = io.StringIO()
            with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
                await pvws.cmd_get(target, ["A"], 1, False)
        return err.getvalue()

    async def test_401_asks_for_a_new_token(self):
        err = await self.fail_with(HTTPStatus.UNAUTHORIZED, "no\n")
        self.assertIn("Token rejected", err)
        self.assertIn("n2c-token", err)

    async def test_403_missing_role(self):
        err = await self.fail_with(
            HTTPStatus.FORBIDDEN, '{"error":"forbidden","error_description":"role"}'
        )
        self.assertIn("lacks the PV.Read role", err)

    async def test_403_missing_scope(self):
        err = await self.fail_with(
            HTTPStatus.FORBIDDEN, '{"error":"insufficient_scope"}'
        )
        self.assertIn("lacks the access_as_user scope", err)

    async def test_404_says_the_endpoint_is_not_deployed(self):
        err = await self.fail_with(HTTPStatus.NOT_FOUND, "<html>404</html>")
        self.assertIn("HTTP 404", err)
        self.assertIn("not deployed", err)
        self.assertNotIn("a.b.c", err)

    async def test_redirects_are_not_followed(self):
        err = await self.fail_with(
            HTTPStatus.FOUND, "", Location="ws://127.0.0.1:1/elsewhere"
        )
        self.assertIn("HTTP 302", err)
        self.assertNotIn("a.b.c", err)

    async def test_connection_refused_is_a_clean_error(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            await pvws.cmd_ping(pvws.Target("ws://127.0.0.1:1/pvws/pv"))
        self.assertIn("Cannot use PVWS", err.getvalue())


if __name__ == "__main__":
    unittest.main()
