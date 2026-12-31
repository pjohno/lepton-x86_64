# SPDX-License-Identifier: MIT
"""leptron migrate: move a game's Android data to another Android image, explicitly.

Selecting another tool never migrates a profile without confirmation. The
versioned launcher offers the assessed migration, or refuses incompatibility.
`leptron migrate PACKAGE --runtime TOOL` does it on request:

  1. Checks (nothing changes): the library's profile of PACKAGE has data and
     is not running; its runtime pin is known (a profile without
     profile.json, made before v0.5.0, is unsupported); its base is in the
     Library's store (or, for a profile made by a v0.5.0 development build,
     can be stored from an installed tool with that exact base); the
     original tool is not needed afterwards; the destination is
     eligible (RULES); there is room for a backup copy.
  2. Under the profile's lock: the base is stored, the whole profile is
     copied to ROOT/.lepton/backups/PACKAGE/<id>/ (the installed code
     hard-linked, see LINKED), and profile.json is set to
     state "migrating", pinned to the destination image on the profile's own
     base (Android's update path upgrades the data on the next boot, as a
     system update does).
  3. The destination tool boots Android on the profile once, without
     starting the game (leptron apply's mode): boot completes, the library's
     package is reconciled and verified, Android shuts down. Only this boot
     may use the profile while it is "migrating" (a one-time token).
  4. Success: state "ready", the new backup replaces this profile's previous
     rolling migration backup. Failure, or Android not starting: the profile is put
     back from the backup, as it was.

An interrupted migration (power loss, killed process) leaves the profile
"migrating"; every launch refuses it, and leptron profiles recover puts the
backup back. Rules are a list of functions, so later releases can add
eligibility checks (and the GApps migration v0.5.0 does not offer).
"""
import contextlib
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import uuid

import lepton_library_core as core
import lepton_import
import lepton_runtime as runtime
import lepton_host as host

SPACE_MARGIN = 1.1
SPACE_RESERVE = 64 << 20
# Folders a backup hard-links instead of copying (lepton_backup_copy.py): the
# installed code, which Android replaces but never changes in place, and the
# unpacked APK cache of older Steam launches. Relative to the profile.
LINKED = ("baked/data_overlay/app", "lepton-apkm")
# A migration backup is deleted automatically once the migrated profile has
# had this many normal sessions AND this many days have passed (#79). A
# normal session: the game started and the session lasted 30 s or more.
# The game's own folder in shared storage, where most games keep downloaded
# data, and often their saves too. Hard-linked only when the user chooses it
# (link_downloads): a game that changes one of those files in place changes
# the backup's copy too.
def downloads(package):
    return f"external/Android/data/{package}"


RETIRE_SESSIONS = 5
RETIRE_DAYS = 14
TOKEN_VARIABLE = "LEPTON_MIGRATION"
ROLLBACK_WAIT = 30  # seconds for the validation boot's launcher to let the profile go


class Refused(ValueError):
    pass


# ---------------------------------------------------------------- eligibility
#
# Every move between two images is classed (notes: image transitions):
#
#   verified      Android's own update path (same signing keys, build variant
#                 and translator; a newer build of the same or a newer
#                 Android), or a pair recorded as verified in a registry.
#   unverified    not known to break, not proven either: allowed only with an
#                 explicit acknowledgement (--accept-unverified), with a warning
#                 per reason.
#   incompatible  known to lose or break data: refused.
#
# A rule returns None, or (class, reason). Rules about the profile's state
# (running, interrupted, no base, no space) are checked in plan(), never
# relaxed by a registry.

VERIFIED, UNVERIFIED, INCOMPATIBLE = "verified", "unverified", "incompatible"
DEBUGGABLE_TYPES = ("userdebug", "eng")
REGISTRY_FILE = "image-transitions.json"
REGISTRY_SCHEMA = 1


def rule_same_image(source, destination):
    if source["image_id"] == destination["image_id"]:
        return INCOMPATIBLE, "the profile already uses this Android image; there is nothing to migrate"


def rule_gapps(source, destination):
    if bool(source.get("gapps")) != bool(destination.get("gapps")):
        return INCOMPATIBLE, ("migrating between an image with Google services and one without is not supported in "
                              "this release (Google sign-ins, GMS data and Play-installed apps cannot follow)")


def rule_form_factor(source, destination):
    # Pins from before TV images record none: those were phone images.
    old, new = (pin.get("form_factor") or "phone" for pin in (source, destination))
    if old != new:
        names = dict(phone="standard Lepton", tv="Lepton TV")
        return INCOMPATIBLE, (f"moving an app's data from {names.get(old, old)} to {names.get(new, new)} is not "
                              "supported: the data keeps settings such as the text size, which do not suit the other. "
                              "Set the app up separately there")


