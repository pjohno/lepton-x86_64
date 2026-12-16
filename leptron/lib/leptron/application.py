# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Library application settings and the versioned Runtime bridge."""

from pathlib import Path
import subprocess

from leptron import catalogue, discovery, library_format as fmt, runtime, settings, transactions


class RuntimeFailure(Exception):
    def __init__(self, outcome):
        super().__init__(outcome.get("message"))
        self.outcome = outcome


def require_ok(result):
    if result["status"] not in ("ok", "new"):
        raise RuntimeFailure(result)
    return result["result"]


def session_runtime(capability, wanted=None):
    if wanted and discovery.looks_like_path(wanted):
        tool = str(Path(wanted).expanduser().resolve())
        desc = runtime.describe(tool)
    else:
        found = discovery.discover()
        if wanted:
            entry, problem = discovery.choose(wanted, found)
            if problem:
                raise transactions.Refusal(problem["reason"], problem["message"])
            entries = [entry]
        else:
            entries = [entry for entry in found["runtimes"] if entry["state"] == "ready" and
                       capability in (entry.get("describe") or {}).get("capabilities", [])]
        if not entries:
            raise transactions.Refusal("runtime-unavailable", "Install or select a compatible Lepton Runtime.")
        tool = entries[0]["root"]
        desc = runtime.describe(tool)
    require_ok(desc)
    problem = runtime.require(desc, capability)
    if problem:
        raise RuntimeFailure(problem)
    return tool, desc["result"]


def app_config(app):
    chosen = transactions.selection()
    selection, package = transactions.resolve(app)
    if (selection["path"], selection["id"]) != (str(chosen[0]), chosen[1]):
        raise transactions.Refusal("library-changed", "The selected Library changed. Try again.")
    with transactions.locked(chosen, package) as root:
        _, config, apk = fmt.load_app(root, package)
    return chosen, package, config, apk


def preference(config):
    return config.get("preferred_runtime", config.get("standalone_tool"))


def app_runtime(config, wanted, capability):
    if not wanted:
        saved = preference(config)
        if isinstance(saved, dict):
            wanted = saved.get("tool_id") or saved.get("path")
        if not wanted:
            raise transactions.Refusal("runtime-choice-required",
                                       "Choose a Runtime with --runtime or assign one using 'leptron runtime use R --app APP'.")
    return session_runtime(capability, wanted)


def set_runtime(args):
    if args.new_apps:
        raise transactions.Refusal("invalid-options", "Choose either --app or --new-apps.")
    chosen, package, _, _ = app_config(args.app)
    assignment = None
    if not args.default:
        if not args.runtime:
            raise transactions.Refusal("runtime-choice-required", "Give a Runtime or use --default to clear the preference.")
        tool, desc = session_runtime("library-profile", args.runtime)
        assignment = {"path": tool, "tool_id": desc["tool_id"]}
    elif args.runtime:
        raise transactions.Refusal("runtime-choice-required", "Use either a Runtime or --default.")
    with transactions.locked(chosen, package, write=True) as root:
        directory, config, _ = fmt.load_app(root, package, verify=True)
        transactions.ensure_selected(chosen)
        legacy = config.get("standalone_tool")
        if assignment and isinstance(legacy, dict):
            legacy = {key: value for key, value in legacy.items() if key != "runtime_fingerprint"}
            legacy.update(assignment)
        else:
            legacy = assignment
        fmt.atomic_json(directory / "config.json", dict(config, preferred_runtime=assignment, standalone_tool=legacy))
    return {"package": package, "preferred_runtime": assignment}


