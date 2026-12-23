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
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import lepton_host as host  # noqa: E402
import lepton_library_core as core  # noqa: E402
import lepton_runtime as runtime  # noqa: E402

INTERFACE = {"major": 1, "minor": 12}
# 1.1 added describe-1.1 (android.release, translator_info, location) and
# library-profile (a Library app always launches with its own profile).
# 1.4 added profile-other (list, set aside or delete a Library app's data
# outside its App Profile) and launch-start-fresh (a launch blocked by such
# data offers to delete it; LEPTON_RESET_APP_DATA deletes it too).
# 1.5 added describe-gapps: describe reports "gapps" (true when the bundle has
# Google apps, so it can open Google Play).
# 1.6 added profile-remove-unverified: after confirmation, delete a Library
# app's canonical App Profile whose ownership no Runtime can confirm.
# 1.7 added launch-google-sign-in (launch --google-sign-in installs the app,
# then opens the Play Store to sign in to Google in the app's own profile;
# Runtimes with Google apps only) and google-device-id (the profile's Google
# device ID, for Google's uncertified-device registration).
# 1.8 added runtime-remove-other: runtime-dependencies --target DIR runs the
# same checked removal for another installed, managed Runtime (an older one
# that cannot remove itself; decision 228).
# 1.9 added google-play-data-remove: list and, after a checked plan, delete
# the shared Android data of the old Google Play (Lepton) shortcut, which has
# no Library receipt (decision 230).
# 1.10 runtime-remove-switches: the removal plan names the Steam apps that
# use the Runtime (steam_selections), warns instead of refusing for profiles
# left without its image, and preserves never-preserved bases first, so a
# manager can switch apps and shortcuts and then remove (decision 232).
# 1.11 runtime-remove-leaves-references: Library apps that prefer the Runtime
# and Steam shortcuts that use it are warnings, not blockers. The person may
# remove a Runtime and choose another for them later (decision 233).
# 1.12 runtime-remove-never-blocked-by-checks: the person can always remove a
# Runtime. Only something running from it stops removal (its files are in
# use); every other finding is a warning that says what will happen
# (decision 193).
CAPABILITIES = ("describe", "verify", "check", "launch", "launch-profile", "launch-remembers-runtime",
                "launch-apply-only", "launch-reset",
                "launch-recover-base", "launch-shared-folders", "profile-status", "profile-copy", "reset",
                "recover-base", "recover-base-source", "base-remove", "sessions", "stop", "migrate",
                "describe-1.1", "library-profile", "profile-inspect", "profile-reconstruct", "profile-reconstruct-undo",
                "launch-apply-headless-profile", "profile-session-name", "launch-json", "launch-checked-revision",
                "library-maintenance", "profile-backup", "profile-retention", "runtime-dependencies",
                "runtime-remove-registered", "profile-copy-checked", "base-remove-checked", "runtime-previous-removal", "profile-other",
                "profile-remove-canonical", "launch-start-fresh", "uninstall-with-other-data", "describe-gapps",
                "profile-remove-unverified", "launch-google-sign-in", "google-device-id",
                "runtime-remove-other", "google-play-data-remove", "runtime-remove-switches",
                "runtime-remove-leaves-references", "runtime-remove-never-blocked-by-checks")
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
    return location_of(tool_root())


def location_of(root):
    """location() for the Runtime installed at ROOT."""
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
                steam_registered=steam, gapps=bundle.get("gapps") is True)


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


def google_device_id(args):
    import lepton_google
    profile = profile_path(args.profile)
    return dict(status="ok", profile=str(profile), google_apps=lepton_google.has_google_services(compat_tool()),
                device_id=lepton_google.device_id(profile))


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
    if args.google_sign_in:
        import lepton_google
        if args.apply_only or args.reset or args.recover_base:
            raise Usage("--google-sign-in cannot be combined with --apply-only, --reset or --recover-base")
        if not lepton_google.has_google_services(compat_tool()):
            raise Refusal("no-google-apps", "Google sign-in needs a Lepton Runtime with Google apps (GApps). "
                          "Nothing was changed.")
    appid = args.app_id if args.app_id is not None else host.standalone_appid(package)
    if library_app:
        # A Library app has one App Profile for every launch (decision 141).
        root, recognised = library_app
        if package != recognised:
            raise Refusal("package", f"{target} is the Library app {recognised}, not {package}. Nothing was changed.")
        canonical = root / core.PROFILES / package
        if args.expect_library and core.check_marker(root) != args.expect_library:
            raise Refusal("library-replaced", "Reconnect the selected Library before launching.")
        if args.profile and os.path.realpath(profile_path(args.profile)) != os.path.realpath(canonical):
            raise Refusal("library-profile",
                          f"{package} is a Library app: it always uses its own App Profile, {canonical}. "
                          f"Another profile ({args.profile}) is not used for launches; to bring its data into "
                          "the Library app, copy or import it. Nothing was changed.")
        profile = canonical
    else:
        if args.expect_library or args.expect_revision or args.expect_candidate is not None:
            raise Refusal("library", "The selected APK no longer belongs to this Library.")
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
                                  "LEPTON_LIBRARY_APPLY_ONLY", "LEPTON_RESET_APP_DATA", "LEPTON_RECOVER_BASE",
                                  "LEPTON_EXPECT_LIBRARY", "LEPTON_EXPECT_REVISION", "LEPTON_EXPECT_CANDIDATE",
                                  "LEPTON_GOOGLE_SIGNIN")}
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
    if args.google_sign_in:
        environment["LEPTON_GOOGLE_SIGNIN"] = "true"
    if args.expect_library:
        environment["LEPTON_EXPECT_LIBRARY"] = args.expect_library
    if args.expect_revision:
        environment["LEPTON_EXPECT_REVISION"] = args.expect_revision
    if args.expect_candidate is not None:
        environment["LEPTON_EXPECT_CANDIDATE"] = args.expect_candidate
    entry = compat_tool() / "lepton-x86_64-entry"
    os.chdir(profile)
    command = [str(entry), "waitforexitandrun", "--", target]
    if args.json:
        result = subprocess.run(command, env=environment, stdout=sys.stderr)
        if result.returncode:
            raise Refusal("launch-failed", "The Runtime did not complete this launch. See the Runtime log.", ERROR)
        return dict(status="ok", profile=str(profile), applied=args.apply_only)
    sys.stdout.flush()
    os.execve(str(entry), command, environment)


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
    if args.checked:
        return checked_base_remove(args, store)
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