def rule_sdk(source, destination):
    if not isinstance(source.get("sdk"), int) or not isinstance(destination.get("sdk"), int):
        return INCOMPATIBLE, "the Android version of one of the images is unknown, so the move cannot be checked"
    if destination["sdk"] < source["sdk"]:
        return INCOMPATIBLE, (f"the destination has an older Android (API {destination['sdk']} < {source['sdk']}); "
                              "Android data cannot be downgraded")


def rule_security_patch(source, destination):
    old, new = source.get("security_patch"), destination.get("security_patch")
    if old and new and new < old:
        return INCOMPATIBLE, (f"the destination has an older security patch ({new} < {old}); Android data cannot be "
                              "downgraded, and keys in Android Keystore, already upgraded to the newer patch level, "
                              "would be unusable")


def fingerprint_parts(fingerprint):
    """(build type, build tags) of brand/product/device:release/id/incremental:type/tags, or (None, None)."""
    tail = (fingerprint or "").rsplit(":", 1)
    if len(tail) != 2 or "/" not in tail[1]:
        return None, None
    build_type, tags = tail[1].split("/", 1)
    return build_type or None, tags or None


def build_type(pin):
    return pin.get("build_type") or fingerprint_parts(pin.get("android_fingerprint"))[0]


def build_tags(pin):
    return pin.get("build_tags") or fingerprint_parts(pin.get("android_fingerprint"))[1]


def rule_signing(source, destination):
    """The platform certificate (framework-res.apk) when both pins have it,
    else the build tags (release-keys / test-keys) as before."""
    old, new = source.get("platform_certificate"), destination.get("platform_certificate")
    if old and new:
        if old != new:
            return INCOMPATIBLE, (f"the images are signed with different platform keys ({old[:12]} / {new[:12]}): "
                                  "system apps, shared user IDs and signature permissions recorded in the profile "
                                  "would not match")
        return None
    old, new = build_tags(source), build_tags(destination)
    if old and new and old != new:
        return INCOMPATIBLE, (f"the images are signed differently ({old} / {new}): system apps would not keep their "
                              "data")


def rule_build_variant(source, destination):
    old, new = build_type(source), build_type(destination)
    if not old or not new or old == new:
        return None
    reason = (f"the build variant changes ({old} → {new}); Android supports updates within one variant, and a "
              "move between variants has not been verified for this pair")
    if new in DEBUGGABLE_TYPES and old not in DEBUGGABLE_TYPES:
        reason += (f". Security: a {new} image is debuggable (adb root, debuggable apps and services), so the "
                   "game's private data is readable by anything with adb access to it")
    return UNVERIFIED, reason


def rule_translator(source, destination):
    old, new = source.get("translator"), destination.get("translator")
    if old is None or new is None:
        return INCOMPATIBLE, "the ARM64 translator of one of the images is unknown, so the move cannot be checked"
    if old != "none" and new == "none":
        return INCOMPATIBLE, (f"the destination has no ARM64 translator ({old} now): ARM64 apps in the profile would "
                              "stop working")
    if old != "none" and old != new:
        return UNVERIFIED, (f"the ARM64 translator changes ({old} → {new}). ARM64 apps keep their files and "
                            "settings, and Android recompiles their code for this computer on the first start. "
                            "Nothing in the profile needs regenerating: Leptronator's extracted copies of an app's "
                            "own libraries (cache/berberis_extract) are valid on any image and NDK translation "
                            "ignores them; Lepton's NDK mode setting is kept for a move back. A translated app's own "
                            "behaviour on the new translator is not verified")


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
        return UNVERIFIED, (f"the destination is an older build of the same Android ({new} < {old}). Android does "
                            "not support moving data back to an older build; system apps whose data was upgraded "
                            "may not read it. If an earlier migration kept a backup for that image, restoring it "
                            "(leptron profiles backups) is the safer way back")


def rule_keymint(source, destination):
    old, new = source.get("keymint"), destination.get("keymint")
    if old and new and old != new:
        return UNVERIFIED, ("the Android Keystore implementation changes (" + ", ".join(old) + " → " +
                            ", ".join(new) + "); keys apps stored in Android Keystore may not be usable, and an "
                            "app that depends on them may ask to sign in again or lose encrypted settings")


def rule_fingerprint_changes(source, destination):
    if source.get("android_fingerprint") and source["android_fingerprint"] == destination.get("android_fingerprint"):
        return INCOMPATIBLE, ("both images report the same Android build fingerprint "
                              f"({source['android_fingerprint']}), so Android would not run its update path on the "
                              "new image; the destination image must be rebuilt with a new build number")


