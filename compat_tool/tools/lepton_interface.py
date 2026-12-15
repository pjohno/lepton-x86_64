# SPDX-License-Identifier: MIT
"""lepton-runtime: the stable interface of one installed Lepton tool.

TOOL_ROOT/lepton-runtime runs this file. It is how anything outside the tool
(Leptron, scripts, people) inspects, verifies and launches it, and maintains
the profiles it runs, without knowing the tool's internal files, which keep
moving. Nothing here reads Leptron's settings or writes its preferences.

Output: human text on stderr; with --json, exactly one JSON object on
stdout. Every result has "status"; a refusal also has a stable "reason".
Exit codes: 0 ok, 1 error, 2 usage, 3 refused, 4 busy, 5 confirmation
required. Callers check interface.major and use interface.minor and
capabilities for optional operations; unknown fields are ignored.
"""
import argparse
import contextlib
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import lepton_host as host  # noqa: E402
import lepton_library_core as core  # noqa: E402
import lepton_runtime as runtime  # noqa: E402

INTERFACE = {"major": 1, "minor": 2}
# 1.1 added describe-1.1 (android.release, translator_info, location) and
# library-profile (a Library app always launches with its own profile).
CAPABILITIES = ("describe", "verify", "check", "launch", "launch-profile", "launch-apply-only", "launch-reset",
                "launch-recover-base", "launch-shared-folders", "profile-status", "profile-copy", "reset",
                "recover-base", "recover-base-source", "base-remove", "sessions", "stop", "migrate",
                "describe-1.1", "library-profile", "profile-inspect", "profile-reconstruct", "profile-reconstruct-undo")
TRANSLATOR_NAMES = {"leptronator": "Leptronator", "ndk": "Google NDK translation"}

OK, ERROR, USAGE, REFUSED, BUSY, CONFIRM = 0, 1, 2, 3, 4, 5
BUSY_REASONS = {"busy", "base-busy", "locked"}


class Refusal(Exception):
    def __init__(self, reason, message, code=REFUSED, **fields):
        super().__init__(message)
        self.reason, self.code, self.fields = reason, code, fields


class Usage(Exception):
    pass


def log(message):
    print(message, file=sys.stderr)


def compat_tool():
    return HERE.parent


def tool_root():
    return compat_tool().parent


def refused_from(result):
    reason = result.get("reason") or "refused"
    raise Refusal(reason, result.get("message") or reason, BUSY if reason in BUSY_REASONS else REFUSED,
                  **{key: value for key, value in result.items() if key not in ("status", "reason", "message")})


def profile_path(value):
    if not value:
        raise Usage("--profile is required")
    path = Path(os.path.abspath(os.path.expanduser(value)))
    if path in (Path("/"), Path.home()):
        raise Refusal("profile", f"{path} cannot be a profile. Nothing was changed.")
    return path


def library_of(profile, given=None, *, namespace=True):
    """(library root or None, managed): the library a profile belongs to. An
    explicit ROOT must hold a valid marker. Otherwise a leptron run profile
    (ROOT/compatdata/PACKAGE) belongs to the library around it, and a Steam
    profile to the library its own receipt records, while that library's
    marker still names it. No settings are read."""
    if given:
        root = Path(os.path.abspath(os.path.expanduser(given)))
        try:
            core.check_marker(root)
        except core.InvalidMarker as exc:
            raise Refusal("library", str(exc)) from None
        return root, True
    profile = Path(profile)
    if profile.parent.name == core.PROFILES and core.marker_id(profile.parent.parent):
        return profile.parent.parent, True
    with contextlib.suppress(OSError, ValueError, AttributeError):
        import lepton_reset
        recorded = json.loads(lepton_reset.read_small(profile / "baked" / lepton_reset.RECEIPT, 1 << 20,
                                                     namespace=namespace)
                              or "{}").get("library") or {}
        location = recorded.get("path")
        if isinstance(location, str) and core.marker_id(Path(location)) == recorded.get("id"):
            return Path(location), True
    return None, False


