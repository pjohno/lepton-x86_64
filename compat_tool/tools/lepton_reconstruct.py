# SPDX-License-Identifier: MIT
"""Explicit recovery of App Profile metadata from runtime and profile evidence."""

import contextlib
import hashlib
import json
import os
import stat
import subprocess
import sys
import uuid
from pathlib import Path

import lepton_host as host
import lepton_import
import lepton_library_core as core
import lepton_reset
import lepton_runtime as runtime
import lepton_steam_root
from lepton_runtime import file_digest

LEVELS = ("asserted", "attested", "verified")
LIMIT = 1 << 20


class Refused(ValueError):
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


def refuse(reason, message):
    raise Refused(reason, message)


def read_record(path):
    if not os.path.lexists(path):
        return None
    value = lepton_reset.read_small(path, LIMIT + 1, namespace=False)
    try:
        record = json.loads(value or "")
        if len(value) <= LIMIT and isinstance(record, dict):
            return record
    except (TypeError, ValueError):
        pass
    refuse("metadata", f"Cannot read trustworthy evidence from {path}.")


def same_pin(a, b):
    return isinstance(a, dict) and isinstance(b, dict) and all(
        runtime.HEX64.fullmatch(str(a.get(key))) and a[key] == b.get(key)
        for key in ("image_id", "base_id", "legacy_fingerprint")
    )


def receipt_key(receipt):
    return tuple(receipt.get(key) for key in ("package", "original_tool_id", "original_tool_version", "library"))


def profile_evidence(profile, library, package, report):
    found = lepton_reset.identify(profile, namespace=False) or {}
    baked = profile / "baked"
    data = baked / "data_overlay"
    metadata = runtime.profile_json_path(profile)
    report.update(android_data=host.is_real_dir(data), stored_fingerprint=found.get("fingerprint"),
                  metadata="missing", receipt=found.get("managed"))
    if found.get("blockers"):
        refuse("profile", "; ".join(found["blockers"]))
    if found.get("trash") or any(os.path.lexists(profile / name)
                                for name in (lepton_import.STAGE, "backup.json")):
        refuse("interrupted", "An unfinished profile operation must be recovered first.")
    if os.path.lexists(metadata):
        if not stat.S_ISREG(metadata.lstat().st_mode) or metadata.stat().st_size > LIMIT:
            refuse("metadata", "The profile metadata must be a small regular file.")
        report["metadata"] = "damaged"
    partial = None
    if report["metadata"] == "damaged":
        try:
            partial = read_record(metadata)
        except Refused:
            # Truncated or invalid JSON can be replaced, after preserving its bytes.
            pass
        if partial:
            if partial.get("operation") or partial.get("state") in {"migrating", "importing", "restoring"}:
                refuse("interrupted", "The metadata records an unfinished operation. Recover or restore it first.")
            schema = partial.get("schema")
            if isinstance(schema, int) and schema > runtime.PROFILE_SCHEMA:
                refuse("metadata", "Use the Lepton version that supports this newer metadata schema.")
        if found.get("metadata"):
            report["metadata"] = "valid"
            refuse("already-valid", "This App Profile already has valid metadata.")
    if not report["android_data"]:
        refuse("no-data", "There is no Lepton Android data to reconstruct.")
    if not report["stored_fingerprint"]:
        refuse("missing-fingerprint", "A valid stored Lepton runtime fingerprint is required.")

    media = data / "media/0"
    report["media_link"] = os.readlink(media) if media.is_symlink() else None
    receipt_path = baked / lepton_reset.RECEIPT
    receipt = found.get("managed") or {}
    if os.path.lexists(receipt_path):
        if not receipt:
            refuse("conflict", "The original Runtime receipt exists but is unreadable or damaged.")
        creator = receipt.get("original_tool_id")
        if creator is not None and (not isinstance(creator, str) or not creator.strip()):
            refuse("conflict", "The receipt contains an invalid original Runtime ID.")
        if receipt.get("pending"):
            refuse("interrupted", "The Library receipt records an unfinished update. Recover it first.")
    library_id = core.marker_id(library) if library else None
    managed = bool(library and profile.parent == library / core.PROFILES)
    if managed and not core.PACKAGE.fullmatch(profile.name):
        refuse("profile", "The canonical Library profile directory must name its Android package.")
    recorded_library = receipt.get("library")
    if recorded_library is not None and (not isinstance(recorded_library, dict) or
                                         not runtime.PROFILE_ID.fullmatch(str(recorded_library.get("id")))):
        refuse("conflict", "The receipt contains an invalid Library ID.")
    if library_id and recorded_library and not managed and recorded_library["id"] != library_id:
        refuse("conflict", "The selected Library disagrees with the receipt.")
    names = {value for value in (package, receipt.get("package"), profile.name if managed else None) if value}
    if any(not core.PACKAGE.fullmatch(name) for name in names):
        refuse("package", "Supply a valid Android package name.")
    if len(names) > 1:
        refuse("conflict", "The selected package disagrees with the App Profile or receipt.")
    package = next(iter(names), None)
    if not package and not receipt and core.PACKAGE.fullmatch(profile.name):
        package = profile.name
    if not package:
        refuse("package", "Identify the Android package with --package.")
    library_id = library_id or (recorded_library or {}).get("id")
    surviving_app = (partial or {}).get("app")
    if isinstance(surviving_app, dict):
        old_package = surviving_app.get("package")
        old_library = surviving_app.get("library_id")
        if (isinstance(old_package, str) and core.PACKAGE.fullmatch(old_package) and old_package != package) or \
                (library_id and runtime.PROFILE_ID.fullmatch(str(old_library)) and old_library != library_id):
            refuse("conflict", "The surviving metadata names a different package or Library.")
    return receipt, package, library_id, managed, partial or {}