def checked_base_remove(args, store):
    root = store.parent.parent
    if store != runtime.library_base_store(root):
        raise Refusal("base-store", "Select a Base in the Library's preserved Base store.")
    path = store / args.base_id
    core.real_dir(path)

    def inspect(locks=None):
        marker = core.check_marker(root)
        if marker != args.library_id:
            raise Refusal("library-replaced", "Reconnect the selected Library.")
        profiles = root / core.PROFILES
        if core.exists(profiles):
            core.real_dir(profiles)
        backups = root / ".lepton/backups"
        if core.exists(backups):
            core.real_dir(backups)
        candidates = {item for item in profiles.glob("*") if not item.name.startswith(".")}
        candidates.update(backups.glob("*/*"))
        blockers = []
        for directory in core.app_entries(root):
            try:
                for receipt in core.profile_receipts(directory):
                    profile = receipt.get("profile")
                    if not isinstance(profile, str) or not Path(profile).is_absolute():
                        raise ValueError("Invalid profile receipt")
                    candidates.add(Path(profile))
            except (OSError, ValueError):
                blockers.append(str(directory / ".profiles"))
        references = []
        for profile in sorted(candidates):
            try:
                core.real_dir(profile)
                if locks is not None:
                    locks.enter_context(runtime.profile_lock(profile))
                metadata = runtime.read_profile(profile)
                if runtime.unpinned_data(profile) or metadata and metadata.get("state") != "ready":
                    blockers.append(str(profile))
                if metadata and metadata["runtime"]["base_id"] == args.base_id:
                    references.append(str(profile))
            except (OSError, runtime.RuntimeError_):
                blockers.append(str(profile))
        verified = runtime.check_base(store, args.base_id, full=True, refresh_record=False)
        if verified["status"] != "ok":
            blockers.append(str(path))
        points, known = host.mount_points()
        if not known or any(host.inside(point, path) for point in points):
            blockers.append("Base mount state is unsafe or unavailable.")
        info = path.stat()
        return {"base": args.base_id, "path": str(path), "library": str(root), "id": marker,
                "identity": [info.st_dev, info.st_ino], "references": references, "blockers": blockers}

    with host.launcher_lock(), core.lock(root, True), contextlib.ExitStack() as locks:
        plan = inspect(locks if args.yes else None)
        preview = checked_plan(args, plan)
        if preview:
            return preview
        if plan["blockers"] or plan["references"]:
            raise Refusal("base-dependencies", "Resolve the reported Base references before deletion.", plan=plan)
        with runtime.base_lock(store, args.base_id, exclusive=True):
            if inspect() != plan:
                raise Refusal("changed", "The Base or its dependencies changed. Preview it again.")
            runtime.remove_tree(path)
    return dict(status="ok", state="removed", path=str(path))


# ---------------------------------------------------------------- profile copy

def profile_copy(args):
    """Copy a profile into a library app's profile with its base preserved in
    the library (an import). Without --yes only the plan is shown (exit 5)."""
    import lepton_import
    root, _ = library_of(Path("/nonexistent"), args.library)
    if not core.PACKAGE.fullmatch(args.package):
        raise Usage("Use the exact Library package ID.")
    directory = root / args.package
    core.real_dir(directory)
    with host.launcher_lock(), core.lock(root, False), core.lock(directory, True):
        try:
            plan = lepton_import.plan(root, args.package, source=os.path.abspath(os.path.expanduser(args.source)),
                                      replace_existing=args.replace_existing, discovered=[])
            if args.checked:
                source, destination = map(Path, (plan["source"], plan["target"]))
                plan["identities"] = [profile_identity(source), profile_identity(destination)]
                facts = {key: value for key, value in plan.items() if key not in ("backup", "size", "free")}
                preview = checked_plan(args, facts)
                if preview:
                    return dict(preview, summary=lepton_import.summary(plan))
            elif not args.yes:
                raise Refusal("confirmation-required", lepton_import.summary(plan) + "\nConfirm with --yes.", CONFIRM,
                              plan=plan)
            target = lepton_import.carry_out(root, plan, log=log, idle=_idle if args.checked else None)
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


def live_operation(metadata):
    """True while the Lepton process recorded in an unfinished operation runs."""
    pid = ((metadata or {}).get("operation") or {}).get("pid")
    if type(pid) is not int or pid <= 0:
        return False
    try:
        command = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False
    return b"lepton" in command


def _idle(profile, deleting=False):
    """Refuse unless PROFILE is this user's idle App Profile. DELETING allows
    what only blocks keeping or reusing data (decision 193): a linked baked
    folder (deletion never follows links), a damaged profile.json and an
    unfinished recovery whose Lepton process has ended."""
    core.real_dir(profile)
    if profile.stat().st_uid != os.getuid():
        raise Refusal("unsafe-profile", "This App Profile belongs to another user. Nothing was changed.")
    if (profile / "baked").is_symlink() and not deleting:
        raise Refusal("unsafe-profile", "Use an owned App Profile with a real Android data directory.")
    if not host.podman_available():
        raise Refusal("podman-unavailable", "Connect the Runtime's Podman store before changing an existing profile.")
    points, known = host.mount_points()
    if not known:
        raise Refusal("mounts-unknown", "The Runtime could not verify mount state. Retry with the storage connected.")
    if (runtime.containers_using(profile) or any(host.inside(point, profile) for point in points)
            or any(host.inside(cwd, profile) or host.inside(data, profile) for _, cwd, data, _ in host.processes())):
        raise Refusal("busy", "This App Profile is in use. Exit the application before maintenance.", BUSY)
    try:
        metadata = runtime.read_profile(profile)
    except runtime.RuntimeError_:
        if not deleting:
            raise
        return None
    if metadata and metadata.get("state") != "ready":
        if not deleting:
            raise Refusal("profile-recovery", "Finish the existing App Profile recovery before maintenance.")
        if live_operation(metadata):
            raise Refusal("busy", "A Lepton operation on this App Profile is still running. Wait for it to "
                          "finish, then try again.", BUSY)
    return metadata


def profile_identity(path):
    if not core.exists(path):
        return None
    core.real_dir(path)
    st = path.stat()
    data = runtime.read_profile(path) or {}
    return [st.st_dev, st.st_ino, data.get("profile_id"), data.get("runtime"), data.get("state")]


def owns_managed_profile(path, data, root, package, identity):
    app = (data or {}).get("app")
    if not isinstance(app, dict) or app.get("package") != package:
        return False
    if app.get("library_id") == identity:
        return True
    # Early managed profiles pinned their image and Base with a null Library
    # ID. Their Runtime-written installed receipt must independently agree
    # with the pin, the checked marker and the expected package.
    if app.get("library_id") is not None or (data.get("base") or {}).get("store") != "library":
        return False
    import lepton_reset
    with contextlib.suppress(OSError, ValueError):
        receipt = json.loads(lepton_reset.read_small(path / "baked" / lepton_reset.RECEIPT, 1 << 20) or "{}")
        return (isinstance(receipt, dict) and receipt.get("package") == package
                and receipt.get("library") == {"id": identity, "path": str(root)})
    return False


def checked_plan(args, plan):
    digest = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
    if args.expect and args.expect != digest:
        raise Refusal("changed", "The plan changed. Preview the operation again.", plan=plan, digest=digest)
    if not args.yes:
        return dict(status="ok", state="planned", plan=plan, digest=digest)
    if not args.expect:
        raise Refusal("confirmation-required", "Confirm the checked plan with --yes --expect DIGEST.",
                      CONFIRM, plan=plan, digest=digest)
    return None


