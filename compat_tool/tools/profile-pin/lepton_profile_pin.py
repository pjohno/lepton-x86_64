#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Record a profile for Lepton v0.5.0 (the v0.4.4 bridge).

The launcher runs this after it has validated an existing profile (its
runtime fingerprint matches this tool) or created a new one. It writes
baked/profile.json, pinning the profile to this tool's Android image and
base exactly as Lepton v0.5.0 does, so v0.5.0 can take the profile over
instead of refusing it as made before v0.5.0. v0.4.x launchers ignore the
file.

First it keeps the profile's own verified copy of this tool's Android base
(sysbake, 15 MB) in lepton-base/ beside baked/, as Lepton v0.5.0 does for a
profile outside the Android Library, and profile.json records it. The
profile then needs no installed tool's base: v0.4.4 can be removed before
v0.5.0 takes it over, and v0.5.0's import copies the Library's base from
it. No Android data is touched.

The other modules in this folder are unmodified copies of Lepton v0.5.0's
(release/v0.5.0 88c2651), so both versions compute the same identity.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lepton_runtime as runtime  # noqa: E402

EVENT = "pinned by v0.4.4"


def pin(profile, rootfs, sysbake, log):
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
    runtime.preserve_base(runtime.profile_base_store(profile), paths["sysbake"], paths["xattrs"], ident["base_id"],
                          log=log, source=tool)
    data = runtime.new_profile(ident, tool)
    data["base"] = dict(store="profile", preserved=runtime.now())
    runtime.write_profile(profile, data, EVENT, tool=tool.get("tool_id"))
    return f"recorded (image {ident['image_id'][:12]}, base {ident['base_id'][:12]} kept in the profile)"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("profile", help="the folder holding baked/")
    parser.add_argument("--rootfs", required=True)
    parser.add_argument("--sysbake", required=True)
    args = parser.parse_args(argv)
    try:
        print(pin(args.profile, args.rootfs, args.sysbake, log=lambda message: print(message, file=sys.stderr)))
    except (runtime.RuntimeError_, OSError, ValueError) as exc:
        print(f"not recorded: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
