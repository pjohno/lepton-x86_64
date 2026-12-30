#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""TOOL_ROOT/lepton-runtime, the stable interface of one Lepton tool (Phase
2b, R1): versioned JSON results, stable reason codes, meaningful exit codes
(0 ok, 1 error, 2 usage, 3 refused, 4 busy, 5 confirmation required),
read-only assessment, confirmed reset, base recovery and removal, and
launches whose options are arguments, not Leptron's environment variables.
Runs a copy of the real interface inside a disposable fixture tool, whose
entry point only records how it was started; nothing reads Leptron's
settings, and real installations are never touched."""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "compat_tool/tools"
sys.path.insert(0, str(TOOLS))
import lepton_runtime as runtime  # noqa: E402

spec = importlib.util.spec_from_file_location("base_preservation", ROOT / "tests/test-base-preservation.py")
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)

PACKAGE = "com.example.game"
RECORDER = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["RECORD"], "w") as out:
    json.dump(dict(argv=sys.argv[1:], cwd=os.getcwd(), env=dict(os.environ)), out)
"""
OK, ERROR, USAGE, REFUSED, BUSY, CONFIRM = 0, 1, 2, 3, 4, 5


def install(tool, work):
    """Give the fixture tool the real interface and runtime modules and a
    launcher that records its arguments and environment."""
    destination = tool / "tools"
    destination.mkdir()
    for source in TOOLS.iterdir():
        if source.is_file() and (source.suffix == ".py" or source.name == "android-library-runtime"):
            shutil.copy2(source, destination / source.name)
    entry = tool / "lepton-x86_64-entry"
    entry.write_text(RECORDER)
    entry.chmod(0o755)
    podman = work / "podman"
    podman.write_text("#!/bin/sh\nif [ \"$1\" = unshare ]; then shift; exec \"$@\"; fi\necho '[]'\n")
    podman.chmod(0o755)
    return podman


