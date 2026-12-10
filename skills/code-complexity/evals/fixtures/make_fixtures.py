#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Write the three sample code bases the evals in ../evals.json scan.

  make_fixtures.py DIR

Creates DIR/messy-script, DIR/oop-package and DIR/mixed-repo. The code is made
up and deliberately awkward; it is never run, only read. mixed-repo is a git
repository with a short history and a Cobertura coverage report.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

MESSY_SCRIPT = '''\
"""Export scan metadata from a beamline data directory (sample, messy on purpose)."""
import csv
import json
import os
import sys


def read_meta(path):
    meta = {}
    try:
        with open(path + ".meta") as f:
            for line in f:
                if "=" in line:
                    k, v = line.strip().split("=", 1)
                    meta[k] = v
    except OSError:
        return None
    return meta


def process_scans(path, fmt, out, detector, exposure, energy, user, proposal, verbose, dry_run, overwrite):
    results = []
    if os.path.exists(path):
        for root, dirs, files in os.walk(path):
            for f in files:
                if f.endswith(".h5") or f.endswith(".hdf5") or f.endswith(".nxs"):
                    full = os.path.join(root, f)
                    try:
                        meta = read_meta(full)
                        if meta is not None:
                            if detector == "any" or meta.get("detector") == detector:
                                if float(meta.get("exposure", 0)) >= exposure:
                                    if energy is None or abs(float(meta.get("energy", 0)) - energy) < 5:
                                        if user is None or meta.get("user") == user:
                                            if proposal is None or meta.get("proposal") == proposal:
                                                row = {"file": full, "detector": meta.get("detector"),
                                                       "exposure": float(meta.get("exposure", 0)),
                                                       "energy": float(meta.get("energy", 0))}
                                                results.append(row)
                                                if verbose:
                                                    print("found", full)
                                            else:
                                                if verbose:
                                                    print("skip proposal", full)
                                        else:
                                            if verbose:
                                                print("skip user", full)
                                    else:
                                        if verbose:
                                            print("skip energy", full)
                                else:
                                    if verbose:
                                        print("skip exposure", full)
                            else:
                                if verbose:
                                    print("skip detector", full)
                    except ValueError:
                        if verbose:
                            print("bad meta", full)
    else:
        print("no such directory", path)
        return 1
    if dry_run:
        print(len(results), "scans would be written")
        return 0
    if os.path.exists(out) and not overwrite:
        print("refusing to overwrite", out)
        return 1
    if fmt == "csv":
        with open(out, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["file", "detector", "exposure", "energy"])
            w.writeheader()
            for r in results:
                w.writerow(r)
    elif fmt == "tsv":
        with open(out, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["file", "detector", "exposure", "energy"], delimiter="\\t")
            w.writeheader()
            for r in results:
                w.writerow(r)
    elif fmt == "json":
        with open(out, "w") as fh:
            json.dump(results, fh, indent=2)
    elif fmt == "txt":
        with open(out, "w") as fh:
            for r in results:
                fh.write("%s %s %s %s\\n" % (r["file"], r["detector"], r["exposure"], r["energy"]))
    elif fmt == "xml":
        with open(out, "w") as fh:
            fh.write("<scans>\\n")
            for r in results:
                fh.write("<scan file='%s' detector='%s' exposure='%s' energy='%s'/>\\n"
                         % (r["file"], r["detector"], r["exposure"], r["energy"]))
            fh.write("</scans>\\n")
    else:
        print("unknown format", fmt)
        return 2
    return 0


def main():
    args = sys.argv[1:]
    return process_scans(args[0], args[1], args[2], "any", 0.0, None, None, None, True, False, False)


if __name__ == "__main__":
    sys.exit(main())
'''


def oop_package() -> dict[str, str]:
    components = "\n\n".join(
        f"class Part{i:02d}:\n    def run(self):\n        return {i}\n"
        for i in range(16)
    )
    imports = ", ".join(f"Part{i:02d}" for i in range(16))
    uses = "\n".join(f"        total += Part{i:02d}().run()" for i in range(16))
    chain = ["class Device:\n    def name(self):\n        return 'device'\n"]
    previous = "Device"
    for name in ("Positioned", "Motor", "ScanMotor", "FlyMotor", "TunedFlyMotor"):
        chain.append(
            f"class {name}({previous}):\n    def describe(self):\n        return '{name}'\n"
        )
        previous = name
    return {
        "instruments/__init__.py": "",
        "instruments/devices.py": "\n\n".join(chain),
        "instruments/components.py": components,
        "instruments/orchestrator.py": (
            f"from instruments.components import {imports}\n\n\n"
            "class Orchestrator:\n    def run(self):\n        total = 0\n"
            f"{uses}\n        return total\n"
        ),
        "instruments/scan.py": (
            "from instruments import report\n\n\n"
            "def run_scan(points):\n    data = [p * 2 for p in points]\n"
            "    return report.summarise(data)\n\n\n"
            "def count(points):\n    return len(points)\n"
        ),
        "instruments/report.py": (
            "from instruments import scan\n\n\n"
            "def summarise(data):\n    return {'n': scan.count(data), 'sum': sum(data)}\n"
        ),
        "instruments/station.py": (
            "class Station:\n"
            "    def __init__(self):\n        self.motors = {}\n        self.rows = []\n        self.lines = []\n\n"
            "    def add_motor(self, name, motor):\n        self.motors[name] = motor\n\n"
            "    def move(self, name, value):\n        self.motors[name].move(value)\n\n"
            "    def record(self, row):\n        self.rows.append(row)\n\n"
            "    def table(self):\n        return [r for r in self.rows if r]\n\n"
            "    def log(self, text):\n        self.lines.append(text)\n\n"
            "    def tail(self, n):\n        return self.lines[-n:]\n"
        ),
    }


