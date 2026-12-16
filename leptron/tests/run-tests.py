#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Run Leptron's test suite in a clean environment.

Every test gets its own temporary HOME. No display, XDG variable, Python
path or Lepton/Leptron variable from the caller reaches the tests, and the
tests need no network, no Steam and no Lepton Runtime.
"""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

TESTS = Path(__file__).resolve().parent

KEEP = ("PATH", "LANG", "LC_ALL", "TZ")
BUILD_ENV = ("CARGO_", "RUSTUP_", "RUSTFLAGS", "CC_", "AR_", "SOURCE_DATE_EPOCH")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-k", dest="patterns", action="append", default=[], help="only tests matching this pattern")
    parser.add_argument("-q", "--quiet", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="leptron-tests-") as scratch:
        env = {key: value for key, value in os.environ.items()
               if key in KEEP or key.startswith(BUILD_ENV)}
        env.setdefault("CARGO_HOME", str(Path.home() / ".cargo"))
        env.setdefault("RUSTUP_HOME", str(Path.home() / ".rustup"))
        env.update(HOME=os.path.join(scratch, "home"), TMPDIR=scratch, PYTHONDONTWRITEBYTECODE="1")
        os.mkdir(env["HOME"])
        command = [sys.executable, "-I", "-m", "unittest", "discover", "-s", str(TESTS), "-t", str(TESTS),
                   "-p", "test_*.py"]
        command.append("-q" if args.quiet else "-v")
        for pattern in args.patterns:
            command += ["-k", pattern]
        return subprocess.call(command, cwd=str(TESTS), env=env)


if __name__ == "__main__":
    sys.exit(main())
