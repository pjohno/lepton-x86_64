# SPDX-License-Identifier: MIT
"""Shared profile routing and validation for versioned Steam launchers."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lepton_runtime as runtime  # noqa: E402
import lepton_host as host  # noqa: E402
import lepton_library_core as core  # noqa: E402

LAUNCH_VERBS = ("waitforexitandrun", "run")


class Refused(Exception):
    pass


class MigrationRequired(Refused):
    def __init__(self, message, package, tool_id, plan, root=None):
        super().__init__(message)
        self.package, self.tool_id, self.plan, self.root = package, tool_id, plan, root


class ImportOffered(Refused):
    """A Library app's only data is in another profile (Steam's own for the
    shortcut, or the old leptron run folder). The message is for a terminal;
    a launch with a display offers to copy it instead (offer_import)."""
    def __init__(self, message, package, source, root, origin):
        super().__init__(message)
        self.package, self.source, self.root, self.origin = package, Path(source), Path(root), origin


class OldProfileData(Refused):
    """The same, but the data was made before the v0.5.0 baseline (no
    profile.json): it is never used or converted (unsupported). A launch
    with a display offers to delete it and start fresh (offer_start_fresh)."""
    def __init__(self, message, package, source, origin, made_by=None, root=None):
        super().__init__(message)
        self.package, self.source, self.origin, self.made_by = package, Path(source), origin, made_by
        self.root = Path(root) if root else None


class TwoProfiles(Refused):
    """A Library app has data both in Steam's profile for the shortcut and in
    its App Profile. The player chooses (offer_two_profiles)."""
    def __init__(self, message, package, steam, library, root):
        super().__init__(message)
        self.package, self.steam, self.library, self.root = package, Path(steam), Path(library), Path(root)



def read_json(path):
    with contextlib.suppress(OSError, ValueError):
        if path.is_file() and not path.is_symlink():
            data = json.loads(path.read_text())
            if isinstance(data, dict):
                return data
    return None


def has_data(profile):
    baked = Path(profile) / "baked"
    return baked.is_dir() and not baked.is_symlink()


def settled(root, package, profile):
    """The decision leptron profiles import recorded about PROFILE (imported
    into the library's profile, or set aside), or None."""
    config = read_json(root / package / "config.json") or {}
    sources = config.get("profile_sources")
    decision = sources.get(os.path.realpath(profile)) if isinstance(sources, dict) else None
    return decision if isinstance(decision, dict) and decision.get("status") in ("imported", "set-aside") else None


def choose_profile(steam_profile, package, root):
    """(profile, standalone, note). Raises Refused when the game has data in
    two profiles: that choice belongs to the player."""
    if package is None:
        return steam_profile, False, None
    library_profile = root / "compatdata" / package
    if steam_profile and os.path.realpath(steam_profile) == os.path.realpath(library_profile):
        return library_profile, True, None
    steam_data = bool(steam_profile) and has_data(steam_profile)
    if has_data(library_profile):
        decided = steam_data and settled(root, package, steam_profile)
        if decided:
            return library_profile, True, (
                f"Using the Android Library's profile; this game's Steam profile {steam_profile} was "
                f"{'imported into it' if decided['status'] == 'imported' else 'set aside'} on "
                f"{str(decided.get('time', ''))[:10]} and is kept unchanged (leptron profile remove deletes it).")
        if steam_data:
            raise TwoProfiles(
                f"{package} has Android data in two profiles: Steam's ({steam_profile}) and the Android "
                f"Library's ({library_profile}). Lepton will not choose between them. Keep the Library's with "
                f"'leptron profile remove {steam_profile}', or start afresh with 'leptron reset {package} --all'. "
                "Nothing was changed.", package, steam_profile, library_profile, root)
        return library_profile, True, None
    if steam_data:
        return steam_profile, False, (
            f"Using this game's existing Steam profile {steam_profile}; the Android Library has none. "
            f"leptron profile copy {package} --from {shlex.quote(str(steam_profile))} copies it into the library.")
    return library_profile, True, None


def import_needed(source, root, package, compat_tool, origin):
    """The refusal for a Library app whose only data is in SOURCE: an offer to
    copy it, or, for data from before v0.5.0, an explanation."""
    where = {"steam": "Steam's profile for this shortcut", "standalone": "the old leptron run folder"}[origin]
    if runtime.unpinned_data(source):
        import lepton_reset
        receipt = read_json(Path(source) / 'baked' / lepton_reset.RECEIPT) or {}
        made_by = receipt.get('original_tool_version') or receipt.get('original_tool_id')
        return OldProfileData(
            f"{package}'s data in {where} ({source}) was made by a Lepton build from before v0.5.0"
            f"{' (' + made_by + ')' if isinstance(made_by, str) else ''}. This Lepton Runtime cannot use or copy it; "
            "it is kept unchanged. Nothing was changed. To start afresh, delete it with "
            f"'leptron profile remove {source}', or launch once with LEPTON_RESET_APP_DATA=true.",
            package, source, origin, made_by if isinstance(made_by, str) else None, root)
    if origin == "steam":
        runtime_command = (f"{shlex.quote(str(compat_tool.parent))}/lepton-runtime" if compat_tool
                           else "lepton-runtime")
        message = (f"Import this game's existing Steam profile first: leptron profile copy {package} --from {shlex.quote(str(source))}, "
                   f"or {runtime_command} profile copy --from {shlex.quote(str(source))} --library "
                   f"{shlex.quote(str(root))} --package {package}. "
                   "Review the import and confirm it; the source data is preserved.")
    else:
        message = (f"Import the existing profile {source} first: leptron profile copy {package} --from {shlex.quote(str(source))}. "
                   "Review and confirm the import; its source is preserved. Nothing was changed.")
    return ImportOffered(message, package, source, root, origin)


def standalone_profile(root, package, compat_tool=None):
    """Resolve old CLI data through the same explicit-import decisions as Steam."""
    import lepton_reset
    old = host.standalone_root() / package
    receipt = read_json(old / 'baked' / lepton_reset.RECEIPT) or {}
    library = receipt.get('library') or {}
    if isinstance(library, dict) and library.get('id') not in (None, core.marker_id(root)):
        return root / core.PROFILES / package, f"The old profile {old} belongs to another Android Library and is kept."
    try:
        profile, shared, note = choose_profile(old, package, root)
    except Refused as exc:
        raise Refused(str(exc).replace("Steam's", "the old CLI profile's").replace('--from steam', '--from standalone')) from None
    if not shared:
        raise import_needed(old, root, package, compat_tool, "standalone")
    return profile, note


def default_acl(path):
    if not shutil.which("getfacl"):
        return False
    result = subprocess.run(["getfacl", "-p", "--", str(path)], capture_output=True, text=True, check=False)
    return any(line.startswith("default:") for line in result.stdout.splitlines())


def make_private_dir(path, check_acl=True):
    """As earlier lepton-play did: a new folder is mode 0700 and drops an inherited ACL
    (Android's overlays cannot use files carrying POSIX ACLs); an existing
    one must be a real folder of the user's, without a default ACL."""
    path = Path(path)
    if not os.path.lexists(path):
        if not path.parent.is_dir():
            make_private_dir(path.parent, check_acl=False)
        os.mkdir(path, 0o700)
        if shutil.which("getfacl"):
            listing = subprocess.run(["getfacl", "-p", "--", str(path)], capture_output=True, text=True,
                                     check=False).stdout
            if re.search(r"(?m)^(default:|user:[^:]+:|group:[^:]+:)", listing):
                if not shutil.which("setfacl"):
                    raise Refused(f"{path} inherited an ACL and setfacl is missing (package acl)")
                subprocess.run(["setfacl", "-b", "-k", "--", str(path)], check=True)
    if path.is_symlink() or not path.is_dir() or path.stat().st_uid != os.getuid():
        raise Refused(f"Not a folder you own: {path}. Nothing was changed.")
    if check_acl and default_acl(path):
        raise Refused(f"{path} has a default ACL, which Android cannot use. Remove only that folder's default "
                      f"ACL (setfacl -k '{path}'). Nothing was changed.")


DIALOG = HERE / "lepton-launch-dialog"
SHOWN, DECLINED, NO_DIALOG = "shown", "declined", "unavailable"


def player_dialog(kind, title, text, ok=None, cancel=None):
    """Show the player a dialog through lepton-launch-dialog: the bridge's
    Gaming Mode route, which these checks run before. SHOWN when the player
    chose OK (Yes), DECLINED for anything else, NO_DIALOG when nothing could
    be shown (no display or dialog tool)."""
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return NO_DIALOG
    command = [str(DIALOG), kind, title, text] + [label for label in (ok, cancel) if label is not None]
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, check=False)
    except OSError as exc:
        print(f"Lepton: no dialog could be shown: {exc}", file=sys.stderr)
        return NO_DIALOG
    return {0: SHOWN, 3: NO_DIALOG}.get(result.returncode, DECLINED)