RULES = [rule_same_image, rule_gapps, rule_form_factor, rule_sdk, rule_security_patch, rule_signing,
         rule_build_variant, rule_translator, rule_build_age, rule_keymint, rule_fingerprint_changes]


def registry_paths(tool_roots=None):
    """Registries of validated transitions: one shipped in each installed tool
    (compat_tool/image-transitions.json) and the user's own
    ($XDG_CONFIG_HOME/lepton/image-transitions.json)."""
    roots = runtime.installed_tool_roots() if tool_roots is None else tool_roots
    paths = [Path(root) / "compat_tool" / REGISTRY_FILE for root in roots]
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    paths.append(config / "lepton" / REGISTRY_FILE)
    return paths


def read_registry(paths=None):
    """[{from, to, status, evidence, source}] of every readable registry; malformed entries are skipped."""
    entries = []
    for path in registry_paths() if paths is None else paths:
        with contextlib.suppress(OSError, ValueError):
            data = json.loads(Path(path).read_text())
            if not isinstance(data, dict) or data.get("schema") != REGISTRY_SCHEMA:
                continue
            for item in data.get("transitions") or []:
                if (isinstance(item, dict) and item.get("status") in (VERIFIED, INCOMPATIBLE) and
                        runtime.HEX64.fullmatch(str(item.get("from"))) and
                        runtime.HEX64.fullmatch(str(item.get("to")))):
                    entries.append(dict(item, source=str(path)))
    return entries


def registry_entry(source, destination, entries):
    """The entry for the image pair; an incompatible record wins over a verified one."""
    found = [item for item in entries if item["from"] == source["image_id"] and item["to"] == destination["image_id"]]
    found.sort(key=lambda item: item["status"] != INCOMPATIBLE)
    return found[0] if found else None


def assess(source, destination, registry=None):
    """Class of the move from runtime SOURCE to DESTINATION (pin-like dicts):
    {classification, incompatible: [reasons], unverified: [reasons], basis, registry}."""
    findings = [finding for finding in (rule(source, destination) for rule in RULES) if finding]
    incompatible = [reason for kind, reason in findings if kind == INCOMPATIBLE]
    unverified = [reason for kind, reason in findings if kind == UNVERIFIED]
    entry = registry_entry(source, destination, read_registry() if registry is None else registry)
    basis = "Android's standard update path (same signing keys, build variant and translator; a newer build)"
    if entry and entry["status"] == INCOMPATIBLE:
        incompatible.append("this pair of images is recorded as incompatible"
                            + (f": {entry['evidence']}" if entry.get("evidence") else "") + f" ({entry['source']})")
    elif entry and not incompatible:
        basis = ("recorded as verified" + (f": {entry['evidence']}" if entry.get("evidence") else "")
                 + f" ({entry['source']})")
        unverified = []
    classification = INCOMPATIBLE if incompatible else UNVERIFIED if unverified else VERIFIED
    if classification == UNVERIFIED:
        basis = "not verified: " + "; ".join(unverified)
    return dict(classification=classification, incompatible=incompatible, unverified=unverified, basis=basis,
                registry=entry)


def eligibility(source, destination, registry=None):
    """Reasons the move is refused (known-incompatible); [] when it may go ahead, verified or not."""
    return assess(source, destination, registry)["incompatible"]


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
    raise Refused(f"No installed Lepton tool {key}. See leptron runtime list.")


def candidates(source_pin):
    """[(install folder, identity, assessment)] for every installed tool."""
    found = []
    registry = read_registry()
    for root in runtime.installed_tool_roots():
        try:
            ident = runtime.identity(root / "compat_tool")
        except runtime.RuntimeError_ as exc:
            found.append((root, None, dict(classification=INCOMPATIBLE, incompatible=[str(exc)], unverified=[],
                                           basis=str(exc), registry=None)))
            continue
        found.append((root, ident, assess(source_pin, runtime.runtime_pin(ident), registry)))
    return found


# ---------------------------------------------------------------- plan

def profile_of(root, package):
    return Path(root) / core.PROFILES / package


def rolling_backup(path, profile, profile_id):
    """Identify only completed migration copies enrolled in rolling retention."""
    core.real_dir(path)
    record = path / "backup.json"
    core.regular(record)
    raw = record.read_bytes()
    item = json.loads(raw)
    if not isinstance(item, dict) or not (
            item.get("schema") == 1 and item.get("retention") == "rolling"
            and item.get("reason") == "before migration" and item.get("validation") == "complete"
            and item.get("package") == profile.name and item.get("original") == str(profile)
            and item.get("profile_id") == profile_id):
        return None
    core.real_dir(path / "baked")
    saved = runtime.read_profile(path)
    if not saved or saved["profile_id"] != profile_id or saved["state"] != "ready":
        return None
    info = path.stat()
    return dict(name=path.name, device=info.st_dev, inode=info.st_ino, record=hashlib.sha256(raw).hexdigest())