def library_backup(profile, library, package, library_id, receipt, report):
    """The latest transaction for this canonical profile must corroborate the current pin."""
    folder = library / ".lepton/backups" / package
    for parent in (folder.parent.parent, folder.parent, folder):
        if os.path.lexists(parent) and not host.is_real_dir(parent):
            refuse("profile", f"The Library backup path {parent} is not a real directory.")
    paths = sorted(folder.iterdir()) if folder.is_dir() else []
    report["backups"] = [path.name for path in paths]
    if not paths:
        return None, None
    if any(path.is_symlink() or path.name.startswith(".") for path in paths):
        refuse("interrupted", "The Library has an incomplete or unsafe backup. Resolve it before reconstruction.")
    records = []
    for path in paths:
        record = read_record(path / "backup.json")
        if not record or record.get("schema") != 1 or record.get("package") != package or \
                record.get("original") != str(profile) or not isinstance(record.get("time"), str):
            refuse("conflict", f"Library backup {path.name} cannot be attributed to this profile.")
        records.append((path, record))
    records.sort(key=lambda item: item[1]["time"])
    path, record = records[-1]
    if len(records) > 1 and records[-2][1]["time"] == record["time"]:
        refuse("ambiguous", "The newest Library backups disagree on transaction order.")
    if record.get("reason") != "before migration":
        refuse("conflict", f"Library backup {path.name} describes a replaced profile. It cannot identify the active one.")
    if record.get("validation") != "complete":
        refuse("interrupted", f"Library backup {path.name} does not establish that migration validation completed. "
              "Use migration recovery or restore the backup before reconstructing metadata.")
    data = runtime.read_profile(path)
    if not data or data["state"] != "ready" or data.get("operation") or \
            data.get("profile_id") != record.get("profile_id") or \
            data.get("app") != {"package": package, "library_id": library_id}:
        refuse("conflict", f"Library backup {path.name} does not identify this profile.")
    backup_receipt = read_record(path / "baked" / lepton_reset.RECEIPT) or {}
    fingerprint = lepton_reset.read_small(path / "baked" / runtime.FINGERPRINT, namespace=False)
    if not same_pin(record.get("runtime"), data["runtime"]) or fingerprint != data["runtime"]["legacy_fingerprint"] or \
            receipt_key(backup_receipt) != receipt_key(receipt):
        refuse("conflict", f"Library backup {path.name} disagrees with the profile or its receipt.")
    target = record.get("migrated_to")
    if not isinstance(target, dict) or target.get("base_id") != data["runtime"]["base_id"] or \
            target.get("legacy_fingerprint") != report["stored_fingerprint"]:
        refuse("conflict", f"Library backup {path.name} disagrees with the current Runtime fingerprint or Base.")
    report["matching_backup"] = path.name
    return data, target


