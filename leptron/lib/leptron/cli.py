# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""The leptron command line.

Exit codes follow the lepton-runtime convention: 0 done, 1 error, 2 usage,
3 refused. With --json a command prints exactly one JSON object. A refusal
or error also carries `title`, `message`, `data` and `actions` (see
docs/cli.md); programs act on `status` and `reason`, never on the text.
"""
import argparse
import json
import os
import sys

import leptron
from leptron import discovery, paths, releases, runtime, runtime_install, settings

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_REFUSED = 0, 1, 2, 3

DESCRIPTION = """\
Leptron manages Android apps for Lepton Runtimes.

This is a development build. It manages Lepton Runtimes, selects Android
Libraries and inspects Android packages."""

INTERFACE_TEXT = "Lepton Runtime interface " + ", ".join(str(m) for m in leptron.INTERFACE_MAJORS)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        sys.stderr.write("leptron: {}\n".format(message))
        sys.exit(EXIT_USAGE)


def emit(result, as_json, text=None):
    """Print RESULT as one JSON object, or TEXT (default: the message)."""
    if as_json:
        sys.stdout.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    else:
        sys.stdout.write((text if text is not None else result.get("message", "")) + "\n")


def version_result():
    return {
        "status": "ok",
        "product": "leptron",
        "version": leptron.__version__,
        "interface_majors": list(leptron.INTERFACE_MAJORS),
        "python": "{}.{}.{}".format(*sys.version_info[:3]),
    }


def version_text(result):
    return "Leptron {} ({})".format(result["version"], INTERFACE_TEXT)


def add_json(parser):
    # Also accepted after the command; SUPPRESS keeps a --json given before it.
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                        help="print the result as one JSON object")


# ---------------------------------------------------------------- failures

def action(text, command=None):
    return {"text": text, "command": command}


# What a person can do next, by reason. Commands appear only once they exist.
NEXT_STEPS = {
    "not-found": [action("Give the folder of an installed Lepton Runtime: the one that holds lepton-runtime.")],
    "not-a-folder": [action("Give the folder of an installed Lepton Runtime: the one that holds lepton-runtime.")],
    "no-interface": [action("Leptron manages only Lepton Runtimes with the management interface. "
                            "An older Runtime still works in Steam as before.")],
    "entry-not-regular": [action("Reinstall this Lepton Runtime from its release.")],
    "entry-not-executable": [action("Reinstall this Lepton Runtime from its release.")],
    "unsupported-interface": [action("Use a Leptron version that supports this Runtime's interface.")],
    "unsupported-capability": [action("This Lepton Runtime is too old for this command. "
                                      "Install a newer Lepton Runtime.")],
    "timeout": [action("Try again with a longer time limit.", "--timeout SECONDS")],
    "busy": [action("Wait until the Runtime's other operation has finished, then try again.")],
    "modified": [action("Nothing was changed. Reinstall this Lepton Runtime to restore its files.")],
    "ambiguous": [action("Name the Runtime by its folder.", "leptron runtime list")],
    "untrusted": [action("Leptron runs a Runtime it finds only when its files are yours alone. If you trust "
                         "the folder, name it directly.", "leptron runtime info FOLDER")],
    "half-installed": [action("Run the Runtime's installer again, or remove the leftover folder.")],
    "registration-target-missing": [action("Remove the Steam registration, or reinstall the Runtime.")],
    "not-a-runtime": [action("Remove the Steam registration if you no longer need it.")],
    "previous-copy": [action("Keep it while its saved app profiles are needed; Leptron never removes it.")],
    "unsigned": [action("Install it only if you trust where it came from: repeat with --accept-unsigned.",
                        "--accept-unsigned")],
    "confirm-reinstall": [action("Repeat with --yes to reinstall it.", "--yes")],
    "already-installed": [action("Check it; reinstall it only if the check finds damage.",
                                 "leptron runtime check VERSION")],
    "different-runtime": [action("Install the bundle beside the existing Lepton Runtime, without --reinstall.")],
    "reinstall-target": [action("See the Lepton Runtimes Leptron found.", "leptron runtime list --all")],
    "signature-invalid": [action("Do not install this bundle. Get it again from the Lepton project's releases.")],
    "no-release-key": [action("Reinstall Leptron from its release.")],
    "manifest": [action("Do not install this bundle. Get it again from the Lepton project's releases.")],
    "checksum": [action("Try again; a damaged download is never used.", "leptron runtime install VERSION")],
    "incomplete": [action("Try again; a partial download is never used.", "leptron runtime install VERSION")],
    "address": [action("Do not install this release; report it to the Lepton project.")],
    "unknown-release": [action("See the published releases.", "leptron runtime available")],
    "nothing-installed": [action("See the published releases.", "leptron runtime available")],
    "steam-unavailable": [action("Install into Lepton's standalone folder instead.", "--standalone")],
    "space": [action("Free some space, then try again.")],
    "settings": [action("Repair or remove Leptron's settings file.")],
    "installer-host-check": [action("Fix what the bundle's installer reported, then try again.")],
}
NEXT_STEPS["network"] = [action("Check the internet connection, then try again.", "leptron runtime available")]
NEXT_STEPS["unknown-runtime"] = [action("See the Lepton Runtimes Leptron found.", "leptron runtime list --all")]

TITLES = {
    "info": "Leptron could not read this Lepton Runtime",
    "check": "Leptron could not check this Lepton Runtime",
    "available": "Leptron could not list Lepton Runtime releases",
    "install": "The Lepton Runtime was not installed",
    "update": "The Lepton Runtime was not updated",
    "use": "The Lepton Runtime for new apps was not changed",
}

CHECK_REFUSED_TITLES = {
    "modified": "This Lepton Runtime is not as it was installed",
}


def failure(command, result):
    """Add title, data and actions to a refusal or error outcome."""
    title = TITLES.get(command, "Leptron could not complete the " + command + " operation")
    if command == "check" and result.get("source") == "runtime":
        title = CHECK_REFUSED_TITLES.get(result.get("reason"), title)
    data = {"runtime": result.get("tool")}
    details = result.get("result")
    if isinstance(details, dict):
        data.update({key: value for key, value in details.items() if key not in ("status", "reason", "message")})
    result = dict(result, title=title, data=data, actions=NEXT_STEPS.get(result.get("reason"), []))
    if not result.get("message"):
        result["message"] = title + "."
    return result


def failure_text(result):
    lines = [result["title"], result["message"]]
    for step in result["actions"]:
        lines.append("Next: " + step["text"] + (" ({})".format(step["command"]) if step["command"] else ""))
    return "\n".join(lines)


# ---------------------------------------------------------------- commands

def cmd_status(args):
    from leptron import status
    result = status.collect()
    emit(result, args.json, status.text(result))
    return EXIT_OK


def cmd_version(args):
    result = version_result()
    emit(result, args.json, version_text(result))
    return EXIT_OK


def android_text(android):
    release = android.get("release")
    api = android.get("sdk")
    parts = ["Android {}".format(release) if release else "Android"]
    if api is not None:
        parts.append("(API {})".format(api))
    if android.get("security_patch"):
        parts.append("security patch {}".format(android["security_patch"]))
    return " ".join(parts)


def translator_text(data):
    info = data.get("translator_info")
    if isinstance(info, dict) and info.get("name"):
        if info.get("version"):
            return "{} {}".format(info["name"], info["version"])
        if isinstance(info.get("revision"), str) and info["revision"]:
            return "{} (source {})".format(info["name"], info["revision"][:12])
        return str(info["name"])
    if "translator_info" in data and data.get("translator_info") is None and data.get("translator") in (None, "none"):
        return "none"
    return str(data.get("translator") or "not recorded")


def info_text(result, verbose=False):
    data = result["result"]
    interface = data.get("interface", {})
    android = data.get("android") if isinstance(data.get("android"), dict) else {}
    lines = [
        "{}".format(data.get("display_name") or data.get("tool_id")),
        "  Lepton Runtime:    {}".format(data.get("version")),
        "  Android System:    {}".format(android_text(android)),
        "  ARM64 Translator:  {}".format(translator_text(data)),
        "  Steam:             {}".format("registered" if data.get("steam_registered") else "not registered here"),
        "  Interface:         {}.{}".format(interface.get("major"), interface.get("minor")),
    ]
    if verbose:
        lines += [
            "  Steam tool ID:     {}".format(data.get("tool_id")),
            "  Folder:            {}".format(data.get("root") or result["tool"]),
            "  Android image:     {}".format(data.get("image_id")),
            "  Android Base:      {}".format(data.get("base_id")),
            "  Capabilities:      {}".format(", ".join(data.get("capabilities", []))),
        ]
    return "\n".join(lines)


def place_text(entry):
    text = discovery.PLACE_TEXT[entry["place"]]
    if entry["place"] in ("standalone", "extra"):
        text += ", registered with Steam" if entry["steam_registered"] else ", not registered with Steam"
    return text


def found_info_text(entry, verbose=False):
    """info for a Runtime Leptron found: its description and where it is."""
    if entry["state"] == "ready":
        text = info_text({"result": entry["describe"], "tool": entry["root"]}, verbose)
        lines = text.split("\n")
        lines.insert(4, "  Place:             {}".format(place_text(entry)))
        lines = [line for line in lines if not line.startswith("  Steam:  ")]
        return "\n".join(lines)
    lines = [
        "{}".format(entry["display_name"] or entry["tool_id"] or entry["path"]),
        "  Lepton Runtime:    {}".format(entry["version"] or "unknown"),
        "  Place:             {}".format(place_text(entry)),
        "  State:             {}".format(entry["message"]),
    ]
    if verbose:
        lines += ["  Steam tool ID:     {}".format(entry["tool_id"]), "  Folder:            {}".format(entry["path"])]
    return "\n".join(lines)


def runtime_exit(result):
    if result["status"] in ("ok", "new"):
        return EXIT_OK
    if result["status"] in ("refused", "busy", "confirmation-required"):
        return EXIT_REFUSED
    return EXIT_ERROR


def refusal(wanted, reason, message, **data):
    result = runtime.outcome(wanted, "refused", reason, message)
    result["result"] = data
    return result


def find(wanted):
    """(entry or None, refusal or None) for R by version, name or tool ID."""
    found = discovery.discover()
    entry, problem = discovery.choose(wanted, found)
    if problem:
        reason = "unknown-runtime" if problem["reason"] == "not-found" else problem["reason"]
        return None, refusal(wanted, reason, problem["message"], candidates=problem["candidates"])
    return entry, None


def cmd_runtime(args):
    if args.runtime_command == "remove":
        return cmd_application(args)
    if args.runtime_command == "list":
        return cmd_runtime_list(args)
    if args.runtime_command == "available":
        return cmd_runtime_available(args)
    if args.runtime_command == "install":
        return cmd_runtime_install(args)
    if args.runtime_command == "update":
        return cmd_runtime_update(args)
    if args.runtime_command == "use":
        return cmd_runtime_use(args)
    wanted = args.runtime
    entry = None
    if not discovery.looks_like_path(wanted):
        entry, problem = find(wanted)
        if problem:
            return finish(args, problem, None)
    if args.runtime_command == "info":
        if entry is None:
            result = runtime.describe(wanted, timeout=args.timeout or runtime.DESCRIBE_TIMEOUT)
            text = info_text(result, args.verbose) if result["status"] == "ok" else None
        elif entry["state"] in ("ready", "older"):
            result = runtime.outcome(entry["root"], "ok", source="leptron", result=entry["describe"])
            result["runtime"] = entry
            text = found_info_text(entry, args.verbose)
        else:
            result = refusal(entry["path"], entry["reason"], entry["message"], runtime_entry=entry)
            text = None
        if result["status"] == "ok":
            from leptron import application, catalogue
            try:
                result["dependencies"] = application.dependencies(result["tool"], result["result"])
            except (application.RuntimeFailure, catalogue.CatalogueError, ValueError, OSError) as exc:
                result["dependencies"] = {"state": "unknown", "message": str(exc)}
            if text and "blockers" in result["dependencies"]:
                text += "\n" + "\n".join(result["dependencies"]["blockers"])
    else:
        if entry is not None and entry["state"] != "ready":
            reason = "no-interface" if entry["state"] == "older" else entry["reason"]
            result = refusal(entry["path"], reason, entry["message"], runtime_entry=entry)
        else:
            result = runtime.verify(entry["root"] if entry else wanted,
                                    timeout=args.timeout or runtime.VERIFY_TIMEOUT)
        text = "This Lepton Runtime is complete and unchanged." if result["status"] == "ok" else None
    return finish(args, result, text)


def finish(args, result, text):
    code = runtime_exit(result)
    if code != EXIT_OK:
        result = failure(getattr(args, "runtime_command", args.command), result)
        if not args.json:
            sys.stderr.write("leptron: " + failure_text(result) + "\n")
            return code
    emit(result, args.json, text)
    return code


def table(rows):
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return ["   ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip() for row in rows]


def android_short(android):
    android = android if isinstance(android, dict) else {}
    return android_text({key: android.get(key) for key in ("release", "sdk")})


def list_text(found, show_all):
    shown = [e for e in found["runtimes"] if show_all or e["state"] in ("ready", "unread")]
    hidden = len(found["runtimes"]) - len(shown)
    lines = []
    if shown:
        rows = [("Lepton Runtime", "Android System", "ARM64 Translator", "Place")]
        for entry in shown:
            place = discovery.PLACE_TEXT[entry["place"]]
            if entry["state"] == "older":
                place += " (older: no management interface)"
            elif entry["state"] == "attention":
                place += " (needs attention)"
            if entry["duplicate"]:
                place += " (duplicate)"
            ready = entry["state"] == "ready"
            rows.append((str(entry["version"] or entry["tool_id"] or os.path.basename(entry["path"])),
                         android_short(entry["android"]) if ready else "-",
                         translator_text(entry) if ready else "-", place))
        lines += table(rows)
    else:
        lines.append("No Lepton Runtime was found." if not found["runtimes"] else
                     "No usable Lepton Runtime was found.")
    older_place = [e for e in shown if e["state"] == "ready" and e["place"] == "external"]
    if older_place:
        lines += ["", "{} in an older location. It works, but Leptron installs new Lepton Runtimes in the "
                  "standard place. 'leptron runtime info VERSION' shows the details.".format(
                      "1 Lepton Runtime is" if len(older_place) == 1 else
                      "{} Lepton Runtimes are".format(len(older_place)))]
    attention = [e for e in shown if e["state"] == "attention"]
    if attention:
        lines.append("")
        for entry in attention:
            lines.append("Needs attention: {}: {}".format(entry["path"], entry["message"]))
    for note in found["notes"]:
        lines += ["", "Note: " + note["message"]]
    if hidden:
        lines += ["", "{} more (older, or needing attention): leptron runtime list --all".format(hidden)]
    if not found["runtimes"]:
        lines += ["", "Leptron looks in {} and in Steam's compatibility tools folder.".format(
            paths.lepton_tools_dir())]
    return "\n".join(lines)


def cmd_runtime_list(args):
    found = discovery.discover()
    if args.app:
        from leptron import application, catalogue
        try:
            chosen, package, config, _ = application.app_config(args.app)
        except (catalogue.CatalogueError, OSError, ValueError) as exc:
            return local_failure(args, "Library operation refused", getattr(exc, "reason", "library-app"), exc)
        for row in found["runtimes"]:
            if row["state"] != "ready":
                continue
            checked = runtime.call(row["root"], ["check", "--library", chosen[0], "--package", package,
                                                  "--profile", chosen[0] / "compatdata" / package], 90)
            row["app_profile"] = {"status": checked["status"], "reason": checked["reason"],
                                  "message": checked["message"]}
        found["application"] = {"package": package, "preferred_runtime": application.preference(config)}
    result = dict(found, status="ok")
    emit(result, args.json, None if args.app else list_text(found, args.all))
    return EXIT_OK


def installed_versions():
    """Versions of the Lepton Runtimes Leptron finds, from its cache when it can."""
    found = set()
    for entry in discovery.discover()["runtimes"]:
        version = releases.parse_version(entry.get("version"))
        if version is not None:
            found.add(version)
    return found


def available_text(result):
    shown = result["releases"]
    if not shown:
        return "No Lepton Runtime release is published yet."
    rows = [("Lepton Runtime", "Published", "")]
    for item in shown:
        notes = [note for note, wanted in (("prerelease", item["prerelease"]), ("signed", item["signed"]),
                                           ("installed", item["installed"])) if wanted]
        rows.append((item["version"].lstrip("v"), item["published"] or "?", ", ".join(notes)))
    lines = table(rows)
    if result["prerelease_period"]:
        lines += ["", "No stable release is published yet, so prereleases are shown."]
    elif result["hidden_prereleases"]:
        lines += ["", "{} prerelease{} not shown: leptron runtime available --prereleases".format(
            result["hidden_prereleases"], "" if result["hidden_prereleases"] == 1 else "s")]
    return "\n".join(lines)


def cmd_runtime_available(args, transport=None):
    try:
        found, skipped = releases.fetch(transport)
    except releases.ReleaseError as exc:
        result = runtime.outcome(releases.REPOSITORY, "error", exc.reason, exc.message)
        return finish(args, result, None)
    installed = installed_versions()
    shown = releases.offered(found, args.prereleases)
    items = [dict(r.as_dict(), installed=r.version in installed) for r in shown]
    result = {
        "status": "ok", "repository": releases.REPOSITORY, "releases": items,
        "prerelease_period": not any(not r.prerelease for r in found),
        "hidden_prereleases": len(found) - len(shown),
        "skipped": [{"version": tag, "reason": reason} for tag, reason in skipped],
    }
    emit(result, args.json, available_text(result))
    return EXIT_OK


def confirmer(args):
    """Asks on the terminal; None when nobody can answer (--json, no terminal)."""
    if args.json or not sys.stdin.isatty():
        return None

    def confirm(question):
        sys.stderr.write(question + " [y/N] ")
        sys.stderr.flush()
        answer = sys.stdin.readline().strip().casefold()
        return answer in ("y", "yes")
    return confirm


def size_text(size):
    return "{:.0f} MB".format(size / 1e6) if size else "unknown size"


def plan_text(plan):
    lines = []
    release = plan.get("release")
    if release:
        lines.append("Lepton Runtime {} (published {}, {}{})".format(
            release["version"].lstrip("v"), release["published"] or "?", size_text(release["size"]),
            ", signed" if release["signed"] else ", not signed"))
        lines.append("  Download: to {}".format(plan["download"]))
    else:
        lines.append("Lepton Runtime bundle {}".format(plan.get("file")))
    lines.append("  Install into: {}".format(plan["place"]))
    if plan.get("reinstall"):
        lines.append("  Replaces: the installed copy of the same Lepton Runtime (confirmed before anything changes)")
    return "\n".join(lines)


def installed_text(result, beside=None):
    if result.get("dry_run"):
        return plan_text(result["plan"]) + "\nNothing was downloaded or changed (--dry-run)."
    status = result["installed"]
    entry = result.get("runtime") or {}
    version = str(entry.get("version") or status.get("bundle_id") or status.get("tool_id") or "").lstrip("v")
    lines = ["Lepton Runtime {} is {} in {}.".format(
        version, "reinstalled" if result["plan"].get("reinstall") else "installed",
        runtime_install.place_text(status.get("layout")))]
    lines.append("  Folder: {}".format(status.get("root")))
    check = result.get("check")
    if check:
        lines.append("  Check:  {}".format("complete and unchanged" if check["status"] == "ok" else
                                           "{} ({})".format(check["message"], check["reason"])))
    if status.get("registration"):
        lines.append("In Steam it appears under Properties > Compatibility after Steam restarts.")
    if beside:
        lines.append("Apps using Lepton Runtime {} keep it until you choose otherwise.".format(beside))
    lines.append("The Lepton Runtime for new apps is unchanged.")
    return "\n".join(lines)


def install_finish(args, run, beside=None):
    try:
        result = run()
    except runtime_install.Stop as stop:
        return finish(args, stop.outcome, None)
    except settings.SettingsError as exc:
        return finish(args, runtime.outcome("", "refused", "settings", str(exc)), None)
    if beside:
        result["beside"] = beside
    return finish(args, result, installed_text(result, beside))


def cmd_runtime_install(args):
    return install_finish(args, lambda: runtime_install.install(
        args.source, choice=args.place, reinstall=args.reinstall, yes=args.yes,
        accept_unsigned=args.accept_unsigned, dry_run=args.dry_run, confirm=confirmer(args)))


def cmd_runtime_update(args):
    try:
        entry, release = runtime_install.update_plan(args.runtime)
    except runtime_install.Stop as stop:
        return finish(args, stop.outcome, None)
    current = str(entry["version"]).lstrip("v")
    if release is None:
        result = {"status": "ok", "source": "leptron", "runtime": entry, "up_to_date": True,
                  "message": "Lepton Runtime {} is the newest published release.".format(current)}
        emit(result, args.json, result["message"])
        return EXIT_OK
    return install_finish(args, lambda: runtime_install.install(
        release.tag, choice=args.place, yes=args.yes, accept_unsigned=args.accept_unsigned,
        dry_run=args.dry_run, confirm=confirmer(args)), beside=current)


def cmd_runtime_use(args):
    if args.app:
        return cmd_application(args)
    try:
        if args.runtime is None and not args.default:
            chosen = settings.new_apps_runtime()
            result = {"status": "ok", "source": "leptron", "new_apps_runtime": chosen}
            text = ("New apps use Lepton Runtime {} ({}).".format(str(chosen.get("version")).lstrip("v"),
                                                                  chosen.get("path"))
                    if chosen else "New apps: Leptron asks which Lepton Runtime to use each time.")
            emit(result, args.json, text)
            return EXIT_OK
        if not args.new_apps:
            sys.stderr.write("leptron: say what the choice is for: --new-apps (choosing for one app comes "
                             "later)\n")
            return EXIT_USAGE
        if args.default and args.runtime is not None:
            sys.stderr.write("leptron: give either a Lepton Runtime or --default, not both\n")
            return EXIT_USAGE
        if args.default:
            settings.set_new_apps_runtime(None)
            result = {"status": "ok", "source": "leptron", "new_apps_runtime": None}
            emit(result, args.json, "New apps: Leptron will ask which Lepton Runtime to use each time.")
            return EXIT_OK
        if discovery.looks_like_path(args.runtime):
            wanted = os.path.realpath(os.path.expanduser(args.runtime))
            found = discovery.discover()
            entry = next((e for e in found["runtimes"] if e["root"] == wanted), None)
            if entry is None:
                return finish(args, refusal(args.runtime, "unknown-runtime",
                                            "No Lepton Runtime Leptron finds is in {}.".format(wanted)), None)
        else:
            entry, problem = find(args.runtime)
            if problem:
                return finish(args, problem, None)
        if entry["state"] != "ready":
            reason = "no-interface" if entry["state"] == "older" else entry["reason"] or "attention"
            return finish(args, refusal(entry["path"], reason, "Only a usable Lepton Runtime with the management "
                                        "interface can be chosen for new apps. " + (entry["message"] or ""),
                                        runtime_entry=entry), None)
        chosen = settings.set_new_apps_runtime(entry)
    except settings.SettingsError as exc:
        return finish(args, runtime.outcome(args.runtime or "", "refused", "settings", str(exc)), None)
    result = {"status": "ok", "source": "leptron", "new_apps_runtime": chosen}
    emit(result, args.json, "New apps will use Lepton Runtime {}. Apps you already have keep theirs.".format(
        str(chosen["version"]).lstrip("v")))
    return EXIT_OK


def local_failure(args, title, reason, exc, *, error=False, data=None):
    result = {"status": "error" if error else "refused", "source": "leptron", "reason": reason,
              "title": title, "message": str(exc), "data": data or {}, "actions": []}
    if args.json:
        emit(result, True)
    else:
        sys.stderr.write("leptron: " + failure_text(result) + "\n")
    return EXIT_ERROR if error else EXIT_REFUSED


def cmd_library(args):
    from leptron import library, settings
    verb = args.library_command
    try:
        if verb == "create":
            result = library.create(args.path)
        elif verb == "use":
            result = library.use(args.path)
        elif verb == "disconnect":
            result = library.disconnect()
        else:
            result = library.describe()
    except library.LibraryError as exc:
        return local_failure(args, "Android Library operation refused", exc.reason, exc)
    except settings.SettingsError as exc:
        return local_failure(args, "Android Library settings could not be read", "settings", exc)
    except (OSError, ValueError, RuntimeError) as exc:
        return local_failure(args, "Android Library operation failed", "library-io", exc, error=True)
    current = result["library"]
    lines = []
    if verb == "disconnect":
        lines.append("Disconnected Leptron's Library selection. Library files are kept.")
    elif current:
        lines.append("Android Library: {} ({})".format(current["path"], current["state"]))
        if current["state"] == "disconnected":
            lines.append("Reconnect the storage containing the selected Android Library.")
        elif current["state"] == "replaced":
            lines.append("A different Library is at the selected path. Reconnect the original or choose the new Library explicitly.")
        elif current.get("message"):
            lines.append(current["message"])
    else:
        lines.append("No Android Library selected.")
    for entry in result["candidates"]:
        if entry != current:
            lines.append("Found {} ({})".format(entry["path"], entry["state"]))
    if result["duplicate_ids"]:
        lines.append("Multiple locations have the same Library identity. Check the paths before selecting one.")
    retained = result["retained_data_registry"]
    if retained["state"] == "present":
        lines.append("Found {} retained-data record file(s) in {}.".format(retained["record_files"], retained["path"]))
    elif retained["state"] == "unreadable":
        lines.append("The retained-data registry cannot be read at {}.".format(retained["path"]))
    emit(dict(result, status="ok", source="leptron"), args.json, "\n".join(lines))
    return EXIT_OK


def cmd_inspect(args):
    from leptron import apk
    try:
        data = apk.inspect(args.file, args.locale)
    except apk.ExtractorUnavailable as exc:
        return local_failure(args, "APK metadata reader unavailable", "apk-extractor", exc, error=True)
    except apk.SignatureVerificationError as exc:
        return local_failure(args, "Package signature verification failed", "signature-failed", exc,
                             data={"signature_verification": "failed"})
    except (ValueError, OSError) as exc:
        return local_failure(args, "Package inspection refused", "invalid-package", exc)
    description = "{} ({})\nVersion {} (code {})\n{} APK(s), {} OBB file(s)".format(
        data["name"], data["package"], data["version_name"] or "unspecified",
        data["version_code"], len(data["apks"]), len(data["obbs"]))
    if data["signature_verification"] == "unverified":
        description += "\nHost signature verification was unavailable."
    emit({"status": "ok", "source": "leptron", "data": data}, args.json, description)
    return EXIT_OK


def cmd_catalogue(args):
    from leptron import catalogue, library, settings
    app = getattr(args, "app", None)
    detailed = app is not None or args.long
    try:
        result = catalogue.read(app, verify=detailed)
    except catalogue.CatalogueError as exc:
        return local_failure(args, "Android Library catalogue unavailable", exc.reason, exc, data=exc.details)
    except (library.LibraryError, settings.SettingsError) as exc:
        return local_failure(args, "Android Library settings could not be read", "settings", exc)
    except (OSError, ValueError, RuntimeError) as exc:
        return local_failure(args, "Android Library catalogue could not be read", "library-io", exc, error=True)
    apps = [result["app"]] if app is not None else result["apps"]
    text = "\n".join(catalogue.describe(entry, detailed) for entry in apps) or "The Android Library has no apps."
    emit(dict(result, status="ok", source="leptron"), args.json, text)
    return EXIT_OK


def cmd_transaction(args):
    if getattr(args, "app_action", None) == "now":
        return cmd_application(args)
    from leptron import apk, application, catalogue, library, transactions
    from leptron import library_format as fmt
    action = args.transaction
    try:
        if action in ("install", "update") and not getattr(args, "app_action", None):
            result = transactions.import_package(args, update=action == "update")
        elif action == "refresh":
            result = transactions.refresh(args)
        elif action == "repair":
            result = application.maintain(args, "repair") if args.app else transactions.repair(args)
        else:
            if action == "update" and (args.obb or args.accept_unverified):
                raise transactions.Refusal("invalid-options", "OBB and signature options apply only when staging an input file.")
            args.app = args.file if action == "update" else args.app
            action = getattr(args, "app_action", None) or action
            result = application.maintain(args, "restore") if action == "restore" else transactions.act_on_app(args, action)
    except application.RuntimeFailure as exc:
        return finish(args, exc.outcome, None)
    except apk.SignatureVerificationError as exc:
        return local_failure(args, "Package signature verification failed", "signature-failed", exc,
                             data={"signature_verification": "failed"})
    except apk.ExtractorUnavailable as exc:
        return local_failure(args, "APK metadata reader unavailable", "apk-extractor", exc, error=True)
    except catalogue.CatalogueError as exc:
        return local_failure(args, "Android Library operation refused", exc.reason, exc, data=exc.details)
    except fmt.Interrupted:
        return local_failure(args, "Android Library transaction interrupted", "repair-required",
                             "Review the interrupted entry with 'leptron library repair APP --dry-run'.")
    except (library.LibraryError, settings.SettingsError, OSError, ValueError) as exc:
        return local_failure(args, "Android Library operation refused", "library-transaction", exc)
    refused = {"failed", "damaged", "repair-required", "runtime-safety-deferred", "plan-changed",
               "library-disconnected", "library-replaced", "library-busy", "library-changed", "invalid-library"}
    incomplete = any(row["state"] in refused for row in result.get("apps", ()))
    emit(dict(result, status="partial" if incomplete else "ok", source="leptron"), args.json, transaction_text(result))
    return EXIT_REFUSED if incomplete else EXIT_OK


def transaction_text(result):
    from leptron.catalogue import safe_text
    lines = []
    for row in result.get("apps", [result]):
        line = "{} — {}".format(row["package"], row["state"])
        if row.get("signature_verification"):
            line += " (signature {})".format(row["signature_verification"])
        lines.append(line)
        if row.get("candidate"):
            lines.append("  Candidate revision {}".format(safe_text(row["candidate"])))
        if row.get("previous_revision"):
            lines.append("  Previous Library revision {}. Android installation and User Data stay in place.".format(
                safe_text(row["previous_revision"])))
        if row.get("message"):
            lines.append("  " + safe_text(row["message"]))
        for field, change in row.get("changes", {}).items():
            lines.append("  {}: {} → {}".format(field, safe_text(change["from"]), safe_text(change["to"])))
        if row.get("ambiguous_name"):
            change = row["ambiguous_name"]
            lines.append("  Ambiguous name: {} → {} (requires --adopt-unresolved)".format(
                safe_text(change["from"]), safe_text(change["to"])))
    return "\n".join(lines + ["Plan " + result["plan"]])


def add_transaction_options(parser, action):
    parser.add_argument("--dry-run", action="store_true", help="show the plan without writing Library files")
    parser.add_argument("--yes", action="store_true", help="confirm the planned change")
    parser.add_argument("--expect", metavar="PLAN", help="refuse a plan different from the previously reviewed one")
    add_json(parser)
    parser.set_defaults(handler=cmd_transaction, transaction=action)


def cmd_application(args):
    from leptron import application, catalogue, settings
    try:
        if args.command in ("run", "update"):
            return application.launch(args, apply=args.command == "update")
        if args.command == "runtime":
            result = application.remove_runtime(args) if args.runtime_command == "remove" else application.set_runtime(args)
        elif args.command == "config":
            result = application.sharing(args)
        elif args.command == "storage":
            from leptron import storage
            if args.previous or args.base:
                if args.storage_command != "free":
                    raise catalogue.CatalogueError("invalid-options", "Use 'storage free' to preview a selected item.")
                result = application.free_previous(args) if args.previous else application.free_base(args)
            else:
                result = storage.report(args.storage_command == "free")
        elif args.command == "library":
            result = (application.remove_library(args) if args.library_command == "remove"
                      else application.batch_cleanup(args, "uninstall"))
        elif args.command == "profile" and args.profile_command == "clean":
            result = application.batch_cleanup(args, "remove")
        elif args.command == "uninstall" or args.command == "profile" and (
                args.profile_command in ("remove", "adopt") or
                args.profile_command == "restore" and args.target_app):
            result = application.retention(args)
        elif args.command in ("profile", "reset"):
            result = application.profiles(args)
        else:
            result = application.sessions(args)
    except application.RuntimeFailure as exc:
        return finish(args, exc.outcome, None)
    except catalogue.CatalogueError as exc:
        return local_failure(args, "Library operation refused", exc.reason, exc, data=exc.details)
    except (settings.SettingsError, ValueError, OSError) as exc:
        return local_failure(args, "Library operation failed", "library-app", exc)
    emit(dict(result, status="ok", source="leptron"), args.json,
         json.dumps(result, indent=2, ensure_ascii=True))
    return EXIT_OK


def cmd_help(args):
    parser = args.parsers.get(tuple(args.topic))
    if parser is None:
        sys.stderr.write("leptron: no help for '{}'. Run 'leptron help'.\n".format(" ".join(args.topic)))
        return EXIT_USAGE
    parser.print_help()
    return EXIT_OK


# ---------------------------------------------------------------- parser

def build_parser():
    parsers = {}
    parser = Parser(prog="leptron", description=DESCRIPTION,
                    formatter_class=argparse.RawDescriptionHelpFormatter)
    parsers[()] = parser
    parser.add_argument("--version", action="store_true", help="print Leptron's version and exit")
    parser.add_argument("--json", action="store_true", help="print the result as one JSON object")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", parser_class=Parser)

    status = commands.add_parser("status", help="show Leptron's installation, command and folders")
    add_json(status)
    status.set_defaults(handler=cmd_status)
    parsers[("status",)] = status

    rt = commands.add_parser("runtime", help="find, check and install Lepton Runtimes")
    parsers[("runtime",)] = rt
    rt_commands = rt.add_subparsers(dest="runtime_command", metavar="COMMAND", parser_class=Parser)
    rt_commands.required = True
    listing = rt_commands.add_parser("list", help="list the Lepton Runtimes Leptron finds",
                                     description="List the Lepton Runtimes Leptron finds.")
    listing.add_argument("--all", action="store_true", help="also list older Runtimes and those needing attention")
    listing.add_argument("--for", dest="app", metavar="APP", help="check each Runtime against this App Profile")
    add_json(listing)
    listing.set_defaults(handler=cmd_runtime)
    parsers[("runtime", "list")] = listing
    available = rt_commands.add_parser("available", help="list the published Lepton Runtime releases",
                                       description="List the published Lepton Runtime releases, newest first. "
                                       "This reads GitHub's release list; it downloads nothing.")
    available.add_argument("--prereleases", action="store_true", help="also list prereleases")
    add_json(available)
    available.set_defaults(handler=cmd_runtime)
    parsers[("runtime", "available")] = available
    installing = rt_commands.add_parser(
        "install", help="install a Lepton Runtime from a release or a bundle file",
        description="Install a Lepton Runtime beside the ones already installed, from a published release "
        "(VERSION) or a bundle file (NAME.tar.gz with its .install.sh and .sha256 beside it). The bundle is "
        "verified, then installed by its own installer.")
    installing.add_argument("source", metavar="VERSION|FILE")
    updating = rt_commands.add_parser(
        "update", help="install the newest release beside an installed Lepton Runtime",
        description="Install the newest published release newer than R (default: the newest installed Lepton "
        "Runtime) beside it. R stays installed, and apps keep the Lepton Runtime they use.")
    updating.add_argument("runtime", metavar="R", nargs="?",
                          help="the Runtime: its version, name, Steam tool ID or folder")
    for sub, name in ((installing, "install"), (updating, "update")):
        where = sub.add_mutually_exclusive_group()
        where.add_argument("--steam", dest="place", action="store_const", const="steam",
                           help="into Steam's compatibility tools folder (default when Steam is found)")
        where.add_argument("--standalone", dest="place", action="store_const", const="standalone",
                           help="into Lepton's standalone folder")
        if name == "install":
            sub.add_argument("--reinstall", action="store_true",
                             help="replace the installed copy of this same Lepton Runtime (its settings are kept)")
        sub.add_argument("--yes", action="store_true", help="do not ask before reinstalling")
        sub.add_argument("--accept-unsigned", action="store_true",
                         help="install an unsigned bundle without asking (never an invalid signature)")
        sub.add_argument("--dry-run", action="store_true", help="show what would be done; change nothing")
        add_json(sub)
        sub.set_defaults(handler=cmd_runtime)
        parsers[("runtime", name)] = sub
    using = rt_commands.add_parser(
        "use", help="show or choose the Lepton Runtime for new apps",
        description="Without arguments, show the Lepton Runtime new apps use. With R --new-apps, choose it; "
        "with --default --new-apps, ask each time. Apps you already have keep theirs.")
    using.add_argument("runtime", metavar="R", nargs="?",
                       help="the Runtime: its version, name, Steam tool ID or folder")
    using.add_argument("--new-apps", action="store_true", help="the choice is for apps added from now on")
    using.add_argument("--app", metavar="APP", help="set the preferred Runtime for a Library app")
    using.add_argument("--default", action="store_true", help="no fixed choice: ask each time")
    add_json(using)
    using.set_defaults(handler=cmd_runtime)
    parsers[("runtime", "use")] = using
    removing = rt_commands.add_parser("remove", help="preview or remove a checked standalone Runtime")
    removing.add_argument("runtimes", metavar="R", nargs="+")
    add_transaction_options(removing, "runtime-remove")
    removing.set_defaults(handler=cmd_runtime)
    parsers[("runtime", "remove")] = removing
    for name, text in (("info", "show a Lepton Runtime's version, Android System and ARM64 Translator"),
                       ("check", "check that a Lepton Runtime is complete and unchanged (never repairs)")):
        sub = rt_commands.add_parser(name, help=text, description=text[0].upper() + text[1:] + ".")
        sub.add_argument("runtime", metavar="R",
                         help="the Runtime: its version, name, Steam tool ID or folder")
        sub.add_argument("--timeout", type=float, help="seconds to wait for the Runtime")
        if name == "info":
            sub.add_argument("--verbose", action="store_true",
                             help="also show the Steam tool ID, folder, image and base")
        add_json(sub)
        sub.set_defaults(handler=cmd_runtime)
        parsers[("runtime", name)] = sub

    lib = commands.add_parser("library", help="show or select the Android Library")
    add_json(lib)
    lib.set_defaults(handler=cmd_library)
    parsers[("library",)] = lib
    lib_commands = lib.add_subparsers(dest="library_command", metavar="COMMAND", parser_class=Parser)
    for name, help_text in (
        ("create", "create and select a Library in an empty directory"),
        ("use", "select an existing Android Library"),
        ("disconnect", "clear Leptron's Library selection and keep the Library files"),
    ):
        command = lib_commands.add_parser(name, help=help_text)
        if name == "create":
            command.add_argument("path", nargs="?", help="default: ~/Android_Library")
        if name == "use":
            command.add_argument("path")
        add_json(command)
        command.set_defaults(handler=cmd_library)
        parsers[("library", name)] = command

    repair = lib_commands.add_parser("repair", help="resume a checked, interrupted Library file transaction")
    repair.add_argument("app", metavar="APP", nargs="?")
    repair.add_argument("--runtime", metavar="R")
    add_transaction_options(repair, "repair")
    parsers[("library", "repair")] = repair
    refresh = lib_commands.add_parser("refresh-metadata", help="refresh missing application and version display names")
    targets = refresh.add_mutually_exclusive_group(required=True)
    targets.add_argument("app", metavar="APP", nargs="?")
    targets.add_argument("--all", action="store_true", help="preview or refresh every eligible Library app")
    refresh.add_argument("--locale", metavar="TAG")
    refresh.add_argument("--adopt-unresolved", action="store_true", help="include unmarked names equal to their package ID")
    add_transaction_options(refresh, "refresh")
    parsers[("library", "refresh-metadata")] = refresh
    for name in ("empty", "remove"):
        sub = lib_commands.add_parser(name)
        sub.add_argument("--runtime", metavar="R")
        add_transaction_options(sub, name)
        sub.set_defaults(handler=cmd_application)
        parsers[("library", name)] = sub

    inspection = commands.add_parser("inspect", help="read metadata from an APK, APKM or XAPK")
    inspection.add_argument("file", metavar="FILE")
    inspection.add_argument("--locale", metavar="TAG", help="prefer a language, for example fr-CA")
    add_json(inspection)
    inspection.set_defaults(handler=cmd_inspect)
    parsers[("inspect",)] = inspection

    apps = commands.add_parser("list", help="list applications stored in the selected Android Library")
    apps.add_argument("--long", action="store_true", help="show detailed records and check the stored APK digests")
    info = commands.add_parser("info", help="show one Library app, its stored APK and recorded Android installation")
    info.add_argument("app", metavar="APP", help="exact package ID or unambiguous application name")
    for command, name in ((apps, "list"), (info, "info")):
        add_json(command)
        command.set_defaults(handler=cmd_catalogue)
        parsers[(name,)] = command

    for name, help_text in (("install", "add an APK, APKM or XAPK to the Library"),
                            ("update", "stage an app update, cancel a candidate or restore a previous APK")):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("file", metavar="FILE" if name == "install" else "FILE|APP")
        command.add_argument("--obb", action="append", default=[], metavar="FILE")
        command.add_argument("--accept-unverified", action="store_true",
                             help="allow a manual import without host signing evidence where permitted")
        if name == "install":
            command.add_argument("--name", help="set an explicit Library catalogue name")
        else:
            variant = command.add_mutually_exclusive_group()
            variant.add_argument("--cancel", dest="app_action", action="store_const", const="cancel")
            variant.add_argument("--restore-apk", dest="app_action", action="store_const", const="restore")
            variant.add_argument("--now", dest="app_action", action="store_const", const="now")
            command.add_argument("--runtime", metavar="R", help="Runtime override for --now")
            variant.add_argument("--replace-same-version", action="store_true")
        add_transaction_options(command, name)
        parsers[(name,)] = command
    reinstall = commands.add_parser("reinstall", help="schedule installation of the stored APK, keeping User Data")
    reinstall.add_argument("app", metavar="APP")
    add_transaction_options(reinstall, "reinstall")
    parsers[("reinstall",)] = reinstall

    run = commands.add_parser("run", help="start a Library app with its canonical App Profile")
    run.add_argument("app", metavar="APP")
    run.add_argument("--runtime", metavar="R")
    stop = commands.add_parser("stop", help="stop a Lepton session gracefully")
    stop_by = stop.add_mutually_exclusive_group(required=True)
    stop_by.add_argument("app", nargs="?", metavar="APP")
    stop_by.add_argument("--all", action="store_true")
    stop.add_argument("--runtime", metavar="R")
    sessions = commands.add_parser("session", help="inspect Lepton sessions")
    session_commands = sessions.add_subparsers(dest="session_command", required=True)
    session_list = session_commands.add_parser("list")
    session_info = session_commands.add_parser("info")
    session_info.add_argument("session")
    for sub in (session_list, session_info):
        sub.add_argument("--runtime", metavar="R")
    config = commands.add_parser("config", help="inspect app settings or manage Shared Folders")
    config_commands = config.add_subparsers(dest="config_command", required=True)
    show = config_commands.add_parser("show")
    show.add_argument("app", metavar="APP")
    share = config_commands.add_parser("share")
    share.add_argument("app", metavar="APP", nargs="?")
    share.add_argument("name", metavar="NAME", nargs="?")
    share.add_argument("path", metavar="PATH", nargs="?")
    share.add_argument("--writable", action="store_true")
    share.add_argument("--defaults", action="store_true")
    unshare = config_commands.add_parser("unshare")
    unshare.add_argument("app", metavar="APP")
    unshare.add_argument("name", metavar="NAME")
    for sub, topic in ((run, ("run",)), (stop, ("stop",)), (session_list, ("session", "list")),
                       (session_info, ("session", "info")), (show, ("config", "show")),
                       (share, ("config", "share")), (unshare, ("config", "unshare"))):
        add_json(sub)
        sub.set_defaults(handler=cmd_application)
        parsers[topic] = sub
    parsers[("session",)] = sessions
    parsers[("config",)] = config

    profile = commands.add_parser("profile", help="inspect and maintain Android App Profiles")
    actions = profile.add_subparsers(dest="profile_command", required=True)
    for action in ("list", "info", "inspect", "reconstruct", "copy", "backups", "restore", "delete-backup",
                   "migrate", "repair", "backup", "reset", "remove", "adopt"):
        sub = actions.add_parser(action) if action != "reset" else commands.add_parser("reset", help="reset App Profile User Data")
        if action == "reset":
            sub.set_defaults(profile_command="reset")
        if action in ("restore", "delete-backup"):
            sub.add_argument("backup", metavar="BACKUP")
            if action == "restore":
                sub.add_argument("--app", dest="target_app", metavar="APP", help="restore a retained App Profile")
        elif action == "list":
            sub.add_argument("--kept", action="store_true")
        elif action == "backups":
            sub.add_argument("app", metavar="APP", nargs="?")
        elif action != "list":
            sub.add_argument("app", metavar="PROFILE|APP" if action in ("info", "inspect", "reconstruct") else "APP")
        sub.add_argument("--runtime", metavar="R")
        if action in ("inspect", "reconstruct"):
            sub.add_argument("--source-runtime", action="append", default=[])
            sub.add_argument("--package")
        if action == "reconstruct":
            sub.add_argument("--backup")
            sub.add_argument("--undo", action="store_true")
            sub.add_argument("--accept-asserted", action="store_true")
        if action == "copy":
            sub.add_argument("--from", dest="source", required=True)
            sub.add_argument("--replace", action="store_true")
        if action == "migrate":
            sub.add_argument("--accept-unverified", action="store_true")
        if action in ("reconstruct", "copy", "restore", "delete-backup", "migrate", "repair", "backup", "reset",
                      "remove", "adopt"):
            sub.add_argument("--yes", action="store_true")
        if action in ("copy", "restore", "delete-backup", "migrate", "backup", "reset", "remove", "adopt"):
            sub.add_argument("--expect", metavar="DIGEST")
        add_json(sub)
        sub.set_defaults(handler=cmd_application)
        parsers[("profile", action) if action != "reset" else ("reset",)] = sub
    parsers[("profile",)] = profile
    clean = actions.add_parser("clean", help="preview or remove retained profiles with no Library app")
    clean.add_argument("--runtime", metavar="R")
    add_transaction_options(clean, "profile-clean")
    clean.set_defaults(handler=cmd_application)
    parsers[("profile", "clean")] = clean
    uninstall = commands.add_parser("uninstall", help="remove a Library application, keeping its User Data by default")
    uninstall.add_argument("app", metavar="APP")
    data_policy = uninstall.add_mutually_exclusive_group()
    data_policy.add_argument("--keep-data", action="store_true")
    data_policy.add_argument("--delete-data", action="store_true")
    uninstall.add_argument("--runtime", metavar="R")
    add_transaction_options(uninstall, "uninstall")
    uninstall.set_defaults(handler=cmd_application)
    parsers[("uninstall",)] = uninstall
    storage = commands.add_parser("storage", help="report allocated Library and Runtime storage")
    storage.add_argument("storage_command", nargs="?", choices=("free",))
    cleanup = storage.add_mutually_exclusive_group()
    cleanup.add_argument("--previous", metavar="PATH")
    cleanup.add_argument("--base", metavar="BASE_ID")
    storage.add_argument("--runtime", metavar="R")
    storage.add_argument("--dry-run", action="store_true")
    storage.add_argument("--yes", action="store_true")
    storage.add_argument("--expect", metavar="DIGEST")
    add_json(storage)
    storage.set_defaults(handler=cmd_application)
    parsers[("storage",)] = storage

    version = commands.add_parser("version", help="print Leptron's version")
    add_json(version)
    version.set_defaults(handler=cmd_version)
    parsers[("version",)] = version

    helper = commands.add_parser("help", help="show help for a command")
    helper.add_argument("topic", nargs="*", metavar="COMMAND")
    helper.set_defaults(handler=cmd_help, parsers=parsers)
    parsers[("help",)] = helper
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.version:
        return cmd_version(args)
    if not getattr(args, "handler", None):
        parser.print_help()
        return EXIT_OK
    return args.handler(args)
