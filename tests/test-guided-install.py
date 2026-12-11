#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Guided leptron install: runtime, Steam shortcut, menu entry and launch
offered after a successful install; nothing asked without a terminal; a failed
step never undoes the install; an update keeps the runtime and shortcuts."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "compat_tool/tools"
sys.path.insert(0, str(TOOLS))

import android_library as lib  # noqa: E402
import lepton_guided_install as guided  # noqa: E402
import lepton_steam  # noqa: E402


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


library_tests = load("library_tests", REPO / "tests/test-android-library.py")
PACKAGE = "org.example.guided"
TOOL_A = dict(id="lepton_a", dir="/tools/a", variant="base", version="0.5.0")
TOOL_B = dict(id="lepton_b", dir="/tools/b", variant="base", version="0.5.0")


class Args:
    def __init__(self, **values):
        self.dry_run = False
        self.no_guide = False
        for name in ("runtime", "steam_shortcut", "menu_shortcut", "launch", "shortcut_name", "userdata"):
            setattr(self, name, None)
        self.__dict__.update(values)


class FakeManager:
    def __init__(self, entries):
        self.entries = entries

    def valid_installs(self, read_only=False):
        return list(self.entries)

    def management_install(self, entries):
        return entries[0]

    def describe(self, entry):
        return entry["id"] + " (test)"

    def compat_tools_dir(self, root=None, create=False):
        return Path("/nonexistent-compat-tools")


class FakeActions:
    """Records each step; Steam shortcuts it adds become visible to the guide."""

    def __init__(self, case):
        self.case = case
        self.calls = []
        self.fail = set()

    def set_runtime(self, package, tool_id):
        self.calls.append(("runtime", tool_id))
        if "runtime" in self.fail:
            return False
        config = lib.load_app(self.case.root, package)[1]
        lib.atomic_json(self.case.root / package / "config.json",
                        dict(config, standalone_tool=dict(tool_id=tool_id, runtime_fingerprint=None)))
        return True

    def install_dispatcher(self):
        self.calls.append(("dispatcher",))
        return "dispatcher" not in self.fail

    def add_to_steam(self, package, tool_id, name, userdata):
        self.calls.append(("steam", tool_id, name, userdata))
        if "steam" in self.fail:
            return False
        self.case.shortcuts.append(dict(user=Path(userdata).name, appid=3000000001, name=name, launch_options=""))
        return True

    def use_dispatcher(self, appid, user):
        self.calls.append(("dispatch", appid, user))
        return "dispatch" not in self.fail

    def add_to_menu(self, package):
        self.calls.append(("menu", lib.load_app(self.case.root, package)[1]["name"]))
        if "menu" in self.fail:
            return False
        self.case.menu = True
        return True

    def launch_steam(self, appid):
        self.calls.append(("launch-steam", appid))
        return True

    def launch_standalone(self, package):
        self.calls.append(("launch-standalone", package))
        return "launch" not in self.fail

    def kinds(self):
        return [call[0] for call in self.calls]