def previous_backups(root, profile, profile_id):
    previous = []
    for record in sorted((root / ".lepton/backups" / profile.name).glob("*/backup.json")):
        with contextlib.suppress(OSError, ValueError, runtime.RuntimeError_):
            item = rolling_backup(record.parent, profile, profile_id)
            if item:
                previous.append(item)
    return previous


def retire_previous(result, backup, log):
    """Cleanup is best effort after commit. Retry skipped copies on the next migration."""
    if not result.get("previous_backups"):
        return
    import lepton_other_profiles as others
    profile = Path(result["profile"])
    for item in result["previous_backups"]:
        path = backup.parent / item["name"]
        if path.parent != backup.parent or path == backup:
            continue
        try:
            core.real_dir(path)
            with runtime.profile_lock(path):
                if rolling_backup(path, profile, result["profile_id"]) != item:
                    raise ValueError("backup record or folder changed")
                others.unused(path)
                lepton_import.remove_in_namespace(path)
            log(f"Removed previous migration backup {path}")
        except (OSError, ValueError, runtime.RuntimeError_, others.Busy) as exc:
            log(f"Migration succeeded, but could not remove previous backup {path}: {exc}")


def plan(root, package, runtime_key, link_downloads=False):
    """What a migration would do, or Refused with every reason. Changes nothing.
    LINK_DOWNLOADS: the backup hard-links the game's folder in shared storage
    too (downloads), at the user's risk."""
    root = Path(root)
    _, _, apk = core.load_app(root, package)
    profile = profile_of(root, package)
    if not lepton_import.has_data(profile):
        raise Refused(f"The Android Library has no profile with data for {package} ({profile}). A profile "
                      f"in Steam must be copied in first: leptron profile copy {package} --from PROFILE. Nothing was changed.")
    data = runtime.read_profile(profile)
    if data is None:
        raise Refused(f"{profile}: {runtime.UNSUPPORTED}")
    else:
        if data["state"] != "ready":
            raise Refused(f"{profile} is '{data['state']}' (an interrupted operation). "
                          f"{runtime.state_hint(data['state'], root, package)} Nothing was changed.")
        source_pin = dict(data["runtime"])
    destination_root = find_tool(runtime_key)
    destination = runtime.identity(destination_root / "compat_tool")
    destination_pin = runtime.runtime_pin(destination)
    assessment = assess(source_pin, destination_pin)
    reasons = list(assessment["incompatible"])
    if not (destination_root / "compat_tool/tools/lepton_runtime.py").is_file():
        # A v0.4.x launcher mounts its own base, takes no profile lock and
        # ignores the migrating state: it cannot run a pinned profile safely.
        reasons.append("the destination tool's launcher predates runtime pins (v0.4.x): it would start the profile "
                       "on its own Android base, without the profile lock; update that tool's launcher first, or "
                       "go back by restoring a backup (leptron profile backups)")
        assessment = dict(assessment, classification=INCOMPATIBLE)
    base = runtime.stored_base(source_pin["base_id"], root)
    base_source = None
    if base is None:
        owners = [tool for tool in runtime.tools_for(base_id=source_pin["base_id"])]
        if not owners:
            reasons.append(f"the profile's Android base {source_pin['base_id'][:12]} is neither stored nor in an "
                           "installed tool. " + runtime.missing_base_hint(data, package))
        else:
            base_source = owners[0]["path"]
    busy = runtime.containers_using(profile)
    if busy:
        reasons.append(f"it is running ({', '.join(busy)}); stop the game first")
    size, _ = host.disk_usage(profile)
    downloads_size = folder_size(profile / downloads(package))
    linked = linkable_size(root, profile, linked_folders(package, link_downloads))
    needed = int((size - linked) * SPACE_MARGIN) + SPACE_RESERVE
    if base_source:
        needed += host.disk_usage(Path(base_source) / "compat_tool/sysbake")[0]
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
    return dict(package=package, profile=str(profile), apk=str(apk), size=size, linked_size=linked,
                downloads_size=downloads_size, link_downloads=bool(link_downloads), free=free,
                source=source_pin, destination=new_pin, destination_tool=str(destination_root),
                destination_name=runtime.tool_metadata(destination_root / "compat_tool")["display_name"],
                base_stored=base is not None, base_source=base_source,
                profile_id=data["profile_id"], previous_backups=previous_backups(root, profile, data["profile_id"]),
                classification=assessment["classification"], warnings=assessment["unverified"],
                basis=assessment["basis"])