def preserved_bases(profile, library, managed, report):
    stores = [("profile", runtime.profile_base_store(profile))]
    if managed:
        stores.append(("library", runtime.library_base_store(library)))
    bases = {}
    own = []
    for kind, store in stores:
        if not os.path.lexists(store):
            continue
        if not host.is_real_dir(store):
            refuse("profile", f"The Android Base store {store} is not a real directory.")
        for path in sorted(store.iterdir()):
            if not runtime.HEX64.fullmatch(path.name):
                if kind == "profile" and path.name.startswith(".import-"):
                    refuse("interrupted", "The profile's Android Base preservation was interrupted.")
                continue
            result = runtime.check_base(store, path.name, full=True, refresh_record=False)
            record = runtime._base_record(path) if result["status"] == "ok" else None
            row = dict(result, kind=kind, base_id=path.name, source=(record or {}).get("source"))
            report["preserved_bases"].append(row)
            if kind == "profile":
                if result["status"] != "ok":
                    refuse("conflict", f"The profile's preserved Android Base is damaged: {result['problem']}.")
                own.append(path.name)
            if result["status"] == "ok":
                bases.setdefault(path.name, row)
    if len(own) > 1:
        refuse("ambiguous", "The profile contains more than one preserved Android Base.")
    return bases, own


def known_sources(named, current):
    known = runtime.installed_tool_roots() + [current]
    for parent in (runtime.data_home(), runtime.data_home() / "lepton/compatibilitytools.d"):
        known.extend(path for path in parent.glob("*/") if (path / "compat_tool/sysbake").is_dir())
    with contextlib.suppress(lepton_steam_root.SteamError, OSError):
        steam = lepton_steam_root.steam_root(required=False)
        if steam:
            known.extend((steam / "compatibilitytools.d").glob("*/"))
    return dict.fromkeys([*named, *(path.resolve() for path in known)])


def candidates(named, current, bases, report):
    matches = {}
    stored = report["stored_fingerprint"]
    for root in known_sources(named, current):
        tools = runtime.tool_paths(root / "compat_tool")
        if not tools["rootfs"].is_dir() or not tools["sysbake"].is_dir():
            if root in named:
                refuse("source", f"{root} does not contain an Android image and Android Base.")
            continue
        meta = runtime.tool_metadata(tools["compat_tool"])
        own = runtime.legacy_fingerprint(tools["rootfs"], tools["sysbake"])
        fingerprints = {key: runtime.legacy_fingerprint(tools["rootfs"], Path(row["path"]) / "sysbake")
                        for key, row in bases.items()}
        matched = own == stored or stored in fingerprints.values()
        if root not in named and not matched:
            continue
        bundle = read_record(root / "BUNDLE.json")
        attested_id = (bundle or {}).get("tool_id")
        if bundle:
            meta["version"] = bundle.get("bundle_id")
        if not attested_id:
            vdf = lepton_reset.read_small(root / lepton_steam_root.REGISTRATION, LIMIT, namespace=False)
            if vdf:
                with contextlib.suppress(ValueError):
                    attested_id = lepton_steam_root.vdf_tool_id(vdf)
        meta["attested_tool_id"] = attested_id
        identity = runtime.identity(tools["compat_tool"], refresh=True, write_cache=False)
        if identity["legacy_fingerprint"] != own:
            refuse("changed", f"Runtime evidence at {root} changed during inspection.")
        row = dict(meta, named=root in named, image_id=identity["image_id"], base_id=identity["base_id"],
                   own_fingerprint=own, fingerprint_with_base=fingerprints)
        report["candidates"].append(row)
        pairs = {key for key, value in fingerprints.items() if value == stored}
        if own == stored:
            pairs.add(identity["base_id"])
        for base_id in pairs:
            pin = dict(runtime.runtime_pin(identity), base_id=base_id, legacy_fingerprint=stored)
            matches.setdefault((pin["image_id"], base_id), []).append((root, tools, identity, meta, pin))
    return matches