def tell_player(message, title="Lepton: game could not start"):
    print(f"ERROR: {message}", file=sys.stderr)
    player_dialog("error", title, message)


def prepare(argv, compat_tool, environ):
    """Route a library app's launch to its profile and check that this tool
    may run it. The selected Runtime is recorded
    only after Android starts the game."""
    environ = dict(environ)
    environ.pop("LEPTON_MANAGED_CONTEXT", None)
    if not argv or argv[0] not in LAUNCH_VERBS or len(argv) < 3:
        return dict(environ)
    # Match compat_tool/lepton's third positional argument. Steam may append
    # launch options after the APK; those must not change profile routing.
    target = argv[2]
    # The target decides (ROOT/PACKAGE/PACKAGE.apk in a library); no
    # settings are read, so this works without Leptron.
    try:
        found = core.recognise(target)
    except ValueError as exc:
        raise Refused(str(exc)) from None
    if found is None and any(name in environ for name in
                             ("LEPTON_EXPECT_LIBRARY", "LEPTON_EXPECT_REVISION", "LEPTON_EXPECT_CANDIDATE")):
        raise Refused("The APK is no longer in the selected Android Library.")
    if found is None:
        return dict(environ)
    root, package = found
    # A Library app has one App Profile for every launch method (decision
    # 141): a direct launch naming another profile is refused, not obeyed.
    # Copying, importing, migrating and resetting profiles stay possible.
    supplied = environ.get('STEAM_COMPAT_DATA_PATH')
    canonical = root / core.PROFILES / package
    if environ.get('LEPTON_STANDALONE_PROFILE') == '1' and supplied and \
            os.path.realpath(supplied) != os.path.realpath(canonical):
        raise Refused(f"{package} is a Library app: it always uses its own App Profile, {canonical}. "
                      f"Another profile ({supplied}) is not used for launches; to bring its data into the "
                      "Library app, copy or import it. Nothing was changed.")
    with host.launcher_lock(), core.lock(root, False), core.lock(root / package, True):
        identity = core.check_marker(root)
        _, config, apk = core.load_app(root, package, verify=True)
        candidate = (core.load_candidate(root / package, config, verify=True)
                     if "LEPTON_EXPECT_CANDIDATE" in environ else None)
        try:
            core.check_launch_target(root, config, candidate, environ)
        except ValueError as exc:
            raise Refused(str(exc)) from None
        if Path(os.path.abspath(target)) != apk or apk.resolve() != apk:
            raise Refused(f'Expected the authoritative Library APK at {apk}. Nothing was changed.')
        if environ.get('LEPTON_RESET_APP_DATA') == 'true':
            # An explicit reset starts the game afresh: older data that would
            # otherwise block the launch goes too (decision 2e.7 §3.11).
            for message in discard_older_data(root, package, identity, environ.get("STEAM_COMPAT_DATA_PATH")):
                print(f"LEPTON_RESET_APP_DATA=true: {message}", file=sys.stderr)
        profile, shared, note = choose_profile(environ.get("STEAM_COMPAT_DATA_PATH"), package, root)
        if not shared:
            raise import_needed(profile, root, package, compat_tool, "steam")
        # Steam must not silently create a second profile beside old CLI data.
        standalone_profile(root, package, compat_tool)
        import lepton_retained_guard
        try:
            retained = lepton_retained_guard.guard(profile)
        except ValueError as exc:
            raise Refused(str(exc)) from None
        if retained and retained.get('recovery_state') != 'active':
            if retained.get('guard_version') == 1:
                raise Refused(f'This App Profile is retained. Restore it with leptron profile restore {package} '
                              f'--app {package}.')
            raise Refused('This app data is deliberately retained (' + retained['id'] + '). Restore it first with '
                          'leptron profile restore. Nothing was changed.')
        make_private_dir(profile.parent, check_acl=False)
        make_private_dir(profile)
        if (profile / 'baked').is_symlink():
            raise Refused('The Android data folder is a symbolic link. Nothing was changed.')
        if (profile / 'baked').exists() and not (profile / 'baked').is_dir():
            raise Refused('The Android data path is not a directory. Nothing was changed.')
        with runtime.profile_lock(profile):
            # The downstream launcher's explicit reset checks containers,
            # mounts and profile ownership before deleting data, then validates
            # the fresh profile. Its old runtime need not match this tool.
            # Leave the assignment untouched until a normal launch validates
            # the resulting profile, since the reset can still be refused.
            resetting = environ.get('LEPTON_RESET_APP_DATA') == 'true'
            if resetting:
                result = dict(status='new')
            else:
                result = runtime.launch_check(profile, compat_tool, package, str(root), core.marker_id(root),
                                              existing=has_data(profile))
            # A missing or damaged preserved base is the launcher's to report
            # or, with LEPTON_RECOVER_BASE=true, to recover (it holds the
            # profile lock and checks again); refusing it here would make the
            # confirmed recovery impossible on the Steam route.
            if result['status'] not in ('ok', 'new') and result.get('reason') not in ('base-missing', 'base-corrupt'):
                message = result['message']
                if result.get('reason') == 'unsupported':
                    message += (f"\nTo start this game afresh, delete its Android data explicitly: "
                                f"leptron reset {shlex.quote(package)} --all, or launch once with "
                                "LEPTON_RESET_APP_DATA=true")
                if result.get('reason') == 'image':
                    import lepton_migrate as migrate
                    key = runtime.tool_metadata(compat_tool)['tool_id']
                    try:
                        try:
                            plan = migrate.plan(root, package, str(compat_tool.parent))
                        except migrate.Refused as refused:
                            # Too little space to copy the game's downloads: sharing
                            # them with the backup may be the only way (offer_migration).
                            try:
                                plan = migrate.plan(root, package, str(compat_tool.parent), link_downloads=True)
                            except migrate.Refused:
                                raise refused from None
                            if not plan.get("downloads_size"):
                                raise refused from None
                        message += "\n" + migrate.summary(plan)
                        message += (f"\nTo review and confirm the migration: leptron profile migrate {package} "
                                    f"--runtime {shlex.quote(str(compat_tool.parent))}, or "
                                    f"{shlex.quote(str(compat_tool.parent))}/lepton-runtime migrate plan --library "
                                    f"{shlex.quote(str(root))} --package {package}. ")
                        message += "A backup is retained; unverified migrations require explicit risk acceptance."
                        raise MigrationRequired(message, package, key, plan, root)
                    except (migrate.Refused, runtime.RuntimeError_, ValueError) as exc:
                        message += "\n" + str(exc)
                raise Refused(message)
    environment = dict(environ)
    environment['STEAM_COMPAT_DATA_PATH'] = str(profile)
    environment['LEPTON_STANDALONE_PROFILE'] = '1'
    status = profile.stat()
    encoded = json.dumps([str(profile), identity, status.st_dev, status.st_ino]).encode()
    environment["LEPTON_MANAGED_CONTEXT"] = "steamlaunch-profile-" + hashlib.sha256(encoded).hexdigest()[:32]
    if note:
        print(note, file=sys.stderr)
    return environment