def plan_digest(result):
    """Bind a front end's confirmation to its profile, runtime and warnings."""
    keys = ('package', 'profile', 'profile_id', 'apk', 'source', 'destination',
            'destination_tool', 'classification', 'warnings', 'basis', 'previous_backups', 'link_downloads')
    return hashlib.sha256(json.dumps({key: result.get(key) for key in keys},
                                    sort_keys=True).encode()).hexdigest()


def summary(result):
    source, destination = result["source"], result["destination"]
    return "\n".join([
        f"Migrate {result['package']} ({result['profile']})",
        f"  from image {source['image_id'][:12]} (Android {source.get('android_fingerprint') or 'unknown'})",
        f"  to   image {destination['image_id'][:12]} (Android {destination.get('android_fingerprint') or 'unknown'}),"
        f" {result['destination_name']}",
        f"  keeping its Android base {source['base_id'][:12]}" +
        ("" if result["base_stored"] else f" (stored first, from {result['base_source']})"),
        backup_line(result),
        *[f"  after successful validation, remove previous migration backup {result['package']}/{item['name']}"
          for item in result.get("previous_backups", [])],
        "  then Android starts once on the new image, without the game, to update and verify the data;",
        "  if it does not, the profile is put back exactly as it was.",
        f"  transition: {result.get('classification', VERIFIED)}" +
        ("" if result.get("warnings") else f" ({result.get('basis', '')})")] +
        [f"  WARNING: {warning}" for warning in result.get("warnings") or []])


def linked_folders(package, link_downloads=False):
    return LINKED + ((downloads(package),) if link_downloads else ())


def folder_size(folder):
    with contextlib.suppress(OSError):
        if folder.is_dir() and not folder.is_symlink():
            return host.disk_usage(folder)[0]
    return 0


def linkable_size(root, profile, folders=LINKED):
    """Bytes of PROFILE's FOLDERS that a backup in ROOT can hard-link: those on
    the same filesystem as ROOT's backups. Each is counted alone."""
    try:
        device = os.stat(root).st_dev
    except OSError:
        return 0
    total = 0
    for relative in folders:
        folder = Path(profile) / relative
        with contextlib.suppress(OSError):
            if os.stat(folder).st_dev == device:
                total += folder_size(folder)
    return total


def backup_line(result):
    size, linked, free = result["size"], result.get("linked_size") or 0, result["free"]
    kept = (f"kept until the game has had {RETIRE_SESSIONS} normal sessions on the new image and "
            f"{RETIRE_DAYS} days have passed, then deleted")
    if not linked:
        line = f"  backup: a full copy ({size / 1e6:.0f} MB; {free / 1e6:.0f} MB free), {kept}"
    else:
        shared, verb = (("the installed app and the game's downloads", "are") if result.get("link_downloads")
                        else ("the installed app", "is"))
        line = (f"  backup: a copy of the game's data ({(size - linked) / 1e6:.0f} MB; {free / 1e6:.0f} MB free), "
                f"{kept}; {shared} ({linked / 1e6:.0f} MB) {verb} shared with the profile, not copied")
    if result.get("link_downloads"):
        line += ("\n  WARNING: the game's folder in shared storage (Android/data/" + result["package"] + ") is "
                 "shared with the backup, not copied. If the game changes those files, the backup changes too, "
                 "so the backup cannot bring back saves kept there")
    return line


# ---------------------------------------------------------------- carry out

def boot(result, token, log):
    """The validation boot: the destination tool's own launch in apply-only
    mode (installs the app, then stops). It needs none of Leptron's files."""
    tool = Path(result["destination_tool"])
    environment = dict(os.environ, **{TOKEN_VARIABLE: token})
    if (tool / "lepton-runtime").is_file():
        command = [str(tool / "lepton-runtime"), "launch", "--apply-only", "--profile", result["profile"],
                   "--package", result["package"], "--", result["apk"]]
    else:
        # A tool from before interface 1.0 has only lepton-play.
        environment["LEPTON_LIBRARY_APPLY_ONLY"] = "true"
        command = ["bash", str(tool / "compat_tool/tools/lepton-play"), "--tool", str(tool),
                   "--data-root", str(Path(result["profile"]).parent), result["apk"]]
    log("Starting Android on the new image (this takes a few minutes)…")
    # Reserve stdout for the Runtime interface's result, including with --json.
    status = subprocess.call(command, env=environment, stdout=2)
    return status == 0, f"exit status {status}"


