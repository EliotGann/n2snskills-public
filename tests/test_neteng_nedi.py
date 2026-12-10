"""Tests for neteng-nedi against a fake NeDi API on 127.0.0.1. No network, no real credentials.

Standard library only, so pre-commit runs them with:

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

import base64
import contextlib
import http.server
import importlib.util
import io
import ipaddress
import itertools
import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from typing import ClassVar
from unittest import mock

_SCRIPT = (
    Path(__file__).resolve().parent.parent
    / "skills"
    / "neteng-nedi"
    / "scripts"
    / "neteng_nedi.py"
)
_spec = importlib.util.spec_from_file_location("neteng_nedi", _SCRIPT)
nn = importlib.util.module_from_spec(_spec)
sys.modules["neteng_nedi"] = nn
_spec.loader.exec_module(nn)


def make_jwt(exp: float | None = None, **claims) -> str:
    def part(data: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    payload = {"exp": time.time() + 3600 if exp is None else exp, **claims}
    return f"{part({'alg': 'RS256', 'typ': 'JWT'})}.{part(payload)}.c2lnbmF0dXJlLXRlc3Q"


TOKEN = make_jwt(upn="someone@example.org")
HELPER = "n2sn-obs-token.sh"
SECRETS = ("SECRETRO", "SECRETRW", "SECRETLOGIN", "SECRETV3")

HOST_ROW = {
    "machine": "x86_64",
    "nedi": "%VERSION%",
    "nodename": "nedi-test",
    "release": "5.14",
    "sysname": "Linux",
    "version": "#1",
}


def ipn(text: str) -> int:
    return int(ipaddress.IPv4Address(text))


IP = {
    "a": 3221225985,
    "b": 3221225986,
    "c": 3221225987,
    "host": 3221226034,
}  # 192.0.2.1, .2, .3, .50


def device(name: str, ip: int, **extra) -> dict:
    return {
        "device": name,
        "devip": ip,
        "type": "EX4300",
        "vendor": "Juniper",
        "devos": "Junos 21",
        "location": "Bldg 901 Rack 1",
        "serial": f"SN-{name}",
        "devgroup": "core",
        "firstdis": 1715789040,
        "lastdis": 1793957401,
        "contact": "netops@example.org",
        "description": "Juniper EX4300",
        "bootimage": "junos.img",
        "sysobjid": "1.3.6.1.4.1.2636",
        "snmpversion": 2,
        "readcomm": "SECRETRO",
        "writecomm": "SECRETRW",
        "login": "SECRETLOGIN",
        "snmpv3pass": "SECRETV3",
        "cuslabel": "x",
        "cusvalue": "y",
        **extra,
    }


_IDX = itertools.count(1)
NOW = int(time.time())


def iface(
    dev: str, name: str, stat: int, alias: str = "", speed: int = 1_000_000_000, **extra
) -> dict:
    return {
        "device": dev,
        "ifname": name,
        "alias": alias,
        "ifstat": stat,
        "speed": speed,
        "duplex": "-",
        "pvid": 22,
        "iftype": 6,
        "poe": 0,
        "inerr": 0,
        "outerr": 1,
        "indis": 0,
        "outdis": 0,
        "lastchg": 1793957401,
        "ifidx": next(_IDX),
        "comment": "",
        "lagidx": 0,
        "dinoct": 0,
        "doutoct": 0,
        "dinerr": 0,
        "douterr": 0,
        "dindis": 0,
        "doutdis": 0,
        **extra,
    }


DATA = {
    "devices": [
        device("sw-a1", IP["a"]),
        device("sw-b2", IP["b"], location="Bldg 902"),
        device("ap-c3", IP["c"], type="AP", vendor="Aruba"),
        device("1c:28:af:ca:d1:a2", 0, type="MODEL: 535", vendor="Hewlett-Packard"),
        device("rt-e5", 3221225988, lastdis=1793957401),
    ],
    "interfaces": [
        iface(
            "rt-e5",
            "Gi1/0/1",
            3,
            "host x",
            comment="LLDP:host-x",
            lagidx=1000010,
            dinoct=5000,
            doutoct=9000,
            doutdis=500,
            outdis=9000,
        ),
        iface(
            "rt-e5",
            "Gi1/0/2",
            3,
            "host y",
            comment="LLDP:host-y",
            lagidx=1000010,
            doutdis=50,
            outdis=60,
        ),
        iface("rt-e5", "Po1", 3, "channel", ifidx=1000010),
        iface("rt-e5", "Gi1/0/3", 1, "quiet", 0, outdis=70000),
        iface("rt-e5", "Gi1/0/4", 3, "free", comment="free text, not lldp"),
        iface("sw-d4", "Gi1/0/1", 3, "host a"),
        iface("sw-d4", "Gi1/0/2", 3, "host b"),
        iface("sw-d4", "Gi1/0/10", 3, "host c"),
        iface("sw-d4", "Gi1/0/3", 1, "spare", 0),
        iface("sw-d4", "Gi1/0/4", 0, "", 0),
        iface("sw-s5", "Et1", 3, "tagged host", comment="LLDP:tagged1", pvid=750),
        iface(
            "sw-p1",
            "Et1",
            3,
            "host p",
            comment="LLDP:hostp",
            pvid=750,
            outdis=5000,
            doutdis=40,
        ),
        iface("sw-p1", "Et10", 1, "reserved", 0, pvid=751),
        iface("sw-p1", "Et2", 1, "", 0, pvid=750),
        iface("sw-p1", "Et3", 0, "", 0, pvid=750),
        iface("sw-p1", "Et5", 1, "spare cable", 0, pvid=751),
        iface("sw-p1", "Et4", 3, "", pvid=751),
        iface("sw-p1", "Po1", 3, "", pvid=0),
        iface(
            "sw-t1",
            "Et1",
            3,
            "host one",
            comment="LLDP:histhost",
            pvid=750,
            dinoct=10,
            doutoct=10,
        ),
        iface(
            "sw-t1",
            "Et2",
            3,
            "camera",
            100_000_000,
            pvid=751,
            inoct=5,
            outoct=5,
            dinoct=7,
        ),
        iface("sw-t1", "Et3", 3, "** NOT IN USE **", pvid=750),
        iface("sw-t1", "Et4", 1, "** NOT IN USE **", 0, pvid=750),
        iface("sw-t1", "Et5", 1, "pilatus", 0, pvid=750),
        iface("sw-t1", "Et6", 1, "", 0, pvid=750),
        iface("sw-t1", "Et7", 1, "", 0, pvid=750, inoct=900, outoct=100),
        iface("sw-t1", "Et8", 0, "off", 0, pvid=750),
        iface("sw-t1", "Et9", 3, "", pvid=750),
        iface(
            "sw-t1",
            "Et10",
            3,
            "AS0001-X-01 (PO 1)",
            10_000_000_000,
            comment="LLDP:as0001-x-01",
            pvid=1,
            lagidx=1000099,
        ),
        iface(
            "sw-t1",
            "Et11",
            3,
            "AS0001-X-01 (PO 1)",
            10_000_000_000,
            comment="LLDP:as0001-x-01",
            pvid=1,
            lagidx=1000099,
        ),
        iface("sw-t1", "Et12", 3, "has a | bar and password: SECRETPW123", pvid=751),
        iface("sw-t1", "Et13", 3, "labpc-12,labpc-12-751", pvid=751),
        iface("sw-t1", "Et14", 3, "otherpc-751", pvid=751),
        iface(
            "sw-t1",
            "Po1",
            3,
            "AS0001-X-01 (PO 1)",
            20_000_000_000,
            pvid=758,
            iftype=161,
            ifidx=1000099,
        ),
        iface("sw-t1", "Vl750", 3, "", pvid=0, iftype=136),
        iface("sw-t1", "Mgmt1", 1, "", 0, pvid=0),
        iface("sw-t3", "Et1", 128, "", 0, pvid=750),
        iface("sw-t3", "Et2", 1, "", 0, pvid=750),
        iface("sw-t3", "Et3", 77, "", 0, pvid=750),
        iface("sw-s1", "Et1", 3, "mars3 eth", comment="LLDP:mars3.example.org"),
        iface("sw-s1", "Et2", 3, "", comment="LLDP:mars30.example.org"),
        iface(
            "sw-s4",
            "Et7",
            3,
            "dual",
            comment="LLDP:mars3.example.org LLDP:0c42a1e471f6",
        ),
        iface(
            "sw-s3",
            "Et5",
            3,
            "pdu",
            comment="LLDP:datactr-pdu-rgb1-a",
            speed=100_000_000,
        ),
        iface("sw-a1", "Gi1/0/1", 3, "uplink to core"),
        iface("sw-a1", "Gi1/0/2", 1, "spare", 0),
        iface("sw-a1", "Gi1/0/3", 0, "", 0),
        iface("sw-a1", "Gi1/0/4", 128, "ap", 0),
        iface("sw-b2", "Gi1/0/1", 3),
    ],
    "nodes": [
        {
            "mac": "aa7700000001",
            "device": "sw-t1",
            "ifname": "Et2",
            "vlanid": 751,
            "oui": "x",
            "nodesc": "",
            "firstseen": 1,
            "lastseen": NOW - 60,
        },
        {
            "mac": "aa7700000002",
            "device": "sw-t1",
            "ifname": "Et2",
            "vlanid": 752,
            "oui": "x",
            "nodesc": "",
            "firstseen": 1,
            "lastseen": NOW - 60,
        },
        {
            "mac": "aa7700000013",
            "device": "sw-t1",
            "ifname": "Et13",
            "vlanid": 751,
            "oui": "x",
            "nodesc": "",
            "firstseen": 1,
            "lastseen": NOW - 60,
        },
        {
            "mac": "aa7700000014",
            "device": "sw-t1",
            "ifname": "Et14",
            "vlanid": 751,
            "oui": "x",
            "nodesc": "",
            "firstseen": 1,
            "lastseen": NOW - 60,
        },
        {
            "mac": "aa7700000003",
            "device": "sw-t1",
            "ifname": "Et7",
            "vlanid": 750,
            "oui": "x",
            "nodesc": "",
            "firstseen": 1,
            "lastseen": NOW - 90000,
        },
        {
            "mac": "aa3300000001",
            "device": "sw-p1",
            "ifname": "Et10",
            "vlanid": 750,
            "oui": "x",
            "nodesc": "",
            "firstseen": 1,
            "lastseen": 2,
        },
        {
            "mac": "00e04c680102",
            "device": "sw-a1",
            "ifname": "Gi1/0/1",
            "vlanid": 22,
            "oui": "Realtek",
            "nodesc": "",
            "noduser": "someone",
            "firstseen": 1715789040,
            "lastseen": 1793957401,
            "metric": "GGGG",
        },
        {
            "mac": "aa0000000001",
            "device": "sw-d4",
            "ifname": "Gi1/0/1",
            "vlanid": 10,
            "oui": "x",
            "nodesc": "",
            "firstseen": 1,
            "lastseen": 2,
        },
        {
            "mac": "aa0000000002",
            "device": "sw-d4",
            "ifname": "Gi1/0/1",
            "vlanid": 10,
            "oui": "x",
            "nodesc": "",
            "firstseen": 1,
            "lastseen": 2,
        },
        {
            "mac": "aa0000000003",
            "device": "sw-d4",
            "ifname": "Gi1/0/2",
            "vlanid": 10,
            "oui": "x",
            "nodesc": "",
            "firstseen": 1,
            "lastseen": 2,
        },
        {
            "mac": "aa0000000004",
            "device": "sw-d4",
            "ifname": "Gi1/0/2",
            "vlanid": 20,
            "oui": "x",
            "nodesc": "",
            "firstseen": 1,
            "lastseen": 2,
        },
        {
            "mac": "aa0000000005",
            "device": "sw-d4",
            "ifname": "Gi1/0/9",
            "vlanid": 30,
            "oui": "x",
            "nodesc": "",
            "firstseen": 1,
            "lastseen": 2,
        },
    ],
    "nodarp": [
        {
            "mac": "aa8800000001",
            "nodip": ipn("10.88.0.1"),
            "aname": "deadbeef.example.org",
            "arpdevice": "rt-1",
            "arpifname": "Vl880",
            "srvos": "",
            "ipupdate": NOW - 100,
        },
        {
            "mac": "aa7700000001",
            "nodip": ipn("10.161.0.5"),
            "aname": "camhost.nsls2.bnl.local",
            "arpdevice": "rt-1",
            "arpifname": "Vl751",
            "srvos": "",
            "ipupdate": NOW - 100,
        },
        {
            "mac": "aa7700000002",
            "nodip": ipn("10.161.0.9"),
            "aname": "",
            "arpdevice": "rt-1",
            "arpifname": "Vl751",
            "srvos": "",
            "ipupdate": NOW - 100,
        },
        {
            "mac": "aa7700000013",
            "nodip": ipn("10.161.0.13"),
            "aname": "otherpc.nsls2.bnl.local",
            "arpdevice": "rt-1",
            "arpifname": "Vl751",
            "srvos": "",
            "ipupdate": NOW - 100,
        },
        {
            "mac": "aa7700000014",
            "nodip": ipn("10.161.0.14"),
            "aname": "otherpc-751.nsls2.bnl.gov",
            "arpdevice": "rt-1",
            "arpifname": "Vl751",
            "srvos": "",
            "ipupdate": NOW - 100,
        },
        {
            "mac": "aa5500000001",
            "nodip": ipn("10.160.0.77"),
            "aname": "histhost.nsls2.bnl.gov",
            "arpdevice": "rt-1",
            "arpifname": "Vl750",
            "srvos": "",
            "ipupdate": NOW - 100,
        },
        {
            "mac": "aa9900000001",
            "nodip": ipn("10.161.0.200"),
            "aname": "someone-else",
            "arpdevice": "rt-1",
            "arpifname": "Vl751",
            "srvos": "",
            "ipupdate": NOW - 100,
        },
        {
            "mac": "aa1100000001",
            "nodip": ipn("10.171.6.152"),
            "aname": "tagged1.example.org",
            "arpdevice": "rt-1",
            "arpifname": "Vl759",
            "srvos": "",
            "ipupdate": NOW - 100,
        },
        {
            "mac": "00e04c680102",
            "nodip": IP["host"],
            "aname": "host1.example.org",
            "arpdevice": "rt-1",
            "arpifname": "vlan22",
            "srvos": "Linux",
            "ipupdate": 1793957401,
        },
    ],
    "links": [
        {
            "device": "sw-t1",
            "ifname": "Et1",
            "neighbor": "histhost",
            "nbrifname": "aa5500000001",
            "bandwidth": 1_000_000_000,
            "linktype": "LLDP",
            "linkdesc": "IP:10.160.0.99 Linux histhost",
            "nbrvlanid": None,
            "time": 1793957401,
        },
        {
            "device": "sw-s5",
            "ifname": "Et1",
            "neighbor": "tagged1",
            "nbrifname": "aa1100000001",
            "bandwidth": 1_000_000_000,
            "linktype": "LLDP",
            "linkdesc": "IP:10.168.40.25 Linux tagged1 5.14",
            "nbrvlanid": None,
            "time": 1793957401,
        },
        {
            "device": "sw-p1",
            "ifname": "Et1",
            "neighbor": "hostp",
            "nbrifname": "aa2200000001",
            "bandwidth": 1_000_000_000,
            "linktype": "LLDP",
            "linkdesc": "IP:10.168.40.77 Linux hostp 5.14",
            "nbrvlanid": None,
            "time": 1793957401,
        },
        {
            "device": "sw-s6",
            "ifname": "Et1",
            "neighbor": "x30",
            "nbrifname": "eno1",
            "bandwidth": 1_000_000_000,
            "linktype": "LLDP",
            "linkdesc": "IP:10.165.1.30 Linux x30",
            "nbrvlanid": None,
            "time": 1793957401,
        },
        {
            "device": "sw-s1",
            "ifname": "Et1",
            "neighbor": "mars3.example.org",
            "nbrifname": "eno1",
            "bandwidth": 100_000_000_000,
            "linktype": "LLDP",
            "linkdesc": "IP:10.165.1.3 Linux mars3 5.14.0",
            "nbrvlanid": None,
            "time": 1793957401,
        },
        {
            "device": "sw-s2",
            "ifname": "Et1",
            "neighbor": "mars3.example.org",
            "nbrifname": "eno2",
            "bandwidth": 100_000_000_000,
            "linktype": "LLDP",
            "linkdesc": "IP:10.165.1.3 Linux mars3 5.14.0",
            "nbrvlanid": None,
            "time": 1793957401,
        },
        {
            "device": "sw-s1",
            "ifname": "Et2",
            "neighbor": "mars30.example.org",
            "nbrifname": "eno1",
            "bandwidth": 1_000_000_000,
            "linktype": "LLDP",
            "linkdesc": "IP:  ",
            "nbrvlanid": None,
            "time": 1793957401,
        },
        {
            "device": "sw-s3",
            "ifname": "Et5",
            "neighbor": "datactr-pdu-rgb1-a",
            "nbrifname": "",
            "bandwidth": 100_000_000,
            "linktype": "LLDP",
            "linkdesc": "IP:10.165.9.9 PDU firmware 1.2",
            "nbrvlanid": None,
            "time": 1793957401,
        },
        {
            "device": "sw-a1",
            "ifname": "Gi1/0/48",
            "neighbor": "sw-b2",
            "nbrifname": "Gi1/0/48",
            "bandwidth": 10_000_000_000,
            "linktype": "LLDP",
            "linkdesc": "",
            "nbrvlanid": 0,
            "time": 1793957401,
        },
        {
            "device": "ap-c3",
            "ifname": "eth0",
            "neighbor": "sw-a1",
            "nbrifname": "Gi1/0/4",
            "bandwidth": 1_000_000_000,
            "linktype": "LLDP",
            "linkdesc": "",
            "nbrvlanid": 0,
            "time": 1793957401,
        },
    ],
    "modules": [
        {
            "device": "sw-a1",
            "slot": "1",
            "modclass": 3,
            "moddesc": "linecard",
            "model": "EX4300-48T",
            "serial": "M1",
            "hw": "1",
            "fw": "2",
            "sw": "3",
        },
        {
            "device": "sw-a1",
            "slot": "0",
            "modclass": 10,
            "moddesc": "psu",
            "model": "PSU-1",
            "serial": "M2",
            "hw": "",
            "fw": "",
            "sw": "",
        },
    ],
    "vlans": [
        {
            "device": "sw-t1",
            "vlanid": 750,
            "vlanname": "10.160.0.0/24",
            "netid": 1,
            "viopts": 0,
        },
        {
            "device": "sw-t1",
            "vlanid": 751,
            "vlanname": "10.161.0.0/24",
            "netid": 1,
            "viopts": 0,
        },
        {"device": "sw-a1", "vlanid": 22, "vlanname": "users", "netid": 1, "viopts": 0},
        {"device": "sw-a1", "vlanid": 350, "vlanname": "mgmt", "netid": 1, "viopts": 0},
        {"device": "sw-b2", "vlanid": 22, "vlanname": "users", "netid": 1, "viopts": 0},
    ],
    "networks": [
        {
            "device": "sw-a1",
            "ifname": "irb.22",
            "ifip": IP["a"],
            "ifip6": "",
            "prefix": 24,
            "status": 3,
            "vrfname": "",
        }
    ],
    "iftrack": [
        {
            "mac": "00e04c680102",
            "device": "sw-a1",
            "ifname": "Gi1/0/1",
            "vlanid": 22,
            "ifupdate": 1793957401,
        },
        {
            "mac": "00e04c680102",
            "device": "sw-b2",
            "ifname": "Gi1/0/5",
            "vlanid": 22,
            "ifupdate": 1790000000,
        },
    ],
    "iptrack": [
        {
            "mac": "aa5500000001",
            "nodip": ipn("10.160.1.5"),
            "arpdevice": "rt-1",
            "arpifname": "Vl760",
            "ipupdate": NOW - 100,
        },
        {
            "mac": "aa5500000001",
            "nodip": ipn("10.161.1.5"),
            "arpdevice": "rt-1",
            "arpifname": "Vl761",
            "ipupdate": NOW - 200,
        },
        {
            "mac": "aa1100000001",
            "nodip": ipn("10.171.6.152"),
            "arpdevice": "rt-1",
            "arpifname": "Vl759",
            "ipupdate": NOW - 100,
        },
        {
            "mac": "aa1100000001",
            "nodip": ipn("10.168.43.25"),
            "arpdevice": "rt-1",
            "arpifname": "Vl753",
            "ipupdate": NOW - 4000,
        },
        {
            "mac": "aa1100000001",
            "nodip": ipn("10.168.40.25"),
            "arpdevice": "rt-1",
            "arpifname": "Vl750",
            "ipupdate": NOW - 5000,
        },
        {
            "mac": "aa1100000001",
            "nodip": ipn("10.168.40.25"),
            "arpdevice": "rt-1",
            "arpifname": "Vl750",
            "ipupdate": NOW - 8000,
        },
        {
            "mac": "aa2200000001",
            "nodip": ipn("10.168.40.77"),
            "arpdevice": "rt-1",
            "arpifname": "Vl750",
            "ipupdate": NOW - 100,
        },
        {
            "mac": "aa2200000001",
            "nodip": ipn("10.168.43.77"),
            "arpdevice": "rt-1",
            "arpifname": "Vl753",
            "ipupdate": NOW - 200,
        },
        {
            "mac": "00e04c680102",
            "nodip": IP["host"],
            "arpdevice": "rt-1",
            "arpifname": "vlan22",
            "ipupdate": 1793957401,
        },
        {
            "mac": "00e04c680102",
            "nodip": IP["c"],
            "arpdevice": "rt-1",
            "arpifname": "vlan22",
            "ipupdate": 1790000000,
        },
    ],
    "nodnd": [
        {
            "mac": "00e04c680102",
            "nddevice": "rt-1",
            "ndifname": "vlan22",
            "nodip6": "2001:db8::50",
            "aaaaname": "host1.example.org",
            "srv6os": "Linux",
            "ip6update": 1793957401,
        },
        {
            "mac": "00e04c680102",
            "nddevice": "rt-1",
            "ndifname": "vlan22",
            "nodip6": "fe80::2e0:4cff:fe68:102",
            "aaaaname": "",
            "srv6os": "",
            "ip6update": 1793957401,
        },
    ],
    "events": [
        {
            "id": 1,
            "time": NOW - 100,
            "level": 150,
            "class": "nedn",
            "source": "sw-a1",
            "device": "sw-a1",
            "info": "SNMP failed with No response from remote host",
        },
        {
            "id": 2,
            "time": NOW - 3 * 3600,
            "level": 100,
            "class": "secp",
            "source": "sw-b2",
            "device": "sw-b2",
            "info": "9 IP addresses for MAC exceed ARP poison threshold of 9",
        },
        {
            "id": 3,
            "time": NOW - 30 * 3600,
            "level": 15,
            "class": "nedq",
            "source": "sw-a1",
            "device": "sw-a1",
            "info": "LLDP sees x with unusable IP on Et9",
        },
        {
            "id": 4,
            "time": NOW - 5 * 3600,
            "level": 250,
            "class": "lnop",
            "source": "ap-c3",
            "device": "",
            "info": "SNMP community string SECRETCOMM was rejected; password: SECRETPW123",
        },
        {
            "id": 5,
            "time": NOW - 5 * 86400,
            "level": 30,
            "class": "ifop",
            "source": "sw-a1",
            "device": "sw-a1",
            "info": "x" * 400,
        },
        {
            "id": 9,
            "time": NOW - 20 * 86400,
            "level": 50,
            "class": "secn",
            "source": "sw-t1",
            "device": "sw-t1",
            "info": "Node aa7700000009 (Vendor) appeared on Et2 camera Vl753 (10.163.0.0/24)",
        },
        {
            "id": 10,
            "time": NOW - 20 * 86400 - 5,
            "level": 50,
            "class": "secn",
            "source": "sw-t1",
            "device": "sw-t1",
            "info": "Node aa7700000010 (Vendor) appeared on Et9 Vl750 (10.160.0.0/24)",
        },
        {
            "id": 6,
            "time": NOW - 9 * 86400,
            "level": 100,
            "class": "ifop",
            "source": "sw-p1",
            "device": "sw-p1",
            "info": "Et1 went down, previous status change on Mon Nov 2 14:00:01 2026",
        },
        {
            "id": 7,
            "time": NOW - 9 * 86400 - 60,
            "level": 100,
            "class": "ifop",
            "source": "sw-p1",
            "device": "sw-p1",
            "info": "Et10 went down, previous status change on Mon Nov 2 14:00:01 2026",
        },
        {
            "id": 8,
            "time": NOW - 9 * 86400 - 120,
            "level": 150,
            "class": "lnc",
            "source": "sw-p1",
            "device": "sw-p1",
            "info": "Et1 (hostp) changed speed from 1G to 100M",
        },
    ],
}
ALLOWED_TABLES = set(
    DATA
)  # the fake serves the same tables HAProxy lets through; others get the proxy's 403


class FakeNedi(http.server.BaseHTTPRequestHandler):
    log: ClassVar[list[dict]] = []
    force: tuple[int, dict, bytes] | None = None
    allowed: set | None = None
    fail_tables: ClassVar[
        dict
    ] = {}  # table -> HTTP status, to fail one table of a command

    def log_message(self, *args):
        pass

    def reply(self, status: int, body: bytes, headers: dict | None = None) -> None:
        self.send_response(status)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        params = urllib.parse.parse_qs(url.query, keep_blank_values=True)
        FakeNedi.log.append(
            {
                "method": "GET",
                "path": url.path,
                "params": params,
                "auth": self.headers.get("Authorization"),
                "raw": url.query,
                "headers": {key.lower() for key in self.headers},
            }
        )
        if FakeNedi.force:
            status, headers, body = FakeNedi.force
            return self.reply(status, body, headers)
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self.reply(
                401, b'{"error":"invalid_token"}', {"Content-Type": "application/json"}
            )
        table = params.get("t", [""])[0]
        if table in FakeNedi.fail_tables:
            return self.reply(
                FakeNedi.fail_tables[table], b"{}", {"Content-Type": "application/json"}
            )
        if url.path != "/query.php" or table not in (
            FakeNedi.allowed or ALLOWED_TABLES
        ):
            return self.reply(
                403, b"<html>FORBIDDEN-PAGE</html>", {"Content-Type": "text/html"}
            )
        rows = list(DATA[table])
        query = params.get("q", [""])[0]
        if query:
            found = re.match(r"^(\w+) (=|LIKE|<|>) (.+)$", query)
            if not found:
                return self.reply(200, b"ERR400:Invalid query!")
            column, operator, value = found.groups()
            rows = [row for row in rows if self.match(row.get(column), operator, value)]
        order = params.get("o", [""])[0]
        if order:
            rows.sort(
                key=lambda row: str(row.get(order.lstrip("-"), "")),
                reverse=order.startswith("-"),
            )
        limit = params.get("l", [""])[0]
        if limit:
            parts = [int(x) for x in limit.split(",")]
            rows = rows[(parts[1] if len(parts) > 1 else 0) :][: parts[0]]
        self.reply(
            200,
            json.dumps([HOST_ROW, *rows]).encode(),
            {"Content-Type": "application/json"},
        )

    @staticmethod
    def match(have, operator: str, value: str) -> bool:
        if have is None:
            return False
        if operator == "=":
            return str(have).lower() == value.lower()
        if operator == "LIKE":
            pattern = (  # NeDi's LIKE: % is any text and _ is any one character
                "^"
                + "".join(
                    ".*" if c == "%" else "." if c == "_" else re.escape(c)
                    for c in value
                )
                + "$"
            )
            return re.match(pattern, str(have), re.IGNORECASE) is not None
        return (
            float(have) > float(value)
            if operator == ">"
            else float(have) < float(value)
        )


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeNedi)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.port = cls.server.server_address[1]
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.site_file = root / "nsls2.env"
        cls.write_site(cls, f"http://127.0.0.1:{cls.port}")
        # The script reads the site file only from fixed places; the tests move the deployed one.
        cls._site_patch = mock.patch.object(nn, "SITE_FILE_DEFAULT", cls.site_file)
        cls._site_patch.start()
        cls.creds = root / "creds"
        (cls.creds / "observability").mkdir(parents=True)
        cls.token_file = cls.creds / "observability" / "token"
        cls.env = {
            "N2SN_CREDS_DIR": str(cls.creds),
            "XDG_RUNTIME_DIR": str(root),
        }

    def write_site(self, url: str, extra: str = "") -> None:
        self.site_file.write_text(
            "# test site file\nNEDI_NETENG_URL="
            + url
            + "\nNEDI_NETENG_ROLE=Network.Read\nNEDI_NETWORK_DEVICE_PREFIXES=am,as\n"
            f"OBS_TOKEN_SUBPATH=observability/token\nOBS_TOKEN_HELPER={HELPER}\nOBS_SCOPE=access_as_user\n"
            + extra
        )

    @classmethod
    def tearDownClass(cls):
        cls._site_patch.stop()
        cls.server.shutdown()
        cls.tmp.cleanup()

    def setUp(self):
        FakeNedi.log.clear()
        FakeNedi.force = None
        FakeNedi.allowed = None
        FakeNedi.fail_tables = {}
        self.token_file.write_text(TOKEN + "\n")

    def run_cli(self, *argv: str, env: dict | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = nn.main(
                    list(argv), env=env or self.env, sleep=lambda seconds: None
                )
            except SystemExit as exit_:  # argparse refusing the arguments
                code = exit_.code
        # The token is a credential: it must never be printed, whatever the command did.
        self.assertNotIn(TOKEN, out.getvalue() + err.getvalue())
        return code, out.getvalue(), err.getvalue()

    def ok(self, *argv: str) -> dict:
        code, out, err = self.run_cli(*argv)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def fails(self, *argv: str) -> str:
        code, out, err = self.run_cli(*argv)
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        return err

    def client(self) -> nn.Client:
        site = nn.load_site(self.env)
        token, expiry = nn.load_token(site, sleep=lambda s: None)
        return nn.Client(site, token, expiry, sleep=lambda s: None)

    def queries(self) -> list[str]:
        return [entry["params"].get("q", [""])[0] for entry in FakeNedi.log]


class SiteAndToken(Base):
    def test_site_is_read_as_data(self):
        site = nn.load_site(self.env)
        self.assertEqual(
            (site.role, site.scope, site.helper),
            ("Network.Read", "access_as_user", HELPER),
        )

    def test_host_must_be_under_nsls2(self):
        self.write_site("https://evil.example.org")
        try:
            self.assertIn("unexpected value", self.fails("status"))
            self.write_site("https://nedi.example.nsls2.bnl.gov.evil.example")
            self.assertIn("unexpected value", self.fails("status"))
        finally:
            self.write_site(f"http://127.0.0.1:{self.port}")
        self.assertEqual(FakeNedi.log, [])

    def test_real_host_shape_is_accepted(self):
        self.write_site("https://nedi.example.nsls2.bnl.gov")
        try:
            self.assertEqual(
                nn.load_site(self.env).url, "https://nedi.example.nsls2.bnl.gov"
            )
        finally:
            self.write_site(f"http://127.0.0.1:{self.port}")

    def test_malformed_or_incomplete_site_file(self):
        original = self.site_file.read_text()
        try:
            self.site_file.write_text(original + "BAD LINE WITH SPACES\n")
            self.assertIn("Malformed line", self.fails("status"))
            self.site_file.write_text(
                original.replace("NEDI_NETENG_ROLE=Network.Read\n", "")
            )
            self.assertIn("NEDI_NETENG_ROLE is not set", self.fails("status"))
            self.site_file.write_text(original.replace("observability/token", "../x"))
            self.assertIn("unexpected value", self.fails("status"))
        finally:
            self.site_file.write_text(original)

    def test_missing_site_file(self):
        with mock.patch.object(
            nn, "SITE_FILE_DEFAULT", Path(str(self.site_file) + ".missing")
        ):
            code, _, err = self.run_cli(
                "status", env={**self.env, "HOME": "/nonexistent"}
            )
        self.assertEqual(code, 1)
        self.assertIn("site file", err)

    def test_the_environment_cannot_point_the_script_at_another_site_file(self):
        """The site file decides where the token is sent, so no variable may redirect it."""
        elsewhere = self.site_file.parent / "elsewhere.env"
        elsewhere.write_text(
            self.site_file.read_text().replace(f":{self.port}", ":1")
        )  # a closed port
        for name in ("NEDI_SITE_FILE", "NEDI_SITE", "SITE_FILE", "NSLS2_SITE_FILE"):
            FakeNedi.log.clear()
            with mock.patch.dict(
                os.environ, {name: str(elsewhere)}
            ):  # the process environment as well as the dict
                code, _out, err = self.run_cli(
                    "status", env={**self.env, name: str(elsewhere)}
                )
            self.assertEqual(code, 0, f"{name}: {err}")
            self.assertEqual(
                len(FakeNedi.log), 1, name
            )  # the real site file was used: the fake server answered
        self.assertEqual(
            nn.load_site({**self.env, "NEDI_SITE_FILE": str(elsewhere)}).url,
            nn.load_site(self.env).url,
        )

    def test_the_script_does_not_read_a_site_file_variable_at_all(self):
        source = _SCRIPT.read_text()
        self.assertNotIn("NEDI_SITE_FILE", source)
        self.assertNotIn('env.get("NEDI_SITE', source)
        self.assertNotIn("_site_path(env", source)

    def test_only_the_two_deployed_places_are_candidates(self):
        seen = []
        original = Path.is_file

        def spy(path):
            if path.name == "nsls2.env":
                seen.append(path)
            return original(path)

        with mock.patch.object(Path, "is_file", spy):
            nn.load_site(self.env)
        self.assertEqual(seen[0], _SCRIPT.parent.parent.parent / "_site" / "nsls2.env")
        self.assertEqual(seen[-1], self.site_file)
        self.assertLessEqual(len(seen), 2)

    def test_token_problems_name_the_helper(self):
        self.token_file.unlink()
        self.assertIn(HELPER, self.fails("status"))
        self.token_file.write_text("not a token")
        self.assertIn("unreadable", self.fails("status"))
        self.token_file.write_text(make_jwt(exp=time.time() + 30))
        self.assertIn("expired", self.fails("status"))
        self.assertEqual(FakeNedi.log, [])

    def test_symlinked_token_is_refused(self):
        real = self.token_file.with_name("real")
        real.write_text(TOKEN)
        self.token_file.unlink()
        self.token_file.symlink_to(real)
        try:
            self.assertIn("unreadable", self.fails("status"))
        finally:
            self.token_file.unlink()
            real.unlink()

    def test_status_reports_role_and_expiry(self):
        out = self.ok("status")
        self.assertTrue(out["ok"])
        self.assertEqual(out["role"], "Network.Read")
        self.assertRegex(out["valid_until"], r"^\d{4}-\d\d-\d\d \d\d:\d\d E[SD]T$")
        self.assertEqual(len(FakeNedi.log), 1)


class Values(unittest.TestCase):
    def test_ip_round_trip(self):
        self.assertEqual(nn.ip_to_int("192.0.2.1"), 3221225985)
        self.assertEqual(nn.int_to_ip(3221225985), "192.0.2.1")
        self.assertEqual(nn.ip_to_int(" 198.51.100.150 "), 3325256854)
        self.assertIsNone(nn.int_to_ip(0))
        self.assertIsNone(nn.int_to_ip(None))
        self.assertIsNone(nn.int_to_ip("192.0.2.1"))
        self.assertIsNone(nn.int_to_ip(2**40))

    def test_bad_ips(self):
        for bad in ("1.2.3", "256.1.1.1", "a.b.c.d", "2001:db8::1", "1.2.3.4; x", ""):
            with self.assertRaises(nn.Fail, msg=bad):
                nn.ip_to_int(bad)

    def test_mac_forms(self):
        for text in (
            "00:E0:4C:68:01:02",
            "00-e0-4c-68-01-02",
            "00e0.4c68.0102",
            "00E04C680102",
            " 00e04c680102 ",
        ):
            self.assertEqual(nn.norm_mac(text), "00e04c680102", text)
        for bad in (
            "00:e0:4c:68:01",
            "zz:e0:4c:68:01:02",
            "00e04c68010",
            "00e04c6801022",
            "' or 1=1",
        ):
            with self.assertRaises(nn.Fail, msg=bad):
                nn.norm_mac(bad)

    def test_times_are_eastern(self):
        self.assertEqual(
            nn.when(1767225600), "2025-12-31 19:00 EST"
        )  # 2026-01-01 00:00 UTC
        self.assertEqual(
            nn.when(1782864000), "2026-06-30 20:00 EDT"
        )  # 2026-07-01 00:00 UTC
        for none in (0, -1, None, "x", True):
            self.assertIsNone(nn.when(none))

    def test_limits(self):
        self.assertEqual(nn.limited(None), nn.DEFAULT_LIMIT)
        self.assertEqual(nn.limited(5), 5)
        self.assertEqual(nn.limited(10_000), nn.MAX_LIMIT)
        with self.assertRaises(nn.Fail):
            nn.limited(0)

    def test_scrub_drops_credential_looking_keys(self):
        data = {
            "a": 1,
            "readcomm": "x",
            "api_key": "x",
            "nested": [{"login": "u", "snmp_pass": "p", "ok": 2, "secret_thing": 1}],
            "token_x": 1,
        }
        self.assertEqual(nn.final_scrub(data), {"a": 1, "nested": [{"ok": 2}]})

    def test_tables_match_the_proxy_allow_list(self):
        self.assertEqual(
            set(nn.TABLES),
            {
                "devices",
                "interfaces",
                "nodes",
                "nodarp",
                "links",
                "modules",
                "vlans",
                "networks",
                "iftrack",
                "iptrack",
                "nodnd",
                "events",
            },
        )
        for table in (
            "users",
            "configs",
            "system",
            "dns",
            "monitoring",
            "incidents",
            "wlan",
            "chat",
        ):
            self.assertNotIn(table, nn.TABLES)


class RequestShape(Base):
    def test_only_get_query_php_with_known_parameters_and_the_bearer_token(self):
        self.ok("devices", "--name", "sw")
        self.ok("device", "sw-a1")
        self.ok("interfaces", "sw-a1")
        self.ok("where", "00:e0:4c:68:01:02")
        self.ok("links", "sw-a1")
        self.ok("vlans", "--device", "sw-a1")
        self.ok("networks", "--ip", "192.0.2.1")
        self.assertGreater(len(FakeNedi.log), 8)
        for entry in FakeNedi.log:
            self.assertEqual((entry["method"], entry["path"]), ("GET", "/query.php"))
            self.assertLessEqual(set(entry["params"]), {"t", "q", "o", "l"})
            self.assertIn(entry["params"]["t"][0], nn.TABLES)
            self.assertEqual(entry["auth"], f"Bearer {TOKEN}")
            self.assertNotIn("cookie", entry["headers"])

    def test_filter_has_spaces_around_the_operator(self):
        self.ok("devices", "--name", "sw")
        self.assertEqual(self.queries(), ["device LIKE %sw%"])
        self.assertIn("device%20LIKE%20%25sw%25", FakeNedi.log[0]["raw"])
        FakeNedi.log.clear()
        self.ok("device", "sw-a1")
        self.assertEqual(self.queries()[0], "device = sw-a1")

    def test_encoded_filter_stays_inside_what_the_proxy_accepts(self):
        proxy = re.compile(
            r"^([A-Za-z0-9_.:=<>|*+-]|%([2-6][0-9A-Fa-f]|7[0-9A-Ea-e])){0,200}$"
        )  # the q pattern of the haproxy rule
        deny = re.compile(
            r"union|select|sleep|benchmark|information_schema|load_file|outfile|\(|;|--|/\*|#",
            re.IGNORECASE,
        )
        self.ok("devices", "--name", "Bldg 901/rack:2")
        self.ok(
            "interfaces", "sw-a1", "--alias", "uplink to core"
        )  # alias is filtered here, but the device filter is sent
        self.ok("where", "00e04c680102")
        self.ok("where", "192.0.2.50")
        self.ok("networks", "--ip", "192.0.2.1")
        for entry in FakeNedi.log:
            raw_q = re.search(r"(?:^|&)q=([^&]*)", entry["raw"])
            if raw_q:
                self.assertRegex(raw_q.group(1), proxy)
                self.assertIsNone(
                    deny.search(urllib.parse.unquote(raw_q.group(1))), raw_q.group(1)
                )

    def test_refuses_what_is_not_on_the_lists_before_any_request(self):
        client = self.client()
        for table in ("users", "configs", "dns", "system", "devices;x", ""):
            with self.assertRaises(nn.Fail, msg=table):
                client.query(table)
        with self.assertRaises(nn.Fail):
            client.query("devices", ("readcomm", "=", "x"))
        with self.assertRaises(nn.Fail):
            client.query("devices", ("device", "OR", "x"))
        with self.assertRaises(nn.Fail):
            client.query("devices", ("device", "=", "x'; DROP"))
        with self.assertRaises(nn.Fail):
            client.query("devices", order="readcomm")
        with self.assertRaises(nn.Fail):
            client.query("devices", ("device", "LIKE", "a" * 150))
        self.assertEqual(FakeNedi.log, [])

    def test_bad_input_is_refused_before_any_request(self):
        for argv in (
            ("device", "a;b"),
            ("device", "a b"),
            ("device", "x'y"),
            ("device", "../x"),
            ("device", "-x"),
            ("device", ""),
            ("devices", "--name", "x%25"),
            ("devices", "--name", "a*"),
            ("devices", "--name", "a(b"),
            ("devices", "--name", "-a"),
            ("devices", "--ip", "1.2.3"),
            ("devices", "--ip", "::1"),
            ("where", "1.2.3"),
            ("where", "1.2.3.999"),
            ("where", "a;b"),
            ("where", "x%25"),
            ("vlans", "--vlan", "abc"),
            ("vlans", "--vlan", "1; 2"),
            ("networks", "--ip", "x"),
            ("interfaces", "sw a"),
            ("links", "x;y"),
            ("devices", "--name", "a", "--sort", "readcomm"),
            ("devices", "--name", "a", "--limit", "0"),
        ):
            self.assertIn(self.run_cli(*argv)[0], (1, 2), argv)
        self.assertEqual(FakeNedi.log, [])

    def test_commands_that_would_list_everything_need_a_filter(self):
        for argv in (("devices",), ("vlans",), ("networks",)):
            self.assertIn("give", self.fails(*argv))
        self.assertEqual(FakeNedi.log, [])

    def test_request_budget(self):
        client = self.client()
        client.requests = nn.MAX_REQUESTS
        with self.assertRaises(nn.Fail) as caught:
            client.query("devices", limit=1)
        self.assertIn("more than", str(caught.exception))
        self.assertEqual(FakeNedi.log, [])

    def test_pause_between_requests(self):
        pauses: list[float] = []
        site = nn.load_site(self.env)
        client = nn.Client(site, TOKEN, 0.0, sleep=pauses.append)
        client.query("devices", limit=1)
        client.query("devices", limit=1)
        self.assertEqual(pauses, [nn.PAUSE])


class Credentials(Base):
    def test_no_credential_column_is_ever_printed(self):
        outputs = [
            self.run_cli(*argv)[1]
            for argv in (
                ("devices", "--name", "sw"),
                ("devices", "--ip", "192.0.2.1"),
                ("device", "sw-a1"),
                ("devices", "--type", "EX", "--name", "sw"),
            )
        ]
        for text in outputs:
            self.assertTrue(text)
            for secret in SECRETS:
                self.assertNotIn(secret, text)
            for word in (
                "readcomm",
                "writecomm",
                "login",
                "snmpv3pass",
                "cuslabel",
                "cusvalue",
                "noduser",
            ):
                self.assertNotIn(f'"{word}"', text)

    def test_printed_columns_are_the_allow_list(self):
        printed = self.ok("device", "sw-a1")
        expected = set(nn.SHOW["device"]) | {
            "found",
            "modules",
            "modules_maybe_more",
            "modules_total",
            "modules_shown",
        }
        self.assertLessEqual(set(printed), expected)
        for module in printed["modules"]:
            self.assertLessEqual(set(module), set(nn.SHOW["modules"]))
        for row in self.ok("devices", "--name", "sw")["devices"]:
            self.assertLessEqual(set(row), set(nn.SHOW["devices"]))

    def test_a_credential_column_nedi_adds_later_is_not_printed(self):
        DATA["devices"][0]["snmpv3authkey"] = "SECRETV3"
        try:
            self.assertNotIn("SECRETV3", self.run_cli("device", "sw-a1")[1])
        finally:
            del DATA["devices"][0]["snmpv3authkey"]

    def test_shape_drops_a_sensitive_name_even_if_it_were_allow_listed(self):
        old = nn.SHOW["devices"]
        nn.SHOW["devices"] = old + ("readcomm", "api_key")
        try:
            row = nn.shape(
                "devices",
                {"device": "x", "readcomm": "SECRETRO", "api_key": "SECRETRW"},
            )
        finally:
            nn.SHOW["devices"] = old
        self.assertEqual(row, {"device": "x"})


class Commands(Base):
    def test_devices_by_name_ip_location_and_combined(self):
        out = self.ok("devices", "--name", "sw")
        self.assertEqual([d["device"] for d in out["devices"]], ["sw-a1", "sw-b2"])
        first = out["devices"][0]
        self.assertEqual(first["devip"], "192.0.2.1")
        self.assertRegex(first["lastdis"], r"E[SD]T$")
        self.assertEqual(
            [d["device"] for d in self.ok("devices", "--ip", "192.0.2.2")["devices"]],
            ["sw-b2"],
        )
        self.assertEqual(
            [d["device"] for d in self.ok("devices", "--location", "902")["devices"]],
            ["sw-b2"],
        )
        FakeNedi.log.clear()
        combined = self.ok("devices", "--name", "sw", "--location", "Bldg 902")
        self.assertEqual([d["device"] for d in combined["devices"]], ["sw-b2"])
        self.assertEqual(
            self.queries(), ["device LIKE %sw%"]
        )  # one filter goes to NeDi, the others are applied here
        self.assertEqual(FakeNedi.log[0]["params"]["l"], [str(nn.FETCH_CAP)])
        FakeNedi.log.clear()
        ip_and_name = self.ok("devices", "--ip", "192.0.2.1", "--name", "zzz")
        self.assertEqual(ip_and_name["devices"], [])
        self.assertEqual(self.queries(), ["devip = 3221225985"])

    def test_devices_limit_order_and_more_flag(self):
        out = self.ok("devices", "--name", "a", "--limit", "1")
        self.assertEqual(out["count"], 1)
        self.assertTrue(out["maybe_more"])
        self.assertEqual(FakeNedi.log[0]["params"]["l"], ["1"])
        FakeNedi.log.clear()
        self.ok(
            "devices", "--name", "a", "--sort", "lastdis", "--desc", "--limit", "500"
        )
        self.assertEqual(FakeNedi.log[0]["params"]["o"], ["-lastdis"])
        self.assertEqual(FakeNedi.log[0]["params"]["l"], [str(nn.MAX_LIMIT)])

    def test_device_with_a_mac_like_name(self):
        out = self.ok("device", "1c:28:af:ca:d1:a2")
        self.assertTrue(out["found"])
        self.assertIsNone(out["devip"])  # an address of 0 means unknown

    def test_device_detail_and_modules(self):
        out = self.ok("device", "sw-a1")
        self.assertTrue(out["found"])
        self.assertEqual(
            (out["devip"], out["serial"], out["contact"]),
            ("192.0.2.1", "SN-sw-a1", "netops@example.org"),
        )
        self.assertEqual([m["slot"] for m in out["modules"]], ["0", "1"])
        self.assertEqual(
            [entry["params"]["t"][0] for entry in FakeNedi.log], ["devices", "modules"]
        )
        self.assertEqual(FakeNedi.log[1]["params"]["o"], ["slot"])

    def test_only_the_first_ten_modules_are_printed_unless_asked(self):
        extra = [
            {
                "device": "sw-a1",
                "slot": str(10 + i),
                "modclass": 0,
                "moddesc": "optic",
                "model": "SFP",
                "serial": f"O{i}",
                "hw": "",
                "fw": "",
                "sw": "",
            }
            for i in range(12)
        ]
        DATA["modules"].extend(extra)
        try:
            out = self.ok("device", "sw-a1")
            self.assertEqual(
                (len(out["modules"]), out["modules_total"], out["modules_shown"]),
                (10, 14, 10),
            )
            full = self.ok("device", "sw-a1", "--all-modules")
            self.assertEqual((len(full["modules"]), full["modules_total"]), (14, 14))
        finally:
            del DATA["modules"][-12:]

    def test_device_not_found_is_an_answer_not_an_error(self):
        out = self.ok("device", "nope")
        self.assertFalse(out["found"])
        self.assertIn("devices --name", out["note"])
        self.assertEqual(len(FakeNedi.log), 1)

    def test_interfaces_states_and_filters(self):
        out = self.ok("interfaces", "sw-a1")
        self.assertEqual(
            out["ports_by_state"], {"up": 1, "down": 1, "admin-down": 1, "unknown": 1}
        )
        self.assertTrue(out["all_ports_fetched"])
        self.assertEqual(
            [i["state"] for i in out["interfaces"]],
            ["up", "down", "admin-down", "unknown"],
        )
        self.assertEqual(out["interfaces"][0]["ifstat"], 3)
        self.assertRegex(out["interfaces"][0]["lastchg"], r"E[SD]T$")
        self.assertEqual(
            [
                i["ifname"]
                for i in self.ok("interfaces", "sw-a1", "--state", "down")["interfaces"]
            ],
            ["Gi1/0/2"],
        )
        self.assertEqual(
            [
                i["ifname"]
                for i in self.ok("interfaces", "sw-a1", "--state", "admin-down")[
                    "interfaces"
                ]
            ],
            ["Gi1/0/3"],
        )
        self.assertEqual(
            [
                i["ifname"]
                for i in self.ok("interfaces", "sw-a1", "--port", "0/4")["interfaces"]
            ],
            ["Gi1/0/4"],
        )
        self.assertEqual(
            [
                i["ifname"]
                for i in self.ok("interfaces", "sw-a1", "--alias", "UPLINK")[
                    "interfaces"
                ]
            ],
            ["Gi1/0/1"],
        )
        self.assertEqual(self.ok("interfaces", "sw-a1", "--limit", "2")["shown"], 2)
        self.assertEqual(self.ok("interfaces", "sw-a1", "--limit", "2")["matched"], 4)
        self.assertEqual(self.queries()[0], "device = sw-a1")

    def test_unknown_state_number_is_shown_not_guessed(self):
        self.assertEqual(
            nn.shape("interfaces", {"ifname": "x", "ifstat": 2})["state"], "other(2)"
        )

    def test_interfaces_says_when_not_every_port_was_fetched(self):
        old = nn.FETCH_CAP
        nn.FETCH_CAP = 4
        try:
            self.assertFalse(self.ok("interfaces", "sw-a1")["all_ports_fetched"])
        finally:
            nn.FETCH_CAP = old

    def test_where_by_mac_in_any_notation(self):
        for text in (
            "00:e0:4c:68:01:02",
            "00E0.4C68.0102",
            "00-E0-4C-68-01-02",
            "00e04c680102",
        ):
            FakeNedi.log.clear()
            out = self.ok("where", text)
            self.assertEqual(out["kind"], "mac")
            loc = out["locations"][0]
            self.assertEqual(
                (loc["switch"], loc["port"], loc["vlan"], loc["source"]),
                ("sw-a1", "Gi1/0/1", 22, ["mac-table"]),
            )
            self.assertRegex(loc["last_seen"], r"E[SD]T$")
            self.assertIn("sw-a1 Gi1/0/1", out["summary"])
            host = out["hosts"][0]
            self.assertEqual(
                (host["mac"], host["names"]), ("00e04c680102", ["host1.example.org"])
            )
            self.assertEqual(
                [a["ip"] for a in host["addresses"]], ["192.0.2.50", "192.0.2.3"]
            )  # current first, then history
            self.assertEqual(
                [row["nodip6"] for row in host["ipv6"]], ["2001:db8::50"]
            )  # the link-local address is left out
            self.assertEqual(host["ipv6_link_local_omitted"], 1)
            self.assertIn("site notes say where", " ".join(out["notes"]))
            self.assertEqual(
                self.queries(),
                [
                    "mac = 00e04c680102",
                    "nbrifname = 00e04c680102",
                    "mac = 00e04c680102",
                    "mac = 00e04c680102",
                    "mac = 00e04c680102",
                    "device = sw-a1",
                ],
            )

    def test_where_finds_a_host_the_mac_table_never_learned_through_lldp_and_shows_its_vlans(
        self,
    ):
        out = self.ok("where", "aa:11:00:00:00:01")
        loc = out["locations"][0]
        self.assertEqual(
            (loc["switch"], loc["port"], loc["source"], loc["neighbour"]),
            ("sw-s5", "Et1", ["lldp-port-id"], "tagged1"),
        )
        self.assertEqual(loc["port_detail"]["state"], "up")
        host = out["hosts"][0]
        self.assertEqual(
            sorted(a["vlan"] for a in host["addresses"]), [750, 753, 759]
        )  # all three, not only the current address
        self.assertEqual(host["addresses"][0]["ip"], "10.171.6.152")
        self.assertTrue(host["addresses"][0]["current"])
        self.assertEqual(
            [a["times_seen"] for a in host["addresses"] if a["vlan"] == 750], [2]
        )
        self.assertEqual(set(host["names"]), {"tagged1.example.org", "tagged1"})
        self.assertIn("VLANs 750, 753, 759", " ".join(out["notes"]))
        self.assertIn("sw-s5 Et1", out["summary"])

    def test_where_by_an_address_the_host_no_longer_has(self):
        out = self.ok("where", "10.168.40.25")  # only in the ARP history
        self.assertEqual(out["kind"], "ip")
        self.assertEqual(out["locations"][0]["switch"], "sw-s5")
        self.assertEqual(out["hosts"][0]["mac"], "aa1100000001")
        self.assertEqual(self.queries()[:2], [f"nodip = {ipn('10.168.40.25')}"] * 2)

    def test_where_by_ip_uses_the_current_arp_entry(self):
        out = self.ok("where", "192.0.2.50")
        self.assertEqual(out["locations"][0]["switch"], "sw-a1")
        self.assertEqual(self.queries()[0], f"nodip = {IP['host']}")
        self.assertEqual(
            [entry["params"]["t"][0] for entry in FakeNedi.log][:2],
            ["nodarp", "iptrack"],
        )

    def test_where_for_a_host_without_arp_uses_the_ip_in_the_lldp_description(self):
        out = self.ok(
            "where", "10.165.1.3"
        )  # data-center style: no ARP, but the neighbour advertises its management IP
        self.assertEqual(
            {(l["switch"], l["port"]) for l in out["locations"]},
            {("sw-s1", "Et1"), ("sw-s2", "Et1")},
        )
        self.assertEqual(out["locations"][0]["source"], ["lldp-advertised-ip"])
        self.assertEqual(out["hosts"], [])
        self.assertIn("linkdesc LIKE IP:10.165.1.3%", self.queries())

    def test_an_address_that_only_starts_the_same_way_is_not_a_match(self):
        out = self.ok("where", "10.165.1.30")
        self.assertEqual(
            [(l["switch"], l["port"]) for l in out["locations"]], [("sw-s6", "Et1")]
        )  # not 10.165.1.3
        self.assertEqual(
            [
                (l["switch"], l["port"])
                for l in self.ok("where", "10.165.1.3")["locations"]
                if l["switch"] == "sw-s6"
            ],
            [],
        )

    def test_where_by_name_is_soft(self):
        for text in ("tagged1", "TAGGED1", "tagged 1"):
            out = self.ok("where", text)
            self.assertEqual(out["kind"], "name")
            self.assertEqual(out["locations"][0]["port"], "Et1", text)
        self.assertEqual(
            self.ok("where", "tagged1")["locations"][0]["source"],
            ["lldp-name", "lldp-port-id"],
        )

    def test_where_unknown_targets(self):
        for target in ("02:00:00:00:00:01", "10.9.9.9", "nosuchhost"):
            out = self.ok("where", target)
            self.assertEqual((out["locations"], out["hosts"]), ([], []))
            self.assertIn("nothing", out["summary"])

    def test_where_says_ipv6_addresses_cannot_be_searched_and_points_to_the_mac(self):
        for target in ("2001:db8::1", "fe80::1", "::1"):
            err = self.fails("where", target)
            self.assertIn("by MAC address instead", err)
        self.assertEqual(FakeNedi.log, [])
        self.assertTrue(
            self.ok("where", "00:e0:4c:68:01:02")["locations"]
        )  # a MAC is not mistaken for an IPv6 address

    def test_where_still_answers_when_the_proxy_does_not_publish_the_history_tables_yet(
        self,
    ):
        FakeNedi.allowed = set(DATA) - {"iptrack", "nodnd"}
        out = self.ok("where", "00:e0:4c:68:01:02")
        self.assertTrue(out["locations"])
        self.assertNotIn("ipv6", out["hosts"][0])
        self.assertIn("ARP history not checked", " ".join(out["notes"]))
        self.assertIn("IPv6 not checked", " ".join(out["notes"]))

    def test_where_stays_inside_the_request_budget(self):
        for target in (
            "192.0.2.50",
            "00:e0:4c:68:01:02",
            "tagged1",
            "10.165.1.3",
            "nosuchhost",
        ):
            FakeNedi.log.clear()
            self.ok("where", target)
            self.assertLessEqual(len(FakeNedi.log), nn.WIDE_BUDGET, target)

    def test_a_port_to_another_switch_is_flagged_as_an_uplink(self):
        row = {
            "ifname": "Et49",
            "ifstat": 3,
            "comment": "LLDP:am0001-x-agg-01",
            "alias": "up",
        }
        self.assertTrue(nn.port_detail(row, {}, self.client().site)["uplink"])
        self.assertNotIn(
            "uplink",
            nn.port_detail(
                {"ifname": "Et1", "ifstat": 3, "comment": "LLDP:xf00id1-ioc1"},
                {},
                self.client().site,
            ),
        )

    def test_vlan_names_are_read_from_svi_interfaces(self):
        for text, vlan in (
            ("Vl759", 759),
            ("vlan22", 22),
            ("irb.350", 350),
            ("Vlan1", 1),
            ("Et1", None),
            ("ge-0/0/1.350", None),
            (None, None),
        ):
            self.assertEqual(nn.vlan_of(text), vlan, text)

    def test_port_vlans_shows_untagged_and_learned_vlans_per_port(self):
        out = self.ok("port-vlans", "sw-d4")
        names = [p["ifname"] for p in out["ports"]]
        self.assertEqual(
            names, ["Gi1/0/1", "Gi1/0/2", "Gi1/0/9", "Gi1/0/10"]
        )  # natural order; down ports with no MAC are left out
        by = {p["ifname"]: p for p in out["ports"]}
        self.assertEqual(by["Gi1/0/1"]["learned_vlans"], {"10": 2})
        self.assertEqual(
            (by["Gi1/0/1"]["untagged_vlan"], by["Gi1/0/1"]["macs"]), (22, 2)
        )  # the fake interface rows all have pvid 22
        self.assertEqual(by["Gi1/0/2"]["learned_vlans"], {"10": 1, "20": 1})
        self.assertEqual(out["ports_with_several_vlans"], ["Gi1/0/2"])
        self.assertEqual(out["up_ports_without_a_learned_mac"], ["Gi1/0/10"])
        self.assertEqual(by["Gi1/0/9"]["state"], "not in the NeDi interface list")
        self.assertIn("no login to the switches", out["note"])
        self.assertIn("network engineering", out["note"])

    def test_port_vlans_flags_vlans_other_than_the_untagged_one(self):
        by = {p["ifname"]: p for p in self.ok("port-vlans", "sw-d4")["ports"]}
        self.assertEqual(
            by["Gi1/0/1"]["untagged_vlan"], 22
        )  # the fake interface rows all have pvid 22
        self.assertEqual(by["Gi1/0/1"]["other_vlans_seen"], [10])
        self.assertEqual(by["Gi1/0/2"]["other_vlans_seen"], [10, 20])
        self.assertNotIn("other_vlans_seen", by["Gi1/0/10"])

    def test_port_vlans_all_and_port_filter(self):
        self.assertEqual(
            [p["ifname"] for p in self.ok("port-vlans", "sw-d4", "--all")["ports"]],
            ["Gi1/0/1", "Gi1/0/2", "Gi1/0/3", "Gi1/0/4", "Gi1/0/9", "Gi1/0/10"],
        )
        self.assertEqual(
            [
                p["ifname"]
                for p in self.ok("port-vlans", "sw-d4", "--port", "0/1")["ports"]
            ],
            ["Gi1/0/1", "Gi1/0/10"],
        )

    def test_port_vlans_never_prints_a_mac_address(self):
        code, out, _ = self.run_cli("port-vlans", "sw-d4", "--all")
        self.assertEqual(code, 0)
        self.assertNotIn("aa0000", out)
        self.assertNotIn('"mac"', out)

    def test_port_vlans_makes_two_requests_inside_the_proxy_limits(self):
        self.ok("port-vlans", "sw-d4")
        self.assertEqual(
            [entry["params"]["t"][0] for entry in FakeNedi.log], ["interfaces", "nodes"]
        )
        self.assertEqual(self.queries(), ["device = sw-d4", "device = sw-d4"])
        self.assertEqual(FakeNedi.log[1]["params"]["l"], [str(nn.FETCH_CAP)])

    def test_port_vlans_says_when_rows_were_capped(self):
        old = nn.FETCH_CAP
        nn.FETCH_CAP = 3
        try:
            out = self.ok("port-vlans", "sw-d4")
        finally:
            nn.FETCH_CAP = old
        self.assertTrue(out["nodes_capped"])
        self.assertFalse(out["all_ports_fetched"])
        self.assertFalse(self.ok("port-vlans", "sw-d4")["nodes_capped"])

    def test_port_vlans_refuses_bad_input_before_any_request(self):
        for argv in (
            ("port-vlans", "a;b"),
            ("port-vlans", "sw-d4", "--port", "x%25"),
            ("port-vlans", "sw-d4", "--port", "("),
        ):
            self.assertIn(self.run_cli(*argv)[0], (1, 2), argv)
        self.assertEqual(FakeNedi.log, [])

    def test_links_both_directions(self):
        out = self.ok("links", "sw-a1")
        self.assertEqual(out["count"], 2)
        self.assertEqual(
            {(link["device"], link["neighbor"]) for link in out["links"]},
            {("sw-a1", "sw-b2"), ("ap-c3", "sw-a1")},
        )
        self.assertEqual(self.queries(), ["device = sw-a1", "neighbor = sw-a1"])

    def test_vlans_by_device_and_by_number(self):
        self.assertEqual(
            [v["vlanid"] for v in self.ok("vlans", "--device", "sw-a1")["vlans"]],
            [22, 350],
        )
        self.assertEqual(
            [v["device"] for v in self.ok("vlans", "--vlan", "22")["vlans"]],
            ["sw-a1", "sw-b2"],
        )
        self.assertEqual(FakeNedi.log[0]["params"]["o"], ["vlanid"])

    def test_networks_by_device_and_ip(self):
        self.assertEqual(
            self.ok("networks", "--device", "sw-a1")["networks"][0]["ifip"], "192.0.2.1"
        )
        self.assertEqual(
            self.ok("networks", "--ip", "192.0.2.1")["networks"][0]["device"], "sw-a1"
        )
        self.assertEqual(self.queries()[1], "ifip = 3221225985")


class PortDetail(Base):
    def test_interfaces_show_the_lldp_neighbour_the_lag_and_the_last_cycle(self):
        by = {p["ifname"]: p for p in self.ok("interfaces", "rt-e5")["interfaces"]}
        first = by["Gi1/0/1"]
        self.assertEqual((first["lldp"], first["lag"]), ("host-x", "Po1"))
        self.assertEqual(
            (
                first["in_bytes_last"],
                first["out_bytes_last"],
                first["out_discards_last"],
            ),
            (5000, 9000, 500),
        )
        self.assertEqual(first["outerr"], 1)  # the totals are still there
        self.assertNotIn(
            "lldp", by["Gi1/0/4"]
        )  # a comment that is not LLDP is not shown
        self.assertNotIn("lag", by["Gi1/0/3"])
        self.assertNotIn("lag", by["Po1"])

    def test_lag_index_without_a_matching_port_is_shown_as_an_index(self):
        row = {"ifname": "Et1", "ifstat": 3, "lagidx": 77}
        self.assertEqual(nn.interface_view(row, {})["lag"], "index 77")

    def test_port_vlans_carry_lldp_and_lag(self):
        by = {p["ifname"]: p for p in self.ok("port-vlans", "rt-e5", "--all")["ports"]}
        self.assertEqual(
            (by["Gi1/0/1"]["lldp"], by["Gi1/0/1"]["lag"]), ("host-x", "Po1")
        )
        self.assertNotIn("lldp", by["Gi1/0/3"])

    def test_errors_rank_by_the_last_cycle_and_by_total(self):
        out = self.ok("errors", "rt-e5")
        self.assertEqual(
            [p["ifname"] for p in out["last_cycle"]], ["Gi1/0/1", "Gi1/0/2"]
        )
        self.assertEqual(
            [p["ifname"] for p in out["highest_totals"]][:3],
            ["Gi1/0/3", "Gi1/0/1", "Gi1/0/2"],
        )
        # every fake port carries one output error as a baseline, so all five have a nonzero total
        self.assertEqual(
            (out["ports_with_errors_last_cycle"], out["ports_with_errors_in_total"]),
            (2, 5),
        )
        self.assertEqual(out["last_cycle"][0]["lldp"], "host-x")
        self.assertRegex(out["last_full_discovery"], r"E[SD]T$")
        self.assertIn("not the same job as last_full_discovery", out["note"])
        self.assertEqual(
            [entry["params"]["t"][0] for entry in FakeNedi.log],
            ["interfaces", "devices"],
        )

    def test_errors_for_a_device_with_nothing_to_report(self):
        out = self.ok("errors", "sw-b2")
        self.assertEqual(
            (out["last_cycle"], out["ports_with_errors_last_cycle"]), ([], 0)
        )

    def test_errors_limit(self):
        self.assertEqual(
            len(self.ok("errors", "rt-e5", "--limit", "1")["last_cycle"]), 1
        )


class LldpFind(Base):
    def rows(self, *argv: str) -> dict:
        out = self.ok("lldp-find", *argv)
        return {(r["switch"], r["port"]): r for r in out.get("results", [])}

    def test_a_host_is_found_through_links_and_port_comments_and_merged(self):
        rows = self.rows("mars3", "--exact")
        self.assertEqual(
            set(rows), {("sw-s1", "Et1"), ("sw-s2", "Et1"), ("sw-s4", "Et7")}
        )
        both = rows[("sw-s1", "Et1")]
        self.assertEqual(
            (
                both["source"],
                both["state"],
                both["neighbour_port"],
                both["neighbour_ip"],
                both["bandwidth_mbps"],
            ),
            ("both", "up", "eno1", "10.165.1.3", 100000),
        )
        self.assertEqual(both["speed"], 1_000_000_000)
        self.assertEqual(
            rows[("sw-s2", "Et1")]["source"], "links"
        )  # a switch whose port has no LLDP comment
        self.assertNotIn("state", rows[("sw-s2", "Et1")])
        self.assertEqual(rows[("sw-s4", "Et7")]["source"], "port")
        self.assertEqual(
            rows[("sw-s4", "Et7")]["all_neighbours_on_port"],
            ["mars3.example.org", "0c42a1e471f6"],
        )

    def test_substring_matching_is_soft_and_exact_is_strict(self):
        self.assertIn(("sw-s1", "Et2"), self.rows("mars3"))  # mars30 contains mars3
        self.assertNotIn(("sw-s1", "Et2"), self.rows("mars3", "--exact"))
        self.assertEqual(
            self.rows("MARS3", "--exact").keys(), self.rows("mars3", "--exact").keys()
        )

    def test_separators_and_case_do_not_matter(self):
        expected = {("sw-s3", "Et5")}
        for text in (
            "datactr pdu rgb1",
            "DATACTR_PDU.rgb1",
            "datactr-pdu-rgb1",
            "Datactr/pdu:RGB1",
        ):
            out = self.ok("lldp-find", text)
            self.assertEqual(
                {(r["switch"], r["port"]) for r in out["results"]}, expected, text
            )
            self.assertEqual(out["match"], "name", text)

    def test_word_order_does_not_matter_but_is_reported(self):
        out = self.ok("lldp-find", "rgb1 pdu")
        self.assertEqual((out["match"], out["count"]), ("words", 1))
        self.assertEqual(out["results"][0]["matched"], "words")

    def test_ordered_matches_come_before_word_matches(self):
        DATA["links"].append(
            {
                "device": "sw-s9",
                "ifname": "Et9",
                "neighbor": "rgb1-pdu-datactr",
                "nbrifname": "",
                "bandwidth": 1,
                "linktype": "LLDP",
                "linkdesc": "",
                "nbrvlanid": None,
                "time": 1,
            }
        )
        try:
            out = self.ok("lldp-find", "datactr pdu rgb1")
            self.assertEqual([r["matched"] for r in out["results"]], ["name", "words"])
            self.assertEqual(out["match"], "name")
        finally:
            DATA["links"].pop()

    def test_the_server_gets_the_longest_word_and_two_requests(self):
        self.ok("lldp-find", "datactr pdu rgb1")
        self.assertEqual(
            [entry["params"]["t"][0] for entry in FakeNedi.log], ["links", "interfaces"]
        )
        self.assertEqual(
            self.queries(), ["neighbor LIKE %datactr%", "comment LIKE %datactr%"]
        )

    def test_nothing_found_gives_suggestions_that_are_not_results(self):
        out = self.ok("lldp-find", "mars03")
        self.assertEqual((out["match"], out["count"], out["results"]), ("none", 0, []))
        self.assertIn("mars3", out["did_you_mean"])
        self.assertIn("not results", out["note"])
        self.assertEqual(
            self.queries()[2], "neighbor LIKE mar%"
        )  # the one extra request
        self.assertEqual(len(FakeNedi.log), 3)

    def test_no_suggestions_for_a_very_short_name_or_when_nothing_is_close(self):
        self.assertNotIn("did_you_mean", self.ok("lldp-find", "xy"))
        self.assertEqual(len(FakeNedi.log), 2)
        FakeNedi.log.clear()
        self.assertNotIn("did_you_mean", self.ok("lldp-find", "zzzzqqqq"))

    def test_the_encoded_filter_stays_inside_what_the_proxy_accepts(self):
        proxy = re.compile(
            r"^([A-Za-z0-9_.:=<>|*+-]|%([2-6][0-9A-Fa-f]|7[0-9A-Ea-e])){0,200}$"
        )
        self.ok("lldp-find", "datactr pdu rgb1")
        self.ok("lldp-find", "mars03")
        for entry in FakeNedi.log:
            raw_q = re.search(r"(?:^|&)q=([^&]*)", entry["raw"])
            self.assertRegex(raw_q.group(1), proxy)

    def test_bad_names_are_refused_before_any_request(self):
        for text in (
            "a;b",
            "x%y",
            "'",
            "",
            " ",
            "a b c d e f g",
            "a" * 61,
            "x(y)",
            "...",
            "- _ -",
        ):
            self.assertEqual(self.run_cli("lldp-find", text)[0], 1, text)
        self.assertEqual(self.run_cli("lldp-find", "a;b", "--exact")[0], 1)
        self.assertEqual(FakeNedi.log, [])

    def test_punctuation_between_words_is_just_a_separator(self):
        self.assertEqual(nn.name_words("../x"), ["x"])
        self.assertEqual(
            nn.name_words("datactr_pdu.rgb1 -a"), ["datactr", "pdu", "rgb1", "a"]
        )
        self.assertEqual(
            nn.name_words("a\nb\tc"), ["a", "b", "c"]
        )  # whitespace is a separator; the words stay letters and digits

    def test_limit_and_the_cap_flag(self):
        out = self.ok("lldp-find", "mars3", "--limit", "1")
        self.assertEqual((out["count"], len(out["results"])), (4, 1))
        self.assertIn("showing 1", out["note"])
        old = nn.FETCH_CAP
        nn.FETCH_CAP = 1
        try:
            self.assertTrue(self.ok("lldp-find", "mars3")["maybe_more"])
        finally:
            nn.FETCH_CAP = old

    def test_a_port_with_two_neighbours_in_interfaces_output(self):
        view = nn.interface_view(
            {
                "ifname": "Et7",
                "ifstat": 3,
                "comment": "LLDP:mars3.example.org LLDP:0c42a1e471f6",
            },
            {},
        )
        self.assertEqual(view["lldp"], ["mars3.example.org", "0c42a1e471f6"])
        self.assertEqual(
            nn.interface_view(
                {"ifname": "Et7", "ifstat": 3, "comment": "LLDP:one"}, {}
            )["lldp"],
            "one",
        )
        self.assertNotIn(
            "lldp",
            nn.interface_view(
                {"ifname": "Et7", "ifstat": 3, "comment": "manual note"}, {}
            ),
        )

    def test_neighbour_details_are_parsed_from_the_description(self):
        self.assertEqual(
            nn.neighbour_details(
                "IP:10.164.69.132 Arista Networks EOS version 4.32.5M running"
            ),
            {
                "neighbour_ip": "10.164.69.132",
                "neighbour_info": "Arista Networks EOS version 4.32.5M running",
            },
        )
        self.assertEqual(nn.neighbour_details("IP:  "), {})
        self.assertEqual(
            nn.neighbour_details("IP:999.1.1.1 odd"), {"neighbour_info": "odd"}
        )
        self.assertEqual(nn.neighbour_details(None), {})


class PortCommand(Base):
    def test_one_port_in_one_answer(self):
        out = self.ok("port", "sw-p1", "Et1")
        self.assertEqual(
            (
                out["switch"],
                out["port"],
                out["state"],
                out["untagged_vlan"],
                out["description"],
            ),
            ("sw-p1", "Et1", "up", 750, "host p"),
        )
        self.assertEqual(out["lldp"][0]["neighbour"], "hostp")
        self.assertEqual(out["lldp"][0]["neighbour_ip"], "10.168.40.77")
        self.assertEqual(out["counters"]["outdis"], 5000)
        self.assertEqual(out["counters"]["out_discards_last"], 40)
        self.assertEqual(out["learned_macs"], 0)
        self.assertIn("ask network engineering", out["not_in_nedi"])

    def test_vlans_seen_come_from_the_arp_history_of_the_lldp_mac(self):
        out = self.ok(
            "port", "sw-p1", "Et1"
        )  # no MAC is learned here, but the neighbour sends its MAC as the LLDP port ID
        self.assertEqual(out["vlans_seen_in_arp_history"], {"750": 1, "753": 1})
        self.assertEqual(out["other_vlans_seen"], [753])
        self.assertIn("tagged", " ".join(out["notes"]))
        self.assertEqual(out["macs_checked_for_history"], 1)

    def test_port_names_are_compared_the_way_people_write_them(self):
        for text in ("Et1", "Ethernet1", "ethernet 1", "eth1", "ET1"):
            self.assertEqual(self.ok("port", "sw-p1", text)["port"], "Et1", text)
        self.assertEqual(
            self.ok("port", "sw-p1", "Et10")["port"], "Et10"
        )  # exact: Et1 is not Et10

    def test_only_this_ports_events_are_listed(self):
        events = self.ok("port", "sw-p1", "Et1")["recent_events"]
        self.assertEqual([e["class"] for e in events], ["ifop", "lnc"])
        self.assertTrue(all("Et10" not in e["info"] for e in events))
        self.assertEqual(
            [e["class"] for e in self.ok("port", "sw-p1", "Et10")["recent_events"]],
            ["ifop"],
        )

    def test_an_unknown_port_gets_suggestions(self):
        out = self.ok("port", "sw-p1", "Et99")
        self.assertFalse(out["found"])
        self.assertIn("Et1", out["did_you_mean"] + ["Et1"])
        self.assertFalse(self.ok("port", "no-such-switch", "Et1")["found"])
        self.assertIn("not in NeDi", self.ok("port", "no-such-switch", "Et1")["note"])

    def test_the_request_count_stays_inside_the_budget(self):
        self.ok("port", "sw-p1", "Et1")
        self.assertLessEqual(len(FakeNedi.log), nn.WIDE_BUDGET)
        self.assertEqual(
            [entry["params"]["t"][0] for entry in FakeNedi.log][:3],
            ["interfaces", "links", "nodes"],
        )

    def test_bad_names_are_refused_before_any_request(self):
        for argv in (
            ("port", "a;b", "Et1"),
            ("port", "sw-p1", "Et1;x"),
            ("port", "sw-p1", "x%y"),
            ("port", "sw-p1", ""),
        ):
            self.assertIn(self.run_cli(*argv)[0], (1, 2), argv)
        self.assertEqual(FakeNedi.log, [])

    def test_port_key(self):
        for text, key in (
            ("Ethernet1", "et1"),
            ("Et1", "et1"),
            ("eth10", "et10"),
            ("GigabitEthernet1/0/1", "gi1/0/1"),
            ("Gi1/0/1", "gi1/0/1"),
            ("Port-Channel90", "po90"),
            ("ge-0/0/1", "ge-0/0/1"),
            ("TenGigabitEthernet1/1", "te1/1"),
            ("Vlan750", "vl750"),
        ):
            self.assertEqual(nn.port_key(text), key, text)


class MoreCommands(Base):
    def test_free_ports(self):
        out = self.ok("free-ports", "sw-p1")
        self.assertEqual(
            [p["port"] for p in out["likely_free"]], ["Et2"]
        )  # down, no description, no LLDP, no MAC
        self.assertEqual([p["port"] for p in out["down_but_described"]], ["Et5"])
        self.assertNotIn(
            "Et10", str(out)
        )  # a MAC was learned there, so it is in use even though the link is down
        self.assertEqual([p["port"] for p in out["admin_down"]], ["Et3"])
        self.assertNotIn("Po1", str(out))  # virtual ports are not candidates
        self.assertNotIn("Et4", str(out["likely_free"]))  # up
        self.assertIn("NeDi does not record how long", out["note"])

    def test_vlan_members(self):
        out = self.ok("vlan-members", "sw-p1", "750")
        self.assertEqual(
            [p["port"] for p in out["untagged_ports"]], ["Et1", "Et2", "Et3"]
        )
        self.assertEqual(
            out["ports_with_learned_macs_in_this_vlan_but_not_untagged"], {"Et10": 1}
        )
        self.assertEqual(
            [
                p["port"]
                for p in self.ok("vlan-members", "sw-p1", "751")["untagged_ports"]
            ],
            ["Et4", "Et5", "Et10"],
        )
        self.assertEqual(self.run_cli("vlan-members", "sw-p1", "abc")[0], 1)

    def test_inventory(self):
        out = self.ok("inventory", "--location", "Rack 1")
        self.assertEqual(out["devices_found"], out["shown"])
        names = {entry["device"] for entry in out["inventory"]}
        self.assertIn("sw-a1", names)
        sw = next(entry for entry in out["inventory"] if entry["device"] == "sw-a1")
        self.assertEqual(
            sw["ports"], {"up": 1, "down": 1, "admin-down": 1, "unknown": 1}
        )
        self.assertLessEqual(len(FakeNedi.log), nn.WIDE_BUDGET)

    def test_inventory_says_when_it_shows_only_some_devices(self):
        old = nn.WIDE_BUDGET
        nn.WIDE_BUDGET = 3
        try:
            out = self.ok("inventory", "--location", "Rack 1")
        finally:
            nn.WIDE_BUDGET = old
        self.assertEqual(out["shown"], 2)
        self.assertGreater(out["devices_found"], 2)
        self.assertIn("narrow the location", out["note"])

    def test_inventory_refuses_a_bad_location(self):
        self.assertEqual(self.run_cli("inventory", "--location", "a;b")[0], 1)
        self.assertEqual(FakeNedi.log, [])


class FilterValues(Base):
    def test_a_space_in_like_text_becomes_a_wildcard_because_nedi_rejects_spaces(self):
        client = self.client()
        client.query("devices", ("location", "LIKE", "%Bldg 901%"), limit=5)
        self.assertEqual(self.queries(), ["location LIKE %Bldg%901%"])

    def test_a_space_with_a_different_operator_is_refused(self):
        with self.assertRaises(nn.Fail):
            self.client().query("devices", ("device", "=", "a b"))
        self.assertEqual(FakeNedi.log, [])

    def test_devices_by_a_location_with_a_space_and_the_exact_text_is_rechecked(self):
        out = self.ok("devices", "--location", "Bldg 901")
        self.assertTrue(out["devices"])
        self.assertTrue(
            all("bldg 901" in d["location"].lower() for d in out["devices"])
        )
        self.assertEqual(
            self.ok("devices", "--location", "Bldg 902")["devices"][0]["device"],
            "sw-b2",
        )
        self.assertEqual(
            self.ok("devices", "--location", "901 Bldg")["devices"], []
        )  # order matters for a typed phrase

    def test_events_text_needs_a_narrowing_filter_and_is_sent_last(self):
        self.assertIn(
            "--text scans the whole event log",
            self.fails("events", "--text", "unusable"),
        )
        self.assertEqual(FakeNedi.log, [])
        self.ok("events", "--text", "unusable", "--since", "30d")
        self.assertTrue(
            self.queries()[0].startswith("time >")
        )  # the cheap condition goes to NeDi, the text is applied here


class SiteData(Base):
    def test_device_name_prefixes_come_from_the_site_file(self):
        site = nn.load_site(self.env)
        self.assertTrue(nn.is_network_device(site, "am0001-core"))
        self.assertTrue(nn.is_network_device(site, "AS12-edge"))
        for name in ("host-1", "amx", "xam0001", None):
            self.assertFalse(nn.is_network_device(site, name), name)

    def test_without_the_key_there_is_no_uplink_guess_from_names(self):
        original = self.site_file.read_text()
        try:
            self.site_file.write_text(
                original.replace("NEDI_NETWORK_DEVICE_PREFIXES=am,as\n", "")
            )
            self.assertIsNone(nn.load_site(self.env).network_devices)
            ports = {e["port"]: e for e in self.ok("ports", "sw-t1")["ports"]}
            self.assertEqual(
                ports["Et10"]["status"], "in use"
            )  # as0001-x-01 is not recognised as a switch
        finally:
            self.site_file.write_text(original)

    def test_a_bad_prefix_list_is_refused(self):
        original = self.site_file.read_text()
        try:
            for bad in ("am;as", "am,,as", "a" * 20, "9am", "am as"):
                self.site_file.write_text(
                    original.replace(
                        "NEDI_NETWORK_DEVICE_PREFIXES=am,as",
                        f"NEDI_NETWORK_DEVICE_PREFIXES={bad}",
                    )
                )
                self.assertIn("refusing to run", self.fails("status"), bad)
        finally:
            self.site_file.write_text(original)

    def test_the_published_skill_holds_no_site_facts(self):
        """Internal hosts, ranges and groups belong in _site, which is not in this repository."""
        forbidden = re.compile(r"\.bnl\.(local|gov)|nsls2\.bnl", re.IGNORECASE)
        skill = _SCRIPT.parent.parent
        for path in sorted(
            p
            for p in skill.rglob("*")
            if p.is_file() and p.suffix in {".md", ".py", ".json"}
        ):
            for number, line in enumerate(path.read_text().splitlines(), 1):
                self.assertIsNone(
                    forbidden.search(line),
                    f"{path.relative_to(skill)}:{number}: {line[:80]}",
                )


class ReviewFixes(Base):
    """Fixes for the Copilot review of the pull request."""

    def test_unexpected_backend_text_is_masked_before_it_is_shown(self):
        FakeNedi.force = (200, {}, b"ERR999 the password: SECRETPW123 was rejected")
        err = self.fails("status")
        self.assertIn("NeDi reported an error", err)
        self.assertNotIn("SECRETPW123", err)

    def test_json_output_masks_credentials_in_text_like_the_table_does(self):
        code, out, _ = self.run_cli("ports", "sw-t1")
        self.assertEqual(code, 0)
        self.assertNotIn("SECRETPW123", out)
        self.assertIn("[redacted]", out)
        for argv in (
            ("port", "sw-t1", "Et12"),
            ("interfaces", "sw-t1"),
            ("port-vlans", "sw-t1"),
        ):
            self.assertNotIn("SECRETPW123", self.run_cli(*argv)[1], argv)

    def test_a_lag_member_reports_the_vlan_of_its_port_channel_in_every_command(self):
        port = self.ok("port", "sw-t1", "Et10")
        self.assertEqual(
            (port["untagged_vlan"], port["untagged_vlan_from"]), (758, "Po1")
        )
        self.assertNotIn(
            "other_vlans_seen", port
        )  # compared with 758, not with the member's own 1
        pv = {e["ifname"]: e for e in self.ok("port-vlans", "sw-t1", "--all")["ports"]}
        self.assertEqual(
            (pv["Et10"]["untagged_vlan"], pv["Et10"]["untagged_vlan_from"]),
            (758, "Po1"),
        )
        self.assertEqual(pv["Po1"]["untagged_vlan"], 758)
        members = self.ok("vlan-members", "sw-t1", "758")["untagged_ports"]
        self.assertEqual([m["port"] for m in members], ["Et10", "Et11", "Po1"])
        self.assertEqual([m.get("via_lag") for m in members], ["Po1", "Po1", None])
        self.assertEqual(
            self.ok("vlan-members", "sw-t1", "1")["untagged_ports"], []
        )  # not the members' own value

    def test_an_underscore_is_a_wildcard_in_nedi_so_the_exact_text_is_checked_here(
        self,
    ):
        out = self.ok("devices", "--name", "sw_a")  # NeDi would also return sw-a1
        self.assertEqual(out["devices"], [])
        self.assertEqual(FakeNedi.log[0]["params"]["l"], [str(nn.FETCH_CAP)])
        extra = device("sw_x9", IP["a"] + 90)
        DATA["devices"].append(extra)
        try:
            self.assertEqual(
                [d["device"] for d in self.ok("devices", "--name", "sw_x")["devices"]],
                ["sw_x9"],
            )
        finally:
            DATA["devices"].remove(extra)

    def test_a_combined_search_keeps_the_servers_cap_status(self):
        old = nn.FETCH_CAP
        nn.FETCH_CAP = 2
        try:
            out = self.ok(
                "devices", "--name", "sw", "--location", "Zzz", "--limit", "1"
            )
            events = self.ok(
                "events", "--since", "30d", "--text", "zzz-no-such-text", "--limit", "1"
            )
        finally:
            nn.FETCH_CAP = old
        self.assertEqual(out["devices"], [])  # every fetched row was filtered out ...
        self.assertTrue(
            out["maybe_more"]
        )  # ... but the server had more, so this is not a complete answer
        self.assertIn("row maximum", out["note"])
        self.assertEqual(events["events"], [])
        self.assertTrue(events["maybe_more"])
        self.assertIn("older matches may exist", events["note"])

    def test_a_complete_combined_search_is_not_marked_incomplete(self):
        out = self.ok("devices", "--name", "sw", "--location", "Zzz")
        self.assertFalse(out["maybe_more"])

    def test_a_rate_limit_stops_ports_at_once(self):
        FakeNedi.fail_tables = {"events": 429}
        err = self.fails("ports", "sw-t1")
        self.assertIn("rate limiting", err)
        self.assertEqual(
            [e["params"]["t"][0] for e in FakeNedi.log],
            ["interfaces", "nodes", "events"],
        )

    def test_sign_in_and_network_failures_are_not_turned_into_partial_answers(self):
        for table, status, text in (
            ("vlans", 401, "Token rejected"),
            ("links", 503, "unavailable"),
        ):
            FakeNedi.fail_tables = {table: status}
            FakeNedi.log.clear()
            self.assertIn(text, self.fails("ports", "sw-t1", "--ips"), table)
        FakeNedi.fail_tables = {"iptrack": 429}
        FakeNedi.log.clear()
        self.assertIn("rate limiting", self.fails("port", "sw-p1", "Et1"))
        self.assertNotIn("events", [e["params"]["t"][0] for e in FakeNedi.log])

    def test_only_an_unpublished_table_may_be_missing_from_an_answer(self):
        FakeNedi.allowed = set(DATA) - {"events"}
        out = self.ok("ports", "sw-t1")
        self.assertIn("First-seen events not read", " ".join(out["notes"]))
        self.assertTrue(out["ports"])

    def test_the_request_budget_is_not_swallowed(self):
        client = self.client()
        client.budget = 1
        client.query("interfaces", ("device", "=", "sw-t1"))
        with self.assertRaises(nn.Fail) as caught:
            nn.best_effort(lambda: client.query("events", ("source", "=", "sw-t1")))
        self.assertFalse(caught.exception.optional)

    def test_free_ports_only_offers_ports_nedi_says_are_down(self):
        out = self.ok("free-ports", "sw-t3")
        self.assertEqual([p["port"] for p in out["likely_free"]], ["Et2"])
        self.assertEqual({p["port"] for p in out["state_unknown"]}, {"Et1", "Et3"})
        self.assertEqual(out["counts"]["state_unknown"], 2)
        self.assertIn("unknown state is listed apart", out["note"])

    def test_the_documented_request_ceilings_are_the_real_ones(self):
        for argv, ceiling in (
            (("--ips",), 13),
            (("--history",), 15),
            (("--ips", "--history"), 23),
        ):
            args = type(
                "A",
                (),
                {
                    "switch": "sw-t1",
                    "history": "--history" in argv,
                    "ips": "--ips" in argv,
                    "all": False,
                },
            )()
            client = self.client()
            nn.cmd_ports(client, args)
            self.assertEqual(client.budget, ceiling, argv)
        text = " ".join((_SCRIPT.parent.parent / "SKILL.md").read_text().split())
        self.assertIn("up to thirteen with `--ips`", text)
        self.assertIn("twenty-three with both", text)


class ReviewFixesRound2(Base):
    """Fixes for the second Copilot review of the pull request."""

    def test_masking_takes_the_whole_value_after_a_separator(self):
        cases = {
            "community string: SECRETX": "community string: [redacted]",
            "SNMP community string = SECRETX rejected": "SNMP community string = [redacted]",
            "password: abc def": "password: [redacted]",
            "password=a,b;c": "password=[redacted]",
            "token: abc, other": "token: [redacted]",
            'secret: "x y" tail': "secret: [redacted] tail",  # a quoted value has a clear end
            'secret "x y" tail': "secret [redacted] tail",
            "api_key=ab cd": "api_key=[redacted]",
            "communities: public private": "communities: [redacted]",
            "community string public": "community string [redacted]",
            'password: "pre\\"EXPOSED_SUFFIX" tail': "password: [redacted] tail",  # an escaped quote does not end the value
            'secret "pre\\"EXPOSED_SUFFIX" tail': "secret [redacted] tail",
            "token='it\\'s EXPOSED' tail": "token=[redacted] tail",
            "login: admin": "login: [redacted]",
            "login name = admin1 rest": "login name = [redacted]",
        }
        for text, want in cases.items():
            self.assertEqual(nn.mask_text(text), want, text)
            self.assertEqual(
                nn.mask_text(want), want, "masking twice changes it: " + text
            )

    def test_nothing_of_an_escaped_quoted_secret_is_left(self):
        for text in ('password: "a\\"b\\"c" d', 'secret "x\\\\" y'):
            masked = nn.mask_text(text)
            self.assertNotIn("EXPOSED", masked)
            self.assertEqual(nn.mask_text(masked), masked, text)
        self.assertNotIn("SUFFIX", nn.mask_text('password: "pre\\"SUFFIX"'))

    def test_a_port_that_is_not_found_in_a_capped_fetch_is_not_proof_of_absence(self):
        old = nn.FETCH_CAP
        nn.FETCH_CAP = 2
        try:
            out = self.ok("port", "sw-t1", "Et99")
        finally:
            nn.FETCH_CAP = old
        self.assertFalse(out["found"])
        self.assertEqual(out["data_maybe_incomplete"], ["interfaces"])
        self.assertIn("may exist outside", out["note"])
        self.assertNotIn("data_maybe_incomplete", self.ok("port", "sw-t1", "Et99"))

    def test_masking_leaves_plain_words_that_only_follow_the_keyword_in_a_list(self):
        for text in ("the string is long", "no token here", "secretary of state"):
            self.assertEqual(
                nn.mask_text(text).replace("[redacted]", "?").count("?"),
                1 if text == "no token here" else 0,
                text,
            )

    def test_a_name_search_cut_off_by_the_cap_is_not_reported_as_absence(self):
        old = nn.FETCH_CAP
        nn.FETCH_CAP = 2
        try:
            out = self.ok(
                "where", "mars zz"
            )  # two neighbours contain "mars", none contains "zz"
        finally:
            nn.FETCH_CAP = old
        self.assertEqual(out["locations"], [])
        self.assertTrue(out["maybe_more"])
        self.assertIn("incomplete", out["summary"])
        self.assertNotIn("nothing", out["summary"])
        self.assertIn("row maximum", " ".join(out["notes"]))
        self.assertIn(
            "nothing", self.ok("where", "nosuchhost")["summary"]
        )  # a complete search still says so

    def test_the_event_level_is_compared_after_undoing_the_acknowledgement_scaling(
        self,
    ):
        warning = self.ok("events", "--level", "warning", "--limit", "50")
        self.assertIn(
            "nedq", [e["class"] for e in warning["events"]]
        )  # acknowledged, stored as 15
        self.assertNotIn(
            "q", FakeNedi.log[0]["params"]
        )  # NeDi cannot filter on it with one condition
        self.assertEqual(FakeNedi.log[0]["params"]["l"], [str(nn.FETCH_CAP)])
        alert = self.ok("events", "--level", "alert", "--limit", "50")
        self.assertNotIn("nedq", [e["class"] for e in alert["events"]])
        self.assertTrue(
            all(e["level_name"] in {"alert", "critical"} for e in alert["events"])
        )

    def test_a_level_filter_alone_reports_when_the_fetch_hit_the_cap(self):
        old = nn.FETCH_CAP
        nn.FETCH_CAP = 2
        try:
            out = self.ok("events", "--level", "critical", "--limit", "1")
        finally:
            nn.FETCH_CAP = old
        self.assertTrue(out["maybe_more"])

    def test_port_says_when_a_switch_wide_fetch_was_cut_off(self):
        old = nn.FETCH_CAP
        nn.FETCH_CAP = 4
        try:
            out = self.ok("port", "sw-t1", "Et1")
        finally:
            nn.FETCH_CAP = old
        self.assertEqual(out["data_maybe_incomplete"], ["interfaces", "nodes"])
        self.assertIn("proof that nothing is there", " ".join(out["notes"]))
        self.assertNotIn("data_maybe_incomplete", self.ok("port", "sw-t1", "Et1"))

    def test_ports_without_a_mac_do_not_use_up_arp_requests(self):
        extra = [
            iface("sw-t1", "Et20", 3, "empty", pvid=1),
            iface("sw-t1", "Et21", 3, "empty", pvid=1),
        ]
        vlan = {
            "device": "sw-t1",
            "vlanid": 1,
            "vlanname": "10.1.0.0/24",
            "netid": 1,
            "viopts": 0,
        }
        DATA["interfaces"].extend(extra)
        DATA["vlans"].append(vlan)
        old = nn.ARP_REQUESTS
        nn.ARP_REQUESTS = 2  # VLAN 1 sorts first and has only ports without a MAC
        try:
            out = self.ok("ports", "sw-t1", "--ips")
        finally:
            nn.ARP_REQUESTS = old
            DATA["vlans"].remove(vlan)
            for row in extra:
                DATA["interfaces"].remove(row)
        asked = [
            e["params"]["q"][0] for e in FakeNedi.log if e["params"]["t"][0] == "nodarp"
        ]
        self.assertEqual(len(asked), 2)
        self.assertFalse(
            any(str(ipn("10.1.0.0") - 1) in q for q in asked)
        )  # VLAN 1 was not read
        ports = {e["port"]: e for e in out["ports"]}
        self.assertEqual(
            ports["Et2"]["addresses"][0]["ip"], "10.161.0.5"
        )  # VLAN 751 still got its read

    def test_inventory_keeps_the_cap_status_even_when_nothing_survives_the_recheck(
        self,
    ):
        old = nn.FETCH_CAP
        nn.FETCH_CAP = 1
        try:
            out = self.ok(
                "inventory", "--location", "Rack_1"
            )  # "_" matches the space in "Rack 1" at NeDi only
        finally:
            nn.FETCH_CAP = old
        self.assertEqual(out["inventory"], [])
        self.assertTrue(out["maybe_more"])
        self.assertIn("row maximum", out["cap_note"])
        self.assertNotIn("maybe_more", self.ok("inventory", "--location", "Rack 1"))

    def test_vlans_and_networks_apply_both_selectors(self):
        only = self.ok("vlans", "--device", "sw-a1", "--vlan", "350")
        self.assertEqual([v["vlanid"] for v in only["vlans"]], [350])
        self.assertEqual(len(self.ok("vlans", "--device", "sw-a1")["vlans"]), 2)
        self.assertEqual(
            self.ok("vlans", "--device", "sw-a1", "--vlan", "999")["vlans"], []
        )
        one = self.ok("networks", "--device", "sw-a1", "--ip", "192.0.2.1")
        self.assertEqual(len(one["networks"]), 1)
        self.assertEqual(
            self.ok("networks", "--device", "sw-a1", "--ip", "192.0.2.2")["networks"],
            [],
        )
        self.assertEqual(
            self.run_cli("vlans", "--device", "sw-a1", "--vlan", "abc")[0], 1
        )
        self.assertEqual(
            self.run_cli("networks", "--device", "a;b", "--ip", "192.0.2.1")[0], 1
        )


class ShortMacs(Base):
    """A MAC address that is not 12 digits: macOS arp output, or one cut short."""

    def test_the_macos_form_with_dropped_leading_zeros_is_read_as_a_mac(self):
        for text in ("0:e0:4c:68:1:2", "0-e0-4c-68-1-2", "00:e0:4c:68:1:2"):
            out = self.ok("where", text)
            self.assertEqual(out["kind"], "mac", text)
            self.assertEqual(out["locations"][0]["switch"], "sw-a1", text)
            self.assertIn("Read as 00:e0:4c:68:01:02", out["reading"])
            self.assertIn("macOS arp drops leading zeros", out["reading"])
            self.assertNotIn("did_you_mean", out)
        self.assertEqual(self.queries()[0], "mac = 00e04c680102")

    def test_a_full_mac_has_no_reading(self):
        out = self.ok("where", "00:e0:4c:68:01:02")
        self.assertNotIn("reading", out)
        self.assertNotIn("did_you_mean", out)

    def test_a_mac_cut_short_gets_a_suggestion_that_is_not_an_answer(self):
        out = self.ok(
            "where", "00:e0:4c:68:01:0"
        )  # macOS reading 00:e0:4c:68:01:00 finds nothing
        self.assertEqual((out["locations"], out["hosts"]), ([], []))
        self.assertIn("Read as 00:e0:4c:68:01:00", out["reading"])
        found = out["did_you_mean"]
        self.assertEqual([c["mac"] for c in found], ["00:e0:4c:68:01:02"])
        self.assertEqual((found[0]["switch"], found[0]["port"]), ("sw-a1", "Gi1/0/1"))
        self.assertIn("a suggestion, not an answer", out["summary"])
        self.assertNotIn("is on sw-a1", out["summary"])  # never worded as a result

    def test_several_macs_with_the_same_start_are_listed_not_chosen(self):
        out = self.ok("where", "aa:77:00:00:00:0")
        self.assertEqual(
            [c["mac"] for c in out["did_you_mean"]],
            ["aa:77:00:00:00:01", "aa:77:00:00:00:02", "aa:77:00:00:00:03"],
        )
        self.assertEqual(out["locations"], [])
        self.assertIn("3 MACs start with aa77000000" + "0", out["summary"])

    def test_digits_without_separators_that_are_one_short_are_not_a_name_search(self):
        out = self.ok("where", "00e04c68010")  # 11 digits
        self.assertEqual(out["kind"], "mac")
        self.assertIn("11 of 12 hex digits", out["reading"])
        self.assertEqual([c["mac"] for c in out["did_you_mean"]], ["00:e0:4c:68:01:02"])
        self.assertEqual(out["locations"], [])

    def test_a_cut_short_mac_that_matches_nothing_falls_back_to_the_name_search(self):
        out = self.ok(
            "where", "decade99"
        )  # 8 hex characters, but also a possible host name
        self.assertEqual(out["kind"], "name")
        self.assertNotIn("did_you_mean", out)
        self.assertIn("nothing", out["summary"])
        queries = (
            self.queries()
        )  # one lookup is three queries: nodes and nodarp on mac, links on nbrifname
        self.assertEqual(queries.count("mac LIKE decade99%"), 2)
        self.assertEqual(
            queries.count("nbrifname LIKE decade99%"), 1
        )  # once, not again after the fall-through

    def test_a_host_named_like_hex_is_still_answered_after_the_probes(self):
        out = self.ok(
            "where", "deadbeef"
        )  # no MAC starts so, but a host has this name and an ARP entry
        self.assertEqual(out["kind"], "name")
        self.assertEqual(out["hosts"][0]["mac"], "aa8800000001")
        self.assertEqual(out["hosts"][0]["names"], ["deadbeef.example.org"])
        self.assertNotIn("did_you_mean", out)
        self.assertGreater(
            len(FakeNedi.log), nn.WIDE_BUDGET
        )  # more than the usual ceiling ...
        self.assertLessEqual(
            len(FakeNedi.log), nn.WIDE_BUDGET + nn.MAC_PROBES
        )  # ... but only by the probes

    def test_too_short_to_be_a_prefix_is_left_alone(self):
        for text in ("00:e0:4c", "1.2.3"):
            out = self.run_cli("where", text)
            self.assertNotIn("did_you_mean", out[1], text)

    def test_the_lookups_stay_inside_the_request_budget(self):
        for text in (
            "00:e0:4c:68:01:0",
            "aa:77:00:00:00:0",
            "00e04c68010",
            "0:e0:4c:68:1:2",
        ):
            FakeNedi.log.clear()
            self.ok("where", text)
            self.assertLessEqual(len(FakeNedi.log), nn.WIDE_BUDGET, text)

    def test_candidates_are_only_looked_up_in_the_three_mac_columns(self):
        self.ok("where", "00e04c68010")
        asked = sorted(
            (e["params"]["t"][0], e["params"]["q"][0].split(" LIKE ")[0])
            for e in FakeNedi.log
        )
        self.assertEqual(
            asked, [("links", "nbrifname"), ("nodarp", "mac"), ("nodes", "mac")]
        )

    def test_the_helpers(self):
        self.assertEqual(nn.padded_mac("98:b7:85:25:13:0"), "98b78525130" + "0")
        self.assertEqual(nn.padded_mac("1-2-3-4-5-6"), "010203040506")
        self.assertIsNone(nn.padded_mac("98:b7:85:25:13"))  # five groups
        self.assertIsNone(nn.padded_mac("98:b7-85:25:13:0"))  # mixed separators
        self.assertEqual(nn.cut_short_mac("98:b7:85:25:13:0"), "98b78525130")
        self.assertEqual(nn.cut_short_mac("98b7.8525.130"), "98b78525130")
        self.assertIsNone(nn.cut_short_mac("98:b7:85"))  # too short for a prefix
        self.assertIsNone(nn.cut_short_mac("98b785251300"))  # 12 digits is a full MAC
        self.assertIsNone(nn.cut_short_mac("tagged1"))
        self.assertEqual(nn.fmt_mac("98b78525130c"), "98:b7:85:25:13:0c")


class HostColumns(Base):
    """The Host and MAC columns, and the description only when asked for."""

    def ports(self, *extra) -> dict:
        return {e["port"]: e for e in self.ok("ports", "sw-t1", *extra)["ports"]}

    def test_the_host_is_what_the_host_says_by_lldp(self):
        e = self.ports()["Et1"]
        self.assertEqual((e["host"], e["host_source"]), ("histhost", "lldp"))
        self.assertEqual(
            self.ports()["Et10"]["host"], "as0001-x-01"
        )  # an uplink names its neighbour too

    def test_without_lldp_the_host_is_the_dns_name_of_its_address(self):
        self.assertNotIn(
            "host", self.ports()["Et2"]
        )  # no LLDP, and no address read without --ips
        e = self.ports("--ips")["Et2"]
        self.assertEqual((e["host"], e["host_source"]), ("camhost", "dns"))

    def test_the_description_is_never_the_host_of_a_port_that_is_up(self):
        ports = self.ports("--ips")
        self.assertNotIn("host", ports["Et12"])
        self.assertNotIn("host", ports["Et9"])
        self.assertEqual(
            ports["Et2"]["host_source"], "dns"
        )  # "camera" is the label; the host is what DNS says

    def test_a_port_that_is_down_shows_its_label_as_a_label(self):
        e = self.ports("--ips")[
            "Et5"
        ]  # down, labelled, nothing connected: the label is the only clue
        self.assertEqual((e["host"], e["host_source"]), ("pilatus", "label"))
        self.assertEqual(e["status"], "down (described)")

    def test_a_down_port_without_a_label_has_no_host(self):
        ports = self.ports("--ips")
        for name in ("Et4", "Et6", "Et7"):  # free, free, was used
            self.assertNotIn("host", ports[name], name)

    def test_the_label_is_marked_in_the_table_and_a_stale_label_is_not_the_host_of_a_live_port(
        self,
    ):
        out = self.run_cli("ports", "sw-t1", "--table", "--ips")[1]
        row = next(line for line in out.splitlines() if line.startswith("| Et5 |"))
        self.assertIn("pilatus (label)", row)
        for hidden in ("labpc-12", "camera"):
            self.assertNotIn(hidden, out)  # labels of ports that are up stay hidden

    def test_the_macs_on_a_port_are_listed(self):
        e = self.ports()["Et2"]
        self.assertEqual(e["macs"], ["aa:77:00:00:00:01", "aa:77:00:00:00:02"])
        self.assertNotIn("more_macs", e)
        self.assertNotIn("macs", self.ports()["Et4"])  # nothing learned there

    def test_the_lldp_mac_is_listed_when_the_links_were_read(self):
        self.assertNotIn("macs", self.ports()["Et1"])
        self.assertEqual(self.ports("--history")["Et1"]["macs"], ["aa:55:00:00:00:01"])

    def test_at_most_four_macs_are_listed_and_the_rest_counted(self):
        extra = [
            {
                "mac": f"aa99000000{i:02x}",
                "device": "sw-t1",
                "ifname": "Et3",
                "vlanid": 750,
                "oui": "x",
                "nodesc": "",
                "firstseen": 1,
                "lastseen": NOW,
            }
            for i in range(6)
        ]
        DATA["nodes"].extend(extra)
        try:
            e = self.ports()["Et3"]
        finally:
            for row in extra:
                DATA["nodes"].remove(row)
        self.assertEqual(len(e["macs"]), 4)
        self.assertEqual(e["more_macs"], 2)

    def test_the_table_has_host_and_mac_and_no_description_by_default(self):
        out = self.run_cli("ports", "sw-t1", "--table", "--ips")[1]
        header = next(line for line in out.splitlines() if line.startswith("| Port |"))
        self.assertIn("| Host | MAC | IP (name) | Notes |", header)
        self.assertNotIn("Description", header)
        for hidden in ("labpc-12", "camera"):
            self.assertNotIn(
                hidden, out
            )  # descriptions of ports that are up, which are often stale
        row = next(line for line in out.splitlines() if line.startswith("| Et2 |"))
        self.assertIn("camhost (DNS)", row)
        self.assertIn("aa:77:00:00:00:01, aa:77:00:00:00:02", row)
        self.assertIn("10.161.0.5 (camhost)", row)

    def test_the_description_column_is_there_on_request(self):
        out = self.run_cli("ports", "sw-t1", "--table", "--ips", "--description")[1]
        header = next(line for line in out.splitlines() if line.startswith("| Port |"))
        self.assertIn("| IP (name) | Description | Notes |", header)
        self.assertIn("labpc-12", out)
        row = next(line for line in out.splitlines() if line.startswith("| Et13 |"))
        self.assertIn("description does not match the host: otherpc", row)

    def test_a_stale_description_is_not_called_out_when_it_is_hidden(self):
        out = self.run_cli("ports", "sw-t1", "--table", "--ips")[1]
        self.assertNotIn("does not match", out)

    def test_ports_with_an_lldp_host_but_no_learned_mac_are_pointed_out(self):
        notes = " ".join(self.ok("ports", "sw-t1")["notes"])
        self.assertIn(
            "identifies itself by LLDP but whose MAC NeDi never learned", notes
        )
        self.assertIn("Et1", notes)
        self.assertIn("not seen, not none", notes)
        self.assertIn("only if something made the switch ARP for the host", notes)
        self.assertNotIn(
            "identifies itself by LLDP",
            " ".join(self.ok("ports", "sw-t1", "--history")["notes"]),
        )


class PortsTable(Base):
    def entries(self, *extra) -> dict:
        out = self.ok("ports", "sw-t1", *extra)
        return {entry["port"]: entry for entry in out["ports"]}

    def test_every_port_is_listed_with_a_reading_of_its_use(self):
        ports = self.entries()
        self.assertEqual(
            {name: p["status"] for name, p in ports.items()},
            {
                "Et1": "in use",
                "Et2": "in use",
                "Et3": "up, no host seen",
                "Et4": "free",
                "Et5": "down (described)",
                "Et6": "free",
                "Et7": "down (was used)",
                "Et8": "disabled",
                "Et9": "up, no host seen",
                "Et10": "uplink",
                "Et11": "uplink",
                "Et12": "up, no host seen",
                "Et13": "in use",
                "Et14": "in use",
                "Po1": "LAG (up)",
                "Mgmt1": "free",
            },
        )
        self.assertNotIn("Vl750", ports)  # virtual interfaces only with --all
        self.assertIn("Vl750", self.entries("--all"))

    def test_the_site_label_for_free_ports_is_checked_against_the_link_state(self):
        ports = self.entries()
        self.assertEqual(
            ports["Et3"]["flags"], ["labelled not in use, but the link is up"]
        )
        self.assertNotIn("flags", ports["Et4"])
        self.assertEqual(ports["Et2"]["speed"], "100M")
        self.assertEqual(ports["Et10"]["speed"], "10G")
        self.assertRegex(ports["Et7"]["last_mac_seen"], r"E[SD]T$")

    def test_vlans_seen_come_from_learned_macs_and_first_seen_events_and_say_which(
        self,
    ):
        ports = self.entries()
        self.assertEqual(ports["Et2"]["untagged_vlan"], 751)
        self.assertEqual(
            ports["Et2"]["other_vlans_seen"],
            [
                {"vlan": 752, "seen_by": ["mac-table"]},
                {"vlan": 753, "seen_by": ["first-seen-event"]},
            ],
        )
        self.assertNotIn(
            "other_vlans_seen", ports["Et9"]
        )  # the event VLAN 750 is the untagged one
        self.assertNotIn(
            "other_vlans_seen", ports["Et1"]
        )  # no ARP history without the option

    def test_a_lag_member_takes_the_vlan_of_its_port_channel(self):
        ports = self.entries()
        self.assertEqual(
            (
                ports["Et10"]["untagged_vlan"],
                ports["Et10"]["untagged_vlan_from"],
                ports["Et10"]["lag"],
            ),
            (758, "Po1", "Po1"),
        )
        self.assertEqual(ports["Po1"]["untagged_vlan"], 758)
        self.assertNotIn("untagged_vlan_from", ports["Po1"])

    def test_arp_history_of_the_lldp_host_is_read_only_when_asked(self):
        self.ok("ports", "sw-t1")
        self.assertNotIn("iptrack", [entry["params"]["t"][0] for entry in FakeNedi.log])
        FakeNedi.log.clear()
        out = self.ok("ports", "sw-t1", "--history")
        ports = {entry["port"]: entry for entry in out["ports"]}
        self.assertEqual(
            ports["Et1"]["other_vlans_seen"],
            [
                {"vlan": 760, "seen_by": ["arp-history"]},
                {"vlan": 761, "seen_by": ["arp-history"]},
            ],
        )
        self.assertEqual(out["arp_history_ports_read"], 1)
        self.assertLessEqual(len(FakeNedi.log), 5 + nn.HISTORY_PORTS)

    def test_the_history_option_is_capped_and_says_so(self):
        old = nn.HISTORY_PORTS
        nn.HISTORY_PORTS = 0
        try:
            out = self.ok("ports", "sw-t1", "--history")
        finally:
            nn.HISTORY_PORTS = old
        self.assertEqual(out["arp_history_ports_read"], 0)
        self.assertIn("ARP history was read for 0 ports", " ".join(out["notes"]))

    def test_without_the_option_it_makes_four_requests(self):
        self.ok("ports", "sw-t1")
        self.assertEqual(
            [entry["params"]["t"][0] for entry in FakeNedi.log],
            ["interfaces", "nodes", "events", "vlans"],
        )

    def test_vlan_names_are_given_for_the_vlans_that_appear(self):
        names = self.ok("ports", "sw-t1")["vlan_names"]
        self.assertEqual(names, {"750": "10.160.0.0/24", "751": "10.161.0.0/24"})

    def test_the_answer_says_what_nedi_does_not_hold(self):
        text = self.ok("ports", "sw-t1")["how_to_read"]
        self.assertIn("ask network engineering", text)
        self.assertIn("not the configuration", text)

    def test_table_output_is_markdown_one_row_per_port(self):
        code, out, err = self.run_cli("ports", "sw-t1", "--table")
        self.assertEqual(code, 0, err)
        lines = out.splitlines()
        header = next(i for i, line in enumerate(lines) if line.startswith("| Port |"))
        rows = [line for line in lines[header + 2 :] if line.startswith("|")]
        self.assertEqual(len(rows), 16)
        self.assertTrue(all(line.count(" | ") == 8 for line in rows))
        self.assertIn("| Et10 | up | 10G | 758 (Po1) | - | uplink | as0001-x-01 |", out)
        self.assertIn("VLANs: 750 = 10.160.0.0/24; 751 = 10.161.0.0/24", out)
        self.assertNotIn('"ports"', out)

    def test_table_cells_cannot_break_the_table_or_carry_a_credential(self):
        out = self.run_cli("ports", "sw-t1", "--table", "--description")[1]
        row = next(line for line in out.splitlines() if line.startswith("| Et12 |"))
        self.assertEqual(
            row.count(" | "), 9
        )  # the pipe in the description was replaced
        self.assertIn("has a / bar", row)
        self.assertNotIn("SECRETPW123", out)

    def test_an_unknown_switch_is_an_answer(self):
        out = self.ok("ports", "no-such-switch")
        self.assertFalse(out["found"])
        self.assertIn("devices --name", out["note"])
        self.assertIn(
            "devices --name", self.run_cli("ports", "no-such-switch", "--table")[1]
        )

    def test_bad_names_are_refused_before_any_request(self):
        self.assertEqual(self.run_cli("ports", "a;b")[0], 1)
        self.assertEqual(FakeNedi.log, [])

    def test_ips_are_read_once_per_vlan_subnet_not_once_per_mac(self):
        out = self.ok("ports", "sw-t1", "--ips")
        arp = [entry for entry in FakeNedi.log if entry["params"]["t"][0] == "nodarp"]
        self.assertEqual(
            len(arp), 2
        )  # VLANs 750 and 751 are subnets; 758 and 1 are not on a port with a host
        self.assertTrue(
            all(entry["params"]["q"][0].startswith("nodip >") for entry in arp)
        )
        ports = {entry["port"]: entry for entry in out["ports"]}
        self.assertEqual(
            ports["Et2"]["addresses"],
            [
                {
                    "ip": "10.161.0.5",
                    "name": "camhost.nsls2.bnl.local",
                    "vlan": 751,
                    "last_seen": ports["Et2"]["addresses"][0]["last_seen"],
                },
                {
                    "ip": "10.161.0.9",
                    "vlan": 751,
                    "last_seen": ports["Et2"]["addresses"][1]["last_seen"],
                },
            ],
        )
        self.assertNotIn("addresses", ports["Et9"])
        self.assertLessEqual(len(FakeNedi.log), 4 + 1 + nn.ARP_REQUESTS)

    def test_only_addresses_of_the_ports_own_macs_are_kept(self):
        out = self.ok("ports", "sw-t1", "--ips")
        self.assertNotIn(
            "10.161.0.200", json.dumps(out)
        )  # another host in the same subnet

    def test_the_address_the_host_advertises_by_lldp_is_added_when_it_differs(self):
        ports = {
            entry["port"]: entry
            for entry in self.ok("ports", "sw-t1", "--ips", "--history")["ports"]
        }
        self.assertEqual(ports["Et1"]["lldp_ip"], "10.160.0.99")
        self.assertEqual(
            ports["Et1"]["addresses"][0]["ip"], "10.160.0.77"
        )  # found through the LLDP MAC although no MAC was learned
        self.assertNotIn("lldp_ip", ports["Et2"])

    def test_a_label_that_names_another_host_is_flagged(self):
        ports = {
            entry["port"]: entry
            for entry in self.ok("ports", "sw-t1", "--ips")["ports"]
        }
        self.assertEqual(
            ports["Et13"]["flags"], ["description does not match the host: otherpc"]
        )
        self.assertNotIn(
            "flags", ports["Et14"]
        )  # otherpc-751 is the host's name with the VLAN suffix
        self.assertNotIn("flags", ports["Et2"])  # "camera" is not a host name
        self.assertNotIn(
            "flags", ports["Et10"]
        )  # an uplink is labelled with the far end

    def test_the_label_check_also_works_from_the_lldp_name_without_ips(self):
        extra = iface(
            "sw-t2", "Et1", 3, "otherhost-1", comment="LLDP:realhost-1", pvid=750
        )
        DATA["interfaces"].append(extra)
        try:
            ports = self.ok("ports", "sw-t2")["ports"]
        finally:
            DATA["interfaces"].remove(extra)
        self.assertEqual(
            ports[0]["flags"], ["description does not match the host: realhost-1"]
        )

    def rename_vlans(self, names: dict) -> list:
        original = [dict(row) for row in DATA["vlans"]]
        for row in DATA["vlans"]:
            if row["device"] == "sw-t1" and row["vlanid"] in names:
                row["vlanname"] = names[row["vlanid"]]
        return original

    def test_without_subnet_names_it_looks_hosts_up_one_by_one_within_the_arp_cap(self):
        original = self.rename_vlans({750: "users", 751: "users"})
        old = nn.ARP_REQUESTS
        nn.ARP_REQUESTS = 3
        try:
            out = self.ok("ports", "sw-t1", "--ips")
        finally:
            nn.ARP_REQUESTS = old
            DATA["vlans"][:] = original
        arp = [
            e["params"]["q"][0] for e in FakeNedi.log if e["params"]["t"][0] == "nodarp"
        ]
        self.assertEqual(len(arp), 3)
        self.assertTrue(all(q.startswith("mac =") for q in arp))
        self.assertIn("not a subnet", " ".join(out["notes"]))
        self.assertIn("the rest show no address", " ".join(out["notes"]))

    def test_hosts_on_a_vlan_without_a_subnet_name_are_looked_up_even_when_other_vlans_have_one(
        self,
    ):
        original = self.rename_vlans({750: "users"})  # 751 keeps its subnet name
        try:
            out = self.ok("ports", "sw-t1", "--ips")
        finally:
            DATA["vlans"][:] = original
        queries = [
            e["params"]["q"][0] for e in FakeNedi.log if e["params"]["t"][0] == "nodarp"
        ]
        self.assertTrue(
            any(q.startswith("nodip >") for q in queries)
        )  # the subnet VLAN, read once
        self.assertTrue(
            any(q.startswith("mac =") for q in queries)
        )  # the host on the VLAN named "users"
        ports = {e["port"]: e for e in out["ports"]}
        self.assertEqual(ports["Et1"]["addresses"][0]["ip"], "10.160.0.77")
        self.assertEqual(ports["Et2"]["addresses"][0]["ip"], "10.161.0.5")

    def test_the_ip_column_is_in_the_table_only_with_the_option(self):
        plain = self.run_cli("ports", "sw-t1", "--table")[1]
        self.assertNotIn("IP (name)", plain)
        out = self.run_cli("ports", "sw-t1", "--table", "--ips")[1]
        header = next(line for line in out.splitlines() if line.startswith("| Port |"))
        self.assertIn("| IP (name) |", header)
        row = next(line for line in out.splitlines() if line.startswith("| Et13 |"))
        self.assertEqual(row.count(" | "), header.count(" | "))
        self.assertIn("10.161.0.13 (otherpc)", row)
        self.assertIn("not DHCP", out)

    def test_ips_makes_no_request_off_the_arp_table_and_never_prints_a_credential(self):
        out = self.run_cli("ports", "sw-t1", "--table", "--ips", "--history")[1]
        self.assertNotIn("SECRETPW123", out)
        self.assertLessEqual(
            len(FakeNedi.log),
            4 + 1 + nn.HISTORY_PORTS + nn.ARP_REQUESTS,
        )

    def test_speed_labels(self):
        for bits, label in (
            (0, None),
            (10_000_000, "10M"),
            (100_000_000, "100M"),
            (1_000_000_000, "1G"),
            (2_500_000_000, "2.5G"),
            (25_000_000_000, "25G"),
        ):
            self.assertEqual(nn.speed_label(bits), label)


class History(Base):
    def test_history_by_mac(self):
        out = self.ok("history", "00:E0:4C:68:01:02")
        self.assertEqual(
            [m["device"] for m in out["port_moves"]], ["sw-a1", "sw-b2"]
        )  # newest first
        self.assertEqual(
            [i["nodip"] for i in out["ip_changes"]], ["192.0.2.50", "192.0.2.3"]
        )
        self.assertRegex(out["port_moves"][0]["ifupdate"], r"E[SD]T$")
        self.assertEqual(self.queries(), ["mac = 00e04c680102", "mac = 00e04c680102"])
        self.assertEqual(
            [entry["params"]["o"] for entry in FakeNedi.log],
            [["-ifupdate"], ["-ipupdate"]],
        )
        self.assertIn("not evidence", out["note"])

    def test_history_by_ip_goes_to_the_macs_that_held_it(self):
        out = self.ok("history", "192.0.2.50")
        self.assertEqual(
            self.queries(), [f"nodip = {IP['host']}", "mac = 00e04c680102"]
        )
        self.assertEqual(
            [entry["params"]["t"][0] for entry in FakeNedi.log], ["iptrack", "iftrack"]
        )
        self.assertTrue(out["port_moves"])

    def test_history_unknown_targets_are_empty_not_errors(self):
        out = self.ok("history", "02:00:00:00:00:01")
        self.assertEqual((out["port_moves"], out["ip_changes"]), ([], []))
        self.assertEqual(self.ok("history", "10.9.9.9")["port_moves"], [])

    def test_history_refuses_bad_targets_before_any_request(self):
        FakeNedi.log.clear()
        for target in ("2001:db8::1", "zz", "1.2.3", "a;b"):
            self.assertEqual(self.run_cli("history", target)[0], 1, target)
        self.assertIn("by MAC address instead", self.fails("history", "2001:db8::1"))
        self.assertEqual(FakeNedi.log, [])


class Events(Base):
    def test_events_newest_first_with_level_names(self):
        out = self.ok("events")
        self.assertEqual(
            [e["class"] for e in out["events"]][:5],
            ["nedn", "secp", "lnop", "nedq", "ifop"],
        )
        names = {e["class"]: e for e in out["events"][:5]}
        self.assertEqual(
            (names["nedn"]["level"], names["nedn"]["level_name"]), (150, "warning")
        )
        self.assertEqual(names["lnop"]["level_name"], "critical")
        self.assertEqual(names["ifop"]["level_name"], "other")
        self.assertRegex(names["nedn"]["time"], r"E[SD]T$")
        self.assertEqual(FakeNedi.log[0]["params"]["o"], ["-time"])
        self.assertNotIn("q", FakeNedi.log[0]["params"])

    def test_an_acknowledged_event_is_marked_and_its_level_restored(self):
        ack = next(e for e in self.ok("events")["events"] if e["class"] == "nedq")
        self.assertEqual(
            (ack["level"], ack["level_name"], ack["acknowledged"]),
            (15, "warning", True),
        )

    def test_filters(self):
        self.assertEqual(
            [e["class"] for e in self.ok("events", "--source", "sw-a1")["events"]],
            ["nedn", "nedq", "ifop"],
        )
        self.assertEqual(
            [e["class"] for e in self.ok("events", "--class", "sec")["events"]],
            ["secp", "secn", "secn"],
        )
        self.assertEqual(
            [
                e["class"]
                for e in self.ok("events", "--text", "unusable", "--source", "sw-a1")[
                    "events"
                ]
            ],
            ["nedq"],
        )
        self.assertEqual(
            [e["class"] for e in self.ok("events", "--level", "alert")["events"]],
            ["lnop"],
        )
        self.assertEqual(
            [e["class"] for e in self.ok("events", "--since", "6h")["events"]],
            ["nedn", "secp", "lnop"],
        )

    def test_filters_combine_with_one_condition_sent_to_nedi(self):
        FakeNedi.log.clear()
        out = self.ok("events", "--source", "sw-a1", "--level", "warning")
        # nedq is an acknowledged warning (stored as 15): it belongs here
        self.assertEqual([e["class"] for e in out["events"]], ["nedn", "nedq"])
        self.assertEqual(self.queries(), ["source = sw-a1"])
        self.assertEqual(FakeNedi.log[0]["params"]["l"], [str(nn.FETCH_CAP)])

    def test_event_text_has_credential_looking_words_masked(self):
        text = self.run_cli("events", "--limit", "10")[1]
        for secret in ("SECRETCOMM", "SECRETPW123"):
            self.assertNotIn(secret, text)
        self.assertIn("[redacted]", text)
        self.assertLessEqual(
            max(len(e["info"]) for e in json.loads(text)["events"]), 300
        )

    def test_masking_leaves_ordinary_text_alone(self):
        for text in (
            "SNMP failed with No response from remote host",
            "LLDP sees MIKEY,MAC with unusable IP on Et9/99",
            "keepalive timeout",
        ):
            self.assertEqual(nn.mask_text(text), text)
        self.assertEqual(nn.mask_text("password=abc123 next"), "password=[redacted]")
        self.assertEqual(
            nn.mask_text("Community string xyz rejected"),
            "Community string [redacted] rejected",
        )

    def test_bad_event_filters_are_refused_before_any_request(self):
        for argv in (
            ("events", "--since", "5m"),
            ("events", "--since", "x"),
            ("events", "--class", "a b"),
            ("events", "--class", "NED"),
            ("events", "--source", "a;b"),
            ("events", "--text", "x%25"),
            ("events", "--level", "bogus"),
        ):
            self.assertIn(self.run_cli(*argv)[0], (1, 2), argv)
        self.assertEqual(FakeNedi.log, [])


class NotDeployedYet(Base):
    def test_a_table_the_proxy_does_not_publish_yet_says_so(self):
        FakeNedi.allowed = set(DATA) - set(nn.LATER_TABLES)
        for argv in (
            ("events",),
            ("history", "00:e0:4c:68:01:02"),
            ("history", "192.0.2.50"),
        ):
            err = self.fails(*argv)
            self.assertIn("does not publish", err, argv)
            self.assertIn("do not try another route", err)
        self.assertTrue(
            self.ok("device", "sw-a1")["found"]
        )  # the first tables are unaffected
        self.assertTrue(self.ok("errors", "rt-e5")["last_cycle"])


class Errors(Base):
    def force(self, status: int, body: bytes, headers: dict | None = None) -> None:
        FakeNedi.force = (status, headers or {}, body)

    def test_backend_credential_refused_with_http_200(self):
        self.force(200, b"ERR401:Invalid credentials!")
        err = self.fails("device", "sw-a1")
        self.assertIn("ERR401", err)
        self.assertIn("will not help", err)

    def test_nedi_rejects_the_query(self):
        self.force(200, b"ERR400:Invalid query!")
        self.assertIn("fault in the skill", self.fails("device", "sw-a1"))

    def test_database_error_is_reported_not_parsed(self):
        self.force(200, b"ERR500:JSON - Table 'nedi.dns' doesn't exist")
        self.assertIn("NeDi reported an error", self.fails("device", "sw-a1"))

    def test_token_rejected(self):
        self.force(
            401, b'{"error":"invalid_token"}', {"Content-Type": "application/json"}
        )
        err = self.fails("device", "sw-a1")
        self.assertIn("Token rejected", err)
        self.assertIn(HELPER, err)

    def test_role_missing(self):
        self.force(
            403,
            b'{"error":"forbidden","error_description":"A required app role is missing"}',
            {"Content-Type": "application/json"},
        )
        self.assertIn("lacks the Network.Read role", self.fails("device", "sw-a1"))

    def test_scope_missing(self):
        self.force(
            403, b'{"error":"insufficient_scope"}', {"Content-Type": "application/json"}
        )
        self.assertIn("access_as_user", self.fails("device", "sw-a1"))

    def test_request_filter_refusal(self):
        self.force(403, b"<html>403</html>", {"Content-Type": "text/html"})
        self.assertIn("proxy refused", self.fails("device", "sw-a1"))

    def test_other_statuses(self):
        cases = {
            404: "not served",
            405: "Only GET",
            429: "rate limiting",
            503: "unavailable",
            500: "error 500",
            302: "redirected",
        }
        for status, text in cases.items():
            self.force(
                status,
                b"x",
                {"Location": "https://elsewhere.example/"} if status == 302 else {},
            )
            self.assertIn(text, self.fails("device", "sw-a1"), status)

    def test_redirect_is_not_followed(self):
        self.force(302, b"", {"Location": f"http://127.0.0.1:{self.port}/other"})
        self.fails("device", "sw-a1")
        self.assertEqual(len(FakeNedi.log), 1)

    def test_not_json_or_not_a_list(self):
        for body in (b"<html>maintenance</html>", b'{"a": 1}', b"[]", b"[1, 2]", b""):
            self.force(200, body)
            self.assertIn("NeDi sent", self.fails("device", "sw-a1"), body)

    def test_too_large_an_answer(self):
        old = nn.RESPONSE_LIMIT
        nn.RESPONSE_LIMIT = 100
        try:
            self.assertIn("too large", self.fails("devices", "--name", "a"))
        finally:
            nn.RESPONSE_LIMIT = old

    def test_unreachable_host(self):
        original = self.site_file.read_text()
        self.site_file.write_text(original.replace(f":{self.port}", ":12"))
        try:
            self.assertIn("Could not reach NeDi", self.fails("status"))
        finally:
            self.site_file.write_text(original)

    def test_no_retry_on_failure(self):
        self.force(429, b"x")
        self.fails("device", "sw-a1")
        self.assertEqual(len(FakeNedi.log), 1)


class Script(unittest.TestCase):
    def test_script_is_executable_and_declares_uv_without_dependencies(self):
        self.assertTrue(_SCRIPT.stat().st_mode & 0o100)
        head = _SCRIPT.read_text().splitlines()[:5]
        self.assertEqual(head[0], "#!/usr/bin/env -S uv run --script")
        self.assertIn("# dependencies = []", head)

    def test_cli_help_lists_every_command(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            nn.main(["--help"], env={})
        for name in (
            "status",
            "devices",
            "device",
            "interfaces",
            "port-vlans",
            "errors",
            "history",
            "events",
            "where",
            "lldp-find",
            "links",
            "vlans",
            "networks",
        ):
            self.assertIn(name, out.getvalue())


if __name__ == "__main__":
    unittest.main()
