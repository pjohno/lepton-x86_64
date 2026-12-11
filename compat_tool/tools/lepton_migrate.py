# SPDX-License-Identifier: MIT
"""leptron migrate: move a game's Android data to another Android image, explicitly.

Nothing migrates by itself: selecting another tool never changes a profile
(the launch is refused, and the Leptron tool keeps using the pinned image).
`leptron migrate PACKAGE --runtime TOOL` does it on request:

  1. Checks (nothing changes): the library's profile of PACKAGE has data and
     is not running; its runtime pin is known (a legacy profile is adopted
     through the installed tool with its fingerprint); its base is in the
     base store or can be stored from an installed tool; the destination is
     eligible (RULES); there is room for a backup copy.
  2. Under the profile's lock: the base is stored, the whole profile is
     copied to ROOT/.lepton/backups/PACKAGE/<id>/, and profile.json is set to
     state "migrating", pinned to the destination image on the profile's own
     base (Android's update path upgrades the data on the next boot, as a
     system update does).
  3. The destination tool boots Android on the profile once, without
     starting the game (leptron apply's mode): boot completes, the library's
     package is reconciled and verified, Android shuts down. Only this boot
     may use the profile while it is "migrating" (a one-time token).
  4. Success: state "ready", the backup is kept (leptron profiles restore
     brings it back). Failure, or Android not starting: the profile is put
     back from the backup, as it was.

An interrupted migration (power loss, killed process) leaves the profile
"migrating"; every launch refuses it, and leptron profiles recover puts the
backup back. Rules are a list of functions, so later releases can add
eligibility checks (and the GApps migration v0.5.0 does not offer).
"""
import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid

import android_library as lib
import android_profiles as profiles
import lepton_import
import lepton_runtime as runtime

SPACE_MARGIN = 1.1
SPACE_RESERVE = 64 << 20
TOKEN_VARIABLE = "LEPTON_MIGRATION"


class Refused(ValueError):
    pass


# ---------------------------------------------------------------- eligibility

def rule_same_image(source, destination):
    if source["image_id"] == destination["image_id"]:
        return "the profile already uses this Android image; there is nothing to migrate"


def rule_gapps(source, destination):
    if bool(source.get("gapps")) != bool(destination.get("gapps")):
        return ("migrating between an image with Google services and one without is not supported in this "
                "release (Google sign-ins, GMS data and Play-installed apps cannot follow)")


def rule_sdk(source, destination):
    if not isinstance(source.get("sdk"), int) or not isinstance(destination.get("sdk"), int):
        return "the Android version of one of the images is unknown, so the move cannot be checked"
    if destination["sdk"] < source["sdk"]:
        return (f"the destination has an older Android (API {destination['sdk']} < {source['sdk']}); Android "
                "data cannot be downgraded")


def rule_security_patch(source, destination):
    old, new = source.get("security_patch"), destination.get("security_patch")
    if old and new and new < old:
        return f"the destination has an older security patch ({new} < {old}); Android data cannot be downgraded"


def rule_build_tags(source, destination):
    if source.get("build_tags") and destination.get("build_tags") and \
            source["build_tags"] != destination["build_tags"]:
        return (f"the images are signed differently ({source['build_tags']} / {destination['build_tags']}): system "
                "apps would not keep their data")


def rule_fingerprint_changes(source, destination):
    if source.get("android_fingerprint") and source["android_fingerprint"] == destination.get("android_fingerprint"):
        return ("both images report the same Android build fingerprint "
                f"({source['android_fingerprint']}), so Android would not run its update path on the new image; "
                "the destination image must be rebuilt with a new build number")


def rule_translator(source, destination):
    old, new = source.get("translator"), destination.get("translator")
    if old is None or new is None:
        return "the ARM64 translator of one of the images is unknown, so the move cannot be checked"
    if old != "none" and new == "none":
        return f"the destination has no ARM64 translator ({old} now): ARM64 apps in the profile would stop working"
    if old == "ndk" and new != "ndk":
        return ("moving from NDK translation to another translator is not yet proven on real profiles (apps "
                "prepared for NDK translation); keep the NDK tool, or start the game afresh on the new one")