def provenance_level(value):
    level = value.get("level") if isinstance(value, dict) else None
    return level if level in LEVELS else None


def inspect(profile, named, current, library, package, report):
    receipt, package, library_id, managed, partial = profile_evidence(profile, library, package, report)
    prior, target = library_backup(profile, library, package, library_id, receipt, report) if managed else (None, None)
    bases, own = preserved_bases(profile, library, managed, report)
    matches = candidates(named, current, bases, report)
    if len(matches) > 1:
        report["matching_identities"] = [{"image_id": image, "base_id": base} for image, base in sorted(matches)]
    # The independently attributed Base narrows candidates even if another
    # Runtime's own Base has the same packages.xml.
    required_base = target["base_id"] if target else (own[0] if own else None)
    if required_base:
        report["independent_base"] = required_base
        if required_base not in bases or (own and required_base not in own):
            refuse("conflict", "The attributed Android Base is missing or conflicts with the preserved Base.")
        matches = {pair: entries for pair, entries in matches.items() if pair[1] == required_base}
    if len(matches) > 1:
        pairs = ", ".join(f"image {image}, base {base}" for image, base in sorted(matches))
        refuse("ambiguous", f"Known Runtimes reproduce the fingerprint with different identities: {pairs}.")
    if not matches:
        refuse("no-match", "No known Runtime reproduces the fingerprint against the applicable Android Base.")
    (_, base_id), entries = next(iter(matches.items()))
    creator = receipt.get("original_tool_id")
    explicit = [entry for entry in entries if entry[0] in named]
    if not explicit:
        refuse("source-required", "Name a matching source with --source-runtime.")
    chosen = next((entry for entry in explicit if entry[3]["tool_id"] == creator), explicit[0])
    _, tools, identity, meta, pin = chosen
    if target and not same_pin(target, pin):
        refuse("conflict", "The source Runtime disagrees with the Library backup's migration destination.")
    surviving = partial.get("runtime")
    if isinstance(surviving, dict) and any(runtime.HEX64.fullmatch(str(surviving.get(key))) and
                                          surviving[key] != pin[key] for key in
                                          ("image_id", "base_id", "legacy_fingerprint")):
        refuse("conflict", "The surviving metadata disagrees with the proposed Runtime pin.")
    if prior and runtime.PROFILE_ID.fullmatch(str(partial.get("profile_id"))) and \
            prior["profile_id"] != partial["profile_id"]:
        refuse("conflict", "The backup and surviving metadata name different profiles.")
    version = receipt.get("original_tool_version")
    if version and not isinstance(version, str):
        refuse("conflict", "The receipt contains an invalid original Runtime version.")
    if version and not target and (not creator or meta["tool_id"] == creator) and \
            meta.get("version") not in (None, version):
        refuse("conflict", "The receipt and named source disagree on the original Runtime version.")
    corroborating = [entry for entry in entries if creator and entry[3]["attested_tool_id"] == creator and
                     (not version or not entry[3].get("version") or entry[3]["version"] == version)]
    if creator and not corroborating and not target:
        refuse("conflict", f"The receipt names {creator}, but no matching candidate has that Runtime ID.")
    if required_base:
        level = "verified"
        basis = "matching Library migration backup and preserved Base" if target else "profile's preserved Base"
    elif creator and any(entry[2]["base_id"] == base_id for entry in corroborating):
        level, basis = "attested", "original Runtime receipt and fingerprint"
    elif not creator and identity["base_id"] == base_id and not bases:
        level, basis = "asserted", "explicit source Runtime and fingerprint"
    else:
        refuse("base-evidence", "The available evidence does not attribute an Android Base to this profile.")
    preserved = bases.get(base_id)
    base_source = (preserved or {}).get("source")
    old_provenance = [partial.get("reconstruction"), (prior or {}).get("reconstruction")]
    if isinstance(base_source, dict):
        old_provenance.append(base_source.get("reconstruction"))
    for previous in map(provenance_level, old_provenance):
        if previous and LEVELS.index(previous) < LEVELS.index(level):
            level = previous
    history = (prior or {}).get("history") or []
    created = (prior or {}).get("created")
    if not isinstance(created, str) or not created:
        created = None
    details = {"level": level, "basis": basis, "stored_fingerprint": report["stored_fingerprint"],
               "image_id": pin["image_id"], "base_id": base_id,
                   "source_runtime": meta, "matching_backup": report.get("matching_backup"),
                   "unavailable": [field for field, available in
                                (("profile_id", prior), ("created", created), ("history", history)) if not available]}
    new = runtime.new_profile(dict(identity, base_id=base_id, legacy_fingerprint=pin["legacy_fingerprint"]),
                              meta, package, library_id, profile_id=(prior or {}).get("profile_id"), history=history)
    new.update(created=created, reconstruction=details)
    # Keep the previous provenance even when the bounded operation history rolls over.
    if any(old_provenance):
        fields = ("level", "basis", "stored_fingerprint", "image_id", "base_id", "source_runtime")
        details["previous"] = [{key: value[key] for key in fields if key in value}
                               for value in old_provenance if provenance_level(value)]
    if prior:
        details["unavailable"].append("history_after_backup")
    report.update(verdict="reconstructable", evidence=details, proposed_metadata=new)
    return new, tools, preserved, managed