def carry_out(root, result, log=lambda message: print(message, file=sys.stderr), boot=boot,
              accept_unverified=False):
    root = Path(root)
    if result.get("classification", VERIFIED) == UNVERIFIED and not accept_unverified:
        raise Refused("This migration is unverified:\n" + "\n".join("  - " + warning for warning in
                                                                     result.get("warnings") or []) +
                      "\nIt goes ahead only when accepted explicitly (--accept-unverified). Nothing was changed.")
    if result.get("classification", VERIFIED) == INCOMPATIBLE:
        raise Refused("This migration is known to be incompatible. Nothing was changed.")
    profile = Path(result["profile"])
    token = uuid.uuid4().hex
    backup = lepton_import.backup_folder(root, result["package"])
    with runtime.profile_lock(profile):
        if runtime.containers_using(profile):
            raise Refused("The game started meanwhile; nothing was changed.")
        data = runtime.read_profile(profile)
        if (data is None or data["state"] != "ready" or data["runtime"] != result["source"]
                or data["profile_id"] != result["profile_id"]):
            raise Refused("The profile changed since the plan was made; nothing was changed.")
        if not result["base_stored"]:
            log(f"Storing the profile's Android base {result['source']['base_id'][:12]}")
            runtime.store_base(Path(result["base_source"]) / "compat_tool", root)
        log(f"Backing up {profile} to {backup}")
        data = runtime.consume_reconstruction_undo(profile, data)
        make_backup(profile, backup, dict(reason="before migration", runtime=result["source"],
                                          migrated_to=result["destination"], profile_id=data["profile_id"],
                                          validation="pending", retention="rolling"),
                    linked=linked_folders(result["package"], result.get("link_downloads")))
        operation = dict(kind="migrate", token=token, backup=str(backup), pid=os.getpid(), started=runtime.now(),
                         source=result["source"], destination=result["destination"],
                         classification=result.get("classification", VERIFIED),
                         warnings=list(result.get("warnings") or []))
        # A profile pinned by a v0.5.0 development build records the Library
        # base it now runs on (stored above, or already there).
        data = dict(data, state="migrating", operation=operation, runtime=result["destination"],
                    base=data.get("base") or dict(store="library", preserved=runtime.now()),
                    tool_hint=dict(tool_id=runtime.tool_metadata(Path(result["destination_tool"]) / "compat_tool")
                                   ["tool_id"], display_name=result["destination_name"]))
        runtime.write_profile(profile, data, "migrating", backup=str(backup))
        write_fingerprint(profile, result["destination"]["legacy_fingerprint"])
    try:
        ok, detail = boot(result, token, log)
    except BaseException:
        log("Interrupted: putting the profile back from the backup")
        locked_rollback(profile, result["package"], log)
        raise
    if not ok:
        locked_rollback(profile, result["package"], log)
        raise Refused(f"Android did not finish starting or verifying {result['package']} on the new image "
                      f"({detail}). The profile was put back as it was; nothing else changed. The game keeps its "
                      "previous runtime.")
    with runtime.profile_lock(profile, wait=30):
        data = runtime.read_profile(profile)
        if (data.get("operation") or {}).get("token") != token:
            raise Refused("The profile was changed by something else during the migration; check it with "
                          "leptron profile info.")
        # Keep proof of the completed validation with the backup. The new
        # fingerprint is written before boot and cannot prove completion.
        record = backup / "backup.json"
        runtime.atomic_json(record, dict(json.loads(record.read_text()), validation="complete"))
        data = dict(data, state="ready", operation=None)
        runtime.write_profile(profile, data, "migrated", source=result["source"]["image_id"],
                              destination=result["destination"]["image_id"], backup=str(backup),
                              classification=result.get("classification", VERIFIED),
                              accepted_unverified=bool(result.get("warnings")))
        retire_previous(result, backup, log)
    return backup


def write_fingerprint(profile, value):
    path = Path(profile) / "baked" / runtime.FINGERPRINT
    temporary = path.with_name(path.name + ".new")
    temporary.write_text(value + "\n")
    os.replace(temporary, path)


def make_backup(profile, backup, record, linked=LINKED):
    """A complete copy of PROFILE at BACKUP (in Podman's user namespace),
    published by rename once complete. The LINKED folders are hard-linked,
    not copied, where the filesystem allows it; backup.json lists them."""
    backup.parent.mkdir(parents=True, exist_ok=True)
    stage = backup.with_name("." + backup.name + ".partial")
    stage.mkdir(mode=0o700)
    try:
        output = lepton_import.in_namespace([sys.executable, "-I", str(Path(__file__).with_name("lepton_backup_copy.py")),
                                             str(profile), str(stage), *linked])
        done = json.loads(output)
        runtime.atomic_json(stage / "backup.json", dict(schema=1, package=Path(profile).name, original=str(profile),
                                                        time=runtime.now(), linked=done["linked"], **record))
        os.rename(stage, backup)
    except BaseException:
        with contextlib.suppress(ValueError, OSError):
            lepton_import.remove_in_namespace(stage)
        raise