class GuideCase(library_tests.LibraryCase):
    def setUp(self):
        super().setUp()
        self.shortcuts = []
        self.menu = False
        self.running = []
        self.steam_dir = self.home / "Steam"
        (self.steam_dir / "userdata/123").mkdir(parents=True)
        (self.steam_dir / "config").mkdir()
        (self.steam_dir / "config/config.vdf").write_text('"CompatToolMapping"\n{\n}\n')
        self.users = [(self.steam_dir / "userdata/123", "Player")]
        self.has_steam = True
        self.entries = [TOOL_A, TOOL_B]
        self.default_dirs = [TOOL_A["dir"]]
        self.manager = FakeManager(self.entries)
        for target, value in (
                ("lepton_steam.manage_module", lambda: self.manager),
                ("lepton_steam.steam_root", lambda required=True: self.steam_dir if self.has_steam else None),
                ("lepton_steam.steam_running", lambda: bool(self.running) and self.running.pop(0)),
                ("lepton_steam.steam_users", lambda steam: list(self.users)),
                ("lepton_steam.shortcuts_for", lambda target: iter(list(self.shortcuts))),
                ("lepton_dispatch.preferred_tools", lambda package, root: list(self.default_dirs)),
                ("lepton_dispatch.installed", lambda tools_dir: (None, None)),
                ("lepton_menu.lookup", lambda library, package: {"id": package} if self.menu else None)):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.actions = FakeActions(self)

    def add(self, label=None, version=1):
        self.install(self.apk(f"{PACKAGE}-{version}.apk", version=version, pkg=PACKAGE, label=label),
                     mode="import" if version == 1 else "update")

    def guide(self, args=None, answers=None, interactive=None):
        """Runs the guide; ANSWERS are the replies to its questions, in order.
        Without answers, any question fails the test."""
        questions, output = [], []
        replies = list(answers or [])

        unexpected = []

        def ask(question):
            # A failure raised here would be caught as a failed step: record it.
            questions.append(question)
            if answers is None or not replies:
                unexpected.append(question)
                raise EOFError  # as a closed terminal: never loop on a missing answer
            return replies.pop(0)
        interactive = answers is not None if interactive is None else interactive
        result = guided.guide(self.root, PACKAGE, args or Args(), interactive, self.actions, ask, output.append)
        self.assertEqual(unexpected, [], "asked without a terminal, or more questions than answers")
        self.assertEqual(replies, [], "questions not asked")
        return result, questions, "\n".join(output)

    def assigned(self):
        return (lib.load_app(self.root, PACKAGE)[1].get("standalone_tool") or {}).get("tool_id")


class InteractiveTests(GuideCase):
    def test_every_step_is_offered_and_the_name_is_asked_once(self):
        self.add()  # no label: the APK's name cannot be read
        # tool 1, Steam yes, name, menu yes, launch through Steam
        result, questions, output = self.guide(answers=["1", "y", "Space Game", "", "s"])
        self.assertEqual(result, 0)
        self.assertEqual(questions[0], "Tool number (1-2): ")
        self.assertIn("1. lepton_a (test)", output)
        self.assertEqual(sum("Name for its shortcuts" in q for q in questions), 1)
        self.assertEqual(self.assigned(), "lepton_a")
        self.assertEqual(self.actions.calls, [
            ("runtime", "lepton_a"), ("dispatcher",),
            ("steam", "lepton_a", "Space Game", str(self.users[0][0])),
            ("dispatch", 3000000001, "123"), ("menu", "Space Game"), ("launch-steam", 3000000001)])
        self.assertEqual(lib.load_app(self.root, PACKAGE)[1]["name"], "Space Game")
        self.assertNotIn("did not complete", output)

    def test_every_tool_is_listed_and_none_is_a_default(self):
        self.add(label="Named")
        # pick 2, Steam no, menu no, launch no
        _, questions, output = self.guide(answers=["2", "n", "n", "n"])
        self.assertEqual(self.assigned(), "lepton_b")
        self.assertIn("1. lepton_a (test)", output)
        self.assertIn("2. lepton_b (test)", output)
        self.assertNotIn("default", (output + "\n".join(questions)).lower())
        self.assertNotIn("Name for", "\n".join(questions))  # the APK had a name
        self.assertEqual(self.actions.kinds(), ["runtime"])

    def test_no_valid_number_assigns_nothing(self):
        self.add(label="Named")
        _, questions, output = self.guide(answers=["", "x", "9"])
        self.assertEqual(sum(q.startswith("Tool number") for q in questions), 3)
        self.assertIsNone(self.assigned())
        self.assertEqual(self.actions.calls, [])
        self.assertIn("none was chosen; the first launch asks again", output)

    def test_one_tool_is_assigned_without_asking(self):
        self.manager.entries = [TOOL_B]
        self.add(label="Named")
        _, questions, output = self.guide(answers=["n", "n", "n"])
        self.assertFalse(any(q.startswith("Tool number") for q in questions))
        self.assertEqual(self.assigned(), "lepton_b")
        self.assertIn("the only Lepton compatibility tool", output)

    def test_standalone_launch_without_steam_shortcut(self):
        self.add(label="Named")
        self.guide(answers=["1", "n", "n", "y"])
        self.assertEqual(self.actions.kinds(), ["runtime", "launch-standalone"])

    def test_waits_for_steam_to_exit(self):
        self.add(label="Named")
        self.running = [True, True]  # still running after the first Enter
        _, questions, _ = self.guide(answers=["1", "", "", "", "n", "n"])
        self.assertEqual(sum(q == guided.ASK_STEAM_EXIT for q in questions), 2)
        self.assertIn("steam", self.actions.kinds())

    def test_skip_while_steam_runs_is_a_reported_partial_failure(self):
        self.add(label="Named")
        self.running = [True]
        _, _, output = self.guide(answers=["1", "", "s", "y", "n"])
        self.assertNotIn("steam", self.actions.kinds())
        self.assertIn("menu", self.actions.kinds())
        self.assertIn("1 optional step(s) did not complete", output)
        self.assertIn("exit Steam, then leptron add-to-steam " + PACKAGE, output)

    def test_several_steam_accounts_are_offered(self):
        self.add(label="Named")
        (self.steam_dir / "userdata/456").mkdir()
        self.users.append((self.steam_dir / "userdata/456", "Other"))
        self.guide(answers=["1", "", "2", "n", "n"])
        self.assertIn(("steam", "lepton_a", "Named", str(self.steam_dir / "userdata/456")), self.actions.calls)