# ---------------------------------------------------------------- describe, verify

def android_release(fingerprint):
    """"14" from BRAND/PRODUCT/DEVICE:RELEASE/ID/INCREMENTAL:TYPE/TAGS."""
    parts = str(fingerprint or "").split(":")
    release = parts[1].split("/")[0] if len(parts) == 3 else ""
    return release or None


def translator_info(name):
    """{name, version, revision} of the ARM64 Translator, or None without one.
    Bundles record no translator version yet; the Leptronator source revision
    comes from the payload's provenance record when present."""
    if name not in TRANSLATOR_NAMES:
        return None
    revision = None
    if name == "leptronator":
        with contextlib.suppress(OSError, UnicodeDecodeError):
            text = (compat_tool() / "leptronator-provenance/payload-PROVENANCE.txt").read_text()[:65536]
            for line in text.splitlines():
                key, _, value = line.strip().partition("=")
                if key == "leptronator" and value.split()[-1:]:
                    candidate = value.split()[-1]
                    if len(candidate) == 40 and all(c in "0123456789abcdef" for c in candidate):
                        revision = candidate
                    break
    return dict(name=TRANSLATOR_NAMES[name], version=None, revision=revision)


def location():
    """Where this tool is installed, as far as the tool itself can tell:
    "steam" (self-registered in Steam's folder), "standalone" (Lepton's
    standalone folder) or "other". External Steam registrations are found by
    the caller, which reads Steam's folder."""
    root = tool_root()
    if root.parent.name == "compatibilitytools.d" and (root / "compatibilitytool.vdf").is_file() \
            and root.parent != host.data_home() / "lepton/compatibilitytools.d":
        return "steam"
    with contextlib.suppress(OSError):
        if os.path.realpath(root.parent) == os.path.realpath(host.data_home() / "lepton/compatibilitytools.d"):
            return "standalone"
    return "other"


def describe(_args):
    ident = runtime.identity(compat_tool(), log=log)
    meta = runtime.tool_metadata(compat_tool())
    bundle = {}
    with contextlib.suppress(OSError, ValueError):
        bundle = json.loads((tool_root() / "BUNDLE.json").read_text())
    manifest = ident.get("manifest") or {}
    steam = tool_root().parent.name == "compatibilitytools.d" and (tool_root() / "compatibilitytool.vdf").is_file()
    android = {key: manifest.get(key) for key in ("android_fingerprint", "sdk", "security_patch") if key in manifest}
    android["release"] = android_release(android.get("android_fingerprint"))
    return dict(status="ok", interface=INTERFACE, capabilities=list(CAPABILITIES),
                product=bundle.get("product") or "lepton-x86_64", version=bundle.get("bundle_id"),
                tool_id=meta["tool_id"], display_name=meta["display_name"], root=str(tool_root()),
                image_id=ident["image_id"], base_id=ident["base_id"], android=android,
                variant=bundle.get("variant"), translator=bundle.get("translator"),
                translator_info=translator_info(bundle.get("translator")), location=location(),
                steam_registered=steam)


def verify(_args):
    problems = runtime.verify_tool(compat_tool(), log=log)
    if problems:
        raise Refusal("modified", "; ".join(problems), problems=problems)
    return dict(status="ok", message=f"{tool_root()}: canonical installation, matches its installation record")


# ---------------------------------------------------------------- check, profile status

def check(args):
    """Read-only: may this tool run the profile? Changes nothing."""
    profile = profile_path(args.profile)
    library, managed = library_of(profile, args.library)
    existing = runtime.unpinned_data(profile) or os.path.lexists(profile / "baked" / runtime.PROFILE_JSON)
    result = runtime.launch_check(profile, compat_tool(), args.package, str(library) if library else None,
                                  core.marker_id(library) if library else None, existing=existing, log=log,
                                  managed=managed)
    if result["status"] in ("ok", "new"):
        return dict(result, library=str(library) if library else None)
    if result.get("reason") == "image" and library and args.package:
        import lepton_migrate as migrate
        try:
            plan = migrate.plan(library, args.package, str(tool_root()))
        except (migrate.Refused, runtime.RuntimeError_, ValueError, OSError) as exc:
            result = dict(result, migration=str(exc))
        else:
            raise Refusal("migration-required", result["message"], plan=plan, digest=migrate.plan_digest(plan),
                          classification=plan.get("classification"))
    refused_from(result)


