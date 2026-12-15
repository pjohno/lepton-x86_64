#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Leptron (leptron/) as an independent product inside this checkout.

Leptron is developed in leptron/ until it moves to its own repository. These
tests copy leptron/ alone to a scratch folder, away from this checkout, and
run its own suite there, so that nothing in it can depend on the parent.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LEPTRON = ROOT / "leptron"
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "dist")


def isolated_copy(work):
    """leptron/ copied alone; links would be copied as links (and refused)."""
    copy = Path(work) / "leptron"
    shutil.copytree(str(LEPTRON), str(copy), symlinks=True, ignore=IGNORE)
    return copy


def clean_env(work):
    env = {key: os.environ[key] for key in ("PATH", "LANG") if key in os.environ}
    env.update(HOME=str(Path(work) / "home"), TMPDIR=str(work))
    os.makedirs(env["HOME"], exist_ok=True)
    return env


class IndependentLeptron(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="leptron-parent-"))
        self.addCleanup(shutil.rmtree, str(self.work), ignore_errors=True)
        self.copy = isolated_copy(self.work)
        self.env = clean_env(self.work)

    def test_own_suite_passes_outside_this_checkout(self):
        result = subprocess.run([sys.executable, "-I", str(self.copy / "tests/run-tests.py"), "-q"],
                                cwd=str(self.work), env=self.env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, universal_newlines=True, timeout=600)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_copy_has_no_path_back_into_this_checkout(self):
        for parent, dirs, files in os.walk(str(self.copy)):
            for name in dirs + files:
                path = os.path.join(parent, name)
                self.assertFalse(os.path.islink(path), path)
                if os.path.isfile(path):
                    with open(path, "rb") as handle:
                        self.assertNotIn(str(ROOT).encode(), handle.read(), path)


if __name__ == "__main__":
    unittest.main()
