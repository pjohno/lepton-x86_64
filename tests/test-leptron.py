#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Leptron (leptron/) as an independent product inside this checkout.

Leptron is developed in leptron/ until it moves to its own repository. These
tests copy leptron/ alone to a scratch folder, away from this checkout, and
run its own suite there, so that nothing in it can depend on the parent.
"""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LEPTRON = ROOT / "leptron"
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "dist")
TOOLS = ROOT / "compat_tool/tools"

spec = importlib.util.spec_from_file_location("base_preservation", ROOT / "tests/test-base-preservation.py")
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)


def register_module():
    loader = importlib.machinery.SourceFileLoader("lepton_register_tool", str(TOOLS / "lepton-register-tool"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def isolated_copy(work):
    """leptron/ copied alone; links would be copied as links (and refused)."""
    copy = Path(work) / "leptron"
    shutil.copytree(str(LEPTRON), str(copy), symlinks=True, ignore=IGNORE)
    return copy


def clean_env(work):
    build_env = ("CARGO_", "RUSTUP_", "RUSTFLAGS", "CC_", "AR_", "SOURCE_DATE_EPOCH")
    env = {key: value for key, value in os.environ.items()
           if key in ("PATH", "LANG") or key.startswith(build_env)}
    env.setdefault("CARGO_HOME", str(Path.home() / ".cargo"))
    env.setdefault("RUSTUP_HOME", str(Path.home() / ".rustup"))
    env.update(HOME=str(Path(work) / "home"), TMPDIR=str(work))
    os.makedirs(env["HOME"], exist_ok=True)
    return env


class IndependentLeptron(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="leptron-parent-"))
        self.addCleanup(shutil.rmtree, str(self.work), ignore_errors=True)
        self.copy = isolated_copy(self.work)
        self.env = clean_env(self.work)

    def test_own_suite_passes_outside_this_checkout(self):
        result = subprocess.run([sys.executable, "-I", str(self.copy / "tests/run-tests.py"), "-q"],
                                cwd=str(self.work), env=self.env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, universal_newlines=True, timeout=600)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_copy_has_no_path_back_into_this_checkout(self):
        for parent, dirs, files in os.walk(str(self.copy)):
            for name in dirs + files:
                path = os.path.join(parent, name)
                self.assertFalse(os.path.islink(path), path)
                if os.path.isfile(path):
                    with open(path, "rb") as handle:
                        self.assertNotIn(str(ROOT).encode(), handle.read(), path)


class LibraryFormatConformance(unittest.TestCase):
    def test_projection_and_shared_fixture_match_authoritative_format(self):
        subprocess.run([sys.executable, "-B", str(LEPTRON / "scripts/sync-library-format.py"),
                        "--check", str(TOOLS / "lepton_library_core.py")], check=True)
        spec = importlib.util.spec_from_file_location("library_cases", LEPTRON / "tests/library_cases.py")
        cases = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cases)
        spec = importlib.util.spec_from_file_location("lepton_format", TOOLS / "lepton_library_core.py")
        authoritative = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(authoritative)
        with tempfile.TemporaryDirectory(prefix="library-conformance-") as work:
            cases.assertions(self, authoritative, cases.make_library(Path(work) / "Library"))


class CatalogueCompatibility(unittest.TestCase):
    def setUp(self):
        case = importlib.util.spec_from_file_location("library_cases", LEPTRON / "tests/library_cases.py")
        self.cases = importlib.util.module_from_spec(case)
        case.loader.exec_module(self.cases)
        older = Path(os.getenv("LEPTRON_CATALOGUE_COMPAT_TOOLS", str(TOOLS)))
        spec = importlib.util.spec_from_file_location("older_format", older / "lepton_library_core.py")
        self.format = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.format)
        self.historical = not hasattr(self.format, "merge_revision")
        self.bundled = older / "leptron"
        work = tempfile.TemporaryDirectory(prefix="leptron-catalogue-")
        self.addCleanup(work.cleanup)
        self.env = clean_env(work.name)
        self.root = Path(work.name) / "Library"
        self.root.mkdir()
        self.marker = self.cases.CASE["marker"]
        self.format.atomic_json(self.root / self.format.MARKER, self.marker)
        self.app, self.config = self.cases.catalogue_entry(self.root, name="User's catalogue name")
        self.config["display_metadata"] = {"schema_version": 1, "name": {"source": "user",
                                           "value": self.config["name"]}, "future": "keep"}
        self.format.atomic_json(self.app / "config.json", self.config)
        conf = Path(self.env["HOME"]) / ".config/lepton-x86_64/android-library.json"
        conf.parent.mkdir(parents=True)
        self.format.atomic_json(conf, dict(self.marker, path=str(self.root)))
        self.invoke(LEPTRON / "bin/leptron", "library", "use", self.root)

    def invoke(self, program, *argv):
        return subprocess.check_output([sys.executable, "-B", str(program), *map(str, argv)],
                                       text=True, env=self.env, timeout=30)

    def catalogue(self):
        return json.loads(self.invoke(LEPTRON / "bin/leptron", "info", self.app.name, "--json"))["app"]

    def test_bundled_reinstall_lock_and_readability(self):
        old = json.loads(self.invoke(self.bundled, "list", "--json"))["apps"][0]
        self.assertEqual((old["package"], old["name"], old["installed_profiles"]),
                         (self.app.name, self.config["name"], 0))
        self.assertEqual(self.catalogue()["android_installation"]["state"], "unknown")
        with self.format.lock(self.app, exclusive=True):
            self.assertEqual(self.catalogue()["state"], "busy")
            # The historical manager's root-only writer can bypass the entry
            # lock held by a Runtime. Demonstrate the gap on a disposable app.
            if self.historical:
                self.invoke(self.bundled, "reinstall", self.app.name)
            else:
                with self.assertRaises(subprocess.CalledProcessError):
                    self.invoke(self.bundled, "reinstall", self.app.name)
        if not self.historical:
            with self.format.lock(self.root, exclusive=False):
                self.invoke(self.bundled, "reinstall", self.app.name)
        current = self.catalogue()
        self.assertNotEqual(current["stored"]["revision"], self.config["revision"])
        self.assertEqual(current["display_metadata"]["name"]["source"], "user")
        self.assertEqual(self.format.read_json(self.app / "config.json")["future"], {"keep": True})

    def test_promotion_preserves_override_with_cooperating_format(self):
        with tempfile.TemporaryDirectory() as other:
            incoming, candidate = self.cases.catalogue_entry(Path(other), package=self.app.name,
                name="Automatic candidate label", revision="incoming", payload=b"updated APK")
            shutil.rmtree(incoming / "obb")
            shutil.copytree(incoming, self.app / self.format.CANDIDATE)
        with self.format.lock(self.app, exclusive=True):
            self.format.promote_candidate(self.app)
        result = self.catalogue()
        self.assertEqual(result["stored"]["revision"], candidate["revision"])
        if self.historical:
            self.assertEqual(result["name"], candidate["name"])
            self.assertEqual(result["display_metadata"]["name"]["state"], "stale")
        else:
            self.assertEqual(result["name"], self.config["name"])
            self.assertEqual(result["display_metadata"]["name"]["source"], "user")
        config = self.format.read_json(self.app / "config.json")
        self.assertEqual(config["display_metadata"], self.config["display_metadata"])
        self.assertEqual(config["future"], {"keep": True})


class PairedInterface(unittest.TestCase):
    """Leptron's client against this commit's real lepton-runtime, in the
    host-fixture tool (no podman needed for describe and verify)."""

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="leptron-paired-"))
        self.addCleanup(self.cleanup)
        if not fixtures.xattrs_supported(self.work):
            self.skipTest("this filesystem has no user extended attributes")
        compat = fixtures.make_tool(self.work / "data", name="lepton_x86_64_paired")
        self.tool = compat.parent
        shutil.copytree(str(TOOLS), str(compat / "tools"), symlinks=True,
                        ignore=shutil.ignore_patterns("__pycache__"))
        entry = self.tool / "lepton-runtime"
        entry.write_text(register_module().RUNTIME_INTERFACE)
        entry.chmod(0o755)
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(("LEPTON_", "STEAM"))}
        self.env.update(HOME=str(self.work), XDG_DATA_HOME=str(self.work / "data"),
                        XDG_CACHE_HOME=str(self.work / "cache"), XDG_CONFIG_HOME=str(self.work / "config"))
        saved = dict(os.environ)
        os.environ.clear()
        os.environ.update(self.env)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        sys.path.insert(0, str(LEPTRON / "lib"))
        self.addCleanup(sys.path.remove, str(LEPTRON / "lib"))
        from leptron import runtime
        self.runtime = runtime

    def cleanup(self):
        for parent, dirs, files in os.walk(str(self.work)):
            for name in dirs + files:
                path = os.path.join(parent, name)
                if not os.path.islink(path):
                    os.chmod(path, 0o700)
        shutil.rmtree(str(self.work), ignore_errors=True)

    def test_describe_is_interface_1_6_with_the_captured_fields(self):
        result = self.runtime.describe(self.tool, timeout=120)
        self.assertEqual(result["status"], "ok", result)
        data = result["result"]
        self.assertEqual(data["interface"], {"major": 1, "minor": 6})
        self.assertEqual(data["tool_id"], "lepton_x86_64_paired")
        with open(str(LEPTRON / "tests/fixtures/interface/describe.json")) as handle:
            captured = json.load(handle)["stdout"]
        # The 1.x updates add fields and capabilities to Leptron's 1.0 fixture.
        self.assertEqual(captured["interface"], {"major": 1, "minor": 0})
        self.assertEqual(sorted(data), sorted(set(captured) | {"translator_info", "location", "gapps"}))
        self.assertEqual([c for c in data["capabilities"] if c in captured["capabilities"]], captured["capabilities"])
        self.assertEqual([c for c in data["capabilities"] if c not in captured["capabilities"]], [
            "launch-remembers-runtime", "describe-1.1", "library-profile", "profile-inspect", "profile-reconstruct",
            "profile-reconstruct-undo", "launch-apply-headless-profile", "profile-session-name", "launch-json",
            "launch-checked-revision", "library-maintenance", "profile-backup", "profile-retention",
            "runtime-dependencies", "runtime-remove-registered", "profile-copy-checked", "base-remove-checked",
            "runtime-previous-removal", "profile-other", "profile-remove-canonical", "launch-start-fresh",
            "uninstall-with-other-data", "describe-gapps", "profile-remove-unverified",
        ])
        self.assertEqual(sorted(data["android"]), sorted(set(captured["android"]) | {"release"}))

    def test_verify_gives_one_classified_result(self):
        result = self.runtime.verify(self.tool, timeout=120)
        self.assertIn(result["status"], ("ok", "refused"), result)
        self.assertEqual(result["source"], "runtime")
        if result["status"] == "refused":
            self.assertIsInstance(result["reason"], str)

    def test_a_tool_without_the_interface_is_refused_by_leptron(self):
        (self.tool / "lepton-runtime").unlink()
        result = self.runtime.describe(self.tool)
        self.assertEqual((result["status"], result["reason"]), ("refused", "no-interface"))


def lepton_steam_resolver():
    """Lepton's own Steam folder resolution, as its registration uses it."""
    loader = importlib.machinery.SourceFileLoader("lepton_manage_installs", str(TOOLS / "lepton-manage-installs"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    sys.path.insert(0, str(TOOLS))
    try:
        loader.exec_module(module)
    finally:
        sys.path.remove(str(TOOLS))

    def resolve(home):
        module.use_home(home)
        found = module._resolve_steam_root()
        if not isinstance(found, module.SteamError):
            return "found", found
        message = found.args[0]
        if message.startswith("Only Flatpak"):
            return "flatpak", None
        if message.startswith("Steam not found"):
            return "absent", None
        return "refused", None
    return resolve


def tool_steam_resolver(home):
    """The tool's own copy (lepton_steam_root.py), used by its registration
    and host check."""
    sys.path.insert(0, str(TOOLS))
    try:
        import lepton_steam_root as module
    finally:
        sys.path.remove(str(TOOLS))
    try:
        found = module.steam_root(home)
    except module.SteamError as exc:
        message = exc.args[0]
        if message.startswith("Only Flatpak"):
            return "flatpak", None
        if message.startswith("Steam not found"):
            return "absent", None
        return "refused", None
    return "found", found


class SteamFolderConformance(unittest.TestCase):
    """Leptron's copy of the Steam folder rule (leptron/lib/leptron/steam.py),
    the tool's own (lepton_steam_root.py, for registration) and
    lepton-manage-installs' give the same answer for every layout."""

    def test_same_answer_for_every_case(self):
        sys.path.insert(0, str(LEPTRON / "tests"))
        sys.path.insert(0, str(LEPTRON / "lib"))
        self.addCleanup(sys.path.remove, str(LEPTRON / "tests"))
        self.addCleanup(sys.path.remove, str(LEPTRON / "lib"))
        import steam_cases
        from leptron import steam
        lepton = lepton_steam_resolver()
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        for name in steam_cases.CASES:
            with self.subTest(case=name):
                work = Path(tempfile.mkdtemp(prefix="steam-case-"))
                self.addCleanup(shutil.rmtree, str(work), ignore_errors=True)
                home, outside = work / "home", work / "outside"
                home.mkdir()
                outside.mkdir()
                expected = steam_cases.build(name, home, outside)
                saved = dict(os.environ)
                try:
                    os.environ.clear()
                    os.environ.update(HOME=str(home), PATH=saved.get("PATH", "/usr/bin"))
                    ours = steam.resolve()
                    theirs = lepton(home)
                    tools = tool_steam_resolver(home)
                finally:
                    os.environ.clear()
                    os.environ.update(saved)
                self.assertEqual(ours.state, expected, ours.problem)
                self.assertEqual(theirs, (ours.state, ours.root))
                self.assertEqual(tools, (ours.state, ours.root))


if __name__ == "__main__":
    unittest.main()