def profile_status(args):
    profile = profile_path(args.profile)
    library, managed = library_of(profile, args.library)
    data = runtime.read_profile(profile)
    result = dict(status="ok", profile=str(profile), library=str(library) if library else None, metadata=data,
                  unsupported=bool(not data and runtime.unpinned_data(profile)))
    if data:
        try:
            store, kind = runtime.base_store_of(profile, data, str(library) if library else None, managed)
            result["base"] = dict(runtime.check_base(store, data["runtime"]["base_id"]), store=str(store), kind=kind)
        except runtime.BaseError as exc:
            result["base"] = dict(status=exc.reason, message=str(exc))
    try:
        with runtime.profile_lock(profile):
            result["busy"] = False
    except runtime.RuntimeError_:
        result["busy"] = True
    try:
        result["containers"] = runtime.containers_using(profile)
    except runtime.RuntimeError_ as exc:
        result["containers"] = None
        result["containers_problem"] = str(exc)
    return result


# ---------------------------------------------------------------- launch

def launch(args):
    """Start TARGET with this tool, as Steam would: Steam's environment for
    a non-Steam shortcut, then the tool's own entry point. Replaces this
    process; the launch's exit status is the result."""
    target = args.target
    library_app = library_app_of(target)
    package = args.package or (library_app[1] if library_app else package_of(target))
    if not core.PACKAGE.fullmatch(package or ""):
        raise Refusal("package", f"Cannot read a valid Android package name from {target}. Nothing was changed.")
    appid = args.app_id if args.app_id is not None else host.standalone_appid(package)
    if library_app:
        # A Library app has one App Profile for every launch (decision 141).
        root, recognised = library_app
        if package != recognised:
            raise Refusal("package", f"{target} is the Library app {recognised}, not {package}. Nothing was changed.")
        canonical = root / core.PROFILES / package
        if args.profile and os.path.realpath(profile_path(args.profile)) != os.path.realpath(canonical):
            raise Refusal("library-profile",
                          f"{package} is a Library app: it always uses its own App Profile, {canonical}. "
                          f"Another profile ({args.profile}) is not used for launches; to bring its data into "
                          "the Library app, copy or import it. Nothing was changed.")
        profile = canonical
    else:
        profile = profile_path(args.profile) if args.profile else host.standalone_root() / package
    shaders = Path(args.shader_cache) if args.shader_cache else host.standalone_shaders() / package
    import lepton_launch
    try:
        for directory in (profile.parent, profile, shaders):
            lepton_launch.make_private_dir(directory, check_acl=directory != profile.parent)
    except lepton_launch.Refused as exc:
        raise Refusal("profile", str(exc)) from None
    environment = {key: value for key, value in os.environ.items()
                   if key not in ("STEAM_COMPAT_INSTALL_PATH", "STEAM_COMPAT_LIBRARY_PATHS", "LEPTON_STANDALONE_PROFILE",
                                  "LEPTON_LIBRARY_APPLY_ONLY", "LEPTON_RESET_APP_DATA", "LEPTON_RECOVER_BASE")}
    # Internal to this tool: the profile is the caller's explicit choice.
    environment.update(LEPTON_STANDALONE_PROFILE="1", SteamAppId=str(appid), STEAM_COMPAT_DATA_PATH=str(profile),
                       STEAM_COMPAT_SHADER_PATH=str(shaders),
                       STEAM_FOSSILIZE_DUMP_PATH=str(shaders / "fozpipelinesv6/steamapp_pipeline_cache"))
    if args.apply_only:
        environment["LEPTON_LIBRARY_APPLY_ONLY"] = "true"
    if args.reset:
        environment["LEPTON_RESET_APP_DATA"] = "true"
    if args.recover_base:
        environment["LEPTON_RECOVER_BASE"] = "true"
    if args.shared_folders is not None:
        environment["LEPTON_SHARED_FOLDERS"] = args.shared_folders
    entry = compat_tool() / "lepton-x86_64-entry"
    os.chdir(profile)
    sys.stdout.flush()
    os.execve(str(entry), [str(entry), "waitforexitandrun", "--", target], environment)


