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
import sys

import leptron

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_REFUSED = 0, 1, 2, 3

DESCRIPTION = """\
Leptron manages Android apps for Lepton Runtimes.

This is a development build: it reports its own installation and can show or
check a Lepton Runtime you name. It does not yet find, install or manage
Runtimes and apps."""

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
}

TITLES = {
    "info": "Leptron could not read this Lepton Runtime",
    "check": "Leptron could not check this Lepton Runtime",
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
        return " ".join(str(v) for v in (info.get("name"), info.get("version")) if v)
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


def runtime_exit(result):
    if result["status"] in ("ok", "new"):
        return EXIT_OK
    if result["status"] in ("refused", "busy", "confirmation-required"):
        return EXIT_REFUSED
    return EXIT_ERROR


def cmd_runtime(args):
    from leptron import runtime
    if args.runtime_command == "info":
        result = runtime.describe(args.runtime, timeout=args.timeout or runtime.DESCRIBE_TIMEOUT)
        text = info_text(result, args.verbose) if result["status"] == "ok" else None
    else:
        result = runtime.verify(args.runtime, timeout=args.timeout or runtime.VERIFY_TIMEOUT)
        text = "This Lepton Runtime is complete and unchanged." if result["status"] == "ok" else None
    code = runtime_exit(result)
    if code != EXIT_OK:
        result = failure(args.runtime_command, result)
        if not args.json:
            sys.stderr.write("leptron: " + failure_text(result) + "\n")
            return code
    emit(result, args.json, text)
    return code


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
    for name, text in (("info", "show a Lepton Runtime's version, Android System and ARM64 Translator"),
                       ("check", "check that a Lepton Runtime is complete and unchanged (never repairs)")):
        sub = rt_commands.add_parser(name, help=text, description=text[0].upper() + text[1:] + ".")
        sub.add_argument("runtime", metavar="PATH", help="the Runtime's folder (the one holding lepton-runtime)")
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