def launch(args, apply=False):
    if apply and (args.dry_run or args.yes or args.expect or args.accept_unverified or args.obb
                  or args.replace_same_version):
        raise transactions.Refusal("invalid-options", "Preview and verify the APK during staging, before using --now.")
    app = args.file if apply else args.app
    chosen, package, config, file = app_config(app)
    tool, desc = app_runtime(config, getattr(args, "runtime", None), "launch-checked-revision")
    if not apply and getattr(args, "json", False) and "launch-json" not in desc["capabilities"]:
        raise transactions.Refusal("runtime-capability", "Use plain output or choose a Runtime with structured launches.")
    with transactions.locked(chosen, package) as root:
        _, current, checked = fmt.load_app(root, package, verify=True)
        if current != config or file != checked:
            raise transactions.Refusal("app-changed", "The Library app changed while choosing its Runtime. Try again.")
        candidate = fmt.load_candidate(checked.parent, current, verify=True)
    entry, problem = runtime.entry_point(tool)
    if problem:
        raise RuntimeFailure(problem)
    command = [entry, "launch", "--package", package, "--expect-library", chosen[1],
               "--expect-revision", current["revision"], "--expect-candidate",
               candidate["config"]["revision"] if candidate and not candidate["rejected"] else ""]
    if args.json and "launch-json" in desc["capabilities"]:
        command.append("--json")
    if apply:
        command.append("--apply-only")
    if args.json and "--json" not in command:
        raise transactions.Refusal("runtime-capability", "Use plain output or choose a Runtime with structured launches.")
    return subprocess.call(command + ["--", str(file)])


def sessions(args):
    tool, _ = session_runtime("sessions", getattr(args, "runtime", None))
    rows = require_ok(runtime.call(tool, ["sessions"], 30))["sessions"]
    if args.command == "stop":
        matches = [row for row in rows if row.get("manageable") is True and row.get("state") == "running"]
        if not args.all:
            chosen, package, _, _ = app_config(args.app)
            profile = str(chosen[0] / fmt.PROFILES / package)
            matches = [row for row in matches if row.get("data") == profile]
            transactions.ensure_selected(chosen)
        for row in matches:
            require_ok(runtime.call(tool, ["stop", row["id"]], 120))
        return {"stopped": [row["id"] for row in matches]}
    if args.session_command == "info":
        matches = [row for row in rows if args.session in (row.get("id"), row.get("name"))]
        if len(matches) != 1:
            raise transactions.Refusal("session-not-found", "Use an exact session name or ID shown by 'leptron session list'.")
        return {"session": matches[0]}
    return {"sessions": rows}


def sharing(args):
    action = args.config_command
    if action == "share" and args.defaults:
        if args.app or args.name or args.path or args.writable:
            raise transactions.Refusal("invalid-options", "Use --defaults on its own to list suggested folders.")
        return {"defaults": list(fmt.DEFAULTS)}
    if not args.app or action == "share" and (not args.name or not args.path):
        raise transactions.Refusal("invalid-options", "Specify the app, and a name and path for a new share.")
    chosen, package, _, _ = app_config(args.app)
    with transactions.locked(chosen, package, write=action != "show") as root:
        directory, config, _ = fmt.load_app(root, package)
        value = fmt.share_config(config)
        if action != "show":
            original = value.get("custom", [])
            custom = [item for item in original if item["name"].casefold() != args.name.casefold()]
            if action == "share":
                source = Path(args.path).expanduser().absolute()
                fmt.real_dir(source)
                record = {"name": args.name, "path": str(source), "read_only": not args.writable}
                if not fmt.custom_share(record) or args.name in (".", "..") or "\\" in args.name:
                    raise transactions.Refusal("invalid-share", "Choose a simple folder name and an absolute path.")
                if library_overlap(source, root):
                    raise transactions.Refusal("invalid-share", "Shared folders must be separate from this Library.")
                custom.append(record)
            value = dict(value, custom=custom)
            if value != config.get("shared_folders", {}):
                transactions.ensure_selected(chosen)
                fmt.atomic_json(directory / "config.json", dict(config, shared_folders=value))
    return {"package": package, "shared_folders": value, "preferred_runtime": preference(config)}


def library_overlap(first, second):
    return first == second or first in second.parents or second in first.parents


