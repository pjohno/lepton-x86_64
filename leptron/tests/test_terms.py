# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Leptron's words: a "do not say" list over everything a person reads.

Checked: every string in Leptron's code (messages, help and docstrings) and
its documentation. CHANGELOG.md is history and is not checked.
"""
import ast
import re
import unittest

from support import ROOT

# (pattern, what to say instead)
DO_NOT_SAY = [
    (r"\bLepton tools?\b", "Lepton Runtime"),
    (r"\bContainer Storage\b", "nothing: Container Storage is retired"),
    (r"(?<!Steam's )(?<!Steam )\bcompatibility tools?\b(?! folder)",
     "Lepton Runtime; 'compatibility tool' only for Steam's own terms"),
    (r"\bruntime (describe|verify)\b", "runtime info, runtime check"),
    (r"\bleptron (tools|runtimes|profiles|containers|libraries|translators)\b",
     "the singular command group (runtime, profile, library, translator)"),
    (r"\bARM translator\b", "ARM64 Translator"),
    (r"\bAndroid (image|container) version\b", "Android System version"),
]


def code_files():
    for folder in ("bin", "lib", "scripts"):
        for path in sorted((ROOT / folder).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix in ("", ".py", ".sh"):
                yield path


def strings(path):
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".sh" or not text.startswith(("#!/usr/bin/env python3", "# SPDX")):
        return [text]
    found = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.append(node.value)
    return found


def doc_files():
    yield ROOT / "README.md"
    yield ROOT / "INSTALL.md"
    yield from sorted((ROOT / "docs").rglob("*.md"))


class Terms(unittest.TestCase):
    def check(self, where, text):
        flat = " ".join(text.split())
        for pattern, instead in DO_NOT_SAY:
            match = re.search(pattern, flat, re.IGNORECASE)
            if match:
                self.fail("{} says '{}': say {}".format(where, match.group(0), instead))

    def test_code_strings(self):
        for path in code_files():
            for value in strings(path):
                self.check(path.relative_to(ROOT), value)

    def test_documentation(self):
        for path in doc_files():
            text = path.read_text(encoding="utf-8")
            if path == ROOT / "docs/cli.md":
                # Its "Words" section quotes the list itself.
                head, words = text.split("\n## Words\n", 1)
                self.assertIn("test_terms.py", words)
                text = head
            self.check(path.relative_to(ROOT), text)

    def test_the_list_catches_what_it_should(self):
        for bad in ("a Lepton tool", "Lepton tools", "Container Storage", "a compatibility tool",
                    "leptron runtime describe", "leptron tools list", "ARM translator"):
            with self.assertRaises(AssertionError, msg=bad):
                self.check("example", bad)
        for good in ("a Lepton Runtime", "Steam's compatibility tools folder", "a Steam compatibility tool",
                     "compatibilitytools.d", "leptron runtime info", "ARM64 Translator"):
            self.check("example", good)


if __name__ == "__main__":
    unittest.main()
