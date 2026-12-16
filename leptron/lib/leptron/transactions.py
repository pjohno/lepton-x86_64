# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Host-side Library transaction planning and publication."""

from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import uuid

from leptron import apk, catalogue, library, library_format as fmt, settings


class Refusal(catalogue.CatalogueError):
    pass


def selection():
    saved = library.selected(settings.load())
    if not saved:
        raise Refusal("library-unconfigured", "Select an Android Library first.")
    path = Path(saved["path"])
    catalogue.checked_library(path, saved["id"])
    info = path.stat()
    return path, saved["id"], (info.st_dev, info.st_ino)


@contextmanager
def locked(selected, package, *, write=False, allow_missing=False):
    root, identity, expected = selected
    catalogue.checked_library(root, identity)
    with ExitStack() as stack:
        try:
            # Root-exclusive locking protects new entries. Existing app
            # mutations need a shared root lock and the specific entry lock.
            stack.enter_context(fmt.lock(root, write and allow_missing))
            info = root.stat()
            catalogue.checked_library(root, identity)
            if (info.st_dev, info.st_ino) != expected:
                raise Refusal("library-changed", "The Library mount changed. Inspect and confirm again.")
            if package:
                if not fmt.PACKAGE.fullmatch(package):
                    raise Refusal("invalid-package", "Use a valid package ID.")
                folder = root / package
                if fmt.exists(folder):
                    fmt.real_dir(folder)
                    stack.enter_context(fmt.lock(folder, write))
                elif not allow_missing:
                    raise Refusal("unknown-app", "That package is not in the selected Library.")
        except Refusal:
            raise
        except ValueError as exc:
            raise Refusal("library-busy" if "busy" in str(exc) else "invalid-library", str(exc)) from exc
        yield root


def plan_digest(state):
    return hashlib.sha256(json.dumps(state_as_json(state), sort_keys=True).encode()).hexdigest()


def confirm(args, result, required):
    if args.dry_run:
        return False
    if args.expect is not None and args.expect != result["plan"]:
        raise Refusal("plan-changed", "The Library or input changed. Review a fresh dry-run.", **result)
    if required and args.yes and args.expect is None:
        raise Refusal("confirmation-required", "Review a dry-run, then pass its plan with --yes --expect PLAN.", **result)
    if not required or args.yes:
        return True
    if not args.json and sys.stdin.isatty():
        print(json.dumps(result, indent=2, ensure_ascii=True), file=sys.stderr)
        sys.stderr.write("Apply this change? [y/N] ")
        sys.stderr.flush()
        if sys.stdin.readline().strip().lower() in {"y", "yes"}:
            return True
    raise Refusal("confirmation-required", "Review the plan before confirming with --yes.", **result)


def resolve(app):
    result = catalogue.read(app)
    return result["library"], result["app"]["package"]


