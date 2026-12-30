#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""A runtime-only Lepton tool: every Leptron (management) file physically
removed, as FILE-OWNERSHIP.tsv classifies them (Phase 2b). What remains must
import nothing that is gone, except the documented exceptions below. Its
interface, Library launch routing, staged update, reset and base recovery
must still work, with management modules impossible to import. Since Phase
3g, the management front ends are not shipped at all (ShippedTool).
Disposable fixtures only; real Android runs are in the Phase 2b report."""
import ast
import contextlib
import importlib.abc
import importlib.machinery
import importlib.util
import io
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "compat_tool/tools"

# Leptron's files, the redundant ones and management parts of mixed files
# (FILE-OWNERSHIP.tsv), plus build infrastructure no launch uses.
MANAGEMENT = {
    "completions", "lepton-add-game-gui", "lepton_games.py", "lepton-google-game-gui", "lepton-google-play-gui",
    "lepton_guided_install.py", "lepton-manage-games", "lepton_menu.py", "lepton-release-manager",
    "lepton_retention.py", "lepton_standalone.py", "lepton-steam-account.sh", "lepton_steam.py",
    "lepton_storage.py", "lepton_tool_health.py", "leptron", "leptron_completion.py",
    "lepton-desktop-launch", "lepton_install_choices.py", "lepton_legacy_tools.py", "lepton_clean_slate.py",
    "android_library.py", "android_profiles.py", "lepton-add-game", "lepton-manage-installs",
    "lepton-install-bundle", "lepton-play",
}
# Management files the Runtime still ships on purpose (Phase 3g.2): the
# installer and the install-time operations it uses, the old default's
# recovery, and the legacy release manager for installs that have it.
KEPT = {"lepton-install-bundle", "lepton-manage-installs", "lepton_legacy_tools.py", "lepton-release-manager"}
# Menu entries of the removed front ends; the Runtime must not send people
# to them.
REMOVED_ENTRIES = ("Leptron: Manage Games", "Leptron: Install Game", "Leptron: Check Graphics",
                   "Leptron: Tool Update", "Leptron: Add to Steam")
# Build and packaging tools that stay in the tool folder but never run at
# launch; they may still use management modules until extraction (Phase 3).
BUILD_TOOLS = {"lepton-customize", "lepton_customize_package.py", "lepton_customize_inject.py",
               "lepton_customize_tv.py",
               "lepton-compare-bundles"}
# (file, module it imports that a runtime-only tool lacks): why it is safe.
# Empty since Phase 3g.2: the removal check reads the Runtime's own inventory
# (lepton_installs, lepton_steam_inventory, lepton_profile_inventory).
EXCEPTIONS = {}
# (runtime file, management file it names by path): why it is allowed. A path
# is not an import, so the import checks above cannot see it (the migration
# boot of a6f1ab9 was such a case). Each entry names the phase that removes it.
PATH_EXCEPTIONS = {
    ("lepton_migrate.py", "lepton-play"): "the destination tool's own file, for tools from before interface 1.0",
}

spec = importlib.util.spec_from_file_location("base_preservation", ROOT / "tests/test-base-preservation.py")
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)


def module_name(path):
    return path.stem if path.suffix == ".py" else path.name


def python_files(directory):
    for path in sorted(directory.iterdir()):
        if path.is_file() and (path.suffix == ".py" or (not path.suffix and path.read_bytes()[:64].startswith(b"#!")
                                                        and b"python" in path.read_bytes()[:64])):
            yield path


def imports_of(path, names):
    """Tool modules PATH imports anywhere (also inside functions), or loads
    by file name."""
    text = path.read_text()
    found = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names if alias.name in names)
        elif isinstance(node, ast.ImportFrom) and node.module in names:
            found.add(node.module)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and "importlib" in text:
            candidate = node.value[:-3] if node.value.endswith(".py") else node.value
            if candidate in names and candidate != module_name(path):
                found.add(candidate)
    return found


def strip(tools):
    for name in MANAGEMENT:
        path = tools / name
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()


class Blocker(importlib.abc.MetaPathFinder):
    def __init__(self, names):
        self.names = names

    def find_spec(self, name, path=None, target=None):
        if name in self.names:
            raise ImportError(f"management module {name} imported by the runtime")
        return None


class ShippedTool(unittest.TestCase):
    """Phase 3g: nothing management is shipped beyond KEPT."""

    def test_removed_management_files_are_not_in_the_source(self):
        present = sorted(name for name in MANAGEMENT - KEPT if os.path.lexists(TOOLS / name))
        self.assertEqual(present, [])
        # The old top-level CLI (3g.1); a checkout may keep untracked caches.
        left = [str(path) for path in (ROOT / "leptron").rglob("*")
                if path.is_file() and "__pycache__" not in path.parts]
        self.assertEqual(left, [])

    def test_bundle_manifest_lists_no_removed_management_file(self):
        shipped = json.loads((ROOT / "image-14/scripts/lib/host-tools.json").read_text())
        self.assertEqual(sorted(set(shipped) & (MANAGEMENT - KEPT)), [])
        self.assertEqual(sorted(name for name in shipped if not (TOOLS / name).exists()), [])

    def test_nothing_shipped_names_a_removed_menu_entry(self):
        files = [path for path in TOOLS.iterdir() if path.is_file() and path.name not in KEPT]
        files += [path for path in (ROOT / "compat_tool/liblepton").rglob("*") if path.is_file()]
        files += [ROOT / "compat_tool/lepton-x86_64-entry", ROOT / "compat_tool/lepton"]
        found = []
        for path in files:
            try:
                text = path.read_text()
            except (UnicodeDecodeError, OSError):
                continue
            found += [f"{path.name}: {entry}" for entry in REMOVED_ENTRIES if entry in text]
        self.assertEqual(found, [])


class StaticDependencies(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, ignore_errors=True)
        self.tools = self.work / "tools"
        shutil.copytree(TOOLS, self.tools, symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
        strip(self.tools)

    def test_management_files_are_gone(self):
        left = sorted(name for name in MANAGEMENT if os.path.lexists(self.tools / name))
        self.assertEqual(left, [])

    def test_what_remains_imports_only_what_remains(self):
        everything = {module_name(path) for path in python_files(TOOLS)}
        remaining = {module_name(path) for path in python_files(self.tools)}
        missing, used = [], set()
        for path in python_files(self.tools):
            if path.name in BUILD_TOOLS:
                continue
            for target in imports_of(path, everything) - remaining:
                if (module_name(path), target) in EXCEPTIONS:
                    used.add((module_name(path), target))
                else:
                    missing.append(f"{path.name} imports {target}")
        self.assertEqual(sorted(missing), [], "a runtime-only tool would fail to import these")
        self.assertEqual(sorted(set(EXCEPTIONS) - used), [], "remove exceptions that no longer exist")

    def test_no_runtime_file_names_a_management_file_by_path(self):
        names = {name for name in MANAGEMENT if name not in ("leptron", "completions")}
        # Build tools may use management files until Phase 3 (BUILD_TOOLS).
        files = [path for path in self.tools.iterdir() if path.is_file() and path.name not in BUILD_TOOLS]
        files += [path for path in (ROOT / "compat_tool/liblepton").rglob("*")
                  if path.is_file() and (path.suffix in (".sh", ".py") or path.name == "lepton")]
        files += [ROOT / "compat_tool/lepton-x86_64-entry", ROOT / "compat_tool/lepton"]
        found = set()
        for path in files:
            try:
                text = path.read_text()
            except (UnicodeDecodeError, OSError):
                continue
            if not (path.suffix in (".py", ".sh") or text.startswith("#!")):
                continue
            for name in names:
                # NAME right after a path separator: "/NAME", "/ 'NAME'".
                if re.search(r"/\s*['\"]?" + re.escape(name) + r"(?![\w.-])", text):
                    found.add((path.name, name))
        self.assertEqual(found, set(PATH_EXCEPTIONS))

    def test_runtime_dialogs_do_not_assume_leptron(self):
        """R12: what the runtime shows a player names Lepton, and never offers
        a Leptron menu entry as the only remedy."""
        found = []
        roots = [self.tools, ROOT / "compat_tool/liblepton", ROOT / "compat_tool/lepton"]
        for root in roots:
            paths = [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file())
            for path in paths:
                if path.name in BUILD_TOOLS or path.suffix not in ("", ".py", ".sh"):
                    continue
                try:
                    text = path.read_text()
                except UnicodeDecodeError:
                    continue
                for number, line in enumerate(text.splitlines(), 1):
                    if re.search(r"--title=Leptron|Dialogs\([^,]+,\s*'Leptron", line):
                        found.append(f"{path.name}:{number}: {line.strip()}")
                    if re.search(r'with \\"Leptron: Tool Update\\"', line) and "if Leptron" not in line:
                        found.append(f"{path.name}:{number}: {line.strip()}")
        self.assertEqual(found, [])

    def test_every_runtime_module_imports_without_management(self):
        modules = ["lepton_interface", "lepton_launch", "lepton_runtime", "lepton_reset", "lepton_import",
                   "lepton_migrate", "lepton_lifecycle", "lepton_session_recovery", "lepton_stale_resources",
                   "lepton_dialogs", "lepton_host", "lepton_library_core", "lepton_google",
                   "lepton_installs", "lepton_steam_inventory", "lepton_profile_inventory"]
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import importlib\n"
                "for name in sys.argv[2:]: importlib.import_module(name)\n"
                "from importlib.machinery import SourceFileLoader\n"
                "SourceFileLoader('helper', sys.argv[1] + '/android-library-runtime').load_module()\n")
        result = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(self.tools), *modules],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)


class RuntimeOnlyTool(unittest.TestCase):
    """The stripped tool, driven with management modules unimportable."""

    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(self.cleanup)
        if not fixtures.xattrs_supported(self.work):
            self.skipTest("this filesystem has no user extended attributes")
        self.tool = fixtures.make_tool(self.work / "data", name="lepton_x86_64_runtime_only")
        shutil.copytree(TOOLS, self.tool / "tools", symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
        strip(self.tool / "tools")
        podman = self.work / "podman"
        podman.write_text("#!/bin/sh\necho '[]'\n")
        podman.chmod(0o755)
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(("LEPTON_", "STEAM"))}
        self.env.update(HOME=str(self.work), XDG_DATA_HOME=str(self.work / "data"),
                        XDG_CACHE_HOME=str(self.work / "cache"), XDG_CONFIG_HOME=str(self.work / "config"),
                        LEPTON_PODMAN=str(podman))
        patcher = mock.patch.dict(os.environ, self.env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Fresh imports from the stripped tool only; management cannot load.
        saved_path, saved_modules = list(sys.path), dict(sys.modules)
        tool_names = {module_name(path) for path in python_files(TOOLS)}
        for name in tool_names:
            sys.modules.pop(name, None)
        sys.path[:] = [str(self.tool / "tools")] + [p for p in sys.path if Path(p).resolve() != TOOLS]
        blocker = Blocker({module_name(Path(name)) for name in MANAGEMENT})
        sys.meta_path.insert(0, blocker)

        def restore():
            sys.meta_path.remove(blocker)
            sys.path[:] = saved_path
            for name in tool_names:
                sys.modules.pop(name, None)
            sys.modules.update(saved_modules)
        self.addCleanup(restore)
        import lepton_runtime
        self.runtime = lepton_runtime
        self.ident = lepton_runtime.identity(self.tool)

    def cleanup(self):
        for parent, dirs, files in os.walk(self.work):
            for name in dirs + files:
                path = os.path.join(parent, name)
                if not os.path.islink(path):
                    os.chmod(path, 0o700)
        shutil.rmtree(self.work, ignore_errors=True)

    def interface(self, *args):
        import lepton_interface
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = lepton_interface.main(["--json", *args])
        return code, json.loads(out.getvalue())

    def library(self):
        """A library with one app, made as Leptron's import leaves it."""
        import lepton_library_core as core
        root = self.work / "Library"
        package = "com.example.game"
        (root / package).mkdir(parents=True)
        (root / core.MARKER).write_text(json.dumps(dict(schema_version=1, id="library-1")))
        apk = root / package / (package + ".apk")
        apk.write_bytes(b"apk")
        return root, package, apk

    def test_describe_and_sessions(self):
        code, data = self.interface("describe")
        self.assertEqual((code, data["tool_id"]), (0, "lepton_x86_64_runtime_only"))
        self.assertEqual(self.interface("sessions"), (0, dict(status="ok", sessions=[])))

    def test_unmanaged_profile_check_reset_and_base_recovery(self):
        profile = self.work / "compatdata/123"
        (profile / "baked").mkdir(parents=True)
        self.runtime.record_new(profile, self.tool, "com.example.game")
        (profile / "baked/data_overlay").mkdir()
        (profile / "baked/data_overlay/save").write_text("level 7")
        self.assertEqual(self.interface("check", "--profile", str(profile))[1]["status"], "ok")
        shutil.rmtree(profile / self.runtime.PROFILE_BASES)
        code, data = self.interface("recover-base", "--profile", str(profile), "--yes")
        self.assertEqual(code, 0, data)
        self.assertEqual(self.interface("check", "--profile", str(profile))[1]["status"], "ok")
        code, data = self.interface("reset", "--profile", str(profile))
        self.assertEqual(code, 5, data)
        code, data = self.interface("reset", "--profile", str(profile), "--expect", data["plan"]["digest"], "--yes")
        self.assertEqual(code, 0, data)
        self.assertFalse((profile / "baked/data_overlay").exists())

    def test_library_launch_is_recognised_and_routed(self):
        import lepton_library_core as core
        root, package, apk = self.library()
        self.assertEqual(core.recognise(str(apk)), (root, package))
        # The launch-time helper recognises it too (android-library-runtime).
        helper = self.tool / "tools/android-library-runtime"
        result = subprocess.run([sys.executable, "-E", "-B", str(helper), "recognise", "--", str(apk)],  # as the launcher
                                capture_output=True, text=True, env=self.env, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"{root}\n")
        # A Library profile's base lives in the library; recovery finds it
        # from the profile's place, without settings.
        profile = root / core.PROFILES / package
        (profile / "baked").mkdir(parents=True)
        self.runtime.record_new(profile, self.tool, package, library_root=root, managed=True)
        store = self.runtime.library_base_store(root)
        shutil.rmtree(store / self.ident["base_id"])
        code, data = self.interface("check", "--profile", str(profile), "--package", package)
        self.assertEqual((code, data["reason"]), (3, "base-missing"), data)
        self.assertIn("lepton-runtime recover-base --profile", data["message"])
        code, data = self.interface("recover-base", "--profile", str(profile), "--yes")
        self.assertEqual(code, 0, data)
        self.assertTrue((store / self.ident["base_id"] / "base.json").is_file())