def tree_digest(root, undo=False):
    """Hash the tree without following links or opening devices or whiteouts."""
    digest = hashlib.sha256()
    hardlinks = {}
    device = root.stat().st_dev

    def visit(path, relative):
        info = path.lstat()
        if info.st_dev != device:
            raise ValueError(f"Cannot verify a mounted filesystem in {path}.")
        kind = stat.S_IFMT(info.st_mode)
        attrs = [(key, os.getxattr(path, key, follow_symlinks=False).hex())
                 for key in sorted(os.listxattr(path, follow_symlinks=False))]
        entry = [relative, info.st_mode, info.st_uid, info.st_gid, info.st_rdev, attrs]
        if kind != stat.S_IFDIR:
            entry.append(info.st_mtime_ns)
        if undo:
            entry.append(info.st_ino)
            if kind != stat.S_IFDIR and not relative.startswith(f"baked/{runtime.PROFILE_JSON}.damaged-"):
                entry.append(info.st_ctime_ns)
        if kind != stat.S_IFDIR and info.st_nlink > 1 and not undo:
            entry.append(hardlinks.setdefault(info.st_ino, relative))
        if kind == stat.S_IFREG:
            entry.append(file_digest(path))
        elif kind == stat.S_IFLNK:
            entry.append(os.readlink(path))
        digest.update(json.dumps(entry).encode() + b"\n")
        if kind == stat.S_IFDIR:
            for child in sorted(path.iterdir()):
                name = f"{relative}/{child.name}" if relative else child.name
                if not undo or name != f"baked/{runtime.PROFILE_JSON}":
                    visit(child, name)
        current = path.lstat()
        if (current.st_ino, current.st_mtime_ns, current.st_ctime_ns) != \
                (info.st_ino, info.st_mtime_ns, info.st_ctime_ns):
            raise ValueError(f"{path} changed while it was being verified.")

    visit(root, "")
    return digest.hexdigest()