def older_rows(root, package, identity, paths):
    """lepton_other_profiles rows for PATHS (Steam's profile for this
    shortcut, the old leptron run folder) that hold data of PACKAGE."""
    import lepton_other_profiles as others
    wanted = {os.path.realpath(path) for path in paths if path}
    rows = [row for row in others.find(root, package, identity, sizes=False, extra=list(wanted))
            if row["path"] in wanted and row["has_data"]]
    return rows


def discard_older_data(root, package, identity, steam_profile):
    """Delete this launch's older data (caller holds the launcher and Library
    locks): Steam's profile for the shortcut and the old leptron run folder."""
    import lepton_other_profiles as others
    canonical = os.path.realpath(root / core.PROFILES / package)
    paths = [host.standalone_root() / package]
    if steam_profile and os.path.realpath(steam_profile) != canonical:
        paths.append(steam_profile)
    messages = []
    for row in older_rows(root, package, identity, paths):
        try:
            messages += others.discard(root, package, row, launching=True)
        except others.Busy as exc:
            raise Refused(str(exc)) from None
    return messages


def start_fresh(root, package, paths, reset_library=False):
    """Delete PATHS' older data of PACKAGE and, with RESET_LIBRARY, reset its
    App Profile, with the same locks and checks as a launch."""
    import lepton_other_profiles as others
    root = Path(root)
    with host.launcher_lock(), core.lock(root, False), core.lock(root / package, True):
        identity = core.check_marker(root)
        messages = []
        for row in older_rows(root, package, identity, paths):
            try:
                messages += others.discard(root, package, row, launching=True)
            except others.Busy as exc:
                raise Refused(str(exc)) from None
        if reset_library:
            import lepton_reset
            profile = root / core.PROFILES / package
            with runtime.profile_lock(profile):
                saved = os.environ.get("LEPTON_RESET_APP_DATA")
                os.environ["LEPTON_RESET_APP_DATA"] = "true"
                try:
                    plan = lepton_reset.reset_plan(profile, keep=(), library_root=root)
                    if plan is not None:
                        messages += lepton_reset.carry_out(plan, lock_profiles=False)
                except host.Refused as exc:
                    raise Refused(str(exc)) from None
                finally:
                    if saved is None:
                        os.environ.pop("LEPTON_RESET_APP_DATA", None)
                    else:
                        os.environ["LEPTON_RESET_APP_DATA"] = saved
    return messages