def profiles(args):
    action = args.profile_command
    if action == "list":
        report = catalogue.read()
        root = Path(report["library"]["path"])
        result = []
        for item in report["apps"]:
            canonical = root / fmt.PROFILES / item["package"]
            recorded = item["android_installation"]["records"]
            if fmt.exists(canonical):
                kept = fmt.exists(canonical / ".lepton-retained.json")
                result.append({"package": item["package"], "profile": str(canonical), "kind": "retained" if kept else "canonical",
                               "state": "present" if not canonical.is_symlink() else "unsafe"})
            result.extend(dict(row, package=item["package"], kind="recorded")
                          for row in recorded if row["profile"] != str(canonical))
        # Retained canonical directories can outlive their app entry.
        base = root / fmt.PROFILES
        if base.is_dir() and not base.is_symlink():
            present = {item["package"] for item in report["apps"]}
            for item in sorted(base.iterdir()):
                if item.name not in present and fmt.PACKAGE.fullmatch(item.name):
                    kept = fmt.exists(item / ".lepton-retained.json")
                    result.append({"package": item.name, "profile": str(item), "kind": "retained" if kept else "unassociated",
                                   "state": "unsafe" if item.is_symlink() else "present"})
        kept_state = "local-marker-only"
        if args.kept or args.runtime:
            try:
                tool, _ = session_runtime("profile-retention", args.runtime)
                checked = require_ok(runtime.call(tool, ["profile-retention", "list", "--library", root,
                                                         "--library-id", report["library"]["id"]], 90))["profiles"]
            except (transactions.Refusal, RuntimeFailure):
                if args.runtime:
                    raise
            else:
                kept_state = "checked"
                paths = {item["profile"] for item in checked}
                result = [item for item in result if item["profile"] not in paths] + [
                    item for item in checked if item["state"] != "active"]
        if args.kept:
            result = [item for item in result if item["kind"] == "retained"]
        return {"profiles": result, "retention_evidence": kept_state}

    wanted = getattr(args, "runtime", None)
    library_root, identity, _ = transactions.selection()
    common = ["--library", library_root]
    if action in {"backups", "restore", "delete-backup"}:
        capability = "profile-backup" if action != "backups" else "migrate"
        tool, _ = session_runtime(capability, wanted)
        if action == "delete-backup":
            command = ["profile", "delete-backup", "--backup-id", args.backup, *common]
        elif action == "restore":
            command = ["profile", "restore-backup", "--backup-id", args.backup, *common]
        else:
            command = ["migrate", "backups", *common]
            if args.app is not None:
                _, package = transactions.resolve(args.app)
                command.extend(["--package", package])
    else:
        raw = getattr(args, "app", None)
        if action in {"info", "inspect", "reconstruct"} and discovery.looks_like_path(raw):
            profile = Path(raw).expanduser().absolute()
            package = getattr(args, "package", None)
        else:
            chosen, package, _, _ = app_config(raw)
            profile = chosen[0] / fmt.PROFILES / package
        capability = {"info": "profile-status", "inspect": "profile-inspect",
                      "reconstruct": "profile-reconstruct", "copy": "profile-copy-checked", "backup": "profile-backup",
                      "migrate": "migrate", "repair": "recover-base", "reset": "reset"}[action]
        tool, _ = session_runtime(capability, wanted)
        if action in {"info", "inspect", "reconstruct"}:
            command = ["profile", "status" if action == "info" else action, "--profile", profile, *common]
            if action != "info":
                if package:
                    command.extend(["--package", package])
                for item in args.source_runtime:
                    command.extend(["--source-runtime", item])
                if action == "reconstruct":
                    if args.backup:
                        command.extend(["--backup", args.backup])
                    if args.accept_asserted:
                        command.append("--accept-asserted")
                    if args.undo:
                        command.append("--undo")
        elif action == "copy":
            command = ["profile", "copy", "--checked", "--package", package, "--from", args.source, *common]
            if args.replace:
                command.append("--replace-existing")
        elif action == "backup":
            command = ["profile", "backup", "--package", package, *common]
        elif action == "migrate":
            command = ["migrate", "apply" if args.yes and args.expect else "plan", "--package", package, *common]
            if args.accept_unverified:
                command.append("--accept-unverified")
        else:
            command = ["reset" if action == "reset" else "recover-base", "--profile", profile, *common]
    if getattr(args, "yes", False) and not (action == "migrate" and not args.expect):
        command.append("--yes")
    if action == "reset" and args.yes and not args.expect:
        raise transactions.Refusal("confirmation-required", "Preview this reset and confirm the returned digest.")
    if getattr(args, "expect", None) and action in {"copy", "reset", "backup", "restore", "delete-backup", "migrate"}:
        command.extend(["--expect", args.expect])
    return require_ok(runtime.call(tool, command, 1800))