def build_stamp(fingerprint):
    """The YYYYMMDD.HHMMSS build stamp of a Lepton build fingerprint's incremental
    (…/eng.lepton.20261210.225933:user/…), or None for any other form."""
    # brand/product/device:release/id/incremental:type/tags
    incremental = (fingerprint or "").rsplit(":", 1)[0].rsplit("/", 1)[-1]
    match = re.search(r"(?:^|\.)(\d{8}\.\d{6})$", incremental)
    return match.group(1) if match else None


def rule_build_age(source, destination):
    old, new = build_stamp(source.get("android_fingerprint")), build_stamp(destination.get("android_fingerprint"))
    if old and new and new < old:
        return (f"the destination is an older build of Android ({new} < {old}); data is never moved back to an "
                "older build. To go back, restore the backup an earlier migration kept (leptron profiles backups)")


RULES = [rule_same_image, rule_gapps, rule_sdk, rule_security_patch, rule_build_tags, rule_translator,
         rule_build_age, rule_fingerprint_changes]


def eligibility(source, destination):
    """Reasons the move from runtime SOURCE to DESTINATION (pin-like dicts) is refused; [] when eligible."""
    return [reason for reason in (rule(source, destination) for rule in RULES) if reason]


# ---------------------------------------------------------------- tools

def find_tool(key):
    """Install folder of the tool KEY names: a tool ID, install folder name or path."""
    if key and os.sep in key:
        path = Path(os.path.abspath(os.path.expanduser(key)))
        path = path.parent if path.name == "compat_tool" else path
        if (path / "compat_tool/sysbake").is_dir():
            return path
    for root in runtime.installed_tool_roots():
        if key in (runtime.tool_metadata(root / "compat_tool")["tool_id"], root.name):
            return root
    raise Refused(f"No installed Lepton tool {key}. See leptron tools list.")


def candidates(source_pin):
    """[(install folder, identity, reasons)] for every installed tool."""
    found = []
    for root in runtime.installed_tool_roots():
        try:
            ident = runtime.identity(root / "compat_tool")
        except runtime.RuntimeError_ as exc:
            found.append((root, None, [str(exc)]))
            continue
        found.append((root, ident, eligibility(source_pin, runtime.runtime_pin(ident))))
    return found


# ---------------------------------------------------------------- plan

def profile_of(root, package):
    return Path(root) / lib.PROFILES / package


