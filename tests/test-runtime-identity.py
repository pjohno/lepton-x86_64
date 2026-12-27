#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Android image/base identity, profile.json, the base store and per-profile
locks (lepton_runtime.py), on disposable fixture tools and profiles."""
import json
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
import lepton_profile_inventory as inventory  # noqa: E402
import lepton_reset as reset  # noqa: E402
import lepton_host as host  # noqa: E402
import lepton_runtime as runtime  # noqa: E402

HELPER = ROOT / "compat_tool/tools/lepton_runtime.py"
PROPS = ("ro.build.version.sdk=34\nro.build.version.security_patch=2024-08-05\nro.build.type=user\n"
         "ro.dalvik.vm.native.bridge=0\n"
         "ro.system.build.fingerprint=Linux-PC/aosp/lepton:14/AP2A/eng.lepton.1:user/test-keys\n")


def make_tool(root, image="image-1", base="base-1", name="tool"):
    tool = Path(root) / name
    rootfs = tool / "compat_tool/images/rootfs"
    (rootfs / "system/framework").mkdir(parents=True)
    (rootfs / "vendor").mkdir(parents=True)
    (rootfs / "system/build.prop").write_text(PROPS)
    (rootfs / "vendor/build.prop").write_text("ro.vendor.build.fingerprint=vendor-1\n")
    (rootfs / "system/framework/services.jar").write_text(image)
    (rootfs / "system/bin").mkdir()
    os.symlink("app_process64", rootfs / "system/bin/app_process")
    overlay = tool / "compat_tool/images/rootfs_overlay/system/bin"
    overlay.mkdir(parents=True)
    (overlay / "helper").write_text("host-side 1")
    sysbake = tool / "compat_tool/sysbake"
    (sysbake / "system").mkdir(parents=True)
    (sysbake / "system/packages.xml").write_text(base)
    (tool / "compat_tool/sysbake.xattrs").write_text("# file: sysbake/system\nuser.overlay.x=0\n")
    (tool / "BUNDLE.json").write_text(json.dumps(dict(tool_id=name, display_name=f"Lepton {name}")))
    return tool / "compat_tool"


class RuntimeCase(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, ignore_errors=True)
        env = mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.work / "cache"),
                                           "XDG_DATA_HOME": str(self.work / "data"), "HOME": str(self.work)})
        env.start()
        self.addCleanup(env.stop)
        self.logs = []

    def log(self, message):
        self.logs.append(message)

    def profile(self, name="123", data=True):
        profile = self.work / "compatdata" / name
        (profile / "baked/data_overlay").mkdir(parents=True)
        if data:
            (profile / "baked/data_overlay/save").write_text("progress")
        return profile


class IdentityTests(RuntimeCase):
    def test_same_image_in_two_tools_has_the_same_identity(self):
        a = make_tool(self.work, name="tool_a")
        b = make_tool(self.work, name="tool_b")
        (b.parent / "BUNDLE.json").write_text('{"tool_id": "other", "display_name": "v0.5.1"}')
        (b / "images/rootfs_overlay/system/bin/helper").write_text("host-side 2")  # host-only change
        ia, ib = runtime.identity(a), runtime.identity(b)
        self.assertEqual(ia["image_id"], ib["image_id"])
        self.assertEqual(ia["base_id"], ib["base_id"])
        self.assertEqual(ia["legacy_fingerprint"], inventory.runtime_fingerprint(a))
        self.assertEqual(ia["manifest"]["sdk"], 34)
        self.assertEqual(ia["manifest"]["build_tags"], "test-keys")

    def test_material_differences_change_the_right_id(self):
        a = make_tool(self.work, name="tool_a")
        b = make_tool(self.work, name="tool_b")
        (b / "images/rootfs/system/lib64").mkdir()
        (b / "images/rootfs/system/lib64/libberberis_arm64.so").write_text("translator")
        c = make_tool(self.work, name="tool_c", base="base-2")
        d = make_tool(self.work, name="tool_d")
        os.chmod(d / "images/rootfs/system/framework/services.jar", 0o600)  # permissions are content too
        ia, ib, ic, idd = (runtime.identity(t) for t in (a, b, c, d))
        self.assertNotEqual(ia["image_id"], ib["image_id"])
        self.assertEqual(ia["base_id"], ib["base_id"])
        self.assertEqual(ia["image_id"], ic["image_id"])
        self.assertNotEqual(ia["base_id"], ic["base_id"])
        self.assertNotEqual(ia["image_id"], idd["image_id"])

    def test_sealed_tool_keeps_its_identity_for_other_cache_homes(self):
        tool = make_tool(self.work)
        record = tool / runtime.IDENTITY_RECORD
        runtime.identity(tool, log=self.log)
        self.assertFalse(record.exists(), "only an installed (sealed) tool keeps a record")
        sealed = runtime.seal(tool, log=self.log)
        self.assertTrue(record.is_file())
        self.assertEqual(json.loads(record.read_text())["image_id"], sealed["image_id"])
        # Another XDG_CACHE_HOME (Leptron's window, a new account) needs no hashing.
        self.logs.clear()
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.work / "other-cache")}):
            self.assertEqual(runtime.identity(tool, log=self.log)["image_id"], sealed["image_id"])
        self.assertEqual(self.logs, [])
        # Changed files are hashed again, and the record follows.
        (tool / "images/rootfs/system/framework/services.jar").write_text("image-2")
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.work / "other-cache")}):
            changed = runtime.identity(tool, log=self.log)
        self.assertEqual(len(self.logs), 1)
        self.assertNotEqual(changed["image_id"], sealed["image_id"])
        self.assertEqual(json.loads(record.read_text())["image_id"], changed["image_id"])
        # A damaged record is ignored, never trusted.
        record.write_text('{"schema": 1, "image_id": "0"}')
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.work / "third-cache")}):
            self.assertEqual(runtime.identity(tool)["image_id"], changed["image_id"])

    def test_installed_tool_without_a_record_gains_one_from_the_cache(self):
        tool = make_tool(self.work)
        runtime.seal(tool)
        record = tool / runtime.IDENTITY_RECORD
        record.unlink()   # as installed by a Runtime from before the record
        self.logs.clear()
        runtime.identity(tool, log=self.log)
        self.assertEqual(self.logs, [], "the cache answered")
        self.assertTrue(record.is_file())

    def test_record_is_only_for_the_tools_own_image_and_base(self):
        tool = make_tool(self.work)
        runtime.seal(tool)
        (tool / runtime.IDENTITY_RECORD).unlink()
        other = make_tool(self.work, image="image-9", name="other")
        runtime.identity(tool, rootfs=other / "images/rootfs")
        self.assertFalse((tool / runtime.IDENTITY_RECORD).exists())
        moved = self.work / "moved"
        shutil.copytree(tool.parent, moved, symlinks=True)
        self.logs.clear()
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.work / "other-cache")}):
            runtime.identity(moved / "compat_tool", log=self.log)
        self.assertEqual(len(self.logs), 1, "a record for another folder is not used")

    def test_cache_is_used_only_while_the_files_are_unchanged(self):
        tool = make_tool(self.work)
        first = runtime.identity(tool, log=self.log)
        self.assertEqual(len(self.logs), 1)
        self.assertEqual(runtime.identity(tool, log=self.log)["image_id"], first["image_id"])
        self.assertEqual(len(self.logs), 1, "second call must come from the cache")
        jar = tool / "images/rootfs/system/framework/services.jar"
        jar.write_text("image-2")
        changed = runtime.identity(tool, log=self.log)
        self.assertEqual(len(self.logs), 2)
        self.assertNotEqual(changed["image_id"], first["image_id"])
        # Replacing a file but forging size and mtime still changes the inode.
        info = jar.stat()
        replacement = jar.with_name("new.jar")
        replacement.write_text("image-3")
        os.utime(replacement, ns=(info.st_atime_ns, info.st_mtime_ns))
        os.replace(replacement, jar)
        self.assertNotEqual(runtime.identity(tool)["image_id"], changed["image_id"])
        # A damaged cache file is ignored, never trusted.
        cache = next((self.work / "cache/lepton/runtime-identity").iterdir())
        cache.write_text('{"schema": 1, "image_id": "0"}')
        self.assertEqual(runtime.identity(tool)["image_id"], runtime.identity(tool, refresh=True)["image_id"])

    def test_restored_xattrs_and_atime_do_not_change_identity(self):
        tool = make_tool(self.work)
        first = runtime.identity(tool, log=self.log)
        os.utime(tool / "sysbake/system/packages.xml", ns=(1, (tool / "sysbake/system/packages.xml").stat().st_mtime_ns))
        os.chmod(tool / "sysbake/system", 0o755)  # same mode: ctime changes only
        self.assertEqual(runtime.identity(tool, log=self.log)["base_id"], first["base_id"])
        self.assertEqual(len(self.logs), 1)

    def test_missing_parts_are_errors(self):
        tool = make_tool(self.work)
        shutil.rmtree(tool / "sysbake")
        with self.assertRaises(runtime.RuntimeError_):
            runtime.identity(tool)


def der(tag, value):
    length = len(value)
    if length < 0x80:
        head = bytes([length])
    else:
        raw = length.to_bytes((length.bit_length() + 7) // 8, "big")
        head = bytes([0x80 | len(raw)]) + raw
    return bytes([tag]) + head + value


def fake_pkcs7(certificate):
    """ContentInfo { signedData, [0] SignedData { version, digests, content, [0] certificates } }."""
    signed = der(0x30, der(0x02, b"\x01") + der(0x31, b"") + der(0x30, der(0x06, b"\x2a\x86\x48")) +
                 der(0xA0, certificate))
    return der(0x30, der(0x06, b"\x2a\x86\x48\x86\xf7\x0d\x01\x07\x02") + der(0xA0, signed))


def prefixed(*parts):
    value = b"".join(parts)
    return len(value).to_bytes(4, "little") + value


def with_signing_block(apk, certificate, scheme=0x7109871A):
    """APK bytes with an APK Signing Block (v2/v3 layout) before the central directory."""
    data = Path(apk).read_bytes()
    eocd = data.rfind(b"PK\x05\x06")
    central = int.from_bytes(data[eocd + 16:eocd + 20], "little")
    signed_data = prefixed(b"") + prefixed(prefixed(certificate))  # digests, certificates
    value = prefixed(prefixed(prefixed(signed_data) + prefixed(b"") + prefixed(b"")))
    pair = (len(value) + 4).to_bytes(8, "little") + scheme.to_bytes(4, "little") + value
    size = len(pair) + 8 + 16
    block = size.to_bytes(8, "little") + pair + size.to_bytes(8, "little") + b"APK Sig Block 42"
    eocd_bytes = bytearray(data[eocd:])
    eocd_bytes[16:20] = (central + len(block)).to_bytes(4, "little")
    Path(apk).write_bytes(data[:central] + block + data[central:eocd] + bytes(eocd_bytes))


class SigningAndKeystoreTests(RuntimeCase):
    def apk(self, name, members):
        import zipfile
        path = self.work / name
        with zipfile.ZipFile(path, "w") as archive:
            for member, content in members.items():
                archive.writestr(member, content)
        return path

    def test_v1_and_v2_certificates_are_read(self):
        import hashlib
        certificate = der(0x30, b"certificate one")
        v1 = self.apk("v1.apk", {"AndroidManifest.xml": b"x", "META-INF/CERT.RSA": fake_pkcs7(certificate)})
        self.assertEqual(runtime.apk_certificate(v1), hashlib.sha256(certificate).hexdigest())
        other = der(0x30, b"certificate two")
        with_signing_block(v1, other)  # the v2 block wins over META-INF
        self.assertEqual(runtime.apk_certificate(v1), hashlib.sha256(other).hexdigest())
        self.assertIsNone(runtime.apk_certificate(self.apk("unsigned.apk", {"a": b"b"})))
        broken = self.apk("broken.apk", {"META-INF/CERT.RSA": b"\x30\x05ab"})
        self.assertIsNone(runtime.apk_certificate(broken))

    def test_manifest_records_platform_certificate_and_keymint(self):
        tool = make_tool(self.work, name="signed")
        rootfs = tool / "images/rootfs"
        certificate = der(0x30, b"platform")
        import zipfile
        with zipfile.ZipFile(rootfs / "system/framework/framework-res.apk", "w") as archive:
            archive.writestr("META-INF/CERT.RSA", fake_pkcs7(certificate))
        vintf = rootfs / "vendor/etc/vintf/manifest"
        vintf.mkdir(parents=True)
        (vintf / "keymint.xml").write_text(
            '<manifest version="8.0" type="device"><hal format="aidl"><name>android.hardware.security.keymint'
            '</name><version>3</version><fqname>IKeyMintDevice/default</fqname></hal><hal format="aidl">'
            '<name>android.hardware.graphics.composer3</name><fqname>IComposer/default</fqname></hal></manifest>')
        ident = runtime.identity(tool)
        import hashlib
        self.assertEqual(ident["manifest"]["platform_certificate"], hashlib.sha256(certificate).hexdigest())
        self.assertEqual(ident["manifest"]["keymint"],
                         ["android.hardware.security.keymint@3/IKeyMintDevice/default"])
        pin = runtime.runtime_pin(ident)
        self.assertEqual((pin["platform_certificate"], pin["keymint"], pin["build_type"]),
                         (ident["manifest"]["platform_certificate"], ident["manifest"]["keymint"], "user"))

    def test_incomplete_cached_identity_is_computed_again(self):
        tool = make_tool(self.work)
        ident = runtime.identity(tool)
        cache = runtime.identity_cache(runtime.tool_paths(tool))
        cached = json.loads(cache.read_text())
        for key in runtime.MANIFEST_KEYS:
            del cached["manifest"][key]
        cache.write_text(json.dumps(cached))
        calls = []
        real = runtime.content_digest
        with mock.patch.object(runtime, "content_digest", side_effect=lambda root: calls.append(root) or real(root)):
            again = runtime.identity(tool)
        self.assertTrue(calls, "an incomplete cache entry is never trusted")
        self.assertEqual(again["image_id"], ident["image_id"])
        self.assertTrue(all(key in json.loads(cache.read_text())["manifest"] for key in runtime.MANIFEST_KEYS))

    def test_form_factor_is_added_to_older_records_without_hashing_again(self):
        tool = make_tool(self.work)
        self.assertEqual(runtime.runtime_pin(runtime.identity(tool))["form_factor"], "phone")
        marker = tool / "images/rootfs" / runtime.bundle.TV_MARKER
        marker.parent.mkdir(parents=True)
        marker.write_text("<permissions/>")
        self.assertEqual(runtime.identity(tool)["manifest"]["form_factor"], "tv")
        cache = runtime.identity_cache(runtime.tool_paths(tool))
        cached = json.loads(cache.read_text())
        del cached["manifest"]["form_factor"]
        cache.write_text(json.dumps(cached))
        with mock.patch.object(runtime, "content_digest", side_effect=AssertionError("hashed again")):
            self.assertEqual(runtime.runtime_pin(runtime.identity(tool))["form_factor"], "tv")


class ProfileTests(RuntimeCase):
    def test_new_matching_and_unsupported_profiles(self):
        tool = make_tool(self.work)
        profile = self.profile(data=False)
        result = runtime.launch_check(profile, tool, existing=False, log=self.log)
        self.assertEqual(result["status"], "new")
        (profile / "baked" / runtime.FINGERPRINT).write_text(runtime.identity(tool)["legacy_fingerprint"])
        created = runtime.record_new(profile, tool, package="com.example.game")
        self.assertEqual(created["history"][-1]["event"], "created")
        result = runtime.launch_check(profile, tool, package="com.example.game", log=self.log)
        own = profile / runtime.PROFILE_BASES / runtime.identity(tool)["base_id"] / "sysbake"
        self.assertEqual((result["status"], result["base"]), ("ok", str(own)), "its own preserved base")
        self.assertEqual(result["profile_id"], created["profile_id"])
        # Android data without profile.json was made before the v0.5.0
        # baseline: refused as unsupported, never adopted, nothing written.
        os.unlink(profile / "baked/profile.json")
        result = runtime.launch_check(profile, tool, log=self.log)
        self.assertEqual((result["status"], result["reason"]), ("refused", "unsupported"))
        self.assertIn("before v0.5.0", result["message"])
        self.assertFalse((profile / "baked/profile.json").exists())
        with self.assertRaisesRegex(runtime.RuntimeError_, "before v0.5.0"):
            runtime.profile_pin(profile)

    def test_refusals_change_nothing(self):
        tool = make_tool(self.work)
        other = make_tool(self.work, image="image-2", name="other")
        profile = self.profile()
        (profile / "baked" / runtime.FINGERPRINT).write_text(runtime.identity(tool)["legacy_fingerprint"])
        runtime.record_new(profile, tool, package="com.example.game")
        before = (profile / "baked/profile.json").read_bytes()
        self.assertEqual(runtime.launch_check(profile, other)["reason"], "image")
        self.assertEqual(runtime.launch_check(profile, tool, package="com.other")["reason"], "package")
        # The legacy fingerprint file no longer decides (R13; see
        # test-fingerprint-retirement.py).
        (profile / "baked" / runtime.FINGERPRINT).write_text("0" * 64)
        self.assertEqual(runtime.launch_check(profile, tool)["status"], "ok")
        (profile / "baked" / runtime.FINGERPRINT).write_text(runtime.identity(tool)["legacy_fingerprint"])
        self.assertEqual((profile / "baked/profile.json").read_bytes(), before)
        for state in ("migrating", "importing", "restoring"):
            data = json.loads(before)
            data["state"] = state
            (profile / "baked/profile.json").write_text(json.dumps(data))
            self.assertEqual(runtime.launch_check(profile, tool)["reason"], "state")
        for damaged in ("{", "[]", json.dumps(dict(json.loads(before), schema=2)),
                        json.dumps(dict(json.loads(before), runtime={}))):
            (profile / "baked/profile.json").write_text(damaged)
            self.assertEqual(runtime.launch_check(profile, tool)["reason"], "metadata")
        os.unlink(profile / "baked/profile.json")
        os.symlink(self.work / "elsewhere.json", profile / "baked/profile.json")
        self.assertEqual(runtime.launch_check(profile, tool)["reason"], "metadata")
        os.unlink(profile / "baked/profile.json")
        (profile / "baked" / runtime.FINGERPRINT).write_text(runtime.identity(other)["legacy_fingerprint"])
        self.assertEqual(runtime.launch_check(profile, tool)["reason"], "unsupported")
        self.assertFalse((profile / "baked/profile.json").exists(), "an unpinned profile is never adopted")

    def test_profile_pinned_to_a_stored_base_mounts_that_base(self):
        old = make_tool(self.work, name="old")
        new = make_tool(self.work, base="base-2", name="new")
        library = self.work / "library"
        library.mkdir()
        profile = self.profile()
        stored = runtime.store_base(old, library)
        self.assertEqual(stored, library / ".lepton/bases" / runtime.identity(old)["base_id"])
        data = runtime.new_profile(runtime.identity(old), runtime.tool_metadata(old))
        data["runtime"]["legacy_fingerprint"] = runtime.legacy_fingerprint(new / "images/rootfs", stored / "sysbake")
        runtime.write_profile(profile, data, "migrated")
        result = runtime.launch_check(profile, new, library_root=library, log=self.log, managed=True)
        self.assertEqual((result["status"], result["base"]), ("ok", str(stored / "sysbake")))
        # The store copy is verified: a changed file makes it unavailable.
        os.chmod(stored / "sysbake/system/packages.xml", 0o644)
        (stored / "sysbake/system/packages.xml").write_text("tampered")
        self.assertEqual(runtime.launch_check(profile, new, library_root=library, managed=True)["reason"],
                         "base-corrupt")

    def test_store_base_is_verified_and_idempotent(self):
        tool = make_tool(self.work)
        library = self.work / "library"
        first = runtime.store_base(tool, library)
        self.assertEqual(runtime.store_base(tool, library), first)
        record = json.loads((first / "base.json").read_text())
        self.assertEqual(record["base_id"], first.name)
        self.assertEqual(runtime.stored_base(first.name, library), (first / "sysbake", first / "sysbake.xattrs"))
        self.assertEqual([p.name for p in first.parent.iterdir() if p.name != runtime.BASE_LOCKS], [first.name],
                         "no temporary leftovers")
        shutil.rmtree(first / "sysbake/system")
        self.assertIsNone(runtime.stored_base(first.name, library))
        with self.assertRaises(runtime.RuntimeError_):
            runtime.store_base(tool, library)  # a damaged copy is never overwritten
        with self.assertRaisesRegex(runtime.RuntimeError_, "never globally"):
            runtime.store_base(tool, None)


class LockTests(RuntimeCase):
    def test_lock_is_exclusive_across_paths_and_processes(self):
        profile = self.profile()
        link = self.work / "link"
        os.symlink(profile, link)
        with runtime.profile_lock(profile):
            with self.assertRaises(runtime.Busy):
                with runtime.profile_lock(link):
                    pass
            result = subprocess.run([sys.executable, "-c", f"""