def size_text(path):
    size, _ = host.disk_usage(path)
    return f"{size / 1e6:.0f} MB" if size >= 1e6 else "less than 1 MB"


def confirm_start_fresh(name, what):
    """The second, explicit question before anything is deleted."""
    return player_dialog("question", "Lepton: start afresh",
                         f"Permanently delete {what}?\n\n{name} then starts with new, empty data. This cannot be "
                         "undone.", "Delete and start", "Exit") == SHOWN


def run_start_fresh(request_root, package, paths, reset_library=False):
    try:
        for message in start_fresh(request_root, package, paths, reset_library):
            print(f"Lepton: {message}", file=sys.stderr)
        return True
    except (Refused, ValueError, OSError, runtime.RuntimeError_) as exc:
        first = (str(exc).strip().splitlines() or ["unknown error"])[0]
        print(f"ERROR: starting afresh failed: {exc}", file=sys.stderr)
        player_dialog("error", "Lepton: data not deleted", f"{first}\n\nThe details are in Steam's console log.",
                      "Exit")
        return False


def offer_start_fresh(request, where):
    """Older data blocks the launch: offer to delete it (two questions) or exit.
    True when it was deleted and the launch may continue."""
    if request.root is None:
        return False
    name = app_name(request.root, request.package)
    back = f"Lepton {request.made_by}" if request.made_by else "the Lepton Runtime it was made with"
    answer = player_dialog(
        "question", "Lepton: older game data",
        f"{name}'s data in {where} was made by an older Lepton (before v0.5.0). This Lepton Runtime cannot use "
        f"or copy it.\n\nStart afresh? The old data ({size_text(request.source)}) is deleted and {name} starts "
        f"with new data. To keep playing with the old data instead, choose {back} again in the game's "
        "Properties > Compatibility.", "Start fresh", "Exit")
    if answer != SHOWN:
        if answer == NO_DIALOG:
            print(f"ERROR: {request}", file=sys.stderr)
        return False
    if not confirm_start_fresh(name, f"{name}'s old data in {where} ({size_text(request.source)})"):
        return False
    return run_start_fresh(request.root, request.package, [request.source])