class StagedUpdateWithoutLeptron(unittest.TestCase):
    """A pending update staged by Leptron is promoted and installed at launch
    by the runtime alone (android-library-runtime's profile_install)."""

    def test_staged_update_is_promoted_without_management_modules(self):
        spec = importlib.util.spec_from_file_location("android_library_tests", ROOT / "tests/test-android-library.py")
        tests = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tests)
        outcome = {}

        class Case(tests.ProfileTests):
            def runTest(self):
                directory, _, apk, _ = self.install(self.apk("v1.apk"))
                self.launch()
                new = self.apk("v2.apk", 2)
                self.install(new, "update")
                self.assertTrue((directory / tests.lib.CANDIDATE).exists())
                # From here on: the stripped tool's helper, management blocked.
                stripped = self.home / "tools"
                shutil.copytree(TOOLS, stripped, symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
                strip(stripped)
                blocker = Blocker({module_name(Path(name)) for name in MANAGEMENT})
                saved = {name: sys.modules.pop(name) for name in list(sys.modules)
                         if name in {module_name(Path(n)) for n in MANAGEMENT}}
                sys.meta_path.insert(0, blocker)
                try:
                    loader = importlib.machinery.SourceFileLoader("stripped_helper",
                                                                  str(stripped / "android-library-runtime"))
                    helper = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
                    loader.exec_module(helper)
                    with mock.patch.object(helper, "Android", lambda context: self.android):
                        self.android.versions = {tests.lib.load_app(self.root, tests.package)[1]["apks"]["base.apk"]: 1}
                        candidate = tests.lib.load_candidate(directory, tests.lib.load_app(self.root, tests.package)[1])
                        self.android.versions[candidate["config"]["apks"]["base.apk"]] = 2
                        err = io.StringIO()
                        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                            helper.profile_install(self.root, tests.package, self.profile("steam"), "ctx", False)
                finally:
                    sys.meta_path.remove(blocker)
                    sys.modules.update(saved)
                outcome.update(promoted=apk.read_bytes() == new.read_bytes(),
                               candidate=(directory / tests.lib.CANDIDATE).exists(), messages=err.getvalue())

        result = unittest.TestResult()
        Case().run(result)
        self.assertEqual(result.errors + result.failures, [])
        self.assertTrue(outcome["promoted"], outcome)
        self.assertFalse(outcome["candidate"])
        self.assertIn("now the library version", outcome["messages"])


class HostCheckAndRegistrationStandAlone(unittest.TestCase):
    """Phase 2d: lepton-host-check and lepton-register-tool need neither the
    installer nor lepton-manage-installs (the 2c TEMPORARY edges are gone)."""

    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, ignore_errors=True)
        self.tools = self.work / "tool/compat_tool/tools"
        self.tools.mkdir(parents=True)
        for name in ("lepton-host-check", "lepton_steam_root.py", "lepton-register-tool"):
            shutil.copy2(TOOLS / name, self.tools / name)
        self.home = self.work / "home"
        (self.home / ".local/share/Steam/compatibilitytools.d").mkdir(parents=True)
        (self.home / ".local/share/Steam/steam.sh").write_text("")
        self.env = dict(PATH=os.environ["PATH"], HOME=str(self.home), LANG="C.UTF-8")

    def test_host_check_finds_steam_with_its_own_resolver(self):
        result = subprocess.run(["bash", str(self.tools / "lepton-host-check"), "--install-profile", "local-desktop"],
                                capture_output=True, text=True, env=self.env, timeout=60)
        self.assertIn("Steam ({})".format((self.home / ".local/share/Steam").resolve()), result.stdout)
        self.assertNotIn("No such file", result.stderr)

    def test_host_check_detects_the_profile_as_the_installer_does(self):
        for text in ("ID=steamos\n", 'ID="steamos"\n', "ID='steamos'\n", "ID=fedora\nNAME=Fedora\n",
                     "NAME=x\n", "ID=arch\nID=steamos\n", None):
            with self.subTest(os_release=text):
                release = self.work / "os-release"
                if text is None:
                    release.unlink(missing_ok=True)
                else:
                    release.write_text(text)
                env = dict(self.env, LEPTON_HOST_OS_RELEASE=str(release),
                           LEPTON_HOST_OS_RELEASE_FALLBACK=str(self.work / "missing"))
                ours = subprocess.run(["bash", str(self.tools / "lepton-host-check"), "--print-profile"],
                                      capture_output=True, text=True, env=env, timeout=60)
                installer = subprocess.run(["bash", str(TOOLS / "lepton-install-bundle"), "--detect-profile"],
                                           capture_output=True, text=True, env=env, timeout=60)
                self.assertEqual(ours.returncode, 0, ours.stderr)
                self.assertEqual(ours.stdout, installer.stdout)

    def test_registration_resolves_steam_itself(self):
        loader = importlib.machinery.SourceFileLoader("register_alone", str(self.tools / "lepton-register-tool"))
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(module)
        self.assertFalse(hasattr(module, "manage_module"))
        self.assertEqual(module.steam_root.__file__, str(self.tools / "lepton_steam_root.py"))
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}):
            root = module.steam_root.steam_root(self.home)
        self.assertEqual(root, (self.home / ".local/share/Steam").resolve())


if __name__ == "__main__":
    unittest.main()