class NonInteractiveTests(GuideCase):
    def test_nothing_runs_or_is_asked_without_a_terminal_or_options(self):
        self.add()
        result, _, output = self.guide()
        self.assertIsNone(result)
        self.assertEqual((self.actions.calls, output), ([], ""))
        self.assertIsNone(self.assigned())

    def test_options_choose_every_step(self):
        self.add()
        args = Args(runtime="lepton_b", steam_shortcut=True, menu_shortcut=True, shortcut_name="Given Name",
                    launch="standalone")
        result, _, output = self.guide(args)
        self.assertEqual(result, 0)
        self.assertEqual(self.actions.kinds(),
                         ["runtime", "dispatcher", "steam", "dispatch", "menu", "launch-standalone"])
        self.assertEqual(self.actions.calls[2][1:3], ("lepton_b", "Given Name"))
        self.assertEqual(self.assigned(), "lepton_b")

    def test_only_named_steps_run(self):
        self.add(label="Named")
        self.guide(Args(menu_shortcut=True))
        self.assertEqual(self.actions.kinds(), ["menu"])

    def test_several_tools_and_no_runtime_option_assign_nothing(self):
        self.add(label="Named")
        _, _, output = self.guide(Args(menu_shortcut=True))
        self.assertIsNone(self.assigned())
        self.assertIn("several are installed; none was chosen", output)
        self.assertEqual(self.actions.kinds(), ["menu"])

    def test_default_is_not_a_tool(self):
        self.add(label="Named")
        _, _, output = self.guide(Args(runtime="default"))
        self.assertIsNone(self.assigned())
        self.assertIn("default is not installed", output)

    def test_a_new_game_without_options_gets_the_only_tool(self):
        self.manager.entries = [TOOL_A]
        self.add(label="Named")
        result = guided.guide(self.root, PACKAGE, Args(), False, self.actions, None, lambda text: None, new=True)
        self.assertEqual(result, 0)
        self.assertEqual(self.assigned(), "lepton_a")
        self.assertEqual(self.actions.kinds(), ["runtime"])

    def test_unknown_runtime_is_reported_and_other_steps_continue(self):
        self.add(label="Named")
        _, _, output = self.guide(Args(runtime="lepton_missing", menu_shortcut=True))
        self.assertIsNone(self.assigned())
        self.assertIn("Lepton compatibility tool: lepton_missing is not installed", output)
        self.assertEqual(self.actions.kinds(), ["menu"])

    def test_steam_shortcut_needs_an_account_when_there_are_several(self):
        self.add(label="Named")
        self.users.append((self.steam_dir / "userdata/456", "Other"))
        _, _, output = self.guide(Args(runtime="lepton_a", steam_shortcut=True))
        self.assertNotIn("steam", self.actions.kinds())
        self.assertIn("--userdata USERDATA_DIR", output)
        self.guide(Args(runtime="lepton_a", steam_shortcut=True, userdata=self.steam_dir / "userdata/456"))
        self.assertIn("steam", self.actions.kinds())

    def test_steam_running_skips_with_the_retry_command(self):
        self.add(label="Named")
        self.running = [True]
        _, _, output = self.guide(Args(runtime="lepton_a", steam_shortcut=True, menu_shortcut=True))
        self.assertEqual(self.actions.kinds(), ["runtime", "menu"])
        self.assertIn("Retry with: exit Steam, then leptron add-to-steam", output)

    def test_no_guide_and_dry_run_ask_nothing(self):
        self.add()
        for args in (Args(no_guide=True), Args(dry_run=True, menu_shortcut=True)):
            self.assertIsNone(self.guide(args, interactive=True)[0])
        self.assertEqual(self.actions.calls, [])