def library_app_of(target):
    """(library root, package) when TARGET is a Library app's APK, else None."""
    try:
        return core.recognise(target)
    except core.Missing as exc:
        raise Refusal("package", str(exc)) from None
    except core.InvalidMarker as exc:
        raise Refusal("library", str(exc)) from None


def package_of(target):
    """The package name of an APK or APKM, read with the tool's extractor."""
    extractor = compat_tool() / "liblepton/apk_extractor/bin/apk-info-extractor"
    if not os.access(extractor, os.X_OK):
        raise Refusal("tool", f"This tool has no APK extractor ({extractor}); pass --package. Nothing was changed.")
    import subprocess
    import tempfile
    import zipfile
    with tempfile.TemporaryDirectory() as temp:
        apk = target
        if target.lower().endswith(".apkm"):
            apk = os.path.join(temp, "base.apk")
            try:
                with zipfile.ZipFile(target) as archive, archive.open("base.apk") as source, open(apk, "wb") as out:
                    out.write(source.read())
            except (OSError, KeyError, zipfile.BadZipFile) as exc:
                raise Refusal("package", f"Cannot read base.apk from {target}: {exc}. Nothing was changed.") from None
        result = subprocess.run([str(extractor), "--print-app-id", apk], capture_output=True, text=True)
        return result.stdout.strip() if result.returncode == 0 else None


# ---------------------------------------------------------------- reset, recover, base removal

def reset(args):
    """Reset a profile now, as LEPTON_RESET_APP_DATA does at launch: Android's
    data goes; shared storage outside Android/, the pin and the fingerprint
    stay. Without --yes only the plan is shown (exit 5)."""
    import lepton_reset
    profile = profile_path(args.profile)
    library, _ = library_of(profile, args.library)
    busy = [pid for pid, cwd, data, _name in host.processes()
            if (data and os.path.realpath(data) == str(profile)) or (cwd and host.inside(cwd, profile))]
    if busy:
        raise Refusal("busy", f"A process ({busy[0]}) is using {profile}. Quit the game first. Nothing was changed.",
                      BUSY)
    with host.launcher_lock(), runtime.profile_lock(profile), \
            _environment(LEPTON_RESET_APP_DATA="true"):
        plan = lepton_reset.reset_plan(profile, keep=(), library_root=library)
        if plan is None:
            return dict(status="ok", plan=None, messages=[], message="Nothing of Lepton's is in this folder.")
        if not args.yes or (args.expect and args.expect != plan.digest):
            if args.expect and args.expect != plan.digest:
                raise Refusal("changed", "The reset plan changed since it was confirmed. Review it again; nothing "
                              "was changed.", plan=plan.as_json())
            raise Refusal("confirmation-required", "Review the plan, then confirm with --yes.", CONFIRM,
                          plan=plan.as_json())
        messages = lepton_reset.carry_out(plan, lock_profiles=False)
    return dict(status="ok", plan=plan.as_json(), messages=messages)


