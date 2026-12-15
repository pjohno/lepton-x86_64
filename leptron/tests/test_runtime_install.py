# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""runtime install, update and use, with a fake bundle installer.

The fake bundle's "archive" is a JSON file naming the Runtime's identity; its
installer (bash, as a real one) follows the --runtime-only contract: it
writes the status file, and creates a fake Lepton Runtime folder. Releases
come from a fake transport; nothing reaches the network.
"""
import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
from unittest import mock

from support import HomeTestCase, ROOT, inventory
import steam_cases

from leptron import cli, releases

FIXTURES = ROOT / "tests/fixtures/interface"
FAKE = ROOT / "tests/fake-runtime/lepton-runtime"
with open(str(FIXTURES / "describe.json")) as _handle:
    DESCRIBE = json.load(_handle)["stdout"]
with open(str(FIXTURES / "verify.json")) as _handle:
    VERIFY = json.load(_handle)["stdout"]

FAKE_INSTALLER = r'''#!/bin/bash
# A fake Lepton bundle installer for Leptron's tests (--runtime-only contract).
exec python3 -I - "$@" <<'PY'
import json, os, shutil, sys
args = sys.argv[1:]
log = os.environ.get("FAKE_LOG")
if log:
    with open(log, "a") as out:
        out.write(json.dumps(args) + "\n")
def opt(name):
    return args[args.index(name) + 1] if name in args else None
identity = json.load(open(args[-1]))
tool = identity["tool_id"]
data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
standalone = os.path.join(data, "lepton", "compatibilitytools.d")
steam = opt("--steam-root")
tools = os.path.join(steam, "compatibilitytools.d") if steam else None
existing = [(d, layout) for d, layout in ((standalone, "standalone"), (tools, "steam"))
            if d and os.path.isdir(os.path.join(d, tool))]
replace = "--replace" in args
check = "--check" in args
fail = os.environ.get("FAKE_FAIL", "")
status = {"status": "ok", "tool_id": tool, "bundle_id": identity["bundle_id"], "image_id": identity["image_id"],
          "base_id": identity["base_id"], "checked_only": check, "reason": None, "message": None,
          "rolled_back": False, "registration": None, "replaces": None}
def end(code):
    if fail != "nostatus":
        with open(opt("--status-file"), "w") as out:
            json.dump(status, out)
    sys.exit(code)
def failed(reason, message, rolled_back=False):
    status.update(status="failed", reason=reason, message=message, rolled_back=rolled_back)
    end(1)
if replace:
    if not existing:
        failed("failed", "No existing install with tool ID " + tool)
    folder, layout = existing[0]
    status["replaces"] = os.path.join(folder, tool)
else:
    if existing:
        failed("exists", "Already installed at " + os.path.join(existing[0][0], tool) + ".")
    layout = opt("--dest")
    if layout == "steam" and not tools:
        failed("steam-unavailable", "Steam is not available")
    folder = tools if layout == "steam" else standalone
root = os.path.join(folder, tool)
status.update(root=root, layout=layout)
if check:
    end(0)
print("Installing " + tool)
if fail == "install":
    failed("rolled-back", "Could not put the new copy in place.", rolled_back=replace)
if fail == "nostatus":
    sys.exit(1)
settings = None
if replace:
    old = os.path.join(root, "settings.json")
    settings = open(old).read() if os.path.exists(old) else None
    shutil.rmtree(root)
os.makedirs(root)
shutil.copy2(os.environ["FAKE_RUNTIME"], os.path.join(root, "lepton-runtime"))
describe = dict(identity["describe"], root=root)
with open(os.path.join(root, "behaviour.json"), "w") as out:
    json.dump({"describe": {"json": describe}, "verify": {"json": identity["verify"]}}, out)
with open(os.path.join(root, "BUNDLE.json"), "w") as out:
    json.dump({"bundle_id": identity["bundle_id"], "tool_id": tool}, out)
with open(os.path.join(root, "settings.json"), "w") as out:
    out.write(settings or '{"display": "desktop", "rendering": "software", "schema": 1}\n')
if layout == "steam":
    status["registration"] = os.path.join(root, "compatibilitytool.vdf")
    with open(status["registration"], "w") as out:
        out.write('"compatibilitytools"\n{\n "compat_tools"\n {\n  "%s"\n  {\n   "install_path" "."\n'
                  '   "display_name" "%s"\n  }\n }\n}\n' % (tool, tool))
end(0)
PY
'''


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Installs(HomeTestCase):
    def setUp(self):
        super().setUp()
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        self.log = self.work / "installer.log"
        self.standalone = self.home / ".local/share/lepton/compatibilitytools.d"
        self.environment = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                            "FAKE_LOG": str(self.log), "FAKE_RUNTIME": str(FAKE)}
        self.transport = None
        self.questions = []
        self.answer = None

    # ------------------------------------------------------------ helpers

    def identity(self, version="v0.5.0", tool_id=None, image="a" * 64, base="b" * 64):
        tool_id = tool_id or "lepton_x86_64_" + version.replace(".", "_").replace("-", "_")
        describe = copy.deepcopy(DESCRIBE)
        describe.update(version=version, tool_id=tool_id, image_id=image, base_id=base,
                        display_name="Lepton " + version.lstrip("v"))
        return {"tool_id": tool_id, "bundle_id": version, "image_id": image, "base_id": base,
                "describe": describe, "verify": VERIFY}

    def bundle(self, folder, identity, name=None):
        """NAME.tar.gz, NAME.install.sh and NAME.tar.gz.sha256 in FOLDER."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        name = name or "lepton-x86_64-" + identity["bundle_id"]
        archive = folder / (name + ".tar.gz")
        installer = folder / (name + ".install.sh")
        archive.write_text(json.dumps(identity))
        installer.write_text(FAKE_INSTALLER)
        (folder / (name + ".tar.gz.sha256")).write_text("{}  {}\n{}  {}\n".format(
            sha(archive.read_bytes()), archive.name, sha(installer.read_bytes()), installer.name))
        return archive

    def published(self, *identities):
        """A fake GitHub listing the bundles of IDENTITIES as releases."""
        items, files = [], {}
        for identity in identities:
            tag = identity["bundle_id"]
            folder = self.work / "published" / tag
            archive = self.bundle(folder, identity)
            assets = []
            for path in sorted(folder.iterdir()):
                url = "https://github.com/pjohno/lepton-x86_64/releases/download/{}/{}".format(tag, path.name)
                files[url] = path.read_bytes()
                assets.append({"name": path.name, "size": path.stat().st_size, "state": "uploaded",
                               "browser_download_url": url})
            items.append({"tag_name": tag, "draft": False, "prerelease": False, "assets": assets,
                          "published_at": "2026-12-10T00:00:00Z", "html_url": ""})
        self.transport = Transport({releases.API: (items, None)}, files)
        return self.transport

    def leptron_in_process(self, *args, env=None):
        environment = dict(self.environment, **(env or {}))
        out, err = io.StringIO(), io.StringIO()
        confirm = None
        if self.answer is not None:
            def confirm(question):
                self.questions.append(question)
                return self.answer
        with mock.patch.dict(os.environ, environment, clear=True), \
                mock.patch.object(releases, "Transport", return_value=self.transport), \
                mock.patch.object(cli, "confirmer", return_value=confirm), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def run_json(self, *args, check=0, env=None):
        code, out, err = self.leptron_in_process(*args, "--json", env=env)
        self.assertEqual(code, check, out + err)
        return json.loads(out)

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def make_steam(self):
        return steam_cases.steam(self.home / ".local/share/Steam")

    # ------------------------------------------------------------ files

    def test_unsigned_file_needs_acceptance_and_yes_is_not_enough(self):
        archive = self.bundle(self.work / "b", self.identity())
        for extra in ([], ["--yes"]):
            data = self.run_json("runtime", "install", archive, *extra, check=3)
            self.assertEqual((data["status"], data["reason"]), ("confirmation-required", "unsigned"))
            self.assertEqual(data["actions"][0]["command"], "--accept-unsigned")
        self.assertEqual(self.calls(), [], "nothing from the bundle ran")
        self.assertFalse(self.standalone.exists())
        # Asked on a terminal: "no" installs nothing, "yes" installs.
        self.answer = False
        code, out, err = self.leptron_in_process("runtime", "install", archive)
        self.assertEqual(code, 3, err)
        self.assertIn("not signed", self.questions[0])
        self.answer = True
        code, out, err = self.leptron_in_process("runtime", "install", archive)
        self.assertEqual(code, 0, err)
        self.assertIn("Lepton Runtime 0.5.0 is installed in Lepton's standalone folder.", out)
        self.assertIn("The Lepton Runtime for new apps is unchanged.", out)

    def test_file_installs_into_the_standalone_folder_without_steam(self):
        archive = self.bundle(self.work / "b", self.identity())
        data = self.run_json("runtime", "install", archive, "--accept-unsigned")
        root = self.standalone / "lepton_x86_64_v0_5_0"
        self.assertEqual((data["plan"]["layout"], data["plan"]["trust"], data["installed"]["root"]),
                         ("standalone", "unsigned", str(root)))
        self.assertEqual(data["runtime"]["state"], "ready")
        self.assertEqual(data["check"]["status"], "ok")
        check, install = self.calls()
        for call in (check, install):
            self.assertEqual(call[:2], ["--runtime-only", "--non-interactive"])
            self.assertEqual(call[call.index("--dest") + 1], "standalone")
            self.assertNotIn("--steam-root", call)
            self.assertNotIn("--replace", call)
            self.assertEqual(call[-1], str(archive.resolve()))
        self.assertIn("--check", check)
        self.assertNotIn("--check", install)
        # Installing it again is refused before anything changes.
        before = inventory(self.home)
        data = self.run_json("runtime", "install", archive, "--accept-unsigned", check=3)
        self.assertEqual(data["reason"], "already-installed")
        self.assertEqual(inventory(self.home), before)

    def test_steam_is_the_default_when_found_and_its_folder_is_passed_on(self):
        steam = self.make_steam()
        archive = self.bundle(self.work / "b", self.identity())
        data = self.run_json("runtime", "install", archive, "--accept-unsigned")
        self.assertEqual(data["installed"]["layout"], "steam")
        self.assertEqual(data["installed"]["root"], str(steam.resolve() / "compatibilitytools.d/lepton_x86_64_v0_5_0"))
        call = self.calls()[-1]
        self.assertEqual(call[call.index("--steam-root") + 1], str(steam.resolve()))
        self.assertEqual(call[call.index("--dest") + 1], "steam")
        code, out, err = self.leptron_in_process("runtime", "list")
        self.assertIn("Steam", out)
        archive = self.bundle(self.work / "c", self.identity("v0.5.1"))
        data = self.run_json("runtime", "install", archive, "--accept-unsigned", "--standalone")
        self.assertEqual(data["installed"]["layout"], "standalone")

    def test_steam_without_steam_is_refused_before_anything_runs(self):
        archive = self.bundle(self.work / "b", self.identity())
        data = self.run_json("runtime", "install", archive, "--steam", "--accept-unsigned", check=3)
        self.assertEqual(data["reason"], "steam-unavailable")
        self.assertEqual(self.calls(), [])

    def test_an_invalid_signature_is_refused_whatever_the_options(self):
        if not shutil.which("ssh-keygen"):
            self.skipTest("ssh-keygen is needed")
        archive = self.bundle(self.work / "b", self.identity())
        key = self.work / "key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
        manifest = Path(str(archive) + ".sha256")
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", "lepton-release", str(manifest)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertTrue(Path(str(manifest) + ".sig").is_file())
        for extra in ([], ["--accept-unsigned"], ["--accept-unsigned", "--yes"]):
            data = self.run_json("runtime", "install", archive, *extra, check=3)
            self.assertEqual(data["reason"], "signature-invalid", extra)
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.standalone.exists())

    def test_a_damaged_file_is_refused(self):
        archive = self.bundle(self.work / "b", self.identity())
        archive.write_text("changed")
        data = self.run_json("runtime", "install", archive, "--accept-unsigned", check=3)
        self.assertEqual(data["reason"], "checksum")
        self.assertEqual(self.calls(), [])

    def test_dry_run_runs_nothing(self):
        archive = self.bundle(self.work / "b", self.identity())
        before = inventory(self.home)
        data = self.run_json("runtime", "install", archive, "--dry-run")
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["plan"]["layout"], "standalone")
        self.assertEqual(self.calls(), [])
        self.assertEqual(inventory(self.home), before)

    def test_installer_failures_are_reported_and_change_nothing_else(self):
        archive = self.bundle(self.work / "b", self.identity())
        data = self.run_json("runtime", "install", archive, "--accept-unsigned", check=1,
                             env={"FAKE_FAIL": "install"})
        self.assertEqual(data["reason"], "installer-rolled-back")
        self.assertIn("Your installed Lepton Runtimes are unchanged.", data["message"])
        data = self.run_json("runtime", "install", archive, "--accept-unsigned", check=1,
                             env={"FAKE_FAIL": "nostatus"})
        self.assertEqual(data["reason"], "installer")
        code, out, err = self.leptron_in_process("runtime", "install", archive, "--accept-unsigned",
                                                 env={"FAKE_FAIL": "install"})
        self.assertIn("The Lepton Runtime was not installed", err)
        self.assertIn("Installing lepton_x86_64_v0_5_0", err, "the installer's output is shown")

    # ------------------------------------------------------------ reinstall

    def test_reinstall_confirms_the_identity_keeps_settings_and_needs_yes(self):
        identity = self.identity()
        archive = self.bundle(self.work / "b", identity)
        self.run_json("runtime", "install", archive, "--accept-unsigned")
        root = self.standalone / "lepton_x86_64_v0_5_0"
        (root / "settings.json").write_text('{"display": "gamescope", "rendering": "amd", "schema": 1}\n')
        data = self.run_json("runtime", "install", archive, "--reinstall", "--accept-unsigned", check=3)
        self.assertEqual((data["status"], data["reason"]), ("confirmation-required", "confirm-reinstall"))
        self.assertEqual(self.calls()[-1][-1], str(archive.resolve()))
        self.assertIn("--check", self.calls()[-1], "only the preflight ran")
        data = self.run_json("runtime", "install", archive, "--reinstall", "--accept-unsigned", "--yes")
        self.assertEqual(data["plan"]["replaces"], str(root))
        call = self.calls()[-1]
        self.assertIn("--replace", call)
        self.assertNotIn("--dest", call)
        self.assertEqual(json.loads((root / "settings.json").read_text())["display"], "gamescope")
        data = self.run_json("runtime", "install", archive, "--reinstall", "--steam", "--yes",
                             "--accept-unsigned", check=3)
        self.assertEqual(data["reason"], "usage")

    def test_reinstall_refuses_another_runtime_with_the_same_version(self):
        archive = self.bundle(self.work / "b", self.identity())
        self.run_json("runtime", "install", archive, "--accept-unsigned")
        before = inventory(self.home)
        for name, other in (("image", self.identity(image="c" * 64)), ("base", self.identity(base="d" * 64)),
                            ("bundle", dict(self.identity(), bundle_id="v0.5.0-gapps"))):
            with self.subTest(name):
                archive = self.bundle(self.work / name, other, name="lepton-x86_64-v0.5.0")
                data = self.run_json("runtime", "install", archive, "--reinstall", "--accept-unsigned", "--yes",
                                     check=3)
                self.assertEqual(data["reason"], "different-runtime")
                self.assertIn("--check", self.calls()[-1])
                self.assertEqual(inventory(self.home), before)

    def test_reinstall_without_an_installed_copy_is_refused(self):
        archive = self.bundle(self.work / "b", self.identity())
        data = self.run_json("runtime", "install", archive, "--reinstall", "--accept-unsigned", "--yes", check=1)
        self.assertEqual(data["reason"], "installer-failed")
        self.assertFalse(self.standalone.exists())

    # ------------------------------------------------------------ releases

    def test_install_a_release_by_version(self):
        self.published(self.identity("v0.5.0"), self.identity("v0.5.1"))
        data = self.run_json("runtime", "install", "0.5.1", "--dry-run")
        self.assertEqual(data["plan"]["release"]["version"], "v0.5.1")
        self.assertEqual(self.transport.downloads, [])
        data = self.run_json("runtime", "install", "0.5.1", "--accept-unsigned")
        self.assertEqual(data["runtime"]["version"], "v0.5.1")
        downloads = self.home / ".cache/leptron/downloads/v0.5.1"
        self.assertEqual(sorted(p.name for p in downloads.iterdir()),
                         ["lepton-x86_64-v0.5.1.install.sh", "lepton-x86_64-v0.5.1.tar.gz",
                          "lepton-x86_64-v0.5.1.tar.gz.sha256"])
        # Installed already: refused before anything is downloaded.
        self.published(self.identity("v0.5.0"), self.identity("v0.5.1"))
        data = self.run_json("runtime", "install", "v0.5.1", "--accept-unsigned", check=3)
        self.assertEqual(data["reason"], "already-installed")
        self.assertEqual(self.transport.downloads, [])
        data = self.run_json("runtime", "install", "0.9.0", "--accept-unsigned", check=3)
        self.assertEqual(data["reason"], "unknown-release")
        data = self.run_json("runtime", "install", "latest", check=3)
        self.assertEqual(data["reason"], "usage")

    def test_update_installs_beside_and_changes_no_choice(self):
        self.published(self.identity("v0.5.0"))
        self.run_json("runtime", "install", "0.5.0", "--accept-unsigned")
        self.run_json("runtime", "use", "0.5.0", "--new-apps")
        config = (self.home / ".config/leptron/config.json").read_text()
        self.published(self.identity("v0.5.0"))
        data = self.run_json("runtime", "update")
        self.assertTrue(data["up_to_date"])
        self.published(self.identity("v0.5.0"), self.identity("v0.5.1"))
        code, out, err = self.leptron_in_process("runtime", "update", "--accept-unsigned")
        self.assertEqual(code, 0, err)
        self.assertIn("Lepton Runtime 0.5.1 is installed", out)
        self.assertIn("Apps using Lepton Runtime 0.5.0 keep it until you choose otherwise.", out)
        self.assertTrue((self.standalone / "lepton_x86_64_v0_5_0").is_dir(), "the older Runtime stays")
        self.assertEqual((self.home / ".config/leptron/config.json").read_text(), config)

    def test_update_with_nothing_installed(self):
        self.published(self.identity("v0.5.0"))
        data = self.run_json("runtime", "update", check=3)
        self.assertEqual(data["reason"], "nothing-installed")

    # ------------------------------------------------------------ use

    def test_choose_the_runtime_for_new_apps(self):
        self.assertIsNone(self.run_json("runtime", "use")["new_apps_runtime"])
        archive = self.bundle(self.work / "b", self.identity())
        self.run_json("runtime", "install", archive, "--accept-unsigned")
        code, out, err = self.leptron_in_process("runtime", "use", "0.5.0")
        self.assertEqual(code, 2)
        self.assertIn("--new-apps", err)
        chosen = self.run_json("runtime", "use", "0.5.0", "--new-apps")["new_apps_runtime"]
        self.assertEqual(chosen["tool_id"], "lepton_x86_64_v0_5_0")
        path = self.home / ".config/leptron/config.json"
        self.assertEqual(os.stat(str(path)).st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(path.read_text())["new_apps_runtime"], chosen)
        self.assertEqual(self.run_json("runtime", "use")["new_apps_runtime"], chosen)
        code, out, err = self.leptron_in_process("status")
        self.assertIn("New apps: Lepton Runtime 0.5.0", out)
        self.assertIsNone(self.run_json("runtime", "use", "--default", "--new-apps")["new_apps_runtime"])
        code, out, err = self.leptron_in_process("status")
        self.assertIn("New apps: ask which Lepton Runtime each time", out)
        # An older Runtime without the interface cannot be chosen.
        older = self.standalone / "lepton_x86_64_v0_4_3"
        older.mkdir(parents=True)
        (older / "toolmanifest.vdf").write_text("")
        (older / "BUNDLE.json").write_text(json.dumps({"bundle_id": "v0.4.3", "tool_id": "lepton_x86_64_v0_4_3"}))
        data = self.run_json("runtime", "use", "0.4.3", "--new-apps", check=3)
        self.assertEqual(data["reason"], "no-interface")
        # A damaged settings file is never overwritten.
        path.write_text("{not json")
        data = self.run_json("runtime", "use", "0.5.0", "--new-apps", check=3)
        self.assertEqual(data["reason"], "settings")
        self.assertEqual(path.read_text(), "{not json")
        status = self.run_json("status")
        self.assertIn("settings", [a["reason"] for a in status["runtimes"]["attention"]])


class Transport:
    def __init__(self, pages, files):
        self.pages, self.files, self.downloads = pages, files, []

    def get_json(self, url):
        releases.check_url(url)
        return self.pages[url]

    def download(self, url, destination, progress=None):
        releases.check_url(url)
        self.downloads.append(url.rsplit("/", 1)[-1])
        with open(str(destination), "xb") as out:
            out.write(self.files[url])
        return len(self.files[url])


if __name__ == "__main__":
    import unittest
    unittest.main()
