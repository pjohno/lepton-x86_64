# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
import hashlib
import json

from library_cases import CASE, catalogue_entry
from support import HomeTestCase, inventory
from leptron import library_format as fmt


class Catalogue(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.home / "Library"
        self.root.mkdir()
        self.write(self.root / fmt.MARKER, CASE["marker"])
        self.leptron("library", "use", self.root, check=0)

    def write(self, file, data):
        file.write_text(json.dumps(data), encoding="utf-8")

    def test_stored_revision_is_not_an_android_installation(self):
        directory, config = catalogue_entry(self.root)
        before = inventory(self.work)
        short = self.leptron_json("list", "--json")["apps"][0]
        self.assertEqual(short["stored"]["byte_check"], "not-checked")
        detail = self.leptron_json("info", config["name"], "--json")["app"]
        self.assertEqual(detail["stored"]["byte_check"], "matched")
        self.assertEqual(detail["candidate"]["state"], "none")
        self.assertEqual(detail["android_installation"]["state"], "unknown")
        self.assertEqual(detail["display_metadata"]["name"]["state"], "unknown")
        self.assertIn("Android installation unknown", self.leptron("info", directory.name, check=0)[1])
        self.assertEqual(inventory(self.work), before)

    def test_candidate_receipts_and_display_evidence_are_independent(self):
        directory, config = catalogue_entry(self.root)
        config["display_metadata"] = {"schema_version": 1, "apk_sha256": config["sha256"],
                                      "name": {"source": "user", "value": config["name"]},
                                      "version_name": {"source": "base", "value": "One"},
                                      "launcher_label": {"source": "base", "value": "Launcher"},
                                      "future": "kept"}
        self.write(directory / "config.json", config)
        stage = directory / fmt.CANDIDATE
        stage.mkdir()
        payload = b"next APK"
        digest = hashlib.sha256(payload).hexdigest()
        self.write(stage / "config.json", dict(config, revision="next-two", version_code=2,
                                             sha256=digest, apks={"base.apk": digest}))
        (stage / (directory.name + ".apk")).write_bytes(payload)
        receipts = directory / ".profiles"
        receipts.mkdir()
        profile = str(self.root / "compatdata" / directory.name)
        self.write(receipts / "older.json", {"schema_version": 1, "profile": profile,
                                           "installed_revision": "older", "installed_version": 0,
                                           "attempted_revision": "next-two", "state": "failed", "time": 123})
        (receipts / "broken.json").write_text("bad receipt")
        self.assertEqual(self.leptron_json("info", directory.name, "--json")["app"]["candidate"]["state"], "pending")
        self.write(stage / "rejected.json", {"schema_version": 1, "revision": "next-two"})
        before = inventory(self.work)
        detail = self.leptron_json("info", directory.name, "--json")["app"]
        self.assertEqual(detail["stored"]["revision"], "stored-one")
        self.assertEqual(detail["candidate"]["state"], "rejected")
        state = detail["android_installation"]
        self.assertEqual((state["state"], state["records"][0]["freshness"], state["records"][0]["recorded_at"]),
                         ("recorded", "different-revision", 123))
        self.assertEqual(len(state["issues"]), 1)
        self.assertEqual(detail["display_metadata"]["name"]["source"], "user")
        self.assertEqual(detail["display_metadata"]["launcher_label"]["value"], "Launcher")
        self.assertEqual(inventory(self.work), before)
        self.write(receipts / "older.json", {"schema_version": 1, "profile": profile, "installed_version": 1,
                                           "installed_revision": "stored-one", "state": "applied", "time": 124})
        detail = self.leptron_json("info", directory.name, "--json")["app"]
        self.assertEqual(detail["android_installation"]["records"][0]["freshness"], "matches-stored-revision")
        config["display_metadata"]["apk_sha256"] = "0" * 64
        self.write(directory / "config.json", config)
        detail = self.leptron_json("info", directory.name, "--json")["app"]
        self.assertEqual(detail["display_metadata"]["version_name"]["state"], "stale")
        self.assertEqual(detail["display_metadata"]["name"]["source"], "user")

    def test_damage_journal_and_name_collisions(self):
        one, config = catalogue_entry(self.root)
        two, _ = catalogue_entry(self.root, "com.example.second")
        refusal = self.leptron_json("info", config["name"], "--json", check=3)
        self.assertEqual(refusal["data"]["packages"], [one.name, two.name])
        self.assertEqual(refusal["reason"], "ambiguous-app")
        (one / fmt.JOURNAL).mkdir()
        (two / (two.name + ".apk")).write_bytes(b"mismatch")
        before = inventory(self.work)
        entries = self.leptron_json("list", "--long", "--json")["apps"]
        self.assertEqual([entry["state"] for entry in entries], ["repair-required", "damaged"])
        self.assertTrue((one / fmt.JOURNAL).is_dir())
        self.assertEqual(inventory(self.work), before)

    def test_disconnected_and_replaced_selection(self):
        self.root.rename(self.home / "offline")
        disconnected = self.leptron_json("list", "--json", check=3)
        self.assertEqual(disconnected["reason"], "library-disconnected")
        self.root.mkdir()
        self.write(self.root / fmt.MARKER, dict(CASE["marker"], id=CASE["other_identity"]))
        replaced = self.leptron_json("info", "com.example.game", "--json", check=3)
        self.assertEqual(replaced["reason"], "library-replaced")

    def test_root_and_entry_locks_are_shared_and_report_contention(self):
        app, _ = catalogue_entry(self.root)
        with fmt.lock(self.root, exclusive=False), fmt.lock(app, exclusive=False):
            self.assertEqual(self.leptron_json("info", app.name, "--json")["app"]["state"], "ready")
        with fmt.lock(app, exclusive=True):
            self.assertEqual(self.leptron_json("info", app.name, "--json")["app"]["state"], "busy")
        with fmt.lock(self.root, exclusive=True):
            self.assertEqual(self.leptron_json("list", "--json", check=3)["reason"], "library-busy")