@contextlib.contextmanager
def _environment(**values):
    saved = {key: os.environ.get(key) for key in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def recover_base(args):
    """Preserve a profile's pinned base again from an installed tool (or
    --source) with exactly that verified base. A damaged copy is set aside,
    never deleted; no other base is ever used."""
    profile = profile_path(args.profile)
    library, managed = library_of(profile, args.library)
    data = runtime.read_profile(profile)
    if not data:
        raise Refusal("unsupported" if runtime.unpinned_data(profile) else "new",
                      f"{profile} has no profile.json; there is no base to recover. Nothing was changed.")
    base_id = data["runtime"]["base_id"]
    try:
        store, kind = runtime.base_store_of(profile, data, str(library) if library else None, managed)
    except runtime.BaseError as exc:
        raise Refusal(exc.reason, str(exc)) from None
    found = runtime.check_base(store, base_id, full=True)
    if found["status"] == "ok":
        return dict(status="ok", base=found, message="The preserved Android base is complete and verified; "
                                                       "nothing to do.")
    current = None
    if args.source:
        source = Path(os.path.abspath(os.path.expanduser(args.source)))
        source = source / "compat_tool" if (source / "compat_tool").is_dir() else source
        current = runtime._current(runtime.tool_paths(source))
        if current is None or current["ident"]["base_id"] != base_id:
            raise Refusal("base-missing", f"{args.source} does not have the identical Android base {base_id[:12]}. "
                          "Nothing was changed.")
    else:
        current = runtime._current(runtime.tool_paths(compat_tool()))
    message = runtime.base_refusal(found, base_id, data, log, current=current)
    if not args.yes:
        raise Refusal("confirmation-required", message + " Confirm with --yes.", CONFIRM, base=found)
    with runtime.profile_lock(profile):
        try:
            runtime.recover_base(profile, data, str(library) if library else None, managed, current=current, log=log)
        except runtime.BaseError as exc:
            raise Refusal(exc.reason, str(exc)) from None
        runtime._record_base(profile, runtime.read_profile(profile), kind, "base recovered")
    return dict(status="ok", message="Recovered; the game can be launched again.",
                base=runtime.check_base(store, base_id))


def base_remove(args):
    """Delete one preserved base from STORE while no profile there pins it
    and no launch holds it."""
    store = Path(os.path.abspath(os.path.expanduser(args.store)))
    if not runtime.HEX64.fullmatch(args.base_id):
        raise Usage("BASE_ID must be a full base ID (64 hexadecimal digits)")
    users = []
    if store.name == runtime.PROFILE_BASES:
        candidates = [store.parent]
    elif store.parent.name == ".lepton" and core.marker_id(store.parent.parent):
        root = store.parent.parent
        candidates = sorted((root / core.PROFILES).glob("*")) if (root / core.PROFILES).is_dir() else []
        import lepton_reset
        index, owners, stale = {}, {}, []
        lepton_reset.library_receipts(root, {"id": core.marker_id(root), "path": str(root)}, index, owners, stale)
        candidates += [Path(path) for path in index]
    else:
        raise Refusal("store", f"{store} is not a profile's or an Android Library's base store. Nothing was changed.")
    for profile in candidates:
        with contextlib.suppress(runtime.RuntimeError_, OSError):
            data = runtime.read_profile(profile)
            if data and data["runtime"]["base_id"] == args.base_id:
                users.append(str(profile))
    if users:
        raise Refusal("in-use", f"Base {args.base_id[:12]} is pinned by {users[0]}. Nothing was changed.", users=users)
    path = store / args.base_id
    if not os.path.lexists(path):
        return dict(status="ok", message="Already gone.")
    if not args.yes:
        raise Refusal("confirmation-required", f"Delete the unused base {path}? Confirm with --yes.", CONFIRM)
    try:
        with runtime.base_lock(store, args.base_id, exclusive=True):
            runtime.remove_tree(path)
    except runtime.RuntimeError_ as exc:
        raise Refusal("base-busy", str(exc), BUSY) from None
    return dict(status="ok", message=f"Deleted {path}")


# ---------------------------------------------------------------- profile copy

def profile_copy(args):
    """Copy a profile into a library app's profile with its base preserved in
    the library (an import). Without --yes only the plan is shown (exit 5)."""
    import lepton_import
    root, _ = library_of(Path("/nonexistent"), args.library)
    try:
        plan = lepton_import.plan(root, args.package, source=os.path.abspath(os.path.expanduser(args.source)),
                                  replace_existing=args.replace_existing, discovered=[])
    except (ValueError, runtime.RuntimeError_) as exc:
        raise Refusal("import", str(exc)) from None
    if not args.yes:
        raise Refusal("confirmation-required", lepton_import.summary(plan) + "\nConfirm with --yes.", CONFIRM,
                      plan=plan)
    try:
        target = lepton_import.carry_out(root, plan, log=log)
    except (ValueError, runtime.RuntimeError_) as exc:
        raise Refusal("import", str(exc)) from None
    return dict(status="ok", profile=str(target), plan=plan)


def profile_reconstruction(args):
    import lepton_reconstruct as recovery

    requested = profile_path(args.profile)
    if requested.is_symlink():
        raise Refusal("profile", "Name the App Profile directory directly, rather than a symbolic link.")
    profile = requested.resolve()
    library, _ = library_of(profile, args.library, namespace=False)
    library = library.resolve() if library else None
    named = [Path(path).expanduser().resolve() for path in args.source_runtime]
    report = dict(profile=str(profile), library=str(library) if library else None, candidates=[], preserved_bases=[],
                  backups=[])
    applying = args.action == "reconstruct" and args.yes
    try:
        if getattr(args, "undo", False):
            if named or args.package or args.backup or args.accept_asserted:
                raise Usage("--undo takes only --profile, --library, --yes and --json")
            recovery.undo(profile, applying, report)
        elif applying:
            backup = Path(args.backup).expanduser().resolve() if args.backup else None
            recovery.reconstruct(profile, named, tool_root().resolve(), library, args.package, backup,
                                 args.accept_asserted, report, log)
        else:
            recovery.inspect(profile, named, tool_root().resolve(), library, args.package, report)
    except recovery.Refused as exc:
        report.update(verdict="refused", reasons=[str(exc)])
        raise Refusal(exc.reason, str(exc), BUSY if exc.reason == "busy" else REFUSED, inspection=report) from None
    if args.action == "reconstruct" and not applying:
        evidence = report.get("evidence")
        message = ("Review the reconstruction plan, then confirm with --yes." if evidence else
                   "Undo is available. Confirm with --yes.")
        if evidence and evidence["level"] == "asserted":
            message += " Asserted recovery also requires --accept-asserted and --backup PATH."
        raise Refusal("confirmation-required", (json.dumps(report, indent=2, sort_keys=True) + "\n" + message
                                                if not args.json else message), CONFIRM, inspection=report)
    return dict(status="ok", **report)


# ---------------------------------------------------------------- sessions

def sessions(_args):
    import lepton_stale_resources as stale
    try:
        return dict(status="ok", sessions=stale.inventory())
    except ValueError as exc:
        raise Refusal("podman", str(exc)) from None


def stop(args):
    import lepton_stale_resources as stale
    try:
        if not any(args.session in (row["id"], row["name"]) for row in stale.inventory()):
            raise Refusal("stop", f"No Lepton session named {args.session}; nothing was stopped. "
                          "List them with: lepton-runtime sessions")
        with contextlib.redirect_stdout(sys.stderr):
            stale.stop(args.session, all_=False, yes=True)
    except ValueError as exc:
        raise Refusal("stop", str(exc)) from None
    return dict(status="ok", message=f"Stopped {args.session}; app data is kept.")


# ---------------------------------------------------------------- migration

def migrate(args):
    import lepton_migrate as migration
    root, _ = library_of(Path("/nonexistent"), args.library)
    try:
        if args.action == "backups":
            return dict(status="ok", backups=migration.backups(root, args.package))
        if args.action == "recover":
            return dict(status="ok", result=migration.recover(root, args.package, log=log))
        if args.action == "restore":
            if not args.yes:
                raise Refusal("confirmation-required", f"Restore backup {args.key}? Confirm with --yes.", CONFIRM)
            return dict(status="ok", result=str(migration.restore(root, args.key, log=log)))
        plan = migration.plan(root, args.package, args.runtime or str(tool_root()))
        digest = migration.plan_digest(plan)
        summary = migration.summary(plan)
        if args.action == "plan":
            return dict(status="ok", plan=plan, digest=digest, summary=summary,
                        classification=plan.get("classification"))
        if args.expect != digest:
            raise Refusal("changed", "The migration plan changed since it was confirmed. Review it again; nothing "
                          "was changed.", plan=plan, digest=digest)
        if not args.yes:
            raise Refusal("confirmation-required", summary + "\nConfirm with --yes.", CONFIRM, plan=plan,
                          digest=digest)
        if plan.get("classification") == migration.UNVERIFIED and not args.accept_unverified:
            raise Refusal("unverified", summary + "\nThis migration is unverified; add --accept-unverified to "
                          "accept the risk. A backup is kept either way.", plan=plan, digest=digest)
        backup = migration.carry_out(root, plan, log=log, accept_unverified=True)
        return dict(status="ok", backup=str(backup), plan=plan)
    except migration.Refused as exc:
        raise Refusal("migration", str(exc)) from None


# ---------------------------------------------------------------- command line

def parser():
    top = argparse.ArgumentParser(prog="lepton-runtime", description=__doc__.split("\n\n")[0])
    top.add_argument("--json", action="store_true", help="print one JSON object on stdout")
    commands = top.add_subparsers(dest="command", required=True)

    def command(name, function, help_text):
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        sub.set_defaults(function=function)
        return sub

    command("describe", describe, "this tool's identity, interface version and capabilities")
    command("verify", verify, "whether the installed files are canonical (never repairs)")
    sub = command("check", check, "may this tool run a profile? (read-only)")
    sub.add_argument("--profile", required=True)
    sub.add_argument("--package")
    sub.add_argument("--library")
    sub = command("launch", launch, "start an app with this tool")
    sub.add_argument("--profile", help="the profile to use (default: the standalone profile of the package)")
    sub.add_argument("--shader-cache")
    sub.add_argument("--package", help="the app's package (default: read from TARGET)")
    sub.add_argument("--app-id", type=int, help="the AppID that names the container (default: derived)")
    sub.add_argument("--apply-only", action="store_true", help="install the library app's update, then stop")
    sub.add_argument("--reset", action="store_true", help="reset the profile's Android data first (confirmed)")
    sub.add_argument("--recover-base", action="store_true", help="recover a missing or damaged base (confirmed)")
    sub.add_argument("--shared-folders", help="LEPTON_SHARED_FOLDERS for this launch")
    sub.add_argument("target", help="the APK or APKM (a library app's for a library launch)")
    profile = command("profile", None, "profile status, copy, inspection and reconstruction")
    actions = profile.add_subparsers(dest="action", required=True)
    sub = actions.add_parser("status")
    sub.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    sub.add_argument("--profile", required=True)
    sub.add_argument("--library")
    sub.set_defaults(function=profile_status)
    sub = actions.add_parser("copy")
    sub.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    sub.add_argument("--from", dest="source", required=True)
    sub.add_argument("--library", required=True)
    sub.add_argument("--package", required=True)
    sub.add_argument("--replace-existing", action="store_true")
    sub.add_argument("--yes", action="store_true")
    sub.set_defaults(function=profile_copy)
    for action in ("inspect", "reconstruct"):
        sub = actions.add_parser(action, help="inspect recovery evidence" if action == "inspect" else
                                 "reconstruct missing or damaged profile metadata")
        sub.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
        sub.add_argument("--profile", required=True)
        sub.add_argument("--library")
        sub.add_argument("--package")
        sub.add_argument("--source-runtime", action="append", default=[], metavar="PATH",
                         help="installed or extracted Runtime root (repeatable)")
        sub.set_defaults(function=profile_reconstruction)
        if action == "reconstruct":
            sub.add_argument("--yes", action="store_true")
            sub.add_argument("--accept-asserted", action="store_true")
            sub.add_argument("--backup", help="complete profile copy to verify for asserted recovery")
            sub.add_argument("--undo", action="store_true")
    sub = command("reset", reset, "reset a profile's Android data")
    sub.add_argument("--profile", required=True)
    sub.add_argument("--library")
    sub.add_argument("--expect", help="the plan digest that was confirmed")
    sub.add_argument("--yes", action="store_true")
    sub = command("recover-base", recover_base, "recover a profile's missing or damaged base")
    sub.add_argument("--profile", required=True)
    sub.add_argument("--library")
    sub.add_argument("--source", help="a tool folder with the identical base (default: this and installed tools)")
    sub.add_argument("--yes", action="store_true")
    base = command("base", None, "preserved bases")
    actions = base.add_subparsers(dest="action", required=True)
    sub = actions.add_parser("remove")
    sub.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    sub.add_argument("store")
    sub.add_argument("base_id")
    sub.add_argument("--yes", action="store_true")
    sub.set_defaults(function=base_remove)
    command("sessions", sessions, "running and stopped Lepton containers")
    sub = command("stop", stop, "stop one session gracefully; app data is kept")
    sub.add_argument("session")
    sub = command("migrate", migrate, "plan, apply and undo migrations of library apps")
    sub.add_argument("action", choices=("plan", "apply", "backups", "restore", "recover"))
    sub.add_argument("--library", required=True)
    sub.add_argument("--package")
    sub.add_argument("--runtime", help="the destination tool (default: this one)")
    sub.add_argument("--expect")
    sub.add_argument("--accept-unverified", action="store_true")
    sub.add_argument("--key", help="restore: the backup")
    sub.add_argument("--yes", action="store_true")
    return top


def main(argv=None):
    top = parser()
    try:
        args = top.parse_args(argv)
    except SystemExit as exc:
        return USAGE if exc.code not in (0, None) else OK
    as_json = getattr(args, "json", False)
    try:
        if args.command == "migrate" and args.action in ("plan", "apply", "recover") and not args.package:
            raise Usage(f"migrate {args.action} needs --package")
        if args.command == "migrate" and args.action == "restore" and not args.key:
            raise Usage("migrate restore needs --key")
        if args.command == "migrate" and args.action == "apply" and not args.expect:
            raise Usage("migrate apply needs --expect DIGEST, from migrate plan")
        if args.command == "launch" and as_json:
            raise Usage("launch replaces this process; it has no JSON result")
        result, code = args.function(args), OK
    except Usage as exc:
        result, code = dict(status="error", reason="usage", message=str(exc)), USAGE
    except Refusal as exc:
        result = dict(exc.fields, status="refused" if exc.code != CONFIRM else "confirmation-required",
                      reason=exc.reason, message=str(exc))
        code = exc.code
    except host.Refused as exc:
        result, code = dict(status="refused", reason="refused", message=str(exc)), REFUSED
    except runtime.BaseError as exc:
        result = dict(status="refused", reason=exc.reason, message=str(exc))
        code = BUSY if exc.reason in BUSY_REASONS else REFUSED
    except runtime.RuntimeError_ as exc:
        text = str(exc)
        busy = "busy" in text.lower() or "in use" in text.lower()
        result = dict(status="refused", reason="busy" if busy else "runtime", message=text)
        code = BUSY if busy else REFUSED
    except (OSError, ValueError) as exc:
        result, code = dict(status="error", reason="error", message=str(exc)), ERROR
    if as_json:
        print(json.dumps(result, indent=2, sort_keys=True, default=str))
    elif result.get("message"):
        print(result["message"], file=sys.stderr if code else sys.stdout)
    elif code == OK:
        print(json.dumps(result, indent=2, sort_keys=True, default=str))
    return code


if __name__ == "__main__":
    sys.exit(main())