class Interface(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(self.cleanup)
        if not fixtures.xattrs_supported(self.work):
            self.skipTest("this filesystem has no user extended attributes")
        self.tool = fixtures.make_tool(self.work / "data/lepton", name="lepton_x86_64_interface_1")
        podman = install(self.tool, self.work)
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("LEPTON_", "STEAM_", "SteamAppId"))}
        self.env.update(XDG_CACHE_HOME=str(self.work / "cache"), XDG_DATA_HOME=str(self.work / "data"),
                        XDG_CONFIG_HOME=str(self.work / "config"), HOME=str(self.work),
                        LEPTON_PODMAN=str(podman), RECORD=str(self.work / "record.json"))
        patcher = mock.patch.dict(os.environ, self.env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.ident = runtime.identity(self.tool)

    def cleanup(self):
        for parent, dirs, files in os.walk(self.work):
            for name in dirs + files:
                path = os.path.join(parent, name)
                if not os.path.islink(path):
                    os.chmod(path, 0o700)
        shutil.rmtree(self.work, ignore_errors=True)

    def run_interface(self, *args, json_output=True, tool=None, env=None):
        program = (tool or self.tool) / "tools/lepton_interface.py"
        result = subprocess.run([sys.executable, "-B", "-E", str(program), *(["--json"] if json_output else []),
                                 *args], capture_output=True, text=True, env=dict(self.env, **(env or {})),
                                timeout=60)
        data = None
        if json_output and result.stdout.strip():
            data = json.loads(result.stdout)
        return result.returncode, data, result

    def managed(self, layout):
        import runpy
        steam = self.work / ".local/share/Steam"
        tools = steam / "compatibilitytools.d"
        if layout != "offline":
            for name in ("config", "steamapps", "userdata", "compatibilitytools.d"):
                (steam / name).mkdir(parents=True)
            (steam / "config/config.vdf").write_text('"InstallConfigStore" {}')
        parent = tools if layout == "steam" else self.work / "data/lepton/compatibilitytools.d"
        parent.mkdir(exist_ok=True)
        root = parent / self.tool.parent.name
        self.tool.parent.rename(root)
        self.tool = root / "compat_tool"
        self.env["PATH"] = str(self.work) + os.pathsep + os.environ["PATH"]
        self.env["XDG_RUNTIME_DIR"] = str(self.work)
        self.env["LEPTON_PROC_ROOT"] = str(self.work / "proc")
        (self.work / "proc").mkdir()
        for name in ("lepton-manage-installs", "lepton-register-tool"):
            shutil.copy2(TOOLS / name, self.tool / "tools" / name)
        (self.tool / "lepton").touch()
        (self.tool / "liblepton").mkdir()
        (self.tool / "toolmanifest.vdf").write_text("/lepton-x86_64-entry %verb%")
        meta = json.loads((root / "BUNDLE.json").read_text())
        meta.update(bundle_id="v0.5.0", install_directory=root.name)
        (root / "BUNDLE.json").write_text(json.dumps(meta))
        register = runpy.run_path(str(TOOLS / "lepton-register-tool"))
        register["prepare_layout"](root, True)
        if layout != "offline":
            register["register"](root, execute=True)
        runtime.seal(self.tool, expect_image=self.ident["image_id"], expect_base=self.ident["base_id"])
        return root, steam

    def removal(self, *args, code=0):
        rc, data, result = self.run_interface("runtime-dependencies", "--remove", *args)
        self.assertEqual(rc, code, (data, result.stderr))
        return data

    def test_checked_removal(self):
        root, steam = self.managed("standalone")
        vdf = steam / "compatibilitytools.d" / (root.name + ".vdf")
        preview = self.removal()
        self.assertEqual(preview["plan"]["blockers"], [])
        self.assertEqual(preview["plan"]["registration"], str(vdf))
        self.removal("--yes", code=5)
        self.removal("--yes", "--expect", "0" * 64, code=3)
        self.assertTrue(root.exists() and vdf.exists())
        self.removal("--yes", "--expect", preview["digest"])
        self.assertFalse(root.exists() or vdf.exists())

    def test_removal_deletes_the_old_installers_settings_file(self):
        root, steam = self.managed("standalone")
        config = self.work / "config/lepton-x86_64"
        config.mkdir(parents=True)
        settings = config / (root.name + ".env")
        settings.write_text(f"LEPTON_X86_TOOL_ID={root.name}\nLEPTON_X86_INSTALL_DIR={root}\n")
        other = config / "lepton_other.env"
        other.write_text(f"LEPTON_X86_TOOL_ID=lepton_other\nLEPTON_X86_INSTALL_DIR={self.work}/missing\n")
        preview = self.removal()
        self.assertEqual(preview["plan"]["blockers"], [])
        settings.write_text(settings.read_text() + "LEPTON_X86_GAPPS=false\n")
        self.removal("--yes", "--expect", preview["digest"], code=3)
        self.assertTrue(root.exists() and settings.exists())
        self.removal("--yes", "--expect", self.removal()["digest"])
        self.assertFalse(root.exists() or settings.exists())
        self.assertTrue(other.exists(), "only the removed Runtime's settings go")

    def test_checked_removal_steam(self):
        root, steam = self.managed("steam")
        config = steam / "config/config.vdf"
        preview = self.removal()
        config.write_text('"CompatToolMapping" { "42" { "name" "' + root.name + '" } }')
        self.removal("--yes", "--expect", preview["digest"], code=3)
        self.assertTrue(root.exists())
        config.write_text('"CompatToolMapping" { "42" { "name" "other" } }')
        original = config.read_bytes()
        self.removal("--yes", "--expect", self.removal()["digest"])
        self.assertFalse(root.exists())
        self.assertEqual(config.read_bytes(), original)

    def test_checked_removal_rejects_renamed_copy(self):
        root, _ = self.managed("offline")
        copy = root.with_name("unmanaged-copy")
        shutil.copytree(root, copy)
        self.removal(code=3)
        self.assertTrue(root.exists())
        root.rename(self.work / "saved")
        self.tool = copy / "compat_tool"
        self.assertEqual(self.removal(code=3)["reason"], "runtime-registration")
        self.assertTrue(copy.exists())

    def test_checked_removal_offline(self):
        root, _ = self.managed("offline")
        preview = self.removal()
        self.assertIsNone(preview["plan"]["registration"])
        self.removal("--yes", "--expect", preview["digest"])
        self.assertFalse(root.exists())

    def test_removal_works_with_steam_running_and_unreadable_steam_settings(self):
        # Decision 193: removal never edits Steam's settings, so neither a
        # running Steam nor a broken config.vdf stops it.
        root, steam = self.managed("steam")
        proc = self.work / "proc/345"
        proc.mkdir()
        (proc / "comm").write_text("steam")
        (steam / "config/config.vdf").write_text('"CompatToolMapping" {')
        preview = self.removal()
        self.assertEqual(preview["plan"]["blockers"], [])
        self.assertIn("could not be read", " ".join(preview["plan"]["warnings"]))
        self.removal("--yes", "--expect", preview["digest"])
        self.assertFalse(root.exists())

    def test_checked_removal_keeps_app_choice_and_last_image(self):
        root, _ = self.managed("offline")
        library = self.library()
        app = library / PACKAGE
        app.mkdir()
        config = app / "config.json"
        config.write_text(json.dumps(dict(schema_version=1, package=PACKAGE, preferred_runtime=dict(tool_id=root.name))))
        profile = self.profile(PACKAGE, library / "compatdata", managed=True, library=library)
        args = ("--library-ref", str(library), "library-1")
        preview = self.removal(*args)
        self.assertEqual(preview["plan"]["assignments"][0]["package"], PACKAGE)
        self.assertEqual(preview["plan"]["dependencies"][0]["status"], "stranded")
        self.assertEqual(preview["plan"]["blockers"], [])
        self.assertIn(f"will ask for another when they next start: {PACKAGE}.", " ".join(preview["plan"]["warnings"]))
        self.removal(*args, "--yes", "--expect", preview["digest"])
        self.assertEqual((profile / "baked/data_overlay/save").read_text(), "level 7")
        self.assertFalse(root.exists())
        self.assertEqual(json.loads(config.read_text())["preferred_runtime"], dict(tool_id=root.name))

    def test_removal_only_warns_about_a_profile_left_without_its_image(self):
        # Removing a Runtime never touches app data: a profile whose image no
        # other Runtime has keeps its data and base, and is named as a warning.
        root, _ = self.managed("offline")
        library = self.library()
        profile = self.profile(PACKAGE, library / "compatdata", managed=True, library=library)
        args = ("--library-ref", str(library), "library-1")
        preview = self.removal(*args)
        self.assertEqual(preview["plan"]["blockers"], [])
        self.assertIn("no other installed tool has its Android image", preview["plan"]["warnings"][0])
        self.removal(*args, "--yes", "--expect", preview["digest"])
        self.assertFalse(root.exists())
        self.assertEqual((profile / "baked/data_overlay/save").read_text(), "level 7")
        self.assertTrue((library / ".lepton/bases" / self.ident["base_id"] / "sysbake").is_dir())

    def test_removal_first_preserves_a_base_that_was_never_preserved(self):
        # A profile pinned without a preserved base (an early v0.5.0 build, or
        # the v0.4.4 bridge) gets its own copy from the Runtime being removed.
        root, _ = self.managed("offline")
        profile = self.profile(PACKAGE, self.work / "data/lepton-compat-data")
        data = runtime.read_profile(profile)
        data.pop("base")
        runtime.write_profile(profile, data)
        shutil.rmtree(profile / runtime.PROFILE_BASES)
        preview = self.removal()
        self.assertEqual(preview["plan"]["preserve_bases"], [str(profile)])
        self.assertEqual(preview["plan"]["blockers"], [])
        self.removal("--yes", "--expect", preview["digest"])
        self.assertFalse(root.exists())
        self.assertTrue((self.own_base(profile) / "sysbake").is_dir())
        self.assertEqual(runtime.read_profile(profile)["base"]["store"], "profile")
        self.assertEqual((profile / "baked/data_overlay/save").read_text(), "level 7")

    def test_old_unpinned_data_never_stops_removal(self):
        # Decision 193: a profile from before v0.5.0 (no profile.json) once
        # blocked removing every Runtime. It is now a warning; its data stays.
        root, _ = self.managed("offline")
        old = self.work / "data/lepton-compat-data/com.example.old"
        (old / "baked/data_overlay").mkdir(parents=True)
        (old / "baked/app_hash").write_text("old")
        (old / "baked/data_overlay/save").write_text("level 3")
        preview = self.removal()
        self.assertEqual(preview["plan"]["blockers"], [])
        self.assertIn("Data from before Lepton v0.5.0 is kept", " ".join(preview["plan"]["warnings"]))
        self.removal("--yes", "--expect", preview["digest"])
        self.assertFalse(root.exists())
        self.assertEqual((old / "baked/data_overlay/save").read_text(), "level 3")

    def test_a_changed_runtime_can_be_removed(self):
        root, _ = self.managed("offline")
        (self.tool / runtime.SEAL).unlink()
        preview = self.removal()
        self.assertEqual(preview["plan"]["blockers"], [])
        self.assertIn("does not match its installation record", " ".join(preview["plan"]["warnings"]))
        self.removal("--yes", "--expect", preview["digest"])
        self.assertFalse(root.exists())

    def test_removal_reports_steam_selections_and_ignores_deleted_shortcuts(self):
        root, steam = self.managed("steam")
        config = steam / "config/config.vdf"
        # Steam keeps the selection of a deleted non-Steam shortcut; it starts nothing.
        config.write_text('"CompatToolMapping" { "3000000000" { "name" "' + root.name + '" } }')
        self.assertEqual(self.removal()["plan"]["blockers"], [])
        config.write_text('"CompatToolMapping" { "42" { "name" "' + root.name + '" } }')
        preview = self.removal()
        # A shortcut that uses it is named, and left for the person to change.
        self.assertEqual(preview["plan"]["blockers"], [])
        self.assertEqual(preview["plan"]["steam_selections"], [{"appid": 42, "name": "Steam app 42"}])
        self.assertIn("will not start until another is chosen for them: Steam app 42.",
                      " ".join(preview["plan"]["warnings"]))
        self.removal("--yes", "--expect", preview["digest"])
        self.assertFalse(root.exists())
        self.assertIn('"42"', config.read_text(), "Steam's own settings are not edited")

    def test_checked_removal_active_session(self):
        root, _ = self.managed("offline")
        args = ("--yes", "--expect", self.removal()["digest"])
        podman = self.work / "podman"
        podman.write_text(podman.read_text().replace("echo '[]'", """echo '[{"Names":["game"],"State":"running"}]'"""))
        self.assertTrue(self.removal()["plan"]["live_sessions"])
        self.removal(*args, code=3)
        self.assertTrue(root.exists())

    def test_checked_removal_edited_registration(self):
        root, steam = self.managed("standalone")
        vdf = steam / "compatibilitytools.d" / (root.name + ".vdf")
        preview = self.removal()
        vdf.write_text(vdf.read_text() + "\n")
        self.removal("--yes", "--expect", preview["digest"], code=3)
        self.assertTrue(root.exists() and vdf.exists())

    def newer_tool(self):
        """A second Runtime, outside the managed folders, whose interface
        removes the managed one (runtime-remove-other, 1.8)."""
        newer = fixtures.make_tool(self.work / "elsewhere", name="lepton_x86_64_interface_2")
        install(newer, self.work)
        for name in ("lepton-manage-installs", "lepton-register-tool"):
            shutil.copy2(TOOLS / name, newer / "tools" / name)
        return newer

    def test_a_newer_runtime_removes_an_older_one(self):
        root, steam = self.managed("standalone")
        vdf = steam / "compatibilitytools.d" / (root.name + ".vdf")
        newer = self.newer_tool()

        def other(*args, code=0):
            rc, data, result = self.run_interface("runtime-dependencies", "--remove", "--target", str(root), *args,
                                                  tool=newer)
            self.assertEqual(rc, code, (data, result.stderr))
            return data

        preview = other()
        self.assertEqual((preview["plan"]["runtime"], preview["plan"]["blockers"]), (str(root), []))
        self.assertEqual((preview["plan"]["tool_id"], preview["plan"]["registration"]), (root.name, str(vdf)))
        self.assertEqual(other("--yes", "--expect", "0" * 64, code=REFUSED)["reason"], "changed")
        self.assertTrue(root.exists() and vdf.exists())
        other("--yes", "--expect", preview["digest"])
        self.assertFalse(root.exists() or vdf.exists())
        self.assertTrue(newer.is_dir())

    def test_remove_other_scope(self):
        root, _ = self.managed("offline")
        self.assertEqual(self.removal("--target", str(self.tool.parent), code=USAGE)["reason"], "usage")
        self.assertEqual(self.removal("--target", str(root), "--previous", str(root), code=USAGE)["reason"], "usage")
        unmanaged = self.newer_tool().parent
        rc, data, result = self.run_interface("runtime-dependencies", "--remove", "--target", str(unmanaged))
        self.assertEqual(rc, REFUSED, (data, result.stderr))
        self.assertTrue(unmanaged.exists())

    def test_removal_while_an_app_runs_names_it(self):
        import lepton_library_core as core
        root, _ = self.managed("offline")
        library = self.library()
        (library / PACKAGE).mkdir()
        (library / PACKAGE / "config.json").write_text(json.dumps(dict(schema_version=1, package=PACKAGE,
                                                                        name="Example Game")))
        profile = self.profile(PACKAGE, library / "compatdata", managed=True, library=library)
        podman = self.work / "podman"
        podman.write_text(podman.read_text().replace("echo '[]'", "echo '[{\"Names\":[\"lepton-game\"],"
                          "\"State\":\"running\",\"Labels\":{\"STEAM_COMPAT_DATA_PATH\":\"%s\"}}]'" % profile))
        with core.lock(library, False):
            data = self.removal("--library-ref", str(library), "library-1", code=BUSY)
        self.assertEqual(data["reason"], "busy")
        self.assertIn("running from the Library", data["message"])
        self.assertIn("Steam must be closed", data["message"])
        self.assertTrue(PACKAGE in data["message"] or "Example Game" in data["message"], data["message"])
        self.assertTrue(root.exists())

    def test_old_google_play_data_is_listed_and_removed_after_a_checked_plan(self):
        import lepton_steam_inventory as steam_inventory
        steam = self.work / ".local/share/Steam"
        for name in ("config", "userdata", "steamapps/compatdata"):
            (steam / name).mkdir(parents=True)
        (steam / "config/config.vdf").write_text('"InstallConfigStore" {}')
        data = steam / "steamapps/compatdata" / str(steam_inventory.google_play_appid())
        baked = data / "baked"
        (baked / "data_overlay/system").mkdir(parents=True)
        (baked / "data_overlay/system/packages.xml").write_text("com.android.vending")
        (baked / "data_overlay/data/locked").mkdir(parents=True, mode=0o000)
        (baked / "lepton-runtime-fingerprint").write_text("ab" * 32 + "\n")
        (data / "internal/com.android.vending").mkdir(parents=True)
        (data / "external/Android/data/com.yodo1.crossyroad").mkdir(parents=True)
        (data / "external/Android/data/com.yodo1.crossyroad/save").write_text("top=42")
        other = steam / "steamapps/compatdata/3000000001"
        (other / "baked").mkdir(parents=True)
        env = {"LEPTON_STEAM_ROOT": str(steam)}

        def call(*args, code=0):
            rc, result, process = self.run_interface("google-play-data", *args, env=env)
            self.assertEqual(rc, code, (result, process.stderr))
            return result

        rows = call("list")["profiles"]
        self.assertEqual([row["path"] for row in rows], [str(data)])
        preview = call("remove")
        self.assertEqual((preview["state"], preview["plan"]["blockers"]), ("planned", []))
        self.assertEqual(call("remove", "--yes", code=CONFIRM)["reason"], "confirmation-required")
        self.assertEqual(call("remove", "--yes", "--expect", "0" * 64, code=REFUSED)["reason"], "changed")
        self.assertTrue((data / "external/Android/data/com.yodo1.crossyroad/save").exists())
        done = call("remove", "--yes", "--expect", preview["digest"])
        self.assertEqual(done["removed"], [str(data)])
        self.assertFalse(os.path.lexists(data))
        self.assertTrue(other.is_dir())
        self.assertEqual(call("remove")["state"], "unchanged")

    def profile(self, name="123", where=None, managed=False, library=None):
        profile = (where or self.work / "compatdata") / name
        (profile / "baked").mkdir(parents=True)
        runtime.record_new(profile, self.tool, PACKAGE, library_root=library, managed=managed)
        (profile / "baked/data_overlay").mkdir()
        (profile / "baked/data_overlay/save").write_text("level 7")
        (profile / "external/Documents").mkdir(parents=True)
        (profile / "external/Documents/note.txt").write_text("mine")
        (profile / "external/Android/data").mkdir(parents=True)
        return profile

    def library(self):
        root = self.work / "Library"
        root.mkdir()
        (root / ".lepton-library.json").write_text(json.dumps(dict(schema_version=1, id="library-1")))
        return root

    def own_base(self, profile):
        return profile / runtime.PROFILE_BASES / self.ident["base_id"]

    # ------------------------------------------------------------ identity

    def test_describe_reports_interface_capabilities_and_identity(self):
        code, data, _ = self.run_interface("describe")
        self.assertEqual(code, OK)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["interface"]["major"], 1)
        self.assertIsInstance(data["interface"]["minor"], int)
        for capability in ("describe", "verify", "check", "launch", "launch-apply-only", "reset", "recover-base",
                           "recover-base-source", "base-remove", "sessions", "stop", "migrate"):
            self.assertIn(capability, data["capabilities"])
        self.assertEqual(data["tool_id"], "lepton_x86_64_interface_1")
        self.assertEqual(data["image_id"], self.ident["image_id"])
        self.assertEqual(data["base_id"], self.ident["base_id"])
        self.assertEqual(data["root"], str(self.tool.parent))
        self.assertFalse(data["steam_registered"])

    def test_text_output_goes_to_stdout_only_for_results(self):
        code, _, result = self.run_interface("describe", json_output=False)
        self.assertEqual(code, OK)
        self.assertEqual(json.loads(result.stdout)["interface"]["major"], 1)

    # ------------------------------------------------------------ usage

    def test_invalid_requests_are_usage_errors(self):
        for args in ([], ["no-such-command"], ["check"], ["base", "remove", "store", "not-a-base-id"],
                     ["migrate", "apply", "--library", str(self.work), "--package", PACKAGE],
                     ["migrate", "restore", "--library", str(self.work)],
                     ["launch"]):
            code, data, result = self.run_interface(*args)
            self.assertEqual(code, USAGE, (args, result.stdout, result.stderr))
            if data is not None:
                self.assertEqual((data["status"], data["reason"]), ("error", "usage"))

    def test_home_cannot_be_a_profile(self):
        code, data, _ = self.run_interface("check", "--profile", str(self.work))
        self.assertEqual((code, data["reason"]), (REFUSED, "profile"))

    # ------------------------------------------------------------ check

    def test_check_is_read_only(self):
        new = self.work / "compatdata/new"
        code, data, _ = self.run_interface("check", "--profile", str(new))
        self.assertEqual((code, data["status"]), (OK, "new"))
        self.assertFalse(new.exists(), "a check created the profile")
        profile = self.profile()
        before = fixtures.ctimes(profile)
        code, data, _ = self.run_interface("check", "--profile", str(profile), "--package", PACKAGE)
        self.assertEqual((code, data["status"]), (OK, "ok"), data)
        self.assertEqual(data["base_id"], self.ident["base_id"])
        self.assertEqual(fixtures.ctimes(profile), before)

    def test_check_refusals_have_stable_reasons(self):
        profile = self.profile()
        code, data, _ = self.run_interface("check", "--profile", str(profile), "--package", "com.other.game")
        self.assertEqual((code, data["status"], data["reason"]), (REFUSED, "refused", "package"))
        shutil.rmtree(self.own_base(profile))
        code, data, _ = self.run_interface("check", "--profile", str(profile))
        self.assertEqual((code, data["reason"]), (REFUSED, "base-missing"), data)
        self.assertIn("lepton-runtime recover-base", data["message"])
        self.assertTrue((profile / "baked/data_overlay/save").is_file())

    def test_another_image_is_refused_as_image(self):
        profile = self.profile()
        other = fixtures.make_tool(self.work / "data/lepton", image="image-2", name="other")
        install(other, self.work)
        code, data, _ = self.run_interface("check", "--profile", str(profile), tool=other)
        self.assertEqual((code, data["reason"]), (REFUSED, "image"), data)
        self.assertEqual(data["pinned_image"], self.ident["image_id"])

    def test_unsupported_and_invalid_library(self):
        old = self.work / "compatdata/old"
        (old / "baked/data_overlay").mkdir(parents=True)
        (old / "baked/lepton-runtime-fingerprint").write_text("a" * 64)
        code, data, _ = self.run_interface("check", "--profile", str(old))
        self.assertEqual((code, data["reason"]), (REFUSED, "unsupported"), data)
        bad = self.work / "NotALibrary"
        bad.mkdir()
        code, data, _ = self.run_interface("check", "--profile", str(old), "--library", str(bad))
        self.assertEqual((code, data["reason"]), (REFUSED, "library"), data)
        self.assertIn("Invalid Android Library marker", data["message"])

    def test_library_profile_is_recognised_without_leptron_settings(self):
        library = self.library()
        profile = self.profile(PACKAGE, library / "compatdata", managed=True, library=library)
        self.assertFalse((self.work / "config/lepton").exists())
        code, data, _ = self.run_interface("profile", "status", "--profile", str(profile))
        self.assertEqual(code, OK, data)
        self.assertEqual(data["library"], str(library))
        self.assertEqual((data["base"]["status"], data["base"]["kind"]), ("ok", "library"))
        self.assertFalse(data["busy"])
        self.assertEqual(data["containers"], [])

    def test_an_interrupted_library_migration_names_the_runtimes_recovery(self):
        # R12: the refusal says how to recover without Leptron.
        library = self.library()
        profile = self.profile(PACKAGE, library / "compatdata", managed=True, library=library)
        data = runtime.read_profile(profile)
        runtime.write_profile(profile, dict(data, state="migrating", operation=dict(kind="migrate")), "test")
        code, data, _ = self.run_interface("check", "--profile", str(profile), "--package", PACKAGE)
        self.assertEqual((code, data["reason"]), (REFUSED, "state"), data)
        self.assertIn(f"lepton-runtime migrate recover --library {library} --package {PACKAGE}", data["message"])

    # ------------------------------------------------------------ reset

    def test_reset_needs_confirmation_and_keeps_the_users_files(self):
        profile = self.profile()
        code, data, _ = self.run_interface("reset", "--profile", str(profile))
        self.assertEqual((code, data["status"], data["reason"]), (CONFIRM, "confirmation-required",
                                                                  "confirmation-required"))
        self.assertTrue((profile / "baked/data_overlay/save").is_file(), "changed without confirmation")
        digest = data["plan"]["digest"]
        code, data, _ = self.run_interface("reset", "--profile", str(profile), "--expect", "0" * 16, "--yes")
        self.assertEqual((code, data["reason"]), (REFUSED, "changed"))
        self.assertTrue((profile / "baked/data_overlay/save").is_file())
        code, data, result = self.run_interface("reset", "--profile", str(profile), "--expect", digest, "--yes")
        self.assertEqual(code, OK, result.stderr)
        self.assertFalse((profile / "baked/data_overlay").exists())
        self.assertFalse((profile / "external/Android").exists())
        self.assertEqual((profile / "external/Documents/note.txt").read_text(), "mine")
        self.assertIsNotNone(runtime.read_profile(profile), "the profile's identity is kept")

    def test_reset_of_a_profile_in_use_is_busy(self):
        profile = self.profile()
        user = subprocess.Popen(["sleep", "30"], cwd=profile)
        self.addCleanup(user.wait)
        self.addCleanup(user.kill)
        code, data, _ = self.run_interface("reset", "--profile", str(profile), "--yes")
        self.assertEqual((code, data["reason"]), (BUSY, "busy"), data)
        self.assertTrue((profile / "baked/data_overlay/save").is_file())

    # ------------------------------------------------------------ recover-base

    def test_missing_base_is_recovered_after_confirmation(self):
        profile = self.profile()
        shutil.rmtree(self.own_base(profile))
        code, data, _ = self.run_interface("recover-base", "--profile", str(profile))
        self.assertEqual(code, CONFIRM, data)
        self.assertFalse(self.own_base(profile).exists())
        code, data, result = self.run_interface("recover-base", "--profile", str(profile), "--yes")
        self.assertEqual(code, OK, result.stderr)
        self.assertEqual(data["base"]["status"], "ok")
        self.assertEqual(self.run_interface("check", "--profile", str(profile))[1]["status"], "ok")
        self.assertEqual((profile / "baked/data_overlay/save").read_text(), "level 7")

    def test_damaged_library_base_is_set_aside_not_deleted(self):
        library = self.library()
        profile = self.profile(PACKAGE, library / "compatdata", managed=True, library=library)
        stored = runtime.library_base_store(library) / self.ident["base_id"]
        (stored / "sysbake/system/packages.xml").chmod(0o600)
        (stored / "sysbake/system/packages.xml").write_text("tampered")
        code, data, _ = self.run_interface("check", "--profile", str(profile))
        self.assertEqual(data["reason"], "base-corrupt")
        code, data, result = self.run_interface("recover-base", "--profile", str(profile), "--yes")
        self.assertEqual(code, OK, result.stderr)
        aside = [p for p in stored.parent.iterdir() if p.name.startswith(".damaged-")]
        self.assertEqual(len(aside), 1)
        self.assertEqual((aside[0] / "sysbake/system/packages.xml").read_text(), "tampered")

    def test_recovery_from_a_named_source_needs_the_identical_base(self):
        profile = self.profile()
        shutil.rmtree(self.own_base(profile))
        other = fixtures.make_tool(self.work / "elsewhere", base="base-2", name="other")
        code, data, _ = self.run_interface("recover-base", "--profile", str(profile), "--source",
                                           str(other.parent), "--yes")
        self.assertEqual((code, data["reason"]), (REFUSED, "base-missing"), data)
        self.assertFalse(self.own_base(profile).exists())
        same = fixtures.make_tool(self.work / "elsewhere", name="same")
        # This tool no longer has it; only the named source does.
        shutil.rmtree(self.tool / "sysbake")
        code, data, result = self.run_interface("recover-base", "--profile", str(profile), "--source",
                                                str(same.parent), "--yes")
        self.assertEqual(code, OK, result.stderr)
        self.assertEqual(runtime.check_base(profile / runtime.PROFILE_BASES, self.ident["base_id"],
                                            full=True)["status"], "ok")

    # ------------------------------------------------------------ base remove

    def test_a_pinned_base_is_never_removed(self):
        library = self.library()
        self.profile(PACKAGE, library / "compatdata", managed=True, library=library)
        store = runtime.library_base_store(library)
        code, data, _ = self.run_interface("base", "remove", str(store), self.ident["base_id"], "--yes")
        self.assertEqual((code, data["reason"]), (REFUSED, "in-use"), data)
        self.assertTrue((store / self.ident["base_id"]).is_dir())

    def test_an_unused_base_is_removed_after_confirmation(self):
        library = self.library()
        store = runtime.library_base_store(library)
        unused = runtime.preserve_base(store, self.tool / "sysbake", self.tool / "sysbake.xattrs",
                                       self.ident["base_id"])
        code, data, _ = self.run_interface("base", "remove", str(store), self.ident["base_id"])
        self.assertEqual(code, CONFIRM, data)
        self.assertTrue(Path(unused).is_dir())
        code, data, result = self.run_interface("base", "remove", str(store), self.ident["base_id"], "--yes")
        self.assertEqual(code, OK, result.stderr)
        self.assertFalse(Path(unused).exists())
        code, _, _ = self.run_interface("base", "remove", str(self.work), self.ident["base_id"], "--yes")
        self.assertEqual(code, REFUSED)

    # ------------------------------------------------------------ launch

    def launch(self, *args, env=None):
        code, _, result = self.run_interface("launch", *args, json_output=False, env=env)
        self.assertEqual(code, 0, result.stderr)
        return json.loads((self.work / "record.json").read_text())

    def test_launch_passes_options_as_arguments_not_leptron_variables(self):
        apk = self.work / "game.apk"
        apk.write_bytes(b"")
        profile = self.work / "profiles/game"
        record = self.launch("--profile", str(profile), "--package", PACKAGE, "--app-id", "4000000123",
                             "--shared-folders", "none", str(apk),
                             env=dict(LEPTON_LIBRARY_APPLY_ONLY="true", LEPTON_RESET_APP_DATA="true",
                                      LEPTON_RECOVER_BASE="true", STEAM_COMPAT_INSTALL_PATH="/elsewhere"))
        self.assertEqual(record["argv"], ["waitforexitandrun", "--", str(apk)])
        self.assertEqual(record["cwd"], str(profile))
        env = record["env"]
        self.assertEqual(env["STEAM_COMPAT_DATA_PATH"], str(profile))
        self.assertEqual(env["SteamAppId"], "4000000123")
        self.assertEqual(env["LEPTON_SHARED_FOLDERS"], "none")
        for inherited in ("LEPTON_LIBRARY_APPLY_ONLY", "LEPTON_RESET_APP_DATA", "LEPTON_RECOVER_BASE",
                          "STEAM_COMPAT_INSTALL_PATH"):
            self.assertNotIn(inherited, env, "an inherited option leaked into the launch")
        self.assertEqual(stat.S_IMODE(profile.stat().st_mode), 0o700)
        record = self.launch("--profile", str(profile), "--package", PACKAGE, "--apply-only", "--reset",
                             "--recover-base", str(apk))
        self.assertEqual(record["env"]["LEPTON_LIBRARY_APPLY_ONLY"], "true")
        self.assertEqual(record["env"]["LEPTON_RESET_APP_DATA"], "true")
        self.assertEqual(record["env"]["LEPTON_RECOVER_BASE"], "true")

    # ------------------------------------------------------------ interface 1.7: Google sign-in

    def give_google_services(self):
        gms = self.tool / "images/rootfs/system/product/priv-app/PrebuiltGmsCore/PrebuiltGmsCore.apk"
        gms.parent.mkdir(parents=True, exist_ok=True)
        gms.write_bytes(b"gms")

    def test_google_sign_in_launch_needs_google_services(self):
        apk = self.work / "game.apk"
        apk.write_bytes(b"")
        code, data, _ = self.run_interface("launch", "--package", PACKAGE, "--google-sign-in", str(apk))
        self.assertEqual(code, REFUSED, data)
        self.assertEqual(data["reason"], "no-google-apps")
        self.assertFalse((self.work / "record.json").exists())
        self.give_google_services()
        # An inherited variable never turns sign-in on; the option does.
        record = self.launch("--package", PACKAGE, str(apk), env=dict(LEPTON_GOOGLE_SIGNIN="true"))
        self.assertNotIn("LEPTON_GOOGLE_SIGNIN", record["env"])
        record = self.launch("--package", PACKAGE, "--google-sign-in", str(apk))
        self.assertEqual(record["env"]["LEPTON_GOOGLE_SIGNIN"], "true")
        self.assertEqual(record["argv"], ["waitforexitandrun", "--", str(apk)])
        for other in ("--apply-only", "--reset", "--recover-base"):
            code, _, result = self.run_interface("launch", "--package", PACKAGE, "--google-sign-in", other, str(apk))
            self.assertEqual(code, USAGE, (other, result.stderr))

    def test_google_sign_in_of_a_library_app_uses_its_own_profile(self):
        self.give_google_services()
        library, apk = self.library_app()
        record = self.launch("--google-sign-in", str(apk))
        self.assertEqual(record["env"]["STEAM_COMPAT_DATA_PATH"], str(library / "compatdata" / PACKAGE))
        self.assertEqual(record["env"]["LEPTON_GOOGLE_SIGNIN"], "true")

    def test_google_device_id_is_read_from_the_profile(self):
        import sqlite3
        profile = self.work / "profiles/game"
        code, data, result = self.run_interface("google-device-id", "--profile", str(profile))
        self.assertEqual(code, OK, result.stderr)
        self.assertIsNone(data["device_id"])
        self.assertFalse(data["google_apps"])
        database = profile / "baked/data_overlay/data/com.google.android.gsf/databases/gservices.db"
        database.parent.mkdir(parents=True)
        with sqlite3.connect(database) as connection:
            connection.execute("create table main (name text, value text)")
            connection.execute("insert into main values ('android_id', '3870000000000000000')")
        before = database.read_bytes()
        self.give_google_services()
        code, data, result = self.run_interface("google-device-id", "--profile", str(profile))
        self.assertEqual(code, OK, result.stderr)
        self.assertEqual(data["device_id"], "3870000000000000000")
        self.assertTrue(data["google_apps"])
        self.assertEqual(database.read_bytes(), before)
        with sqlite3.connect(database) as connection:
            connection.execute("update main set value = '0'")
        self.assertIsNone(self.run_interface("google-device-id", "--profile", str(profile))[1]["device_id"])

    def test_launch_defaults_to_the_packages_standalone_profile(self):
        apk = self.work / "game.apk"
        apk.write_bytes(b"")
        record = self.launch("--package", PACKAGE, str(apk))
        profile = self.work / "data/lepton-compat-data" / PACKAGE
        self.assertEqual(record["env"]["STEAM_COMPAT_DATA_PATH"], str(profile))
        self.assertTrue(profile.is_dir())

    # ------------------------------------------------------------ interface 1.1: one profile per Library app

    def library_app(self):
        library = self.library()
        apk = library / PACKAGE / (PACKAGE + ".apk")
        apk.parent.mkdir()
        apk.write_bytes(b"")
        return library, apk

    def test_launch_of_a_library_app_uses_its_own_profile(self):
        library, apk = self.library_app()
        canonical = library / "compatdata" / PACKAGE
        record = self.launch(str(apk))
        self.assertEqual(record["env"]["STEAM_COMPAT_DATA_PATH"], str(canonical))
        self.assertEqual(record["cwd"], str(canonical))
        self.assertFalse((self.work / "data/lepton-compat-data").exists())
        # Naming that same profile is accepted, also through another path to it.
        record = self.launch("--profile", str(canonical), str(apk))
        self.assertEqual(record["env"]["STEAM_COMPAT_DATA_PATH"], str(canonical))

    def test_initial_apply_only_reports_completion_as_json(self):
        library, apk = self.library_app()
        code, data, result = self.run_interface("launch", "--apply-only", str(apk))
        self.assertEqual(code, OK, result.stderr)
        self.assertTrue(data["applied"])
        self.assertEqual(data["profile"], str(library / "compatdata" / PACKAGE))
        record = json.loads((self.work / "record.json").read_text())
        self.assertEqual(record["env"]["LEPTON_LIBRARY_APPLY_ONLY"], "true")

    def test_uninstall_retains_canonical_profile_and_guards_reinstalled_app(self):
        import hashlib
        import lepton_library_core as core
        import lepton_launch
        import lepton_retained_guard as guards

        library, apk = self.library_app()
        def write_app():
            apk.parent.mkdir(exist_ok=True)
            apk.write_bytes(b"disposable fixture")
            core.atomic_json(apk.parent / "config.json", dict(
                schema_version=1, package=PACKAGE, name="Fixture", format=".apk", version_code=1,
                version_name="1", sha256=hashlib.sha256(apk.read_bytes()).hexdigest(), revision="a" * 32,
                apks={"base.apk": hashlib.sha256(apk.read_bytes()).hexdigest()}))

        write_app()
        profile = self.profile(PACKAGE, where=library / "compatdata", managed=True, library=library)
        data = runtime.read_profile(profile)
        # Early managed launches pinned their image and Base but recorded
        # the Library ID in the installed receipt only.
        runtime.write_profile(profile, dict(data, app=dict(library_id=None, package=PACKAGE)))
        args = ("--library", str(library), "--library-id", "library-1", "--package", PACKAGE)
        receipt = profile / "baked/lepton-managed.json"
        core.atomic_json(receipt, {"package": PACKAGE, "library": {"path": str(library), "id": "another"}})
        code, plan, _ = self.run_interface("profile-retention", "uninstall", *args)
        self.assertEqual((code, plan["reason"]), (REFUSED, "profile-ownership-unknown"))
        core.atomic_json(receipt, {"package": PACKAGE, "library": {"path": str(library), "id": "library-1"}})
        code, plan, result = self.run_interface("profile-retention", "uninstall", *args)
        self.assertEqual(code, OK, result.stdout + result.stderr)
        self.assertIsNone(guards.guard(profile))
        code, outcome, _ = self.run_interface("profile-retention", "uninstall", *args, "--yes", "--expect", "wrong")
        self.assertEqual((code, outcome["reason"]), (REFUSED, "changed"))
        code, outcome, result = self.run_interface("profile-retention", "uninstall", *args,
                                                   "--yes", "--expect", plan["digest"])
        self.assertEqual(code, OK, result.stdout + result.stderr)
        self.assertFalse(apk.parent.exists())
        self.assertEqual((profile / "baked/data_overlay/save").read_text(), "level 7")
        self.assertEqual(guards.guard(profile)["guard_version"], 1)
        write_app()
        with self.assertRaisesRegex(lepton_launch.Refused, "App Profile is retained"):
            lepton_launch.prepare(["waitforexitandrun", "--", str(apk)], self.tool, self.env)
        code, plan, result = self.run_interface("profile-retention", "restore", *args)
        self.assertEqual(code, OK, result.stdout + result.stderr)
        code, outcome, result = self.run_interface("profile-retention", "restore", *args,
                                                   "--yes", "--expect", plan["digest"])
        self.assertEqual(code, OK, result.stdout + result.stderr)
        self.assertIsNone(guards.guard(profile))
        self.assertEqual((profile / "baked/data_overlay/save").read_text(), "level 7")

    def other_data_fixture(self):
        """A Library app with an old Steam shortcut profile (pre-v0.5.0, no
        profile.json), a receipt naming it and a stale receipt."""
        import hashlib
        import lepton_library_core as core
        library, apk = self.library_app()
        apk.write_bytes(b"disposable fixture")
        digest = hashlib.sha256(apk.read_bytes()).hexdigest()
        core.atomic_json(apk.parent / "config.json", dict(
            schema_version=1, package=PACKAGE, name="Fixture", format=".apk", version_code=1, version_name="1",
            sha256=digest, revision="a" * 32, apks={"base.apk": digest}))
        steam = self.work / "Steam"
        (steam / "steamapps").mkdir(parents=True)
        (steam / "steamapps/libraryfolders.vdf").write_text('"libraryfolders"\n{\n}\n')
        old = steam / "steamapps/compatdata/2630313801"
        (old / "baked/data_overlay").mkdir(parents=True)
        (old / "baked/data_overlay/save").write_text("old save")
        core.atomic_json(old / "baked/lepton-managed.json", dict(
            package=PACKAGE, original_tool_version="v0.4.3-beta.1",
            library={"id": "library-1", "path": str(library)}))
        receipts = apk.parent / ".profiles"
        receipts.mkdir()
        core.atomic_json(receipts / "old.json", dict(schema_version=1, profile=str(old), kind="steam"))
        core.atomic_json(receipts / "gone.json", dict(schema_version=1, profile=str(steam / "steamapps/compatdata/1"),
                                                      kind="steam"))
        unrelated = steam / "steamapps/compatdata/42"
        (unrelated / "baked").mkdir(parents=True)
        core.atomic_json(unrelated / "baked/lepton-managed.json", dict(package="org.other"))
        self.env["LEPTON_STEAM_ROOT"] = str(steam)
        os.environ["LEPTON_STEAM_ROOT"] = str(steam)
        return library, apk, old, unrelated

    def test_remove_canonical_keeps_app_and_steam_data(self):
        library, apk, old, _ = self.other_data_fixture()
        profile = self.profile(PACKAGE, where=library / "compatdata", managed=True, library=library)
        args = ("profile-retention", "remove-canonical", "--library", str(library),
                "--library-id", "library-1", "--package", PACKAGE)
        code, plan, result = self.run_interface(*args)
        self.assertEqual(code, OK, result.stdout + result.stderr)
        self.assertTrue(profile.exists())
        self.assertEqual(self.run_interface(*args, "--yes", "--expect", "wrong")[0], REFUSED)
        self.assertTrue(profile.exists())
        code, _, result = self.run_interface(*args, "--yes", "--expect", plan["digest"])
        self.assertEqual(code, OK, result.stdout + result.stderr)
        self.assertFalse(profile.exists())
        self.assertTrue(apk.exists())
        self.assertTrue(old.exists())

    def legacy_canonical(self, library):
        """A canonical App Profile from before v0.5.0: no profile.json."""
        profile = library / "compatdata" / PACKAGE
        (profile / "baked/data_overlay").mkdir(parents=True)
        (profile / "baked/data_overlay/save").write_text("old save")
        (profile / "external/Documents").mkdir(parents=True)
        return profile

    def test_unverified_canonical_profile_is_deleted_only_after_confirmation(self):
        library, apk, old, _ = self.other_data_fixture()
        profile = self.legacy_canonical(library)
        args = ("--library", str(library), "--library-id", "library-1", "--package", PACKAGE)
        code, data, _ = self.run_interface("profile-retention", "remove-canonical", *args)
        self.assertEqual((code, data["reason"]), (REFUSED, "profile-ownership-unknown"))
        code, plan, result = self.run_interface("profile-retention", "remove-unverified", *args)
        self.assertEqual((code, plan["state"]), (OK, "planned"), result.stdout + result.stderr)
        self.assertEqual((plan["plan"]["ownership"], plan["plan"]["profile"][2], plan["plan"]["app_present"]),
                         ("unverified", str(profile), True))
        code, data, _ = self.run_interface("profile-retention", "remove-unverified", *args, "--yes")
        self.assertEqual((code, data["reason"]), (CONFIRM, "confirmation-required"))
        code, data, _ = self.run_interface("profile-retention", "remove-unverified", *args,
                                           "--yes", "--expect", "0" * 64)
        self.assertEqual((code, data["reason"]), (REFUSED, "changed"))
        self.assertTrue(profile.exists())
        code, data, result = self.run_interface("profile-retention", "remove-unverified", *args,
                                                "--yes", "--expect", plan["digest"])
        self.assertEqual((code, data["state"]), (OK, "applied"), result.stdout + result.stderr)
        self.assertFalse(profile.exists())
        self.assertTrue(apk.exists())
        self.assertTrue(old.exists())
        code, data, _ = self.run_interface("profile-retention", "remove-unverified", *args)
        self.assertEqual((code, data["reason"]), (REFUSED, "profile-unknown"))

    def test_unverified_removal_refuses_checked_busy_and_changed_profiles(self):
        import lepton_host as host
        library, apk = self.library_app()
        args = ("--library", str(library), "--library-id", "library-1", "--package", PACKAGE)
        managed = self.profile(PACKAGE, where=library / "compatdata", managed=True, library=library)
        code, data, _ = self.run_interface("profile-retention", "remove-unverified", *args)
        self.assertEqual((code, data["reason"]), (REFUSED, "profile-verified"))
        shutil.rmtree(managed)
        profile = self.legacy_canonical(library)
        code, plan, _ = self.run_interface("profile-retention", "remove-unverified", *args)
        self.assertEqual(code, OK)
        shutil.rmtree(profile)
        self.legacy_canonical(library)
        code, data, _ = self.run_interface("profile-retention", "remove-unverified", *args,
                                           "--yes", "--expect", plan["digest"])
        self.assertEqual((code, data["reason"]), (REFUSED, "changed"))
        self.assertTrue(profile.exists())
        sys.path.insert(0, str(self.tool / "tools"))
        import lepton_interface
        with mock.patch.object(host, "processes", return_value=[(1, str(profile / "baked"), "", "game")]):
            with self.assertRaises(lepton_interface.Refusal) as caught:
                lepton_interface._idle(profile)
        self.assertEqual(caught.exception.reason, "busy")
        code, data, _ = self.run_interface("profile-retention", "remove-unverified", "--library", str(library),
                                           "--library-id", "other", "--package", PACKAGE)
        self.assertEqual((code, data["reason"]), (REFUSED, "library-replaced"))
        self.assertTrue(profile.exists())

    def test_other_data_is_listed_and_deleted_after_confirmation(self):
        library, apk, old, unrelated = self.other_data_fixture()
        args = ("--library", str(library), "--library-id", "library-1", "--package", PACKAGE)
        code, data, result = self.run_interface("profile-other", "list", *args)
        self.assertEqual(code, OK, result.stdout + result.stderr)
        rows = {row["path"]: row for row in data["profiles"]}
        self.assertEqual(set(rows), {str(old), str(self.work / "Steam/steamapps/compatdata/1")})
        found = rows[str(old)]
        self.assertEqual((found["origin"], found["appid"], found["supported"], found["made_by"], found["exists"]),
                         ("steam", 2630313801, False, "v0.4.3-beta.1", True))
        self.assertEqual(found["receipts"], ["old.json"])
        self.assertFalse(rows[str(self.work / "Steam/steamapps/compatdata/1")]["exists"])
        # Unknown paths and the unrelated app's data are never deleted.
        code, data, _ = self.run_interface("profile-other", "remove", *args, "--profile", str(unrelated))
        self.assertEqual((code, data["reason"]), (REFUSED, "profile-unknown"))
        code, plan, result = self.run_interface("profile-other", "remove", *args, "--profile", str(old))
        self.assertEqual((code, plan["state"]), (OK, "planned"), result.stdout)
        self.assertTrue(old.exists())
        code, data, _ = self.run_interface("profile-other", "remove", *args, "--profile", str(old), "--yes")
        self.assertEqual((code, data["reason"]), (CONFIRM, "confirmation-required"))
        code, data, result = self.run_interface("profile-other", "remove", *args, "--profile", str(old),
                                                "--yes", "--expect", plan["digest"])
        self.assertEqual(code, OK, result.stdout + result.stderr)
        self.assertFalse(old.exists())
        self.assertTrue(unrelated.exists())
        self.assertFalse((apk.parent / ".profiles/old.json").exists())
        # A stale receipt is removed on its own, with nothing else to delete.
        stale = str(self.work / "Steam/steamapps/compatdata/1")
        code, plan, _ = self.run_interface("profile-other", "remove", *args, "--profile", stale)
        code, data, result = self.run_interface("profile-other", "remove", *args, "--profile", stale,
                                                "--yes", "--expect", plan["digest"])
        self.assertEqual(code, OK, result.stdout + result.stderr)
        self.assertFalse((apk.parent / ".profiles/gone.json").exists())
        code, data, _ = self.run_interface("profile-other", "list", *args)
        self.assertEqual(data["profiles"], [])

    def test_other_data_in_use_is_not_deleted(self):
        import lepton_host as host
        library, apk, old, _ = self.other_data_fixture()
        sys.path.insert(0, str(self.tool / "tools"))
        import lepton_other_profiles as others
        with mock.patch.object(host, "processes", return_value=[(1, str(old / "baked"), "", "game")]):
            with self.assertRaises(others.Busy):
                others.unused(old)

    def test_other_data_can_be_set_aside(self):
        import lepton_library_core as core
        library, apk, old, _ = self.other_data_fixture()
        args = ("--library", str(library), "--library-id", "library-1", "--package", PACKAGE, "--profile", str(old))
        code, plan, _ = self.run_interface("profile-other", "set-aside", *args)
        code, data, result = self.run_interface("profile-other", "set-aside", *args, "--yes", "--expect", plan["digest"])
        self.assertEqual(code, OK, result.stdout + result.stderr)
        decision = core.read_json(apk.parent / "config.json")["profile_sources"][str(old)]
        self.assertEqual(decision["status"], "set-aside")
        self.assertTrue((old / "baked/data_overlay/save").exists())

    def test_uninstall_proceeds_when_other_data_exists_and_names_it(self):
        library, apk, old, _ = self.other_data_fixture()
        args = ("--library", str(library), "--library-id", "library-1", "--package", PACKAGE)
        code, plan, result = self.run_interface("profile-retention", "uninstall", *args)
        self.assertEqual(code, OK, result.stdout + result.stderr)
        self.assertEqual(plan["plan"]["other_profiles"], [str(old)])
        code, _, result = self.run_interface("profile-retention", "uninstall", *args, "--yes", "--expect", plan["digest"])
        self.assertEqual(code, OK, result.stdout + result.stderr)
        self.assertFalse(apk.parent.exists())
        self.assertEqual((old / "baked/data_overlay/save").read_text(), "old save")

    def test_maintenance_refusal_names_the_other_data(self):
        library, apk, old, _ = self.other_data_fixture()
        self.profile(PACKAGE, where=library / "compatdata", managed=True, library=library)
        code, data, _ = self.run_interface("library-maintenance", "restore", "--library", str(library),
                                           "--library-id", "library-1", "--package", PACKAGE)
        self.assertEqual((code, data["reason"]), (REFUSED, "profile-ownership-unknown"))
        self.assertEqual(data["other_profiles"], [str(old)])
        self.assertIn("leptron profile remove", data["message"])

    def test_managed_session_identity_is_profile_scoped(self):
        import hashlib
        import lepton_library_core as core
        import lepton_launch

        root, apk = self.library_app()
        digest = hashlib.sha256(apk.read_bytes()).hexdigest()
        config = dict(schema_version=1, package=PACKAGE, name="Fixture", format=".apk", version_code=1,
                      version_name="1", sha256=digest, revision="a" * 32, apks={"base.apk": digest})
        core.atomic_json(apk.parent / "config.json", config)
        argv = ["waitforexitandrun", "--", str(apk)]
        with self.assertRaisesRegex(lepton_launch.Refused, "launch revision changed"):
            lepton_launch.prepare(argv, self.tool, dict(self.env, LEPTON_EXPECT_CANDIDATE="different"))
        first = lepton_launch.prepare(argv, self.tool, dict(self.env, SteamAppId="1234"))
        direct = lepton_launch.prepare(argv, self.tool, dict(self.env, SteamAppId="9999", LEPTON_STANDALONE_PROFILE="1"))
        context = "LEPTON_MANAGED_CONTEXT"
        self.assertEqual(first[context], direct[context])
        other = self.work / "Other-Library"
        other.mkdir()
        core.atomic_json(other / core.MARKER, dict(schema_version=1, id="library-2"))
        shutil.copytree(root / PACKAGE, other / PACKAGE)
        different = lepton_launch.prepare(argv[:-1] + [str(other / PACKAGE / apk.name)], self.tool, self.env)
        self.assertNotEqual(first[context], different[context])

    def test_backup_restore_replaces_profile_under_a_checked_plan(self):
        library = self.library()
        profile = self.profile(PACKAGE, where=library / "compatdata", managed=True, library=library)
        mock_podman = Path(self.env["LEPTON_PODMAN"])
        mock_podman.write_text('#!/bin/sh\nif [ "$1" = unshare ]; then shift; exec "$@"; fi\necho "[]"\n')
        common = ("--library", str(library))
        code, preview, result = self.run_interface("profile", "backup", "--package", PACKAGE, *common)
        self.assertEqual(code, OK, result.stdout)
        code, backup, result = self.run_interface("profile", "backup", "--package", PACKAGE, *common,
                                                  "--yes", "--expect", preview["digest"])
        self.assertEqual(code, OK, result.stdout)
        (profile / "baked/data_overlay/save").write_text("level 9")
        args = ("profile", "restore-backup", "--backup-id", backup["id"], *common)
        code, preview, result = self.run_interface(*args)
        self.assertEqual(code, OK, result.stdout)
        code, restored, result = self.run_interface(*args, "--yes", "--expect", preview["digest"])
        self.assertEqual(code, OK, result.stdout + result.stderr)
        self.assertEqual((profile / "baked/data_overlay/save").read_text(), "level 7")
        self.assertEqual((Path(restored["replaced"]) / "baked/data_overlay/save").read_text(), "level 9")

    def test_deletion_is_not_blocked_by_recovery_links_or_damaged_records(self):
        """Decision 193: only path, owner and use may stop a deletion."""
        import subprocess as sp
        library, apk, _, _ = self.other_data_fixture()
        args = ("--library", str(library), "--library-id", "library-1", "--package", PACKAGE)
        # An unfinished recovery whose Lepton process has gone.
        profile = self.profile(PACKAGE, where=library / "compatdata", managed=True, library=library)
        data = runtime.read_profile(profile)
        stuck = dict(data, state="migrating", operation=dict(kind="migrate", pid=999999999, token="t"))
        runtime.write_profile(profile, stuck)
        code, data_, _ = self.run_interface("profile", "backup", "--package", PACKAGE, "--library", str(library))
        self.assertEqual((code, data_["reason"]), (REFUSED, "profile-recovery"))
        # ...but a running Lepton process still blocks it.
        live = sp.Popen([sys.executable, "-c", "import time; time.sleep(60)", "lepton-test"])
        self.addCleanup(live.kill)
        runtime.write_profile(profile, dict(stuck, operation=dict(stuck["operation"], pid=live.pid)))
        code, data_, _ = self.run_interface("profile-retention", "remove-canonical", *args)
        self.assertEqual((code, data_["reason"]), (BUSY, "busy"), data_)
        runtime.write_profile(profile, stuck)
        code, plan, result = self.run_interface("profile-retention", "remove-canonical", *args)
        self.assertEqual(code, OK, result.stdout + result.stderr)
        code, _, result = self.run_interface("profile-retention", "remove-canonical", *args,
                                             "--yes", "--expect", plan["digest"])
        self.assertEqual(code, OK, result.stdout + result.stderr)
        self.assertFalse(profile.exists())
        # A linked baked folder: the link goes, its target stays.
        outside = self.work / "outside-baked"
        (outside / "data_overlay").mkdir(parents=True)
        (outside / "data_overlay/keep").write_text("not ours")
        profile = self.legacy_canonical(library)
        shutil.rmtree(profile / "baked")
        (profile / "baked").symlink_to(outside)
        code, plan, result = self.run_interface("profile-retention", "remove-unverified", *args)
        self.assertEqual(code, OK, result.stdout + result.stderr)
        code, _, result = self.run_interface("profile-retention", "remove-unverified", *args,
                                             "--yes", "--expect", plan["digest"])
        self.assertEqual(code, OK, result.stdout + result.stderr)
        self.assertFalse(os.path.lexists(profile))
        self.assertEqual((outside / "data_overlay/keep").read_text(), "not ours")
        # A damaged profile.json.
        profile = self.legacy_canonical(library)
        runtime.profile_json_path(profile).write_text("{not json")
        code, plan, result = self.run_interface("profile-retention", "remove-unverified", *args)
        self.assertEqual(code, OK, result.stdout + result.stderr)
        code, _, result = self.run_interface("profile-retention", "remove-unverified", *args,
                                             "--yes", "--expect", plan["digest"])
        self.assertEqual(code, OK, result.stdout + result.stderr)
        self.assertFalse(profile.exists())

    def test_retained_profile_with_damaged_record_can_still_be_deleted(self):
        import lepton_retained_guard as guards
        library, apk, old, _ = self.other_data_fixture()
        profile = self.profile(PACKAGE, where=library / "compatdata", managed=True, library=library)
        args = ("--library", str(library), "--library-id", "library-1", "--package", PACKAGE)
        code, plan, result = self.run_interface("profile-retention", "uninstall", *args)
        self.assertEqual(code, OK, result.stdout + result.stderr)
        code, _, result = self.run_interface("profile-retention", "uninstall", *args, "--yes", "--expect", plan["digest"])
        self.assertEqual(code, OK, result.stdout + result.stderr)
        record = guards.guard(profile)
        registry = guards.directory() / (record["id"] + ".json")
        (profile / guards.GUARD).write_text(json.dumps(dict(record, package="org.damaged")))
        code, data, _ = self.run_interface("profile-retention", "remove", *args)
        self.assertEqual((code, data["reason"]), (REFUSED, "retained-identity"))
        self.assertIn("unverified App Profile removal", data["message"])
        code, plan, result = self.run_interface("profile-retention", "remove-unverified", *args)
        self.assertEqual(code, OK, result.stdout + result.stderr)
        self.assertIs(plan["plan"]["app_present"], False)
        code, _, result = self.run_interface("profile-retention", "remove-unverified", *args,
                                             "--yes", "--expect", plan["digest"])
        self.assertEqual(code, OK, result.stdout + result.stderr)
        self.assertFalse(profile.exists())
        self.assertFalse(registry.exists())
        self.assertTrue(old.exists())

    def test_damaged_or_awaited_backups_can_be_deleted(self):
        import lepton_migrate as migration
        library = self.library()
        profile = self.profile(PACKAGE, where=library / "compatdata", managed=True, library=library)
        common = ("--library", str(library))
        code, preview, _ = self.run_interface("profile", "backup", "--package", PACKAGE, *common)
        code, backup, result = self.run_interface("profile", "backup", "--package", PACKAGE, *common,
                                                  "--yes", "--expect", preview["digest"])
        self.assertEqual(code, OK, result.stdout)
        damaged = library / ".lepton/backups" / PACKAGE / "20261201T000000Z-damaged"
        (damaged / "baked").mkdir(parents=True)
        (library / ".lepton/backups" / PACKAGE / ".writing.partial").mkdir()
        listed = {item["id"]: item for item in migration.backups(library)}
        self.assertEqual(set(listed), {backup["id"], f"{PACKAGE}/{damaged.name}"})
        self.assertIs(listed[f"{PACKAGE}/{damaged.name}"]["damaged"], True)
        # An unfinished operation that may still want backups no longer blocks deleting them.
        data = runtime.read_profile(profile)
        runtime.write_profile(profile, dict(data, state="migrating",
                                            operation=dict(kind="migrate", pid=999999999, token="t")))
        for key in (f"{PACKAGE}/{damaged.name}", backup["id"]):
            args = ("profile", "delete-backup", "--backup-id", key, *common)
            code, plan, result = self.run_interface(*args)
            self.assertEqual(code, OK, result.stdout + result.stderr)
            self.assertEqual(plan["plan"]["needed_by"], [str(profile)])
            code, _, result = self.run_interface(*args, "--yes", "--expect", plan["digest"])
            self.assertEqual(code, OK, result.stdout + result.stderr)
        self.assertFalse(damaged.exists())
        self.assertFalse(Path(backup["backup"]).exists())
        self.assertTrue(profile.exists())

    def test_checked_base_cleanup_keeps_pinned_base_and_removes_unused_base(self):
        library = self.library()
        profile = self.profile(PACKAGE, where=library / "compatdata", managed=True, library=library)
        store = runtime.library_base_store(library)
        base_id = self.ident["base_id"]
        args = ("base", "remove", str(store), base_id, "--checked", "--library-id", "library-1")
        code, pinned, result = self.run_interface(*args)
        self.assertEqual(code, OK, result.stdout)
        self.assertEqual(pinned["plan"]["references"], [str(profile)])
        code, failure, _ = self.run_interface(*args, "--yes", "--expect", pinned["digest"])
        self.assertEqual((code, failure["reason"]), (REFUSED, "base-dependencies"))
        self.assertTrue((store / base_id).is_dir())
        shutil.rmtree(profile)
        code, unused, result = self.run_interface(*args)
        self.assertEqual(code, OK, result.stdout)
        self.assertEqual(unused["plan"]["references"], [])
        code, removed, result = self.run_interface(*args, "--yes", "--expect", unused["digest"])
        self.assertEqual(code, OK, result.stdout)
        self.assertEqual(removed["state"], "removed")
        self.assertFalse((store / base_id).exists())

    def test_launch_of_a_library_app_refuses_another_profile(self):
        library, apk = self.library_app()
        other = self.work / "profiles/elsewhere"
        for args in (["--profile", str(other)], ["--profile", str(other), "--apply-only"],
                     ["--profile", str(self.work / "data/lepton-compat-data" / PACKAGE)]):
            code, _, result = self.run_interface("launch", *args, str(apk), json_output=False)
            self.assertEqual(code, REFUSED, result.stderr)
            self.assertIn("always uses its own App Profile", result.stderr)
            self.assertIn("Nothing was changed", result.stderr)
        self.assertFalse((self.work / "record.json").exists())
        self.assertFalse((self.work / "profiles").exists())
        self.assertFalse((self.work / "data/lepton-compat-data").exists())
        self.assertFalse((library / "compatdata").exists())
        code, _, result = self.run_interface("launch", "--package", "com.example.other", str(apk), json_output=False)
        self.assertEqual(code, REFUSED, result.stderr)
        self.assertIn("is the Library app com.example.game", result.stderr)

    def test_maintenance_of_other_profiles_still_works_for_a_library_app(self):
        library, apk = self.library_app()
        old = self.profile("old", where=self.work / "data/lepton-compat-data")
        code, data, _ = self.run_interface("check", "--profile", str(old), "--package", PACKAGE)
        self.assertEqual(code, OK, data)
        code, data, _ = self.run_interface("profile", "status", "--profile", str(old))
        self.assertEqual(code, OK, data)
        code, data, _ = self.run_interface("reset", "--profile", str(old))
        self.assertEqual(code, CONFIRM, data)

    def test_an_external_app_with_the_same_package_keeps_its_own_profile(self):
        # Decision 140: App Profiles are independent, also with one package.
        library, _ = self.library_app()
        canonical = library / "compatdata" / PACKAGE
        canonical.mkdir(parents=True)
        external = self.work / "Downloads/game.apk"
        external.parent.mkdir()
        external.write_bytes(b"")
        mine = self.work / "profiles/mine"
        with runtime.profile_lock(canonical):
            record = self.launch("--package", PACKAGE, "--profile", str(mine), str(external))
            self.assertEqual(record["env"]["STEAM_COMPAT_DATA_PATH"], str(mine))
            code, data, _ = self.run_interface("check", "--profile", str(mine), "--package", PACKAGE)
            self.assertEqual((code, data["status"]), (OK, "new"))
        record = self.launch("--package", PACKAGE, str(external))
        self.assertEqual(record["env"]["STEAM_COMPAT_DATA_PATH"], str(self.work / "data/lepton-compat-data" / PACKAGE))

    def test_describe_1_1_fields(self):
        code, data, _ = self.run_interface("describe")
        self.assertEqual(data["interface"], {"major": 1, "minor": 14})
        self.assertIs(data["gapps"], False)
        self.assertEqual(data["form_factor"], "phone")
        for capability in ("describe-1.1", "library-profile", "describe-gapps", "describe-form-factor",
                           "profile-remove-unverified"):
            self.assertIn(capability, data["capabilities"])
        self.assertIn("release", data["android"])
        self.assertIn("translator", data)  # the 1.0 string stays
        self.assertIn("translator_info", data)
        self.assertEqual(data["location"], "other")
        import lepton_interface
        self.assertEqual(lepton_interface.android_release(
            "Linux-PC/aosp_lepton_x86_64/lepton_x86_64:14/AP2A.240805.005.S4/eng.x:userdebug/test-keys"), "14")
        for broken in (None, "", "no colons", "a:b"):
            self.assertIsNone(lepton_interface.android_release(broken))

    def test_translator_info(self):
        import lepton_interface
        with mock.patch.object(lepton_interface, "compat_tool", return_value=self.tool):
            self.assertIsNone(lepton_interface.translator_info(None))
            self.assertIsNone(lepton_interface.translator_info("none"))
            self.assertEqual(lepton_interface.translator_info("ndk"),
                             {"name": "Google NDK translation", "version": None, "revision": None})
            self.assertEqual(lepton_interface.translator_info("leptronator"),
                             {"name": "Leptronator", "version": None, "revision": None})
            provenance = self.tool / "leptronator-provenance"
            provenance.mkdir()
            (provenance / "payload-PROVENANCE.txt").write_text(
                "Source setup:\n  mode=production\n  leptronator=https://example.invalid/l.git " + "a" * 40 + "\n")
            self.assertEqual(lepton_interface.translator_info("leptronator")["revision"], "a" * 40)

    def test_location(self):
        for where, expected in (("data/lepton/compatibilitytools.d", "standalone"), ("steam/compatibilitytools.d", "steam")):
            with self.subTest(where=where):
                tool = fixtures.make_tool(self.work / where, name="lepton_x86_64_place")
                install(tool, self.work)
                if expected == "steam":
                    (tool.parent / "compatibilitytool.vdf").write_text("")
                code, data, result = self.run_interface("describe", tool=tool)
                self.assertEqual(data["location"], expected, result.stderr)

    def test_launch_refuses_an_invalid_package(self):
        code, _, result = self.run_interface("launch", "--package", "not a package", "/x.apk", json_output=False)
        self.assertEqual(code, REFUSED)
        self.assertFalse((self.work / "record.json").exists())

    # ------------------------------------------------------------ sessions

    def test_sessions_lists_none_without_containers(self):
        code, data, _ = self.run_interface("sessions")
        self.assertEqual((code, data["sessions"]), (OK, []))

    def test_stop_names_a_session_that_does_not_exist(self):
        code, data, _ = self.run_interface("stop", "lepton-steamlaunch-123")
        self.assertEqual((code, data["reason"]), (REFUSED, "stop"))
        self.assertIn("No Lepton session named lepton-steamlaunch-123", data["message"])
        self.assertIn("sessions", data["message"])


class Layout(unittest.TestCase):
    def test_registration_layout_has_an_executable_lepton_runtime(self):
        spec = importlib.util.spec_from_loader(
            "register", importlib.machinery.SourceFileLoader("register", str(TOOLS / "lepton-register-tool")))
        register = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(register)
        self.assertIn("compat_tool/tools/lepton_interface.py", register.RUNTIME_INTERFACE)
        self.assertIn("python3 -E", register.RUNTIME_INTERFACE)
        source = (TOOLS / "lepton-register-tool").read_text()
        self.assertIn("root / 'lepton-runtime': (RUNTIME_INTERFACE, 0o755)", source)


if __name__ == "__main__":
    unittest.main()