def other_profiles(directory, canonical):
    """Profiles the app's receipts name besides CANONICAL that still exist.
    A receipt whose profile is gone records nothing that needs protecting."""
    return sorted({str(record["profile"]) for record in core.profile_receipts(directory)
                   if isinstance(record.get("profile"), str) and record["profile"] != str(canonical)
                   and os.path.lexists(record["profile"])})


def check_secondary_profiles(directory, canonical):
    others = other_profiles(directory, canonical)
    if others:
        raise Refusal("profile-ownership-unknown",
                      f"{directory.name} also has data outside its App Profile: {', '.join(others)}. Delete it "
                      f"with 'leptron profile remove PATH' (or 'lepton-runtime profile-other remove'), then try "
                      "again.", other_profiles=others)


def check_others_unused(directory, canonical):
    """Uninstalling leaves other data where it is; it must not be in use."""
    import lepton_other_profiles as others
    for path in other_profiles(directory, canonical):
        try:
            others.unused(path)
        except others.Busy as exc:
            raise Refusal("busy", str(exc), BUSY, other_profiles=[path]) from None
        except ValueError as exc:
            raise Refusal("profile-ownership-unknown", str(exc), other_profiles=[path]) from None


def profile_other(args):
    """List, set aside or delete a Library app's data outside its App Profile."""
    import lepton_other_profiles as others
    root, _ = library_of(Path("/nonexistent"), args.library)
    if not core.PACKAGE.fullmatch(args.package or ""):
        raise Usage("Use the exact Library package ID.")
    directory = root / args.package
    if args.action == "list":
        if core.check_marker(root) != args.library_id:
            raise Refusal("library-replaced", "Reconnect the selected Library.")
        with core.lock(root, False):
            return dict(status="ok", package=args.package,
                        profiles=others.find(root, args.package, args.library_id))
    if not args.profile:
        raise Usage(f"profile-other {args.action} needs --profile PATH")
    with host.launcher_lock(), core.lock(root, False), contextlib.ExitStack() as locks:
        if core.check_marker(root) != args.library_id:
            raise Refusal("library-replaced", "Reconnect the selected Library.")
        if core.exists(directory):
            core.real_dir(directory)
            locks.enter_context(core.lock(directory, True))
        wanted = os.path.realpath(os.path.expanduser(args.profile))
        rows = [row for row in others.find(root, args.package, args.library_id) if row["path"] == wanted]
        if not rows:
            raise Refusal("profile-unknown", f"{args.profile} is not data of {args.package} outside its App "
                          "Profile. List that data with 'profile-other list'.")
        row = rows[0]
        if args.action == "set-aside":
            if not core.exists(directory):
                raise Refusal("unknown-app", "Only a Library app's data can be set aside.")
            preview = checked_plan(args, {"action": "set-aside", "library": str(root), "id": args.library_id,
                                          "package": args.package, "profile": row["path"]})
            if preview:
                return dict(preview, profile=row)
            others.set_aside(root, args.package, row["path"])
            return dict(status="ok", state="applied", profile=row)
        plan = {"action": "remove", "library": str(root), "id": args.library_id, "package": args.package,
                "profile": row["path"], "identity": others.identity_of(row["path"]),
                "receipts": row["receipts"], "made_by": row["made_by"]}
        preview = checked_plan(args, plan)
        if preview:
            return dict(preview, profile=row)
        try:
            messages = others.discard(root, args.package, row)
        except others.Busy as exc:
            raise Refusal("busy", str(exc), BUSY) from None
    return dict(status="ok", state="applied", plan=plan, profile=row, messages=messages)


def library_maintenance(args):
    root, _ = library_of(Path("/nonexistent"), args.library)
    if not core.PACKAGE.fullmatch(args.package):
        raise Usage("Use the exact Library package ID.")
    directory = root / args.package
    profile = root / core.PROFILES / args.package
    core.real_dir(directory)
    with host.launcher_lock(), core.lock(root, False), core.lock(directory, True), runtime.profile_lock(profile):
        if core.check_marker(root) != args.library_id:
            raise Refusal("library-replaced", "Reconnect the selected Library.")
        check_secondary_profiles(directory, profile)
        _idle(profile)
        inode = profile.stat()
        plan = {"action": args.action, "library": str(root), "id": args.library_id, "package": args.package,
                "profile": [inode.st_dev, inode.st_ino]}
        if args.action == "repair":
            journal = directory / core.JOURNAL
            core.real_dir(journal)
            plan["pending"] = core.sha256(journal / "config.json")
            config = core.check_metadata(core.read_json(journal / "config.json"), args.package, "pending revision")
            candidates = (directory / (args.package + config["format"]), journal / (args.package + config["format"]))
            plan["apk"] = [core.sha256(path) if core.exists(path) else None for path in candidates]
            operation = lambda: core.commit_update(directory)
        else:
            _, config, apk = core.load_app(root, args.package, verify=True)
            plan["current"] = config
            plan["previous"] = core.restore_previous(directory, config, apk, dry_run=True)
            operation = lambda: core.restore_previous(directory, config, apk, dry_run=False)
        preview = checked_plan(args, plan)
        if preview:
            return preview
        _idle(profile)
        operation()
    return dict(status="ok", state="applied", plan=plan)


def checked_backup(root, item):
    target = Path(item["path"])
    if (not core.PACKAGE.fullmatch(item["package"]) or target.resolve() != target
            or target.parent != root / ".lepton/backups" / item["package"]):
        raise Refusal("unsafe-backup", "Use a backup stored in this Library's backup directory.")
    core.real_dir(target)
    if target.stat().st_uid != os.getuid():
        raise Refusal("unsafe-backup", "The backup must be owned by this user.")
    return target


