#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Project the reviewed Library format definitions from a pinned source file."""
import argparse
import ast
from pathlib import Path

NAMES = {
    "LONG_MIN", "LONG_MAX", "PACKAGE", "DIGEST", "MARKER", "CANDIDATE", "JOURNAL",
    "PREVIOUS", "FORMATS", "OBB_NAME", "PROFILES", "METADATA", "InvalidMarker", "Interrupted", "read_json",
    "exists", "real_dir", "regular", "lock", "check_marker",
    "is_app_entry", "app_entries", "sha256", "check_metadata", "load_app", "load_candidate",
    "sync_dir", "atomic_json", "copy_file", "obb_files", "discard_dir", "publish_candidate",
    "with_catalogue_name", "merge_revision", "commit_update", "journal",
    "check_unmounted_tree", "require_signer_continuity",
    "CandidatePublicationUncertain",
    "DEFAULTS", "default_share", "custom_share", "share_config",
}
HEADER = ('# SPDX-License-Identifier: MIT\n'
          '# Copyright (c) 2026 Valve Corporation\n'
          '# Copyright (c) 2026 The Leptron contributors\n'
          '\"\"\"Generated Library format subset. See PROVENANCE.md for source and synchronisation.\"\"\"\n')
IMPORTS = """import contextlib
import ctypes
import fcntl
import hashlib
import json
import os
import re
import shutil
import tempfile
import uuid
from pathlib import Path
import time"""


def project(source):
    lines = source.splitlines()
    found = set()
    excerpts = []
    for entry in ast.parse(source).body:
        if isinstance(entry, (ast.FunctionDef, ast.ClassDef)):
            names = {entry.name}
        elif isinstance(entry, ast.Assign):
            names = {node.id for target in entry.targets for node in ast.walk(target)
                     if isinstance(node, ast.Name)}
        else:
            continue
        if names & NAMES:
            if names - NAMES:
                raise ValueError("Review shared assignment {}".format(sorted(names)))
            first = min([entry.lineno] + [d.lineno for d in getattr(entry, "decorator_list", ())])
            excerpts.append("\n".join(lines[first - 1:entry.end_lineno]))
            found.update(names)
    if found != NAMES:
        raise ValueError("Missing definitions: {}".format(sorted(NAMES - found)))
    return HEADER + "\n" + IMPORTS + "\n\n\n" + "\n\n\n".join(excerpts) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    target = Path(__file__).resolve().parents[1] / "lib/leptron/library_format.py"
    generated = project(args.source.read_text(encoding="utf-8"))
    if args.check:
        if target.read_text(encoding="utf-8") != generated:
            parser.error("vendored format differs from the supplied source")
    else:
        target.write_text(generated, encoding="utf-8")


if __name__ == "__main__":
    main()
