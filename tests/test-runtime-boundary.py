#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""The Lepton runtime must not depend on Leptron's management code.

Every Python module in compat_tool/tools is either part of the runtime
(RUNTIME) or not. A runtime module may import, or load by file name, only
other runtime modules. The exceptions that remain while the separation is
in progress are listed in TEMPORARY, each with the phase that removes it;
an exception that no longer exists must be deleted from the list, so the
list only shrinks. lepton_host and lepton_library_core, the primitives
everything else builds on, have no exceptions at all.
"""
import ast
from pathlib import Path
import unittest

TOOLS = Path(__file__).resolve().parents[1] / "compat_tool/tools"

# The runtime's Python modules (FILE-OWNERSHIP: owner Lepton, or the Lepton
# part of a mixed file once split).
RUNTIME = {
    "lepton_host", "lepton_library_core", "lepton_bundle_lib", "lepton_runtime", "lepton_launch",
    "lepton_lifecycle", "lepton_session_recovery", "lepton_stale_resources", "lepton_migrate",
    "android-library-runtime", "lepton-register-tool",
}

# Primitives: they import no tool module except each other.
PRIMITIVES = {"lepton_host": set(), "lepton_library_core": set()}

# (runtime module, management module): the phase that removes the dependency.
TEMPORARY = {
    ("android-library-runtime", "android_library"): "2b: launch-time Library operations use lepton_library_core",
    ("android-library-runtime", "android_profiles"): "2b: launch reset moves to lepton_reset",
    ("lepton_runtime", "android_profiles"): "2b: profile listing for stop/sessions moves to the runtime",
    ("lepton_launch", "android_library"): "2b: Library launches are recognised from the target (R3)",
    ("lepton_launch", "android_profiles"): "2b: launch reset moves to lepton_reset",
    ("lepton_launch", "lepton_retention"): "2b: retention lookups leave the launch path (R11)",
    ("lepton_launch", "lepton_standalone"): "2b: the launch no longer writes assignments (R11)",
    ("lepton_lifecycle", "android_library"): "2b: uses lepton_library_core",
    ("lepton_lifecycle", "android_profiles"): "2b: uses lepton_host",
    ("lepton_session_recovery", "android_profiles"): "2b: uses lepton_host",
    ("lepton_session_recovery", "lepton_games"): "2b: display names from the profile, not the inventory",
    ("lepton_session_recovery", "lepton-manage-games"): "2b: no management GUI from the runtime",
    ("lepton_stale_resources", "android_library"): "2b: uses lepton_library_core",
    ("lepton_stale_resources", "android_profiles"): "2b: uses lepton_host",
    ("lepton_stale_resources", "lepton_steam"): "2b: tool names from BUNDLE.json, not Steam discovery",
    ("lepton_migrate", "android_library"): "2b: uses lepton_library_core",
    ("lepton_migrate", "android_profiles"): "2b: uses lepton_host",
    ("lepton_migrate", "lepton_import"): "2b: profile copy and base commit move into the runtime",
    ("lepton-register-tool", "lepton-manage-installs"): "2b: Steam-root resolution moves into the runtime",
}


def python_modules():
    found = {}
    for path in TOOLS.iterdir():
        if path.suffix == ".py":
            found[path.stem] = path
        elif not path.suffix and path.is_file():
            head = path.read_bytes()[:64]
            if head.startswith(b"#!") and b"python" in head:
                found[path.name] = path
    return found


def dependencies(path, modules):
    """{module: line} that PATH imports, or loads by file name (importlib)."""
    text = path.read_text()
    files = {(name + ".py" if (modules[name].suffix == ".py") else name): name for name in modules}
    found = {}
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in modules:
                    found.setdefault(alias.name, node.lineno)
        elif isinstance(node, ast.ImportFrom):
            if node.module in modules:
                found.setdefault(node.module, node.lineno)
        elif (isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in files
              and "importlib" in text and files[node.value] != (path.stem if path.suffix else path.name)):
            found.setdefault(files[node.value], node.lineno)
    return found


class RuntimeBoundary(unittest.TestCase):
    def setUp(self):
        self.modules = python_modules()
        self.edges = {name: dependencies(self.modules[name], self.modules)
                      for name in RUNTIME if name in self.modules}

    def test_runtime_modules_exist(self):
        self.assertEqual(sorted(RUNTIME - set(self.modules)), [])

    def test_primitives_import_only_primitives(self):
        for name, allowed in PRIMITIVES.items():
            with self.subTest(module=name):
                self.assertEqual(set(self.edges[name]) - allowed - set(PRIMITIVES), set())

    def test_no_new_management_dependencies(self):
        unexpected = sorted(f"{source} imports {target} (line {line})"
                            for source, targets in self.edges.items()
                            for target, line in targets.items()
                            if target not in RUNTIME and (source, target) not in TEMPORARY)
        self.assertEqual(unexpected, [], "the runtime must not depend on management modules")

    def test_temporary_exceptions_still_exist(self):
        stale = sorted(f"{source} -> {target}" for source, target in TEMPORARY
                       if target not in self.edges.get(source, {}))
        self.assertEqual(stale, [], "remove exceptions that no longer exist from TEMPORARY")

    def test_every_exception_names_its_removal(self):
        for edge, note in TEMPORARY.items():
            with self.subTest(edge=edge):
                self.assertRegex(note, r"^(2[b-g]|[3-9]):")


if __name__ == "__main__":
    unittest.main()