def profile_backup(args):
    import lepton_migrate as migration
    import lepton_import
    root, _ = library_of(Path("/nonexistent"), args.library)
    if args.action == "restore-backup":
        with host.launcher_lock(), core.lock(root, True):
            def check(item, profile):
                backup = checked_backup(root, item)
                saved = _idle(backup)
                data = _idle(profile)
                marker = core.check_marker(root)
                if (not owns_managed_profile(backup, saved, root, item["package"], marker) or
                        data and not owns_managed_profile(profile, data, root, item["package"], marker)):
                    raise Refusal("backup-ownership-unknown", "The backup must belong to this Library App Profile.")
                store, _ = runtime.base_store_of(backup, saved, root, managed=True)
                if runtime.check_base(store, saved["runtime"]["base_id"])["status"] != "ok":
                    raise Refusal("backup-base", "Restore the backup's original Android Base first.")
                stats = [path.stat() for path in (profile, backup)]
                plan = {"action": args.action, "library": str(root), "marker": marker,
                        "backup": item["id"], "record": core.sha256(backup / "backup.json"),
                        "identity": [[st.st_dev, st.st_ino] for st in stats],
                        "runtime": (data or {}).get("runtime")}
                return checked_plan(args, plan)

            result = migration.restore(root, args.backup_id, log=log, check=check)
            return result if isinstance(result, dict) else dict(status="ok", replaced=str(result))
    if args.action == "backup":
        if not args.package or not core.PACKAGE.fullmatch(args.package):
            raise Usage("A Library package ID is required.")
        target = root / core.PROFILES / args.package
        backup_root = root / ".lepton/backups" / args.package
        if backup_root.resolve() != backup_root:
            raise Refusal("unsafe-backup", "The backup directory contains a symbolic link.")
    else:
        item = migration.find_backup(root, args.backup_id)
        target = checked_backup(root, item)
    core.real_dir(target)
    with host.launcher_lock(), core.lock(root, args.action == "delete-backup"), runtime.profile_lock(target):
        marker = core.check_marker(root)
        deleting = args.action == "delete-backup"
        data = _idle(target, deleting=deleting)
        st = target.stat()
        plan = {"action": args.action, "target": str(target), "marker": marker,
                "identity": [st.st_dev, st.st_ino], "runtime": (data or {}).get("runtime")}
        if args.action == "delete-backup":
            record = target / "backup.json"
            plan["record"] = core.sha256(record) if record.is_file() and not record.is_symlink() else None
            # An interrupted operation may still want this backup. Only a live
            # one blocks deletion; otherwise the plan names it (decision 193).
            needed = []
            for directory in sorted((root / core.PROFILES).glob("*")):
                try:
                    profile_data = runtime.read_profile(directory)
                except runtime.RuntimeError_:
                    continue
                if not profile_data or profile_data.get("state") == "ready":
                    continue
                wanted = (profile_data.get("operation") or {}).get("backup")
                if wanted not in (None, str(target)):
                    continue
                if live_operation(profile_data):
                    raise Refusal("busy", "A running Lepton operation is using this backup. Wait for it to finish.", BUSY)
                needed.append(str(directory))
            plan["needed_by"] = needed
        elif (not (target / "baked").is_dir()
              or not owns_managed_profile(target, data, root, args.package, marker)):
            raise Refusal("profile-unknown", "Inspect or reconstruct this App Profile before backing it up.")
        preview = checked_plan(args, plan)
        if preview:
            return preview
        _idle(target, deleting=deleting)
        if args.action == "delete-backup":
            lepton_import.remove_in_namespace(target)
            return dict(status="ok", deleted=args.backup_id)
        backup = lepton_import.backup_folder(root, args.package)
        migration.make_backup(target, backup, {"reason": "manual backup", "runtime": data["runtime"]})
        return dict(status="ok", backup=str(backup), id=f"{args.package}/{backup.name}")


def retained_matches(record, info, root, package, identity, data):
    pin = (data or {}).get("runtime") or {}
    return bool(info and record.get("library", {}).get("id") == identity
                and record["library"].get("path") == str(root) and record["package"] == package
                and (record["device"], record["inode"]) == (info.st_dev, info.st_ino)
                and record.get("fingerprint") == pin.get("legacy_fingerprint")
                and not record.get("pending_target") and record.get("recovery_state") != "active")


def remove_unverified(args, root):
    """Delete a canonical App Profile this Runtime cannot prove it owns, such
    as one made before v0.5.0. Nothing is converted or kept. The profile must
    still be a real, idle directory of this user at the exact canonical path,
    and the person confirms the previewed plan."""
    import lepton_import
    import lepton_reset
    import lepton_retained_guard as retained
    app = root / args.package
    profile = root / core.PROFILES / args.package
    with host.launcher_lock(), core.lock(root, True), contextlib.ExitStack() as locks:
        if core.check_marker(root) != args.library_id:
            raise Refusal("library-replaced", "Reconnect the selected Library.")
        if not core.exists(profile):
            raise Refusal("profile-unknown", "This app has no App Profile to delete.")
        app_present = core.exists(app)
        if app_present:
            locks.enter_context(core.lock(app, True))
        core.real_dir(profile)
        locks.enter_context(runtime.profile_lock(profile))
        data = _idle(profile, deleting=True)
        info = profile.stat()
        damaged = False
        try:
            record = retained.guard(profile)
        except (OSError, ValueError):
            record, damaged = None, True   # a damaged retention record never blocks deletion
        if record and not retained_matches(record, info, root, args.package, args.library_id, data):
            record, damaged = None, True
        # Refuse only when a checked removal would succeed: the retained
        # removal (matching record, app gone) or the canonical removal (app
        # present, no record, ownership confirmed). Otherwise this is the way out.
        if ((record and not app_present) or (app_present and not record and not damaged
                                              and owns_managed_profile(profile, data, root, args.package,
                                                                       args.library_id))):
            raise Refusal("profile-verified", "This App Profile can be checked. Use the checked profile removal.")
        receipts = lepton_reset.launch_receipts(profile, root)
        plan = {"action": "remove-unverified", "library": str(root), "id": args.library_id,
                "package": args.package, "app_present": app_present, "ownership": "unverified",
                "profile": [info.st_dev, info.st_ino, str(profile)], "receipts": receipts}
        preview = checked_plan(args, plan)
        if preview:
            return preview
        _idle(profile, deleting=True)
        current = profile.stat()
        if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
            raise Refusal("changed", "The App Profile changed. Preview the operation again.")
        lepton_import.remove_in_namespace(profile)
        if core.exists(profile):
            raise Refusal("profile-remove-incomplete", "The App Profile could not be removed completely.")
        for receipt in receipts:
            lepton_reset.perform_core(dict(type="receipt", path=receipt), [])
        stale = retained.directory() / (retained.key(profile) + ".json")
        if stale.is_file() and not stale.is_symlink():
            stale.unlink()
            core.sync_dir(stale.parent)
    return dict(status="ok", state="applied", plan=plan)