def swap_in(profile, backup, keep_current=None, log=lambda message: None, lock=None):
    """Put BACKUP in PROFILE's place. The current profile is moved to
    KEEP_CURRENT (a new backup) when given, else deleted. LOCK, the caller's
    profile lock, takes BACKUP's lock first, so the profile path never names
    an unlocked folder while the caller holds it."""
    profile, backup = Path(profile), Path(backup)
    if lock is not None:
        lock.also(backup)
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


def locked_rollback(profile, package, log):
    """rollback() under the profile's lock, once the validation boot's launcher
    has let it go. If it cannot be taken, the profile stays 'migrating' (every
    launch refuses it) for lepton-runtime migrate recover."""
    try:
        with runtime.profile_lock(profile, wait=ROLLBACK_WAIT) as lock:
            return rollback(profile, log, lock)
    except runtime.Busy:
        log(f"The profile is still in use; it stays as it is until: lepton-runtime migrate recover --library LIBRARY --package {package}")
        raise


def rollback(profile, log=lambda message: None, lock=None):
    """Put the backup of an unfinished migration back. The failed copy is deleted:
    it holds nothing but the migration's own boot."""
    profile = Path(profile)
    data = runtime.read_profile(profile)
    operation = (data or {}).get("operation") or {}
    backup = operation.get("backup")
    if not backup or not Path(backup, "backup.json").is_file():
        raise Refused(f"The backup of {profile} is missing ({backup}); the profile was left as it is. Nothing was "
                      "changed.")
    swap_in(profile, backup, lock=lock)
    log(f"Put back {profile} from {backup}")
    return Path(backup)


# ---------------------------------------------------------------- automatic deletion

def backup_age(record, moment=None):
    """Days since the backup in RECORD (backup.json) was made, or None."""
    try:
        made = datetime.datetime.fromisoformat(record["time"])
    except (KeyError, TypeError, ValueError):
        return None
    if made.tzinfo is None:
        return None
    moment = moment or datetime.datetime.now(datetime.timezone.utc)
    return (moment - made).total_seconds() / 86400


def due(record, moment=None):
    """Whether a migration backup's record says it may be deleted now."""
    age = backup_age(record, moment)
    sessions = record.get("sessions")
    return (isinstance(sessions, int) and sessions >= RETIRE_SESSIONS and age is not None
            and age >= RETIRE_DAYS)


def session_ended(root, profile, log=lambda message: print(message, file=sys.stderr), moment=None):
    """After a normal session of PROFILE: count it in each of its migration
    backups, and delete those that are due. Best effort: a backup that is in
    use, locked or changed is left for a later session. Returns the deleted
    backups' paths."""
    root, profile = Path(root), Path(profile)
    data = runtime.read_profile(profile)
    if not data or data["state"] != "ready":
        return []
    import lepton_other_profiles as others
    folder = root / ".lepton/backups" / profile.name
    # Finish deletions a stopped launcher left (delete_backup).
    for leftover in folder.glob(".*.deleting"):
        with contextlib.suppress(OSError, ValueError):
            lepton_import.remove_in_namespace(leftover)
    deleted = []
    for item in previous_backups(root, profile, data["profile_id"]):
        path = folder / item["name"]
        try:
            with runtime.profile_lock(path):
                if rolling_backup(path, profile, data["profile_id"]) != item:
                    raise ValueError("backup record or folder changed")
                record_path = path / "backup.json"
                record = json.loads(record_path.read_text())
                sessions = record.get("sessions") if isinstance(record.get("sessions"), int) else 0
                record = dict(record, sessions=sessions + 1)
                if not due(record, moment):
                    runtime.atomic_json(record_path, record)
                    continue
                others.unused(path)
                delete_backup(path)
            deleted.append(str(path))
            log(f"Deleted migration backup {path}: {record['sessions']} normal sessions and "
                f"{backup_age(record, moment):.0f} days since the migration")
        except (OSError, ValueError, runtime.RuntimeError_, others.Busy) as exc:
            log(f"Kept migration backup {path} for now: {exc}")
    return deleted


def delete_backup(path):
    """Delete the backup at PATH so that it is never seen half-deleted: it is
    renamed to a hidden name and loses its record first. Steam may kill the
    launcher during the removal; the next session finishes it."""
    path = Path(path)
    aside = path.with_name(f".{path.name}.deleting")
    os.rename(path, aside)
    with contextlib.suppress(FileNotFoundError):
        os.unlink(aside / "backup.json")
    lepton_import.remove_in_namespace(aside)


