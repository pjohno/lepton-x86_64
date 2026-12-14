#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Independent sysbake preservation (Phase 1e): every profile keeps its own
verified copy of its original Android base, in lepton-base/ beside baked/
(unmanaged) or in the Android Library's shared base store (Library-managed).
Disposable fixture tools and profiles only."""
import base64
import json
import multiprocessing
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compat_tool/tools"))
import lepton_runtime as runtime  # noqa: E402

HELPER = ROOT / "compat_tool/tools/lepton_runtime.py"
PROPS = ("ro.build.version.sdk=34\nro.build.version.security_patch=2024-08-05\nro.build.type=user\n"
         "ro.dalvik.vm.native.bridge=0\n"
         "ro.system.build.fingerprint=Linux-PC/aosp/lepton:14/AP2A/eng.lepton.1:user/test-keys\n")
CACHE_VALUE = b"\x46\x54\xfa\x01\x00\x00\x00\x00"


def xattrs_supported(directory):
    probe = Path(directory) / ".xattr-probe"
    probe.write_text("")
    try:
        os.setxattr(probe, "user.lepton-probe", b"1")
        return True
    except OSError:
        return False
    finally:
        probe.unlink()


def make_tool(root, image="image-1", base="base-1", name="tool"):
    """A tool whose sysbake carries user xattrs in getfattr --dump format,
    with text, empty and base64 values and a read-only file."""
    tool = Path(root) / name
    rootfs = tool / "compat_tool/images/rootfs"
    (rootfs / "system/framework").mkdir(parents=True)
    (rootfs / "vendor").mkdir(parents=True)
    (rootfs / "system/build.prop").write_text(PROPS)
    (rootfs / "vendor/build.prop").write_text("ro.vendor.build.fingerprint=vendor-1\n")
    (rootfs / "system/framework/services.jar").write_text(image)
    sysbake = tool / "compat_tool/sysbake"
    (sysbake / "system").mkdir(parents=True)
    (sysbake / "system/packages.xml").write_text(base)
    (sysbake / "data/com.example").mkdir(parents=True)
    (sysbake / "misc").mkdir()
    (sysbake / "misc/version").write_text("read-only")
    os.chmod(sysbake / "misc/version", 0o440)
    encoded = "0s" + base64.b64encode(CACHE_VALUE).decode()
    (tool / "compat_tool/sysbake.xattrs").write_text(
        "# file: sysbake\n\n"
        "# file: sysbake/data/com.example\n"
        'user.default=""\n'
        f"user.inode_cache={encoded}\n\n"
        "# file: sysbake/system/packages.xml\n"
        'user.serial="7"\n\n'
        "# file: sysbake/misc/version\n\n")
    (tool / "BUNDLE.json").write_text(json.dumps(dict(tool_id=name, display_name=f"Lepton {name}")))
    return tool / "compat_tool"


def ctimes(directory):
    """Every entry's ctime: any write (content, mode, xattrs) changes one."""
    found = {}
    for parent, dirs, files in os.walk(directory):
        for name in [parent] + [os.path.join(parent, n) for n in dirs + files]:
            found[name] = os.lstat(name).st_ctime_ns
    return found


def preserve_in_child(store, sysbake, xattrs, base_id, queue):
    try:
        queue.put(str(runtime.preserve_base(store, sysbake, xattrs, base_id)))
    except Exception as exc:  # noqa: BLE001
        queue.put("error: " + str(exc))