def offer_two_profiles(request):
    """Data in Steam's profile and in the App Profile: keep the Library's (the
    Steam data is set aside, not deleted), start afresh, or exit. True when
    the launch may continue."""
    import lepton_other_profiles as others
    name = app_name(request.root, request.package)
    answer = player_dialog(
        "question", "Lepton: game data in two places",
        f"{name} has data in Steam's profile for this shortcut ({size_text(request.steam)}) and in its Android "
        f"Library App Profile ({size_text(request.library)}). Lepton does not choose between them.\n\n"
        "Use the Android Library's data? The Steam data is kept but no longer used.", "Use Library data",
        "Other choices")
    if answer == NO_DIALOG:
        print(f"ERROR: {request}", file=sys.stderr)
        return False
    if answer == SHOWN:
        try:
            with host.launcher_lock(), core.lock(request.root, False), core.lock(request.root / request.package, True):
                others.set_aside(request.root, request.package, request.steam)
        except (ValueError, OSError) as exc:
            tell_player(str(exc))
            return False
        print(f"Lepton: {request.package}: set aside {request.steam}; using the Library's App Profile",
              file=sys.stderr)
        return True
    answer = player_dialog(
        "question", "Lepton: start afresh",
        f"Start {name} afresh instead? Both copies of its data are deleted.", "Start fresh", "Exit")
    if answer != SHOWN or not confirm_start_fresh(name, f"both copies of {name}'s data"):
        return False
    return run_start_fresh(request.root, request.package, [request.steam], reset_library=True)