def snapshot(path, *, undo=False):
    if not host.podman_available():
        return tree_digest(path, undo)
    result = host.run_podman("unshare", sys.executable, "-B", str(Path(__file__).resolve()), str(path),
                             "undo" if undo else "backup", timeout=900)
    value = result.stdout.strip()
    if result.returncode or not runtime.HEX64.fullmatch(value):
        refuse("backup", f"Cannot verify {path} in Podman's user namespace: {result.stderr.strip()}")
    return value


def verify_backup(profile, backup):
    if not backup or not host.is_real_dir(backup) or backup == profile or \
            profile in backup.parents or backup in profile.parents or os.path.samefile(profile, backup):
        refuse("backup-required", "Asserted reconstruction requires a separate complete copy with --backup PATH.")
    if snapshot(backup) != snapshot(profile):
        refuse("backup", "The backup differs in content, ownership, modes, timestamps, links or attributes.")


def json_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def profile_inputs(profile, library, package, managed):
    paths = [runtime.profile_json_path(profile), profile / "baked" / runtime.FINGERPRINT,
             profile / "baked" / lepton_reset.RECEIPT]
    if managed:
        folder = library / ".lepton/backups" / package
        for path in sorted(folder.glob("*")):
            paths.extend([path / "backup.json", runtime.profile_json_path(path),
                          path / "baked" / runtime.FINGERPRINT, path / "baked" / lepton_reset.RECEIPT])
    return {str(path): file_digest(path) for path in paths}


def ensure_idle(profile):
    if runtime.containers_using(profile):
        refuse("busy", "Stop the game container before reconstructing or undoing metadata.")


