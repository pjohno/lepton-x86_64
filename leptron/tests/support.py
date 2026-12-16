# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Helpers shared by Leptron's tests."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "lib"
LEPTRON = ROOT / "bin" / "leptron"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))


class HomeTestCase(unittest.TestCase):
    """A test with its own empty HOME and no XDG variables."""

    def setUp(self):
        super().setUp()
        self.work = Path(tempfile.mkdtemp(prefix="t-"))
        self.addCleanup(self.remove_work)
        self.home = self.work / "home"
        self.home.mkdir()
        self.env = {key: os.environ[key] for key in ("PATH", "LANG", "TMPDIR") if key in os.environ}
        self.env["HOME"] = str(self.home)

    def remove_work(self):
        for parent, dirs, files in os.walk(str(self.work)):
            for name in dirs:
                path = os.path.join(parent, name)
                if not os.path.islink(path):
                    os.chmod(path, 0o700)
        shutil.rmtree(str(self.work), ignore_errors=True)

    def leptron(self, *args, program=LEPTRON, env=None, check=None, timeout=60):
        """Run the leptron command; returns (exit code, stdout, stderr)."""
        result = subprocess.run([str(program)] + [str(a) for a in args], env=env or self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                universal_newlines=True, timeout=timeout, stdin=subprocess.DEVNULL)
        if check is not None:
            self.assertEqual(result.returncode, check, result.stdout + result.stderr)
        return result.returncode, result.stdout, result.stderr

    def leptron_json(self, *args, check=0, **kwargs):
        code, out, err = self.leptron(*args, check=check, **kwargs)
        return json.loads(out)


def inventory(root):
    """Every path below ROOT with its type, mode, link target and size."""
    found = {}
    root = str(root)
    for parent, dirs, files in os.walk(root):
        for name in dirs + files:
            path = os.path.join(parent, name)
            st = os.lstat(path)
            rel = os.path.relpath(path, root)
            if os.path.islink(path):
                found[rel] = ("l", os.readlink(path))
            elif os.path.isdir(path):
                found[rel] = ("d", st.st_mode & 0o7777)
            else:
                with open(path, "rb") as handle:
                    data = handle.read()
                found[rel] = ("f", st.st_mode & 0o7777, len(data), hashlib.sha256(data).hexdigest())
    return found