class Case(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(self.cleanup)
        if not xattrs_supported(self.work):
            self.skipTest("this filesystem has no user extended attributes")
        env = mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.work / "cache"),
                                           "XDG_DATA_HOME": str(self.work / "data"), "HOME": str(self.work)})
        env.start()
        self.addCleanup(env.stop)
        self.logs = []
        self.tool = make_tool(self.work / "data")
        self.ident = runtime.identity(self.tool)
        self.library = self.work / "Library"
        self.library.mkdir()

    def cleanup(self):
        for parent, dirs, files in os.walk(self.work):
            for name in dirs + files:
                path = os.path.join(parent, name)
                if not os.path.islink(path):
                    os.chmod(path, 0o700)
        shutil.rmtree(self.work, ignore_errors=True)

    def log(self, message):
        self.logs.append(message)

    def profile(self, name="123", where=None):
        profile = (where or self.work / "compatdata") / name
        (profile / "baked").mkdir(parents=True)
        return profile

    def start(self, profile, managed=False, tool=None):
        """A first launch: pin and preserve, then Android data appears."""
        data = runtime.record_new(profile, tool or self.tool, "com.example.game",
                                  library_root=self.library if managed else None, managed=managed)
        (profile / "baked/data_overlay").mkdir(exist_ok=True)
        (profile / "baked/data_overlay/save").write_text("level 7")
        return data

    def check(self, profile, managed=False, tool=None, **kwargs):
        return runtime.launch_check(profile, tool or self.tool, "com.example.game",
                                    library_root=self.library if managed else None, managed=managed,
                                    log=self.log, **kwargs)

    def prepare(self, profile, managed=False, tool=None, recover=False):
        return runtime.prepare_launch(profile, tool or self.tool, "com.example.game",
                                      library_root=self.library if managed else None, managed=managed,
                                      recover=recover, log=self.log)

    def own_base(self, profile):
        return profile / runtime.PROFILE_BASES / self.ident["base_id"]


