#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Android Library storage, staging and package-manager transaction regressions.

Package metadata comes from a stand-in for the bundled apk-info-extractor
(--json) that reads a JSON "manifest" from each test APK. No Android SDK is
needed. A stand-in apksigner covers the optional host signature check.
"""
import contextlib
import errno
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

tools = Path(__file__).resolve().parents[1] / "compat_tool/tools"
sys.path.insert(0, str(tools))
import android_library as lib  # noqa: E402
import lepton_library_core as core  # noqa: E402

loader = importlib.machinery.SourceFileLoader("library_runtime", str(tools / "android-library-runtime"))
runtime = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(runtime)
package = "org.example.game"

EXTRACTOR = r'''#!/usr/bin/env python3
import json, sys, zipfile
assert sys.argv[1] == "--json", sys.argv
m = json.loads(zipfile.ZipFile(sys.argv[2]).read("AndroidManifest.xml"))
major, minor = m.get("major") or 0, m["version"] & 0xffffffff
print(json.dumps({"package": m["package"], "split": m["split"] or None, "version_code": minor,
                  "version_code_major": major, "long_version_code": (major << 32) | minor,
                  "version_name": str(m["version"]), "min_sdk": m.get("min_sdk", 24),
                  "min_sdk_codename": m.get("codename"), "label": m.get("label"),
                  "launchable_activity": m.get("activity", ".Main"), "extract_native_libs": None,
                  "abis": m.get("abis", [])}))
'''
APKSIGNER = r'''#!/usr/bin/env python3
import json, sys, zipfile
m = json.loads(zipfile.ZipFile(sys.argv[-1]).read("AndroidManifest.xml"))
if m["key"] is None:
    sys.exit("DOES NOT VERIFY")
if m["key"] == "odd":
    print("Signer one: something new")
else:
    print(f"Signer #1 certificate SHA-256 digest: {m['key'] * 64}")
'''


def script(path, text):
    path.write_text(text)
    path.chmod(0o755)
    return path


class LibraryCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.proc = self.home / "proc"
        self.proc.mkdir()
        self.runtime = self.home / "run"
        self.runtime.mkdir(mode=0o700)
        self.extractor = script(self.home / "extractor", EXTRACTOR)
        self.signer = script(self.home / "apksigner", APKSIGNER)
        env = patch.dict(os.environ, {"HOME": temp.name, "XDG_CONFIG_HOME": str(self.home / "config"),
                                      "LEPTON_APK_EXTRACTOR": str(self.extractor), "LEPTON_APKSIGNER": "none",
                                      # Never the real Podman: no Lepton container exists here.
                                      "LEPTON_PODMAN": str(self.home / "no-podman"),
                                      "LEPTON_PROC_ROOT": str(self.proc),
                                      "XDG_RUNTIME_DIR": str(self.runtime),
                                      "XDG_DATA_HOME": str(self.home / "data"),
                                      "XDG_CACHE_HOME": str(self.home / "cache")})
        env.start()
        self.addCleanup(env.stop)
        self.root = lib.initialize(self.home / "Android Library")

    def apk(self, name, version=1, key="a", split="", pkg=package, **manifest):
        path = self.home / name
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("AndroidManifest.xml", json.dumps(dict(
                package=pkg, key=key, version=version, split=split, **manifest)))
            archive.writestr("classes.dex", name)
        return path

    def bundle(self, name, version, **split_args):
        path = self.home / name
        with zipfile.ZipFile(path, "w") as archive:
            archive.write(self.apk("base-source.apk", version), "base.apk")
            archive.write(self.apk("split-source.apk", version, split="config.x86_64", **split_args),
                          "split_config.x86_64.apk")
        return path

    def install(self, apk, mode="import", **kwargs):
        return lib.import_app(self.root, apk, mode=mode, verbose=False, **kwargs)

    def promote(self):
        lib.promote_candidate(self.root / package)

    def cli(self, *args, check=True):
        # These CLI checks expect noninteractive behavior, even when the suite
        # runs from a terminal (or a background job with terminal stdin).
        return subprocess.run([str(tools / "leptron"), *args], text=True, capture_output=True,
                              stdin=subprocess.DEVNULL, check=check)


class LibraryTests(LibraryCase):
    def test_configured_location_is_separate_from_availability(self):
        self.assertEqual(lib.library(), self.root)
        self.assertEqual(lib.configured()[0], self.root)
        # Container Storage is no longer created or shared (decision 78).
        self.assertFalse(core.exists(self.root / lib.STORAGE))
        other = self.home / "Disconnected"
        self.root.rename(other)
        # A disconnected drive: the location is still known, nothing is made.
        self.assertEqual(lib.configured()[0], self.root)
        with self.assertRaisesRegex(lib.Unavailable, "Reconnect"):
            lib.library()
        with self.assertRaisesRegex(ValueError, "Reconnect"):
            lib.initialize(self.root)
        self.assertFalse(self.root.exists())
        self.root.mkdir()  # an empty mount point is not the library
        with self.assertRaisesRegex(lib.Unavailable, "unavailable"):
            lib.library()
        self.assertEqual(list(self.root.iterdir()), [])
        self.root.rmdir()
        other.rename(self.root)
        self.assertEqual(lib.library(), self.root)

    def test_forget_keeps_files_and_init_adopts_library(self):
        storage = self.root / lib.STORAGE / "save.txt"
        storage.parent.mkdir()  # made by earlier versions; kept as it is
        storage.write_text("kept")
        self.install(self.apk("v1.apk"))
        self.assertIn("Stopped using", self.cli("forget").stdout)
        self.assertIsNone(lib.configured())
        self.assertEqual(storage.read_text(), "kept")
        self.assertTrue((self.root / package / f"{package}.apk").is_file())
        lib.initialize(self.root)
        self.assertEqual(lib.load_app(self.root, package)[1]["version_code"], 1)

    def test_init_dry_run_default_and_first_import(self):
        lib.settings_path().unlink()
        result = self.cli("init", "--dry-run")
        self.assertIn(str(self.home / "Android_Library"), result.stdout)
        self.assertFalse((self.home / "Android_Library").exists())
        result = self.cli("install", str(self.apk("first.apk")))
        self.assertIn(f"Created the Android Library at {self.home / 'Android_Library'}", result.stdout)
        self.assertEqual(lib.library(), self.home / "Android_Library")
        self.assertTrue((self.home / "Android_Library" / package / f"{package}.apk").is_file())

    def snapshot(self, path):
        """Every name, type and content under PATH, to prove nothing changed."""
        result = {}
        for item in sorted(path.rglob("*")):
            key = str(item.relative_to(path))
            result[key] = ("link", os.readlink(item)) if item.is_symlink() else (
                ("dir", oct(item.stat().st_mode)) if item.is_dir() else ("file", item.read_bytes()))
        return result

    def occupied(self, name="Android_Library"):
        lib.settings_path().unlink(missing_ok=True)
        path = self.home / name
        (path / "Photos").mkdir(parents=True)
        (path / "notes.txt").write_text("mine")
        (path / "Photos/cat.jpg").write_bytes(b"jpeg")
        (path / ".hidden").write_text("dot")
        (path / "link").symlink_to("notes.txt")
        return path

    def test_init_creates_a_missing_or_empty_directory(self):
        lib.settings_path().unlink()
        missing = self.home / "New Library"
        self.assertEqual(lib.location_state(missing), "missing")
        result = self.cli("init", "--path", str(missing))
        self.assertIn(f"Created the Android Library at {missing}", result.stdout)
        self.assertEqual(sorted(p.name for p in missing.iterdir()), [lib.MARKER])
        self.assertEqual(lib.library(), missing)
        lib.forget()
        empty = self.home / "Empty"
        empty.mkdir()
        self.assertEqual(lib.location_state(empty), "empty")
        self.cli("init", "--path", str(empty))
        self.assertEqual(lib.library(), empty)
        self.assertEqual(lib.location_state(empty), "library")

    def test_init_adopts_a_valid_library_unchanged(self):
        self.install(self.apk("v1.apk"))
        (self.root / lib.STORAGE).mkdir()
        (self.root / lib.STORAGE / "save.txt").write_text("kept")
        before = self.snapshot(self.root)
        lib.forget()
        result = self.cli("init", "--path", str(self.root))
        self.assertIn(f"Using the existing Android Library at {self.root}", result.stdout)
        self.assertEqual(self.snapshot(self.root), before)
        self.assertEqual(lib.library(), self.root)
        # The first install adopts an existing default library the same way.
        lib.forget()
        default = self.home / "Android_Library"
        self.root.rename(default)
        before = self.snapshot(default)
        result = self.cli("install", str(self.apk("other.apk", pkg="org.example.other")))
        self.assertIn(f"Using the existing Android Library at {default}", result.stdout)
        self.assertEqual(lib.library(), default)
        after = self.snapshot(default)
        self.assertEqual({key: value for key, value in after.items() if key in before}, before)
        self.assertTrue(all(key.startswith("org.example.other") for key in set(after) - set(before)))

    def test_non_empty_directory_needs_confirmation(self):
        for command in (("init", "--path", "{path}"), ("install", str(self.apk("first.apk")))):
            with self.subTest(command=command[0]):
                path = self.occupied()
                before = self.snapshot(path)
                argv = [arg.format(path=path) for arg in command]
                with self.assertRaises(lib.NeedsConfirmation):
                    lib.initialize(path)
                for extra in ((), ("--dry-run",)):
                    # No terminal: refused with a clear warning; nothing changes.
                    result = self.cli(*argv, *extra, check=False)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("already contains files and is not an Android Library", result.stderr)
                    self.assertIn("notes.txt", result.stderr)
                    self.assertIn("--yes", result.stderr)
                    self.assertEqual(self.snapshot(path), before)
                    self.assertIsNone(lib.configured())
                result = self.cli(*argv, "--yes")
                self.assertIn("alongside the files already there", result.stdout)
                self.assertEqual(lib.library(), path)
                after = self.snapshot(path)
                self.assertEqual({key: value for key, value in after.items() if key in before}, before)
                added = {key.split("/")[0] for key in set(after) - set(before)}
                expected = {lib.MARKER} | ({package} if command[0] == "install" else set())
                self.assertEqual(added, expected)
                lib.forget()
                (self.home / "Android_Library").rename(self.home / f"done-{command[0]}")

    def test_interactive_confirmation(self):
        path = self.occupied()
        before = self.snapshot(path)
        argv = [str(tools / "leptron"), "init", "--path", str(path)]
        for answer in ("", "n\n", "no\n"):
            result = self.run_leptron_tty(argv, answer)
            self.assertNotEqual(result[0], 0, answer)
            self.assertIn("WARNING:", result[1])
            self.assertIn("nothing was changed", result[1])
            self.assertEqual(self.snapshot(path), before)
            self.assertIsNone(lib.configured())
        result = self.run_leptron_tty(argv, "y\n")
        self.assertEqual(result[0], 0, result[1])
        self.assertEqual(lib.library(), path)
        self.assertEqual((path / "notes.txt").read_text(), "mine")

    def run_leptron_tty(self, argv, answer):
        """Run leptron's main() in-process with stdin pretending to be a terminal."""
        loader = importlib.machinery.SourceFileLoader("leptron_cli", str(tools / "leptron"))
        cli = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(cli)
        stdin, stderr, stdout = io.StringIO(answer), io.StringIO(), io.StringIO()
        stdin.isatty = lambda: True
        with patch.object(sys, "argv", argv), patch.object(sys, "stdin", stdin), \
                contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(stdout):
            try:
                code = cli.main()
            except ValueError as exc:
                print(f"leptron: {exc}", file=sys.stderr)
                code = 1
        return code, stderr.getvalue() + stdout.getvalue()

    def test_damaged_marker_is_an_error_and_never_replaced(self):
        lib.settings_path().unlink()
        cases = {
            "not json": "{broken",
            "wrong schema": json.dumps({"schema_version": 7, "id": "x"}),
            "no identity": json.dumps({"schema_version": 1}),
            "not an object": "[]",
        }
        for label, text in cases.items():
            with self.subTest(label):
                marker = self.root / lib.MARKER
                marker.write_text(text)
                before = self.snapshot(self.root)
                for args in (("init", "--path", str(self.root)), ("init", "--path", str(self.root), "--yes")):
                    result = self.cli(*args, check=False)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("damaged or incomplete Android Library marker", result.stderr)
                    self.assertEqual(self.snapshot(self.root), before)
                with self.assertRaisesRegex(ValueError, "damaged"):
                    lib.initialize(self.root, allow_existing_files=True)
                self.assertIsNone(lib.configured())
        # A marker that is a directory.
        marker.unlink()
        marker.mkdir()
        with self.assertRaisesRegex(ValueError, "damaged"):
            lib.initialize(self.root, allow_existing_files=True)
        marker.rmdir()
        # A library without Container Storage is complete, and adopted unchanged.
        lib.atomic_json(marker, {"schema_version": 1, "id": "abc"})
        before = self.snapshot(self.root)
        lib.initialize(self.root, allow_existing_files=True)
        self.assertEqual(self.snapshot(self.root), before)

    def test_init_refuses_a_file_and_keeps_existing_container_storage(self):
        lib.settings_path().unlink()
        target = self.home / "file"
        target.write_text("not a directory")
        with self.assertRaisesRegex(ValueError, "real directory"):
            lib.initialize(target, allow_existing_files=True)
        self.assertEqual(target.read_text(), "not a directory")
        # A leftover Container Storage folder is kept as it is, never replaced.
        path = self.home / "Leftover"
        (path / lib.STORAGE).mkdir(parents=True)
        (path / lib.STORAGE / "save").write_text("kept")
        with self.assertRaises(lib.NeedsConfirmation):
            lib.initialize(path)
        lib.initialize(path, allow_existing_files=True)
        self.assertEqual((path / lib.STORAGE / "save").read_text(), "kept")

    def inspect_json(self, path, check=True):
        result = self.cli("inspect", str(path), "--json", check=check)
        return json.loads(result.stdout) if result.returncode == 0 else result

    def test_inspect_relates_a_file_to_the_library_without_changing_it(self):
        lib.settings_path().unlink()
        first = self.apk("game v1.apk")
        report = self.inspect_json(first)
        self.assertEqual((report["package"], report["version_code"], report["format"], report["relation"],
                          report["library"]), (package, 1, ".apk", "new", None))
        self.root = lib.initialize(self.root)
        self.assertEqual(self.inspect_json(first)["relation"], "new")
        self.install(first)
        before = self.snapshot(self.root)
        cases = {
            "installed": first,
            "newer": self.apk("game v2.apk", 2),
            "same-version": self.apk("rebuilt.apk", 1, key="b"),
            "format": self.bundle("game.apkm", 3),
        }
        for kind, path in cases.items():
            with self.subTest(kind):
                report = self.inspect_json(path)
                self.assertEqual(report["relation"], kind)
                self.assertEqual(report["library_apk"], str(self.root / package / f"{package}.apk"))
                self.assertEqual(report["library_version"]["version_code"], 1)
                self.assertEqual(report["refusal"] is not None, kind in {"same-version", "format"})
        self.assertEqual(self.snapshot(self.root), before)  # inspecting changes nothing
        self.install(cases["newer"], "update")
        self.assertEqual(self.inspect_json(cases["newer"])["relation"], "staged")
        self.assertEqual(self.inspect_json(cases["newer"])["staged_version"]["version_code"], 2)
        self.promote()
        older = self.inspect_json(first)
        self.assertEqual(older["relation"], "older")
        self.assertIn("downgrade refused (library has 2, incoming 1)", older["refusal"])
        self.assertIn("older than the library's version", self.cli("inspect", str(first)).stdout)
        damaged = self.home / "damaged.apk"
        damaged.write_bytes(b"not a zip")
        result = self.inspect_json(damaged, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("leptron:", result.stderr)

    def test_status_and_init_json_for_front_ends(self):
        status = json.loads(self.cli("status", "--json").stdout)
        # Disk use of the library's apps and of Container Storage (filesystem-dependent).
        self.assertIsInstance(status.pop("apps_size"), int)
        self.assertIsInstance(status.pop("storage_size"), int)
        self.assertEqual(status.pop("profiles_size"), 0)  # no leptron run profile yet
        self.assertEqual(status, dict(configured=True, path=str(self.root), available=True, reason=None,
                                      default=str(self.home / "Android_Library")))
        self.root.rename(self.home / "away")
        status = json.loads(self.cli("status", "--json").stdout)
        self.assertEqual((status["configured"], status["available"]), (True, False))
        self.assertIn("Reconnect", status["reason"])
        lib.forget()
        self.assertEqual(json.loads(self.cli("status", "--json").stdout)["configured"], False)
        occupied = self.occupied("Card")
        before = self.snapshot(occupied)
        for path, state in ((self.home / "New", "missing"), (occupied, "occupied"), (self.home / "away", "library")):
            report = json.loads(self.cli("init", "--path", str(path), "--dry-run", "--json").stdout)
            self.assertEqual((report["path"], report["state"], report["dry_run"]), (str(path), state, True))
        self.assertFalse((self.home / "New").exists())
        self.assertEqual(self.snapshot(occupied), before)
        self.assertIsNone(lib.configured())
        # Without --dry-run the confirmation is still required.
        refused = self.cli("init", "--path", str(occupied), "--json", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("--yes", refused.stderr)
        report = json.loads(self.cli("init", "--path", str(occupied), "--json", "--yes").stdout)
        self.assertEqual((report["state"], report["dry_run"]), ("occupied", False))
        self.assertEqual(lib.library(), occupied)

    def test_mount_filesystem_reads_the_innermost_mount(self):
        card = self.home / "media/My Card"
        (card / "inner").mkdir(parents=True)
        escaped = str(card).replace(" ", "\\040")
        mountinfo = self.home / "mountinfo"
        mountinfo.write_text(f"36 1 0:1 / / rw - btrfs /dev/a rw\n"
                             f"37 36 8:1 / {escaped} rw,nosuid - exfat /dev/mmcblk0p1 rw\n"
                             f"38 37 8:2 / {escaped}/inner rw - ext4 /dev/b rw\n")
        self.assertEqual(lib.mount_filesystem(card / "Android_Library", mountinfo), "exfat")  # not yet created
        self.assertEqual(lib.mount_filesystem(card / "inner/x", mountinfo), "ext4")
        self.assertEqual(lib.mount_filesystem(self.home / "media/My Cardigan", mountinfo), "btrfs")
        self.assertIsNone(lib.mount_filesystem(card, self.home / "missing"))
        self.assertIsNotNone(lib.mount_filesystem(self.home))  # this computer's own table

    def mounted(self, *points):
        """Describe POINTS as ext4 drives mounted under a btrfs / (no real mounts)."""
        table = self.home / "mountinfo"
        table.write_text("36 1 0:1 / / rw - btrfs /dev/a rw\n" + "".join(
            f"{40 + n} 36 8:{n} / {str(point).replace(' ', chr(92) + '040')} rw - ext4 /dev/sd{n} rw\n"
            for n, point in enumerate(points)))
        environment = patch.dict(os.environ, {"LEPTON_MOUNTINFO": str(table)})
        environment.start()
        self.addCleanup(environment.stop)

    def test_a_new_library_is_refused_at_the_top_of_a_drive(self):
        lib.settings_path().unlink()
        empty, full = self.home / "media/Empty Card", self.occupied("media/Full Card")
        empty.mkdir()
        self.mounted(empty, full)
        before = self.snapshot(self.home / "media")
        self.assertTrue(lib.is_mount_root(empty))
        self.assertFalse(lib.is_mount_root(empty / "Android_Library"))
        for card in (empty, full):
            for dry_run in (False, True):
                with self.subTest(card=card.name, dry_run=dry_run):
                    with self.assertRaises(lib.MountRoot) as raised:
                        lib.initialize(card, dry_run=dry_run, allow_existing_files=True)
                    self.assertEqual(raised.exception.suggestion, card / "Android_Library")
            # --yes does not bypass it; the error names the corrected path.
            refused = self.cli("init", "--path", str(card), "--yes", check=False)
            self.assertEqual(refused.returncode, 1)
            self.assertIn("top folder of a drive", refused.stderr)
            self.assertIn(f'leptron init --path "{card}/Android_Library"', refused.stderr)
            report = json.loads(self.cli("init", "--path", str(card), "--dry-run", "--json").stdout)
            self.assertEqual(report, dict(path=str(card), state="mount-root", dry_run=True,
                                          suggestion=str(card / "Android_Library")))
            refused = self.cli("init", "--path", str(card), "--json", "--yes", check=False)
            self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(self.snapshot(self.home / "media"), before)
        self.assertIsNone(lib.configured())
        # The suggested folder, or one with any other name, is fine.
        self.cli("init", "--path", str(full / "Android_Library"))
        self.assertEqual(lib.library(), full / "Android_Library")
        lib.forget()
        self.cli("init", "--path", str(empty / "My Games"))
        self.assertEqual(lib.library(), empty / "My Games")
        self.assertEqual({k: v for k, v in self.snapshot(full).items() if not k.startswith("Android_Library")},
                         {k[len("Full Card/"):]: v for k, v in before.items() if k.startswith("Full Card/")})

    def test_an_existing_library_at_the_top_of_a_drive_stays_usable(self):
        card = self.home / "Card"
        lib.forget()
        lib.initialize(card)  # made before this check existed
        self.root = card
        self.install(self.apk("game.apk"))
        self.mounted(card)
        before = self.snapshot(card)
        self.assertIn(package, self.cli("list", "--tsv").stdout)
        self.assertIn("(available)", self.cli("status").stdout)
        self.assertEqual(json.loads(self.cli("init", "--path", str(card), "--json").stdout)["state"], "library")
        self.assertIn("Stopped using", self.cli("forget").stdout)
        self.assertEqual(self.snapshot(card), before)
        # Adopted again; never moved or deleted.
        report = json.loads(self.cli("init", "--path", str(card), "--json").stdout)
        self.assertEqual((report["state"], lib.library()), ("library", card))
        self.assertEqual(self.snapshot(card), before)

    def test_listings_ignore_unrelated_items_named_like_packages(self):
        self.install(self.apk("game.apk"))
        (self.root / "notes.txt").write_text("mine")
        (self.root / "com.example.backup/Photos").mkdir(parents=True)
        (self.root / "my.settings").mkdir()
        (self.root / "my.settings/config.json").write_text('{"theme": "dark"}')
        (self.root / "org.elsewhere.app").symlink_to(self.home)
        (self.root / "Steam.Games").mkdir()
        listed = self.cli("list", "--tsv")
        self.assertEqual([line.split("\t")[0] for line in listed.stdout.splitlines()], [package])
        self.assertEqual(listed.stderr, "")
        status = self.cli("status")
        self.assertNotIn("ERROR", status.stdout)
        for name in ("notes.txt", "com.example.backup", "my.settings", "org.elsewhere.app", "Steam.Games"):
            self.assertNotIn(name, status.stdout)
        self.assertEqual([p.name for p in lib.app_entries(self.root)], [package])

    def test_listings_still_report_damaged_and_interrupted_apps(self):
        self.install(self.apk("game.apk"))
        damaged = {
            "org.broken.config": lambda d: (d / "config.json").write_text("{not json"),
            "org.lost.config": lambda d: (d / "org.lost.config.apk").write_bytes(b"apk"),
            "org.lost.apkm": lambda d: (d / "org.lost.apkm.apkm").write_bytes(b"apkm"),
            "org.half.update": lambda d: (d / lib.JOURNAL).mkdir(),
            "org.half.candidate": lambda d: (d / lib.CANDIDATE).mkdir(),
            "org.old.previous": lambda d: (d / lib.PREVIOUS).mkdir(),
            "org.wrong.metadata": lambda d: (d / "config.json").write_text(
                json.dumps({"package": "org.wrong.metadata"})),
        }
        for name, make in damaged.items():
            (self.root / name).mkdir()
            make(self.root / name)
        listed = self.cli("list", "--tsv", check=False)
        self.assertEqual(listed.returncode, 1)
        self.assertEqual([line.split("\t")[0] for line in listed.stdout.splitlines()], [package])
        errors = {line.split("\t")[0] for line in listed.stderr.splitlines() if "\tERROR " in line}
        self.assertEqual(errors, set(damaged))
        self.assertIn("leptron recover org.half.update", listed.stderr)
        status = self.cli("status", check=False)
        self.assertEqual(status.returncode, 1)
        for name in damaged:
            self.assertIn(f"  {name}  ERROR:", status.stdout)
        self.assertEqual(sorted(p.name for p in lib.app_entries(self.root)), sorted([package, *damaged]))

    def test_fat_exfat_and_ntfs_are_refused_before_anything_changes(self):
        lib.settings_path().unlink()
        occupied = self.occupied("Card")
        empty = self.home / "Empty"
        empty.mkdir()
        before = self.snapshot(self.home)
        for kind, label in (("vfat", "FAT32"), ("exfat", "exFAT"), ("ntfs3", "NTFS"), ("fuseblk", "NTFS or exFAT")):
            for path in (self.home / "New", empty, occupied):
                for dry_run in (False, True):
                    with self.subTest(kind=kind, path=path.name, dry_run=dry_run), \
                            patch.object(lib, "mount_filesystem", return_value=kind):
                        with self.assertRaisesRegex(ValueError, f"{label} filesystem.*ext4 or btrfs.*Nothing was "
                                                    "changed"):
                            lib.initialize(path, dry_run=dry_run, allow_existing_files=True)
        # Through leptron, for init and for the first install's default library.
        for argv in (["init", "--path", str(empty), "--yes"], ["install", str(self.apk("game.apk")), "--yes"]):
            with patch.object(lib, "mount_filesystem", return_value="exfat"):
                code, output = self.run_leptron_tty([str(tools / "leptron"), *argv], "")
            self.assertEqual(code, 1, output)
            self.assertIn("exFAT filesystem (exfat)", output)
        (self.home / "game.apk").unlink()
        self.assertEqual(self.snapshot(self.home), before)
        self.assertIsNone(lib.configured())

    def test_marker_link_failure_is_explained_and_leaves_nothing(self):
        lib.settings_path().unlink()
        occupied = self.occupied("Kept")
        before = self.snapshot(self.home)
        for path in (self.home / "Fresh", occupied):
            with self.subTest(path=path.name), \
                    patch.object(lib.os, "link", side_effect=OSError(errno.EPERM, "Operation not permitted")):
                with self.assertRaisesRegex(ValueError, "Cannot create the library marker .*Operation not "
                                            "permitted.*ext4 or btrfs.*Nothing was left behind"):
                    lib.initialize(path, allow_existing_files=True)
            self.assertEqual(self.snapshot(self.home), before)
        self.assertIsNone(lib.configured())

    def test_failed_initialisation_removes_only_what_it_created(self):
        lib.settings_path().unlink()
        path = self.occupied("Mixed")
        before = self.snapshot(path)
        with patch.object(core, "atomic_json", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                lib.initialize(path, allow_existing_files=True)
        self.assertEqual(self.snapshot(path), before)
        missing = self.home / "Fresh"
        with patch.object(core, "atomic_json", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                lib.initialize(missing)
        self.assertFalse(missing.exists())

    def test_update_is_staged_until_android_accepts_it(self):
        first, new = self.apk("game v1.apk"), self.apk("game v2.apk", 2)
        directory, one, apk, staged = self.install(first)
        self.assertFalse(staged)
        self.assertEqual(self.install(first)[1], one)
        with self.assertRaisesRegex(ValueError, "already in the library"):
            self.install(new)
        _, two, active, staged = self.install(new, "update")
        self.assertTrue(staged)
        self.assertEqual(active, apk)
        self.assertEqual(apk.read_bytes(), first.read_bytes())  # known-good copy untouched
        self.assertEqual(lib.load_candidate(directory, one, verify=True)["config"]["version_code"], 2)
        # Several unaccepted updates replace one another, never the active APK.
        third = self.apk("game v3.apk", 3)
        self.install(third, "update")
        self.assertEqual(apk.read_bytes(), first.read_bytes())
        self.assertEqual(lib.load_candidate(directory, one)["config"]["version_code"], 3)
        self.promote()
        self.assertEqual(apk.read_bytes(), third.read_bytes())
        self.assertEqual((directory / lib.PREVIOUS / apk.name).read_bytes(), first.read_bytes())
        self.assertIsNone(lib.load_candidate(directory, lib.load_app(self.root, package)[1]))
        with self.assertRaisesRegex(ValueError, "downgrade"):
            self.install(new, "update")
        with self.assertRaisesRegex(ValueError, "same-version"):
            self.install(self.apk("variant.apk", 3), "update")
        self.assertTrue(self.install(self.apk("variant.apk", 3), "update", replace=True)[3])

    def test_settings_survive_promotion(self):
        directory, config, _, _ = self.install(self.apk("v1.apk"))
        self.install(self.apk("v2.apk", 2), "update")
        config["shared_folders"] = {"defaults": ["Music:ro"], "custom": []}
        lib.atomic_json(directory / "config.json", config)  # edited after staging
        self.promote()
        promoted = lib.load_app(self.root, package)[1]
        self.assertEqual(promoted["version_code"], 2)
        self.assertEqual(promoted["shared_folders"], {"defaults": ["Music:ro"], "custom": []})

    def test_long_version_codes_are_signed_64_bit(self):
        first = self.apk("v1.apk", version=23, major=2)
        second = self.apk("v2.apk", version=1, major=3)
        self.assertEqual(self.install(first)[1]["version_code"], (2 << 32) + 23)
        self.assertEqual(self.install(second, "update")[1]["version_code"], (3 << 32) + 1)
        self.promote()
        with self.assertRaisesRegex(ValueError, "downgrade"):
            self.install(first, "update")
        # versionCode -1 is the unsigned low word; a negative major is a
        # negative long version code, which Android orders below zero.
        low = self.apk("neg.apk", version=-1, major=-1, pkg="org.example.negative")
        _, config, _, _ = self.install(low)
        self.assertEqual(config["version_code"], -1 << 32 | 0xffffffff)
        lib.check_metadata(config, "org.example.negative", "test")
        self.assertTrue(self.install(self.apk("zero.apk", version=0, pkg="org.example.negative"), "update")[3])

    def test_minimum_sdk_and_preview_builds(self):
        with self.assertRaisesRegex(ValueError, "needs Android API 35"):
            self.install(self.apk("too-new.apk", min_sdk=35))
        with self.assertRaisesRegex(ValueError, "preview"):
            self.install(self.apk("preview.apk", min_sdk=None, codename="Baklava"))
        self.assertEqual(self.install(self.apk("ok.apk", min_sdk=34))[1]["min_sdk"], 34)

    def test_apkm_and_split_validation(self):
        with self.assertRaisesRegex(ValueError, "version differs"):
            self.install(self.bundle("bad.apkm", 1, pkg="org.other.app"))
        _, first, apk, _ = self.install(self.bundle("v1.apkm", 1))
        self.assertEqual(first["splits"], {"split_config.x86_64.apk": "config.x86_64"})
        self.assertEqual(self.install(self.bundle("v2.apkm", 2), "update")[2], apk)
        self.promote()
        self.assertEqual(set(lib.load_app(self.root, package)[1]["apks"]), {"base.apk", "split_config.x86_64.apk"})
        with self.assertRaisesRegex(ValueError, "Changing between"):
            self.install(self.apk("v3.apk", 3), "update")

    def test_optional_host_signature_check(self):
        _, config, _, _ = self.install(self.apk("other.apk", pkg="org.example.other"))
        self.assertIsNone(config["signers"])  # no apksigner: Android checks
        with patch.dict(os.environ, {"LEPTON_APKSIGNER": str(self.signer)}):
            self.assertEqual(self.install(self.apk("v1.apk"))[1]["signers"], ["a" * 64])
            _, staged, _, _ = self.install(self.apk("v2.apk", 2), "update")
            self.assertEqual(staged["signers"], ["a" * 64])
            with self.assertRaisesRegex(ValueError, "did not verify"):
                self.install(self.apk("unsigned.apk", 3, key=None), "update")
            with self.assertRaisesRegex(ValueError, "known format"):
                self.install(self.apk("odd.apk", 3, key="odd"), "update")
            # The host path requires checked continuity before staging.
            with self.assertRaisesRegex(ValueError, "signing certificates differ"):
                lib.import_app(self.root, self.apk("rotated.apk", 3, key="b"), mode="update")
            with self.assertRaisesRegex(ValueError, "Verified signers differ"):
                self.install(self.bundle("mixed.apkm", 1, key="b", pkg=package))
        with patch.dict(os.environ, {"LEPTON_APKSIGNER": str(self.home / "missing")}):
            with self.assertRaisesRegex(ValueError, "not executable"):
                self.install(self.apk("v4.apk", 4), "update")

    def test_steam_appid_and_renamed_shortcut(self):
        _, _, apk, _ = self.install(self.apk("old.apk"))
        steam = self.home / "Steam"
        user = steam / "userdata/123/config"
        user.mkdir(parents=True)
        with patch.dict(os.environ, {"LEPTON_STEAM_ROOT": str(steam)}):
            argv = [sys.executable, str(tools / "lepton-add-game"), "--print-appid", "--name", "Example Game", str(apk)]
            before = subprocess.check_output(argv, text=True)
            addon_loader = importlib.machinery.SourceFileLoader("shortcut", str(tools / "lepton-add-game"))
            addon = importlib.util.module_from_spec(importlib.util.spec_from_loader(addon_loader.name, addon_loader))
            addon_loader.exec_module(addon)
            vdf = user / "shortcuts.vdf"
            vdf.write_bytes(b"\x00shortcuts\x00" + addon.shortcut_entry(
                0, int(before), "Renamed in Steam", apk, "LEPTON_SHARED_FOLDERS=none %command%") + b"\x08")
            original = vdf.read_bytes()
            self.install(self.apk("new.apk", 2), "update")
            self.promote()
            self.assertEqual(subprocess.check_output(argv, text=True), before)
            self.assertEqual(vdf.read_bytes(), original)
            self.assertEqual(list(lib.steam_shortcuts(apk)), [{
                "user": "123", "appid": int(before), "name": "Renamed in Steam",
                "launch_options": "LEPTON_SHARED_FOLDERS=none %command%"}])
            profile = self.home / "compatdata" / before.strip()
            lib.real_dir(self.root / package)
            (self.root / package / ".profiles").mkdir()
            lib.atomic_json(self.root / package / ".profiles" / "x.json", dict(
                schema_version=1, profile=str(profile), kind="steam", state="applied",
                installed_revision=lib.load_app(self.root, package)[1]["revision"], installed_version=2))
            info = self.cli("info", package).stdout
            self.assertIn('Steam shortcut "Renamed in Steam"', info)
            self.assertIn("up to date", info)
            self.assertIn("LEPTON_SHARED_FOLDERS=none, which overrides", info)
            result = self.cli("uninstall", package, "--yes", check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue(apk.is_file())

    def test_add_to_steam_with_several_steam_accounts(self):
        """leptron add-to-steam through the real lepton-add-game, with two
        disposable Steam accounts: no guess without --userdata, and only the
        chosen account's shortcuts change (issue #43)."""
        _, _, apk, _ = self.install(self.apk("game.apk"))
        steam, install = self.home / "Steam", self.home / "tool"
        (install / "compat_tool/tools").mkdir(parents=True)
        (install / "compat_tool/tools/lepton-gamescope-bridge").touch()
        (install / "compat_tool/lepton-x86_64-entry").touch()
        (install / "compat_tool/toolmanifest.vdf").write_text('"commandline" "/lepton-x86_64-entry %verb% --"\n')
        (install / 'BUNDLE.json').write_text(json.dumps(dict(tool_id='lepton_test', gapps=False)))
        for name in ('compat_tool/lepton', 'compat_tool/liblepton/liblepton.sh', 'compat_tool/tools/leptron',
                     'compat_tool/tools/lepton-add-game', 'compat_tool/images/rootfs/system/build.prop',
                     'compat_tool/images/rootfs/vendor/build.prop', 'compat_tool/images/rootfs/system/framework/services.jar',
                     'compat_tool/sysbake/system/packages.xml'):
            path = install / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        (steam / "compatibilitytools.d").mkdir(parents=True)
        (steam / "compatibilitytools.d/lepton_test.vdf").write_text(
            f'"compatibilitytools" {{ "compat_tools" {{ "lepton_test" {{ "install_path" "{install}/compat_tool" }} }} }}')
        (steam / "config").mkdir()
        (steam / "config/config.vdf").write_text('"CompatToolMapping"\n{\n}\n')
        (steam / "config/loginusers.vdf").write_text(
            '"users"\n{\n\t"76561197960266184"\n\t{\n\t\t"PersonaName"\t\t"Player Two"\n\t}\n}\n')
        first, second = steam / "userdata/123", steam / "userdata/456"
        for user in (first, second):
            (user / "config").mkdir(parents=True)
        (self.home / "config/lepton-x86_64").mkdir(parents=True, exist_ok=True)
        (self.home / "config/lepton-x86_64/default.env").write_text(
            f"LEPTON_X86_TOOL_ID=lepton_test\nLEPTON_X86_INSTALL_DIR={install}\n")

        def snapshot():
            return {str(p.relative_to(steam)): p.read_bytes() for p in sorted(steam.rglob("*")) if p.is_file()}

        before = snapshot()
        with patch.dict(os.environ, {"LEPTON_STEAM_ROOT": str(steam)}):
            refused = self.cli("add-to-steam", package, "--tool-id", "lepton_test", check=False)
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("Found 2 Steam accounts; choose the one to add the shortcut to with --userdata",
                          refused.stderr)
            self.assertIn(f"--userdata {first}   Steam account ID 123", refused.stderr)
            self.assertIn(f"--userdata {second}   Player Two (account ID 456)", refused.stderr)
            gone = self.cli("add-to-steam", package, "--tool-id", "lepton_test", "--userdata", str(steam / "userdata/999"), check=False)
            self.assertNotEqual(gone.returncode, 0)
            self.assertIn("is not one of this Steam's accounts", gone.stderr)
            checked = self.cli("add-to-steam", package, "--tool-id", "lepton_test", "--userdata", str(second), "--dry-run")
            self.assertIn("PASS", checked.stdout)
            self.assertEqual(snapshot(), before)
            import lepton_steam
            if lepton_steam.steam_running():
                self.skipTest("Steam is running on this computer; the change itself is covered by "
                              "test-add-game-tool-selection.py")
            self.cli("add-to-steam", package, "--tool-id", "lepton_test", "--userdata", str(second))
        changed = {key for key, value in snapshot().items() if before.get(key) != value}
        self.assertEqual(changed, {"userdata/456/config/shortcuts.vdf", "config/config.vdf", "config/config.vdf.leptron-backup"})
        shortcut = lib.load_app(self.root, package)[2]
        entries = list(lepton_steam.read_binary((second / "config/shortcuts.vdf").read_bytes())[0].values())
        self.assertEqual([(e["AppName"], e["Exe"]) for e in entries], [(package, f'"{shortcut}"')])
        self.assertEqual(shortcut, apk)

    def test_restore_is_a_library_file_transaction(self):
        first = self.apk("v1.apk")
        directory, _, apk, _ = self.install(first)
        self.install(self.apk("v2.apk", 2), "update")
        self.promote()
        _, config, _ = lib.load_app(self.root, package)
        config["shared_folders"] = {"defaults": ["Music:ro"]}
        lib.atomic_json(directory / "config.json", config)
        self.assertEqual(lib.restore_previous(directory, config, apk, dry_run=False)["version_code"], 1)
        self.assertEqual(apk.read_bytes(), first.read_bytes())
        restored = lib.load_app(self.root, package)[1]
        self.assertEqual(restored["shared_folders"], {"defaults": ["Music:ro"]})
        self.assertEqual(restored["version_code"], 1)

    def test_discard_leaves_the_library_apk(self):
        first = self.apk("v1.apk")
        directory, _, apk, _ = self.install(first)
        self.install(self.apk("v2.apk", 2), "update")
        self.assertIn("Discarded the staged update", self.cli("discard", package).stdout)
        self.assertFalse((directory / lib.CANDIDATE).exists())
        self.assertEqual(apk.read_bytes(), first.read_bytes())
        self.assertIn("No staged update", self.cli("discard", package).stdout)

    def test_unsafe_inputs(self):
        with self.assertRaisesRegex(ValueError, "Invalid Android package"):
            self.install(self.apk("bad.apk", pkg="../etc"))
        path = self.home / "malformed.apk"
        path.write_text("plain text")
        with self.assertRaisesRegex(ValueError, "malformed.apk is not a complete APK"):
            self.install(path)
        valid = self.apk("valid.apk").read_bytes()
        (self.home / "truncated.apk").write_bytes(valid[:len(valid) // 2])
        with self.assertRaisesRegex(ValueError, "not a complete APK"):
            self.install(self.home / "truncated.apk")
        # A damaged compressed member is refused, not a traceback.
        damaged = self.home / "damaged.apk"
        with zipfile.ZipFile(damaged, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("AndroidManifest.xml", json.dumps(dict(package=package, key="a", version=1, split="")))
            archive.writestr("classes.dex", os.urandom(4096) + b"x" * 65536)
        data = bytearray(damaged.read_bytes())
        offset = data.find(b"x" * 64) - 2000
        data[offset:offset + 64] = b"\xff" * 64
        damaged.write_bytes(bytes(data))
        with self.assertRaisesRegex(ValueError, "damaged.apk is damaged"):
            self.install(damaged)
        bundle = self.home / "damaged.apkm"
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.write(damaged, "base.apk")
        with self.assertRaisesRegex(ValueError, "base.apk in damaged.apkm is damaged"):
            self.install(bundle)
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("../bad", "no")
        with self.assertRaisesRegex(ValueError, "Unsafe archive"):
            self.install(path)
        (self.root / package).symlink_to(self.home, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "real directory"):
            self.install(self.apk("valid.apk"))

    def test_missing_or_old_extractor_fails_clearly(self):
        with patch.dict(os.environ, {"LEPTON_APK_EXTRACTOR": str(self.home / "absent")}):
            with self.assertRaisesRegex(ValueError, "Reinstall the Lepton bundle"):
                self.install(self.apk("v1.apk"))
        old = script(self.home / "old-extractor", "#!/bin/sh\necho \"error: unexpected argument '--json'\" >&2; exit 2\n")
        with patch.dict(os.environ, {"LEPTON_APK_EXTRACTOR": str(old)}):
            with self.assertRaisesRegex(ValueError, "Cannot read Android package metadata.*--json"):
                self.install(self.apk("v1.apk"))

    def test_interrupted_promotion_is_recoverable(self):
        directory, _, apk, _ = self.install(self.apk("v1.apk"))
        new = self.apk("v2.apk", 2)
        self.install(new, "update")
        real_atomic = lib.atomic_json

        def interrupt(path, obj):
            if path == directory / "config.json":
                raise OSError("power loss")
            real_atomic(path, obj)

        with patch.object(core, "atomic_json", interrupt), self.assertRaisesRegex(OSError, "power loss"):
            self.promote()
        self.assertEqual(apk.read_bytes(), new.read_bytes())
        with self.assertRaisesRegex(lib.Interrupted, "recover"):
            lib.load_app(self.root, package)
        self.assertIn("Finished", self.cli("recover", package).stdout)
        self.assertEqual(lib.load_app(self.root, package, verify=True)[1]["version_code"], 2)
        self.assertFalse((directory / lib.JOURNAL).exists())
        self.assertIn("No interrupted", self.cli("recover", package).stdout)

    def test_interrupted_staging_keeps_the_active_apk(self):
        first = self.apk("v1.apk")
        directory, _, apk, _ = self.install(first)
        self.install(self.apk("v2.apk", 2), "update")
        with patch.object(core.ctypes, "CDLL", side_effect=OSError("power loss")), self.assertRaisesRegex(OSError, "power loss"):
            self.install(self.apk("v3.apk", 3), "update")
        self.assertEqual(apk.read_bytes(), first.read_bytes())
        self.assertEqual(lib.load_app(self.root, package, verify=True)[1]["version_code"], 1)
        self.assertEqual(lib.load_candidate(directory, lib.load_app(self.root, package)[1], verify=True)
                         ["config"]["version_code"], 2)
        self.assertEqual([p.name for p in directory.iterdir() if p.name.startswith(".discarded")], [])

    def test_lock_readers_exclude_writers(self):
        path = self.apk("v1.apk")
        with lib.lock(self.root, False):
            self.install(path, dry_run=True)
            with self.assertRaisesRegex(ValueError, "busy"):
                self.install(path)
        self.assertEqual(self.install(path)[1]["version_code"], 1)

    def test_fsync_failure_after_exchange_keeps_both_candidate_directories(self):
        directory, _, _, _ = self.install(self.apk("v1.apk"))
        self.install(self.apk("v2.apk", 2), "update")
        before = core.load_candidate(directory, core.load_app(self.root, package)[1])["config"]
        sync = core.sync_dir

        def interrupt(path):
            if path == directory:
                raise OSError("directory could not be synchronised")
            return sync(path)

        with patch.object(core, "sync_dir", interrupt), self.assertRaises(core.CandidatePublicationUncertain):
            self.install(self.apk("v3.apk", 3), "update")
        _, active, _ = core.load_app(self.root, package, verify=True)
        current = core.load_candidate(directory, active, verify=True)["config"]
        preserved, = directory.glob(".import-*")
        self.assertEqual(core.read_json(preserved / "config.json"), before)
        self.assertEqual((active["version_code"], current["version_code"]), (1, 3))

    def test_configuration_precedence(self):
        directory, config, apk, _ = self.install(self.apk("v1.apk", activity=".Old"))
        config["shared_folders"] = {"defaults": [], "custom": [
            {"path": str(self.home / "Books and Comics"), "name": "Books", "read_only": True}]}
        lib.atomic_json(directory / "config.json", config)
        self.assertEqual(lib.runtime_app(self.root, str(apk))[0], f"none,Books={self.home / 'Books and Comics'}:ro")
        for value in ("", "Music"):
            with patch.dict(os.environ, {"LEPTON_SHARED_FOLDERS": value}):
                self.assertIsNone(lib.runtime_app(self.root, str(apk))[0])
        self.assertIsNone(lib.runtime_app(self.root, str(self.home / "download.apk")))
        # The launch starts the activity of the version it installs.
        self.assertEqual(lib.runtime_app(self.root, str(apk))[3], ".Old")
        self.install(self.apk("v2.apk", 2, activity=".New"), "update")
        self.assertEqual(lib.runtime_app(self.root, str(apk))[3], ".New")
        lib.reject_candidate(directory, lib.load_candidate(directory, config)["config"]["revision"], "refused")
        self.assertEqual(lib.runtime_app(self.root, str(apk))[3], ".Old")
        config["shared_folders"]["custom"][0]["read_only"] = "no"
        with self.assertRaisesRegex(ValueError, "Invalid custom"):
            lib.sharing(config)

    def test_sharing_settings_command(self):
        # Lepton shares nothing unless asked; a folder is read-only unless :rw.
        self.install(self.apk("v1.apk"))
        for args, saved, option in (
                (("defaults", "all"), {"defaults": list(core.DEFAULTS)}, ",".join(core.DEFAULTS)),
                (("defaults", "Music", "Pictures:rw"), {"defaults": ["Music", "Pictures:rw"]}, "Music,Pictures:rw"),
                (("defaults", "none"), {"defaults": []}, "none"),
                (("defaults",), {}, None)):
            self.cli("config", package, *args)
            config = lib.load_app(self.root, package)[1]
            self.assertEqual({k: v for k, v in config["shared_folders"].items() if k != "custom"}, saved, args)
            self.assertEqual(lib.sharing(config), option, args)
        (self.home / "Saves").mkdir()
        (self.home / "Books").mkdir()
        self.cli("config", package, "share-add", "--name", "Saves", "--path", str(self.home / "Saves"), "--read-write")
        self.cli("config", package, "share-add", "--name", "Books", "--path", str(self.home / "Books"))
        config = lib.load_app(self.root, package)[1]
        self.assertEqual(lib.sharing(config), f"Saves={self.home / 'Saves'}:rw,Books={self.home / 'Books'}:ro")
        # Choosing folders after adding some keeps the two apart (the saved
        # list was once extended with the added folders).
        self.cli("config", package, "defaults", "Pictures")
        config = lib.load_app(self.root, package)[1]
        self.assertEqual(config["shared_folders"]["defaults"], ["Pictures"])
        self.assertEqual(lib.sharing(config), f"Pictures,Saves={self.home / 'Saves'}:rw,Books={self.home / 'Books'}:ro")
        self.assertEqual(lib.sharing(config), lib.sharing(config))
        result = self.cli("config", package, "share-add", "--name", "X", "--path", str(self.home / "Books"),
                          "--read-only", "--read-write", check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("not allowed with", result.stderr)

    def test_obb_and_removal_preserve_external_data(self):
        path = self.apk("v1.apk")
        obb = self.home / f"main.1.{package}.obb"
        obb.write_text("test OBB")
        directory, _, _, _ = self.install(path, obbs=[obb])
        wrong = self.home / "main.2.other.app.obb"
        wrong.write_text("wrong app")
        with self.assertRaisesRegex(ValueError, "Invalid or duplicate OBB"):
            self.install(self.apk("v2.apk", 2), "update", obbs=[wrong])
        patch_obb = self.home / f"patch.2.{package}.obb"
        patch_obb.write_text("patch")
        self.install(self.apk("v2.apk", 2), "update", obbs=[patch_obb])
        self.assertFalse((directory / "obb" / patch_obb.name).exists())  # with the staged APK
        self.promote()
        self.assertEqual((directory / "obb" / patch_obb.name).read_text(), "patch")
        self.assertEqual((directory / "obb" / obb.name).read_text(), "test OBB")
        profile = self.home / "compatdata"
        profile.mkdir()
        (profile / "save").write_text("save")
        transfer = self.root / lib.STORAGE / "transfer"
        transfer.parent.mkdir(exist_ok=True)  # an earlier version's Container Storage
        transfer.write_text("transfer")
        self.cli("uninstall", package, "--yes")
        self.assertFalse(directory.exists())
        self.assertEqual((profile / "save").read_text(), "save")
        self.assertEqual(transfer.read_text(), "transfer")

    def test_status_reports_unavailable_library(self):
        self.install(self.apk("v1.apk"))
        self.install(self.apk("v2.apk", 2), "update")
        status = self.cli("status").stdout
        self.assertIn("(available)", status)
        self.assertIn("[update 2 (2) staged]", status)
        self.root.rename(self.home / "away")
        result = self.cli("status", check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("UNAVAILABLE", result.stdout)
        self.assertIn("Google Play still start", result.stdout)
        self.assertFalse(self.root.exists())


@contextlib.contextmanager
def without_file_digest():
    """Python 3.9 and 3.10, as on older SteamOS and distributions: no
    hashlib.file_digest (v0.4.0-beta.1 APKM installs failed on it)."""
    saved = hashlib.__dict__.get("file_digest")
    if saved:
        del hashlib.file_digest
    try:
        yield
    finally:
        if saved:
            hashlib.file_digest = saved


class ChecksumTests(LibraryCase):
    """APK and APKM installs and their SHA-256 checks on every supported Python."""

    def library_files(self):
        return sorted(str(path.relative_to(self.root)) for path in self.root.rglob("*")
                      if lib.STORAGE not in path.relative_to(self.root).parts)

    def test_sha256_reads_files_in_chunks(self):
        chunk = 1 << 20
        with without_file_digest():
            for size in (0, 1, chunk - 1, chunk, chunk + 1, 3 * chunk + 17):
                path = self.home / f"data-{size}"
                data = os.urandom(size)
                path.write_bytes(data)
                self.assertEqual(lib.sha256(path), hashlib.sha256(data).hexdigest(), size)

    def test_apk_and_apkm_install_without_file_digest(self):
        with without_file_digest():
            apk = self.apk("game.apk", pkg="org.example.single")
            _, config, active, _ = self.install(apk)
            self.assertEqual(config["sha256"], hashlib.sha256(apk.read_bytes()).hexdigest())
            self.assertEqual(active.read_bytes(), apk.read_bytes())
            self.assertEqual(config["apks"], {"base.apk": config["sha256"]})
            lib.load_app(self.root, "org.example.single", verify=True)

            bundle = self.bundle("game.apkm", 1)
            directory, config, active, _ = self.install(bundle)
            self.assertEqual(config["sha256"], hashlib.sha256(bundle.read_bytes()).hexdigest())
            with zipfile.ZipFile(bundle) as archive:
                self.assertEqual(config["apks"], {name: hashlib.sha256(archive.read(name)).hexdigest()
                                                  for name in ("base.apk", "split_config.x86_64.apk")})
            self.install(self.bundle("game v2.apkm", 2), "update")
            lib.load_candidate(directory, config, verify=True)
            self.promote()
            self.assertEqual(lib.load_app(self.root, package, verify=True)[1]["version_code"], 2)

    def test_checksum_validation_detects_changed_files(self):
        directory, config, apk, _ = self.install(self.bundle("v1.apkm", 1))
        self.install(self.bundle("v2.apkm", 2), "update")
        staged = directory / lib.CANDIDATE / apk.name

        def flip_last_byte(path):  # same size, different contents
            data = bytearray(path.read_bytes())
            data[-1] ^= 0xff
            path.write_bytes(bytes(data))

        flip_last_byte(staged)
        with self.assertRaisesRegex(ValueError, "Staged APK contents differ"):
            lib.load_candidate(directory, config, verify=True)
        flip_last_byte(apk)
        with self.assertRaisesRegex(ValueError, "APK contents differ from library metadata"):
            lib.load_app(self.root, package, verify=True)
        # A further update refuses to build on a library APK that changed.
        with self.assertRaisesRegex(ValueError, "APK contents differ"):
            self.install(self.bundle("v3.apkm", 3), "update")

    def test_failed_imports_leave_no_library_entries(self):
        damaged = self.home / "damaged.apkm"
        whole = self.bundle("whole.apkm", 1).read_bytes()
        damaged.write_bytes(whole[:len(whole) // 2])
        failures = {
            "truncated APKM": (damaged, None),
            "mismatched split": (self.bundle("mixed.apkm", 1, pkg="org.other.app"), None),
            # The v0.4.0-beta.1 failure: an error other than ValueError while hashing.
            "APK hash error": (self.apk("game.apk"), AttributeError("no file_digest")),
            "APKM hash error": (self.bundle("game.apkm", 1), AttributeError("no file_digest")),
            "APKM interrupted": (self.bundle("game.apkm", 1), OSError("power loss")),
        }
        before = self.library_files()
        for label, (source, error) in failures.items():
            with self.subTest(label):
                real_sha256, real_rename = lib.sha256, os.rename

                def failing_sha256(path):
                    if isinstance(error, AttributeError):
                        raise error
                    return real_sha256(path)

                def failing_rename(src, dst):
                    if isinstance(error, OSError) and Path(dst) == self.root / package:
                        raise error  # power loss as the new entry is published
                    return real_rename(src, dst)

                with patch.object(core, "sha256", failing_sha256), patch.object(lib.os, "rename", failing_rename), \
                        self.assertRaises(type(error) if error else ValueError):
                    self.install(source)
                self.assertEqual(self.library_files(), before)
                self.assertEqual(lib.app_entries(self.root), [])
        self.assertNotIn(package, self.cli("list", "--tsv").stdout)
        # The command line reports a bad file without a traceback and adds nothing.
        result = self.cli("install", str(damaged), check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(result.stderr.startswith("leptron: "), result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.library_files(), before)

    def test_failed_update_keeps_the_library_app_unchanged(self):
        directory, _, apk, _ = self.install(self.bundle("v1.apkm", 1))
        before = self.library_files()
        damaged = self.home / "damaged.apkm"
        whole = self.bundle("v2.apkm", 2).read_bytes()
        damaged.write_bytes(whole[:len(whole) // 2])
        with self.assertRaises(ValueError):
            self.install(damaged, "update")
        with patch.object(core, "sha256", side_effect=AttributeError("no file_digest")), \
                self.assertRaises(AttributeError):
            self.install(self.bundle("v2.apkm", 2), "update")
        self.assertEqual(self.library_files(), before)
        self.assertIsNone(lib.load_candidate(directory, lib.load_app(self.root, package, verify=True)[1]))


class FakeAndroid:
    """Android's package manager, as far as the runtime installer sees it."""
    timeout = 5

    def __init__(self, refuse=None):
        self.code = None
        self.refuse = refuse
        self.installs = []
        self.abandoned = []

    def wait_ready(self):
        pass

    def installed(self, package):
        # Android uses a new code directory for every installation.
        return self.code and {"code": self.code, "dir": f"/data/app/~~x{len(self.installs)}==/{package}-y=="}

    def checked(self, *args, **kwargs):
        return ""

    def abandon(self, session):
        self.abandoned.append(session)

    def obb(self, package, check=False):
        pass

    def install(self, sources, on_created):
        on_created("7")
        hashes = {}
        for name, size, digest, opener in sources:
            with opener() as stream:
                data = stream.read()
            if len(data) != size:
                raise ValueError("size differs")
            hashes[name] = hashlib.sha256(data).hexdigest()
            if hashes[name] != digest:
                raise ValueError("changed while installing")
        if self.refuse:
            raise runtime.Rejected(self.refuse)
        self.installs.append(hashes)
        base = hashes.pop("base.apk")
        self.code = {"version_code": self.version_for(base), "base": base, "splits": sorted(hashes.values())}

    def version_for(self, digest):
        return self.versions[digest]


class ProfileTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.android = FakeAndroid()
        patcher = patch.object(runtime, "Android", lambda context: self.android)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.profiles = {}

    def profile(self, name):
        baked = self.home / "profiles" / name / "baked"
        if not baked.exists():
            baked.mkdir(parents=True)
            lib.atomic_json(baked / "lepton-managed.json",
                            dict(schema_version=1, package=package, installed=None, pending=None))
        return baked

    def launch(self, name="steam", android=None):
        if android is not None:
            self.android = android
        self.android.versions = {}
        directory = self.root / package
        for config in [lib.load_app(self.root, package)[1]] + [
                c["config"] for c in [lib.load_candidate(directory, lib.load_app(self.root, package)[1])] if c]:
            self.android.versions[config["apks"]["base.apk"]] = config["version_code"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()) as err:
            runtime.profile_install(self.root, package, self.profile(name), "ctx", False)
        self.messages = err.getvalue()
        return out.getvalue().splitlines()

    def receipt(self, name="steam"):
        return lib.read_json(self.profile(name) / "lepton-managed.json")

    def test_last_successful_runtime_replaces_missing_preference(self):
        self.install(self.apk("v1.apk"))
        config = self.root / package / "config.json"
        lib.atomic_json(config, dict(lib.read_json(config), preferred_runtime={"tool_id": "missing"}))
        self.launch()
        baked = self.profile("steam")
        overlay = baked / "data_overlay"
        overlay.mkdir()
        (overlay / "lepton-on-app-exit").touch()
        before = config.read_bytes()
        runtime.remember_launch(self.root, package, baked)
        self.assertEqual(config.read_bytes(), before)
        (overlay / "lepton-on-app-start").touch()
        for name in ("steam-runtime", "cli-runtime"):
            tool = {"tool_id": name, "path": str(self.home / name)}
            with patch("lepton_runtime.tool_metadata", return_value=tool):
                runtime.remember_launch(self.root, package, baked)
            saved = lib.read_json(config)
            self.assertEqual(saved["preferred_runtime"], tool)
            self.assertEqual(saved["standalone_tool"], tool)
            self.assertEqual(saved["revision"], json.loads(before)["revision"])

    def test_first_install_and_ndk_code_identity(self):
        self.install(self.apk("v1.apk"))
        code_dir, code_id = self.launch()
        self.assertEqual(code_dir, f"/data/app/~~x1==/{package}-y==")
        self.assertRegex(code_id, "^[0-9a-f]{64}$")
        self.assertEqual(self.receipt()["installed"]["code"]["version_code"], 1)
        # The profile names its library, so it is still attributed to it
        # while that library's drive is disconnected or after leptron forget.
        self.assertEqual(self.receipt()["library"], {"id": lib.marker_id(self.root), "path": str(self.root)})
        self.assertEqual(len(self.android.installs), 1)
        self.assertEqual(self.launch(), [code_dir, code_id])  # nothing to do
        self.assertEqual(len(self.android.installs), 1)
        # Reinstalling identical APKs gives freshly extracted libraries in a
        # new directory: a new identity, so NDK preparation runs again.
        self.cli("reinstall", package)
        new_dir, new_id = self.launch()
        self.assertEqual(len(self.android.installs), 2)
        self.assertNotEqual((new_dir, new_id), (code_dir, code_id))

    def test_accepted_update_is_promoted(self):
        directory, _, apk, _ = self.install(self.apk("v1.apk"))
        self.launch()
        new = self.apk("v2.apk", 2)
        self.install(new, "update")
        self.assertTrue(runtime.install_pending(self.root, package, self.profile("steam")))
        self.launch()
        self.assertEqual(apk.read_bytes(), new.read_bytes())
        self.assertFalse((directory / lib.CANDIDATE).exists())
        self.assertIn("now the library version", self.messages)
        self.assertFalse(runtime.install_pending(self.root, package, self.profile("steam")))

    def test_refused_update_keeps_the_installed_version(self):
        first = self.apk("v1.apk")
        directory, _, apk, _ = self.install(first)
        self.launch()
        before = dict(self.android.code)
        self.install(self.apk("wrong.apk", 2, key="b"), "update")
        self.android.refuse = "Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: signatures do not match]"
        with self.assertRaisesRegex(ValueError, "refused the update.*unchanged; launch again"):
            self.launch()
        self.assertEqual(self.android.code, before)
        self.assertEqual(apk.read_bytes(), first.read_bytes())
        candidate = lib.load_candidate(directory, lib.load_app(self.root, package)[1])
        self.assertIn("INSTALL_FAILED_UPDATE_INCOMPATIBLE", candidate["rejected"]["error"])
        self.android.refuse = None
        self.launch()  # plays the installed version; the refused update is not retried
        self.assertEqual(self.android.code, before)
        self.assertIn("REFUSED by Android", self.cli("info", package).stdout)
        # A new update replaces the refused one and is tried again.
        self.install(self.apk("v3.apk", 3), "update")
        self.launch()
        self.assertEqual(self.android.code["version_code"], 3)

    def test_transient_failure_is_retried(self):
        self.install(self.apk("v1.apk"))
        self.launch()
        self.install(self.apk("v2.apk", 2), "update")
        with patch.object(FakeAndroid, "install", side_effect=ValueError("Package upload failed: timeout")):
            with self.assertRaisesRegex(ValueError, "upload failed"):
                self.launch()
        candidate = lib.load_candidate(self.root / package, lib.load_app(self.root, package)[1])
        self.assertIsNone(candidate["rejected"])
        self.assertEqual(self.receipt()["pending"]["code"]["version_code"], 2)
        self.launch()
        self.assertEqual(self.android.code["version_code"], 2)

    def test_interruption_after_android_commit(self):
        directory, _, apk, _ = self.install(self.apk("v1.apk"))
        self.launch()
        new = self.apk("v2.apk", 2)
        self.install(new, "update")
        real_save = lib.atomic_json
        calls = []

        def crash_after_commit(path, value):
            # The receipt write after Android's commit never happens.
            if path.name == "lepton-managed.json" and value.get("installed", {}) and \
                    value["installed"]["code"]["version_code"] == 2:
                raise OSError("host interrupted")
            calls.append(path)
            real_save(path, value)

        with patch.object(core, "atomic_json", crash_after_commit), self.assertRaisesRegex(OSError, "interrupted"):
            self.launch()
        self.assertEqual(self.android.code["version_code"], 2)
        self.assertNotEqual(apk.read_bytes(), new.read_bytes())  # not yet promoted
        installs = len(self.android.installs)
        self.launch()
        self.assertEqual(len(self.android.installs), installs)  # verified, not repeated
        self.assertEqual(self.android.abandoned, ["7"])
        self.assertEqual(apk.read_bytes(), new.read_bytes())
        self.assertEqual(self.receipt()["installed"]["code"]["version_code"], 2)

    def test_interruption_after_install_before_promotion(self):
        directory, _, apk, _ = self.install(self.apk("v1.apk"))
        self.launch()
        new = self.apk("v2.apk", 2)
        self.install(new, "update")
        with patch.object(core, "promote_candidate", side_effect=OSError("host interrupted")):
            with self.assertRaises(OSError):
                self.launch()
        self.assertEqual(self.receipt()["installed"]["code"]["version_code"], 2)
        installs = len(self.android.installs)
        self.launch()
        self.assertEqual(len(self.android.installs), installs)
        self.assertEqual(apk.read_bytes(), new.read_bytes())

    def test_interrupted_identical_reinstall_is_retried(self):
        self.install(self.apk("v1.apk"))
        self.launch()
        self.cli("reinstall", package)
        with patch.object(FakeAndroid, "install", side_effect=OSError("host interrupted")):
            with self.assertRaises(OSError):
                self.launch()
        self.assertIsNotNone(self.receipt()["pending"])
        # Same APKs, same directory: not committed, so it is installed again.
        self.launch()
        self.assertEqual(len(self.android.installs), 2)
        self.assertIsNone(self.receipt().get("pending_from"))

    def test_interrupted_identical_reinstall_after_commit(self):
        self.install(self.apk("v1.apk"))
        self.launch()
        self.cli("reinstall", package)
        real_install = FakeAndroid.install

        def commit_then_crash(fake, sources, on_created):
            real_install(fake, sources, on_created)
            raise OSError("host interrupted after commit")

        with patch.object(FakeAndroid, "install", commit_then_crash), self.assertRaises(OSError):
            self.launch()
        self.launch()  # new directory: recognised as committed, not repeated
        self.assertEqual(len(self.android.installs), 2)
        self.assertEqual(self.receipt()["installed"]["revision"], lib.load_app(self.root, package)[1]["revision"])

    def test_unexplained_installed_code_is_refused(self):
        self.install(self.apk("v1.apk"))
        self.android.code = {"version_code": 9, "base": "f" * 64, "splits": []}
        with self.assertRaisesRegex(ValueError, "differs from the last verified state"):
            self.launch()
        self.assertEqual(self.receipt()["installed"], None)

    def test_profiles_update_independently(self):
        self.install(self.apk("v1.apk"))
        steam, standalone = FakeAndroid(), FakeAndroid()
        self.launch("steam", steam)
        self.launch("standalone", standalone)
        self.install(self.apk("v2.apk", 2), "update")
        self.launch("steam", steam)  # accepted and promoted
        self.assertEqual(standalone.code["version_code"], 1)  # untouched until launched
        info = json.loads(self.cli("info", package, "--json").stdout)
        self.assertEqual(sorted(p["installed_version"] for p in info["profiles"]), [1, 2])
        self.launch("standalone", standalone)
        self.assertEqual(standalone.code["version_code"], 2)

    def test_profile_newer_than_library_keeps_its_version(self):
        directory, config, apk, _ = self.install(self.apk("v1.apk"))
        self.launch()
        self.install(self.apk("v2.apk", 2), "update")
        self.launch()
        lib.restore_previous(directory, lib.load_app(self.root, package)[1], apk, dry_run=False)
        self.assertFalse(runtime.install_pending(self.root, package, self.profile("steam")))
        self.launch()
        self.assertEqual(self.android.code["version_code"], 2)
        self.assertIn("newer than the library", self.messages)

    def test_apkm_streams_only_selected_members(self):
        self.install(self.bundle("v1.apkm", 1))
        self.launch()
        self.assertEqual(set(self.android.installs[0]), {"split_config.x86_64.apk"})  # base popped
        directory, config, apk = lib.load_app(self.root, package)
        sources = runtime.install_sources(config, apk)
        self.assertEqual([name for name, *_ in sources], ["base.apk", "split_config.x86_64.apk"])
        with self.assertRaisesRegex(ValueError, "lacks split_config.arm64_v8a.apk"):
            runtime.install_sources(dict(config, apks={"base.apk": "0" * 64,
                                                        "split_config.arm64_v8a.apk": "0" * 64}), apk)

    def test_digest_mismatch_aborts_installation(self):
        self.install(self.apk("v1.apk"))
        directory, config, apk = lib.load_app(self.root, package)
        lib.atomic_json(directory / "config.json", dict(config, apks={"base.apk": "0" * 64}))
        with self.assertRaisesRegex(ValueError, "differ from library metadata|changed while installing"):
            self.launch()
        self.assertIsNone(self.android.code)


RECORDER = r'''#!/usr/bin/env python3
import json, os, sys
with open(os.environ["RECORD"], "a") as log:
    log.write(json.dumps(dict(tool=os.environ.get("TOOL") or os.path.basename(sys.argv[0]), argv=sys.argv[1:],
                              apply_only=os.environ.get("LEPTON_LIBRARY_APPLY_ONLY"))) + "\n")
'''
COMMANDS = {"version", "tools", "shortcuts", "containers", "init", "status", "inspect", "list", "forget", "install", "update", "info", "run", "apply", "add-to-steam",
            "discard", "recover", "restore-apk", "reinstall", "uninstall", "config", "profiles", "library",
            "remove-from-steam", "retained", "reset", "add-to-menu", "remove-from-menu", "migrate", "storage"}


class CommandTests(LibraryCase):
    """The leptron command line: its commands, documentation and hand-off to the launch tools."""

    def setUp(self):
        super().setUp()
        install = tempfile.TemporaryDirectory()  # an install directory outside HOME and the library
        self.addCleanup(install.cleanup)
        self.tools = Path(install.name) / "compat_tool/tools"
        self.tools.mkdir(parents=True)
        for name in ("leptron", "android_library.py", "android_profiles.py", "lepton_host.py", "lepton_library_core.py", "lepton_reset.py", "lepton_retention.py", "lepton_retained_guard.py", "lepton_menu.py", "lepton_games.py", "lepton_standalone.py", "leptron_completion.py", "lepton_steam.py", "lepton-manage-installs", "lepton_runtime.py", "lepton_bundle_lib.py", "lepton_launch.py", "lepton_legacy_tools.py", "lepton_import.py", "lepton_migrate.py", "lepton_storage.py", "lepton_guided_install.py"):
            (self.tools / name).write_bytes((tools / name).read_bytes())
            (self.tools / name).chmod(0o755)
        # lepton-play runs under bash and lepton-add-game under Python; both record their arguments.
        script(self.tools / "lepton-add-game", RECORDER)
        script(self.tools / "lepton-play", 'TOOL=lepton-play exec python3 "$(dirname "$0")/lepton-add-game" "$@"\n')
        self.record = self.home / "record"
        os.environ["RECORD"] = str(self.record)

    def leptron(self, *args, check=True):
        if args and args[0] in ('run','apply'):
            args = (*args, '--tool', str(self.tools.parents[1]))
        return subprocess.run([str(self.tools / "leptron"), *args], text=True, capture_output=True,
                              stdin=subprocess.DEVNULL, check=check)

    def calls(self):
        calls = [json.loads(line) for line in self.record.read_text().splitlines()]
        self.record.unlink()
        return calls

    def test_help_lists_exactly_the_documented_commands(self):
        result = self.leptron("--help")
        self.assertTrue(result.stdout.startswith("usage: leptron "), result.stdout)
        listed = set(re.findall(r"(?m)^    ([a-z][a-z-]*)", result.stdout))
        self.assertEqual(listed, COMMANDS)
        repo = tools.parents[1]
        for doc in ("README.md", "INSTALL-STEAM-DECK.md", "compat_tool/android-library.md", "image-14/docs/release-integration.md",
                    "compat_tool/tools/leptron"):
            text = (repo / doc).read_text()
            used = set(re.findall(r"\bleptron ([a-z][a-z-]*)", text))
            self.assertLessEqual(used, COMMANDS, doc)
        for old in ("import", "play", "remove"):
            self.assertNotEqual(self.leptron(old, package, check=False).returncode, 0, old)

    def test_run_apply_and_add_to_steam_use_the_library_apk(self):
        result = self.leptron("install", str(self.apk("game.apk")))
        self.assertIn(f"Next: leptron add-to-steam {package}, or leptron run {package}", result.stdout)
        apk = str(self.root / package / f"{package}.apk")
        self.leptron("run", package, "--shared-folders", "none")
        self.leptron("apply", package)
        self.leptron("add-to-steam", package, "--userdata", str(self.home / "userdata"))
        run, apply, steam = self.calls()
        # leptron run and apply keep the standalone profile in the library.
        data = str(self.root / lib.PROFILES)
        self.assertEqual((run["tool"], run["argv"], run["apply_only"]),
                         ("lepton-play", [apk, "--tool", str(self.tools.parents[1]), "--data-root", data, "--shared-folders", "none"], None))
        self.assertEqual((apply["tool"], apply["argv"], apply["apply_only"]),
                         ("lepton-play", [apk, "--tool", str(self.tools.parents[1]), "--data-root", data], "true"))
        self.assertEqual((steam["tool"], steam["apply_only"]), ("lepton-add-game", None))
        self.assertEqual(steam["argv"], [apk, "--userdata", str(self.home / "userdata"), "--name", package])

    @staticmethod
    def old_root():
        return Path(os.environ.get("XDG_DATA_HOME") or Path(os.environ["HOME"]) / ".local/share") / "lepton-compat-data"

    def old_profile(self, receipt):
        """A leptron run profile in the old default location."""
        old = self.old_root() / package
        (old / "baked").mkdir(parents=True)
        (old / "baked/lepton-runtime-fingerprint").write_text("ab" * 32)
        (old / "baked/save").write_text("old save")
        if receipt is not None:
            lib.atomic_json(old / "baked/lepton-managed.json", receipt)
        return old

    def data_roots(self, *extra, check=True):
        """The --data-root run and apply pass to lepton-play, and run's output."""
        run = self.leptron("run", package, *extra, check=check)
        if run.returncode:
            return None, None, run
        self.leptron("apply", package, *extra)
        first, second = self.calls()
        roots = [call["argv"][call["argv"].index("--data-root") + 1] for call in (first, second)]
        return roots[0], roots[1], run

    def test_run_and_apply_choose_the_same_profile(self):
        self.leptron("install", str(self.apk("game.apk")))
        new_root = str(self.root / lib.PROFILES)
        self.assertIn(" ", new_root)  # the library path has a space
        old_root = str(self.old_root())
        library_id = lib.marker_id(self.root)
        # No earlier profile: the library's.
        self.assertEqual(self.data_roots()[:2], (new_root, new_root))
        # An explicit --data-root always wins.
        self.assertEqual(self.data_roots("--data-root", "/elsewhere")[:2], ("/elsewhere", "/elsewhere"))
        # An older profile must be explicitly imported, never silently reused.
        old = self.old_profile(dict(schema_version=1, package=package, installed=None, pending=None,
                                    library={"id": library_id, "path": str(self.root)}))
        # Data without profile.json (before v0.5.0): kept, never imported (MT-005).
        _, _, run = self.data_roots(check=False)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn('before v0.5.0', run.stderr)
        self.assertNotIn('profiles import', run.stderr)
        # Pinned (v0.5.0) data: the explicit import procedure.
        (old / 'baked/profile.json').write_text('{}')
        _, _, run = self.data_roots(check=False)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn('profiles import', run.stderr)
        self.assertIn('--from standalone', run.stderr)
        self.assertFalse(self.record.exists())
        self.assertEqual((old / 'baked/save').read_text(), 'old save')
        self.assertFalse((self.root / lib.PROFILES).exists())
        # Another library's profile is left alone.
        lib.atomic_json(old / 'baked/lepton-managed.json', dict(schema_version=1, package=package,
                                                                library={"id": "other"}))
        self.assertEqual(self.data_roots()[:2], (new_root, new_root))
        self.assertEqual((old / 'baked/save').read_text(), 'old save')

    def test_uninstall_keeps_profiles_and_container_storage(self):
        self.leptron("install", str(self.apk("game.apk")))
        refused = self.leptron("uninstall", package, check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("Confirm with --yes", refused.stderr)
        self.assertTrue(refused.stderr.startswith("leptron: "), refused.stderr)
        (self.root / lib.STORAGE).mkdir(exist_ok=True)  # an earlier version's Container Storage
        (self.root / lib.STORAGE / "keep").write_text("kept")
        self.leptron("uninstall", package, "--yes")
        self.assertFalse((self.root / package).exists())
        self.assertEqual((self.root / lib.STORAGE / "keep").read_text(), "kept")


if __name__ == "__main__":
    unittest.main()