class WithoutSteamTests(GuideCase):
    def setUp(self):
        super().setUp()
        self.has_steam = False

    def test_steam_is_not_offered(self):
        self.add(label="Named")
        _, questions, output = self.guide(answers=["1", "y", "y"])
        self.assertFalse(any("Steam" in q for q in questions))
        self.assertIn("Steam shortcut: skipped; Steam is not installed.", output)
        self.assertEqual(self.actions.kinds(), ["runtime", "menu", "launch-standalone"])

    def test_requested_steam_shortcut_is_a_partial_failure(self):
        self.add(label="Named")
        result, _, output = self.guide(Args(runtime="lepton_a", steam_shortcut=True, menu_shortcut=True,
                                             launch="steam"))
        self.assertEqual(result, 0)
        self.assertEqual(self.actions.kinds(), ["runtime", "menu"])
        self.assertIn("2 optional step(s) did not complete", output)
        self.assertIn("Steam shortcut: not created; Steam is not installed. Retry with: leptron add-to-steam "
                      + PACKAGE, output)

    def test_a_steam_folder_that_was_never_set_up_is_not_offered(self):
        self.has_steam = True
        (self.steam_dir / "config/config.vdf").unlink()
        self.add(label="Named")
        _, questions, output = self.guide(answers=["1", "n", "n"])
        self.assertFalse(any("Steam" in q for q in questions))
        self.assertIn("Steam has not been set up yet", output)

    def test_unusable_steam_is_reported_not_raised(self):
        self.add(label="Named")
        with patch("lepton_steam.steam_root", side_effect=ValueError("Flatpak Steam is not supported")):
            _, _, output = self.guide(Args(steam_shortcut=True, menu_shortcut=True))
        self.assertIn("Flatpak Steam is not supported", output)
        self.assertEqual(self.actions.kinds(), ["menu"])


class PartialFailureTests(GuideCase):
    def test_failed_shortcut_keeps_the_install_and_the_other_steps(self):
        self.add(label="Named")
        self.actions.fail = {"steam"}
        result, _, output = self.guide(Args(runtime="lepton_a", steam_shortcut=True, menu_shortcut=True))
        self.assertEqual(result, 0)
        self.assertEqual(self.actions.kinds(), ["runtime", "dispatcher", "steam", "menu"])
        self.assertTrue((self.root / PACKAGE / "config.json").is_file())
        self.assertIn("Steam shortcut: not created. Retry with: leptron add-to-steam " + PACKAGE, output)

    def test_dispatcher_switch_failure_names_the_exact_retry(self):
        self.add(label="Named")
        self.actions.fail = {"dispatch"}
        _, _, output = self.guide(Args(runtime="lepton_a", steam_shortcut=True))
        self.assertIn("added with lepton_a, but could not be switched", output)
        self.assertIn("leptron shortcuts set-tool 3000000001 --tool-id lepton_leptron --userdata 123", output)

    def test_dispatcher_install_failure_keeps_the_versioned_shortcut(self):
        self.add(label="Named")
        self.actions.fail = {"dispatcher"}
        _, _, output = self.guide(Args(runtime="lepton_a", steam_shortcut=True))
        self.assertNotIn("dispatch", self.actions.kinds())
        self.assertIn("leptron dispatcher install, then leptron shortcuts set-tool", output)

    def test_an_unexpected_error_in_one_step_does_not_stop_the_rest(self):
        self.add(label="Named")
        with patch.object(self.actions, "add_to_menu", side_effect=RuntimeError("disk full")):
            result, _, output = self.guide(Args(menu_shortcut=True, launch="standalone"))
        self.assertEqual(result, 0)
        self.assertIn("Menu shortcut: disk full.", output)
        self.assertIn("launch-standalone", self.actions.kinds())

    def test_failed_launch_is_reported(self):
        self.add(label="Named")
        self.actions.fail = {"launch"}
        _, _, output = self.guide(Args(launch="standalone"))
        self.assertIn("Retry with: leptron run " + PACKAGE, output)

    def test_no_runtime_installed(self):
        self.add(label="Named")
        self.manager.entries = []
        _, _, output = self.guide(Args(runtime="lepton_a", steam_shortcut=True))
        self.assertIn("Lepton compatibility tool: none is installed", output)
        self.assertNotIn("steam", self.actions.kinds())
        # In a terminal, no launch is offered when nothing could run it.
        self.actions.calls.clear()
        _, questions, _ = self.guide(answers=[])
        self.assertEqual((questions, self.actions.calls), ([], []))


