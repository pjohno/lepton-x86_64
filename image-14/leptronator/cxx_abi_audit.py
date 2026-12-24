#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Route A C++ runtime isolation audit for Leptronator host DSOs.

Every x86_64 DSO in a payload that was linked against the translator-private
static libc++ 18 must:
  1. not list libc++.so (or libc++_shared.so) in DT_NEEDED;
  2. export no libc++/libc++abi implementation symbols (std::__1::*,
     __cxa_*, __gxx_personality*, operator new/delete, std type_info/vtables),
     so nothing in the process can bind to or interpose on its private copy;
  3. have no *undefined* std::__1::* / __cxa_* / operator new/delete
     references, which would otherwise be bound at run time to Android 14's
     platform libc++.so (a different libc++ version);
  4. report every C++ symbol that crosses a DSO boundary (exported by one
     host DSO and imported by another), with std:: types in signatures flagged,
     because those are where two private libc++ copies could meet.

Usage: cxx_abi_audit.py --payload DIR [--readelf PATH] [--json OUT]
Exit status 1 if any rule 1-3 violation or any std:: type at a boundary.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

RUNTIME_EXPORT = re.compile(
    r"^(_ZN(K)?St3__1|_ZNSt3__1|_ZSt|__cxa_|__gxx_personality|_Zn[wa]|_Zd[la]|_ZTI(N)?St|_ZTS(N)?St|_ZTV(N)?St|"
    r"_ZTISt|_ZTVN10__cxxabiv|_ZTIN10__cxxabiv|__dynamic_cast|_ZSt9terminate|_ZNSt9exception|_ZNKSt9exception)")
STD_IN_SIG = re.compile(r"St3__1|NSt3__1")
# Reviewed boundary symbols: both sides are Route A DSOs compiled against the
# same libc++ 18 headers, and the only std:: type is string_view (a trivially
# copyable {const char*, size_t} pair whose layout is identical in libc++ 8 too).
REVIEWED_BOUNDARY = {
    "_ZN7android4base10StartsWithENSt3__117basic_string_viewIcNS1_11char_traitsIcEEEES5_",
}
# Provided by bionic libc.so, not by libc++/libc++abi.
LIBC_CXA = {"__cxa_atexit", "__cxa_finalize", "__cxa_thread_atexit_impl"}
NEEDED_FORBIDDEN = {"libc++.so", "libc++_shared.so", "libstdc++.so"}


def readelf(tool, *args):
    return subprocess.run([tool, *args], check=True, capture_output=True, text=True).stdout


def dynsyms(tool, path):
    """(defined, undefined) sets of dynamic symbol names (version suffix kept separately)."""
    defined, undefined, versioned_refs = set(), set(), []
    for line in readelf(tool, "--dyn-syms", "--wide", str(path)).splitlines():
        parts = line.split()
        if len(parts) < 8 or not parts[0].rstrip(":").isdigit():
            continue
        ndx, name = parts[6], parts[7]
        bind, vis = parts[4], parts[5]
        if not name:
            continue
        base = name.split("@")[0]
        if ndx == "UND":
            undefined.add(base)
            if "@" in name:
                versioned_refs.append(name)
        elif bind in ("GLOBAL", "WEAK") and vis in ("DEFAULT", "PROTECTED"):
            defined.add(base)
    return defined, undefined, versioned_refs


def needed(tool, path):
    return re.findall(r"\(NEEDED\).*\[(.*)\]", readelf(tool, "-d", str(path)))


def is_x86_64(tool, path):
    try:
        return "X86-64" in readelf(tool, "-h", str(path)) or "x86-64" in readelf(tool, "-h", str(path))
    except subprocess.CalledProcessError:
        return False


def has_tls(tool, path):
    return " TLS " in readelf(tool, "-l", "--wide", str(path))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--payload", required=True)
    ap.add_argument("--readelf", default="llvm-readelf")
    ap.add_argument("--json")
    a = ap.parse_args()
    root = Path(a.payload)
    dsos = sorted(p for p in (root / "system/lib64").glob("libberberis*.so") if is_x86_64(a.readelf, p))
    if not dsos:
        print("FAIL: no host libberberis*.so found", file=sys.stderr)
        return 1
    info, violations = {}, 0
    for p in dsos:
        d, u, vref = dynsyms(a.readelf, p)
        n = needed(a.readelf, p)
        bad_needed = sorted(set(n) & NEEDED_FORBIDDEN)
        bad_export = sorted(s for s in d if RUNTIME_EXPORT.match(s))
        bad_import = sorted(s for s in u if RUNTIME_EXPORT.match(s) and s not in LIBC_CXA)
        violations += len(bad_needed) + len(bad_export) + len(bad_import)
        info[p.name] = {"needed": n, "defined": d, "undefined": u, "versioned_refs": vref,
                        "bad_needed": bad_needed, "bad_export": bad_export, "bad_import": bad_import,
                        "tls": has_tls(a.readelf, p)}
    # C++ symbols crossing host DSO boundaries.
    exporters = {}
    for name, i in info.items():
        for s in i["defined"]:
            exporters.setdefault(s, []).append(name)
    boundary, std_boundary = {}, []
    for name, i in info.items():
        for s in sorted(i["undefined"]):
            if s.startswith("_Z") and s in exporters:
                boundary.setdefault(name, []).append((s, exporters[s]))
                if STD_IN_SIG.search(s) and s not in REVIEWED_BOUNDARY:
                    std_boundary.append((name, s, exporters[s]))
    violations += len(std_boundary)

    for name, i in info.items():
        print(f"== {name}")
        print(f"   NEEDED: {' '.join(i['needed'])}")
        print(f"   exports: {len(i['defined'])}, imports: {len(i['undefined'])}, TLS segment: {i['tls']}")
        vers = sorted({v.split('@', 1)[1] for v in i['versioned_refs']})
        print(f"   versioned imports: {len(i['versioned_refs'])} ({', '.join(vers) or 'none'})")
        for key, label in (("bad_needed", "FORBIDDEN NEEDED"), ("bad_export", "EXPORTED C++ RUNTIME"),
                           ("bad_import", "UNDEFINED C++ RUNTIME")):
            for s in i[key][:20]:
                print(f"   {label}: {s}")
            if len(i[key]) > 20:
                print(f"   ... {len(i[key]) - 20} more {label}")
        crossings = boundary.get(name, [])
        print(f"   C++ symbols imported from other host DSOs: {len(crossings)}")
    print("== std:: types at DSO boundaries:", len(std_boundary))
    for name, s, src in std_boundary[:40]:
        print(f"   {name} <- {','.join(src)}: {s}")
    if a.json:
        Path(a.json).write_text(json.dumps({
            k: {kk: (sorted(vv) if isinstance(vv, set) else vv) for kk, vv in v.items()}
            for k, v in info.items()} | {"_boundary": {k: v for k, v in boundary.items()},
                                         "_std_boundary": std_boundary}, indent=1))
    print("RESULT:", "PASS" if violations == 0 else f"FAIL ({violations} violations)")
    return 0 if violations == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
