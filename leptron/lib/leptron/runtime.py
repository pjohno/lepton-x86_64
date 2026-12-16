# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""The client of a Lepton Runtime's interface, TOOL_ROOT/lepton-runtime.

Leptron reaches a Lepton Runtime only through this command: never through
its internal files. Each call runs `lepton-runtime --json COMMAND ...` and
expects exactly one JSON object on stdout. The Runtime's interface major
version is checked (`describe`) before anything else is asked of it.

Every call returns an outcome dictionary:
  status     ok | new | refused | busy | confirmation-required | error
  source     "runtime" when the Runtime decided, "leptron" when Leptron did
  reason     a stable code, or None
  message    text for a person
  exit_code  the Runtime's exit code, or None when it did not finish
  result     the Runtime's JSON object, or None
  tool       the Runtime's folder as given
"""
import json
import os
import signal
import subprocess

from leptron import INTERFACE_MAJORS

ENTRY = "lepton-runtime"

# The interface's exit codes (lepton-runtime.md, "Results").
EXIT_STATUS = {0: "ok", 1: "error", 2: "usage", 3: "refused", 4: "busy", 5: "confirmation-required"}

DESCRIBE_TIMEOUT = 600   # the first describe of a Runtime reads its whole image once
VERIFY_TIMEOUT = 1800    # verify reads the image and base completely
KILL_GRACE = 5


def outcome(tool, status, reason=None, message="", source="leptron", exit_code=None, result=None):
    return {"status": status, "source": source, "reason": reason, "message": message,
            "exit_code": exit_code, "result": result, "tool": str(tool)}


def entry_point(tool):
    """The Runtime's lepton-runtime, or a refusal outcome explaining why not."""
    tool = str(tool)
    if not os.path.lexists(tool):
        return None, outcome(tool, "refused", "not-found", "No such folder: {}".format(tool))
    if not os.path.isdir(tool):
        return None, outcome(tool, "refused", "not-a-folder", "Not a folder: {}".format(tool))
    entry = os.path.join(tool, ENTRY)
    if not os.path.lexists(entry):
        return None, outcome(tool, "refused", "no-interface",
                             "{} has no {}: it is not a Lepton Runtime, or it is an older "
                             "Runtime without the management interface.".format(tool, ENTRY))
    if os.path.islink(entry) or not os.path.isfile(entry):
        return None, outcome(tool, "refused", "entry-not-regular",
                             "{} is not a regular file; Leptron does not follow it.".format(entry))
    if not os.access(entry, os.X_OK):
        return None, outcome(tool, "refused", "entry-not-executable", "{} is not executable.".format(entry))
    return entry, None


def _stop(process):
    """Stop the call's whole process group: TERM, then KILL."""
    for sig, wait in ((signal.SIGTERM, KILL_GRACE), (signal.SIGKILL, KILL_GRACE)):
        try:
            os.killpg(process.pid, sig)
        except OSError:
            return
        try:
            process.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def parse(stdout):
    """(object, problem): exactly one JSON object, or why not."""
    text = stdout.strip()
    if not text:
        return None, "no output"
    try:
        value, end = json.JSONDecoder().raw_decode(text)
    except ValueError as error:
        return None, "not JSON ({})".format(error)
    if text[end:].strip():
        return None, "more than one JSON value"
    if not isinstance(value, dict):
        return None, "not a JSON object"
    return value, None


def call(tool, args, timeout):
    """Run `lepton-runtime --json ARGS` in TOOL and classify the result."""
    entry, refused = entry_point(tool)
    if refused:
        return refused
    command = [entry, "--json"] + [str(a) for a in args]
    try:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, start_new_session=True)
    except OSError as error:
        return outcome(tool, "error", "start-failed", "Could not run {}: {}".format(entry, error))
    try:
        out, err = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _stop(process)
        process.communicate()
        return outcome(tool, "error", "timeout",
                       "{} did not finish within {} s and was stopped.".format(entry, timeout))
    code = process.returncode
    data, problem = parse(out.decode("utf-8", "replace"))
    stderr_tail = err.decode("utf-8", "replace").strip()[-2000:]
    if data is None:
        message = "{} {} gave no usable result: {} (exit code {}).".format(ENTRY, " ".join(map(str, args)), problem, code)
        if stderr_tail:
            message += "\n" + stderr_tail
        return outcome(tool, "error", "malformed-output", message, exit_code=code)
    status = EXIT_STATUS.get(code)
    message = data.get("message") if isinstance(data.get("message"), str) else ""
    if status is None:
        return outcome(tool, "error", "exit-{}".format(code),
                       message or "{} ended with exit code {}.".format(ENTRY, code),
                       source="runtime", exit_code=code, result=data)
    if status == "ok":
        # The Runtime's own status distinguishes "ok" from "new"; anything else
        # with exit code 0 breaks the interface.
        reported = data.get("status", "ok")
        if reported not in ("ok", "new"):
            return outcome(tool, "error", "inconsistent",
                           "{} reported '{}' with exit code 0.".format(ENTRY, reported),
                           exit_code=code, result=data)
        status = reported
    if status == "usage":
        # Leptron sent a request the Runtime does not accept: Leptron's error.
        return outcome(tool, "error", "usage", message or "The Runtime rejected the request.",
                       source="runtime", exit_code=code, result=data)
    reason = data.get("reason") if isinstance(data.get("reason"), str) else None
    if status in ("refused", "busy", "confirmation-required") and reason is None:
        reason = status
    return outcome(tool, status, reason, message, source="runtime", exit_code=code, result=data)


def check_interface(described):
    """Refuse a described Runtime whose interface this Leptron does not speak."""
    data = described["result"]
    interface = data.get("interface")
    major = interface.get("major") if isinstance(interface, dict) else None
    capabilities = data.get("capabilities")
    tool = described["tool"]
    if not isinstance(major, int) or isinstance(major, bool):
        return outcome(tool, "error", "malformed-output", "The Runtime's description has no interface version.",
                       exit_code=described["exit_code"], result=data)
    if not isinstance(capabilities, list) or not all(isinstance(c, str) for c in capabilities):
        return outcome(tool, "error", "malformed-output", "The Runtime's description has no list of capabilities.",
                       exit_code=described["exit_code"], result=data)
    if major not in INTERFACE_MAJORS:
        return outcome(tool, "refused", "unsupported-interface",
                       "This Lepton Runtime uses interface {}; this Leptron supports interface {}.".format(
                           major, ", ".join(str(m) for m in INTERFACE_MAJORS)),
                       exit_code=described["exit_code"], result=data)
    return None


def describe(tool, timeout=DESCRIBE_TIMEOUT):
    described = call(tool, ["describe"], timeout)
    if described["status"] != "ok":
        return described
    problem = check_interface(described)
    return problem or described


def require(described, capability):
    if capability in described["result"]["capabilities"]:
        return None
    return outcome(described["tool"], "refused", "unsupported-capability",
                   "This Lepton Runtime does not offer '{}'.".format(capability), result=described["result"])


def verify(tool, timeout=VERIFY_TIMEOUT, describe_timeout=DESCRIBE_TIMEOUT):
    """Describe first (interface and capability), then verify."""
    described = describe(tool, describe_timeout)
    if described["status"] != "ok":
        return described
    missing = require(described, "verify")
    if missing:
        return missing
    return call(tool, ["verify"], timeout)