def maintain(args, action):
    chosen, package, config, _ = app_config(args.app) if action != "repair" else (
        transactions.selection(), transactions.resolve(args.app)[1], {}, None)
    root = chosen[0]
    profile = root / fmt.PROFILES / package
    if not fmt.exists(profile):
        return transactions.act_on_app(args, action)
    wanted = getattr(args, "runtime", None)
    try:
        tool, _ = (app_runtime(config, wanted, "library-maintenance") if preference(config) or wanted
                   else session_runtime("library-maintenance"))
    except transactions.Refusal as exc:
        if exc.reason == "runtime-unavailable" and not wanted and not preference(config):
            return transactions.act_on_app(args, action)
        raise
    command = ["library-maintenance", action, "--library", root, "--library-id", chosen[1], "--package", package]
    if args.yes and not args.dry_run:
        command.append("--yes")
    if args.expect and not args.dry_run:
        command.extend(["--expect", args.expect])
    result = require_ok(runtime.call(tool, command, 1800))
    return dict(result, package=package, plan=result.get("digest") or args.expect or "")


def dependencies(tool, desc, extra=()):
    if "runtime-dependencies" not in (desc or {}).get("capabilities", []):
        return {"state": "unknown", "reason": "runtime-capability"}
    from leptron import library
    command = ["runtime-dependencies", *extra]
    for identity, path in sorted(library.known(settings.load()).items()):
        command.extend(["--library-ref", path, identity])
    return require_ok(runtime.call(tool, command, 1800))


def remove_runtime(args):
    # Removing several at once needs a joint dependency calculation. A
    # per-installation preview can safely authorise one removal at a time.
    if len(args.runtimes) != 1:
        raise transactions.Refusal("remove-individually", "Preview and remove each Runtime individually.")
    tool, desc = session_runtime("runtime-dependencies", args.runtimes[0])
    command = ["--remove"]
    if args.yes and not args.dry_run:
        command.append("--yes")
    if args.expect and not args.dry_run:
        command.extend(["--expect", args.expect])
    if "--yes" not in command:
        return dependencies(tool, desc, command)
    with settings.edit():
        default = settings.new_apps_runtime()
        if default and (default.get("path") == tool or default.get("tool_id") == desc["tool_id"]):
            raise transactions.Refusal("runtime-preferred", "Change the Runtime selected for new apps first.")
        require_ok(runtime.verify(tool))
        return dependencies(tool, desc, command)


def free_previous(args):
    requested = Path(args.previous).expanduser().absolute()
    found = discovery.discover()
    if not any(row["root"] == str(requested) and row["reason"] == "previous-copy" and row["place"] == "standalone"
               for row in found["runtimes"]):
        raise transactions.Refusal("unknown-runtime", "Name one standalone previous copy from the storage report.")
    tool, desc = session_runtime("runtime-previous-removal", args.runtime)
    command = ["--remove", "--previous", str(requested)]
    if args.yes and not args.dry_run:
        command.append("--yes")
    if args.expect and not args.dry_run:
        command.extend(["--expect", args.expect])
    with settings.edit():
        return dependencies(tool, desc, command)


def free_base(args):
    if not fmt.DIGEST.fullmatch(args.base):
        raise transactions.Refusal("invalid-base", "Use the full Android Base ID.")
    chosen = transactions.selection()
    tool, _ = session_runtime("base-remove-checked", args.runtime)
    command = ["base", "remove", chosen[0] / ".lepton/bases", args.base, "--checked", "--library-id", chosen[1]]
    if args.yes and not args.dry_run:
        command.append("--yes")
    if args.expect and not args.dry_run:
        command.extend(["--expect", args.expect])
    transactions.ensure_selected(chosen)
    return require_ok(runtime.call(tool, command, 1800))


