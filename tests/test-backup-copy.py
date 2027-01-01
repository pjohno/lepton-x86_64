#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""lepton_backup_copy: a profile copy that hard-links the installed code
(#79). Runs on the host without Podman: the fixture's files belong to the
user, so no user namespace is needed."""
import errno
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "compat_tool/tools"
sys.path.insert(0, str(TOOLS))
import lepton_backup_copy as copy  # noqa: E402

APP = "baked/data_overlay/app"
CODE = APP + "/~~abc==/org.example.game-def=="


def inode(path):
    return os.lstat(path).st_ino


def write(path, data, mode=0o644, mtime=1_000_000_000):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(mode)
    os.utime(path, (mtime, mtime))


class BackupCopyCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        base = Path(self.temporary.name)
        self.profile, self.stage = base / "profile", base / "stage"
        write(self.profile / CODE / "base.apk", b"apk")
        write(self.profile / CODE / "lib/arm64/libgame.so", b"elf", 0o755, 347158862)
        os.symlink("base.apk", self.profile / CODE / "alias.apk")
        write(self.profile / "lepton-apkm/0123/base.apk", b"apk")
        write(self.profile / "baked/data_overlay/data/org.example.game/files/save.dat", b"save", 0o600)
        write(self.profile / "baked/profile.json", b"{}")
        write(self.profile / "external/Android/data/org.example.game/files/big.pak", b"download")
        (self.profile / CODE).chmod(0o751)
        os.utime(self.profile / CODE, (1_100_000_000, 1_100_000_000))
        os.utime(self.profile / "baked/data_overlay", (1_200_000_000, 1_200_000_000))
        self.stage.mkdir(mode=0o700)
        self.addCleanup(self.writable, base)

    @staticmethod
    def writable(base):
        for folder, children, _ in os.walk(base):
            for child in children:
                path = os.path.join(folder, child)
                if not os.path.islink(path):
                    os.chmod(path, 0o700)

    def run_copy(self, *linked):
        return copy.copy_profile(self.profile, self.stage, linked or ("baked/data_overlay/app", "lepton-apkm"))

    def tree(self, root):
        rows = []
        for folder, children, files in os.walk(root):
            for name in sorted(children + files):
                path = Path(folder) / name
                info = os.lstat(path)
                content = os.readlink(path) if path.is_symlink() else (path.read_bytes() if path.is_file() else None)
                rows.append((str(path.relative_to(root)), stat.S_IFMT(info.st_mode), stat.S_IMODE(info.st_mode),
                             info.st_mtime_ns if not path.is_symlink() else None, content))
        return sorted(rows)

    def test_code_is_linked_and_everything_else_copied(self):
        result = self.run_copy()
        self.assertEqual(result, {"linked": ["baked/data_overlay/app", "lepton-apkm"], "copied": []})
        self.assertEqual(self.tree(self.stage), self.tree(self.profile), "same files, modes, times and links")
        for relative in (CODE + "/base.apk", CODE + "/lib/arm64/libgame.so", "lepton-apkm/0123/base.apk"):
            self.assertEqual(inode(self.stage / relative), inode(self.profile / relative), relative)
            self.assertEqual(os.lstat(self.profile / relative).st_nlink, 2)
        for relative in ("baked/data_overlay/data/org.example.game/files/save.dat", "baked/profile.json",
                         "external/Android/data/org.example.game/files/big.pak"):
            self.assertNotEqual(inode(self.stage / relative), inode(self.profile / relative), relative)
        self.assertTrue((self.stage / CODE / "alias.apk").is_symlink())

    def test_backup_keeps_code_android_replaces(self):
        self.run_copy()
        # An app update: Android installs into a new folder and deletes the old one.
        old = self.profile / APP / "~~abc=="
        self.writable(old)
        subprocess.run(["rm", "-rf", str(old)], check=True)
        write(self.profile / APP / "~~new==/org.example.game-ghi==/base.apk", b"apk v2")
        self.assertEqual((self.stage / CODE / "base.apk").read_bytes(), b"apk")
        self.assertEqual(os.lstat(self.stage / CODE / "base.apk").st_nlink, 1)

    def test_missing_linked_folders_are_skipped(self):
        subprocess.run(["rm", "-rf", str(self.profile / "lepton-apkm")], check=True)
        self.assertEqual(self.run_copy(), {"linked": ["baked/data_overlay/app"], "copied": []})
        self.assertEqual(self.tree(self.stage), self.tree(self.profile))

    def test_no_linked_folders_copies_everything(self):
        self.assertEqual(copy.copy_profile(self.profile, self.stage, []), {"linked": [], "copied": []})
        self.assertEqual(self.tree(self.stage), self.tree(self.profile))
        self.assertNotEqual(inode(self.stage / CODE / "base.apk"), inode(self.profile / CODE / "base.apk"))

    def test_a_filesystem_without_hard_links_falls_back_to_copying(self):
        refused = OSError(errno.EXDEV, "Invalid cross-device link")
        with mock.patch.object(copy.os, "link", side_effect=refused):
            result = self.run_copy()
        self.assertEqual(result, {"linked": [], "copied": ["baked/data_overlay/app", "lepton-apkm"]})
        self.assertEqual(self.tree(self.stage), self.tree(self.profile))
        self.assertNotEqual(inode(self.stage / CODE / "base.apk"), inode(self.profile / CODE / "base.apk"))

    def test_other_errors_are_not_hidden(self):
        with mock.patch.object(copy.os, "link", side_effect=OSError(errno.EIO, "I/O error")):
            with self.assertRaises(OSError):
                self.run_copy()

    def test_sockets_in_linked_folders_are_copied(self):
        # Bind through the folder's descriptor: the full path can exceed the
        # 108-byte AF_UNIX limit under the workflow runner's temporary folder.
        folder = os.open(str(self.profile / CODE), os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, folder)
        with socket.socket(socket.AF_UNIX) as server:
            server.bind("/proc/self/fd/{}/socket".format(folder))
            self.run_copy()
        self.assertTrue(stat.S_ISSOCK(os.lstat(self.stage / CODE / "socket").st_mode))

    def test_linked_paths_must_stay_inside_the_profile(self):
        for bad in ("/etc", "../x", ""):
            with self.assertRaises(ValueError, msg=bad):
                copy.copy_profile(self.profile, self.stage, [bad])

    def test_command_line_prints_the_result(self):
        result = subprocess.run([sys.executable, "-I", str(TOOLS / "lepton_backup_copy.py"), str(self.profile),
                                 str(self.stage), APP], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout), {"linked": [APP], "copied": []})


if __name__ == "__main__":
    unittest.main()