# Downloads this large are offered to be shared with the backup instead of
# copied (#79): several backups of this size do not fit on a Steam Deck.
LINK_DOWNLOADS_OFFER = 2 * 10**9


def gigabytes(size):
    return f"{size / 1e9:.1f} GB"


def choose_downloads(request, name, compat_tool):
    """The plan to carry out: REQUEST's, or one that hard-links the game's
    downloads into the backup if the player chooses it. None: cancelled."""
    import lepton_migrate as migrate
    plan, size = request.plan, request.plan.get('downloads_size') or 0
    risk = ("If the game later changes those files, the backup's files change too, so saves kept with them "
            "could not be brought back by the backup.")
    if plan.get('link_downloads'):
        answer = player_dialog(
            'question', 'Lepton: not enough space',
            f"There is not enough free space to copy {name}'s downloaded game data ({gigabytes(size)}) into the "
            f"backup. It can be shared with the backup instead, which needs no extra space. {risk}\n\n"
            "Migrate and share the downloaded data with the backup?", 'Share and migrate', 'Cancel')
        return plan if answer == SHOWN else None
    if size < LINK_DOWNLOADS_OFFER:
        return plan
    answer = player_dialog(
        'question', 'Lepton: large game data',
        f"{name}'s downloaded game data takes {gigabytes(size)}. Copying it into the backup needs that much "
        f"free space again. It can be shared with the backup instead, which saves the space. {risk}\n\n"
        "Share the downloaded data with the backup?", 'Share (saves space)', 'Copy (safer)')
    if answer != SHOWN:
        return plan
    try:
        return migrate.plan(request.root, request.package, str(compat_tool.parent), link_downloads=True)
    except (migrate.Refused, ValueError, OSError) as exc:
        print(f"Lepton: the downloads cannot be shared ({exc}); they are copied.", file=sys.stderr)
        return plan


