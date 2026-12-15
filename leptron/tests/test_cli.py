# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
import json
import os

from support import HomeTestCase, ROOT, inventory


class Cli(HomeTestCase):
    def test_version(self):
        version = (ROOT / "VERSION").read_text().strip()
        for args in (["--version"], ["version"]):
            code, out, err = self.leptron(*args, check=0)
            self.assertEqual(out, "Leptron {} (Lepton Runtime interface 1)\n".format(version))
        for args in (["--version", "--json"], ["version", "--json"], ["--json", "version"]):
            data = json.loads(self.leptron(*args, check=0)[1])
            self.assertEqual(data["status"], "ok")
            self.assertEqual(data["product"], "leptron")
            self.assertEqual(data["version"], version)
            self.assertEqual(data["interface_majors"], [1])

    def test_help_and_no_arguments(self):
        for args in (["--help"], [], ["help"]):
            code, out, err = self.leptron(*args, check=0)
            self.assertIn("Leptron manages Android apps for Lepton Runtimes", out)

    def test_help_for_a_command(self):
        self.assertEqual(self.leptron("help", "runtime", check=0)[1], self.leptron("runtime", "--help", check=0)[1])
        code, out, err = self.leptron("help", "runtime", "check", check=0)
        self.assertIn("complete and unchanged", out)
        self.assertEqual(out, self.leptron("runtime", "check", "--help", check=0)[1])
        code, out, err = self.leptron("help", "nothing")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("no help for 'nothing'", err)

    def test_usage_errors_exit_2(self):
        code, out, err = self.leptron("no-such-command")
        self.assertEqual(code, 2)
        self.assertIn("leptron:", err)
        self.assertEqual(out, "")

    def test_runs_isolated_from_python_variables(self):
        # A planted module on PYTHONPATH must not be imported.
        planted = self.work / "planted"
        (planted / "leptron").mkdir(parents=True)
        (planted / "leptron" / "__init__.py").write_text("raise SystemExit('planted module imported')\n")
        env = dict(self.env, PYTHONPATH=str(planted), PYTHONSTARTUP=str(planted / "x.py"))
        self.leptron("--version", env=env, check=0)

    def test_version_and_help_write_nothing(self):
        before = inventory(self.home)
        for args in (["--version"], ["version"], ["--help"], ["help"], ["help", "runtime"]):
            self.leptron(*args)
        self.assertEqual(inventory(self.home), before)
        self.assertEqual(os.listdir(str(self.home)), [])
