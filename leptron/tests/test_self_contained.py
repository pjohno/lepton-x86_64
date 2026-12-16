# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Leptron's tree stands alone: it is ready to become its own repository.

Nothing may import, name or link to anything outside leptron/, every code
file carries its licence header, PROVENANCE.md accounts for every file, and
the code runs on Python 3.9.
"""
import ast
import os
from pathlib import Path
import re
import sys
import unittest

from support import ROOT

# The Python 3.9 standard library modules Leptron may import. Anything else
# is a new dependency and needs a decision.
STDLIB = {
    "__future__", "argparse", "ast", "contextlib", "errno", "fcntl", "hashlib", "io", "json", "os",
    "pathlib", "re", "select", "shutil", "signal", "stat", "subprocess", "sys", "tarfile", "tempfile",
    "textwrap", "time", "unittest", "datetime", "getpass", "shlex", "string", "collections", "copy", "gzip", "importlib",
    "functools", "urllib", "http", "ssl", "socket", "threading", "socketserver", "struct", "uuid", "zipfile", "zlib",
    "ctypes",
}
OWN = {"leptron", "support", "steam_cases", "library_cases"}
SKIP_DIRS = {"__pycache__", "dist", ".git"}
HEADER = "SPDX-License-Identifier: MIT"
TEXT_SUFFIXES = {".py", ".sh", ".md", ".json", ".yml", ""}


def files():
    for parent, dirs, names in os.walk(str(ROOT)):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            if name.endswith(".pyc"):
                continue
            yield Path(parent) / name


def is_python(path):
    if path.suffix == ".py":
        return True
    if path.suffix == "" and path.is_file():
        with open(str(path), "rb") as handle:
            first = handle.readline()
        return first.startswith(b"#!") and b"python" in first
    return False


def code_files():
    return [p for p in files() if is_python(p) or p.suffix == ".sh"]


class SelfContained(unittest.TestCase):
    def test_no_links_and_no_files_outside(self):
        for parent, dirs, names in os.walk(str(ROOT)):
            for name in dirs + names:
                path = os.path.join(parent, name)
                self.assertFalse(os.path.islink(path), "links are not allowed in the tree: " + path)

    def test_python_parses_as_3_9_and_imports_only_stdlib(self):
        for path in files():
            if not is_python(path):
                continue
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, str(path), feature_version=(3, 9))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module]
                for name in names:
                    top = name.split(".")[0]
                    self.assertIn(top, STDLIB | OWN, "{} imports {}".format(path.relative_to(ROOT), name))

    def test_code_names_nothing_of_the_parent_checkout(self):
        # Shipped code only: tests may build fake Lepton Runtimes.
        pattern = re.compile(r"\bcompat_tool\b|liblepton|lepton_[a-z_]+\.py|android_(library|profiles)|\.\./\.\.")
        for path in code_files():
            if path.relative_to(ROOT).parts[0] not in ("bin", "lib", "scripts"):
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                self.assertIsNone(pattern.search(line), "{}:{}: {}".format(path.relative_to(ROOT), number, line))

    def test_variable_namespaces(self):
        # Leptron reads no runtime (LEPTON_*) or translator (LEPTRONATOR_*)
        # variable. The allowlist is empty in this phase.
        allowed = set()
        pattern = re.compile(r"\b(LEPTON_[A-Z0-9_]+|LEPTRONATOR_[A-Z0-9_]+)")
        for path in code_files():
            for name in pattern.findall(path.read_text(encoding="utf-8")):
                self.assertIn(name, allowed, "{} names {}".format(path.relative_to(ROOT), name))

    def test_every_code_file_has_a_licence_header(self):
        for path in code_files():
            head = path.read_text(encoding="utf-8").splitlines()[:4]
            self.assertTrue(any(HEADER in line for line in head), "no SPDX header: {}".format(path.relative_to(ROOT)))
            self.assertTrue(any("Copyright" in line for line in head), "no copyright: {}".format(path.relative_to(ROOT)))

    def test_provenance_accounts_for_every_file(self):
        rows = re.findall(r"^\| `([^`]+)` \|", (ROOT / "PROVENANCE.md").read_text(encoding="utf-8"), re.M)
        self.assertTrue(rows)
        for row in rows:
            self.assertTrue((ROOT / row).exists(), "PROVENANCE.md lists a missing path: " + row)
        for path in files():
            rel = path.relative_to(ROOT).as_posix()
            covered = any(rel == row or (row.endswith("/") and rel.startswith(row)) for row in rows)
            self.assertTrue(covered, "PROVENANCE.md does not list " + rel)

    def test_licence_and_version_present(self):
        self.assertIn("Copyright (c) 2026 The Leptron contributors", (ROOT / "LICENSE").read_text())
        self.assertRegex((ROOT / "VERSION").read_text().strip(), r"^\d+\.\d+\.\d+(-[0-9A-Za-z.]+)?$")

    def test_running_python_is_supported(self):
        self.assertGreaterEqual(sys.version_info[:2], (3, 9))