class UpdateTests(GuideCase):
    def test_update_keeps_runtime_and_shortcuts(self):
        self.add(label="Named")
        self.guide(Args(runtime="lepton_a", steam_shortcut=True, menu_shortcut=True))
        first = list(self.actions.calls)
        self.actions.calls.clear()
        self.add(label="Named", version=2)
        _, _, output = self.guide(Args(runtime="lepton_b", steam_shortcut=True, menu_shortcut=True))
        self.assertEqual(self.assigned(), "lepton_a")
        self.assertEqual(self.actions.calls, [])  # nothing reassigned, nothing duplicated
        self.assertEqual(len(self.shortcuts), 1)
        self.assertIn("--runtime lepton_b ignored", output)
        self.assertIn("already in Steam", output)
        self.assertIn("Application menu: already there", output)
        self.assertIn(("runtime", "lepton_a"), first)

    def test_a_second_guided_run_asks_only_about_launching(self):
        self.add(label="Named")
        self.guide(Args(runtime="lepton_b", steam_shortcut=True, menu_shortcut=True))
        self.actions.calls.clear()
        _, questions, _ = self.guide(answers=[""])
        self.assertEqual(len(questions), 1)
        self.assertIn("Launch now?", questions[0])
        self.assertEqual(self.actions.calls, [])

    def test_existing_app_data_decides_the_runtime(self):
        self.add(label="Named")
        with patch("lepton_standalone.pinned",
                   lambda folder, preferred=(): (TOOL_B, None) if folder.name == PACKAGE else (None, None)):
            _, _, output = self.guide(Args(runtime="lepton_a"))
        self.assertEqual(self.assigned(), "lepton_b")
        self.assertIn("existing app data", output)

    def test_unrunnable_app_data_is_reported_and_nothing_assigned(self):
        self.add(label="Named")
        with patch("lepton_standalone.pinned", lambda folder, preferred=(): (None, "No installed tool has it")):
            _, _, output = self.guide(Args(runtime="lepton_a"))
        self.assertIsNone(self.assigned())
        self.assertIn("No installed tool has it", output)