class UnmanagedTests(Case):
    def test_first_launch_preserves_the_base_in_the_profile_before_pinning(self):
        profile = self.profile()
        with mock.patch.object(runtime, "write_profile", wraps=runtime.write_profile) as written:
            def pin_after_base(*args, **kwargs):
                self.assertTrue((self.own_base(profile) / "base.json").is_file(), "pinned before preserved")
                return mock.DEFAULT
            written.side_effect = pin_after_base
            data = self.start(profile)
        stored = self.own_base(profile)
        self.assertEqual(data["base"]["store"], "profile")
        self.assertEqual(runtime.base_digest(stored / "sysbake", stored / "sysbake.xattrs"), self.ident["base_id"])
        self.assertEqual(os.getxattr(stored / "sysbake/data/com.example", "user.inode_cache"), CACHE_VALUE)
        self.assertEqual(os.getxattr(stored / "sysbake/data/com.example", "user.default"), b"")
        self.assertEqual(os.getxattr(stored / "sysbake/system/packages.xml", "user.serial"), b"7")
        self.assertEqual(oct(os.lstat(stored / "sysbake/misc/version").st_mode & 0o777), "0o440")
        self.assertEqual(sorted(p.name for p in (profile / runtime.PROFILE_BASES).iterdir()),
                         [".locks", self.ident["base_id"]])

    def test_later_launches_use_the_preserved_copy_and_never_write_to_it(self):
        profile = self.profile()
        self.start(profile)
        before = ctimes(self.own_base(profile))
        for _ in range(2):
            result = self.prepare(profile)
            self.assertEqual(result["status"], "ok", result)
            self.assertEqual(result["base"], str(self.own_base(profile) / "sysbake"))
        self.assertEqual(ctimes(self.own_base(profile)), before)

    def test_a_compatible_tool_change_keeps_the_original_base(self):
        profile = self.profile()
        self.start(profile)
        other = make_tool(self.work / "data", base="base-2", name="other")  # same image, new base
        result = self.prepare(profile, tool=other)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["base"], str(self.own_base(profile) / "sysbake"))
        self.assertEqual([p.name for p in (profile / runtime.PROFILE_BASES).iterdir() if p.name != ".locks"],
                         [self.ident["base_id"]])

    def test_removing_the_original_tool_keeps_the_profile_working(self):
        profile = self.profile()
        self.start(profile)
        other = make_tool(self.work / "data", base="base-2", name="other")
        shutil.rmtree(self.tool.parent / "compat_tool/sysbake")
        result = self.prepare(profile, tool=other)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual((profile / "baked/data_overlay/save").read_text(), "level 7")

    def test_missing_and_corrupted_bases_are_told_apart_and_nothing_changes(self):
        profile = self.profile()
        self.start(profile)
        stored = self.own_base(profile)
        (stored / "sysbake/system/packages.xml").write_text("tampered")
        result = self.prepare(profile)
        self.assertEqual((result["status"], result["reason"]), ("refused", "base-corrupt"), result)
        self.assertIn("LEPTON_RECOVER_BASE=true", result["message"])
        self.assertEqual((stored / "sysbake/system/packages.xml").read_text(), "tampered")
        subprocess.run(["chmod", "-R", "u+rwX", str(stored)], check=True)
        shutil.rmtree(stored)
        result = self.prepare(profile)
        self.assertEqual((result["status"], result["reason"]), ("refused", "base-missing"), result)
        self.assertIn(self.ident["base_id"][:12], result["message"])
        self.assertFalse(stored.exists())
        self.assertEqual((profile / "baked/data_overlay/save").read_text(), "level 7")

    def test_a_removed_extended_attribute_is_corruption(self):
        profile = self.profile()
        self.start(profile)
        os.removexattr(self.own_base(profile) / "sysbake/system/packages.xml", "user.serial")
        result = self.prepare(profile)
        self.assertEqual(result["reason"], "base-corrupt", result)
        self.assertIn("user.serial", result["message"])

    def test_confirmed_recovery_uses_only_an_identical_verified_base(self):
        profile = self.profile()
        self.start(profile)
        stored = self.own_base(profile)
        (stored / "sysbake/system/packages.xml").write_text("tampered")
        other = make_tool(self.work / "data", base="base-2", name="other")
        subprocess.run(["chmod", "-R", "u+rwX", str(self.tool.parent)], check=True)
        shutil.rmtree(self.tool.parent)  # the original tool is gone; only a different base is installed
        refused = self.prepare(profile, tool=other, recover=True)
        self.assertEqual(refused["reason"], "base-corrupt", refused)
        self.assertEqual((stored / "sysbake/system/packages.xml").read_text(), "tampered")
        twin = make_tool(self.work / "data", name="twin")  # identical base, another install
        recovered = self.prepare(profile, tool=other, recover=True)
        self.assertEqual(recovered["status"], "ok", recovered)
        self.assertEqual((stored / "sysbake/system/packages.xml").read_text(), "base-1")
        aside = [p for p in (profile / runtime.PROFILE_BASES).iterdir() if p.name.startswith(".damaged-")]
        self.assertEqual(len(aside), 1, "the damaged copy is kept for diagnosis, not deleted")
        self.assertTrue(twin.is_dir())
        self.assertEqual((profile / "baked/data_overlay/save").read_text(), "level 7")

    def test_recovery_needs_confirmation(self):
        profile = self.profile()
        self.start(profile)
        subprocess.run(["chmod", "-R", "u+rwX", str(self.own_base(profile))], check=True)
        shutil.rmtree(self.own_base(profile))
        self.assertEqual(self.prepare(profile)["reason"], "base-missing")
        self.assertFalse(self.own_base(profile).exists())
        self.assertEqual(self.prepare(profile, recover=True)["status"], "ok")

    def test_development_profiles_acquire_their_exact_base_once(self):
        profile = self.profile()
        runtime.record_new(profile, self.tool, "com.example.game")
        data = json.loads((profile / "baked/profile.json").read_text())
        subprocess.run(["chmod", "-R", "u+rwX", str(profile / runtime.PROFILE_BASES)], check=True)
        shutil.rmtree(profile / runtime.PROFILE_BASES)
        del data["base"]  # pinned by a v0.5.0 development build: no preserved base yet
        (profile / "baked/profile.json").write_text(json.dumps(data))
        other = make_tool(self.work / "data", base="base-2", name="other")
        subprocess.run(["chmod", "-R", "u+rwX", str(self.tool.parent)], check=True)
        shutil.rmtree(self.tool.parent)  # only a different base is installed
        refused = self.prepare(profile, tool=other)
        self.assertEqual(refused["reason"], "base-missing", "never a different base")
        self.assertFalse((profile / runtime.PROFILE_BASES / data["runtime"]["base_id"]).exists())
        make_tool(self.work / "data", name="twin")  # an install with the exact base
        result = self.prepare(profile, tool=other)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(runtime.read_profile(profile)["base"]["store"], "profile")
        self.assertEqual(runtime.read_profile(profile)["runtime"], data["runtime"], "identity unchanged")

    def test_global_store_is_no_longer_used(self):
        profile = self.profile()
        self.start(profile)
        runtime.preserve_base(runtime.retired_global_store(), self.tool / "sysbake", self.tool / "sysbake.xattrs",
                              self.ident["base_id"])
        subprocess.run(["chmod", "-R", "u+rwX", str(self.own_base(profile))], check=True)
        shutil.rmtree(self.own_base(profile))
        other = make_tool(self.work / "data", base="base-2", name="other")
        self.assertEqual(self.prepare(profile, tool=other)["reason"], "base-missing")
        self.assertTrue((runtime.retired_global_store() / self.ident["base_id"]).is_dir(), "never deleted")

    def test_interrupted_copy_publishes_nothing_and_is_cleaned_next_time(self):
        profile = self.profile()
        with mock.patch.object(runtime, "copy_tree", side_effect=runtime.RuntimeError_("Copy failed: disk error")):
            with self.assertRaisesRegex(runtime.RuntimeError_, "disk error"):
                runtime.record_new(profile, self.tool, "com.example.game")
        self.assertIsNone(runtime.read_profile(profile))
        store = profile / runtime.PROFILE_BASES
        self.assertEqual([p for p in store.iterdir() if p.name != ".locks"], [])
        leftover = store / f".import-{self.ident['base_id']}-dead"
        (leftover / "sysbake").mkdir(parents=True)
        self.start(profile)
        self.assertFalse(leftover.exists())

    def test_interruption_after_publication_reuses_the_base(self):
        profile = self.profile()
        runtime.preserve_base(profile / runtime.PROFILE_BASES, self.tool / "sysbake", self.tool / "sysbake.xattrs",
                              self.ident["base_id"])
        stamp = (self.own_base(profile) / "base.json").stat().st_mtime_ns
        self.start(profile)
        self.assertEqual((self.own_base(profile) / "base.json").stat().st_mtime_ns, stamp)

    def test_insufficient_space_is_refused_before_copying(self):
        profile = self.profile()
        full = mock.patch.object(runtime.shutil, "disk_usage", return_value=mock.Mock(free=1024))
        with full, self.assertRaisesRegex(runtime.RuntimeError_, "Not enough free space"):
            runtime.record_new(profile, self.tool, "com.example.game")
        self.assertIsNone(runtime.read_profile(profile))
        self.assertEqual([p for p in (profile / runtime.PROFILE_BASES).iterdir() if p.name != ".locks"], [])

    def test_confirmed_reset_prepares_the_new_base_before_committing(self):
        profile = self.profile()
        self.start(profile)
        old = self.own_base(profile)
        other = make_tool(self.work / "data", base="base-2", name="other")
        new_id = runtime.identity(other)["base_id"]
        with mock.patch.object(runtime, "copy_tree", side_effect=runtime.RuntimeError_("Copy failed")):
            with self.assertRaises(runtime.RuntimeError_):
                runtime.prepare_reset(profile, other)
        self.assertTrue(old.is_dir())
        self.assertEqual(runtime.read_profile(profile)["runtime"]["base_id"], self.ident["base_id"])
        runtime.prepare_reset(profile, other)
        self.assertTrue((profile / runtime.PROFILE_BASES / new_id).is_dir())
        self.assertTrue(old.is_dir(), "the old base stays until the reset is committed")
        shutil.rmtree(profile / "baked/data_overlay")  # the reset itself
        runtime.record_new(profile, other, "com.example.game")
        self.assertEqual(runtime.read_profile(profile)["runtime"]["base_id"], new_id)
        self.assertFalse(old.exists(), "the replaced base goes once the new pin is written")
        self.assertEqual(self.prepare(profile, tool=other)["base"],
                         str(profile / runtime.PROFILE_BASES / new_id / "sysbake"))

    def test_a_copied_profile_backup_restores_base_and_data(self):
        profile = self.profile()
        self.start(profile)
        backup = self.work / "backup/123"
        backup.parent.mkdir()
        subprocess.run(["cp", "-a", str(profile), str(backup)], check=True)  # new inodes
        subprocess.run(["chmod", "-R", "u+rwX", str(profile)], check=True)
        shutil.rmtree(profile)
        os.rename(backup, profile)
        result = self.prepare(profile)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual((profile / "baked/data_overlay/save").read_text(), "level 7")
        self.assertEqual(self.prepare(profile)["status"], "ok")

    def test_unsupported_profiles_are_still_refused_without_preserving(self):
        profile = self.profile()
        (profile / "baked/data_overlay").mkdir()
        result = self.prepare(profile)
        self.assertEqual(result["reason"], "unsupported")
        self.assertFalse((profile / runtime.PROFILE_BASES).exists())