def snapshot_file(source, output, maximum):
    fmt.regular(source)
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as src:
        info = os.fstat(src.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > maximum:
            raise ValueError("Input exceeds the allowed size or is not a regular file.")
        size = 0
        with output.open("xb") as dst:
            for data in iter(lambda: src.read(1 << 20), b""):
                size += len(data)
                if size > maximum:
                    raise ValueError("Input grew beyond the allowed size.")
                dst.write(data)
        final = os.fstat(src.fileno())
        if (info.st_size, info.st_mtime_ns, info.st_ctime_ns) != (final.st_size, final.st_mtime_ns, final.st_ctime_ns):
            raise ValueError("The input changed while it was being copied.")


def provenance(incoming, locale=None):
    evidence = {"schema_version": 1, "apk_sha256": incoming["sha256"], "locale": locale,
                "extractor": "leptron-apk-info"}
    for field in ("name", "version_name", "launcher_label"):
        evidence[field] = {"source": incoming.get(field + "_source") or "unresolved", "value": incoming[field]}
    return evidence


def new_metadata(info, name=None):
    result = {key: info[key] for key in ("package", "format", *[k for k in fmt.METADATA if k != "revision"])}
    result.update(schema_version=1, revision=uuid.uuid4().hex, display_metadata=provenance(info),
                  signature_evidence={"schema_version": 1, "apk_sha256": info["sha256"],
                                      "state": "verified" if info["signers"] else "unverified",
                                      "verifier": info.get("signature_verifier")})
    if info.get("import_sha256"):
        result["import_sha256"] = info["import_sha256"]
    if name is not None:
        if not name.strip() or not name.isprintable():
            raise ValueError("Choose a display name with visible characters.")
        result = fmt.with_catalogue_name(result, name)
    return result


def current_revision(root, package, update):
    directory = root / package
    if not fmt.exists(directory):
        if update:
            raise Refusal("unknown-app", "Use 'leptron install FILE' to add this package first.")
        return None, None, None
    if not update:
        raise Refusal("app-exists", "This package is already in the Library. Use 'leptron update FILE'.")
    _, old, active = fmt.load_app(root, package, verify=True)
    origin = old.get("origin", {"type": "manual"})
    if not isinstance(origin, dict) or origin.get("type") != "manual":
        raise Refusal("managed-origin", "This app's existing origin must manage its updates.")
    return old, active, fmt.load_candidate(directory, old, verify=True)


def signer_policy(old, active, staged, incoming):
    known = old.get("signers") if old else None
    incoming_signers = incoming["signers"]
    if not known and old and incoming_signers:
        observed = apk.inspect(active)
        if any(observed[k] != old[k] for k in ("package", "version_code", "sha256")) or not observed["signers"]:
            raise Refusal("signer-continuity-unknown", "Could not establish signer continuity for the existing revision.")
        known = observed["signers"]
    if known and not incoming_signers or staged and staged["config"]["signers"] and not incoming_signers:
        raise Refusal("signer-continuity-unknown", "Verify the incoming APK against the established signing evidence.")
    if known and set(known) != set(incoming_signers):
        raise Refusal("signer-mismatch", "The verified signer differs from the existing APK. Signer rotation is unsupported.")
    return "verified" if incoming_signers else "unverified"


def prepare_assets(args, incoming, folder):
    assets = {}
    for item in incoming["obbs"]:
        assets[item["name"]] = folder / item["name"]
    for index, source in enumerate(args.obb):
        source = Path(source).expanduser().absolute()
        if source.name in assets or not fmt.obb_files([source], incoming["package"]):
            raise ValueError("Duplicate OBB input.")
        copy_path = folder / f"external-{index}.obb"
        snapshot_file(source, copy_path, apk.MAX_ARCHIVE_ENTRY)
        assets[source.name] = copy_path
    if sum(path.stat().st_size for path in assets.values()) > apk.MAX_ARCHIVE_BYTES:
        raise ValueError("OBB inputs exceed the total size limit.")
    return {name: (path, fmt.sha256(path)) for name, path in assets.items()}


def new_assets(directory, assets):
    if directory is None:
        return assets
    fmt.real_dir(directory)
    result = {}
    for name, item in assets.items():
        target = directory / name
        if fmt.exists(target):
            fmt.regular(target)
            if fmt.sha256(target) != item[1]:
                raise Refusal("obb-conflict", f"An existing OBB has different contents: {name}")
        else:
            result[name] = item
    return result


def place_import(root, directory, package_file, metadata, assets, update, selected):
    parent = directory if update else root
    stage = Path(tempfile.mkdtemp(prefix=".import-", dir=parent))
    publication_uncertain = False
    try:
        target = stage / (directory.name + metadata["format"])
        fmt.copy_file(package_file, target)
        if fmt.sha256(target) != metadata["sha256"]:
            raise ValueError("The prepared APK changed before publication.")
        obb = stage if update else stage / "obb"
        if not update:
            obb.mkdir(mode=0o700)
        for name, (source, digest) in assets.items():
            fmt.copy_file(source, obb / name)
            if fmt.sha256(obb / name) != digest:
                raise ValueError(f"The prepared OBB changed before publication: {name}")
        fmt.sync_dir(obb)
        fmt.atomic_json(stage / "config.json", metadata)
        ensure_selected(selected)
        if update:
            try:
                fmt.publish_candidate(stage, directory / fmt.CANDIDATE)
            except fmt.CandidatePublicationUncertain:
                # If the filesystem accepted the exchange but failed to
                # synchronise it, the private stage may hold the old candidate.
                publication_uncertain = True
                raise
        else:
            os.rename(stage, directory)
            fmt.sync_dir(root)
    finally:
        if not publication_uncertain and stage.exists():
            shutil.rmtree(stage)


def ensure_selected(selected):
    root, identity, expected = selected
    saved = library.selected(settings.load())
    if not saved or (saved["path"], saved["id"]) != (str(root), identity):
        raise Refusal("library-changed", "The selected Library changed. Review a fresh dry-run.")
    catalogue.checked_library(root, identity)
    now = root.stat()
    if (now.st_dev, now.st_ino) != expected:
        raise Refusal("library-changed", "The Library mount changed. Review a fresh dry-run.")


def import_package(args, update):
    chosen = selection()
    with tempfile.TemporaryDirectory(prefix="leptron-package-") as temp:
        folder = Path(temp)
        source = Path(args.file).expanduser().absolute()
        file = folder / ("input" + source.suffix.lower())
        snapshot_file(source, file, apk.MAX_ARCHIVE_BYTES)
        info = apk.inspect(file)
        if info["min_sdk_codename"]:
            raise ValueError("An APK targeting a preview Android version cannot be imported.")
        package = info["package"]
        with locked(chosen, package, allow_missing=not update) as root:
            old, active, candidate = current_revision(root, package, update)
            signatures = signer_policy(old, active, candidate, info)
        if info["format"] == ".xapk":
            file, info = apk.normalize_xapk(info, file, folder, apkm=bool(old and old["format"] == ".apkm"))
        all_assets = prepare_assets(args, info, folder)
        original_assets = {name: item[1] for name, item in all_assets.items()}
        with locked(chosen, package, allow_missing=not update) as root:
            directory = root / package
            if (old, active, candidate) != current_revision(root, package, update):
                raise Refusal("plan-changed", "The app changed during preparation. Review a fresh dry-run.")
            assets = new_assets(directory / "obb" if old else None, all_assets)
            if old and info["format"] != old["format"]:
                raise Refusal("format-changed", "Changing between APK and APKM would change the Library app path.")
            if old and info["version_code"] < old["version_code"]:
                raise Refusal("downgrade", "The incoming version is older than the stored Library version.")
            candidate_config = candidate["config"] if candidate else None
            same_version = bool(old and info["version_code"] == old["version_code"] and info["sha256"] != old["sha256"])
            pending = {name: item[1] for name, item in assets.items()}
            unchanged = (old and info["sha256"] == old["sha256"] and not pending or
                         candidate_config and info["sha256"] == candidate_config["sha256"] and
                         pending == candidate_config.get("pending_obb", {}))
            token = plan_digest([chosen, old, candidate, info, original_assets, getattr(args, "name", None), signatures])
        result = {"package": package, "version_code": info["version_code"], "plan": token,
                  "sha256": info["sha256"], "signature_verification": signatures,
                  "signature_verifier": info.get("signature_verifier"), "obbs": pending,
                  "state": "unchanged" if unchanged else "would-stage" if update else "would-install",
                  "replaces_candidate": candidate_config["revision"] if candidate_config and not unchanged else None,
                  "same_version_replacement": same_version}
        if unchanged:
            return result
        if not args.dry_run and signatures == "unverified" and not args.accept_unverified:
            raise Refusal("unverified-signature", "Explicitly accept this unverified package with --accept-unverified.", **result)
        if same_version and not args.dry_run and not args.replace_same_version:
            raise Refusal("same-version", "Use --replace-same-version to authorise different bytes for the same version.", **result)
        if not confirm(args, result, bool(candidate or same_version)):
            return result
        metadata = new_metadata(info, getattr(args, "name", None))
        if update:
            metadata["pending_obb"] = pending
        else:
            metadata.update(origin={"type": "manual"}, shared_folders={"custom": []})
            default = settings.new_apps_runtime()
            if default:
                metadata.update(preferred_runtime=default, standalone_tool=default)
        with locked(chosen, package, write=True, allow_missing=not update) as root:
            directory = root / package
            if (old, active, candidate) != current_revision(root, package, update) or (
                    new_assets(directory / "obb" if old else None, all_assets) != assets):
                raise Refusal("plan-changed", "The app or its assets changed. Review a fresh dry-run.", **result)
            place_import(root, directory, file, metadata, assets, update, chosen)
        return dict(result, state="staged" if update else "stored", revision=metadata["revision"])


def safe_to_switch(directory):
    root, package = directory.parent, directory.name
    if fmt.exists(root / fmt.PROFILES / package) or fmt.exists(directory / ".profiles"):
        raise Refusal("runtime-safety-deferred", "Use a checked Runtime operation for this app's profile or receipts.")


def previous_revision(directory, active):
    previous = directory / fmt.PREVIOUS
    fmt.real_dir(previous)
    config = fmt.check_metadata(fmt.read_json(previous / "config.json"), directory.name, "previous revision")
    path = previous / active.name
    fmt.regular(path)
    if config["format"] != active.suffix or fmt.sha256(path) != config["sha256"]:
        raise ValueError("The previous APK does not match its revision metadata.")
    return config, path


def journal_revision(directory):
    journal = directory / fmt.JOURNAL
    fmt.real_dir(journal)
    config = fmt.check_metadata(fmt.read_json(journal / "config.json"), directory.name, "journal revision")
    old = fmt.check_metadata(fmt.read_json(directory / "config.json"), directory.name, "active revision")
    if old["format"] != config["format"]:
        raise ValueError("Interrupted update changes the Library APK format.")
    name = directory.name + config["format"]
    active, pending = directory / name, journal / name
    fmt.regular(active)
    digest = fmt.sha256(active)
    if fmt.exists(pending):
        fmt.regular(pending)
        if digest != old["sha256"] or fmt.sha256(pending) != config["sha256"]:
            raise ValueError("The interrupted update's APK digests do not match its journal.")
    elif digest != config["sha256"]:
        raise ValueError("The interrupted update lacks its staged APK.")
    obb_root = directory / "obb"
    fmt.real_dir(obb_root)
    pending_obb = config.get("pending_obb", {})
    if not isinstance(pending_obb, dict):
        raise ValueError("Invalid OBB records in the interrupted update.")
    for name, expected in pending_obb.items():
        path = obb_root / name
        if not fmt.exists(path):
            path = journal / name
        # Validate the name before opening any file named by the journal.
        if path.name != name or path.parent not in (obb_root, journal):
            raise ValueError("Invalid OBB path in the interrupted update.")
        fmt.obb_files([path], directory.name)
        if not isinstance(expected, str) or fmt.sha256(path) != expected:
            raise ValueError("An OBB no longer matches its journal digest.")
    return old, config, digest


def app_plan(root, package, action):
    directory = root / package
    if action == "repair":
        if not fmt.exists(directory / fmt.JOURNAL):
            return {"state": "unchanged", "package": package}, None
        revision = journal_revision(directory)
        return {"state": "would-repair", "package": package, "revision": revision[1]["revision"]}, revision
    _, config, active = fmt.load_app(root, package, verify=True)
    staged = fmt.load_candidate(directory, config, verify=True)
    result = {"package": package, "revision": config["revision"]}
    if action == "cancel":
        result["state"] = "would-cancel" if staged else "unchanged"
        result["candidate"] = staged["config"]["revision"] if staged else None
        if staged and any(record["last_operation"] == "applying" and
                          record["attempted_revision"] == result["candidate"]
                          for record in catalogue.installation(directory, None)["records"]):
            raise Refusal("repair-required", "An Android installation attempt was recorded for this candidate.")
        return result, (config, staged)
    if action == "restore":
        previous, path = previous_revision(directory, active)
        result.update(state="would-restore", previous_revision=previous["revision"],
                      retained_candidate=staged["config"]["revision"] if staged else None,
                      candidate_eligible=(staged["config"]["version_code"] >= previous["version_code"]) if staged else None)
        return result, (config, staged, previous, path)
    if staged and not staged["rejected"]:
        raise Refusal("candidate-pending", "Decide what to do with the pending candidate before scheduling reinstall.")
    receipts = catalogue.installation(directory, None)
    scheduled = config["revision"].startswith("reinstall-") and not any(
        receipt["revision"] == config["revision"] for receipt in receipts["records"])
    result["state"] = "unchanged" if scheduled else "would-reinstall"
    return result, (config, staged, receipts)


def apply_app_plan(root, package, action, state):
    directory = root / package
    if action == "cancel":
        fmt.discard_dir(directory, fmt.CANDIDATE)
        return "cancelled"
    if action == "repair":
        safe_to_switch(directory)
        fmt.commit_update(directory)
        return "repaired"
    if action == "restore":
        safe_to_switch(directory)
        previous, saved_apk = state[2:]
        stage = Path(tempfile.mkdtemp(prefix=".restore-", dir=directory))
        try:
            safe = dict(previous, pending_obb={})
            fmt.copy_file(saved_apk, stage / saved_apk.name)
            if fmt.sha256(stage / saved_apk.name) != previous["sha256"]:
                raise ValueError("The previous APK changed during preparation.")
            fmt.atomic_json(stage / "config.json", safe)
            fmt.journal(directory, stage.name)
        finally:
            if stage.exists():
                shutil.rmtree(stage)
        return "restored"
    config = state[0]
    fmt.atomic_json(directory / "config.json", dict(config, revision="reinstall-" + uuid.uuid4().hex))
    return "reinstall-scheduled"


def act_on_app(args, action):
    chosen = selection()
    library_info, package = resolve(args.app)
    if (library_info["path"], library_info["id"]) != (str(chosen[0]), chosen[1]):
        raise Refusal("library-changed", "The selected Library changed during application lookup.")
    with locked(chosen, package) as root:
        result, state = app_plan(root, package, action)
    result["plan"] = plan_digest([chosen, action, result, state_as_json(state)])
    if result["state"] == "unchanged" or not confirm(args, result, action in ("cancel", "restore", "repair")):
        return result
    with locked(chosen, package, write=True) as root:
        current, new_state = app_plan(root, package, action)
        if new_state != state:
            raise Refusal("plan-changed", "The application changed. Review a fresh dry-run.", **result)
        ensure_selected(chosen)
        return dict(result, state=apply_app_plan(root, package, action, new_state))


def state_as_json(state):
    if isinstance(state, Path):
        return str(state)
    if isinstance(state, (tuple, list)):
        return [state_as_json(item) for item in state]
    if isinstance(state, dict):
        return {key: state_as_json(value) for key, value in state.items()}
    return state


def repair(args):
    if args.app:
        return act_on_app(args, "repair")
    chosen = selection()
    with locked(chosen, None) as root:
        pending = [app.name for app in fmt.app_entries(root) if fmt.exists(app / fmt.JOURNAL)]
    plans = []
    for package in pending:
        try:
            with locked(chosen, package) as root:
                item, state = app_plan(root, package, "repair")
            plans.append((item, state))
        except (ValueError, OSError) as exc:
            plans.append(({"package": package, "state": "repair-required", "message": str(exc)}, None))
    result = {"plan": plan_digest([chosen, "repair", plans]), "apps": [item for item, _ in plans]}
    eligible = [(item, state) for item, state in plans if item["state"] == "would-repair"]
    if eligible and confirm(args, result, True):
        for item, state in eligible:
            try:
                with locked(chosen, item["package"], write=True) as root:
                    _, current = app_plan(root, item["package"], "repair")
                    if current != state:
                        raise Refusal("plan-changed", "This transaction changed. Review a fresh dry-run.")
                    ensure_selected(chosen)
                    item["state"] = apply_app_plan(root, item["package"], "repair", current)
            except (ValueError, OSError) as exc:
                item.update(state=getattr(exc, "reason", "repair-required"), message=str(exc))
    return result


def refresh_entry(chosen, package, args):
    with locked(chosen, package) as root:
        _, config, active = fmt.load_app(root, package, verify=True)
        saved = config.get("display_metadata", {"schema_version": 1})
        if not isinstance(saved, dict) or saved.get("schema_version") != 1:
            return {"package": package, "state": "unknown-provenance"}, None
        known = saved.get("name")
        version = saved.get("version_name")
        name_user = isinstance(known, dict) and known.get("source") == "user"
        version_user = isinstance(version, dict) and version.get("source") == "user"
        recorded = catalogue.display_source(config, "name")
        verified_fallback = recorded.get("source") in ("package", "unresolved")
        ambiguous = config["name"] == package and not name_user and not isinstance(known, dict)
        name_missing = not name_user and (verified_fallback or ambiguous and args.adopt_unresolved)
        version_missing = not version_user and not config["version_name"]
        if not (name_missing or version_missing or ambiguous):
            return {"package": package, "state": "unchanged"}, None
        info = apk.inspect(active, args.locale, verify_signatures=False)
        if any(info[key] != config[key] for key in ("package", "version_code", "sha256")):
            raise Refusal("revision-mismatch", "The APK did not establish this Library revision.")
        changes = {}
        if name_missing and info["name_source"] != "package" and info["name"] != config["name"]:
            changes["name"] = info["name"]
        if version_missing and info["version_name"]:
            changes["version_name"] = info["version_name"]
        result = {"package": package, "revision": config["revision"], "state": "would-change" if changes else "unchanged",
                  "changes": {key: {"from": config[key], "to": value} for key, value in changes.items()}}
        if ambiguous and not args.adopt_unresolved and info["name"] != package:
            result["ambiguous_name"] = {"from": config["name"], "to": info["name"]}
            if not changes:
                result["state"] = "ambiguous"
        if not changes:
            return result, None
        evidence = dict(saved)
        for key in changes:
            prior = saved.get(key)
            original = prior if isinstance(prior, dict) else {}
            evidence[key] = dict(original, source=info[key + "_source"] or "unresolved", value=info[key],
                                 apk_sha256=info["sha256"], locale=args.locale, extractor="leptron-apk-info")
        if "launcher_label" not in evidence and info["launcher_label_source"] != "package":
            evidence["launcher_label"] = {"value": info["launcher_label"], "source": info["launcher_label_source"],
                                          "apk_sha256": info["sha256"], "locale": args.locale}
        return result, (config, dict(config, **changes, display_metadata=evidence))


def refresh(args):
    chosen = selection()
    if args.app:
        library_info, package = resolve(args.app)
        if (library_info["path"], library_info["id"]) != (str(chosen[0]), chosen[1]):
            raise Refusal("library-changed", "The selected Library changed during application lookup.")
        packages = [package]
    else:
        with locked(chosen, None) as root:
            packages = [item.name for item in fmt.app_entries(root)]
    plans = []
    for package in packages:
        try:
            plans.append(refresh_entry(chosen, package, args))
        except (ValueError, OSError) as exc:
            reason = "repair-required" if isinstance(exc, fmt.Interrupted) else getattr(exc, "reason", "damaged")
            plans.append(({"package": package, "state": reason, "message": str(exc)}, None))
    result = {"plan": plan_digest([chosen, "refresh", args.locale, plans]), "apps": [item for item, _ in plans]}
    eligible = [(item, state) for item, state in plans if state is not None]
    if eligible and confirm(args, result, True):
        for item, (old, new) in eligible:
            try:
                package = item["package"]
                with locked(chosen, package, write=True) as root:
                    directory, latest, _ = fmt.load_app(root, package, verify=True)
                    if latest != old:
                        raise Refusal("plan-changed", "The stored metadata changed. Review a fresh dry-run.")
                    ensure_selected(chosen)
                    fmt.atomic_json(directory / "config.json", new)
                    item["state"] = "refreshed"
            except (ValueError, OSError) as exc:
                item.update(state=getattr(exc, "reason", "failed"), message=str(exc))
    return result