class RealCommandTests(library_tests.LibraryCase):
    """The guide driving the real commands (config tool set, add-to-steam
    through lepton-add-game, dispatcher install, shortcuts set-tool) against a
    disposable Steam with two accounts and one fake registered tool."""

    def setUp(self):
        super().setUp()
        import json
        self.steam, install = self.home / "Steam", self.home / "tool"
        for name in ("compat_tool/tools/lepton-gamescope-bridge", "compat_tool/lepton-x86_64-entry",
                     "compat_tool/lepton", "compat_tool/liblepton/liblepton.sh", "compat_tool/tools/leptron",
                     "compat_tool/tools/lepton-add-game", "compat_tool/images/rootfs/system/build.prop",
                     "compat_tool/images/rootfs/vendor/build.prop",
                     "compat_tool/images/rootfs/system/framework/services.jar",
                     "compat_tool/sysbake/system/packages.xml"):
            (install / name).parent.mkdir(parents=True, exist_ok=True)
            (install / name).touch()
        (install / "BUNDLE.json").write_text(json.dumps(dict(tool_id="lepton_test", gapps=False)))
        # A self-contained (v0.5.0) tool: Steam launch options name no installation.
        (install / "compat_tool/toolmanifest.vdf").write_text(
            '"manifest"\n{\n  "commandline" "/lepton-x86_64-entry %verb%"\n}\n')
        (self.steam / "compatibilitytools.d").mkdir(parents=True)
        (self.steam / "compatibilitytools.d/lepton_test.vdf").write_text(
            f'"compatibilitytools" {{ "compat_tools" {{ "lepton_test" {{ "install_path" "{install}/compat_tool" }} }} }}')
        (self.steam / "config").mkdir()
        (self.steam / "config/config.vdf").write_text('"CompatToolMapping"\n{\n}\n')
        for user in ("123", "456"):
            (self.steam / "userdata" / user / "config").mkdir(parents=True)
        (self.home / "config/lepton-x86_64").mkdir(parents=True, exist_ok=True)
        (self.home / "config/lepton-x86_64/default.env").write_text(
            f"LEPTON_X86_TOOL_ID=lepton_test\nLEPTON_X86_INSTALL_DIR={install}\n")

    def leptron(self, *args):
        env = dict(os.environ, LEPTON_STEAM_ROOT=str(self.steam))
        return subprocess.run([sys.executable, str(TOOLS / "leptron"), *args], text=True, capture_output=True,
                              stdin=subprocess.DEVNULL, env=env, timeout=120)

    def test_steam_shortcut_through_the_dispatcher(self):
        apk = self.apk("real.apk", pkg=PACKAGE)  # no label: --name gives it
        user = self.steam / "userdata/456"
        result = self.leptron("install", str(apk), "--runtime", "lepton_test", "--steam-shortcut",
                              "--userdata", str(user), "--name", "Real Game")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("did not complete", result.stdout, result.stdout + result.stderr)
        self.assertIn("Lepton compatibility tool: lepton_test (chosen).", result.stdout)
        self.assertIn("running through the Leptron dispatcher", result.stdout)
        config = lib.load_app(lib.library(), PACKAGE)[1]
        self.assertEqual((config["name"], config["standalone_tool"]["tool_id"]), ("Real Game", "lepton_test"))
        with patch.dict(os.environ, {"LEPTON_STEAM_ROOT": str(self.steam)}):
            shortcuts = list(lepton_steam.shortcuts_for(lib.load_app(lib.library(), PACKAGE)[2]))
            mappings, _ = lepton_steam.compatibility_assignments(self.steam)
        self.assertEqual([(s["user"], s["name"]) for s in shortcuts], [("456", "Real Game")])
        self.assertEqual([m["tool"] for m in mappings if m["appid"] == shortcuts[0]["appid"]], ["lepton_leptron"])
        import lepton_dispatch
        self.assertIsNotNone(lepton_dispatch.installed(self.steam / "compatibilitytools.d")[0])
        self.assertFalse((self.steam / "userdata/123/config/shortcuts.vdf").exists())
        # Again, as for a reinstall: nothing duplicated, the runtime kept.
        again = self.leptron("install", str(apk), "--runtime", "lepton_other", "--steam-shortcut",
                             "--userdata", str(user))
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("already in Steam", again.stdout)
        with patch.dict(os.environ, {"LEPTON_STEAM_ROOT": str(self.steam)}):
            self.assertEqual(len(list(lepton_steam.shortcuts_for(lib.load_app(lib.library(), PACKAGE)[2]))), 1)
        self.assertEqual(lib.load_app(lib.library(), PACKAGE)[1]["standalone_tool"]["tool_id"], "lepton_test")

    def second_tool(self):
        import json
        import shutil
        other = self.home / "tool2"
        shutil.copytree(self.home / "tool", other)
        (other / "BUNDLE.json").write_text(json.dumps(dict(tool_id="lepton_test2", gapps=False)))
        (self.steam / "compatibilitytools.d/lepton_test2.vdf").write_text(
            f'"compatibilitytools" {{ "compat_tools" {{ "lepton_test2" {{ "install_path" "{other}/compat_tool" }} }} }}')

    def test_without_a_terminal_one_tool_is_assigned(self):
        result = self.leptron("install", str(self.apk("real.apk", pkg=PACKAGE, label="Solo")))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Lepton compatibility tool: lepton_test (the only Lepton compatibility tool).", result.stdout)
        self.assertEqual(lib.load_app(lib.library(), PACKAGE)[1]["standalone_tool"]["tool_id"], "lepton_test")

    def test_without_a_terminal_several_tools_need_runtime(self):
        self.second_tool()
        apk = self.apk("real.apk", pkg=PACKAGE, label="Pick")
        refused = self.leptron("install", str(apk))
        self.assertNotEqual(refused.returncode, 0, refused.stdout)
        self.assertIn("--runtime TOOL_ID", refused.stderr + refused.stdout)
        self.assertFalse((lib.library() / PACKAGE).exists())  # nothing was installed
        chosen = self.leptron("install", str(apk), "--runtime", "lepton_test2")
        self.assertEqual(chosen.returncode, 0, chosen.stderr)
        self.assertEqual(lib.load_app(lib.library(), PACKAGE)[1]["standalone_tool"]["tool_id"], "lepton_test2")

    def test_a_missing_menu_dispatcher_is_a_reported_partial_failure(self):
        result = self.leptron("install", str(self.apk("real.apk", pkg=PACKAGE, label="Menu Game")),
                              "--runtime", "lepton_test", "--menu-shortcut")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Application menu: not added. Retry with: leptron add-to-menu " + PACKAGE, result.stdout)
        self.assertIn("Lepton compatibility tool: lepton_test (chosen).", result.stdout)


