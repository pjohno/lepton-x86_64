#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Record a profile for Lepton v0.5.0 (the v0.4.4 bridge).

The launcher runs this after it has validated an existing profile (its
runtime fingerprint matches this tool) or created a new one. It writes
baked/profile.json, pinning the profile to this tool's Android image and
base exactly as Lepton v0.5.0 does, so v0.5.0 can take the profile over
instead of refusing it as made before v0.5.0. v0.4.x launchers ignore the
file.

First it keeps a verified copy of this tool's Android base (sysbake, 15 MB)
where Lepton v0.5.0 keeps it, and profile.json records it: in the Android
Library's store (.lepton/bases) for a Library app's profile
(LIBRARY/compatdata/PACKAGE), else in lepton-base/ beside baked/. The
profile then needs no installed tool's base: v0.4.4 can be removed before
v0.5.0 migrates or imports it. No Android data is touched.

The other modules in this folder are unmodified copies of Lepton v0.5.0's
(release/v0.5.0 88c2651), so both versions compute the same identity.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lepton_runtime as runtime  # noqa: E402

EVENT = "pinned by v0.4.4"


def base_store(profile, library_root):
    """(store, kind) for PROFILE: the Library's store for a Library app's
    profile, else the profile's own lepton-base/."""
    if library_root:
        root = Path(library_root)
        if profile.parent.resolve() == (root / "compatdata").resolve():
            return runtime.library_base_store(root), "library"
    return runtime.profile_base_store(profile), "profile"


def pin(profile, rootfs, sysbake, log, library_root=None):
    profile = Path(profile)
    baked = profile / "baked"
    if not baked.is_dir() or baked.is_symlink():
        raise runtime.RuntimeError_(f"{baked} is not a real folder")
    target = baked / runtime.PROFILE_JSON
    if target.exists() or target.is_symlink():
        return "already recorded"
    paths = runtime.tool_paths(None, rootfs, sysbake)
    ident = runtime.identity(paths["compat_tool"], log=log, rootfs=paths["rootfs"], sysbake=paths["sysbake"],
                             xattrs=paths["xattrs"])
    fingerprint = baked / runtime.FINGERPRINT
    stored = fingerprint.read_text().strip() if fingerprint.is_file() and not fingerprint.is_symlink() else ""
    if stored != ident["legacy_fingerprint"]:
        raise runtime.RuntimeError_("the profile's runtime fingerprint does not match this tool; nothing written")
    tool = runtime.tool_metadata(paths["compat_tool"])
    store, kind = base_store(profile, library_root)
    runtime.preserve_base(store, paths["sysbake"], paths["xattrs"], ident["base_id"], log=log, source=tool)
    data = runtime.new_profile(ident, tool)
    data["base"] = dict(store=kind, preserved=runtime.now())
    runtime.write_profile(profile, data, EVENT, tool=tool.get("tool_id"))
    return f"recorded (image {ident['image_id'][:12]}, base {ident['base_id'][:12]} kept in the {kind})"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("profile", help="the folder holding baked/")
    parser.add_argument("--rootfs", required=True)
    parser.add_argument("--sysbake", required=True)
    parser.add_argument("--library-root", help="the Android Library of a library launch")
    args = parser.parse_args(argv)
    try:
        print(pin(args.profile, args.rootfs, args.sysbake, log=lambda message: print(message, file=sys.stderr),
                  library_root=args.library_root))
    except (runtime.RuntimeError_, OSError, ValueError) as exc:
        print(f"not recorded: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
