# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Cloneable Library-format fixtures shared with the authoritative reader."""
import json
from pathlib import Path

CASE = json.loads((Path(__file__).resolve().parent / "fixtures/library/cases.json").read_text())


def make_library(path, identity=None):
    path.mkdir(parents=True)
    marker = dict(CASE["marker"])
    if identity is not None:
        marker["id"] = identity
    (path / ".lepton-library.json").write_text(json.dumps(marker))
    for name, data in CASE["files"].items():
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data))
    (path / "com.example.game/com.example.game.apk").write_bytes(b"existing APK")
    (path / "compatdata/com.example.game/baked/user-data").write_bytes(b"keep saved data")
    (path / "unrelated.txt").write_text("keep")
    return path


def assertions(test, implementation, path):
    with implementation.lock(path, exclusive=False):
        test.assertEqual(implementation.check_marker(path), CASE["marker"]["id"])
        test.assertEqual(implementation.read_json(path / implementation.MARKER), CASE["marker"])
    test.assertEqual([app.name for app in implementation.app_entries(path)], CASE["app_entries"])
    test.assertTrue(implementation.exists(path / "com.example.game" / implementation.JOURNAL))
    (path / implementation.MARKER).write_text('{"schema_version": 2, "id": "unsupported"}')
    with test.assertRaises(implementation.InvalidMarker):
        implementation.check_marker(path)


def catalogue_entry(root, package="com.example.game", name="Example Game", revision="stored-one",
                    payload=b"current APK"):
    """Write the real legacy record shape with exact, independently hashable fixture bytes."""
    import hashlib

    directory = root / package
    directory.mkdir(parents=True)
    (directory / "obb").mkdir()
    digest = hashlib.sha256(payload).hexdigest()
    config = {"schema_version": 1, "package": package, "format": ".apk", "name": name,
              "version_name": "One", "version_code": 1, "revision": revision, "signers": None,
              "sha256": digest, "apks": {"base.apk": digest}, "future": {"keep": True}}
    (directory / (package + ".apk")).write_bytes(payload)
    (directory / "config.json").write_text(json.dumps(config), encoding="utf-8")
    return directory, config