class CommandLineTests(library_tests.LibraryCase):
    """The leptron command itself, without a terminal and without Steam."""

    def leptron(self, *args):
        env = dict(os.environ, LEPTON_STEAM_ROOT=str(self.home / "no-steam"))
        return subprocess.run([sys.executable, str(TOOLS / "leptron"), *args], text=True, capture_output=True,
                              stdin=subprocess.DEVNULL, env=env, timeout=120)

    def test_install_without_a_terminal_is_unchanged(self):
        result = self.leptron("install", str(self.apk("plain.apk", pkg=PACKAGE, label="Plain")))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Next: leptron add-to-steam " + PACKAGE, result.stdout)
        self.assertNotIn("?", result.stdout)

    def test_failed_optional_steps_do_not_fail_the_install(self):
        result = self.leptron("install", str(self.apk("plain.apk", pkg=PACKAGE, label="Plain")),
                              "--steam-shortcut")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("did not complete", result.stdout)
        self.assertTrue((lib.library() / PACKAGE / "config.json").is_file())
        self.assertNotIn("Next: leptron add-to-steam", result.stdout)

    def test_update_without_options_asks_nothing(self):
        apk = self.apk("plain.apk", pkg=PACKAGE, label="Plain")
        self.assertEqual(self.leptron("install", str(apk)).returncode, 0)
        newer = self.apk("newer.apk", pkg=PACKAGE, label="Plain", version=2)
        result = self.leptron("update", str(newer))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Steam shortcut", result.stdout)
        self.assertNotIn("?", result.stdout)

    def test_reinstalling_the_same_apk_runs_only_named_steps(self):
        apk = self.apk("plain.apk", pkg=PACKAGE, label="Plain")
        self.assertEqual(self.leptron("install", str(apk)).returncode, 0)
        result = self.leptron("install", str(apk), "--steam-shortcut")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already installed", result.stdout)
        self.assertIn("Steam shortcut: not created", result.stdout)

    def test_options_are_documented(self):
        result = self.leptron("install", "--help")
        for option in ("--runtime", "--steam-shortcut", "--no-steam-shortcut", "--menu-shortcut", "--launch",
                       "--no-guide", "--name"):
            self.assertIn(option, result.stdout)


if __name__ == "__main__":
    unittest.main()
