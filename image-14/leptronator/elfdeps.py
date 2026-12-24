#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Resolve a native-bridge payload's ELF dependencies against an Android rootfs.

Read-only. For every ELF in the payload it lists DT_NEEDED entries and
undefined dynamic symbols (with symbol versions), then looks for providers:

  host (x86_64) ELFs  -> rootfs system/lib64, system/apex/*/lib64[/bionic],
                         vendor/lib64 and the payload's own host libraries
  guest (AArch64) ELFs -> the payload's own guest libraries only

Weak undefined symbols are reported separately (they may legitimately be
absent). Output is JSON on stdout plus a short text summary on stderr.

Usage: elfdeps.py --payload DIR --rootfs DIR [--json OUT] [--readelf PATH]
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

EM_X86_64, EM_AARCH64 = 62, 183


def elf_machine(path):
    try:
        with open(path, "rb") as f:
            head = f.read(20)
    except OSError:
        return None
    if len(head) < 20 or head[:4] != b"\x7fELF":
        return None
    return int.from_bytes(head[18:20], "little")


READELF = "llvm-readelf"


def readelf(path, *args):
    return subprocess.run([READELF, "--wide", *args, str(path)],
                          capture_output=True, text=True, check=False).stdout


SYM_RE = re.compile(r"^\s*\d+:\s+[0-9a-f]+\s+\d+\s+(\w+)\s+(\w+)\s+\w+\s+(\S+)\s+(\S+)")


def dyn_symbols(path):
    """Return (defined: set of (name, version|None), undefined: list of (name, ver, weak))."""
    defined, undefined = set(), []
    for line in readelf(path, "--dyn-syms").splitlines():
        m = SYM_RE.match(line)
        if not m:
            continue
        typ, bind, ndx, name = m.groups()
        if not name or typ in ("SECTION", "FILE"):
            continue
        ver = None
        if "@" in name:
            name, _, ver = name.partition("@")
            ver = ver.lstrip("@") or None
        if ndx == "UND":
            undefined.append((name, ver, bind == "WEAK"))
        else:
            defined.add((name, ver))
            defined.add((name, None))
    return defined, undefined


def needed(path):
    return re.findall(r"\(NEEDED\)\s+Shared library: \[([^\]]+)\]", readelf(path, "--dynamic"))


def index_dir(root, dirs, machine):
    libs = {}
    for d in dirs:
        base = root / d
        if not base.is_dir():
            continue
        for p in sorted(base.glob("*.so")):
            if p.is_file() and elf_machine(p) == machine:
                libs.setdefault(p.name, []).append(p)
    return libs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--payload", required=True, type=Path)
    ap.add_argument("--rootfs", required=True, type=Path)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--readelf", default="llvm-readelf",
                    help="llvm-readelf to use (default: from PATH)")
    a = ap.parse_args()
    global READELF
    READELF = a.readelf

    payload, rootfs = a.payload.resolve(), a.rootfs.resolve()
    host_dirs = ["system/lib64", "vendor/lib64", "vendor/lib64/hw", "system/lib64/hw"]
    for apex in sorted((rootfs / "system/apex").iterdir()):
        for sub in ("lib64", "lib64/bionic"):
            if (apex / sub).is_dir():
                host_dirs.append(str((apex / sub).relative_to(rootfs)))
    host_libs = index_dir(rootfs, host_dirs, EM_X86_64)
    payload_host = index_dir(payload, ["system/lib64"], EM_X86_64)
    payload_guest = index_dir(payload, ["system/lib64/arm64"], EM_AARCH64)
    for name, paths in payload_host.items():
        host_libs.setdefault(name, [])
        host_libs[name] = paths + host_libs[name]  # payload wins, as on device

    cache = {}

    def syms(p):
        if p not in cache:
            cache[p] = dyn_symbols(p)
        return cache[p]

    report = {"payload": str(payload), "rootfs": str(rootfs), "elfs": {}}
    totals = {"missing_needed": 0, "missing_strong": 0, "missing_weak": 0}
    files = [p for p in sorted(payload.rglob("*")) if p.is_file() and elf_machine(p) in (EM_X86_64, EM_AARCH64)]
    for f in files:
        rel = str(f.relative_to(payload))
        machine = elf_machine(f)
        universe = host_libs if machine == EM_X86_64 else payload_guest
        deps = needed(f)
        missing_deps = [d for d in deps if d not in universe]
        # Provider set: direct NEEDED closure (breadth-first), approximating the
        # dynamic linker's global+local lookup for this object.
        seen, queue, providers = set(), list(deps), []
        while queue:
            d = queue.pop(0)
            if d in seen or d not in universe:
                continue
            seen.add(d)
            p = universe[d][0]
            providers.append(p)
            queue.extend(needed(p))
        defined = set()
        for p in providers:
            defined |= syms(p)[0]
        _, und = syms(f)
        miss_strong, miss_weak = [], []
        for name, ver, weak in und:
            if (name, ver) in defined or (ver is None and (name, None) in defined):
                continue
            (miss_weak if weak else miss_strong).append(f"{name}@{ver}" if ver else name)
        report["elfs"][rel] = {
            "arch": "x86_64" if machine == EM_X86_64 else "arm64",
            "needed": deps,
            "missing_needed": missing_deps,
            "missing_strong": sorted(set(miss_strong)),
            "missing_weak": sorted(set(miss_weak)),
            "providers": [str(p.relative_to(payload if str(p).startswith(str(payload)) else rootfs)) for p in providers],
        }
        totals["missing_needed"] += len(missing_deps)
        totals["missing_strong"] += len(set(miss_strong))
        totals["missing_weak"] += len(set(miss_weak))
    report["totals"] = totals
    out = json.dumps(report, indent=1, sort_keys=True)
    if a.json:
        a.json.write_text(out + "\n")
    else:
        print(out)
    for rel, r in report["elfs"].items():
        if r["missing_needed"] or r["missing_strong"]:
            print(f"{r['arch']:7} {rel}: needed-missing={r['missing_needed']} strong-missing={len(r['missing_strong'])} {r['missing_strong'][:12]}", file=sys.stderr)
    print(f"TOTALS {totals}", file=sys.stderr)


if __name__ == "__main__":
    main()