def plan(root, package, runtime_key):
    """What a migration would do, or Refused with every reason. Changes nothing."""
    root = Path(root)
    _, _, apk = lib.load_app(root, package)
    profile = profile_of(root, package)
    if not lepton_import.has_data(profile):
        raise Refused(f"The Android Library has no profile with data for {package} ({profile}). A profile "
                      f"in Steam must be imported first: leptron profiles import {package}. Nothing was changed.")
    data = runtime.read_profile(profile)
    adopt = None
    if data is None:
        legacy = (runtime.profile_pin(profile) or {}).get("legacy_fingerprint")
        tools = runtime.tools_for(legacy=legacy) if legacy else []
        if not tools:
            raise Refused(f"{profile} has no runtime pin and no installed tool has its fingerprint; it cannot be "
                          "migrated until that tool is installed again. Nothing was changed.")
        adopt = tools[0]
        source_pin = runtime.runtime_pin(adopt["identity"])
    else:
        if data["state"] != "ready":
            raise Refused(f"{profile} is '{data['state']}' (an interrupted operation). Run leptron profiles recover "
                          f"{package} first. Nothing was changed.")
        source_pin = dict(data["runtime"])
    destination_root = find_tool(runtime_key)
    destination = runtime.identity(destination_root / "compat_tool")
    destination_pin = runtime.runtime_pin(destination)
    reasons = eligibility(source_pin, destination_pin)
    base = runtime.stored_base(source_pin["base_id"], root)
    base_source = None
    if base is None:
        owners = [tool for tool in runtime.tools_for(base_id=source_pin["base_id"])]
        if not owners:
            reasons.append(f"the profile's Android base {source_pin['base_id'][:12]} is neither stored nor in an "
                           "installed tool; reinstall the tool the profile was made with")
        else:
            base_source = owners[0]["path"]
    busy = runtime.containers_using(profile)
    if busy:
        reasons.append(f"it is running ({', '.join(busy)}); stop the game first")
    size, _ = profiles.disk_usage(profile)
    needed = int(size * SPACE_MARGIN) + SPACE_RESERVE
    if base_source:
        needed += profiles.disk_usage(Path(base_source) / "compat_tool/sysbake")[0]
    free = shutil.disk_usage(root).free
    if free < needed:
        reasons.append(f"not enough free space in the library for the backup: {needed / 1e6:.0f} MB needed, "
                       f"{free / 1e6:.0f} MB free")
    if reasons:
        raise Refused(f"{package} cannot be migrated to {destination_root.name}:\n" +
                      "\n".join("  - " + reason for reason in reasons) + "\nNothing was changed.")
    base_sysbake = base[0] if base else Path(base_source) / "compat_tool/sysbake"
    new_pin = dict(destination_pin, base_id=source_pin["base_id"],
                   legacy_fingerprint=runtime.legacy_fingerprint(Path(destination_root) / "compat_tool/images/rootfs",
                                                                 base_sysbake))
    return dict(package=package, profile=str(profile), apk=str(apk), size=size, free=free,
                source=source_pin, destination=new_pin, destination_tool=str(destination_root),
                destination_name=runtime.tool_metadata(destination_root / "compat_tool")["display_name"],
                base_stored=base is not None, base_source=base_source,
                adopt=adopt["path"] if adopt else None, profile_id=(data or {}).get("profile_id"))


def summary(result):
    source, destination = result["source"], result["destination"]
    return "\n".join([
        f"Migrate {result['package']} ({result['profile']})",
        f"  from image {source['image_id'][:12]} (Android {source.get('android_fingerprint') or 'unknown'})",
        f"  to   image {destination['image_id'][:12]} (Android {destination.get('android_fingerprint') or 'unknown'}),"
        f" {result['destination_name']}",
        f"  keeping its Android base {source['base_id'][:12]}" +
        ("" if result["base_stored"] else f" (stored first, from {result['base_source']})"),
        f"  backup: a full copy ({result['size'] / 1e6:.0f} MB; {result['free'] / 1e6:.0f} MB free), kept afterwards",
        "  then Android starts once on the new image, without the game, to update and verify the data;",
        "  if it does not, the profile is put back exactly as it was."])


# ---------------------------------------------------------------- carry out

def boot(result, token, log):
    """The validation boot: the destination tool's lepton-play in leptron apply's mode."""
    tool = Path(result["destination_tool"])
    environment = dict(os.environ, LEPTON_LIBRARY_APPLY_ONLY="true", **{TOKEN_VARIABLE: token})
    command = ["bash", str(tool / "compat_tool/tools/lepton-play"), "--tool", str(tool),
               "--data-root", str(Path(result["profile"]).parent), result["apk"]]
    log("Starting Android on the new image (this takes a few minutes)…")
    status = subprocess.call(command, env=environment)
    return status == 0, f"exit status {status}"


