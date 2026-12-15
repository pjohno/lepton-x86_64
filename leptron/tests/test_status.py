# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
import json
import os
from pathlib import Path
from unittest import mock

from support import HomeTestCase, ROOT, inventory

from leptron import installation, paths


class Paths(HomeTestCase):
    def test_defaults_follow_home(self):
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}, clear=True):
            self.assertEqual(paths.config_dir(), self.home / ".config/leptron")
            self.assertEqual(paths.data_dir(), self.home / ".local/share/leptron")
            self.assertEqual(paths.state_dir(), self.home / ".local/state/leptron")
            self.assertEqual(paths.cache_dir(), self.home / ".cache/leptron")
            self.assertIsNone(paths.runtime_dir())
            self.assertEqual(paths.command_path(), self.home / ".local/bin/leptron")
            self.assertEqual(paths.current_link(), self.home / ".local/share/leptron/current")

    def test_xdg_variables_are_used_when_absolute(self):
        env = {"HOME": str(self.home), "XDG_CONFIG_HOME": "/x/config", "XDG_DATA_HOME": "/x/data",
               "XDG_STATE_HOME": "/x/state", "XDG_CACHE_HOME": "/x/cache", "XDG_RUNTIME_DIR": "/run/x"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual([str(p) for _, p in paths.folders()],
                             ["/x/config/leptron", "/x/data/leptron", "/x/state/leptron", "/x/cache/leptron",
                              "/run/x/leptron"])
            # The command link is not an XDG location.
            self.assertEqual(paths.command_path(), self.home / ".local/bin/leptron")

    def test_relative_xdg_values_are_ignored(self):
        env = {"HOME": str(self.home), "XDG_DATA_HOME": "relative", "XDG_RUNTIME_DIR": "run"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(paths.data_dir(), self.home / ".local/share/leptron")
            self.assertIsNone(paths.runtime_dir())


class CommandState(HomeTestCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, {"HOME": str(self.home), "PATH": "/usr/bin"}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.bin = self.home / ".local/bin"
        self.bin.mkdir(parents=True)
        self.command = self.bin / "leptron"

    def state(self):
        return installation.command_state()

    def make_tool(self, name="lepton_x86_64_tool"):
        tool = self.home / ".local/share" / name
        (tool / "compat_tool/tools").mkdir(parents=True)
        (tool / "lepton-runtime").write_text("#!/bin/sh\n")
        (tool / "compat_tool/toolmanifest.vdf").write_text("")
        target = tool / "compat_tool/tools/leptron"
        target.write_text("#!/bin/sh\n")
        return tool, target

    def test_absent(self):
        self.assertEqual(self.state()["state"], "absent")
        self.assertFalse(self.state()["on_path"])

    def test_own_link(self):
        program = paths.versions_dir() / "0.1.0" / "bin"
        program.mkdir(parents=True)
        (program / "leptron").write_text("")
        paths.current_link().symlink_to("versions/0.1.0")
        self.command.symlink_to("../share/leptron/current/bin/leptron")
        self.assertEqual(self.state()["state"], "leptron")

    def test_lepton_tool_link_names_the_tool_root(self):
        tool, target = self.make_tool()
        self.command.symlink_to(target)
        state = self.state()
        self.assertEqual(state["state"], "lepton-runtime")
        self.assertEqual(state["tool"], str(tool))

    def test_older_tool_without_interface_is_recognised_by_its_manifest(self):
        tool, target = self.make_tool()
        (tool / "lepton-runtime").unlink()
        self.command.symlink_to(target)
        self.assertEqual(self.state()["state"], "lepton-runtime")
        self.assertEqual(self.state()["tool"], str(tool / "compat_tool"))

    def test_dangling_other_link_and_other_file(self):
        self.command.symlink_to(self.home / "removed-tool/leptron")
        self.assertEqual(self.state()["state"], "dangling")
        self.command.unlink()
        own_leftover = paths.data_dir() / "current/bin/leptron"
        self.command.symlink_to(own_leftover)
        self.assertEqual(self.state()["state"], "dangling")
        self.command.unlink()
        other = self.home / "other-program"
        other.write_text("")
        self.command.symlink_to(other)
        self.assertEqual(self.state()["state"], "other-link")
        self.command.unlink()
        self.command.write_text("#!/bin/sh\n")
        self.assertEqual(self.state()["state"], "other-file")

    def test_on_path(self):
        with mock.patch.dict(os.environ, {"PATH": "/usr/bin:" + str(self.bin)}):
            self.assertTrue(self.state()["on_path"])


class Status(HomeTestCase):
    def test_source_tree_status_reads_and_writes_nothing(self):
        before = inventory(self.home)
        data = self.leptron_json("status", "--json")
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["program"]["mode"], "source")
        self.assertEqual(data["program"]["program"], str(ROOT.resolve()))
        self.assertFalse(data["program"]["active"])
        self.assertEqual(data["command"]["state"], "absent")
        self.assertEqual([f["role"] for f in data["folders"]], ["config", "data", "state", "cache"])
        self.assertFalse(any(f["exists"] for f in data["folders"]))
        self.assertEqual(data["runtimes"]["steam"]["state"], "absent")
        self.assertEqual(data["runtimes"]["runtimes"], [])
        self.assertEqual(data["runtimes"]["counts"], {"ready": 0, "older": 0, "unread": 0, "attention": 0})
        self.assertEqual(inventory(self.home), before)

    def test_json_before_or_after_the_command(self):
        self.assertEqual(self.leptron_json("--json", "status")["status"], "ok")
        self.assertEqual(self.leptron_json("status", "--json")["status"], "ok")

    def test_text_names_the_folders_and_the_runtime_note(self):
        code, out, err = self.leptron("status", check=0)
        self.assertIn("source tree", out)
        self.assertIn(str(self.home / ".config/leptron"), out)
        self.assertIn("(not created yet)", out)
        self.assertIn("  Steam:    not found", out)
        self.assertIn("  Runtimes: 0 Lepton Runtimes", out)

    def test_xdg_runtime_dir_is_reported_not_created(self):
        runtime = self.work / "run"
        runtime.mkdir(mode=0o700)
        env = dict(self.env, XDG_RUNTIME_DIR=str(runtime))
        data = self.leptron_json("status", "--json", env=env)
        self.assertEqual(data["folders"][-1], {"role": "runtime", "path": str(runtime / "leptron"), "exists": False})
        self.assertEqual(os.listdir(str(runtime)), [])
