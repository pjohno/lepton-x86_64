# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Read the selected Library without starting a Runtime or writing Library state."""

from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from leptron import library, library_format as fmt, settings


class CatalogueError(library.LibraryError):
    def __init__(self, reason, message, **details):
        super().__init__(reason, message)
        self.details = details


@contextmanager
def read_lock(path):
    with ExitStack() as stack:
        try:
            stack.enter_context(fmt.lock(path, exclusive=False))
        except ValueError as exc:
            raise CatalogueError("library-busy", "Another operation is using the Library or app. Try again.") from exc
        yield


def display_source(config, field):
    """Recognise explicit, versioned evidence. Do not infer origins from text."""
    metadata = config.get("display_metadata")
    if not isinstance(metadata, dict) or metadata.get("schema_version") != 1:
        return {"state": "unknown"}
    item = metadata.get(field)
    if not isinstance(item, dict) or not isinstance(item.get("source"), str) or not isinstance(item.get("value"), str):
        return {"state": "unknown"}
    source = item["source"]
    if not (source in {"user", "literal", "base", "package", "unresolved"} or
            source.startswith("split:") and source != "split:"):
        return {"state": "unknown"}
    if field != "launcher_label" and item["value"] != config[field]:
        return {"state": "stale"}
    if source == "user" and field == "launcher_label":
        return {"state": "unknown"}
    if source != "user" and item.get("apk_sha256", metadata.get("apk_sha256")) != config["sha256"]:
        return {"state": "stale"}
    locale = item.get("locale", metadata.get("locale"))
    return {"state": "recorded", "source": source, "value": item["value"],
            "locale": locale if isinstance(locale, str) else None}


def revision(config, apk, verify):
    evidence = config.get("signature_evidence")
    verifier = (evidence.get("verifier") if isinstance(evidence, dict) and evidence.get("schema_version") == 1
                and evidence.get("apk_sha256") == config["sha256"] and config["signers"] else None)
    return {"revision": config["revision"], "format": config["format"], "sha256": config["sha256"],
            "file": str(apk), "version_name": config["version_name"], "version_code": config["version_code"],
            "byte_check": "matched" if verify else "not-checked",
            "host_signature": "recorded-verified" if config["signers"] else "unverified", "signature_verifier": verifier}


def receipt_record(receipt, stored):
    profile = receipt.get("profile")
    installed = receipt.get("installed_revision")
    version = receipt.get("installed_version")
    if (not isinstance(profile, str) or not Path(profile).is_absolute() or
            (installed is None) != (version is None) or
            installed is not None and (not isinstance(installed, str) or not installed or
                                       type(version) is not int or not fmt.LONG_MIN <= version <= fmt.LONG_MAX)):
        raise ValueError("Invalid App Profile receipt.")
    timestamp = receipt.get("time")
    state = receipt.get("state")
    attempted = receipt.get("attempted_revision")
    attempted_version = receipt.get("attempted_version")
    freshness = "unknown"
    if installed and stored is not None:
        if installed != stored["revision"]:
            freshness = "different-revision"
        elif version == stored["version_code"]:
            freshness = "matches-stored-revision"
        else:
            freshness = "inconsistent"
    return {"profile": profile, "revision": installed, "version_code": version,
            "recorded_at": timestamp if type(timestamp) is int and timestamp >= 0 else None,
            "last_operation": state if isinstance(state, str) else None,
            "attempted_revision": attempted if isinstance(attempted, str) and attempted else None,
            "attempted_version": attempted_version if type(attempted_version) is int else None,
            "freshness": freshness}


def installation(directory, stored):
    index = directory / ".profiles"
    records, issues = [], []
    try:
        if fmt.exists(index):
            fmt.real_dir(index)
            for file in sorted(index.glob("*.json")):
                try:
                    records.append(receipt_record(fmt.read_json(file), stored))
                except (ValueError, OSError) as exc:
                    issues.append({"file": file.name, "message": str(exc)})
    except (ValueError, OSError) as exc:
        issues.append({"file": index.name, "message": str(exc)})
    installed = [record for record in records if record["revision"]]
    state = "recorded" if installed else "unknown"
    return {"state": state, "records": records, "issues": issues}


def read_entry(root, directory, verify):
    entry = {"package": directory.name, "state": "ready", "name": None, "stored": None,
             "display_metadata": None, "candidate": {"state": "unknown"},
             "android_installation": {"state": "unknown", "records": [], "issues": []}}
    try:
        with read_lock(directory):
            try:
                _, config, apk = fmt.load_app(root, directory.name, verify=verify)
                entry["name"] = config["name"]
                entry["stored"] = revision(config, apk, verify)
                entry["display_metadata"] = {key: display_source(config, key)
                                             for key in ("name", "version_name", "launcher_label")}
            except fmt.Interrupted:
                entry.update(state="repair-required", message="A Library file transaction is interrupted.")
            except (OSError, ValueError) as exc:
                entry.update(state="damaged", message=str(exc))
            if entry["state"] == "ready":
                try:
                    staged = fmt.load_candidate(directory, config, verify=verify)
                    if staged:
                        rejected = staged["rejected"]
                        if rejected is not None and rejected.get("revision") != staged["config"]["revision"]:
                            raise ValueError("The rejection record refers to a different staged revision.")
                        entry["candidate"] = {"state": "rejected" if rejected is not None else "pending",
                                              **revision(staged["config"], staged["apk"], verify)}
                    else:
                        entry["candidate"] = {"state": "none"}
                except (OSError, ValueError) as exc:
                    entry["candidate"] = {"state": "damaged", "message": str(exc)}
            entry["android_installation"] = installation(directory, entry["stored"])
    except CatalogueError as exc:
        entry.update(state="busy", message=str(exc))
    except OSError as exc:
        entry.update(state="damaged", message=str(exc))
    return entry