def carry_out(root, result, log=lambda message: print(message, file=sys.stderr), boot=boot):
    root = Path(root)
    profile = Path(result["profile"])
    token = uuid.uuid4().hex
    backup = lepton_import.backup_folder(root, result["package"])
    with runtime.profile_lock(profile):
        if runtime.containers_using(profile):
            raise Refused("The game started meanwhile; nothing was changed.")
        data = runtime.read_profile(profile)
        if data is None:
            data = runtime.new_profile(dict(image_id=result["source"]["image_id"], base_id=result["source"]["base_id"],
                                            legacy_fingerprint=result["source"]["legacy_fingerprint"],
                                            manifest={}), runtime.tool_metadata(Path(result["adopt"]) / "compat_tool"),
                                       result["package"], lib.marker_id(root), event="adopted")
            data["runtime"] = dict(result["source"])
        elif data["state"] != "ready" or data["runtime"]["image_id"] != result["source"]["image_id"]:
            raise Refused("The profile changed since the plan was made; nothing was changed.")
        if not result["base_stored"]:
            log(f"Storing the profile's Android base {result['source']['base_id'][:12]}")
            runtime.store_base(Path(result["base_source"]) / "compat_tool", root)
        log(f"Backing up {profile} to {backup}")
        make_backup(profile, backup, dict(reason="before migration", runtime=result["source"],
                                          migrated_to=result["destination"], profile_id=data["profile_id"]))
        operation = dict(kind="migrate", token=token, backup=str(backup), pid=os.getpid(), started=runtime.now(),
                         source=result["source"], destination=result["destination"])
        data = dict(data, state="migrating", operation=operation, runtime=result["destination"],
                    tool_hint=dict(tool_id=runtime.tool_metadata(Path(result["destination_tool"]) / "compat_tool")
                                   ["tool_id"], display_name=result["destination_name"]))
        runtime.write_profile(profile, data, "migrating", backup=str(backup))
        write_fingerprint(profile, result["destination"]["legacy_fingerprint"])
    try:
        ok, detail = boot(result, token, log)
    except BaseException:
        log("Interrupted: putting the profile back from the backup")
        rollback(profile, log)
        raise
    if not ok:
        rollback(profile, log)
        raise Refused(f"Android did not finish starting or verifying {result['package']} on the new image "
                      f"({detail}). The profile was put back as it was; nothing else changed. The game keeps its "
                      "previous runtime.")
    with runtime.profile_lock(profile, wait=30):
        data = runtime.read_profile(profile)
        if (data.get("operation") or {}).get("token") != token:
            raise Refused("The profile was changed by something else during the migration; check it with "
                          "leptron profiles info.")
        data = dict(data, state="ready", operation=None)
        runtime.write_profile(profile, data, "migrated", source=result["source"]["image_id"],
                              destination=result["destination"]["image_id"], backup=str(backup))
    return backup


def write_fingerprint(profile, value):
    path = Path(profile) / "baked" / runtime.FINGERPRINT
    temporary = path.with_name(path.name + ".new")
    temporary.write_text(value + "\n")
    os.replace(temporary, path)


def make_backup(profile, backup, record):
    """A complete copy of PROFILE at BACKUP (in Podman's user namespace),
    published by rename once complete."""
    backup.parent.mkdir(parents=True, exist_ok=True)
    stage = backup.with_name("." + backup.name + ".partial")
    stage.mkdir(mode=0o700)
    try:
        lepton_import.in_namespace(["cp", "-a", "--reflink=auto", "--", f"{profile}/.", f"{stage}/"])
        runtime.atomic_json(stage / "backup.json", dict(schema=1, package=Path(profile).name, original=str(profile),
                                                        time=runtime.now(), **record))
        os.rename(stage, backup)
    except BaseException:
        with contextlib.suppress(ValueError, OSError):
            lepton_import.remove_in_namespace(stage)
        raise


def swap_in(profile, backup, keep_current=None, log=lambda message: None):
    """Put BACKUP in PROFILE's place. The current profile is moved to
    KEEP_CURRENT (a new backup) when given, else deleted."""
    profile, backup = Path(profile), Path(backup)
    aside = profile.with_name(f".{profile.name}.replaced-{uuid.uuid4().hex[:8]}")
    os.rename(profile, aside)
    try:
        os.rename(backup, profile)
    except BaseException:
        os.rename(aside, profile)
        raise
    with contextlib.suppress(FileNotFoundError):
        os.unlink(profile / "backup.json")
    if keep_current:
        Path(keep_current).parent.mkdir(parents=True, exist_ok=True)
        os.rename(aside, keep_current)
    else:
        lepton_import.remove_in_namespace(aside)


