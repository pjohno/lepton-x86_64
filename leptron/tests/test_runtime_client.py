# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""The lepton-runtime client against a fake tool: the interface contract.

The fake answers with output captured from a real Lepton tool
(fixtures/interface/), or with deliberately broken output.
"""
import copy
import json
import os
from pathlib import Path
import shutil
import signal
import time

from support import HomeTestCase, ROOT

from leptron import runtime

FIXTURES = ROOT / "tests/fixtures/interface"
FAKE = ROOT / "tests/fake-runtime/lepton-runtime"


def captured(name):
    with open(str(FIXTURES / (name + ".json"))) as handle:
        return json.load(handle)


def running(pid):
    """Whether PID still runs. A killed process whose parent has gone stays
    a zombie until a subreaper (such as a test runner) collects it: it has
    stopped, but signal 0 still reaches it."""
    try:
        with open("/proc/{}/stat".format(pid)) as handle:
            state = handle.read().rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return False
    return state not in ("Z", "X")


DESCRIBE = captured("describe")["stdout"]
VERIFY = captured("verify")["stdout"]


class FakeTool(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.tool = self.work / "lepton_x86_64_fake"
        self.tool.mkdir()
        shutil.copy2(str(FAKE), str(self.tool / "lepton-runtime"))
        self.behave(describe={"json": DESCRIBE}, verify={"json": VERIFY})

    def behave(self, **commands):
        (self.tool / "behaviour.json").write_text(json.dumps(commands))

    def calls(self):
        path = self.tool / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def describe_with(self, **changes):
        data = copy.deepcopy(DESCRIBE)
        data.update(changes)
        return data


class Contract(FakeTool):
    def test_captured_fixtures_are_interface_1(self):
        self.assertEqual(captured("describe")["captured"]["exit_code"], 0)
        self.assertEqual(DESCRIBE["interface"]["major"], 1)
        self.assertIn("verify", DESCRIBE["capabilities"])

    def test_describe_ok(self):
        result = runtime.describe(self.tool)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["source"], "runtime")
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["result"]["tool_id"], DESCRIBE["tool_id"])
        self.assertEqual(self.calls(), [["--json", "describe"]])

    def test_verify_describes_first(self):
        result = runtime.verify(self.tool)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.calls(), [["--json", "describe"], ["--json", "verify"]])

    def test_unknown_fields_are_ignored_and_optional_ones_may_be_missing(self):
        data = self.describe_with(future_field={"x": 1})
        for optional in ("android", "variant", "translator", "steam_registered"):
            data.pop(optional)
        self.behave(describe={"json": data})
        self.assertEqual(runtime.describe(self.tool)["status"], "ok")

    def test_unsupported_major_is_refused_before_anything_else(self):
        self.behave(describe={"json": self.describe_with(interface={"major": 2, "minor": 0})},
                    verify={"json": VERIFY})
        result = runtime.verify(self.tool)
        self.assertEqual((result["status"], result["reason"], result["source"]),
                         ("refused", "unsupported-interface", "leptron"))
        self.assertEqual(self.calls(), [["--json", "describe"]])

    def test_newer_minor_is_accepted(self):
        self.behave(describe={"json": self.describe_with(interface={"major": 1, "minor": 7})})
        self.assertEqual(runtime.describe(self.tool)["status"], "ok")

    def test_missing_interface_or_capabilities_is_an_error(self):
        for bad in ({"interface": None}, {"interface": {"major": "1"}}, {"interface": {"major": True}},
                    {"capabilities": "verify"}, {"capabilities": [1]}):
            self.behave(describe={"json": self.describe_with(**bad)})
            result = runtime.describe(self.tool)
            self.assertEqual((result["status"], result["reason"]), ("error", "malformed-output"), bad)

    def test_missing_capability_is_refused(self):
        data = self.describe_with(capabilities=["describe"])
        self.behave(describe={"json": data}, verify={"json": VERIFY})
        result = runtime.verify(self.tool)
        self.assertEqual((result["status"], result["reason"]), ("refused", "unsupported-capability"))
        self.assertEqual(len(self.calls()), 1)

    def test_runtime_refusals_keep_their_reason(self):
        refusal = {"status": "refused", "reason": "modified", "message": "installed files differ"}
        self.behave(describe={"json": DESCRIBE}, verify={"json": refusal, "exit": 3})
        result = runtime.verify(self.tool)
        self.assertEqual((result["status"], result["reason"], result["source"], result["exit_code"]),
                         ("refused", "modified", "runtime", 3))
        self.assertEqual(result["message"], "installed files differ")

    def test_every_exit_code(self):
        expected = {
            1: ("error", None, {"status": "error", "message": "I/O"}),
            2: ("error", "usage", {"status": "refused", "reason": "usage", "message": "bad"}),
            3: ("refused", "tool", {"status": "refused", "reason": "tool", "message": "unreadable"}),
            4: ("busy", "busy", {"status": "refused", "reason": "busy", "message": "in use"}),
            5: ("confirmation-required", "confirmation-required", {"status": "confirmation-required"}),
        }
        for code, (status, reason, data) in expected.items():
            self.behave(describe={"json": data, "exit": code})
            result = runtime.describe(self.tool)
            self.assertEqual((result["status"], result["reason"], result["exit_code"]), (status, reason, code), code)

    def test_unknown_exit_code_and_death_by_signal(self):
        self.behave(describe={"json": DESCRIBE, "exit": 42})
        self.assertEqual(runtime.describe(self.tool)["reason"], "exit-42")
        self.behave(describe={"stdout": "", "signal": signal.SIGKILL})
        result = runtime.describe(self.tool)
        self.assertEqual((result["status"], result["reason"]), ("error", "malformed-output"))
        self.assertEqual(result["exit_code"], -signal.SIGKILL)

    def test_new_status_with_exit_0(self):
        self.behave(describe={"json": {"status": "new"}})
        self.assertEqual(runtime.call(self.tool, ["describe"], 30)["status"], "new")

    def test_refusal_with_exit_0_is_inconsistent(self):
        self.behave(describe={"json": {"status": "refused", "reason": "tool"}})
        self.assertEqual(runtime.describe(self.tool)["reason"], "inconsistent")

    def test_broken_output(self):
        for stdout in ("", "   \n", "not json", '{"status": "ok"', '{"status": "ok"}\n{"status": "ok"}',
                       '["ok"]', '"ok"', '{"status": "ok"} trailing'):
            self.behave(describe={"stdout": stdout})
            result = runtime.describe(self.tool)
            self.assertEqual((result["status"], result["reason"]), ("error", "malformed-output"), stdout)

    def test_stderr_progress_does_not_disturb_and_is_kept_on_failure(self):
        self.behave(describe={"json": DESCRIBE, "stderr": "Computing the identity...\n"})
        self.assertEqual(runtime.describe(self.tool)["status"], "ok")
        self.behave(describe={"stdout": "garbage", "stderr": "Traceback: boom\n", "exit": 1})
        self.assertIn("Traceback: boom", runtime.describe(self.tool)["message"])

    def test_timeout_stops_the_whole_process_group(self):
        self.behave(describe={"json": DESCRIBE, "sleep": 60, "child": True})
        started = time.monotonic()
        result = runtime.describe(self.tool, timeout=1)
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual((result["status"], result["reason"]), ("error", "timeout"))
        pid = int((self.tool / "child.pid").read_text())
        for _ in range(50):
            if not running(pid):
                break
            time.sleep(0.1)
        else:
            self.fail("the tool's child process survived the timeout")

    def test_no_stdin(self):
        self.behave(describe={"json": DESCRIBE, "read_stdin": True})
        # The fake reads stdin to its end: an inherited terminal or pipe would
        # block it, the client's /dev/null ends at once.
        self.assertEqual(runtime.describe(self.tool, timeout=30)["status"], "ok")


class ToolFolder(FakeTool):
    def test_missing_folder_and_not_a_folder(self):
        self.assertEqual(runtime.describe(self.work / "nothing")["reason"], "not-found")
        (self.work / "file").write_text("")
        self.assertEqual(runtime.describe(self.work / "file")["reason"], "not-a-tool")

    def test_folder_without_interface(self):
        (self.tool / "lepton-runtime").unlink()
        result = runtime.describe(self.tool)
        self.assertEqual((result["status"], result["reason"], result["source"]), ("refused", "no-interface", "leptron"))

    def test_entry_must_be_a_regular_executable_file(self):
        entry = self.tool / "lepton-runtime"
        entry.rename(self.tool / "real-entry")
        entry.symlink_to("real-entry")
        self.assertEqual(runtime.describe(self.tool)["reason"], "entry-not-regular")
        entry.unlink()
        entry.mkdir()
        self.assertEqual(runtime.describe(self.tool)["reason"], "entry-not-regular")
        entry.rmdir()
        (self.tool / "real-entry").rename(entry)
        entry.chmod(0o644)
        self.assertEqual(runtime.describe(self.tool)["reason"], "entry-not-executable")

    def test_symlinked_tool_folder_is_followed(self):
        link = self.work / "tool-link"
        link.symlink_to(self.tool)
        self.assertEqual(runtime.describe(link)["status"], "ok")


class Command(FakeTool):
    def test_describe_text_and_json(self):
        code, out, err = self.leptron("runtime", "describe", self.tool, check=0)
        self.assertIn(DESCRIBE["display_name"], out)
        self.assertIn("Interface:   1.0", out)
        data = self.leptron_json("runtime", "describe", self.tool, "--json")
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["result"]["tool_id"], DESCRIBE["tool_id"])

    def test_verify_text(self):
        code, out, err = self.leptron("runtime", "verify", self.tool, check=0)
        self.assertIn("canonical installation", out)

    def test_refusal_exits_3_with_reason(self):
        self.behave(describe={"json": DESCRIBE},
                    verify={"json": {"status": "refused", "reason": "modified", "message": "differs"}, "exit": 3})
        code, out, err = self.leptron("runtime", "verify", self.tool)
        self.assertEqual(code, 3)
        self.assertIn("Refused (modified): differs", err)
        data = self.leptron_json("--json", "runtime", "verify", self.tool, check=3)
        self.assertEqual(data["reason"], "modified")

    def test_error_exits_1(self):
        self.behave(describe={"stdout": "garbage"})
        code, out, err = self.leptron("runtime", "describe", self.tool)
        self.assertEqual(code, 1)
        self.assertIn("malformed-output", err)

    def test_usage(self):
        self.assertEqual(self.leptron("runtime")[0], 2)
        self.assertEqual(self.leptron("runtime", "describe")[0], 2)
        self.assertEqual(self.leptron("runtime", "launch", self.tool)[0], 2)

    def test_describe_writes_nothing_in_home(self):
        before = sorted(os.listdir(str(self.home)))
        self.leptron("runtime", "describe", self.tool, check=0)
        self.assertEqual(sorted(os.listdir(str(self.home))), before)
