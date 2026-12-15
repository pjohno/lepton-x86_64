# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Installing and updating Lepton Runtimes.

Leptron never extracts, registers or provisions a Lepton Runtime itself. It
finds and verifies a bundle (a published release, or a bundle given as a
file), then runs that bundle's own installer with --runtime-only, which
installs the Runtime alone and reports through a status file.

Rules:
- A new Runtime is installed beside the existing ones; an existing Runtime
  is replaced only by an explicit --reinstall of the same Runtime: the same
  Steam tool ID, bundle, Android image and Android Base, confirmed from the
  bundle's own installer before anything changes. Its settings are kept and
  a failure restores it (the installer's rollback).
- An invalid signature is always refused. An unsigned bundle is installed
  only after the person confirms, or with --accept-unsigned; --yes alone does
  not accept it.
- Nothing here changes which Runtime an app or new apps use.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from leptron import discovery, paths, releases, runtime, steam

CHECK_TIMEOUT = 1800
INSTALL_TIMEOUT = 7200


class Stop(Exception):
    """Ends an install with an outcome (refused, error or confirmation)."""

    def __init__(self, status, reason, message, **data):
        super().__init__(message)
        self.outcome = {"status": status, "source": "leptron", "reason": reason, "message": message,
                        "exit_code": None, "result": data or None, "tool": None}


def refused(reason, message, **data):
    return Stop("refused", reason, message, **data)


def place_text(layout):
    return "Steam's compatibility tools folder" if layout == "steam" else "Lepton's standalone folder"


def choose_destination(choice, steam_result):
    """"steam" or "standalone" for --steam, --standalone or neither."""
    if choice == "steam":
        if steam_result.state != "found":
            raise refused("steam-unavailable", "Steam's compatibility tools folder cannot be used: {}".format(
                steam_result.problem or "Steam was not found."))
        return "steam"
    if choice == "standalone":
        return "standalone"
    return "steam" if steam_result.state == "found" else "standalone"


def looks_like_file(source):
    return source.endswith(".tar.gz") or os.sep in source or source.startswith((".", "~"))


def same_version(entry, version):
    found = releases.parse_version(entry.get("version"))
    return found is not None and version is not None and found == version


class Installer:
    """One verified bundle's own installer, run with --runtime-only."""

    def __init__(self, verified, layout, steam_root, output):
        self.verified, self.layout, self.steam_root, self.output = verified, layout, steam_root, output

    def run(self, check=False, replace=False):
        if not self.verified.installer_intact():
            raise Stop("error", "changed", "The bundle's installer changed after it was verified; nothing was run.")
        args = ["bash", str(self.verified.installer), "--runtime-only", "--non-interactive"]
        if check:
            args.append("--check")
        if replace:
            args.append("--replace")
        else:
            args += ["--dest", self.layout]
        if self.steam_root is not None:
            args += ["--steam-root", str(self.steam_root)]
        with tempfile.TemporaryDirectory(prefix="leptron-install-") as work:
            status_path = os.path.join(work, "status.json")
            args += ["--status-file", status_path, str(self.verified.archive)]
            try:
                self.output.flush()
                target = self.output.fileno()
            except (AttributeError, OSError, ValueError):
                target = None   # not a real file: pass the installer's output on
            try:
                completed = subprocess.run(args, cwd=str(self.verified.directory), stdin=subprocess.DEVNULL,
                                           stdout=target if target is not None else subprocess.PIPE,
                                           stderr=subprocess.STDOUT, universal_newlines=True,
                                           timeout=CHECK_TIMEOUT if check else INSTALL_TIMEOUT)
            except subprocess.TimeoutExpired:
                raise Stop("error", "timeout", "The bundle's installer did not finish in time.") from None
            except OSError as exc:
                raise Stop("error", "installer", "The bundle's installer could not be started: {}".format(exc)) from None
            if target is None and completed.stdout:
                self.output.write(completed.stdout)
            status = discovery.read_json(Path(status_path), limit=65536)
        if not isinstance(status, dict) or status.get("status") not in ("ok", "failed"):
            raise Stop("error", "installer", "The bundle's installer ended (exit {}) without reporting a result. "
                       "This bundle may be too old for Leptron: install it with its own installer."
                       .format(completed.returncode))
        if (status["status"] == "ok") != (completed.returncode == 0):
            raise Stop("error", "installer", "The bundle's installer reported a result that does not match how it "
                       "ended (exit {}).".format(completed.returncode))
        return status


def identity_problems(described, status):
    """What differs between an installed Runtime and the bundle meant to
    reinstall it. A matching version alone is not enough."""
    problems = []
    for field, wanted in (("tool_id", status.get("tool_id")), ("image_id", status.get("image_id")),
                          ("base_id", status.get("base_id"))):
        if not wanted or described.get(field) != wanted:
            problems.append(field)
    installed_id, bundle_id = str(described.get("version") or ""), str(status.get("bundle_id") or "")
    version, bundle = releases.parse_version(installed_id), releases.parse_version(bundle_id)
    same = (version == bundle) if version is not None and bundle is not None else (
        bool(bundle_id) and installed_id.lstrip("v") == bundle_id.lstrip("v"))
    if not same:
        problems.append("bundle_id")
    return problems


def install(source, choice=None, reinstall=False, yes=False, accept_unsigned=False, dry_run=False,
            confirm=None, output=None, transport=None, keys=None):
    """Install SOURCE (a release version or a bundle file). Returns an ok
    outcome; raises Stop for anything else. CONFIRM(question) -> bool is
    called only when a person can answer; None means nobody can."""
    output = output if output is not None else sys.stderr
    if reinstall and choice:
        raise Stop("refused", "usage", "--reinstall keeps the Lepton Runtime where it is; leave out --{}."
                   .format(choice))
    found = discovery.discover()
    steam_result = steam.resolve()
    layout = choose_destination(choice, steam_result)
    steam_root = steam_result.root if steam_result.state == "found" else None
    plan = {"source": source, "layout": layout, "place": place_text(layout), "reinstall": reinstall,
            "steam_root": str(steam_root) if steam_root else None}

    release = None
    if looks_like_file(source):
        archive = Path(os.path.expanduser(source))
        if not archive.is_file():
            raise refused("not-found", "No bundle file {}.".format(archive))
        plan["file"] = str(archive.resolve())
        if dry_run:
            return {"status": "ok", "source": "leptron", "dry_run": True, "plan": plan}
        verified = _verify_file(archive, keys)
    else:
        version = releases.parse_version(source)
        if version is None:
            raise Stop("refused", "usage", "'{}' is neither a Lepton Runtime version (such as 0.5.0) nor a bundle "
                       "file (NAME.tar.gz).".format(source))
        if not reinstall:
            present = [e for e in found["runtimes"] if e["state"] in ("ready", "older", "unread")
                       and same_version(e, version)]
            if present:
                raise refused("already-installed", "Lepton Runtime {} is already installed in {}.".format(
                    str(version).lstrip("v"), present[0]["path"]), runtime_entry=present[0])
        release = _release(version, transport)
        plan.update(release=release.as_dict(), download=str(paths.downloads_dir() / release.tag))
        if dry_run:
            return {"status": "ok", "source": "leptron", "dry_run": True, "plan": plan}
        verified = _download(release, transport, keys)
    plan["trust"] = verified.trust

    if verified.trust == "unsigned" and not accept_unsigned:
        question = ("This bundle is checked for damage, but it is not signed, so Leptron cannot prove who made "
                    "it. Install it?")
        if confirm is None or not confirm(question):
            raise Stop("confirmation-required", "unsigned",
                       "The bundle is not signed, so Leptron cannot prove who made it. Nothing was installed.",
                       plan=plan)

    installer = Installer(verified, layout, steam_root, output)
    preflight = installer.run(check=True, replace=reinstall)
    if preflight["status"] != "ok":
        if preflight.get("reason") == "exists":
            raise refused("already-installed", (preflight.get("message") or "This Lepton Runtime is already "
                          "installed.") + " Nothing was changed.", installer=preflight)
        raise _installer_failure(preflight, checked=True)
    plan["tool_id"] = preflight.get("tool_id")
    plan["root"] = preflight.get("root")

    if reinstall:
        target = _reinstall_target(preflight)
        plan["replaces"] = target["path"]
        question = ("Reinstall Lepton Runtime {} in {}? Its settings are kept; if anything fails, the installed "
                    "copy is restored.".format(str(target.get("version") or "").lstrip("v"), target["path"]))
        if not yes and (confirm is None or not confirm(question)):
            raise Stop("confirmation-required", "confirm-reinstall",
                       "Reinstalling replaces the files of {}. Repeat with --yes to confirm.".format(target["path"]),
                       plan=plan)

    status = installer.run(check=False, replace=reinstall)
    if status["status"] != "ok":
        raise _installer_failure(status)
    root = status.get("root")
    checked = runtime.verify(root, timeout=runtime.VERIFY_TIMEOUT) if root else None
    after = discovery.discover()
    entry = next((e for e in after["runtimes"] if e["root"] == os.path.realpath(root or "")), None)
    return {"status": "ok", "source": "leptron", "dry_run": False, "plan": plan, "installed": status,
            "runtime": entry, "check": {"status": checked["status"], "reason": checked["reason"],
                                        "message": checked["message"]} if checked else None}


def _verify_file(archive, keys):
    try:
        return releases.verify_files(archive, keys=keys)
    except releases.ReleaseError as exc:
        raise _release_failure(exc) from None


def _release(version, transport):
    try:
        found, _ = releases.fetch(transport)
    except releases.ReleaseError as exc:
        raise _release_failure(exc) from None
    release = releases.find(found, str(version))
    if release is None:
        raise refused("unknown-release", "Lepton Runtime {} is not a published release.".format(
            str(version).lstrip("v")))
    return release


def _download(release, transport, keys):
    try:
        return releases.download(release, paths.downloads_dir() / release.tag, transport, keys=keys)
    except releases.ReleaseError as exc:
        raise _release_failure(exc) from None


def _release_failure(exc):
    status = "error" if exc.reason in ("network", "space", "no-ssh-keygen") else "refused"
    return Stop(status, exc.reason, exc.message)


def _installer_failure(status, checked=False):
    reason = status.get("reason") or "failed"
    message = status.get("message") or "The bundle's installer did not finish."
    if status.get("rolled_back"):
        message += " The previous installation and its Steam registration were restored."
    elif not checked:
        message += " Your installed Lepton Runtimes are unchanged."
    return Stop("refused" if reason in ("steam-unavailable", "host-check", "exists") else "error",
                "installer-" + reason, message, installer=status)


def _reinstall_target(preflight):
    replaces = preflight.get("replaces")
    if not replaces:
        raise refused("reinstall-target", "There is no installed copy of this Lepton Runtime to reinstall. Install "
                      "it without --reinstall.")
    found = discovery.discover()
    target = next((e for e in found["runtimes"] if e["root"] == os.path.realpath(replaces)), None)
    if target is None or target["state"] != "ready":
        raise refused("reinstall-target", "Leptron cannot confirm which Lepton Runtime {} is, so it does not "
                      "reinstall it.{}".format(replaces, " " + target["message"] if target else ""),
                      runtime_entry=target)
    problems = identity_problems(target["describe"], preflight)
    if problems:
        raise refused("different-runtime", "The bundle is not the same Lepton Runtime as {} (different {}), so "
                      "reinstalling would replace it with another one. Nothing was changed. Install it beside, "
                      "without --reinstall.".format(target["path"], ", ".join(problems)),
                      runtime_entry=target, differs=problems)
    return target


# ---------------------------------------------------------------- update

def installed(found):
    return [e for e in found["runtimes"] if e["state"] in ("ready", "older")
            and releases.parse_version(e.get("version")) is not None]


def update_plan(wanted=None, transport=None):
    """(entry, release or None): the Runtime to update from, and the newest
    release newer than it."""
    found = discovery.discover()
    if wanted:
        entry, problem = discovery.choose(wanted, found)
        if problem:
            reason = "unknown-runtime" if problem["reason"] == "not-found" else problem["reason"]
            raise refused(reason, problem["message"], candidates=problem["candidates"])
        if releases.parse_version(entry.get("version")) is None:
            raise refused("unknown-version", "Leptron cannot tell the version of {}.".format(entry["path"]))
    else:
        candidates = installed(found)
        if not candidates:
            raise refused("nothing-installed", "No Lepton Runtime is installed yet.")
        entry = max(candidates, key=lambda e: releases.parse_version(e["version"]))
    try:
        published, _ = releases.fetch(transport)
    except releases.ReleaseError as exc:
        raise _release_failure(exc) from None
    return entry, releases.newest_after(published, releases.parse_version(entry["version"]))