def reset_sessions(root, profile, profile_id):
    """A restore starts the count again for the profile's migration backups."""
    folder = Path(root) / ".lepton/backups" / Path(profile).name
    for item in previous_backups(Path(root), Path(profile), profile_id):
        record_path = folder / item["name"] / "backup.json"
        with contextlib.suppress(OSError, ValueError):
            record = json.loads(record_path.read_text())
            if record.get("sessions"):
                runtime.atomic_json(record_path, dict(record, sessions=0))


# ---------------------------------------------------------------- recovery and backups

def recover(root, package, log=lambda message: print(message, file=sys.stderr)):
    """Finish an interrupted migration: put the backup back. Returns a message."""
    profile = profile_of(root, package)
    try:
        data = runtime.read_profile(profile)
    except runtime.RuntimeError_ as exc:
        raise Refused(f"{exc}. Nothing was changed; restore a backup with leptron profile restore.") from None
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
    with runtime.profile_lock(profile) as lock:
        if runtime.containers_using(profile):
            raise Refused(f"{package}: a container still uses the profile; stop it first. Nothing was changed.")
        backup = rollback(profile, log, lock)
    return f"{package}: the interrupted migration was undone; the profile is back as it was before ({backup} used)."


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def own_size(path):
    """Bytes only the backup at PATH holds: what deleting it frees. Files it
    shares by hard link with a profile or another backup are not counted.
    None when it cannot be measured."""
    try:
        output = lepton_import.in_namespace(["find", str(path), "-xdev", "(", "-type", "d", "-o", "-links", "1", ")",
                                             "-printf", "%b\n"])
        return sum(int(line) for line in output.split()) * 512
    except (OSError, ValueError):
        return None


def backups(root, package=None, sizes=False):
    """[{id, package, path, ...backup.json}] of ROOT/.lepton/backups. With SIZES,
    each also has own_bytes (own_size)."""
    found = []
    base = Path(root) / ".lepton/backups"
    for folder in sorted(base.glob("*/*")):
        if (package is not None and folder.parent.name != package) or folder.is_symlink() or not folder.is_dir():
            continue
        data = None
        with contextlib.suppress(OSError, ValueError):
            data = json.loads((folder / "backup.json").read_text())
        if not isinstance(data, dict):
            # A backup without a readable record is still listed, so it can
            # be deleted (decision 193). A hidden folder may be a backup that
            # is still being written.
            if folder.name.startswith("."):
                continue
            data = {"damaged": True}
        item = dict(data, id=f"{folder.parent.name}/{folder.name}", package=folder.parent.name, path=str(folder))
        if sizes:
            item["own_bytes"] = own_size(folder)
        found.append(item)
    return found


def find_backup(root, key):
    for item in backups(root):
        if key in (item["id"], item["path"]):
            return item
    raise Refused(f"No backup {key}. See leptron profile backups.")


def restore(root, key, log=lambda message: print(message, file=sys.stderr), *, check=None):
    """Make a backup the game's profile again; the current profile becomes a backup."""
    root = Path(root)
    item = find_backup(root, key)
    profile = profile_of(root, item["package"])
    if not Path(item["path"], "baked").is_dir():
        raise Refused(f"Backup {item['id']} holds no Android data. Nothing was changed.")
    current = lepton_import.backup_folder(root, item["package"])
    if not profile.exists():
        if check:
            raise Refused("No current App Profile exists. Import the backup with profile copy.")
        profile.mkdir(mode=0o700, parents=True)
    with runtime.profile_lock(profile) as lock:
        if runtime.containers_using(profile):
            raise Refused("The game is running; stop it first. Nothing was changed.")
        data = runtime.read_profile(profile)
        if data and data["state"] != "ready":
            raise Refused("The profile is in the middle of an operation; finish or undo it first (an interrupted "
                          "migration: lepton-runtime migrate recover).")
        if check:
            lock.also(item["path"])
            preview = check(item, profile)
            if preview:
                return preview
        runtime.atomic_json(profile / "backup.json", dict(schema=1, package=item["package"], original=str(profile),
                                                          time=runtime.now(), reason="replaced by restore",
                                                          restored=item["id"],
                                                          runtime=(data or {}).get("runtime")))
        try:
            swap_in(profile, item["path"], keep_current=current, lock=None if check else lock)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(profile / "backup.json")
            raise
        restored = runtime.read_profile(profile)
        if restored:
            runtime.write_profile(profile, dict(restored, state="ready", operation=None), "restored",
                                  backup=item["id"], replaced=str(current))
            reset_sessions(root, profile, restored["profile_id"])
    return current


def discard(root, key):
    item = find_backup(root, key)
    lepton_import.remove_in_namespace(item["path"])
    return item
