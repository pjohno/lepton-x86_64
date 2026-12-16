# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""The built installer in a fresh home: install, upgrade, rollback,
uninstall and purge, the command link rules, and interrupted installs.

Every test builds nothing itself: the class builds the distribution once,
in three versions, and each test gets its own empty HOME.
"""
import fcntl
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

from support import HomeTestCase, ROOT, inventory

from leptron import paths

V1 = (ROOT / "VERSION").read_text().strip()
V2 = "0.1.0-test.2"
V3 = "0.1.0-test.3"


def load_installer():
    spec = importlib.util.spec_from_file_location("leptron_installer_under_test", str(ROOT / "lib/leptron/installer.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build(tree, out, version=None):
    command = [sys.executable, "-I", "-B", str(Path(tree) / "scripts/build-dist.py"), "--out", str(out)]
    if version:
        command += ["--version", version]
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL)


class Installer(HomeTestCase):
    @classmethod
    def setUpClass(cls):
        cls.dist = Path(tempfile.mkdtemp(prefix="dist-"))
        build(ROOT, cls.dist)
        build(ROOT, cls.dist, V2)
        build(ROOT, cls.dist, V3)
        # A different build of V1: same version, other contents.
        tree = cls.dist / "tree"
        shutil.copytree(str(ROOT), str(tree), ignore=shutil.ignore_patterns("__pycache__", "dist"))
        with open(str(tree / "README.md"), "a") as handle:
            handle.write("\nRebuilt.\n")
        cls.rebuilt = cls.dist / "rebuilt"
        build(tree, cls.rebuilt)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(str(cls.dist), ignore_errors=True)

    def setUp(self):
        super().setUp()
        self.env["PATH"] = os.environ.get("PATH", "/usr/bin:/bin")
        self.data = self.home / ".local/share/leptron"
        self.command = self.home / ".local/bin/leptron"

    def reset_home(self):
        for parent, dirs, files in os.walk(str(self.home)):
            for name in dirs:
                path = os.path.join(parent, name)
                if not os.path.islink(path):
                    os.chmod(path, 0o700)
        shutil.rmtree(str(self.home))
        self.home.mkdir()

    def installer(self, version=V1, dist=None):
        return (dist or self.dist) / "leptron-{}.install.sh".format(version)

    def run_installer(self, *args, version=V1, dist=None, env=None, script=None, stdin=None):
        result = subprocess.run(["sh", str(script or self.installer(version, dist))] + [str(a) for a in args],
                                env=env or self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                universal_newlines=True, timeout=120,
                                stdin=stdin if stdin is not None else subprocess.DEVNULL)
        return result.returncode, result.stdout + result.stderr

    def install(self, *args, version=V1, check=0, **kwargs):
        code, out = self.run_installer(*args, version=version, **kwargs)
        if check is not None:
            self.assertEqual(code, check, out)
        return out

    def installed_version(self):
        code, out, err = self.leptron("--version", program=self.command, check=0)
        return out.split()[1]

    def current(self):
        return os.readlink(str(self.data / "current"))

    def make_lepton_tool_link(self):
        tool = self.home / ".local/share/lepton/compatibilitytools.d/lepton_x86_64_t"
        (tool / "compat_tool/tools").mkdir(parents=True)
        (tool / "lepton-runtime").write_text("#!/bin/sh\n")
        target = tool / "compat_tool/tools/leptron"
        target.write_text("#!/bin/sh\necho monolithic\n")
        target.chmod(0o755)
        self.command.parent.mkdir(parents=True, exist_ok=True)
        self.command.symlink_to(target)
        return target


class FreshInstall(Installer):
    def test_install_writes_only_its_own_paths_and_runs(self):
        before = inventory(self.home)
        out = self.install()
        self.assertIn("is installed in", out)
        after = inventory(self.home)
        added = set(after) - set(before)
        allowed_dirs = {".local", ".local/share", ".local/bin"}
        for path in added:
            self.assertTrue(path.startswith(".local/share/leptron") or path in allowed_dirs | {".local/bin/leptron"},
                            path)
        self.assertEqual(self.installed_version(), V1)
        self.assertEqual(self.current(), "versions/" + V1)
        self.assertEqual(os.readlink(str(self.command)), "../share/leptron/current/bin/leptron")

    def test_installed_program_is_read_only_and_recorded(self):
        self.install()
        program = self.data / "versions" / V1
        with self.assertRaises(PermissionError):
            (program / "new-file").write_text("x")
        with self.assertRaises(PermissionError):
            (program / "VERSION").write_text("x")
        record = json.loads((program / "INSTALL-RECORD.json").read_text())
        self.assertEqual(record["version"], V1)
        digest = (self.dist / "leptron-{}.tar.gz.sha256".format(V1)).read_text().split()[0]
        self.assertEqual(record["archive_sha256"], digest)
        self.assertTrue((program / "install.sh").is_file())
        status = self.leptron_json("status", "--json", program=self.command)
        self.assertEqual(status["program"]["mode"], "installed")
        self.assertTrue(status["program"]["active"])
        self.assertEqual(status["command"]["state"], "leptron")

    def test_runs_without_the_distribution_or_source(self):
        dist = self.work / "dist-copy"
        dist.mkdir()
        for name in ("leptron-{}.tar.gz", "leptron-{}.tar.gz.sha256", "leptron-{}.install.sh"):
            shutil.copy2(str(self.dist / name.format(V1)), str(dist / name.format(V1)))
        self.install(dist=dist)
        shutil.rmtree(str(dist))
        self.assertEqual(self.installed_version(), V1)
        for parent, dirs, files in os.walk(str(self.data)):
            for name in files:
                with open(os.path.join(parent, name), "rb") as handle:
                    self.assertNotIn(str(ROOT).encode(), handle.read(), name)
        status = self.leptron_json("status", "--json", program=self.command)
        self.assertEqual(status["program"]["program"], str((self.data / "versions" / V1).resolve()))

    def test_second_install_of_the_same_build_changes_nothing(self):
        self.install()
        before = inventory(self.home)
        self.assertIn("already installed", self.install())
        after = inventory(self.home)
        self.assertEqual({k: v for k, v in after.items() if not k.endswith(".install.lock")},
                         {k: v for k, v in before.items() if not k.endswith(".install.lock")})

    def test_xdg_data_home_is_respected(self):
        data = self.work / "xdg-data"
        env = dict(self.env, XDG_DATA_HOME=str(data))
        self.install(env=env)
        self.assertTrue((data / "leptron/versions" / V1).is_dir())
        self.assertFalse((self.home / ".local/share/leptron").exists())
        code, out, err = self.leptron("--version", program=self.command, env=env, check=0)
        self.assertIn(V1, out)

    def test_installer_and_paths_module_agree(self):
        installer = load_installer()
        env = {"HOME": str(self.home), "XDG_DATA_HOME": "/x/data", "XDG_RUNTIME_DIR": "/run/x"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(installer.data_dir(), str(paths.data_dir()))
            self.assertEqual(installer.command_path(), str(paths.command_path()))
            self.assertEqual([(r, p) for r, p in installer.own_folders()],
                             [(r, str(p)) for r, p in paths.folders()])


class Upgrade(Installer):
    def test_upgrade_rollback_and_prune(self):
        self.install()
        out = self.install(version=V2)
        self.assertIn("The previous version, {}, is kept".format(V1), out)
        self.assertEqual(self.installed_version(), V2)
        self.assertEqual(os.readlink(str(self.data / "previous")), "versions/" + V1)
        self.install("--rollback", version=V2)
        self.assertEqual(self.installed_version(), V1)
        self.assertEqual(os.readlink(str(self.data / "previous")), "versions/" + V2)
        self.install("--rollback", version=V2)
        self.assertEqual(self.installed_version(), V2)
        self.install(version=V3)
        self.assertEqual(sorted(os.listdir(str(self.data / "versions"))), sorted([V1, V2, V3]))
        self.assertIn("Removed: " + V1, self.install("--prune", version=V3))
        self.assertEqual(sorted(os.listdir(str(self.data / "versions"))), sorted([V2, V3]))
        self.assertEqual(self.installed_version(), V3)

    def test_rollback_without_previous_is_refused(self):
        self.install()
        out = self.install("--rollback", check=3)
        self.assertIn("no previous version", out)

    def test_a_different_build_of_the_same_version_needs_reinstall(self):
        self.install()
        before = inventory(self.home)
        code, out = self.run_installer(dist=self.rebuilt)
        self.assertEqual(code, 3, out)
        self.assertIn("--reinstall", out)
        self.assertEqual(inventory(self.home), before)
        self.install("--reinstall", dist=self.rebuilt)
        self.assertIn("Rebuilt.", (self.data / "versions" / V1 / "README.md").read_text())
        self.assertEqual(self.installed_version(), V1)
        self.assertEqual(sorted(os.listdir(str(self.data / "versions"))), [V1])

    def test_interrupted_upgrade_leaves_a_working_version_and_completes_on_rerun(self):
        for stage in ("after-extract", "after-move", "after-swap", "after-link"):
            with self.subTest(stage=stage):
                self.reset_home()
                self.install()
                env = dict(self.env, LEPTRON_TEST_FAIL_AT=stage)
                code, out = self.run_installer(version=V2, env=env)
                self.assertEqual(code, 70, out)
                self.assertIn(self.installed_version(), (V1, V2))
                self.install(version=V2)
                self.assertEqual(self.installed_version(), V2)
                leftovers = [n for n in os.listdir(str(self.data / "versions")) if n.startswith(".")]
                self.assertEqual(leftovers, [])

    def test_concurrent_installation_is_refused_as_busy(self):
        self.install()
        with open(str(self.data / ".install.lock"), "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            code, out = self.run_installer(version=V2)
        self.assertEqual(code, 4, out)
        self.assertIn("Another Leptron installation", out)
        self.assertEqual(self.installed_version(), V1)


class Archive(Installer):
    def copy_dist(self):
        dist = self.work / "dist"
        shutil.copytree(str(self.dist), str(dist), ignore=shutil.ignore_patterns("tree", "rebuilt"))
        return dist

    def test_tampered_archive_is_refused_before_any_change(self):
        dist = self.copy_dist()
        archive = dist / "leptron-{}.tar.gz".format(V1)
        data = bytearray(archive.read_bytes())
        data[len(data) // 2] ^= 0xFF
        archive.write_bytes(bytes(data))
        code, out = self.run_installer(dist=dist)
        self.assertEqual(code, 3, out)
        self.assertIn("not the archive this installer was built for", out)
        self.assertEqual(os.listdir(str(self.home)), [])

    def test_sidecar_must_match_and_archive_must_exist(self):
        dist = self.copy_dist()
        sidecar = dist / "leptron-{}.tar.gz.sha256".format(V1)
        sidecar.write_text("0" * 64 + "  leptron.tar.gz\n")
        self.assertEqual(self.run_installer(dist=dist)[0], 3)
        sidecar.unlink()
        (dist / "leptron-{}.tar.gz".format(V1)).unlink()
        code, out = self.run_installer(dist=dist)
        self.assertEqual(code, 3)
        self.assertIn("Archive not found", out)
        self.assertEqual(os.listdir(str(self.home)), [])

    def test_unsafe_members_are_refused(self):
        installer = load_installer()
        top = "leptron-" + V1
        cases = {
            "escape": lambda a: a.addfile(tarfile.TarInfo(top + "/../evil"), io.BytesIO(b"")),
            "absolute": lambda a: a.addfile(tarfile.TarInfo("/etc/evil"), io.BytesIO(b"")),
            "other-top": lambda a: a.addfile(tarfile.TarInfo("other/file"), io.BytesIO(b"")),
            "symlink": lambda a: a.addfile(self.link_info(top + "/bin/leptron", "/bin/sh")),
            "device": lambda a: a.addfile(self.device_info(top + "/dev")),
        }
        for name, add in cases.items():
            with self.subTest(name=name):
                path = self.work / (name + ".tar.gz")
                with tarfile.open(str(path), "w:gz") as archive:
                    add(archive)
                with self.assertRaises(installer.Refused):
                    installer.extract(str(path), str(self.work / ("x-" + name)), V1)
                self.assertFalse((self.work / "evil").exists())

    @staticmethod
    def link_info(name, target):
        info = tarfile.TarInfo(name)
        info.type = tarfile.SYMTYPE
        info.linkname = target
        return info

    @staticmethod
    def device_info(name):
        info = tarfile.TarInfo(name)
        info.type = tarfile.CHRTYPE
        return info

    def test_manifest_must_match_exactly(self):
        installer = load_installer()
        folder = self.work / "program"
        folder.mkdir()
        (folder / "a").write_text("a")
        import hashlib
        digest = hashlib.sha256(b"a").hexdigest()
        (folder / "MANIFEST.sha256").write_text("{}  a\n".format(digest))
        installer.verify_manifest(str(folder))
        (folder / "extra").write_text("x")
        with self.assertRaises(installer.Refused):
            installer.verify_manifest(str(folder))
        (folder / "extra").unlink()
        (folder / "a").write_text("b")
        with self.assertRaises(installer.Refused):
            installer.verify_manifest(str(folder))


class CommandLink(Installer):
    def test_lepton_tool_command_is_kept_by_default(self):
        target = self.make_lepton_tool_link()
        out = self.install()
        self.assertIn("left as it is: it is a Lepton Runtime's own leptron command", out)
        self.assertIn("--take-over-command", out)
        self.assertEqual(os.readlink(str(self.command)), str(target))
        self.assertEqual(self.current(), "versions/" + V1)
        code, out, err = self.leptron("status", "--json", program=self.data / "current/bin/leptron", check=0)
        self.assertEqual(json.loads(out)["command"]["state"], "lepton-runtime")

    def test_take_over_records_and_uninstall_restores(self):
        target = self.make_lepton_tool_link()
        out = self.install("--take-over-command")
        self.assertIn("uninstalling Leptron restores it", out)
        self.assertEqual(self.installed_version(), V1)
        record = json.loads((self.data / "command.json").read_text())
        self.assertEqual(record["replaced_target"], str(target))
        self.assertEqual(record["replaced_state"], "lepton-runtime")
        # An upgrade keeps the original record.
        self.install(version=V2)
        out = self.install("--uninstall", version=V2)
        self.assertIn("points to {} again".format(target), out)
        self.assertEqual(os.readlink(str(self.command)), str(target))
        self.assertTrue(target.is_file())

    def test_dangling_link_needs_take_over(self):
        self.command.parent.mkdir(parents=True)
        self.command.symlink_to(self.home / "removed/leptron")
        out = self.install()
        self.assertIn("it is a broken link", out)
        self.assertEqual(os.readlink(str(self.command)), str(self.home / "removed/leptron"))
        self.install("--take-over-command")
        self.assertEqual(self.installed_version(), V1)
        self.install("--uninstall")
        self.assertEqual(os.readlink(str(self.command)), str(self.home / "removed/leptron"))

    def test_another_programs_command_is_never_replaced(self):
        self.command.parent.mkdir(parents=True)
        for kind in ("file", "link"):
            with self.subTest(kind=kind):
                if os.path.lexists(str(self.command)):
                    self.command.unlink()
                other = self.home / "other-leptron"
                other.write_text("#!/bin/sh\n")
                if kind == "file":
                    shutil.copy(str(other), str(self.command))
                else:
                    self.command.symlink_to(other)
                before = inventory(self.home)
                code, out = self.run_installer("--take-over-command")
                self.assertEqual(code, 3, out)
                self.assertIn("never replaces it", out)
                self.assertEqual(inventory(self.home), before)
                out = self.install()
                self.assertIn("it belongs to another program", out)
                self.assertEqual(inventory(self.home)[".local/bin/leptron"], before[".local/bin/leptron"])
                self.install("--uninstall")
                self.assertEqual(inventory(self.home)[".local/bin/leptron"], before[".local/bin/leptron"])

    def test_unwritable_command_folder_installs_without_the_command(self):
        self.command.parent.mkdir(parents=True)
        self.command.parent.chmod(0o555)
        self.addCleanup(self.command.parent.chmod, 0o755)
        out = self.install()
        self.assertIn("its folder is not writable", out)
        self.assertFalse(os.path.lexists(str(self.command)))
        code, out, err = self.leptron("--version", program=self.data / "current/bin/leptron", check=0)
        self.assertIn(V1, out)


class Uninstall(Installer):
    def test_uninstall_returns_home_to_its_previous_state(self):
        for folder in (".local/bin", ".local/share"):
            (self.home / folder).mkdir(parents=True, exist_ok=True)
        before = inventory(self.home)
        self.install()
        self.install(version=V2)
        # The installed copy of the installer works without the distribution.
        script = self.data / "versions" / V2 / "install.sh"
        code, out = self.run_installer("--uninstall", script=script)
        self.assertEqual(code, 0, out)
        self.assertEqual(inventory(self.home), before)

    def test_uninstall_keeps_settings_without_purge(self):
        self.install()
        settings = self.home / ".config/leptron/settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text("{}")
        self.install("--uninstall")
        self.assertTrue(settings.is_file())
        self.assertFalse(os.path.lexists(str(self.command)))
        self.assertFalse((self.data / "versions").exists())

    def test_uninstall_when_nothing_is_installed(self):
        self.assertIn("uninstalled", self.install("--uninstall"))

    def test_usage(self):
        for args in (["--bogus"], ["--yes"], ["--purge"], ["--uninstall", "--yes"], ["--rollback", "--prune"],
                     ["--rollback", "archive.tar.gz"], ["a", "b"]):
            with self.subTest(args=args):
                self.assertEqual(self.run_installer(*args)[0], 2)
        self.assertIn(V1, self.install("--version"))
        self.assertIn("--take-over-command", self.install("--help"))

    def test_root_is_refused(self):
        installer = load_installer()
        with mock.patch.object(installer.os, "geteuid", return_value=0), \
                mock.patch.dict(os.environ, {"HOME": str(self.home)}):
            self.assertEqual(installer.main(["install.sh", "--uninstall"]), 3)


class Purge(Installer):
    def populate(self):
        """Leptron's own folders, and the things purge must never touch."""
        for folder in (".config/leptron", ".local/state/leptron/logs", ".cache/leptron/downloads"):
            (self.home / folder).mkdir(parents=True)
            (self.home / folder / "file").write_text("leptron's")
        (self.data / "records").mkdir(parents=True)
        library = self.home / "Android_Library"
        (library / "compatdata/com.example/baked").mkdir(parents=True)
        (library / ".lepton-library.json").write_text("{}")
        tool = self.home / ".local/share/lepton/compatibilitytools.d/lepton_x86_64_t"
        tool.mkdir(parents=True)
        (tool / "lepton-runtime").write_text("")
        profile = self.home / ".local/share/lepton-compat-data/com.example/baked"
        profile.mkdir(parents=True)
        (profile / "profile.json").write_text("{}")
        (self.home / ".config/other.conf").write_text("other")
        (self.home / ".steam").mkdir()

    def others(self):
        return {k: v for k, v in inventory(self.home).items()
                if not any(k == p or k.startswith(p + "/") for p in
                           (".config/leptron", ".local/share/leptron", ".local/state/leptron", ".cache/leptron",
                            ".local/bin/leptron"))}

    def test_purge_needs_confirmation(self):
        self.install()
        self.populate()
        before = inventory(self.home)
        code, out = self.run_installer("--uninstall", "--purge")
        self.assertEqual(code, 3, out)
        self.assertIn("typed confirmation", out)
        self.assertEqual(inventory(self.home), before)

    def test_purge_removes_only_leptrons_folders(self):
        self.install()
        self.populate()
        others = self.others()
        out = self.install("--uninstall", "--purge", "--yes")
        self.assertIn("Removed:", out)
        for folder in (".config/leptron", ".local/share/leptron", ".local/state/leptron", ".cache/leptron"):
            self.assertFalse(os.path.lexists(str(self.home / folder)), folder)
        self.assertFalse(os.path.lexists(str(self.command)))
        self.assertEqual(self.others(), others)

    def test_purge_refuses_folders_holding_libraries_tools_or_profiles(self):
        self.install()
        for marker in ("Library/.lepton-library.json", "tool/lepton-runtime", "p/baked/profile.json",
                       "x/compatdata/a", "t/toolmanifest.vdf"):
            with self.subTest(marker=marker):
                shutil.rmtree(str(self.home / ".config/leptron"), ignore_errors=True)
                path = self.home / ".config/leptron" / marker
                path.parent.mkdir(parents=True)
                path.write_text("")
                before = inventory(self.home)
                code, out = self.run_installer("--uninstall", "--purge", "--yes")
                self.assertEqual(code, 3, out)
                self.assertIn("Nothing was removed", out)
                self.assertEqual(inventory(self.home), before)
                self.assertEqual(self.installed_version(), V1)

    def test_purge_refuses_a_library_inside_the_data_folder(self):
        self.install()
        (self.data / "Android_Library").mkdir()
        (self.data / "Android_Library/.lepton-library.json").write_text("{}")
        before = inventory(self.home)
        code, out = self.run_installer("--uninstall", "--purge", "--yes")
        self.assertEqual(code, 3, out)
        self.assertEqual(inventory(self.home), before)

    def test_purge_removes_downloaded_bundles_in_its_cache(self):
        self.install()
        downloads = self.home / ".cache/leptron/downloads/0.5.1"
        downloads.mkdir(parents=True)
        (downloads / "lepton-x86_64-v0.5.1.tar.gz").write_text("archive")
        (downloads / "lepton-x86_64-v0.5.1.install.sh").write_text("#!/bin/sh\n")
        self.install("--uninstall", "--purge", "--yes")
        self.assertFalse(os.path.lexists(str(self.home / ".cache/leptron")))

    def test_purge_refuses_a_folder_overlapping_leptons_own(self):
        # XDG_CACHE_HOME inside Lepton's data folder puts Leptron's cache
        # within the standalone Runtimes' folder: refuse, remove nothing.
        self.install()
        lepton = self.home / ".local/share/lepton"
        (lepton / "leptron").mkdir(parents=True)
        (lepton / "leptron/file").write_text("x")
        env = dict(self.env, XDG_CACHE_HOME=str(lepton))
        before = inventory(self.home)
        code, out = self.run_installer("--uninstall", "--purge", "--yes", env=env)
        self.assertEqual(code, 3, out)
        self.assertIn("overlaps Lepton's own folder", out)
        self.assertEqual(inventory(self.home), before)

    def test_purge_refuses_a_linked_folder_and_keeps_its_target(self):
        self.install()
        elsewhere = self.home / "my-cache"
        elsewhere.mkdir()
        (elsewhere / "precious").write_text("keep")
        (self.home / ".cache").mkdir()
        (self.home / ".cache/leptron").symlink_to(elsewhere)
        code, out = self.run_installer("--uninstall", "--purge", "--yes")
        self.assertEqual(code, 3, out)
        self.assertIn("is a link", out)
        self.assertEqual((elsewhere / "precious").read_text(), "keep")
        self.assertEqual(self.installed_version(), V1)

    def test_confirmation_word(self):
        installer = load_installer()
        with mock.patch.object(installer.sys, "stdin") as stdin, mock.patch.object(installer.sys, "stdout"):
            stdin.isatty.return_value = True
            stdin.readline.return_value = "purge\n"
            self.assertTrue(installer.confirm("?", "purge", False))
            stdin.readline.return_value = "yes\n"
            self.assertFalse(installer.confirm("?", "purge", False))

    def test_installed_inspection_uses_static_reader_without_build_tools(self):
        self.install()
        import zipfile

        commands = self.work / "commands"
        commands.mkdir()
        (commands / "python3").symlink_to(sys.executable)
        env = dict(self.env, PATH=str(commands))
        fixtures = ROOT / "tests/fixtures/labels"
        def inspect(path, *options, check=0):
            return self.leptron_json("inspect", path, *options, "--json", program=self.command, env=env, check=check)
        base = inspect(fixtures / "base.apk")["data"]
        self.assertEqual((base["package"], base["name"], base["name_source"]),
                         ("org.lepton.label_fixture", "Example Library", "base"))
        self.assertEqual((base["launcher_label"], base["version_name"], base["version_name_source"]),
                         ("Example Launcher", "Release 42", "base"))
        literal = inspect(fixtures / "literal.apk")["data"]
        self.assertEqual((literal["name"], literal["name_source"], literal["launcher_label"],
                          literal["launcher_label_source"]),
                         ("Literal application", "literal", "Alias override", "literal"))
        self.assertEqual(literal["package"], base["package"])
        for suffix in ("apkm", "xapk"):
            archive = self.work / f"package.{suffix}"
            with zipfile.ZipFile(archive, "w") as stream:
                stream.write(fixtures / "base.apk", "base.apk")
                stream.write(fixtures / "fr.apk", "fr.apk")
                if suffix == "xapk":
                    stream.writestr("Android/obb/org.lepton.label_fixture/main.42.org.lepton.label_fixture.obb", b"obb")
            self.assertEqual(inspect(archive)["data"]["name"], "Example Library")
            localized = inspect(archive, "--locale", "fr-CA")["data"]
            self.assertEqual(localized["package"], base["package"])
            self.assertEqual((localized["name"], localized["name_source"], localized["launcher_label"]),
                             ("Bibliothèque exemple", "split:fr.apk", "Lanceur exemple"))
            self.assertEqual(inspect(archive, "--locale", "de-DE")["data"]["name"], "Example Library")
            self.assertEqual(localized["splits"], {"fr.apk": "config.fr"})
            self.assertEqual(len(localized["obbs"]), int(suffix == "xapk"))

        malformed = self.work / "malformed.apk"
        malformed.write_text("not a ZIP")
        self.assertEqual(inspect(malformed, check=3)["reason"], "invalid-package")
        corrupt = self.work / "corrupt-table.apk"
        with zipfile.ZipFile(fixtures / "base.apk") as source, zipfile.ZipFile(corrupt, "w") as out:
            out.writestr("AndroidManifest.xml", source.read("AndroidManifest.xml"))
            out.writestr("resources.arsc", b"broken table")
        fallback = inspect(corrupt)["data"]
        self.assertEqual((fallback["name"], fallback["name_source"]), (base["package"], "package"))
        self.assertTrue(fallback["resources_incomplete"])
        self.assertEqual(inspect(fixtures / "base.apk", "--locale", "invalid_locale", check=3)["reason"],
                         "invalid-package")
        for names in (("../evil.apk",), ("base.apk", "BASE.APK"), ("nested/base.apk",)):
            archive = self.work / "unsafe.apkm"
            with zipfile.ZipFile(archive, "w") as stream:
                for name in names:
                    stream.write(fixtures / "base.apk", name)
            self.assertEqual(inspect(archive, check=3)["reason"], "invalid-package")
        self.assertFalse((self.work / "evil.apk").exists())

    def transaction_cli(self):
        self.install()
        commands = self.work / "isolated-commands"
        commands.mkdir()
        (commands / "python3").symlink_to(sys.executable)
        env = dict(self.env, PATH=str(commands))

        def call(*args, check=0):
            return self.leptron_json(*args, "--json", program=self.command, env=env, check=check)

        root = self.home / "Android_Library"
        call("library", "create", root)
        return call, root

    def test_installed_library_transactions_and_preservation(self):
        call, root = self.transaction_cli()
        package = "org.lepton.label_fixture"
        fixtures = ROOT / "tests/fixtures/labels"
        base, changed = fixtures / "base.apk", fixtures / "literal.apk"
        before = inventory(root)
        plan = call("install", base, "--name", package, "--dry-run")
        self.assertEqual(plan["signature_verification"], "unverified")
        self.assertEqual(inventory(root), before)
        self.assertEqual(call("install", base, "--yes", check=3)["reason"], "unverified-signature")
        result = call("install", base, "--accept-unverified", "--name", package, "--expect", plan["plan"])
        self.assertEqual(result["state"], "stored")
        app = root / package
        apk_path = app / (package + ".apk")
        self.assertEqual(apk_path.read_bytes(), base.read_bytes())
        preview = call("update", changed, "--dry-run")
        self.assertTrue(preview["same_version_replacement"])
        args = ("update", changed, "--replace-same-version", "--accept-unverified", "--yes")
        self.assertEqual(call(*args, check=3)["reason"], "confirmation-required")
        self.assertEqual(call(*args, "--expect", preview["plan"])["state"], "staged")
        self.assertEqual(apk_path.read_bytes(), base.read_bytes())
        cancellation = call("update", package, "--cancel", "--dry-run")
        call("update", package, "--cancel", "--yes", "--expect", cancellation["plan"])
        self.assertFalse((app / ".candidate").exists())
        preview = call("update", changed, "--dry-run")
        call(*args, "--expect", preview["plan"])
        (app / ".candidate").rename(app / ".update")
        damaged = call("info", package)["app"]
        self.assertEqual(damaged["state"], "repair-required")
        repair = call("library", "repair", package, "--dry-run")
        self.assertEqual(repair["state"], "would-repair")
        call("library", "repair", package, "--yes", "--expect", repair["plan"])
        self.assertEqual(apk_path.read_bytes(), changed.read_bytes())
        self.assertEqual(call("info", package)["app"]["display_metadata"]["name"]["source"], "user")
        restore = call("update", package, "--restore-apk", "--dry-run")
        call("update", package, "--restore-apk", "--yes", "--expect", restore["plan"])
        self.assertEqual(apk_path.read_bytes(), base.read_bytes())
        data = root / "compatdata" / package / "baked"
        data.mkdir(parents=True)
        (data / "user-data").write_bytes(b"keep")
        restore = call("update", package, "--restore-apk", "--dry-run")
        self.assertEqual(call("update", package, "--restore-apk", "--yes", "--expect", restore["plan"],
                              check=3)["reason"], "runtime-safety-deferred")
        self.assertEqual(call("reinstall", package)["state"], "reinstall-scheduled")
        self.assertEqual(call("reinstall", package)["state"], "unchanged")
        self.assertEqual((data / "user-data").read_bytes(), b"keep")

    def test_installed_xapk_import_and_bulk_metadata_adoption(self):
        import zipfile

        call, root = self.transaction_cli()
        package = "org.lepton.label_fixture"
        fixtures = ROOT / "tests/fixtures/labels"
        file = self.work / "fixture.xapk"
        asset = f"main.42.{package}.obb"
        with zipfile.ZipFile(file, "w") as stream:
            stream.write(fixtures / "base.apk", package + ".apk")
            stream.write(fixtures / "fr.apk", "config.fr.apk")
            stream.writestr(f"Android/obb/{package}/{asset}", b"asset")
        call("install", file, "--accept-unverified")
        app = root / package
        wrapper = app / (package + ".apkm")
        original = wrapper.read_bytes()
        with zipfile.ZipFile(wrapper) as stream:
            self.assertEqual(stream.read("base.apk"), (fixtures / "base.apk").read_bytes())
            self.assertEqual(stream.read("split_config.fr.apk"), (fixtures / "fr.apk").read_bytes())
        config_path = app / "config.json"
        settings = json.loads(config_path.read_text())
        settings.pop("display_metadata")
        settings.update(name=package, version_name="", unknown={"keep": True})
        config_path.write_text(json.dumps(settings))
        preview = call("library", "refresh-metadata", "--all", "--dry-run", "--locale", "fr-CA")
        self.assertEqual(set(preview["apps"][0]["changes"]), {"version_name"})
        self.assertEqual(preview["apps"][0]["ambiguous_name"]["to"], "Bibliothèque exemple")
        options = ("library", "refresh-metadata", "--all", "--adopt-unresolved", "--locale", "fr-CA")
        preview = call(*options, "--dry-run")
        self.assertEqual(set(preview["apps"][0]["changes"]), {"name", "version_name"})
        self.assertEqual(call(*options, "--yes", check=3)["reason"], "confirmation-required")
        self.assertEqual(call(*options, "--yes", "--expect", preview["plan"])["apps"][0]["state"], "refreshed")
        self.assertEqual(call(*options, "--dry-run")["apps"][0]["state"], "unchanged")
        result = call("info", package)["app"]
        self.assertEqual(result["name"], "Bibliothèque exemple")
        self.assertEqual(result["stored"]["revision"], settings["revision"])
        self.assertEqual(json.loads(config_path.read_text())["unknown"], {"keep": True})
        self.assertEqual(wrapper.read_bytes(), original)
        self.assertEqual((app / "obb" / asset).read_bytes(), b"asset")

    def test_xapk_with_a_corrupt_obb_cannot_publish(self):
        import zipfile

        call, root = self.transaction_cli()
        package = "org.lepton.label_fixture"
        file = self.work / "bad-obb.xapk"
        contents = b"private fixture OBB bytes"
        with zipfile.ZipFile(file, "w") as stream:
            stream.write(ROOT / "tests/fixtures/labels/base.apk", package + ".apk")
            stream.writestr(f"main.42.{package}.obb", contents)
        file.write_bytes(file.read_bytes().replace(contents, b"x" * len(contents)))
        before = inventory(root)
        refused = call("install", file, "--accept-unverified", check=3)
        self.assertIn("unreadable APK or OBB data", refused["message"])
        self.assertEqual(inventory(root), before)
