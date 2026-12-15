# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
import json
import os

from support import HomeTestCase, ROOT, inventory


class Cli(HomeTestCase):
    def test_version(self):
        code, out, err = self.leptron("--version", check=0)
        version = (ROOT / "VERSION").read_text().strip()
        self.assertEqual(out.strip(), "leptron " + version)
        data = json.loads(self.leptron("--version", "--json", check=0)[1])
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["product"], "leptron")
        self.assertEqual(data["version"], version)
        self.assertEqual(data["interface_majors"], [1])

    def test_help_and_no_arguments(self):
        for args in (["--help"], []):
            code, out, err = self.leptron(*args, check=0)
            self.assertIn("Leptron manages Android apps", out)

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
        self.leptron("--version")
        self.leptron("--help")
        self.assertEqual(inventory(self.home), before)
        self.assertEqual(os.listdir(str(self.home)), [])