def rollback(profile, log=lambda message: None):
    """Put the backup of an unfinished migration back. The failed copy is deleted:
    it holds nothing but the migration's own boot."""
    profile = Path(profile)
    data = runtime.read_profile(profile)
    operation = (data or {}).get("operation") or {}
    backup = operation.get("backup")
    if not backup or not Path(backup, "backup.json").is_file():
        raise Refused(f"The backup of {profile} is missing ({backup}); the profile was left as it is. Nothing was "
                      "changed.")
    swap_in(profile, backup)
    log(f"Put back {profile} from {backup}")
    return Path(backup)


# ---------------------------------------------------------------- recovery and backups

def recover(root, package, log=lambda message: print(message, file=sys.stderr)):
    """Finish an interrupted migration: put the backup back. Returns a message."""
    profile = profile_of(root, package)
    try:
        data = runtime.read_profile(profile)
    except runtime.RuntimeError_ as exc:
        raise Refused(f"{exc}. Nothing was changed; restore a backup with leptron profiles restore.") from None
    if not data or data["state"] == "ready":
        return f"{package}: nothing to recover."
    operation = data.get("operation") or {}
    pid = operation.get("pid")
    if isinstance(pid, int) and pid != os.getpid() and _alive(pid):
        raise Refused(f"{package}: the {operation.get('kind', 'operation')} started by process {pid} is still "
                      "running. Wait for it to finish. Nothing was changed.")
    if data["state"] != "migrating" or operation.get("kind") != "migrate":
        raise Refused(f"{package}: state '{data['state']}' is not one this version can recover. Nothing was "
                      "changed.")
    with runtime.profile_lock(profile):
        if runtime.containers_using(profile):
            raise Refused(f"{package}: a container still uses the profile; stop it first. Nothing was changed.")
        backup = rollback(profile, log)
    return f"{package}: the interrupted migration was undone; the profile is back as it was before ({backup} used)."


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def backups(root, package=None):
    """[{id, package, path, ...backup.json}] of ROOT/.lepton/backups."""
    found = []
    base = Path(root) / ".lepton/backups"
    for record in sorted(base.glob("*/*/backup.json")):
        with contextlib.suppress(OSError, ValueError):
            data = json.loads(record.read_text())
            if isinstance(data, dict) and (package is None or record.parent.parent.name == package):
                found.append(dict(data, id=f"{record.parent.parent.name}/{record.parent.name}",
                                  package=record.parent.parent.name, path=str(record.parent)))
    return found


def find_backup(root, key):
    for item in backups(root):
        if key in (item["id"], item["path"]):
            return item
    raise Refused(f"No backup {key}. See leptron profiles backups.")


def restore(root, key, log=lambda message: print(message, file=sys.stderr)):
    """Make a backup the game's profile again; the current profile becomes a backup."""
    root = Path(root)
    item = find_backup(root, key)
    profile = profile_of(root, item["package"])
    if not Path(item["path"], "baked").is_dir():
        raise Refused(f"Backup {item['id']} holds no Android data. Nothing was changed.")
    current = lepton_import.backup_folder(root, item["package"])
    if not profile.exists():
        profile.mkdir(mode=0o700, parents=True)
    with runtime.profile_lock(profile):
        if runtime.containers_using(profile):
            raise Refused("The game is running; stop it first. Nothing was changed.")
        data = runtime.read_profile(profile)
        if data and data["state"] != "ready":
            raise Refused("The profile is in the middle of an operation; run leptron profiles recover first.")
        runtime.atomic_json(profile / "backup.json", dict(schema=1, package=item["package"], original=str(profile),
                                                          time=runtime.now(), reason="replaced by restore",
                                                          restored=item["id"],
                                                          runtime=(data or {}).get("runtime")))
        try:
            swap_in(profile, item["path"], keep_current=current)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(profile / "backup.json")
            raise
    restored = runtime.read_profile(profile)
    if restored:
        runtime.write_profile(profile, dict(restored, state="ready", operation=None), "restored", backup=item["id"],
                              replaced=str(current))
    return current


def discard(root, key):
    item = find_backup(root, key)
    lepton_import.remove_in_namespace(item["path"])
    return item
