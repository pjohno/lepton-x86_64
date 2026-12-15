# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Finding Lepton Runtimes: Steam's folder, the places Leptron looks, trust,
the cache, and choosing a Runtime by version, name or tool ID."""
import copy
import json
import os
from pathlib import Path
import shutil
from unittest import mock

from support import HomeTestCase, ROOT, inventory
import steam_cases

from leptron import steam

FIXTURES = ROOT / "tests/fixtures/interface"
FAKE = ROOT / "tests/fake-runtime/lepton-runtime"
with open(str(FIXTURES / "describe.json")) as _handle:
    DESCRIBE = json.load(_handle)["stdout"]
with open(str(FIXTURES / "verify.json")) as _handle:
    VERIFY = json.load(_handle)["stdout"]


class Umask(HomeTestCase):
    def setUp(self):
        super().setUp()
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        self.outside = self.work / "outside"
        self.outside.mkdir()


class SteamFolder(Umask):
    def resolve(self, extra=None):
        env = dict({"HOME": str(self.home)}, **(extra or {}))
        with mock.patch.dict(os.environ, env, clear=True):
            return steam.resolve()

    def test_every_case(self):
        for name in steam_cases.CASES:
            with self.subTest(case=name):
                shutil.rmtree(str(self.home))
                self.home.mkdir()
                shutil.rmtree(str(self.outside))
                self.outside.mkdir()
                expected = steam_cases.build(name, self.home, self.outside)
                result = self.resolve()
                self.assertEqual(result.state, expected, result.problem)
                if expected == "found":
                    self.assertTrue(result.root.is_absolute())
                    self.assertEqual(result.root, result.root.resolve())
                else:
                    self.assertIsNone(result.root)
                    self.assertTrue(result.problem)

    def test_two_roots_names_both(self):
        steam_cases.build("two-roots", self.home, self.outside)
        problem = self.resolve().problem
        self.assertIn("Two different Steam folders", problem)
        self.assertIn(str(self.home / ".steam/root"), problem)

    def test_override_replaces_the_candidates(self):
        steam_cases.steam(self.outside / "elsewhere")
        steam_cases.steam(self.home / ".local/share/Steam")
        result = self.resolve({"LEPTRON_STEAM_ROOT": str(self.outside / "elsewhere")})
        self.assertEqual((result.state, result.root), ("found", (self.outside / "elsewhere").resolve()))
        result = self.resolve({"LEPTRON_STEAM_ROOT": str(self.outside / "missing")})
        self.assertEqual(result.state, "refused")

    def test_tools_folder(self):
        root = steam_cases.steam(self.home / "Steam")
        self.assertEqual(steam.tools_dir(root), ((root / "compatibilitytools.d").resolve(), None))
        os.chmod(str(root / "compatibilitytools.d"), 0o777)
        folder, problem = steam.tools_dir(root)
        self.assertIsNone(folder)
        self.assertIn("writable by every user", problem)


class Vdf(Umask):
    def write(self, text):
        path = self.work / "x.vdf"
        path.write_text(text)
        return path

    def test_registration(self):
        path = self.write('"compatibilitytools" { "compat_tools" { "lepton_a" { "install_path" "/x/y" '
                          '"display_name" "Lepton A" // comment\n } } }')
        self.assertEqual(steam.read_registration(path),
                         {"tool_id": "lepton_a", "display_name": "Lepton A", "install_path": "/x/y"})

    def test_not_one_tool(self):
        for text in ('"compatibilitytools" { "compat_tools" { } }',
                     '"compatibilitytools" { "compat_tools" { "a" { } "b" { } } }',
                     '"compatibilitytools" { "compat_tools" { "bad id!" { } } }',
                     '"x" "y" "x" "z"', '"unterminated', '{', ''):
            self.assertIsNone(steam.read_registration(self.write(text)), text)

    def test_registration_root(self):
        path = self.work / "compatibilitytools.d/a.vdf"
        self.assertEqual(steam.registration_root({"install_path": "."}, path), path.parent)
        self.assertIsNone(steam.registration_root({"install_path": "relative"}, path))
        self.assertIsNone(steam.registration_root({"install_path": None}, path))
        old = self.work / "old"
        (old / "sub").mkdir(parents=True)
        (old / "BUNDLE.json").write_text("{}")
        self.assertEqual(steam.registration_root({"install_path": str(old / "sub")}, path), old)
        self.assertEqual(steam.registration_root({"install_path": str(old)}, path), old)


class Places(Umask):
    """The discovery matrix, through `leptron runtime list --json`."""

    def setUp(self):
        super().setUp()
        self.standalone = self.home / ".local/share/lepton/compatibilitytools.d"

    def make_runtime(self, folder, version="v0.5.0", tool_id=None, **describe):
        folder = Path(folder)
        folder.mkdir(parents=True)
        shutil.copy2(str(FAKE), str(folder / "lepton-runtime"))
        tool_id = tool_id or "lepton_x86_64_" + version.replace(".", "_").replace("-", "_").lstrip("v")
        data = copy.deepcopy(DESCRIBE)
        data.update(version=version, tool_id=tool_id, root=str(folder),
                    display_name="Lepton {}".format(version.lstrip("v")), **describe)
        (folder / "behaviour.json").write_text(json.dumps({"describe": {"json": data}, "verify": {"json": VERIFY}}))
        (folder / "BUNDLE.json").write_text(json.dumps({"bundle_id": version, "tool_id": tool_id}))
        (folder / "toolmanifest.vdf").write_text("")
        return folder

    def make_older(self, folder, version="v0.4.3", tool_id="lepton_x86_64_v0_4_3", nested=False):
        folder = Path(folder)
        (folder / "sub").mkdir(parents=True)
        (folder / ("sub" if nested else ".") / "toolmanifest.vdf").write_text("")
        (folder / "BUNDLE.json").write_text(json.dumps({"bundle_id": version, "tool_id": tool_id}))
        return folder

    def make_steam(self):
        self.steam = steam_cases.steam(self.home / ".local/share/Steam")
        self.tools = self.steam / "compatibilitytools.d"
        return self.steam

    def register(self, tool_id, install_path, folder=None, display_name=None):
        path = (folder or self.tools) / (tool_id + ".vdf" if folder is None else "compatibilitytool.vdf")
        path.write_text('"compatibilitytools"\n{\n "compat_tools"\n {\n  "%s"\n  {\n   "install_path" "%s"\n'
                        '   "display_name" "%s"\n  }\n }\n}\n' % (tool_id, install_path, display_name or tool_id))
        return path

    def calls(self, folder):
        path = Path(folder) / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def found(self, *args, env=None):
        return self.leptron_json("runtime", "list", "--json", *args, env=env)

    def by_path(self, found):
        return {entry["path"]: entry for entry in found["runtimes"]}

    # ------------------------------------------------------------ places

    def test_nothing_anywhere(self):
        found = self.found()
        self.assertEqual((found["runtimes"], found["notes"]), ([], []))
        self.assertEqual(found["steam"]["state"], "absent")
        code, out, err = self.leptron("runtime", "list", check=0)
        self.assertIn("No Lepton Runtime was found.", out)
        self.assertIn(str(self.standalone), out)

    def test_standalone_steam_extra_and_external(self):
        self.make_steam()
        standalone = self.make_runtime(self.standalone / "lepton_x86_64_0_5_2", "v0.5.2")
        in_steam = self.make_runtime(self.tools / "lepton_x86_64_0_5_1", "v0.5.1")
        self.register("lepton_x86_64_0_5_1", ".", folder=in_steam)
        extra_root = self.work / "extra"
        extra = self.make_runtime(extra_root / "lepton_x86_64_0_5_3", "v0.5.3")
        external = self.make_runtime(self.home / ".local/share/lepton_x86_64_v0_5_0", "v0.5.0")
        self.register("lepton_x86_64_0_5_0", str(external))
        env = dict(self.env, LEPTRON_COMPATIBILITYTOOLS_DIR=str(extra_root))
        found = self.by_path(self.found(env=env))
        self.assertEqual({p: (e["place"], e["state"], e["version"]) for p, e in found.items()}, {
            str(standalone): ("standalone", "ready", "v0.5.2"),
            str(in_steam): ("steam", "ready", "v0.5.1"),
            str(extra): ("extra", "ready", "v0.5.3"),
            str(external): ("external", "ready", "v0.5.0"),
        })
        self.assertTrue(found[str(in_steam)]["steam_registered"])
        self.assertTrue(found[str(external)]["steam_registered"])
        self.assertFalse(found[str(standalone)]["steam_registered"])
        code, out, err = self.leptron("runtime", "list", env=env, check=0)
        self.assertEqual([line.split()[0] for line in out.splitlines()[1:5]], ["v0.5.3", "v0.5.2", "v0.5.1", "v0.5.0"])
        self.assertIn("1 Lepton Runtime is in an older location", out)

    def test_standalone_registered_through_an_external_vdf_is_listed_once(self):
        self.make_steam()
        folder = self.make_runtime(self.standalone / "lepton_x86_64_0_5_2", "v0.5.2")
        registration = self.register("lepton_x86_64_0_5_2", str(folder))
        found = self.found()
        self.assertEqual(len(found["runtimes"]), 1)
        entry = found["runtimes"][0]
        self.assertEqual((entry["place"], entry["registration"], entry["steam_registered"], entry["duplicate"]),
                         ("standalone", str(registration), True, False))

    def test_external_registration_to_a_missing_folder(self):
        self.make_steam()
        self.register("lepton_x86_64_gone", str(self.home / ".local/share/gone"))
        entry = self.found()["runtimes"][0]
        self.assertEqual((entry["state"], entry["reason"]), ("attention", "registration-target-missing"))

    def test_external_registration_to_something_else_is_reported_and_other_tools_are_ignored(self):
        self.make_steam()
        other = self.home / ".local/share/not-lepton"
        other.mkdir(parents=True)
        self.register("other_tool", str(other))
        proton = self.tools / "Proton-GE"
        proton.mkdir()
        (proton / "toolmanifest.vdf").write_text("")
        self.register("Proton-GE", ".", folder=proton)
        found = self.found()
        self.assertEqual([(e["path"], e["reason"]) for e in found["runtimes"]], [(str(other), "not-a-runtime")])

    def test_symlinked_runtime_folder(self):
        real = self.make_runtime(self.home / "elsewhere/lepton_x86_64_0_5_2", "v0.5.2")
        self.standalone.mkdir(parents=True)
        (self.standalone / "linked").symlink_to(real)
        entry = self.found()["runtimes"][0]
        self.assertEqual((entry["state"], entry["path"], entry["root"]),
                         ("ready", str(self.standalone / "linked"), str(real)))

    def test_same_tool_id_in_two_places(self):
        self.make_steam()
        first = self.make_runtime(self.standalone / "a", "v0.5.2", tool_id="lepton_same")
        second = self.make_runtime(self.tools / "a", "v0.5.2", tool_id="lepton_same")
        self.register("lepton_same", ".", folder=second)
        found = self.found()
        self.assertEqual(sorted(e["path"] for e in found["runtimes"] if e["duplicate"]), sorted([str(first), str(second)]))
        self.assertEqual([n["reason"] for n in found["notes"]], ["duplicate"])
        code, out, err = self.leptron("runtime", "info", "lepton_same")
        self.assertEqual(code, 3)
        data = self.leptron_json("runtime", "info", "lepton_same", "--json", check=3)
        self.assertEqual(data["reason"], "ambiguous")
        self.assertEqual(sorted(data["data"]["candidates"]), sorted([str(first), str(second)]))

    def test_damaged_runtime_needs_attention(self):
        folder = self.make_runtime(self.standalone / "broken", "v0.5.2")
        (folder / "behaviour.json").write_text(json.dumps({"describe": {"stdout": "Traceback", "exit": 1}}))
        entry = self.found()["runtimes"][0]
        self.assertEqual((entry["state"], entry["reason"]), ("attention", "malformed-output"))
        code, out, err = self.leptron("runtime", "list", check=0)
        self.assertNotIn("broken", out)
        self.assertIn("1 more (older, or needing attention)", out)
        code, out, err = self.leptron("runtime", "list", "--all", check=0)
        self.assertIn("Needs attention: {}".format(folder), out)

    def test_older_runtimes_are_information_only(self):
        self.make_steam()
        older = self.make_older(self.tools / "lepton_x86_64_v0_4_3")
        self.register("lepton_x86_64_v0_4_3", ".", folder=older)
        nested = self.make_older(self.home / ".local/share/lepton_x86_64_dev16", "v0.5.0-dev.16",
                                 "lepton_x86_64_dev16", nested=True)
        self.register("lepton_x86_64_dev16", str(nested / "sub"))
        found = self.by_path(self.found())
        self.assertEqual({p: (e["state"], e["version"]) for p, e in found.items()},
                         {str(older): ("older", "v0.4.3"), str(nested): ("older", "v0.5.0-dev.16")})
        code, out, err = self.leptron("runtime", "list", check=0)
        self.assertIn("No usable Lepton Runtime was found.", out)
        code, out, err = self.leptron("runtime", "list", "--all", check=0)
        self.assertIn("older: no management interface", out)
        code, out, err = self.leptron("runtime", "info", "v0.4.3", check=0)
        self.assertIn("without the management interface", out)
        data = self.leptron_json("runtime", "check", "0.4.3", "--json", check=3)
        self.assertEqual(data["reason"], "no-interface")

    def test_half_installed_leftover(self):
        (self.standalone / ".lepton-install.x1").mkdir(parents=True)
        (self.standalone / ".hidden-other").mkdir()
        found = self.found()
        self.assertEqual([(e["state"], e["reason"]) for e in found["runtimes"]], [("attention", "half-installed")])

    def test_a_kept_previous_copy_is_reported_and_never_run(self):
        self.make_steam()
        current = self.make_runtime(self.standalone / "lepton_x86_64_0_5_0", "v0.5.0")
        kept = self.make_runtime(self.standalone / "lepton_x86_64_0_5_0.previous-20261215-101500", "v0.5.0",
                                 tool_id="lepton_x86_64_0_5_0")
        in_steam = self.make_runtime(self.tools / "lepton_x86_64_0_4_9.previous-20261201-090000", "v0.4.9")
        found = self.by_path(self.found())
        self.assertEqual(found[str(current)]["state"], "ready")
        self.assertFalse(found[str(current)]["duplicate"])
        for copy_ in (kept, in_steam):
            self.assertEqual((found[str(copy_)]["state"], found[str(copy_)]["reason"]), ("attention", "previous-copy"))
            self.assertEqual(self.calls(copy_), [], "nothing is run in a kept copy")
        self.assertEqual(found[str(kept)]["version"], "v0.5.0")
        data = self.leptron_json("runtime", "info", "0.5.0", "--json", check=0)
        self.assertEqual(data["runtime"]["path"], str(current))

    def test_extra_folder_problems(self):
        unsafe = self.work / "unsafe"
        unsafe.mkdir(mode=0o777)
        os.chmod(str(unsafe), 0o777)
        afile = self.work / "afile"
        afile.write_text("")
        for value, words in (("relative/path", "not an absolute path"), (str(self.work / "missing"), "does not exist"),
                             (str(unsafe), "not yours alone"), (str(afile), "is not a folder")):
            with self.subTest(value=value):
                found = self.found(env=dict(self.env, LEPTRON_COMPATIBILITYTOOLS_DIR=value))
                self.assertEqual([n["reason"] for n in found["notes"]], ["extra-folder"])
                self.assertIn(words, found["notes"][0]["message"])

    def test_refused_steam_folder_is_a_note(self):
        steam_cases.build("two-roots", self.home, self.outside)
        found = self.found()
        self.assertEqual(found["steam"]["state"], "refused")
        self.assertEqual([n["reason"] for n in found["notes"]], ["steam-folder"])

    # ------------------------------------------------------------ trust

    def test_runtime_not_yours_alone_is_never_run(self):
        folder = self.make_runtime(self.standalone / "shared", "v0.5.2")
        for target, mode in ((folder, 0o775), (folder / "lepton-runtime", 0o777)):
            with self.subTest(target=target.name):
                os.chmod(str(target), mode)
                entry = self.found()["runtimes"][0]
                self.assertEqual((entry["state"], entry["reason"]), ("attention", "untrusted"))
                self.assertEqual(self.calls(folder), [])
                data = self.leptron_json("runtime", "check", "v0.5.2", "--json", check=3)
                self.assertEqual(data["reason"], "untrusted")
                self.assertEqual(self.calls(folder), [])
                os.chmod(str(target), 0o755)

    def test_untrusted_external_registrations_are_never_run(self):
        self.make_steam()
        outside = self.make_runtime(self.outside / "lepton_x86_64_out", "v0.5.2")
        self.register("lepton_x86_64_out", str(outside))
        inside = self.make_runtime(self.home / ".local/share/lepton_x86_64_in", "v0.5.1")
        registration = self.register("lepton_x86_64_in", str(inside))
        os.chmod(str(registration), 0o666)
        shared_parent = self.home / "shared"
        shared_parent.mkdir(mode=0o777)
        os.chmod(str(shared_parent), 0o777)
        deep = self.make_runtime(shared_parent / "lepton_x86_64_deep", "v0.5.3")
        self.register("lepton_x86_64_deep", str(deep))
        found = self.by_path(self.found())
        for folder, words in ((outside, "outside your home"), (inside, "registration"), (deep, str(shared_parent))):
            entry = found[str(folder)]
            self.assertEqual((entry["state"], entry["reason"]), ("attention", "untrusted"), folder)
            self.assertIn(words, entry["message"])
            self.assertEqual(self.calls(folder), [])
        # Named explicitly, by its folder, a Runtime is the user's choice.
        self.leptron("runtime", "info", outside, check=0)
        self.assertEqual(len(self.calls(outside)), 1)

    # ------------------------------------------------------------ order, cache, writes

    def test_order_is_deterministic(self):
        for version in ("v0.5.0", "v0.5.10", "v0.5.2", "v0.5.2-dev.1", "v0.6.0-rc.1"):
            self.make_runtime(self.standalone / ("f" + version), version)
        first = [e["version"] for e in self.found()["runtimes"]]
        self.assertEqual(first, ["v0.6.0-rc.1", "v0.5.10", "v0.5.2", "v0.5.2-dev.1", "v0.5.0"])
        self.assertEqual([e["version"] for e in self.found()["runtimes"]], first)

    def test_cache_hit_and_invalidation(self):
        folder = self.make_runtime(self.standalone / "a", "v0.5.2")
        self.assertFalse(self.found()["runtimes"][0]["cached"])
        self.assertEqual(len(self.calls(folder)), 1)
        self.assertTrue(self.found()["runtimes"][0]["cached"])
        self.assertEqual(len(self.calls(folder)), 1)
        bundle = json.loads((folder / "BUNDLE.json").read_text())
        (folder / "BUNDLE.json").write_text(json.dumps(dict(bundle, changed=True)))
        self.assertFalse(self.found()["runtimes"][0]["cached"])
        self.assertEqual(len(self.calls(folder)), 2)
        # check never trusts the cache.
        self.leptron("runtime", "check", "v0.5.2", check=0)
        self.assertEqual([c[1] for c in self.calls(folder)[2:]], ["describe", "verify"])
        cache = self.home / ".cache/leptron/runtimes.json"
        self.assertEqual(oct(cache.stat().st_mode & 0o777), oct(0o600))
        self.assertEqual(oct(cache.parent.stat().st_mode & 0o777), oct(0o700))

    def test_a_broken_cache_is_ignored(self):
        folder = self.make_runtime(self.standalone / "a", "v0.5.2")
        cache = self.home / ".cache/leptron/runtimes.json"
        cache.parent.mkdir(parents=True)
        for text in ("not json", "[]", '{"schema": 1, "runtimes": []}', '{"schema": 99, "runtimes": {}}'):
            cache.write_text(text)
            self.assertEqual(self.found()["runtimes"][0]["state"], "ready", text)
        self.assertEqual(len(self.calls(folder)), 4)

    def test_discovery_writes_only_leptrons_cache(self):
        self.make_steam()
        folder = self.make_runtime(self.standalone / "a", "v0.5.2")
        self.make_older(self.tools / "old")
        self.register("old", ".", folder=self.tools / "old")
        external = self.make_runtime(self.home / ".local/share/ext", "v0.5.0")
        self.register("ext", str(external))

        def outside_cache():
            return {k: v for k, v in inventory(self.home).items()
                    if k != ".cache" and not k.startswith(".cache/leptron") and not k.endswith("calls.jsonl")}
        before = outside_cache()
        self.found()
        self.leptron("runtime", "list", "--all", check=0)
        self.leptron("runtime", "info", "v0.5.2", check=0)
        self.leptron("status", check=0)
        self.assertEqual(outside_cache(), before)

    def test_status_reads_the_cache_and_runs_nothing(self):
        folder = self.make_runtime(self.standalone / "a", "v0.5.2")
        data = self.leptron_json("status", "--json")
        self.assertEqual(data["runtimes"]["counts"]["unread"], 1)
        self.assertEqual(self.calls(folder), [])
        self.assertFalse((self.home / ".cache").exists())
        code, out, err = self.leptron("status", check=0)
        self.assertIn("1 not read yet: run 'leptron runtime list'", out)
        self.found()
        data = self.leptron_json("status", "--json")
        self.assertEqual(data["runtimes"]["counts"]["ready"], 1)
        self.assertEqual(len(self.calls(folder)), 1)

    def test_status_lists_attention(self):
        self.make_steam()
        external = self.make_runtime(self.home / ".local/share/ext", "v0.5.0")
        self.register("ext", str(external))
        (self.standalone / ".lepton-install.x").mkdir(parents=True)
        self.found()
        data = self.leptron_json("status", "--json")
        self.assertEqual(sorted(a["reason"] for a in data["runtimes"]["attention"]), ["half-installed", "older-location"])
        code, out, err = self.leptron("status", check=0)
        self.assertIn("  Attention:", out)
        self.assertIn("v0.5.0 is in an older location", out)

    # ------------------------------------------------------------ choosing

    def test_choose_by_version_name_tool_id_or_folder(self):
        self.make_steam()
        folder = self.make_runtime(self.standalone / "lepton_x86_64_0_5_2", "v0.5.2")
        for wanted in ("v0.5.2", "0.5.2", "Lepton 0.5.2", "lepton 0.5.2", "lepton_x86_64_0_5_2", str(folder)):
            with self.subTest(wanted=wanted):
                code, out, err = self.leptron("runtime", "info", wanted, check=0)
                self.assertIn("Lepton Runtime:    v0.5.2", out)
        code, out, err = self.leptron("runtime", "info", "0.5.2", check=0)
        self.assertIn("Place:             Standalone, not registered with Steam", out)
        code, out, err = self.leptron("runtime", "check", "0.5.2", check=0)
        self.assertIn("complete and unchanged", out)

    def test_unknown_runtime(self):
        data = self.leptron_json("runtime", "info", "9.9.9", "--json", check=3)
        self.assertEqual((data["reason"], data["source"]), ("unknown-runtime", "leptron"))
        self.assertEqual(data["actions"][0]["command"], "leptron runtime list --all")
        code, out, err = self.leptron("runtime", "info", "9.9.9")
        self.assertIn("No Lepton Runtime called '9.9.9' was found.", err)