def retention(args):
    chosen = transactions.selection()
    if args.command == "uninstall":
        _, package, config, _ = app_config(args.app)
        action = "uninstall-delete" if args.delete_data else "uninstall"
    else:
        raw = args.backup if args.profile_command == "restore" else args.app
        package = Path(raw).name
        if raw not in (package, str(chosen[0] / fmt.PROFILES / package)) or not fmt.PACKAGE.fullmatch(package):
            raise transactions.Refusal("invalid-profile", "Use the package ID or exact canonical App Profile path.")
        action = args.profile_command
        config = {}
        if action == "restore":
            _, resolved, config, _ = app_config(args.target_app)
            if resolved != package:
                raise transactions.Refusal("profile-ownership-unknown", "Choose the app this retained profile belongs to.")
    wanted = args.runtime
    tool, _ = (app_runtime(config, wanted, "profile-retention") if preference(config) or wanted
               else session_runtime("profile-retention"))
    transactions.ensure_selected(chosen)
    command = ["profile-retention", action, "--library", chosen[0], "--library-id", chosen[1], "--package", package]
    if args.yes and not getattr(args, "dry_run", False):
        command.append("--yes")
    if args.expect and not getattr(args, "dry_run", False):
        command.extend(["--expect", args.expect])
    return require_ok(runtime.call(tool, command, 1800))


def batch_cleanup(args, action):
    from argparse import Namespace
    chosen = transactions.selection()
    with transactions.locked(chosen, None) as root:
        if action == "uninstall":
            packages = [item.name for item in fmt.app_entries(root)]
        else:
            base = root / fmt.PROFILES
            if fmt.exists(base):
                fmt.real_dir(base)
            packages = sorted(item.name for item in base.iterdir()
                              if fmt.PACKAGE.fullmatch(item.name) and fmt.exists(item / ".lepton-retained.json")
                              and not fmt.exists(root / item.name)) if fmt.exists(base) else []
    planned = []
    for package in packages:
        options = Namespace(command="uninstall" if action == "uninstall" else "profile", profile_command=action,
                            app=package, delete_data=False, runtime=args.runtime, yes=False, expect=None)
        planned.append((options, retention(options)))
    plan = {"library": str(root), "action": action, "entries": [item for _, item in planned]}
    result = {**plan, "plan": transactions.plan_digest([chosen, plan])}
    if not planned or not args.yes or args.dry_run:
        return result
    if args.expect != result["plan"]:
        raise transactions.Refusal("plan-changed", "Review the current cleanup preview before confirming.", **result)
    applied = []
    for options, preview in planned:
        options.yes, options.expect = True, preview["digest"]
        try:
            transactions.ensure_selected(chosen)
            applied.append(retention(options))
        except (RuntimeFailure, ValueError, OSError) as exc:
            raise transactions.Refusal("cleanup-incomplete", f"Cleanup stopped at {options.app}: {exc}",
                                       completed=applied, **result) from exc
    return dict(result, completed=applied)


def remove_library(args):
    from leptron import library
    chosen = transactions.selection()
    with transactions.locked(chosen, None, write=True, allow_missing=True) as root:
        only = root / fmt.MARKER
        remaining = sorted(item.name for item in root.iterdir() if item != only)
        result = {"library": str(root), "remaining": remaining,
                  "plan": transactions.plan_digest([chosen, remaining, fmt.sha256(only)])}
        if args.dry_run or not args.yes:
            return result
        if args.expect != result["plan"]:
            raise transactions.Refusal("plan-changed", "Review the Library removal preview again.", **result)
        if remaining:
            raise transactions.Refusal("library-not-empty", "Preserve or remove the listed contents explicitly first.", **result)
        with settings.edit() as state:
            if library.selected(state) != {"path": str(root), "id": chosen[1]}:
                transactions.ensure_selected(chosen)
            history = library.known(state)
            history.pop(chosen[1], None)
            only.unlink()
            fmt.sync_dir(root)
            state.pop("library_selection", None)
            state["known_libraries"] = history
    return dict(result, state="removed")