STATS = """\
def summarise(values, mode, trim, weights, floor, ceiling):
    if not values:
        return None
    total = 0.0
    count = 0
    for i, v in enumerate(values):
        if v is None:
            continue
        if floor is not None and v < floor:
            continue
        if ceiling is not None and v > ceiling:
            continue
        w = weights[i] if weights else 1.0
        if mode == "mean":
            total += v * w
        elif mode == "sum":
            total += v
        elif mode == "max":
            total = max(total, v)
        elif mode == "min":
            total = min(total, v) if count else v
        else:
            raise ValueError(mode)
        count += 1
    if trim and count > 2:
        count -= 2
    if mode == "mean":
        return total / count if count else None
    return total


def label(x):
    return "high" if x > 10 else "low"
"""

FILTER_C = """\
int smooth(const int *in, int *out, int n, int width, int clip) {
    int i, j;
    for (i = 0; i < n; i++) {
        int acc = 0, used = 0;
        for (j = -width; j <= width; j++) {
            if (i + j >= 0 && i + j < n) {
                if (clip && (in[i + j] > clip || in[i + j] < -clip)) {
                    continue;
                }
                acc += in[i + j];
                used++;
            }
        }
        out[i] = used ? acc / used : 0;
    }
    return 0;
}
"""

UI_JS = """\
export function render(rows, opts) {
  const out = [];
  for (const row of rows) {
    if (row.visible) {
      if (opts.compact) {
        out.push(row.id);
      } else if (opts.verbose) {
        out.push(`${row.id}: ${row.label}`);
      } else {
        out.push(row.label);
      }
    }
  }
  return out.join("\\n");
}
"""

COVERAGE_XML = """\
<?xml version="1.0" ?>
<coverage version="7" lines-valid="30" lines-covered="14">
  <packages><package name="analysis"><classes>
    <class name="stats.py" filename="analysis/stats.py"><lines>
      <line number="2" hits="1"/><line number="3" hits="0"/><line number="4" hits="1"/>
      <line number="5" hits="1"/><line number="6" hits="1"/><line number="7" hits="1"/>
      <line number="8" hits="0"/><line number="9" hits="1"/><line number="10" hits="0"/>
      <line number="11" hits="0"/><line number="12" hits="1"/><line number="13" hits="1"/>
      <line number="14" hits="0"/><line number="15" hits="0"/><line number="16" hits="0"/>
      <line number="17" hits="0"/><line number="18" hits="0"/><line number="19" hits="0"/>
      <line number="20" hits="0"/><line number="21" hits="0"/><line number="22" hits="1"/>
      <line number="23" hits="1"/><line number="24" hits="1"/><line number="25" hits="1"/>
      <line number="26" hits="1"/><line number="27" hits="1"/><line number="28" hits="1"/>
      <line number="32" hits="1"/>
    </lines></class>
  </classes></package></packages>
</coverage>
"""


def write_all(files: dict[str, str], root: Path) -> None:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def git(root: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=eval",
            "-c",
            "user.email=eval@example.org",
            "-c",
            "commit.gpgsign=false",
            "-C",
            str(root),
            *args,
        ],
        check=True,
        capture_output=True,
    )


def mixed_repo(root: Path) -> None:
    write_all(
        {
            "analysis/stats.py": STATS,
            "native/filter.c": FILTER_C,
            "web/ui.js": UI_JS,
            "coverage.xml": COVERAGE_XML,
        },
        root,
    )
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "initial import")
    for n in range(1, 7):
        path = root / "analysis" / "stats.py"
        path.write_text(path.read_text() + f"\n# tweak {n}\n", encoding="utf-8")
        git(root, "commit", "-q", "-am", f"tune statistics {n}")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    base = Path(argv[1])
    write_all({"export_scan.py": MESSY_SCRIPT}, base / "messy-script")
    write_all(oop_package(), base / "oop-package")
    mixed_repo(base / "mixed-repo")
    print(f"fixtures written under {base}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
