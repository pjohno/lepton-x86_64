# SPDX-License-Identifier: MIT
"""Shared profile routing and validation for versioned Steam launchers."""
import contextlib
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
                f"{str(decided.get('time', ''))[:10]} and is kept unchanged (leptron profiles remove deletes it).")
        if steam_data:
            raise Refused(
                f"{package} has Android data in two profiles: Steam's ({steam_profile}) and the Android "
                f"Library's ({library_profile}). Leptron will not choose between them. Compare them with "
                f"leptron profiles list, then keep one with leptron profiles import {package} --from steam "
                "or --keep library. Nothing was changed.")
        return library_profile, True, None
    if steam_data:
        return steam_profile, False, (
            f"Using this game's existing Steam profile {steam_profile}; the Android Library has none. "
            f"leptron profiles import {package} --from steam moves it into the library.")
    return library_profile, True, None


def standalone_profile(root, package):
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
        raise Refused(f"Import the existing profile {old} first: leptron profiles import {package} --from standalone. "
                      "Review and confirm the import; its source is preserved. Nothing was changed.")
    return profile, note


def default_acl(path):
    if not shutil.which("getfacl"):
        return False
    result = subprocess.run(["getfacl", "-p", "--", str(path)], capture_output=True, text=True, check=False)
    return any(line.startswith("default:") for line in result.stdout.splitlines())


def make_private_dir(path, check_acl=True):
    """As lepton-play: a new folder is mode 0700 and drops an inherited ACL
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


def tell_player(message):
    print(f"ERROR: {message}", file=sys.stderr)
    if shutil.which("zenity") and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["zenity", "--error", "--title=Lepton", "--no-markup", "--width=480",
                            f"--text={message}"], timeout=120, stderr=subprocess.DEVNULL, check=False)


def prepare(argv, compat_tool, environ):
    """Route a library app's launch to its profile and check that this tool
    may run it. Writes no preferences: which tool an app uses is Steam's
    selection (or the caller's argument), never recorded here (R11)."""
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
        core.check_marker(root)
        _, _, apk = core.load_app(root, package, verify=True)
        if Path(os.path.abspath(target)) != apk or apk.resolve() != apk:
            raise Refused(f'Expected the authoritative Library APK at {apk}. Nothing was changed.')
        profile, shared, note = choose_profile(environ.get("STEAM_COMPAT_DATA_PATH"), package, root)
        if not shared:
            raise Refused(f"Import this game's existing Steam profile first: leptron profiles import {package} --from steam, "
                          f"or {shlex.quote(str(compat_tool.parent))}/lepton-runtime profile copy --from "
                          f"{shlex.quote(str(profile))} --library {shlex.quote(str(root))} --package {package}. "
                          "Review the import and confirm it; the source data is preserved.")
        # Steam must not silently create a second profile beside old CLI data.
        standalone_profile(root, package)
        try:
            import lepton_retention
        except ImportError:
            retained = None  # no Leptron here, so nothing was retained with it
        else:
            retained = lepton_retention.find(profile)
        if retained and retained.get('recovery_state') != 'active':
            raise Refused('This app data is deliberately retained. Recover it first with: '
                          'leptron retained recover ' + retained['id'] + ' --tool-id TOOL_ID. Nothing was changed.')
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
                                f"leptron profiles reset {shlex.quote(package)}")
                if result.get('reason') == 'image':
                    import lepton_migrate as migrate
                    key = runtime.tool_metadata(compat_tool)['tool_id']
                    try:
                        plan = migrate.plan(root, package, str(compat_tool.parent))
                        message += "\n" + migrate.summary(plan)
                        message += (f"\nTo review and confirm the migration: leptron migrate {package} "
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
    if note:
        print(note, file=sys.stderr)
    return environment


def offer_migration(request, compat_tool):
    """Ask outside locks, then let the migration CLI revalidate and keep a backup."""
    if not shutil.which('zenity') or not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
        return False
    import lepton_migrate as migrate
    question = str(request) + "\n\nMigrate this application's existing data now?"
    try:
        result = subprocess.run(['zenity', '--question', '--no-markup', '--title=Lepton migration',
                                 '--width=560', '--text=' + question], check=False)
        if result.returncode:
            return False
        # This tool's own interface: the migration needs no Leptron.
        command = [sys.executable, '-E', str(compat_tool / 'tools/lepton_interface.py'), 'migrate', 'apply',
                   '--library', str(request.root), '--package', request.package, '--runtime',
                   str(compat_tool.parent), '--yes', '--expect', migrate.plan_digest(request.plan)]
        if request.plan['classification'] == migrate.UNVERIFIED:
            result = subprocess.run(['zenity', '--question', '--no-markup', '--title=Unverified migration',
                                     '--width=560', '--text=This migration is unverified. Existing saves or sign-in may '
                                     'stop working. A backup will be retained. Accept this risk?'], check=False)
            if result.returncode:
                return False
            command.append('--accept-unverified')
        result = subprocess.run(command, check=False, capture_output=True, text=True)
        if result.returncode:
            tell_player(result.stdout + '\n' + result.stderr)
            return False
        return True
    except OSError as exc:
        tell_player(str(exc))
        return False


def entry(argv):
    compat_tool = Path(argv[0]).resolve()
    try:
        environment = prepare(argv[1:], compat_tool, os.environ)
    except MigrationRequired as exc:
        if not offer_migration(exc, compat_tool):
            tell_player(str(exc))
            return 1
        try:
            environment = prepare(argv[1:], compat_tool, os.environ)
        except (Refused, ValueError, OSError, runtime.RuntimeError_) as error:
            tell_player(str(error))
            return 1
    except (Refused, ValueError, OSError, runtime.RuntimeError_) as exc:
        tell_player(str(exc))
        return 1
    environment['LEPTON_VERSIONED_LAUNCH_READY'] = str(compat_tool)
    program = compat_tool / 'lepton-x86_64-entry'
    os.execve(program, [str(program), *argv[1:]], environment)


if __name__ == '__main__':
    sys.exit(entry(sys.argv[1:]))