def retention(args):
    import lepton_import
    import lepton_retained_guard as retained
    root, _ = library_of(Path("/nonexistent"), args.library)
    if args.action == "remove-unverified":
        if not core.PACKAGE.fullmatch(args.package or ""):
            raise Usage("Use the exact package ID.")
        return remove_unverified(args, root)
    if args.action == "list":
        identity = core.check_marker(root)
        if identity != args.library_id:
            raise Refusal("library-replaced", "Reconnect the selected Library.")
        with core.lock(root, False):
            records = [record for record in retained.read_all() if record["library"]["id"] == identity]
            rows = []
            for record in records:
                path = Path(record["path"])
                state = "unavailable"
                if record["library"]["path"] == str(root) and core.exists(path):
                    try:
                        core.real_dir(path)
                        info = path.stat()
                        if (info.st_dev, info.st_ino) != (record["device"], record["inode"]):
                            state = "replaced"
                        elif retained.guard(path) == record:
                            state = record.get("recovery_state", "retained")
                        else:
                            state = "repair-required"
                    except (OSError, ValueError):
                        state = "repair-required"
                rows.append({"package": record["package"], "profile": str(path), "kind": "retained",
                             "state": state, "guard_version": record.get("guard_version"), "id": record["id"]})
        return dict(status="ok", profiles=rows)
    if not core.PACKAGE.fullmatch(args.package or ""):
        raise Usage("Use the exact package ID.")
    app = root / args.package
    profile = root / core.PROFILES / args.package
    with host.launcher_lock(), core.lock(root, True), contextlib.ExitStack() as locks:
        if core.check_marker(root) != args.library_id:
            raise Refusal("library-replaced", "Reconnect the selected Library.")
        app_present, profile_present = core.exists(app), core.exists(profile)
        if app_present:
            locks.enter_context(core.lock(app, True))
            if args.action == "remove-canonical":
                core.load_app(root, args.package)
            elif args.action in {"uninstall", "uninstall-delete"}:
                check_others_unused(app, profile)
            else:
                check_secondary_profiles(app, profile)
        deleting = args.action in {"remove", "remove-canonical", "uninstall-delete"}
        if profile_present:
            core.real_dir(profile)
            locks.enter_context(runtime.profile_lock(profile))
            data = _idle(profile, deleting=deleting)
            if not owns_managed_profile(profile, data, root, args.package, args.library_id):
                raise Refusal("profile-ownership-unknown", "Confirm the canonical App Profile ownership in Runtime inspection.")
            info = profile.stat()
            pin = data["runtime"]
        else:
            data = info = pin = None
        try:
            record = retained.guard(profile)
        except ValueError as exc:
            raise Refusal("retained-identity", f"{exc} To delete this data anyway, use the unverified App Profile "
                          "removal.") from None
        if record:
            if not retained_matches(record, info, root, args.package, args.library_id, data):
                raise Refusal("retained-identity", "The retained profile record does not match the connected data. "
                              "To delete this data anyway, use the unverified App Profile removal.")
        action = args.action
        active = candidate = previous = None
        if action in {"uninstall", "uninstall-delete", "restore"}:
            _, active, apk = core.load_app(root, args.package, verify=True)
            staged = core.load_candidate(app, active, verify=True)
            candidate = staged["config"] if staged else None
            if core.exists(app / core.PREVIOUS):
                previous = core.restore_previous(app, active, apk, dry_run=True)
        if action in {"remove", "restore", "adopt"} and not record:
            raise Refusal("retained-unknown", "A checked retention record is required. Inspect the App Profile.")
        if action == "remove-canonical":
            if not app_present or not info or record:
                raise Refusal("profile-unknown", "Choose an installed app with an active App Profile.")
            import lepton_reset
            plan_receipts = lepton_reset.launch_receipts(profile, root)
        if action == "remove" and app_present:
            raise Refusal("app-present", "Uninstall the application before removing its retained profile.")
        if action == "restore":
            compatible = runtime.launch_check(profile, compat_tool(), args.package, str(root), args.library_id)
            if compatible["status"] != "ok":
                refused_from(compatible)
        plan = {"action": action, "library": str(root), "id": args.library_id, "package": args.package,
                "revision": active, "candidate": candidate, "previous": previous,
                "profile": [info.st_dev, info.st_ino, data["profile_id"], pin] if info else None,
                "retained": record,
                "other_profiles": other_profiles(app, profile) if app_present else [],
                "integration": "Existing shortcut and menu entries may be stale after uninstall."}
        if action == "remove-canonical":
            plan["receipts"] = plan_receipts
        if action.startswith("uninstall"):
            core.check_unmounted_tree(app)
        preview = checked_plan(args, plan)
        if preview:
            return preview
        if data:
            _idle(profile, deleting=deleting)
        if action.startswith("uninstall") and info and record is None:
            record = dict(schema_version=1, id=retained.key(profile), path=str(profile), package=args.package,
                          name=active["name"], library={"id": args.library_id, "path": str(root)},
                          launch="standalone", fingerprint=pin["legacy_fingerprint"],
                          device=info.st_dev, inode=info.st_ino, steam_users=[], shortcuts=[],
                          retained_at=runtime.now(), guard_version=1)
            retained.publish_guard(profile, record)
        if action.startswith("uninstall"):
            core.discard_dir(root, args.package)
        if action in {"remove", "remove-canonical", "uninstall-delete"} and info:
            lepton_import.remove_in_namespace(profile)
            # A failed delete leaves the guard in place. Remove the legacy
            # record only after namespace removal has returned successfully.
            if core.exists(profile):
                raise Refusal("profile-remove-incomplete", "The retained profile could not be removed completely.")
            if action == "remove-canonical":
                for receipt in plan_receipts:
                    lepton_reset.perform_core(dict(type="receipt", path=receipt), [])
            else:
                retained.clear_guard(profile, record)
        elif action == "restore":
            retained.clear_guard(profile, record)
        elif action == "adopt":
            retained.publish_guard(profile, record)
    return dict(status="ok", state="applied", plan=plan)




def steam_selections(steam, tool):
    """[{appid, name}] that Steam starts with TOOL. Steam keeps the selection
    of a deleted non-Steam shortcut (IDs from 2^31): it can no longer start
    anything, so it is left out."""
    root = steam.steam_root(required=False)
    if not root:
        return []
    assignments, _ = steam.compatibility_assignments(root)
    try:
        shortcuts, complete = steam.all_shortcuts(root)
    except (OSError, ValueError, UnicodeError):
        shortcuts, complete = [], False
    names = {row["appid"] & 0xFFFFFFFF: row["name"] for row in shortcuts}
    return [dict(appid=row["appid"], name=names.get(row["appid"]) or f"Steam app {row['appid']}")
            for row in assignments if row["tool"] == tool
            and not (complete and row["appid"] >= 1 << 31 and row["appid"] not in names)]