def offer_migration(request, compat_tool):
    """Ask outside locks, then let the migration CLI revalidate and keep a
    backup. The player sees a short question; the full plan (images, base,
    backup, classification, commands) goes to the log. Says everything
    itself: False means the game does not start and nothing more is shown."""
    import lepton_migrate as migrate
    name = app_name(request.root, request.package) if request.root else request.package
    question = (f"Moving {name} to this version of Lepton requires an Android update. Existing data will be "
                "backed up first, as it could become corrupted.\n\n"
                "Migrate this application's existing data now? The backup is deleted automatically once the game "
                "has run normally for a while, and can be restored or deleted from the Leptron Launcher.")
    try:
        answer = player_dialog('question', 'Lepton: Android update', question, 'Migrate', 'Cancel')
        if answer == NO_DIALOG:
            print(f"ERROR: {request}", file=sys.stderr)
            return False
        print(f"Lepton: {request}", file=sys.stderr)
        if answer != SHOWN:
            print(f"Lepton: {request.package} was not migrated; its data is unchanged.", file=sys.stderr)
            return False
        plan = choose_downloads(request, name, compat_tool)
        if plan is None:
            print(f"Lepton: {request.package} was not migrated; its data is unchanged.", file=sys.stderr)
            return False
        # This tool's own interface: the migration needs no Leptron.
        command = [sys.executable, '-E', str(compat_tool / 'tools/lepton_interface.py'), 'migrate', 'apply',
                   '--library', str(request.root), '--package', request.package, '--runtime',
                   str(compat_tool.parent), '--yes', '--expect', migrate.plan_digest(plan)]
        if plan.get('link_downloads'):
            command.append('--link-downloads')
        if plan['classification'] == migrate.UNVERIFIED:
            if player_dialog('question', 'Unverified migration',
                             'This migration is unverified. Existing saves or sign-in may stop working. A backup '
                             'will be retained. Accept this risk?', 'Accept the risk', 'Cancel') != SHOWN:
                return False
            command.append('--accept-unverified')
        result = subprocess.run(command, check=False, capture_output=True, text=True)
        if result.returncode:
            details = (result.stdout or '') + '\n' + (result.stderr or '')
            print(f"ERROR: the migration of {request.package} failed:\n{details}", file=sys.stderr)
            lines = [line.strip() for line in details.splitlines() if line.strip()]
            tell_player(f"{name}'s data was not migrated, and the game did not start.\n\n"
                        + (lines[-1] + "\n\n" if lines else "") + "The details are in the game's Lepton log.",
                        "Lepton: Android update did not finish")
            return False
        return True
    except OSError as exc:
        tell_player(str(exc))
        return False


def app_name(root, package):
    config = read_json(Path(root) / package / "config.json") or {}
    name = config.get("name")
    return name if isinstance(name, str) and name and name != package else package


def old_profile_data(request):
    """Data from before v0.5.0: say so, keep it, end the launch. One window."""
    print(f"ERROR: {request}", file=sys.stderr)
    where = "Steam's profile for this shortcut" if request.origin == "steam" else "the old leptron run folder"
    back = (f"Lepton {request.made_by}" if request.made_by else "the Lepton Runtime it was made with")
    player_dialog("error", "Lepton: older game data",
                  f"This game's data in {where} was made by an older Lepton (before v0.5.0). This Lepton Runtime "
                  "cannot use or copy it. It is kept unchanged.\n\n"
                  f"To keep playing with it, choose {back} again in the game's Properties > Compatibility.",
                  "Exit")
    return 1


