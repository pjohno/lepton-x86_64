#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""The tool a profile records (tool_hint, history, base.json source) and the
tool messages name come from the tool's own BUNDLE.json, however the launcher
spells its paths (MT-002, separation-base.1 finding F4: the launcher passes
compat_tool/liblepton/../images/rootfs and "liblepton" was recorded).
Existing records are never rewritten. Disposable fixture tools only."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compat_tool/tools"))
import lepton_runtime as runtime  # noqa: E402

HELPER = ROOT / "compat_tool/tools/lepton_runtime.py"
spec = importlib.util.spec_from_file_location("base_preservation", ROOT / "tests/test-base-preservation.py")
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)


class ToolIdentity(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(self.cleanup)
        if not fixtures.xattrs_supported(self.work):
            self.skipTest("this filesystem has no user extended attributes")
        self.env = {"XDG_CACHE_HOME": str(self.work / "cache"), "XDG_DATA_HOME": str(self.work / "data"),
                    "HOME": str(self.work)}
        patcher = mock.patch.dict(os.environ, self.env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tool = fixtures.make_tool(self.work / "data", name="lepton_x86_64_example_1")
        (self.tool / "liblepton").mkdir()
        # The launcher's spelling (LEPTON_DIR is compat_tool/liblepton).
        self.rootfs = f"{self.tool}/liblepton/../images/rootfs"

    def cleanup(self):
        for parent, dirs, files in os.walk(self.work):
            for name in dirs + files:
                path = os.path.join(parent, name)
                if not os.path.islink(path):
                    os.chmod(path, 0o700)
        shutil.rmtree(self.work, ignore_errors=True)

    def helper(self, *args):
        return subprocess.run([sys.executable, "-B", str(HELPER), *args], capture_output=True, text=True,
                              env=dict(os.environ, **self.env), timeout=60)

    def test_launcher_paths_resolve_to_the_tool_root(self):
        paths = runtime.tool_paths(rootfs=self.rootfs)
        self.assertEqual(paths["compat_tool"], self.tool)
        meta = runtime.tool_metadata(paths["compat_tool"])
        self.assertEqual(meta["tool_id"], "lepton_x86_64_example_1")
        self.assertEqual(meta["display_name"], "Lepton lepton_x86_64_example_1")
        self.assertEqual(meta["path"], str(self.tool.parent))
        # Unnormalised compat_tool spellings give the same identity.
        self.assertEqual(runtime.tool_metadata(f"{self.tool}/liblepton/..")["tool_id"], "lepton_x86_64_example_1")

    def test_a_new_profile_records_the_real_tool(self):
        profile = self.work / "compatdata/123"
        (profile / "baked").mkdir(parents=True)
        result = self.helper("record-new", str(profile), "--rootfs", self.rootfs, "--sysbake",
                             str(self.tool / "sysbake"), "--package", "com.example")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = runtime.read_profile(profile)
        self.assertEqual(data["tool_hint"], dict(tool_id="lepton_x86_64_example_1",
                                                 display_name="Lepton lepton_x86_64_example_1"))
        self.assertEqual(data["history"][-1]["event"], "created")
        self.assertEqual(data["history"][-1]["tool"], "lepton_x86_64_example_1")
        base = json.loads((profile / "lepton-base" / data["runtime"]["base_id"] / "base.json").read_text())
        self.assertEqual(base["source"]["tool_id"], "lepton_x86_64_example_1")
        self.assertNotIn("liblepton", json.dumps(data) + json.dumps(base))

    def test_refusals_name_the_tool_with_the_identical_base(self):
        profile = self.work / "compatdata/123"
        (profile / "baked").mkdir(parents=True)
        self.assertEqual(self.helper("record-new", str(profile), "--rootfs", self.rootfs).returncode, 0)
        (profile / "baked/data").mkdir()
        data = runtime.read_profile(profile)
        shutil.rmtree(profile / "lepton-base" / data["runtime"]["base_id"])
        result = self.helper("launch-check", str(profile), "--rootfs", self.rootfs, "--prepare")
        self.assertIn("reason=base-missing", result.stdout)
        self.assertIn("(Lepton lepton_x86_64_example_1)", result.stdout)
        self.assertNotIn("liblepton", result.stdout)

    def test_existing_records_are_not_rewritten(self):
        profile = self.work / "compatdata/123"
        (profile / "baked").mkdir(parents=True)
        self.assertEqual(self.helper("record-new", str(profile), "--rootfs", self.rootfs).returncode, 0)
        (profile / "baked/data").mkdir()
        data = runtime.read_profile(profile)
        # A profile made by 4c1e28f's launcher recorded "liblepton".
        data["tool_hint"] = dict(tool_id="liblepton", display_name="liblepton")
        data["history"][-1]["tool"] = "liblepton"
        runtime.atomic_json(runtime.profile_json_path(profile), data)
        before = runtime.profile_json_path(profile).read_bytes()
        result = self.helper("launch-check", str(profile), "--rootfs", self.rootfs, "--prepare")
        self.assertIn("status=ok", result.stdout, result.stderr)
        self.assertEqual(runtime.profile_json_path(profile).read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