class LibraryTests(Case):
    def store(self):
        return runtime.library_base_store(self.library)

    def test_first_launch_preserves_in_the_library_and_profiles_share_it(self):
        first, second = self.profile("a", self.library / "compatdata"), self.profile("b", self.library / "compatdata")
        data = self.start(first, managed=True)
        self.assertEqual(data["base"]["store"], "library")
        self.assertFalse((first / runtime.PROFILE_BASES).exists())
        stored = self.store() / self.ident["base_id"]
        stamp = (stored / "base.json").stat().st_mtime_ns
        self.start(second, managed=True)
        self.assertEqual((stored / "base.json").stat().st_mtime_ns, stamp, "reused, not copied again")
        self.assertEqual([p.name for p in self.store().iterdir() if not p.name.startswith(".")],
                         [self.ident["base_id"]])
        for profile in (first, second):
            self.assertEqual(self.prepare(profile, managed=True)["base"], str(stored / "sysbake"))

    def test_concurrent_creation_of_one_base_is_safe(self):
        context = multiprocessing.get_context("fork")
        queue = context.Queue()
        children = [context.Process(target=preserve_in_child, args=(
            self.store(), self.tool / "sysbake", self.tool / "sysbake.xattrs", self.ident["base_id"], queue))
            for _ in range(4)]
        for child in children:
            child.start()
        results = {queue.get(timeout=60) for _ in children}
        for child in children:
            child.join()
        self.assertEqual(results, {str(self.store() / self.ident["base_id"])})
        self.assertEqual([p.name for p in self.store().iterdir() if not p.name.startswith(".")],
                         [self.ident["base_id"]])
        self.assertEqual([p.name for p in self.store().iterdir() if p.name.startswith(".import-")], [])

    def test_concurrent_use_never_waits_and_never_writes(self):
        first, second = self.profile("a", self.library / "compatdata"), self.profile("b", self.library / "compatdata")
        self.start(first, managed=True)
        self.start(second, managed=True)
        stored = self.store() / self.ident["base_id"]
        before = ctimes(stored)
        holders = []
        for _ in range(2):  # two running apps on the same base
            sleeper = subprocess.Popen(["sleep", "30"])
            self.addCleanup(sleeper.kill)
            holder = subprocess.Popen([sys.executable, str(HELPER), "hold-base", str(self.store()),
                                       self.ident["base_id"], "--pid", str(sleeper.pid)], stdout=subprocess.PIPE,
                                      text=True)
            self.addCleanup(holder.kill)
            self.assertEqual(holder.stdout.readline().strip(), "locked")
            holders.append(holder)
        began = time.monotonic()
        result = self.prepare(second, managed=True)
        self.assertEqual(result["status"], "ok", result)
        self.assertLess(time.monotonic() - began, 5)
        self.assertEqual(ctimes(stored), before)
        # Recovery of a base in use waits for nobody: it is refused.
        (stored / "sysbake/system/packages.xml").chmod(0o600)
        (stored / "sysbake/system/packages.xml").write_text("tampered")
        refused = self.prepare(second, managed=True, recover=True)
        self.assertEqual(refused["reason"], "base-busy", refused)
        self.assertEqual((stored / "sysbake/system/packages.xml").read_text(), "tampered")

    def test_library_recovery_replaces_a_corrupted_base_for_every_profile(self):
        first = self.profile("a", self.library / "compatdata")
        self.start(first, managed=True)
        stored = self.store() / self.ident["base_id"]
        os.removexattr(stored / "sysbake/data/com.example", "user.inode_cache")
        self.assertEqual(self.prepare(first, managed=True)["reason"], "base-corrupt")
        self.assertEqual(self.prepare(first, managed=True, recover=True)["status"], "ok")
        self.assertEqual(os.getxattr(stored / "sysbake/data/com.example", "user.inode_cache"), CACHE_VALUE)

    def test_library_profiles_never_use_a_profile_copy(self):
        profile = self.profile("a", self.library / "compatdata")
        self.start(profile, managed=True)
        result = runtime.prepare_launch(profile, self.tool, "com.example.game", library_root=self.library,
                                        managed=False, log=self.log)  # the record decides where it lives
        self.assertEqual(result["base"], str(self.store() / self.ident["base_id"] / "sysbake"))