def removal_registration(target, entry, manager, steam):
    """Only retire the exact registration produced by this Runtime's installer."""
    import runpy
    import stat

    def refuse(message):
        raise Refusal("runtime-registration", message)

    if not entry or entry["kind"] != "install" or entry["conflict"] or not manager.safe_dir(target):
        refuse("Cannot identify a unique managed Runtime installation.")
    root = manager.steam_root(required=False)
    tools = manager.compat_tools_dir(root) if root else None
    if target.parent not in (manager.STANDALONE, tools) or target.resolve() != target:
        refuse("Only a canonical standalone or Steam installation can be removed.")
    for path in (target, target.parent, target / "BUNDLE.json", target / "lepton-runtime"):
        info = path.lstat()
        if info.st_uid != os.getuid() or info.st_mode & 0o022 or path.is_symlink():
            refuse(f"Cannot establish ownership of {path}.")
    tool = entry["id"]
    meta = manager.bundle_metadata(target) or {}
    if (not manager.TOOL_ID.fullmatch(tool) or not manager.complete_steam_compat(target, tool)
            or meta.get("install_directory") != target.name
            or not meta.get("bundle_id") or not meta.get("display_name")):
        refuse("This installation does not have a complete, identifiable Runtime layout.")
    # An unverified, damaged or incomplete Runtime can be removed too
    # (decision 193); the plan warns when it does not match its record.
    registered = None
    if root:
        if steam.steam_running():
            raise Refusal("busy", "Exit Steam before removing a Runtime.", BUSY)
        config = root / "config/config.vdf"
        if not config.is_file() or config.is_symlink():
            refuse("Cannot check Steam compatibility selections. Keep this Runtime installed.")
        try:
            if not config.stat().st_size:
                refuse("Steam configuration is empty. Check Steam before removing a Runtime.")
            assignments, _ = steam.compatibility_assignments(root)
        except (OSError, ValueError):
            refuse("Steam compatibility selections could not be read. Keep this Runtime installed.")
        if any(not isinstance(row["tool"], str) for row in assignments):
            refuse("Steam compatibility selections could not be read. Keep this Runtime installed.")
        expected = target / manager.REGISTRATION if target.parent == tools else tools / (tool + ".vdf")
        for path in (*tools.glob("*.vdf"), *tools.glob("*/" + manager.REGISTRATION)):
            if path.is_symlink() or not path.is_file() or path.parent.is_symlink():
                refuse(f"Cannot check Steam registration {path}.")
            text = path.read_text(encoding="utf-8")
            if path == expected:
                registered = path
            else:
                other = manager.registration_root(text, path)
                if (not manager.vdf_tool_id(text) or other is None or manager.vdf_tool_id(text) == tool
                        or host.inside(other.resolve(), target)):
                    refuse(f"Another Steam registration may reference this Runtime: {path}.")
    if registered is None:
        if target.parent == tools or entry["vdf"] != str(target / manager.REGISTRATION):
            refuse("Cannot establish which Steam registration belongs to this Runtime.")
        return None
    info = registered.lstat()
    if (info.st_uid != os.getuid() or info.st_mode & 0o022 or info.st_nlink != 1
            or not stat.S_ISREG(info.st_mode) or str(registered) != entry["vdf"]):
        refuse("Steam registration ownership is uncertain.")
    generate = runpy.run_path(str(HERE / "lepton-register-tool"))["vdf"]
    expected_text = generate(tool, "." if target.parent == tools else target, meta["display_name"])
    if registered.read_bytes() != expected_text.encode("utf-8"):
        refuse("The Steam registration has been edited. Keep the Runtime and review the registration.")
    return str(registered)


def google_play_data(args):
    """The old Google Play (Lepton) shortcut's shared Android data: list it,
    or delete it after a checked plan. Its games, saves and sign-in are in
    one Steam profile with no Library receipt, so no other removal finds it."""
    import lepton_import
    import lepton_other_profiles as others
    import lepton_profile_inventory as profile_inventory
    with host.launcher_lock():
        environment = profile_inventory.Environment(sizes=True, tools=False)
        found = [item for item in profile_inventory.discover(environment)[0] if item.get("type") == "google-play"]
        rows = [{"path": item["path"], "steam_appid": item["steam_appid"], "size": item["size"],
                 "size_complete": item["size_complete"], "shortcut_exists": item["shortcut_exists"],
                 "in_use": item["in_use"], "in_use_reasons": item["in_use_reasons"], "blockers": item["blockers"]}
                for item in found]
        if args.action == "list":
            return dict(status="ok", profiles=rows)
        if not rows:
            return dict(status="ok", state="unchanged", profiles=[],
                        message="No data of the old Google Play (Lepton) shortcut was found. Nothing was changed.")
        blockers = []
        for row in rows:
            if row["in_use"] != "no":
                blockers.append(f"{row['path']} is in use: {'; '.join(row['in_use_reasons'])}.")
            blockers += [f"{row['path']}: {reason}" for reason in row["blockers"]]
        plan = {"action": "google-play-data-remove", "blockers": blockers,
                "profiles": [{"path": row["path"], "steam_appid": row["steam_appid"],
                              "identity": others.identity_of(row["path"])} for row in rows]}
        preview = checked_plan(args, plan)
        if preview:
            return dict(preview, profiles=rows)
        if blockers:
            raise Refusal("busy", "Stop what uses the old Google Play data, then try again. Nothing was removed.",
                          BUSY, plan=plan)
        removed = []
        for item in plan["profiles"]:
            path = Path(item["path"])
            with runtime.profile_lock(path):
                if others.identity_of(path) != item["identity"]:
                    raise Refusal("changed", "The old Google Play data changed. Preview the removal again.")
                lepton_import.remove_in_namespace(path)
            if os.path.lexists(path):
                raise OSError(f"{path} could not be deleted completely.")
            removed.append(str(path))
    return dict(status="ok", state="removed", removed=removed, plan=plan, digest=args.expect)


def running_text(live, inventory, root=None):
    """'NAME is' / 'NAME and NAME are' for running Lepton sessions, by the
    name of the app whose data each uses (ROOT: a Library whose App Profiles
    are named from its apps)."""
    names = []
    for row in live:
        data = os.path.realpath(row["data"]) if row.get("data") else None
        profile = inventory.get(data) if data else None
        name = (profile or {}).get("name") or (profile or {}).get("package")
        if not name and data and root and Path(data).parent == Path(os.path.realpath(root / core.PROFILES)):
            name = Path(data).name
            with contextlib.suppress(OSError, ValueError, TypeError, KeyError):
                name = core.load_app(root, name)[1].get("name") or name
        name = name or row["name"]
        if name not in names:
            names.append(name)
    if len(names) == 1:
        return names[0] + " is"
    return ", ".join(names[:-1]) + " and " + names[-1] + " are"


def preserve_base_before_removal(row, log):
    """Keep the profile's own copy of its pinned base (from an installed
    Runtime with exactly that base, such as the one being removed)."""
    profile = Path(row["path"])
    library = row.get("library_root")
    managed = bool(library and row.get("package") and profile == Path(library) / core.PROFILES / row["package"])
    try:
        with runtime.profile_lock(profile):
            data = runtime.read_profile(profile)
            if not data or data.get("base"):
                return
            runtime.recover_base(profile, data, library, managed, log=log)
            store_kind = runtime.base_store_of(profile, data, library, managed)[1]
            runtime._record_base(profile, data, store_kind, "base preserved")
    except (runtime.RuntimeError_, runtime.BaseError, OSError) as exc:
        raise Refusal("base-preserve", f"The Android base of {profile} could not be preserved before removal: "
                      f"{exc} Nothing was removed.") from None


UNCHECKED_PROFILES = ("Profiles there were not checked: any that need this Runtime's Android base get no copy "
                      "of it, and will need this Runtime installed again (or a migration) to start. Their data "
                      "is kept.")


