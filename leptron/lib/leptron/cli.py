# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""The leptron command line.

Exit codes follow the lepton-runtime convention: 0 done, 1 error, 2 usage,
3 refused. With --json a command prints exactly one JSON object.
"""
import argparse
import json
import sys

import leptron

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_REFUSED = 0, 1, 2, 3

DESCRIPTION = """\
Leptron manages Android apps for Lepton runtimes.

This is a development build: it reports its own installation and can describe
or verify a Lepton tool you name. It does not yet find, install or manage
runtimes and apps."""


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


def add_json(parser):
    # Also accepted after the command; SUPPRESS keeps a --json given before it.
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                        help="print the result as one JSON object")


def cmd_status(args):
    from leptron import status
    result = status.collect()
    emit(result, args.json, status.text(result))
    return EXIT_OK


def build_parser():
    parser = Parser(prog="leptron", description=DESCRIPTION,
                    formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="store_true", help="print Leptron's version and exit")
    parser.add_argument("--json", action="store_true", help="print the result as one JSON object")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", parser_class=Parser)
    status = commands.add_parser("status", help="show Leptron's installation, command and folders")
    add_json(status)
    status.set_defaults(handler=cmd_status)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.version:
        result = version_result()
        emit(result, args.json, "leptron {}".format(result["version"]))
        return EXIT_OK
    if not getattr(args, "handler", None):
        parser.print_help()
        return EXIT_OK
    return args.handler(args)
