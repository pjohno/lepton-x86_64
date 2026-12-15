#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""App Profile reconstruction through the Lepton Runtime interface."""

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compat_tool/tools"))
import lepton_host as host
import lepton_interface as interface
import lepton_reconstruct as recovery
import lepton_runtime as runtime

spec = importlib.util.spec_from_file_location("runtime_fixtures", ROOT / "tests/test-runtime-identity.py")
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)

PACKAGE = "com.example.game"
LIBRARY_ID = "a" * 32
CREATED = "2025-01-01T14:00:00+00:00"


class Reconstruction(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "installed"
        env = {"HOME": str(self.root), "XDG_DATA_HOME": str(self.data), "XDG_CACHE_HOME": str(self.root / "cache")}
        mocks = contextlib.ExitStack()
        self.addCleanup(mocks.close)
        mocks.enter_context(mock.patch.dict(os.environ, env, clear=True))
        mocks.enter_context(mock.patch.object(host, "podman_available", return_value=False))
        self.container = mocks.enter_context(mock.patch.object(runtime, "containers_using", return_value=[]))
        self.tool = fixtures.make_tool(self.data, name="original")
        self.ident = runtime.identity(self.tool, write_cache=False)
        mocks.enter_context(mock.patch.object(interface, "tool_root", return_value=self.tool.parent))
        self.profile = self.root / "steam/123"
        self.make_profile(self.profile)
        self.path = runtime.profile_json_path(self.profile)

    def make_profile(self, profile):
        baked = profile / "baked"
        (baked / "data_overlay/media").mkdir(parents=True)
        (baked / "data_overlay/media/0").symlink_to("/lepton/profile-external")
        (baked / "data_overlay/save").write_text("original")
        (baked / runtime.FINGERPRINT).write_text(self.ident["legacy_fingerprint"] + "\n")
        (baked / "lepton-managed.json").write_text(json.dumps({
            "schema_version": 1, "original_tool_id": "original", "package": PACKAGE}))

    def cli(self, action, *args, sources=None):
        argv = ["--json", "profile", action, "--profile", str(self.profile), *map(str, args)]
        for source in [self.tool.parent] if sources is None else sources:
            argv.extend(["--source-runtime", str(source)])
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            code = interface.main(argv)
        return code, json.loads(output.getvalue())

    def refused(self, reason, *args, action="reconstruct", sources=None, code=3):
        before = recovery.tree_digest(self.profile)
        status, report = self.cli(action, *args, sources=sources)
        self.assertEqual((status, report["reason"]), (code, reason), report)
        self.assertEqual(recovery.tree_digest(self.profile), before)
        return report

    def preserve(self):
        runtime.preserve_base(runtime.profile_base_store(self.profile), self.tool / "sysbake",
                              self.tool / "sysbake.xattrs", self.ident["base_id"])

    def backup(self):
        backup = self.root / "backup"
        subprocess.run(["cp", "-a", "--", str(self.profile), str(backup)], check=True)
        return backup

    def test_inspection_is_read_only_and_reports_runtime_evidence(self):
        before = recovery.tree_digest(self.profile)
        code, report = self.cli("inspect")
        self.assertEqual(code, 0, report)
        self.assertEqual(report["evidence"]["level"], "attested")
        self.assertEqual(report["media_link"], "/lepton/profile-external")
        self.assertEqual(report["candidates"][0]["base_id"], self.ident["base_id"])
        self.assertEqual(recovery.tree_digest(self.profile), before)
        self.assertFalse(runtime.cache_home().exists())

    def test_inspection_does_not_refresh_base_json(self):
        self.preserve()
        base_file = runtime.profile_base_store(self.profile) / self.ident["base_id"] / "base.json"
        record = json.loads(base_file.read_text())
        record["stamp"] = "stale"
        runtime.atomic_json(base_file, record)
        before = base_file.read_bytes()
        code, report = self.cli("inspect")
        self.assertEqual(code, 0, report)
        self.assertEqual(report["evidence"]["level"], "verified")
        self.assertEqual(base_file.read_bytes(), before)

    def test_confirmation_reports_proposed_pin(self):
        report = self.refused("confirmation-required", code=5)
        self.assertEqual(report["inspection"]["proposed_metadata"]["runtime"], runtime.runtime_pin(self.ident))

    def test_missing_current_metadata_is_verified_and_unknown_history_stays_unknown(self):
        self.preserve()
        self.assertEqual(self.cli("reconstruct", "--yes")[0], 0)
        data = runtime.read_profile(self.profile)
        self.assertEqual(data["runtime"], runtime.runtime_pin(self.ident))
        self.assertEqual(data["reconstruction"]["level"], "verified")
        self.assertEqual(set(data["reconstruction"]["unavailable"]), {"created", "history", "profile_id"})
        self.assertIsNone(data["created"])
        self.assertEqual([event["event"] for event in data["history"]], ["reconstructed"])

    def test_damaged_metadata_is_kept_and_can_be_restored(self):
        damaged = b'{"runtime":\0\xff'
        self.path.write_bytes(damaged)
        code, report = self.cli("reconstruct", "--yes")
        self.assertEqual(code, 0, report)
        archive = self.path.with_name(report["evidence"]["damaged_metadata"])
        self.assertEqual(archive.read_bytes(), damaged)
        self.assertTrue(report["undo_available"])
        self.refused("confirmation-required", "--undo", sources=[], code=5)
        self.assertEqual(self.cli("reconstruct", "--undo", "--yes", sources=[])[0], 0)
        self.assertEqual(self.path.read_bytes(), damaged)
        self.assertEqual(archive.read_bytes(), damaged)
        self.assertTrue(runtime.profile_base_store(self.profile).is_dir())

    def test_undo_removes_reconstructed_metadata_if_original_was_missing(self):
        self.assertEqual(self.cli("reconstruct", "--yes")[0], 0)
        self.assertEqual(self.cli("reconstruct", "--undo", "--yes", sources=[])[0], 0)
        self.assertFalse(self.path.exists())

    def test_structurally_damaged_state_can_be_reconstructed(self):
        runtime.atomic_json(self.path, {"schema": 1, "state": {"damaged": True}})
        original = self.path.read_bytes()
        code, report = self.cli("reconstruct", "--yes")
        self.assertEqual(code, 0, report)
        self.assertEqual(runtime.read_profile(self.profile)["state"], "ready")
        archive = self.path.with_name(report["evidence"]["damaged_metadata"])
        self.assertEqual(archive.read_bytes(), original)

    def test_launch_preparation_consumes_undo_even_without_history_change(self):
        self.assertEqual(self.cli("reconstruct", "--yes")[0], 0)
        before = runtime.read_profile(self.profile)["history"]
        with runtime.profile_lock(self.profile):
            self.assertEqual(runtime.prepare_launch(self.profile, self.tool, log=lambda _: None)["status"], "ok")
        self.assertEqual(runtime.read_profile(self.profile)["history"], before)
        self.refused("undo-unavailable", "--undo", "--yes", sources=[])

    def test_undo_refuses_changed_data_even_if_history_is_unchanged(self):
        self.assertEqual(self.cli("reconstruct", "--yes")[0], 0)
        (self.profile / "baked/data_overlay/save").write_text("changed")
        self.refused("undo-changed", "--undo", "--yes", sources=[])

    def test_undo_refuses_changed_metadata_even_if_history_is_unchanged(self):
        self.assertEqual(self.cli("reconstruct", "--yes")[0], 0)
        data = runtime.read_profile(self.profile)
        runtime.atomic_json(self.path, dict(data, created=CREATED))
        self.refused("undo-changed", "--undo", "--yes", sources=[])

    def test_missing_receipt_requires_explicit_acceptance_and_verified_copy(self):
        (self.path.parent / "lepton-managed.json").unlink()
        self.refused("asserted", "--yes", "--package", PACKAGE)
        self.refused("backup-required", "--yes", "--accept-asserted", "--package", PACKAGE)
        backup = self.backup()
        code, report = self.cli("reconstruct", "--yes", "--accept-asserted", "--package", PACKAGE, "--backup", backup)
        self.assertEqual(code, 0, report)
        self.assertEqual(report["evidence"]["level"], "asserted")
        self.assertEqual(report["evidence"]["verified_backup"], str(backup))

    def test_backup_verification_checks_content_modes_links_and_xattrs(self):
        (self.path.parent / "lepton-managed.json").unlink()
        backup = self.backup()
        save = backup / "baked/data_overlay/save"
        save.chmod(0o600)
        args = ("--yes", "--accept-asserted", "--package", PACKAGE, "--backup", backup)
        self.refused("backup", *args)
        save.chmod((self.profile / "baked/data_overlay/save").stat().st_mode & 0o777)
        os.setxattr(save, "user.test", b"different")
        self.refused("backup", *args)
        os.removexattr(save, "user.test")
        save.write_text("changed")
        self.refused("backup", *args)

    def test_receipt_conflicts_are_never_overridden(self):
        receipt = self.path.parent / "lepton-managed.json"
        for value, args in [
            ({"package": PACKAGE, "original_tool_id": "other"}, ()),
            ({"package": PACKAGE, "original_tool_id": "original"}, ("--package", "com.example.other")),
            ("broken", ()),
        ]:
            with self.subTest(value=value):
                receipt.write_text(json.dumps(value))
                self.refused("conflict", "--yes", "--accept-asserted", *args)

    def test_ambiguity_is_detected_even_when_only_one_known_runtime_is_named(self):
        other = fixtures.make_tool(self.data, name="other")
        (other / "sysbake/system/extra").write_text("differs outside packages.xml")
        report = self.refused("ambiguous", "--yes", "--accept-asserted")
        self.assertEqual(len(report["inspection"]["candidates"]), 2)

    def test_surviving_package_is_checked_even_with_invalid_metadata(self):
        runtime.atomic_json(self.path, {"app": {"package": "com.example.other"}})
        self.refused("conflict", "--yes", "--accept-asserted")

    def test_receipt_version_disagreement_is_not_absence_of_evidence(self):
        runtime.atomic_json(self.tool.parent / "BUNDLE.json", {"tool_id": "original", "bundle_id": "v2"})
        runtime.atomic_json(self.path.parent / "lepton-managed.json",
                            {"package": PACKAGE, "original_tool_version": "v1"})
        self.refused("conflict", "--yes", "--accept-asserted")

    def test_ambiguous_images_are_rejected_with_a_preserved_base(self):
        self.preserve()
        other = fixtures.make_tool(self.data, name="other")
        (other / "images/rootfs/system/extra").write_text("differs outside fingerprint inputs")
        self.refused("ambiguous", "--yes")

    def test_identical_runtime_aliases_are_not_ambiguous(self):
        other = fixtures.make_tool(self.data, name="other")
        self.assertEqual(self.cli("inspect", sources=[self.tool.parent, other.parent])[0], 0)

    def test_named_source_is_required_even_when_current_runtime_matches(self):
        self.refused("source-required", "--yes", sources=[])

    def test_missing_fingerprint_and_unmatched_fingerprint_are_distinct(self):
        path = self.path.parent / runtime.FINGERPRINT
        path.unlink()
        self.refused("missing-fingerprint", "--yes")
        path.write_text("0" * 64)
        self.refused("no-match", "--yes")

    def test_valid_profile_newer_schema_and_interrupted_state_are_protected(self):
        valid = runtime.new_profile(self.ident, runtime.tool_metadata(self.tool), PACKAGE)
        for data, reason in [
            (valid, "already-valid"),
            (dict(valid, schema=runtime.PROFILE_SCHEMA + 1), "metadata"),
            (dict(valid, state="migrating", runtime={}), "interrupted"),
            (dict(valid, state="importing", runtime={}), "interrupted"),
            (dict(valid, state="restoring", runtime={}), "interrupted"),
        ]:
            with self.subTest(reason=reason, state=data["state"]):
                runtime.atomic_json(self.path, data)
                self.refused(reason, "--yes")

    def test_import_stage_and_restore_record_block_reconstruction(self):
        (self.profile / ".lepton-import").mkdir()
        self.refused("interrupted", "--yes")
        (self.profile / ".lepton-import").rmdir()
        (self.profile / "backup.json").touch()
        self.refused("interrupted", "--yes")

    def test_proton_profile_and_symlink_metadata_are_refused(self):
        (self.profile / "pfx").mkdir()
        self.refused("profile", "--yes")
        (self.profile / "pfx").rmdir()
        self.path.symlink_to(self.root / "elsewhere")
        self.refused("metadata", "--yes")

    def test_lock_and_busy_container_refuse_writes(self):
        with runtime.profile_lock(self.profile):
            self.refused("busy", "--yes", code=4)
        self.container.return_value = ["running"]
        self.refused("busy", "--yes", code=4)

    def test_recheck_after_backup_preservation_detects_changed_fingerprint(self):
        preserve = runtime.preserve_base

        def changed(*args, **kwargs):
            result = preserve(*args, **kwargs)
            (self.path.parent / runtime.FINGERPRINT).write_text("0" * 64)
            return result

        with mock.patch.object(runtime, "preserve_base", side_effect=changed):
            code, report = self.cli("reconstruct", "--yes")
        self.assertEqual((code, report["reason"]), (3, "changed"))
        self.assertFalse(self.path.exists())

    def test_interrupted_atomic_write_keeps_damaged_bytes_and_attestation(self):
        self.path.write_text("damaged")
        atomic = runtime.atomic_json

        def interrupted(path, data):
            if path == self.path:
                raise OSError("simulated interruption")
            return atomic(path, data)

        with mock.patch.object(runtime, "atomic_json", side_effect=interrupted):
            self.assertEqual(self.cli("reconstruct", "--yes")[0], 1)
        self.assertEqual(self.path.read_text(), "damaged")
        code, report = self.cli("reconstruct", "--yes")
        self.assertEqual(code, 0, report)
        self.assertEqual(report["evidence"]["level"], "attested")

    def library_migrated(self, validation="complete", prior_level=None):
        library = self.root / "Library"
        self.profile = library / "compatdata" / PACKAGE
        self.make_profile(self.profile)
        self.path = runtime.profile_json_path(self.profile)
        runtime.atomic_json(library / ".lepton-library.json", {"schema_version": 1, "id": LIBRARY_ID})
        backup = library / ".lepton/backups" / PACKAGE / "old"
        shutil.copytree(self.profile, backup, symlinks=True)
        old = runtime.new_profile(self.ident, runtime.tool_metadata(self.tool), PACKAGE, LIBRARY_ID,
                                  history=[{"event": "created", "time": CREATED}])
        old["created"] = CREATED
        if prior_level:
            old["reconstruction"] = {"level": prior_level}
        runtime.atomic_json(runtime.profile_json_path(backup), old)
        new_tool = fixtures.make_tool(self.data, image="new", base="new", name="destination")
        new = runtime.runtime_pin(runtime.identity(new_tool, write_cache=False))
        new.update(base_id=self.ident["base_id"],
                   legacy_fingerprint=runtime.legacy_fingerprint(new_tool / "images/rootfs", self.tool / "sysbake"))
        (self.path.parent / runtime.FINGERPRINT).write_text(new["legacy_fingerprint"])
        runtime.preserve_base(runtime.library_base_store(library), self.tool / "sysbake",
                              self.tool / "sysbake.xattrs", self.ident["base_id"])
        record = {"schema": 1, "original": str(self.profile), "package": PACKAGE, "time": CREATED, "reason": "before migration",
                      "runtime": old["runtime"], "profile_id": old["profile_id"], "migrated_to": new, "validation": validation}
        runtime.atomic_json(backup / "backup.json", record)
        return new_tool.parent, old, new, backup

    def test_recovers_history_and_current_migrated_pin_from_matching_library_backup(self):
        destination, old, new, _ = self.library_migrated()
        code, report = self.cli("reconstruct", "--yes", sources=[destination])
        self.assertEqual(code, 0, report)
        recovered = runtime.read_profile(self.profile)
        self.assertEqual(recovered["runtime"], new)
        self.assertEqual(recovered["profile_id"], old["profile_id"])
        self.assertEqual(recovered["created"], old["created"])
        self.assertEqual(recovered["history"][:-1], old["history"])
        self.assertEqual(recovered["reconstruction"]["level"], "verified")

    def test_recovery_preserves_weaker_historical_provenance(self):
        destination, _, _, _ = self.library_migrated(prior_level="attested")
        code, report = self.cli("reconstruct", "--yes", sources=[destination])
        self.assertEqual(code, 0, report)
        self.assertEqual(report["evidence"]["level"], "attested")

    def test_backup_needs_a_completed_migration(self):
        for validation in ("pending", None):
            with self.subTest(validation=validation):
                if validation == "pending":
                    destination, _, _, backup = self.library_migrated(validation)
                else:
                    record = json.loads((backup / "backup.json").read_text())
                    del record["validation"]
                    runtime.atomic_json(backup / "backup.json", record)
                self.refused("interrupted", "--yes", sources=[destination])

    def test_backup_conflicts_are_never_overridden(self):
        destination, _, _, backup = self.library_migrated()
        record = json.loads((backup / "backup.json").read_text())
        record["profile_id"] = "b" * 32
        runtime.atomic_json(backup / "backup.json", record)
        self.refused("conflict", "--yes", "--accept-asserted", sources=[destination])


if __name__ == "__main__":
    unittest.main()