def runtime_dependencies(args):
    try:
        import lepton_installs as manager
        import lepton_profile_inventory as profile_inventory
        import lepton_steam_inventory as steam_inventory
    except (ImportError, OSError) as exc:
        raise Refusal("inventory-unavailable", "The legacy Runtime inventory is unavailable. Keep the Runtime installed.") from exc
    target = tool_root()
    previous = getattr(args, "previous", None)
    other = getattr(args, "target", None)
    if other:
        if previous:
            raise Usage("Use either --previous or --target.")
        target = Path(os.path.abspath(os.path.expanduser(other)))
        core.real_dir(target)
        if target == tool_root():
            raise Usage("To remove this Runtime itself, leave out --target.")
    if previous:
        target = Path(os.path.abspath(os.path.expanduser(previous)))
        standalone = host.data_home() / "lepton/compatibilitytools.d"
        if (target.parent != standalone or not re.fullmatch(r".+\.previous-[0-9]{8}-[0-9]{6}", target.name)):
            raise Refusal("runtime-removal-scope", "Choose a previous copy directly inside the standalone Runtime folder.")
        core.real_dir(target)
    with host.launcher_lock(), contextlib.ExitStack() as locks:
        entries = manager.discover(read_only=True)
        entry = next((item for item in entries if item["dir"] == str(target)), None)
        environment = profile_inventory.Environment(sizes=False, tools=False)
        profiles, stale = profile_inventory.discover(environment)
        inventory = {item["path"]: item for item in profiles}
        # The person can always remove a Runtime (decision 193). Only
        # something running from it blocks: its files are in use. Every
        # other finding is a warning that says what will happen.
        blockers = []
        warnings = list(environment.warnings)
        roots = {Path(path): set() for path in args.library}
        for path, identity in args.library_ref:
            roots.setdefault(Path(path), set()).add(identity)
        for known in environment.known:
            if known.get("available"):
                roots.setdefault(Path(known["path"]), set()).add(known["id"])
            else:
                warnings.append(f"A known Android Library is unavailable: {known.get('path') or known.get('id')}. "
                                + UNCHECKED_PROFILES)
        if not environment.mounts_ok:
            warnings.append("Lepton could not see which apps are running. If one runs from this Runtime, "
                            "removal stops partway and the Runtime may need removing again.")
        assignments = []
        live = [row for row in environment.containers if row["running"]]
        for root in sorted(roots):
            expected = roots[root]
            try:
                identity = core.check_marker(root)
            except (ValueError, OSError) as exc:
                warnings.append(f"A known Android Library cannot be checked: {root} ({exc}). " + UNCHECKED_PROFILES)
                continue
            if expected and expected != {identity}:
                warnings.append(f"A different Android Library is present at {root}. " + UNCHECKED_PROFILES)
                continue
            try:
                locks.enter_context(core.lock(root, True))
            except ValueError:
                raise Refusal("busy", (f"{running_text(live, inventory, root)} running from the Library. Stop it, then "
                                       "remove the Runtime (Steam must be closed too). Nothing was removed.")
                              if live else ("Another Lepton operation is using the Library (an app may be "
                                            "starting or updating). Try again when it has finished. Nothing was "
                                            "removed."), BUSY) from None
            if core.check_marker(root) != identity:
                raise Refusal("library-replaced", "A known Library changed during Runtime inspection.")
            for app in core.app_entries(root):
                config = core.read_json(app / "config.json")
                value = config.get("preferred_runtime", config.get("standalone_tool"))
                if value is not None:
                    if (not isinstance(value, dict) or not (value.get("tool_id") or value.get("path"))
                            or not isinstance(value.get("path", ""), str)
                            or not isinstance(value.get("tool_id", ""), str)):
                        warnings.append(f"Cannot tell which Runtime {app.name} prefers. If it is this one, "
                                        f"{app.name} will ask for another when it next starts.")
                    elif ((entry and value.get("tool_id") == entry["id"])
                          or value.get("path") and os.path.realpath(value["path"]) == str(target)):
                        assignments.append({"library": str(root), "package": app.name})
            for item in (root / core.PROFILES).glob("*"):
                if core.PACKAGE.fullmatch(item.name):
                    inventory.setdefault(str(item), {"path": str(item), "package": item.name,
                                                     "library_root": str(root)})
            for item in (root / ".lepton/backups").glob("*/*"):
                inventory.setdefault(str(item), {"path": str(item), "library_root": str(root), "kind": "backup"})
        for profile in inventory.values():
            directory = Path(profile["path"])
            if host.inside(directory, target):
                warnings.append(f"App data inside this Runtime's folder is DELETED with it: {directory}")
            elif directory.is_symlink():
                warnings.append(f"A profile is a link, so it was not checked; it is not touched: {directory}")
            elif runtime.unpinned_data(directory):
                warnings.append(f"Data from before Lepton v0.5.0 is kept and not touched: {directory}. It has no "
                                "Runtime record, so Lepton cannot tell which Runtime made it.")
        if stale:
            warnings.append("Some App Profile receipts refer to unavailable data (a disconnected drive?). "
                            + UNCHECKED_PROFILES)
        if any(not mounted for _, mounted in environment.libraries):
            warnings.append("Some Steam Libraries are unavailable (a disconnected drive?). " + UNCHECKED_PROFILES)
        valid = manager.valid_installs(read_only=True)
        # Previous snapshots are recoverable copies. They cannot satisfy the
        # compatibility check for the remaining selectable Runtimes.
        selectable = [item["dir"] for item in valid]
        roots_to_check = (*selectable, str(target)) if previous else selectable
        installed = runtime.installed_runtimes(roots_to_check)
        if not any(item["path"] == str(target) for item in installed):
            warnings.append("This Runtime's Android image and base could not be identified, so no profile gets a "
                            "copy of its base. Profiles made with it will need it installed again (or a migration) "
                            "to start. Their data is kept.")
        dependencies = runtime.dependents([target], list(inventory.values()), installed)
        # Removing a Runtime never touches app data. A profile whose image no
        # other Runtime has keeps its data and base (it needs that image again,
        # or a migration); one whose base was never preserved gets its copy
        # from this Runtime before removal.
        warnings += [runtime.describe_dependent(row) for row in dependencies if row["status"] in ("stranded", "damaged")]
        # "stranded" wins over "unpreserved" in dependents(), so check every
        # affected profile: a base never preserved may exist only here.
        preserve = [row for row in dependencies if row["status"] in ("stranded", "unpreserved")
                    and not runtime.base_preserved(row["path"], row["pin"], row.get("library_root"))]
        if assignments:
            warnings.append("Library apps that use this Runtime will ask for another when they next start: "
                            + ", ".join(sorted({row["package"] for row in assignments})) + ".")
        if entry:
            warnings.extend(profile_inventory.removal_warnings([entry], valid, include_profiles=False))
        registration = None
        selections = []
        if not previous and entry:
            try:
                selections = steam_selections(steam_inventory, entry["id"])
            except (OSError, ValueError, UnicodeError):
                warnings.append("Steam compatibility selections could not be read. Steam shortcuts that use this "
                                "Runtime will need another one.")
            if selections:
                warnings.append("Steam shortcuts that use this Runtime will not start until another is chosen for "
                                "them: " + ", ".join(row["name"] for row in selections) + ".")
        if not previous and args.remove:
            registration = removal_registration(target, entry, manager, steam_inventory)
            if runtime.verify_tool(target / "compat_tool", log=log):
                # A changed or damaged Runtime can be removed too. A base is
                # copied only when its content matches the profile's pin.
                warnings.append("This Runtime does not match its installation record (changed or damaged).")
        elif not entry or not previous and (location_of(target) not in ("standalone", "steam")
                                            or entry.get("conflict")):
            # Not a check: Lepton cannot tell which installation to delete.
            blockers.append("Lepton cannot tell which installation this is, so it cannot remove it. Remove the "
                            "folder yourself: " + str(target))
        if previous:
            if not entry or entry["kind"] != "backup":
                warnings.append("The bundled inventory does not recognise this previous copy.")
            if runtime.verify_tool(target / "compat_tool", log=log):
                warnings.append("The previous copy is incomplete or changed.")
        # Steam shortcuts are checked exactly (removal_registration), without
        # the selections Steam keeps for deleted shortcuts.
        # A legacy settings file (~/.config/lepton-x86_64/TOOL.env) that names
        # this Runtime is removed with it; nothing reads it any more.
        if entry and entry["default"]:
            warnings.append("This Runtime is the old default Runtime (default.env). Old v0.4 tools have no "
                            "default until another is chosen.")
        if entry and entry["profiles"]:
            warnings.append("This Runtime's folder holds local profiles. They are DELETED with it.")
        if not host.podman_available():
            warnings.append("Podman is unavailable, so Lepton could not see which apps are running. If one runs "
                            "from this Runtime, removal stops partway and the Runtime may need removing again.")
        # The only blocker: files in use cannot be deleted under a running app.
        if manager.in_use(target):
            blockers.append("Something is running from this Runtime. Close it (or restart the computer), then "
                            "remove the Runtime.")
        if live:
            blockers.append(f"{running_text(live, inventory)} running. Stop it, then remove the Runtime.")
        warnings.extend(manager.removal_notes(target))
        allocated, complete = host.disk_usage(target)
        plan = {"runtime": str(target), "dependencies": dependencies, "assignments": assignments, "blockers": blockers,
                "warnings": warnings, "preserve_bases": [row["path"] for row in preserve], "steam_selections": selections,
                "live_sessions": live, "allocated_bytes": allocated, "size_complete": complete,
                "installation": manager.removal_snapshot([entry])[str(target)] if entry else None}
        if not args.remove:
            return dict(status="ok", **plan)
        if not previous:
            plan.update(registration=registration, tool_id=entry["id"], version=entry["bundle"],
                        identity=next((item for item in installed if item["path"] == str(target)), None))
        preview = checked_plan(args, plan)
        if preview:
            return preview
        if blockers:
            raise Refusal("runtime-dependencies", "Resolve the reported Runtime dependencies before removing it.", plan=plan)
        if manager.in_use(target):
            raise Refusal("busy", "The Runtime started while removal was being confirmed.", BUSY)
        manager.removal_guard(target, keep_data=False)
        import lepton_import
        not_preserved = []
        if not previous:
            current = next((item for item in manager.discover(read_only=True) if item["dir"] == str(target)), None)
            if (current != entry or removal_registration(target, current, manager, steam_inventory) != registration
                    or manager.removal_snapshot([entry])[str(target)] != plan["installation"]):
                raise Refusal("changed", "The installation changed. Review removal again.")
            for row in preserve:
                try:
                    preserve_base_before_removal(row, log)
                except Refusal as exc:
                    # Removal goes ahead (decision 193): the plan said what
                    # happens to a profile without its base.
                    not_preserved.append(str(exc).replace(" Nothing was removed.", "")
                                         + " It needs this Runtime installed again (or a migration) to start. "
                                         "Its data is kept.")
            # Unregister first. Never leave Steam pointing at a partially removed tree.
            if registration:
                Path(registration).unlink()
            legacy_settings = entry and entry.get("env")
            if legacy_settings and os.path.lexists(legacy_settings) and not os.path.islink(legacy_settings):
                Path(legacy_settings).unlink()
        lepton_import.remove_in_namespace(target)
        if os.path.lexists(target) or (registration and os.path.lexists(registration)):
            raise OSError("Could not confirm Runtime removal. Inspect the installation before retrying.")
    return dict(status="ok", state="removed", path=str(target), digest=args.expect, warnings=not_preserved)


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
    sub.add_argument("--google-sign-in", action="store_true",
                     help="install the app, then open the Play Store to sign in to Google (GApps Runtimes only)")
    sub.add_argument("--expect-library")
    sub.add_argument("--expect-revision")
    sub.add_argument("--expect-candidate")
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
    sub.add_argument("--checked", action="store_true")
    sub.add_argument("--expect")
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
    for action in ("backup", "restore-backup", "delete-backup"):
        sub = actions.add_parser(action)
        sub.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        sub.add_argument("--library", required=True)
        sub.add_argument("--package" if action == "backup" else "--backup-id", required=True)
        sub.add_argument("--yes", action="store_true")
        sub.add_argument("--expect")
        sub.set_defaults(function=profile_backup)
    sub = command("profile-retention", retention, "check or change canonical App Profile retention")
    sub.add_argument("action", choices=("list", "uninstall", "uninstall-delete", "remove", "remove-canonical",
                                        "remove-unverified", "restore", "adopt"))
    sub.add_argument("--library", required=True)
    sub.add_argument("--library-id", required=True)
    sub.add_argument("--package")
    sub.add_argument("--yes", action="store_true")
    sub.add_argument("--expect")
    sub = command("profile-other", profile_other, "list, set aside or delete an app's data outside its App Profile")
    sub.add_argument("action", choices=("list", "remove", "set-aside"))
    sub.add_argument("--library", required=True)
    sub.add_argument("--library-id", required=True)
    sub.add_argument("--package", required=True)
    sub.add_argument("--profile")
    sub.add_argument("--yes", action="store_true")
    sub.add_argument("--expect")
    sub = command("library-maintenance", library_maintenance, "preview or run checked Library maintenance")
    sub.add_argument("action", choices=("restore", "repair"))
    sub.add_argument("--library", required=True)
    sub.add_argument("--library-id", required=True)
    sub.add_argument("--package", required=True)
    sub.add_argument("--yes", action="store_true")
    sub.add_argument("--expect")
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
    sub.add_argument("--checked", action="store_true")
    sub.add_argument("--expect")
    sub.add_argument("--library-id")
    sub.set_defaults(function=base_remove)
    command("sessions", sessions, "running and stopped Lepton containers")
    sub = command("google-play-data", google_play_data, "list or delete the old Google Play shortcut's shared data")
    sub.add_argument("action", choices=("list", "remove"))
    sub.add_argument("--yes", action="store_true")
    sub.add_argument("--expect")
    sub = command("google-device-id", google_device_id, "the App Profile's Google device ID, if Android made one")
    sub.add_argument("--profile", required=True)
    sub = command("runtime-dependencies", runtime_dependencies, "inspect and remove a managed Runtime")
    sub.add_argument("--library", action="append", default=[])
    sub.add_argument("--library-ref", nargs=2, action="append", default=[], metavar=("PATH", "ID"))
    sub.add_argument("--previous", metavar="PATH")
    sub.add_argument("--target", metavar="DIR", help="another installed Runtime to check or remove (1.8)")
    sub.add_argument("--remove", action="store_true")
    sub.add_argument("--yes", action="store_true")
    sub.add_argument("--expect")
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