def offer_import(request, compat_tool):
    """Offer to copy the only data a Library app has into its App Profile,
    then end the launch either way: the player starts the game again."""
    where = "Steam's profile for this shortcut" if request.origin == "steam" else "the old leptron run folder"
    name = app_name(request.root, request.package)
    answer = player_dialog(
        "question", "Lepton: copy game data",
        f"{name} has data in {where}, from an earlier Lepton Runtime. This Lepton Runtime keeps each Android "
        "Library app's data in its own App Profile, which is still empty.\n\n"
        "Copy the data into the App Profile now? The original is kept unchanged. The game does not start this "
        "time: start it again after the copy.", "Copy data", "Other choices")
    if answer == NO_DIALOG:
        print(f"ERROR: {request}", file=sys.stderr)
        return 1
    if answer != SHOWN:
        print(f"Lepton: {request.package}: the data in {request.source} was not copied.", file=sys.stderr)
        return START_FRESH if offer_fresh_instead(request, where, name) else 1
    print(f"Lepton: copying {request.source} into the App Profile of {request.package}", file=sys.stderr)
    # This tool's own interface, as for a migration: the same checks as
    # lepton-runtime profile copy, the source kept and the decision recorded.
    command = [sys.executable, '-E', str(compat_tool / 'tools/lepton_interface.py'), 'profile', 'copy', '--json',
               '--from', str(request.source), '--library', str(request.root), '--package', request.package, '--yes']
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False)
        outcome = json.loads(result.stdout or "{}")
    except (OSError, ValueError) as exc:
        result, outcome = None, dict(message=str(exc))
    if result is None or result.returncode or outcome.get("status") != "ok":
        reason = outcome.get("message") or (result.stderr.strip() if result else "") or "unknown error"
        print(f"ERROR: copying {request.source} failed: {reason}", file=sys.stderr)
        # The first line only: the rest names commands, which belong in the log.
        first = reason.strip().splitlines()[0].rstrip(":. ")
        answer = player_dialog("question", "Lepton: game data not copied",
                               f"The data could not be copied: {first}.\n\nNothing was changed; the original is "
                               "kept. The details are in Steam's console log.\n\nStart afresh instead?",
                               "Other choices", "Exit")
        if answer == SHOWN and offer_fresh_instead(request, where, name):
            return START_FRESH
        return 1
    print(f"Lepton: copied into {outcome.get('profile')}; the original {request.source} is kept", file=sys.stderr)
    player_dialog("info", "Lepton: game data copied",
                  f"{name}'s data was copied into its App Profile. The original is kept unchanged.\n\n"
                  "Start the game again to play.", "Exit")
    return 0


START_FRESH = "start-fresh"


def offer_fresh_instead(request, where, name):
    answer = player_dialog(
        "question", "Lepton: start afresh",
        f"Start {name} afresh instead? Its data in {where} ({size_text(request.source)}) is deleted and it starts "
        "with new data.", "Start fresh", "Exit")
    if answer != SHOWN or not confirm_start_fresh(name, f"{name}'s data in {where}"):
        return False
    return run_start_fresh(request.root, request.package, [request.source])


def entry(argv):
    compat_tool = Path(argv[0]).resolve()
    try:
        environment = prepare(argv[1:], compat_tool, os.environ)
    except ImportOffered as exc:
        result = offer_import(exc, compat_tool)
        if result != START_FRESH:
            return result
        return retry(argv, compat_tool)
    except OldProfileData as exc:
        where = "Steam's profile for this shortcut" if exc.origin == "steam" else "the old leptron run folder"
        if offer_start_fresh(exc, where):
            return retry(argv, compat_tool)
        return 1
    except TwoProfiles as exc:
        if offer_two_profiles(exc):
            return retry(argv, compat_tool)
        return 1
    except MigrationRequired as exc:
        if not offer_migration(exc, compat_tool):
            return 1
        try:
            environment = prepare(argv[1:], compat_tool, os.environ)
        except (Refused, ValueError, OSError, runtime.RuntimeError_) as error:
            tell_player(str(error))
            return 1
    except (Refused, ValueError, OSError, runtime.RuntimeError_) as exc:
        tell_player(str(exc))
        return 1
    return run(argv, compat_tool, environment)


def retry(argv, compat_tool):
    """Prepare again after the player resolved older data, then launch."""
    try:
        environment = prepare(argv[1:], compat_tool, os.environ)
    except (Refused, ValueError, OSError, runtime.RuntimeError_) as error:
        tell_player(str(error))
        return 1
    return run(argv, compat_tool, environment)


def run(argv, compat_tool, environment):
    environment['LEPTON_VERSIONED_LAUNCH_READY'] = str(compat_tool)
    program = compat_tool / 'lepton-x86_64-entry'
    os.execve(program, [str(program), *argv[1:]], environment)


if __name__ == '__main__':
    sys.exit(entry(sys.argv[1:]))