import sys; sys.path.insert(0, {str(ROOT / 'compat_tool/tools')!r})
import lepton_runtime as r
try:
    with r.profile_lock({str(profile)!r}): print('locked')
except r.Busy: print('busy')"""], capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout.strip(), "busy")
        moved = self.work / "moved"
        with runtime.profile_lock(profile):
            os.rename(profile, moved)
            with self.assertRaises(runtime.Busy):
                with runtime.profile_lock(moved):
                    pass

    def test_hold_lock_lasts_as_long_as_the_launcher(self):
        profile = self.profile()
        launcher = subprocess.Popen(["sleep", "30"])
        self.addCleanup(launcher.kill)
        env = dict(os.environ, LEPTON_PODMAN=str(self.fake_podman("[]")))
        holder = subprocess.Popen([sys.executable, "-E", str(HELPER), "hold-lock", str(profile),
                                   "--pid", str(launcher.pid)], stdout=subprocess.PIPE, text=True, env=env)
        self.addCleanup(holder.kill)
        self.addCleanup(holder.stdout.close)
        self.assertEqual(holder.stdout.readline().strip(), "locked")
        second = subprocess.run([sys.executable, "-E", str(HELPER), "hold-lock", str(profile), "--pid",
                                 str(os.getpid()), "--no-container-check", "--wait", "0.5"], capture_output=True,
                                text=True, env=env)
        self.assertEqual(second.returncode, 3)
        self.assertTrue(second.stdout.startswith("busy"))
        launcher.kill()
        launcher.wait()
        holder.wait(timeout=10)
        with runtime.profile_lock(profile):
            pass

    def test_another_entry_points_container_counts_as_busy(self):
        profile = self.profile()
        containers = [dict(name="lepton-steamlaunch-1", data=str(profile), running=True)]
        with mock.patch.object(host, "lepton_containers", return_value=(containers, True)):
            self.assertEqual(runtime.containers_using(profile, "lepton-steamlaunch-2"), ["lepton-steamlaunch-1"])
            self.assertEqual(runtime.containers_using(profile, "lepton-steamlaunch-1"), [])
            with tempfile.TemporaryFile("w+") as out:
                self.assertEqual(runtime.hold_lock(profile, os.getpid(), "lepton-steamlaunch-2", out=out), 3)
                out.seek(0)
                self.assertIn("lepton-steamlaunch-1", out.read())
        with mock.patch.object(host, "lepton_containers", return_value=([], False)):
            with tempfile.TemporaryFile("w+") as out:
                self.assertEqual(runtime.hold_lock(profile, os.getpid(), out=out, wait=0), 3)

    def fake_podman(self, listing):
        path = self.work / "podman"
        path.write_text(f"#!/bin/sh\ncase \"$1\" in ps) echo '{listing}' ;; *) exit 125 ;; esac\n")
        path.chmod(0o755)
        return path


class ProfileManagementTests(RuntimeCase):
    def test_identify_reads_metadata_and_reset_keeps_it(self):
        tool = make_tool(self.work)
        profile = self.profile()
        (profile / "baked" / runtime.FINGERPRINT).write_text(runtime.identity(tool)["legacy_fingerprint"])
        data = runtime.record_new(profile, tool, package="com.example.game")
        found = reset.identify(profile)
        self.assertTrue(found["identified"])
        self.assertEqual(found["metadata"]["profile_id"], data["profile_id"])
        plan = reset.Plan("reset", str(profile))
        reset.reset_actions(plan, profile, found["owned"], sizes=False)
        deleted = {Path(a["path"]).name for a in plan.actions if a["type"] == "delete"}
        self.assertIn("data_overlay", deleted)
        self.assertNotIn("profile.json", deleted)
        self.assertNotIn(runtime.FINGERPRINT, deleted)
        (profile / "baked/profile.json").write_text("{")
        found = reset.identify(profile)
        self.assertFalse(found["identified"])
        self.assertTrue(any("profile.json" in p for p in found["problems"]))
        self.assertFalse(found["blockers"], "damaged metadata is not a reason to refuse a reset")

    def test_deleting_from_a_locked_profile_is_refused(self):
        profile = self.profile()
        plan = reset.Plan("reset", str(profile))
        plan.delete(profile / "baked/data_overlay", profile, "Android data", False)
        with runtime.profile_lock(profile):
            with mock.patch.object(host, "mount_points", return_value=([], True)):
                with self.assertRaises(host.Refused):
                    reset.carry_out(plan)
        self.assertTrue((profile / "baked/data_overlay/save").exists())


if __name__ == "__main__":
    unittest.main()