def archive_damage(path):
    digest = file_digest(path)
    if digest is None:
        return None
    archive = path.with_name(f"{path.name}.damaged-{digest}")
    try:
        os.link(path, archive, follow_symlinks=False)
    except FileExistsError:
        if file_digest(archive) != digest:
            refuse("conflict", f"Existing damaged metadata archive {archive.name} differs.")
    fd = os.open(archive, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    core.sync_dir(path.parent)
    return archive.name


def reconstruct(profile, named, current, library, package, backup, accept_asserted, report, log):
    with runtime.profile_lock(profile):
        ensure_idle(profile)
        # Capture the on-disk evidence before hashing the potentially large Runtimes.
        context = profile_evidence(profile, library, package, report)
        _, resolved_package, _, managed, _ = context
        before = profile_inputs(profile, library, resolved_package, managed)
        data, tools, preserved, managed = inspect(profile, named, current, library, package, report)
        path = runtime.profile_json_path(profile)
        level = data["reconstruction"]["level"]
        if level == "asserted" and not accept_asserted:
            refuse("asserted", "The source Runtime is uncertain. Explicitly acknowledge it with --accept-asserted "
                   "and supply a complete verified copy with --backup PATH.")
        if level == "asserted":
            verify_backup(profile, backup)
            data["reconstruction"]["verified_backup"] = str(backup)
        base_id = data["runtime"]["base_id"]
        if not preserved and not managed:
            # Keep the exact source Base, including one recovered from an
            # archive. Its evidence level survives an interruption or loss
            # of the reconstructed profile.json.
            store = runtime.profile_base_store(profile)
            folder = runtime.preserve_base(store, tools["sysbake"], tools["xattrs"], base_id, log=log,
                                           source=dict(runtime.tool_metadata(tools["compat_tool"]),
                                                       reconstruction=data["reconstruction"]))
            record = runtime._base_record(folder)
            preserved = {"path": str(folder), "kind": "profile", "source": record.get("source")}
        with contextlib.ExitStack() as stack:
            if preserved:
                folder = Path(preserved["path"])
                stack.enter_context(runtime.base_lock(folder.parent, base_id, wait=runtime.BASE_WAIT))
                base = runtime.check_base(folder.parent, base_id, full=True, refresh_record=False)
                if base["status"] != "ok" or runtime.legacy_fingerprint(tools["rootfs"], folder / "sysbake") != \
                        report["stored_fingerprint"]:
                    refuse("changed", "The selected preserved Android Base changed.")
                record = runtime._base_record(folder)
                data["base"] = {"store": preserved["kind"], "preserved": record.get("stored")}
            if before != profile_inputs(profile, library, resolved_package, managed):
                refuse("changed", "The profile or Library backup evidence changed during reconstruction.")
            archive = archive_damage(path)
            data["reconstruction"]["damaged_metadata"] = archive
            try:
                stamp = snapshot(profile, undo=True)
            except (OSError, ValueError, Refused, subprocess.TimeoutExpired) as exc:
                report["undo_unavailable"] = str(exc)
            else:
                data["reconstruction_undo"] = {"tree": stamp, "damaged": archive}
            data["updated"] = runtime.now()
            data["history"] = [*data["history"], {"event": "reconstructed", "time": data["updated"],
                                                      "level": level}][-runtime.HISTORY_LIMIT:]
            if "reconstruction_undo" in data:
                data["reconstruction_undo"]["metadata"] = json_digest(data)
            runtime.validate_profile(data)
            selected = runtime.identity(tools["compat_tool"], refresh=True, write_cache=False)
            if selected["image_id"] != data["runtime"]["image_id"] or \
                    (not preserved and selected["base_id"] != base_id) or \
                    before != profile_inputs(profile, library, resolved_package, managed):
                refuse("changed", "The source Runtime or profile evidence changed before it could be written.")
            ensure_idle(profile)
            runtime.atomic_json(path, data)
    report.update(verdict="reconstructed", written=str(path), undo_available="reconstruction_undo" in data)


def undo(profile, yes, report):
    with runtime.profile_lock(profile):
        ensure_idle(profile)
        if any(os.path.lexists(profile / name) for name in (lepton_import.STAGE, lepton_reset.TRASH, "backup.json")):
            refuse("interrupted", "Finish the pending App Profile operation before attempting undo.")
        data = runtime.read_profile(profile) or {}
        guard = data.get("reconstruction_undo")
        if not isinstance(guard, dict) or data.get("state") != "ready" or data.get("operation"):
            refuse("undo-unavailable", "This profile has no unused reconstruction to undo.")
        unsigned = dict(data, reconstruction_undo={key: value for key, value in guard.items() if key != "metadata"})
        if json_digest(unsigned) != guard.get("metadata") or snapshot(profile, undo=True) != guard.get("tree"):
            refuse("undo-changed", "The profile changed after reconstruction. Undo is unavailable.")
        path = runtime.profile_json_path(profile)
        archive = guard.get("damaged")
        if archive:
            digest = archive.removeprefix(path.name + ".damaged-")
            if not runtime.HEX64.fullmatch(digest) or file_digest(path.with_name(archive)) != digest:
                refuse("undo-changed", "The original damaged metadata archive cannot be verified.")
        report["verdict"] = "undo-available"
        if not yes:
            return
        if archive:
            temporary = path.with_name(f".{path.name}.undo-{uuid.uuid4().hex}")
            try:
                os.link(path.with_name(archive), temporary, follow_symlinks=False)
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
        else:
            path.unlink()
        core.sync_dir(path.parent)
        report["verdict"] = "undone"


if __name__ == "__main__":
    try:
        print(tree_digest(Path(sys.argv[1]), undo=sys.argv[2] == "undo"))
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
