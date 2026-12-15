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
from leptron import discovery, paths, releases, runtime

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_REFUSED = 0, 1, 2, 3

DESCRIPTION = """\
Leptron manages Android apps for Lepton Runtimes.

This is a development build: it finds, shows and checks Lepton Runtimes. It
does not yet install Runtimes or manage apps."""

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
}
NEXT_STEPS["network"] = [action("Check the internet connection, then try again.", "leptron runtime available")]
NEXT_STEPS["unknown-runtime"] = [action("See the Lepton Runtimes Leptron found.", "leptron runtime list --all")]

TITLES = {
    "info": "Leptron could not read this Lepton Runtime",
    "check": "Leptron could not check this Lepton Runtime",
    "available": "Leptron could not list Lepton Runtime releases",
}

CHECK_REFUSED_TITLES = {
    "modified": "This Lepton Runtime is not as it was installed",
}


def failure(command, result):
    """Add title, data and actions to a refusal or error outcome."""
    title = TITLES[command]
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
    if args.runtime_command == "list":
        return cmd_runtime_list(args)
    if args.runtime_command == "available":
        return cmd_runtime_available(args)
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
        result = failure(args.runtime_command, result)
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
    result = dict(found, status="ok")
    emit(result, args.json, list_text(found, args.all))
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

    rt = commands.add_parser("runtime", help="show or check Lepton Runtimes")
    parsers[("runtime",)] = rt
    rt_commands = rt.add_subparsers(dest="runtime_command", metavar="COMMAND", parser_class=Parser)
    rt_commands.required = True
    listing = rt_commands.add_parser("list", help="list the Lepton Runtimes Leptron finds",
                                     description="List the Lepton Runtimes Leptron finds.")
    listing.add_argument("--all", action="store_true", help="also list older Runtimes and those needing attention")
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