class RemovalTests(Case):
    def test_preserved_bases_need_no_tool_and_images_still_do(self):
        profile = self.profile()
        self.start(profile)
        entries = runtime.dependents([self.tool.parent], [dict(path=str(profile), package="com.example.game")])
        self.assertEqual([e["status"] for e in entries], ["stranded"])
        self.assertIn("image", runtime.describe_dependent(entries[0]))
        self.assertNotIn("base", runtime.describe_dependent(entries[0]).split("image")[0])
        twin = make_tool(self.work / "data", base="base-2", name="twin")  # same image, other base
        entries = runtime.dependents([self.tool.parent], [dict(path=str(profile), package="com.example.game")])
        self.assertEqual([e["status"] for e in entries], ["kept"], "its base is its own: another image suffices")
        self.assertTrue(twin.is_dir())

    def test_an_unpreserved_development_profile_is_protected(self):
        profile = self.profile()
        runtime.record_new(profile, self.tool, "com.example.game")
        data = runtime.read_profile(profile)
        del data["base"]
        runtime.atomic_json(profile / "baked/profile.json", data)
        subprocess.run(["chmod", "-R", "u+rwX", str(profile / runtime.PROFILE_BASES)], check=True)
        shutil.rmtree(profile / runtime.PROFILE_BASES)
        make_tool(self.work / "data", base="base-2", name="twin")
        entries = runtime.dependents([self.tool.parent], [dict(path=str(profile), package="com.example.game")])
        self.assertEqual([e["status"] for e in entries], ["unpreserved"])
        self.assertIn("Launch it once", runtime.describe_dependent(entries[0]))

    def test_protect_and_the_base_status_are_gone(self):
        self.assertFalse(hasattr(runtime, "protect"))


if __name__ == "__main__":
    unittest.main()