def checked_library(path, identity):
    current = library.probe(path, "selected", identity)
    if current["state"] != "ready":
        messages = {"disconnected": "Reconnect the selected Android Library.",
                    "replaced": "A different Android Library is at the selected path. Reconnect the original."}
        raise CatalogueError("library-" + current["state"],
                             current.get("message") or messages.get(current["state"], "The Library cannot be read."),
                             library=current)
    return current


def read(app=None, verify=False):
    selection = library.selected(settings.load())
    if selection is None:
        raise CatalogueError("library-unconfigured", "Select an Android Library with 'leptron library use PATH'.")
    root, identity = Path(selection["path"]), selection["id"]
    current = checked_library(root, identity)
    initial = root.stat()
    with read_lock(root):
        checked_library(root, identity)
        entries = fmt.app_entries(root)
        match = next((directory for directory in entries if directory.name == app), None)
        if match is not None:
            result = read_entry(root, match, verify)
        elif app is None:
            result = [read_entry(root, directory, verify) for directory in entries]
        else:
            observed = [read_entry(root, directory, False) for directory in entries]
            matches = [entry for entry in observed if entry["name"] == app]
            if len(matches) > 1:
                packages = [entry["package"] for entry in matches]
                raise CatalogueError("ambiguous-app", "Use one of these package IDs: " + ", ".join(packages),
                                     packages=packages)
            if any(entry["name"] is None for entry in observed):
                raise CatalogueError("app-lookup-incomplete",
                                     "Some application names are unavailable. Use the package ID from 'leptron list'.")
            if not matches:
                raise CatalogueError("unknown-app", "No matching readable app was found. Try its package ID or 'leptron list'.")
            result = read_entry(root, root / matches[0]["package"], verify)
            if result["state"] == "ready" and result["name"] != app:
                raise CatalogueError("app-changed", "The app name changed during lookup. Try again using the package ID.")
        checked_library(root, identity)
        latest = root.stat()
        if (initial.st_dev, initial.st_ino) != (latest.st_dev, latest.st_ino):
            raise CatalogueError("library-changed", "The selected Library directory changed during inspection. Try again.",
                                 library=current)
    return {"library": current, "app" if app is not None else "apps": result}


def safe_text(value):
    return "".join(char if char.isprintable() else " " for char in str(value))


def recorded_time(value):
    try:
        return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError, OSError):
        return "time unknown"


def describe(entry, detailed=False):
    package = entry["package"]
    name = entry["name"]
    heading = "{} ({})".format(safe_text(name), package) if name and name != package else package
    stored = entry["stored"]
    if stored:
        heading += " — Library version {} (code {})".format(safe_text(stored["version_name"] or "unknown"),
                                                            stored["version_code"])
    else:
        heading += " — " + entry["state"]
    lines = [heading]
    candidate = entry["candidate"]
    if candidate["state"] in {"pending", "rejected"}:
        lines.append("  Candidate {}: version {} (code {})".format(
            candidate["state"], safe_text(candidate["version_name"] or "unknown"), candidate["version_code"]))
    elif candidate["state"] == "damaged":
        lines.append("  Candidate metadata is damaged.")
    android = entry["android_installation"]
    if android["state"] == "recorded":
        matching = sum(receipt["freshness"] == "matches-stored-revision" for receipt in android["records"])
        recorded = sum(receipt["revision"] is not None for receipt in android["records"])
        lines.append("  Android installation recorded. {} of {} recorded revisions match the Library. "
                     "Live state unknown.".format(matching, recorded))
    else:
        lines.append("  Android installation unknown. No usable installation receipt.")
    if detailed:
        if stored:
            lines.append("  Stored revision {}. APK bytes {}.".format(
                safe_text(stored["revision"]), "match the Library digest" if stored["byte_check"] == "matched"
                else "were not checked"))
            verifier = stored["signature_verifier"]
            if isinstance(verifier, dict) and verifier.get("tool") == "apksigner":
                lines.append("  Host signer check: apksigner {}, {}.".format(
                    safe_text(verifier.get("version") or "version unknown"), safe_text(verifier.get("scope") or "scope unknown")))
            sources = entry["display_metadata"]
            for label, key in (("Application name", "name"), ("Version name", "version_name"),
                               ("Launcher label", "launcher_label")):
                source = sources[key]
                if source["state"] == "recorded":
                    lines.append("  {} source: {} ({})".format(label, safe_text(source["source"]),
                                                               safe_text(source["value"])))
                else:
                    lines.append("  {} provenance: {}.".format(label, source["state"]))
        if candidate["state"] in {"pending", "rejected"}:
            lines.append("  Candidate revision {}.".format(safe_text(candidate["revision"])))
        for receipt in android["records"]:
            lines.append("  App Profile {}. Last recorded revision {}, code {}, {}. Freshness: {}.".format(
                safe_text(receipt["profile"]), safe_text(receipt["revision"] or "unknown"),
                receipt["version_code"] if receipt["version_code"] is not None else "unknown",
                recorded_time(receipt["recorded_at"]), receipt["freshness"]))
        if android["issues"]:
            lines.append("  Some App Profile receipts could not be read.")
        if entry.get("message"):
            lines.append("  " + safe_text(entry["message"]))
        if candidate.get("message"):
            lines.append("  " + safe_text(candidate["message"]))
    return "\n".join(lines)
