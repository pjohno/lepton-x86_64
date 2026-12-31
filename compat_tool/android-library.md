# Android Library: design and maintenance notes

How the Android Library installs, updates and recovers sideloaded apps, and
why. Since v0.5.0 the Library is managed with
[Leptron](https://github.com/pjohno/leptron): its
[command reference](https://github.com/pjohno/leptron/blob/main/docs/cli.md)
and [Library format](https://github.com/pjohno/leptron/blob/main/docs/library-format.md)
are the user-facing description. Lepton, the Runtime, launches Library apps,
installs their updates into Android and keeps their App Profiles. What a launch
does with a Library is in the
[installation guide](../INSTALL-STEAM-DECK.md#android-library-profiles-and-recovery).

This record was written while Lepton still carried its own `leptron` command,
Manage Games and Install Game (removed in v0.5.0). Commands below use
Leptron's current names, except in the Operations table and the v0.4.2 notes,
which record what was built. Leptron prints the new name if you type an old one.

| Code | Responsibility |
| --- | --- |
| `tests/fixtures/android_library.py` | The Library writer the tests use to build Libraries as Leptron does (it was the in-bundle `leptron` back end) |
| `tools/lepton_library_core.py` | The Library format the runtime relies on: app entries, locks, the `.update` journal, promoting or rejecting a staged update |
| `tools/android-library-runtime` | Called by the launcher: launch decisions, Android package-manager installs, receipts |
| `tools/lepton_host.py` | Runtime host primitives: processes, Podman, mounts, the launcher lock, safe deletion |
| `tools/lepton_reset.py` | The Runtime's reset plans: the launch-option reset and the checked deletions it shares with Leptron |
| `tools/lepton_profile_inventory.py`, `tools/lepton_steam_inventory.py`, `tools/lepton_installs.py` | Read-only inventory the Runtime uses to check what a removal would affect |
| `liblepton/android_library.sh` | Launcher integration: every managed-route decision goes through its functions |
| `liblepton/ndk_auxv/runtime.sh` | NDK preparation for both routes |
| `liblepton/apk_extractor` | `apk-info-extractor --json`: package metadata without the Android SDK |

## Two installation routes

| Route | Used for | How the app is installed | Who updates it |
| --- | --- | --- | --- |
| **Managed** | Every sideloaded APK, APKM or XAPK imported by Leptron (the Launcher's **Import application**, or `leptron install`), the Play Store's own APK included | Android's package manager, natively, into `/data/app` in the profile | `leptron update` (or **Update application**); Android verifies and keeps data |
| **Legacy (baked overlay)** | Steam-distributed games, Steam shortcuts to APK files made before the library, Google sign-in games of GApps installs, development runs | Valve's route: installed once, code moved into the `app_overlay` and bind-mounted back | Replaced when the APK file changes |
| **Google Play (old)** | Apps installed from the Play Store in the shared profile of the old **Google Play (Lepton)** shortcut, which no longer starts since v0.5.0; its data is kept until `leptron profile remove-google-play` deletes it | The Play Store | The Play Store |

Managed installation is the only public route for new sideloaded apps:
Leptron imports them and adds their Steam shortcuts; the Runtime makes the
launch decisions. The legacy route stays supported, because Steam-distributed
games need it and existing shortcuts and profiles depend on it; nothing is
migrated or deleted automatically. The launcher decides the route once, in
`lepton_library_resolve`. Everywhere else it asks `lepton_managed_app` and
calls `lepton_managed_*` (profile receipt, mounts, launch rc, install). There
are no `LEPTON_MANAGED_*` tests elsewhere.

What differs in a managed launch:

- No app overlay and no `/data/steam_app` mount. Android owns `/data/app`.
- `is_app_baked` is false. The baked-APK identity checks don't apply; the
  profile receipt `lepton-managed.json` replaces them.
- OBBs are bound read-only at `/lepton/managed-obb` and linked from
  `Android/obb/PACKAGE`.
- After `app_baked=1`, the launch rc mounts the enabled Vulkan layers.
- `LEPTON_RESET_APP_DATA=true` resets the profile as for any other launch
  ([the launch option reset](#the-launch-option-reset)): the library files
  are outside the profile and stay. An unmanaged launch refuses a profile
  with a receipt.

**Profile conversion (future work).** Converting a legacy profile would mean
installing natively over an app whose `packages.xml` code path exists only
through the overlay bind mount. If that mount were missing while Android
scanned packages, Android would treat the package as removed and could
delete its data. A safe conversion needs a launch that keeps the legacy
mount until a native `install -r` has committed, plus a backup step. It is
deferred, and the library never adopts a legacy profile: `leptron install` of
an APK you already play creates a separate profile.

## Library layout

```text
ROOT/.lepton-library.json        identity marker, matched against the settings file
ROOT/Container Storage/          (earlier versions) your files; kept, no longer shared
ROOT/compatdata/PACKAGE/         the app's one Android profile, for every launch (reserved; not an app)
ROOT/PACKAGE/PACKAGE.apk|.apkm   active APK, the stable Steam shortcut target
ROOT/PACKAGE/config.json         active metadata and the user's per-app settings
ROOT/PACKAGE/obb/                versioned OBB files
ROOT/PACKAGE/.candidate/         staged update (APK, metadata, staged OBBs, rejected.json)
ROOT/PACKAGE/.previous/          APK replaced by the latest promotion
ROOT/PACKAGE/.update/            journal of an unfinished file replacement
ROOT/PACKAGE/.profiles/          one receipt per Android profile, for info
```

Each profile also holds `baked/lepton-managed.json`. It records what Android
verified (`installed`), an installation in progress (`pending`, with the
package-manager `session` and the code directory it started from), and, for
NDK preparation, `lepton-ndk-code` and `lepton-ndk-mode`.

The library root takes a shared `flock` for each launch and an exclusive one
for CLI changes, so `update` waits until managed apps are closed. While a
launch is prepared, an exclusive per-app `flock` is held, because a launch can
promote a staged update. For the whole session, the launcher holds a lock on
the app's profile folder, so a second start from Steam, the menu or
`leptron run` is refused while the app runs. Profiles of other apps, and other
profiles holding the same package (an APK outside the library, or another
library), are independent and may run at the same time.

## Metadata without the Android SDK

`apk-info-extractor --json` reads the binary manifest. It reports package,
split, versionCode, versionCodeMajor, long version code, version name,
minimum/target SDK, a literal label, the launcher activity,
`extractNativeLibs` and the archive's ABIs. Split APKs without `<uses-sdk>`
or a launcher are accepted. Labels given as resource references are not
resolved; the package ID is used instead (`leptron steam add --name`
overrides it). Bundles refuse an extractor without `--json`.

**Version codes.** Android 14 composes `(long) versionCodeMajor << 32 |
(versionCode & 0xffffffff)` (`PackageInfo.composeLongVersionCode`). The low
word is unsigned, the major is signed, and `checkDowngrade` compares the
signed 64-bit result. `dumpsys package` prints that long value. The library
stores and compares the same signed value, so `versionCode="-1"` is
4294967295 and a negative major gives a negative code. Fixtures in
`apk_extractor/test/Version*.xml` were compiled with `aapt2`. Also checked
on import: a minimum SDK above the bundled image's API level, preview
codenames, damaged or truncated archives, unsafe entry names, and consistent
package/version (and signers, when checked) across APKM members.

## Signatures: Android decides

Android's package manager is authoritative for signatures, signing-key
rotation, replacement and downgrades. Options considered:

| Option | Outcome |
| --- | --- |
| Bundle a standalone verifier | Not done. A maintained one would have to be built and shipped as another binary (the Java `apksigner` needs a JRE, which SteamOS lacks), and it would only repeat Android's check |
| Optional `apksigner` | Kept. `LEPTON_APKSIGNER` (a path, or `none`), else `LEPTON_ANDROID_BUILD_TOOLS/apksigner`, else `apksigner` on `PATH`. A failed verification is refused. Output without signer digests in a known format is an error, never "unsigned". `info` reports "checked by apksigner" |
| Lineage parsing on the host | Removed. Whether a new key is a valid rotation is Android's decision |
| Defer to Android | The default. `info` says "not checked on the host" until a profile has installed the APK ("installed and verified by Android") |

Without a host check, safety comes from staging. An update is never the
active APK until Android has accepted it.

## Update lifecycle

```text
import ─────────────► active APK (never yet installed: "not yet installed by Android")
update ─────────────► .candidate/            (replaces an earlier unaccepted candidate)
launch or apply, in each profile:
  Android installs the candidate ─► accepted ─► promote: active → .previous, candidate → active
                                  └► refused (Failure [...]) ─► rejected.json; launch stops once;
                                                               later launches play the installed version
  transient failure (timeout, interruption) ─► candidate kept and retried next launch
discard ────────────► candidate removed (active and installed apps unchanged)
restore-apk ────────► .previous → active (profiles that are newer keep their version)
```

Properties this keeps:

- The active APK is the original import, or a version Android installed. Any
  number of unverified updates replace only one another.
- Android does every replacement as `install -r` in a session. Lepton never
  uninstalls, clears data or downgrades. A profile newer than the library
  (after `restore-apk`) keeps its version and launches with a warning.
- Each profile updates independently, on its own next launch. `info`
  reports each profile's last verified version, using Steam shortcuts found
  by their APK target (so renamed ones too).
- Promotion and restore use the `.update` journal (`commit_update`). It is
  idempotent and runs again automatically on the next launch or with
  `recover`. App settings come from the active `config.json` at commit time,
  so edits made after staging survive.
- The installer streams the selected APKs from the library file into the
  session and checks each one's SHA-256 on the way. It then compares what
  Android installed (APK hashes and long version code) with the target
  before recording it.

Interruptions and what the next launch does:

| Interrupted | Next launch |
| --- | --- |
| Staging an update | Active APK untouched; the candidate is absent or complete |
| Upload into the package-manager session | Session abandoned; installed code matches `installed`; installs again |
| After Android's commit, before the receipt | Installed code matches `pending`, so it is recorded, not repeated. For an identical reinstall, a new code directory is the evidence |
| After the receipt, before promotion | Installed already matches the candidate; promotes without installing |
| Promotion or restore file replacement | `.update` journal finished first |
| Library drive missing | Managed launch stops before touching the profile; see below |

These are covered by `tests/test-android-library.py` with a fake package
manager. Interruption during upload and refusals by Android were also run on
a real NDK bundle.

## Native code and NDK translation

NDK translation is deprecated (standard bundles use Leptronator; see
`image-14/docs/leptronator.md`). This section describes how the launcher
prepares ARM64 code in the development bundles that still include it.

The legacy route prepares ARM64 games in `ndk_prepare_installed_app` after
installing into the app overlay. Managed apps bypass that, so the runtime
reports Android's installed code directory and an identity of the installed
code, and `ndk_prepare_managed_app` then:

- patches the SEVL/SEV/WFE hints in `DATA_OVERLAY/app/.../lib/arm64/*.so` (the
  profile's `/data` upperdir, owned by the host user) before the app starts;
- records the translator mode with the code identity, and re-evaluates both
  when the code changes. Android uses a new directory for every
  installation, even of identical APKs, so the directory is part of the
  identity. An early-exit fallback to the light mode lasts until then;
- leaves APKs alone. Android doesn't re-verify extracted libraries, and the
  installed-APK hashes Lepton compares are of the APK files only;
- records nothing without the reviewed translator, so a later NDK bundle
  still prepares the code.

The zygote's translator mode is set before Android boots. A launch that will
install new code therefore uses the light mode rather than the old code's
choice (`lepton_managed_install_pending`). Apps with
`extractNativeLibs=false` (for example AAAAXY) have nothing to patch and keep
the light mode, as on the legacy route. Configuration splits install into the
same `lib/arm64`.

### Legacy `cmd` wrapper operations

The managed installer calls `cmd_real` directly, because the wrapper's
post-install step moves code into the legacy overlay. What each wrapper step
means for managed installs:

| Legacy step | Managed route |
| --- | --- |
| Grant runtime permissions | `install-create -g`: requested runtime permissions are granted at install, as `adb install -g` does for unmanaged installs. This is a Lepton compatibility choice, so games don't stop at permission prompts; Play Store installs keep Android's normal prompts |
| `compile -m speed-profile` | Not repeated. Android 14 runs dexopt for the install reason during the session |
| Unmount / remount Vulkan layers around installs | Layers are mounted only after `app_baked=1`, after the managed install, so nothing is mounted in an old code directory during replacement |
| OBB link to the overlay | Replaced by the read-only `/lepton/managed-obb` link; an occupied OBB path stops the launch |
| Move code into `/data/steam_app` and bind-mount | Not applicable: Android owns `/data/app` |
| Copy `steam_appid.txt`, `UECommandLine.txt` | Steam-distributed games only |

## Recognising library launches

A launch is a library launch when its target, the file the Steam shortcut or
`leptron run` names, is a library app's own APK: `ROOT/PACKAGE/PACKAGE.apk`
or `.apkm`, where `ROOT/.lepton-library.json` is a valid marker
(`lepton_library_core.recognise`). The runtime reads no settings to decide,
so library games start without Leptron installed, and with Leptron's
settings missing, damaged or naming another library.

| Situation | Behaviour |
| --- | --- |
| Library app, library connected | Launches normally |
| Library app, drive disconnected (the APK is missing) | Stops: "The game file is missing … reconnect it"; nothing changed |
| Marker damaged, a link, or not the user's folder | Stops: invalid marker; the marker is never replaced |
| Library app files without a marker | Stops: never launched as an ordinary APK, which would start a second profile |
| Any other APK, Steam game or Google Play | Launches without the library, connected or not |

Nothing is created at a missing location, and an empty mount point is not
taken for the library. Shared folders may not be, contain or lie inside any
folder holding a library marker.

## Saved launch switches

`config.json` may hold `launch_settings`, which Leptron's Launcher writes:
`video_hwaccel` and `gamepad_hotplug`, each `true` or `false`. At a library
launch, from Leptron or Steam, each saved switch becomes its launch option
(`LEPTON_VIDEO_HWACCEL`, `LEPTON_GAMEPAD_HOTPLUG`) unless the launch already
sets that option: a Steam Launch Option always wins. Any other value is
ignored and never stops a launch. Updates keep the switches, like the app's
other settings (interface 1.13, `library-launch-settings`).

## Container Storage

Earlier versions created `ROOT/Container Storage` and shared it with every
Lepton profile, even with `LEPTON_SHARED_FOLDERS=none`. That automatic
sharing is gone (decision 78): no folder is shared unless named, and new
libraries have no Container Storage. An existing
folder and its files stay on disk, untouched; the profile's old link to it
is removed at the next launch like any shared folder that is off. To keep
using it, share it explicitly, the one folder of a library that may be
shared:

    LEPTON_SHARED_FOLDERS="Container Storage=~/Android_Library/Container Storage" %command%

Other cases:

- **Removing or renaming an app.** `uninstall` deletes only the library's
  files in `ROOT/PACKAGE`. Container Storage and profiles are kept unless
  `--remove-profiles` or `--purge` is given ([below](#profiles-uninstalling-and-cleaning-up)).
- **Changing the association.** `leptron library disconnect` clears the
  selection only. `leptron library use PATH` adopts an existing library by its marker.

### Choosing a location

`init`, and the first `install` (which sets up `~/Android_Library`), look at
the location first:

| Location | Result |
| --- | --- |
| Does not exist | Created (only that directory; its parent must exist) |
| Empty directory | Initialised |
| Valid library (marker) | Adopted; nothing in it changes |
| Other files, no marker | Warning listing what is there. On a terminal it asks; otherwise it refuses unless `--yes` is given. Without confirmation nothing changes |
| Marker unreadable, wrong schema or no identity | Error; the marker is never replaced |
| On FAT32, exFAT or NTFS (including `fuseblk`) | Error before anything is created |
| The top folder of a drive or partition (a mount point, such as `/run/media/deck/MySDCard`), empty or not | Error naming a folder inside it (`.../Android_Library`); `--yes` does not override it. An existing library there is still adopted |

Initialising only ever adds the marker (an existing `Container Storage`
folder is kept as it is). Existing files are never
moved, changed or deleted. The marker is written with a hard link, which fails
rather than replace a marker that appeared meanwhile. If initialisation fails
part way, it removes only the directories and marker it created.

**Filesystems.** The library needs a Linux filesystem with hard links and Unix
permissions: ext4 (SteamOS formats SD cards as ext4), btrfs, xfs or f2fs.
`init` reads the filesystem type of the location (or its nearest existing
parent) from `/proc/self/mountinfo` and refuses `vfat`, `msdos`, `exfat`,
`ntfs`, `ntfs3` and `fuseblk` (ntfs-3g, exfat-fuse) before creating anything.
On any other filesystem that cannot create the marker's hard link, the
error says so and nothing is left behind.

**Not at the top of a drive.** A new library always gets a folder of its own,
so its files never mix with the rest of a card or partition. `init` reads the
mount points from the same `/proc/self/mountinfo` and refuses a location that
is one, with `--yes` too; any other folder name inside it is fine.
`init --dry-run --json` reports such a location as state `mount-root` with a
`suggestion` (`<location>/Android_Library`); Leptron offers to create that
folder. A library created at a drive's top folder before this
check keeps working: `status`, `list`, launches, `forget` and adopting it
again with `init --path` are unaffected, and nothing is moved or deleted.

**Listing apps.** `list` and `status` show a directory as an app only if its
name is a package name and it holds that package's `.apk` or `.apkm`, a
library transaction (`.update`, `.candidate`, `.previous`) or a
`config.json` that is unreadable or names the package. Such entries that are
damaged or interrupted are reported as errors. Files, symbolic links and other
folders whose names merely look like package names (`notes.txt`,
`com.example.backup`) are ignored.

## Profiles, uninstalling and cleaning up

See [Recovering an App Profile](app-profile-recovery.md) for older data or
profiles with missing or damaged metadata.

Leptron's `profile`, `uninstall`, `steam remove` and `library empty|remove`
commands let a user reclaim storage without knowing where Lepton keeps
anything. Until v0.5.0 they were the in-bundle `leptron profiles`,
`uninstall --purge`, `remove-from-steam` and `library reset|remove`, in
`tools/android_profiles.py`. The Runtime keeps the read-only inventory they
rely on (`lepton_profile_inventory.py`, `lepton_steam_inventory.py`) and
checks each deletion itself.

### What is a Lepton profile

A profile is the folder that `STEAM_COMPAT_DATA_PATH` names for a launch.
Discovery looks in the following places:

- `compatdata/` of every Steam library in `libraryfolders.vdf`, including
  SD cards. A library whose drive is missing is reported, and nothing in it
  is listed or changed.
- `compatdata/` of every connected library (configured or used before):
  `leptron run`'s profiles since v0.4.0-beta.1. Each entry is checked on its
  own. A link is not followed, and the folder is never deleted as a whole.
- `~/.local/share/lepton-compat-data/`: `leptron run`'s profiles from
  earlier versions, still found and still used.
- Every profile named by a receipt (`.profiles/`) of a connected library:
  the configured one, any library used before
  (`~/.config/lepton-x86_64/android-libraries.json`, kept by `forget`) and
  one named with `library … --path`.

Lepton creates only `baked`, `internal`, `external`, `lepton-apkm` and
`media0` in a profile. A folder holding none of these names is not listed,
which covers every Proton prefix. A listed folder falls into one of three
groups.

**Positively Lepton's.** `baked/` is a real folder and has one of the
following, and nothing below applies:

- *A runtime fingerprint.* `baked/lepton-runtime-fingerprint` holds 64 hex
  digits. Every launch since 2026-11-09 writes it first.
- *The layout of an earlier release.* Valve's Lepton 3 and this port before
  fingerprints left `baked/data_overlay/`, the Android `/data` overlay, as a
  real folder. With it they left at least one more of `app_overlay/`,
  `data_workdir/`, `app_workdir/` (folders) or `app_hash`,
  `app_install_complete`, `app_mount_dir` (files). Every one of those
  entries that is present must be of that kind. These names only occur
  together in a Lepton profile. Lepton 3 kept shared storage in `media0/`.

`profiles list` shows which evidence identified a profile (`evidence`).
Such profiles are listed, reset and removed normally, and `clean` removes
them when they are orphans.

**Needs the user's check (`ambiguous`).** Owned names are present, but there
is no evidence: `baked/` has neither of the above, its fingerprint is
damaged, its `lepton-managed.json` is damaged, or there is no `baked/` at
all, only `internal/`, `external/` or similar (for example what the old
launch-option reset left). These are listed with the reasons. `clean` never
touches them, and they are never orphans. `profiles remove --force`
deleted only Lepton's own folder names in one. Any other file is kept, and so is the folder then.
They cannot be reset.

**Never deleted (`unsafe`, listed in `blockers`).** Proton files beside
Lepton's (`pfx`, `version`, `config_info`, `tracked_files`, `pfx.lock`), a
symbolic link or file where Lepton keeps a folder, or a folder that cannot
be read. No command deletes anything in it, not even `--force`. Manage
Games only explains it and opens it in the file manager.

| Type | Recognised by | Notes |
| --- | --- | --- |
| `library` | `baked/lepton-managed.json` | The library is its recorded identity (`library` in the receipt, written by `android-library-runtime` since this change), else the library whose receipt names the profile |
| `google-play` | The Google Play shortcut's target, or its fixed AppID (`crc32('"<target>"Google Play (Lepton)') \| 0x80000000`) when the shortcut is gone | Made by earlier versions; Lepton no longer starts it (Phase 3g.2). Still recognised, so a removal check names its data. Shared: every game installed through it and the sign-in |
| `steam-game` | `compatdata/<AppID>` with a store AppID (below 2³¹) | Steam manages these: never orphaned |
| `legacy` | `internal/<package>` or `baked/app_mount_dir` | Shortcuts made before the library, straight to an APK |
| `google-game` | Add Google Game's record file `lepton-google-game` beside Lepton's folders (GApps installs) | A game with its own Google sign-in, outside the library. `reset` keeps the record (Google Sign-in lists the game by it); `remove` deletes it too |
| `unknown` | None of these | For example a profile whose first launch was interrupted, or one that was reset |

**Orphans.** A profile is called orphaned only on positive evidence, and only
when it is identified, not in use, not shared and not a Steam game:

- A Steam profile whose non-Steam AppID has no shortcut in any account, with
  every account's `shortcuts.vdf` read successfully.
- A library profile (Steam or standalone) whose app is no longer in its
  library, while that library is connected.

None of the following makes a profile an orphan: a disconnected library or
Steam library, an unreadable shortcuts file, or a shortcut that points to a
missing file. A shortcut's AppID is `crc32('"<target>"<name>') | 0x80000000`
of the name it was created with, and renaming the shortcut in Steam keeps it.
Deleting and re-adding a shortcut with the same name and target therefore
reuses the profile, which is why `clean` always shows its plan first.

**In use.** A profile is in use when any of these hold:

- a running `lepton=true` container's `STEAM_COMPAT_DATA_PATH` label names
  it;
- a process has the profile as its working directory, or as its
  `STEAM_COMPAT_DATA_PATH`;
- something is mounted at or below it, in the host's mount table or in
  rootless Podman's namespace (`podman unshare cat /proc/self/mountinfo`),
  where container overlays live.

If Podman or either mount table cannot be read, nothing is deleted. A
stopped container of the profile is removed by name (`podman rm NAME`).
Nothing global (`podman system reset`, `cleanup_all`) is ever used. A
process is named with its program (`process 1234 (reaper) uses it`), so a
leftover can be recognised.

Lepton's own overlays and bind mounts live in the container's mount
namespace, not in the profile. A mount inside a profile is therefore usually
the leftover of a stopped container. When mounts are the only reason a
profile is in use and it has stopped containers, the plan removes those
containers first instead of refusing. Before anything moves, execution
checks again that nothing is mounted anywhere inside each folder it deletes
from, so nothing is deleted if the mount is still there. Otherwise the
refusal suggests restarting the Deck, which clears leftover mounts. Nothing
is ever unmounted by force.

### Shared Library profiles

Steam, the desktop menu, `leptron run` and `leptron update --now` use
`ROOT/compatdata/PACKAGE`. The versioned launcher resolves this profile before
Android starts. Every launch of a Library app uses this one profile: a
direct launch naming another (`--data-root`, or `lepton-runtime launch
--profile`) is refused and changes nothing. Inspecting, copying, importing,
migrating and resetting other profiles still work.

Old Steam or CLI data is preserved. If it has not been imported or explicitly set
aside, launching stops. When the Library's profile is empty, the launch offers
to copy the old data into it (`lepton-launch-dialog`, which also works in Gaming
Mode); after the copy it ends, and the game is started again. Old data without
`profile.json` (made before v0.5.0) is unsupported: the launch says so and keeps
it. Without a display, the refusal names the `leptron profile copy`
procedure. Two profiles with data are never silently merged or chosen. Old CLI data that
positively belongs to another Library is left alone. Import copies data into the
Library with confirmation and retains its source.

A Library launch creates `ROOT/compatdata` (mode 0700, no inherited ACL) and
refuses it if it is a link or not the user's. The launcher normally refuses a
profile inside the library, so that no Steam folder or profile mount can
expose the library. It allows exactly `ROOT/compatdata/PACKAGE`, a real
folder, because of a profile it mounts only `external/` and its overlay
layers. Every other overlap, and any profile elsewhere in the library, is
still refused. Shared folders can never hold the library, its `compatdata`
or a profile.

Profile management treats `compatdata` as reserved. Discovery scans the
`compatdata` of every connected library (the configured one, and those used
before), entry by entry, as well as the old location. It finds profiles whose
app or receipt has gone. Their IDs are `standalone-PACKAGE`, with a hash
suffix when the same package has profiles in several places. Profiles of a
library on a removed card are not listed. `status --json` reports their disk
use as `profiles_size`, separate from `apps_size` and `storage_size`.
`uninstall` keeps them, and `--purge` removes those of the app.
`library reset|remove` remove every profile that belongs to the library,
including those of apps uninstalled before. `library remove` then removes
`compatdata` only if it is empty. The folder is never deleted as a whole:
ambiguous profiles, links and other files in it are kept. The shader cache
(`~/.cache/lepton-shadercache/PACKAGE`) is shared by every `leptron run`
profile of a package, so it is deleted only with the last of them.

### Runtime identity and `profile.json` (v0.5.0)

A profile's Android data belongs to one Android image and one sysbake (the
base its overlay sits on). `lepton_runtime.py` identifies both by content:

- **image ID**: the digest of `compat_tool/images/rootfs` (names, types,
  modes, link targets and file contents, the same tree digest bundle
  validation uses). Tool name, version, host-side scripts and
  `rootfs_overlay` are not part of it, so the same image in two releases has
  the same ID, and any change Android could see gives a different one.
- **base ID**: the digest of `compat_tool/sysbake` and `sysbake.xattrs`.

Both are cached in `~/.cache/lepton/runtime-identity/`, keyed by the tool's
folders and validated by a stat stamp of every file (size, mtime, inode,
mode), so a routine launch reads metadata only; a changed file is hashed
again. An installed tool also keeps the same record in
`compat_tool/.lepton-runtime-identity.json` (written when it is installed,
or the first time an older install computes its identity), checked the same
way, so a caller with another `XDG_CACHE_HOME`, such as Leptron's window,
does not hash the image again. The old four-file fingerprint (`lepton-runtime-fingerprint`) is still
written and checked, so earlier releases recognise their profiles.

Each profile records its pin in `baked/profile.json`: schema, profile ID,
package and library, the image and base IDs, the legacy fingerprint, the
Android build fingerprint, SDK, security patch, build type and tags, GApps,
translator, the platform signing certificate (SHA-256 of
`framework-res.apk`'s certificate) and the declared KeyMint HALs, a state (`ready`, or an operation in progress), and a short
history. Android data without one was made before v0.5.0: it is
unsupported, and a launch refuses it with an explanation and the explicit
reset (nothing is converted or deleted). A launch is also refused, and
nothing is mounted or changed, when `profile.json` is damaged or from a newer Lepton, when the
profile is in the middle of an operation, or when the image differs. When
only the base differs, the launch uses the profile's own base, kept in the
base store (`ROOT/.lepton/bases/<base ID>` for library profiles, otherwise
`~/.local/share/lepton/bases`), if it is there. A different tool selected in
Steam therefore never discards or recreates a game's data.

Every launch and every management operation on a profile takes an exclusive
lock on its folder (`flock`), held until the container exits, whichever
route the profile was reached by. A second launch, or a reset or removal
of a running profile, is refused with a message; nothing is changed.
Restore, recovery and a failed migration's rollback put a backup folder in
the profile's place: the backup is locked before it is renamed in, and a
lock is only granted on the folder the profile path names at that moment, so
a launch waiting meanwhile never runs on the folder that was replaced. `leptron profile list` and `profile info` show the profile ID and pin.

### One profile for Steam, the menu and `leptron run`

Select a versioned Lepton tool in Steam's Properties > Compatibility, as with
Proton. Its shared launcher resolves the Library profile, validates the selected
runtime and records a compatible assignment for menu and CLI launches. It never
substitutes the management utilities' preferred tool. Incompatible choices stop
safely and offer the existing confirmed migration procedure with backups.
Existing Steam profiles must be imported before the Library profile is used;
conflicting data requires an explicit decision.

The separate development Steam dispatcher has been retired. See the
[cleanup and reassignment guide](../INSTALL-STEAM-DECK.md#retiring-development-dispatcher-tools).
Desktop launchers continue to resolve the app's recorded tool through the shared
launcher infrastructure; they are not additional Steam compatibility tools.

### Installing, replacing and removing tools never strands a profile

- **Install** extracts the bundle privately and checks every Android rootfs
  and sysbake entry against the verified archive. It then gives each entry
  its canonical mode, the archived mode limited to `0755` (no setuid, setgid
  or sticky bits, and no group or other write). The same bundle therefore
  always installs with the same image and base IDs, whatever the umask,
  inherited ACLs or filesystem. Any difference from the archive stops the
  installation before anything is replaced. The tool's IDs are recorded in
  `compat_tool/.lepton-runtime-seal.json`, and reading the whole image once
  also fills the identity cache and the tool's own identity record. `compat_tool/tools/lepton_runtime.py verify
  TOOL/compat_tool` reports whether an installed tool still matches that
  record, and what differs; it never changes anything. `leptron runtime list` and `runtime info` show each
  tool's image, base and Android build, whether it still matches what was
  installed (a changed image is reported, and named when a launch is
  refused), and every profile whose runtime is no longer installed, with
  what made it.
- **Replace** (`--replace`, or choosing to replace in the installer): before the previous
  copy is deleted, every profile it can run is checked. A profile whose image
  the new version also has, but on another base, gets its base stored first.
  A profile whose image the new version does not have keeps the previous
  copy: the installer says which games need it and keeps it as
  `<folder>.previous-<date>`. Launches refuse an incompatible replacement;
  restore or reinstall a compatible versioned tool, or confirm a migration.
- **Remove** (`leptron runtime remove`): the preview lists the
  profiles that would be left without a runtime, and those whose base will be
  stored. Bases are stored before anything is deleted; if one cannot be, the
  removal stops and nothing is removed. Removing the last tool with a
  profile's image is still allowed after the warning, because the data stays
  and installing the same bundle again brings it back.
- A tool deleted by hand: desktop and CLI launches require a replacement
  choice and validate it against the profile. In Steam, select an installed
  versioned tool. `tools runtimes` lists profiles whose runtime is missing;
  reinstalling a compatible bundle preserves their data.

### Importing a profile into the library

A game's Android data can live outside the library: in Steam's
`compatdata/<AppID>`, or for `leptron run` in
`~/.local/share/lepton-compat-data/PACKAGE`. To give a game the library's
single profile, import one of those:

```sh
leptron profile copy APP --from PROFILE              # shows the plan, then asks
leptron profile copy APP --from PROFILE --replace    # the library's profile becomes a backup
```

- Only a profile whose Android Library receipt names the game is imported,
  and only while it is not running (its lock is held for the whole copy).
- The copy is made with `cp -a` in Podman's user namespace into a folder
  inside the locked target, and put in place when complete (`baked/` last).
  The original is never changed: remove it with `leptron profile remove`
  when you no longer need it.
- The copy's shared-storage link `data/media/0` points at
  `/lepton/profile-external`. Profiles made by early versions linked their own
  absolute host path, which breaks once the profile is elsewhere.
- MediaProvider's `internal.db` (an index of the system image's own media,
  which can hold the old host path) is left out; Android rebuilds it.
- The copy is pinned to the runtime the profile already used (its
  `profile.json`). Android data without `profile.json` was made before v0.5.0
  and is not imported.
- There must be room for one copy plus 10 %.
- Nothing is merged and nothing is chosen silently: several candidate
  profiles, or a library profile that already holds data, stop the import
  and show both (size, last change). The choice is recorded in the app's
  `config.json` (`profile_sources`), and the shared versioned launcher follows it.
- `--replace-existing` moves the library's profile to
  `ROOT/.lepton/backups/PACKAGE/<id>/` (with `backup.json`) first.
- Steam shortcuts and artwork are not touched. To launch the imported
  profile from Steam, select a compatible versioned tool for the existing shortcut.

### Moving a game to another Android image: `leptron profile migrate`

A game's data never moves to another Android image by itself. To move it:

```sh
leptron runtime list --for APP                # installed Runtimes, and why each is or is not eligible
leptron profile migrate APP --runtime R       # shows the plan, then asks; --yes for scripts
leptron profile backups [APP]
leptron profile restore BACKUP_ID             # the current profile becomes a backup
leptron profile delete-backup BACKUP_ID
TOOL_ROOT/lepton-runtime migrate recover --library LIBRARY --package PACKAGE   # undo an interrupted migration
```

Only the library's profile (`ROOT/compatdata/PACKAGE`) is migrated; import a
Steam profile first. A migration:

1. checks, changing nothing: the profile has data, is not running and is not
   in the middle of another operation; its runtime is known (a profile
   without `profile.json`, made before v0.5.0, is refused); its base is in
   the base store or in an installed tool; there is room for the backup
   copy plus 10 % (the installed app is not copied, see below); the destination tool's launcher honours runtime pins
   (v0.5.0 or later); and the move between the two images is not known to be
   incompatible (below). Every reason is listed.
2. under the profile's lock: stores the base, copies the whole profile to
   `ROOT/.lepton/backups/PACKAGE/<id>/` (with `backup.json`), and marks the
   profile `migrating`, pinned to the new image on its own base. The
   installed app (`baked/data_overlay/app`) and the unpacked APK cache
   (`lepton-apkm/`) are hard-linked, not copied, so they take no space
   twice: Android never changes those files in place, it installs an update
   into a new folder and deletes the old one, and the backup keeps its own
   link to the old files. `backup.json` lists the linked folders
   (`linked`). Where hard links are not possible (another filesystem), they
   are copied as before. Manual backups (`leptron profile backup`) are made
   the same way. A backup's own size (`own_bytes` in
   `lepton-runtime migrate backups`) counts only what deleting it frees.
3. starts Android once on the new image through the destination tool, in
   `leptron update --now`'s mode: no game is started; Android boots, runs its update
   path, and the library's package is reconciled and verified; then it shuts
   down. Only this start may use the `migrating` profile (a one-time token).
4. on success marks the profile `ready` and keeps the backup. If Android does
   not finish, or the command is interrupted, the backup is put back and the
   profile is exactly as it was.

**Downloads (optional).** A game's folder in shared storage
(`external/Android/data/PACKAGE`) usually holds the data it downloaded after
installation, which can be tens of GB. `lepton-runtime migrate plan` reports
its size (`downloads_size`). With `--link-downloads` (plan and apply), the
backup hard-links that folder as well, so a migration needs almost no extra
space. This is the user's choice and a risk: many games, Unity games in
particular, keep their saves in the same folder, and a game that changes a
file in place changes the backup's file too. The backup then cannot bring
back what was kept there. The plan says so, and the choice is part of the
confirmed plan (`--expect`).

A migration backup is deleted automatically once the game has had 5 normal
sessions on the new image **and** 14 days have passed since the migration.
A normal session is a launch from the Library in which the game ran for 30
seconds or more after it started, whether it ended by the game exiting or by
Steam's Stop; the migration's own Android start does not count. The count is
kept in the backup's `backup.json` (`sessions`) and starts again when a
backup of the game is restored. The deletion runs after a session has ended,
never during a launch, and only when nothing uses the backup; otherwise it
waits for a later session. Manual backups and the backups a restore makes
are never deleted automatically. Lepton can tell that the game ran, not that
its saves are right: after the deletion there is no way back to the old
image with that data.

If the machine stops during step 3, every launch refuses the profile and
says to run `lepton-runtime migrate recover`, which puts the backup back.
`leptron profile restore` brings back any backup later; whatever was played
since is not lost, because the profile it replaces becomes a backup too.

#### Verified, unverified and known-incompatible moves

Every move between two images is classed; `--list` and the plan show the
class and every reason.

| Class | When | What happens |
| --- | --- | --- |
| known-incompatible | the same image; adding or removing Google services; moving between standard Lepton and Lepton TV; an older Android (SDK) or security patch (keys in Android Keystore have been upgraded to the newer patch level and cannot be used again); a different platform signing certificate (or, for pins without one, different build tags such as `release-keys` / `test-keys`); losing the ARM64 translator; an unknown SDK or translator; an image reporting the same Android build fingerprint (Android would not run its update path); a pair recorded as incompatible | refused |
| unverified | NDK translation ↔ Leptronator; a change of build variant (`user` ↔ `userdebug`/`eng`; towards a debuggable image the warning adds that anything with adb access can read the game's private data); an older build of the same Android (its build stamp, such as `20261203.195102`, is earlier); a change of the declared KeyMint HALs | allowed only with `--accept-unverified` (or by answering a separate question at a terminal); each reason is shown as a warning and recorded in the profile's history |
| verified | Android's standard update path (same signing keys, build variant and translator; a newer build of the same or a newer Android), or a pair recorded as verified | goes ahead after the usual confirmation |

A backup is made in every class. Changing translator regenerates nothing in
the profile: Android recompiles ARM64 apps' code for this computer under either
translator, Leptronator's extracted copies of an app's own libraries
(`cache/berberis_extract`) are valid on any image and ignored by NDK
translation, and Lepton's NDK mode setting stays for a move back.

Validated pairs are recorded by image ID in `image-transitions.json`: one
shipped in a tool's `compat_tool/` folder, and the user's own
`~/.config/lepton/image-transitions.json`:

```json
{"schema": 1, "transitions": [
  {"from": "<image ID>", "to": "<image ID>", "status": "verified", "evidence": "what was tested"},
  {"from": "<image ID>", "to": "<image ID>", "status": "incompatible", "evidence": "what broke"}]}
```

A `verified` record lifts only the unverified warnings; it never allows a
known-incompatible move. An `incompatible` record refuses the pair and wins
over a `verified` one.

Not checked automatically in this release: Google accounts and GMS state, and
keystore upgrade errors in the log. Google-services migration is not offered.

### Disk space

Image transitions keep data on purpose: the original base of every profile,
a full backup for each migration, restore and replacing import, and the Steam
or standalone profile an import copied from.

```sh
leptron storage                       # sizes of Library and Runtime contents
leptron storage free                  # free space, previous Runtime copies
leptron storage free --base BASE_ID   # preview deleting one unused preserved base
```

The report marks profiles an import superseded and every backup with the
command that deletes it (`leptron profile remove`, `leptron profile
delete-backup`); those hold game data and are never deleted by the
reclaiming operations, which delete only:

- stored bases no profile and no backup is pinned to (a launch takes a base
  other than its tool's own from the store only); while any profile's
  metadata cannot be read, every base is kept;
- leftovers of interrupted operations: partial or incomplete backups, a
  profile folder an interrupted restore or rollback moved aside, a base copy
  that never finished. A leftover beside a profile is kept while that profile
  is locked or in the middle of an operation.

Each item is checked again just before it is deleted. With a configured
library on a disconnected drive, `reclaim` refuses (its profiles and backups
could not be taken into account).

### Operations

As built in the in-bundle `leptron` before v0.5.0. Leptron's equivalents are
`reset`, `profile remove`, `profile clean`, `uninstall --keep-data|--delete-data`,
`steam remove`, `library empty`, `library remove` and `library disconnect`;
their plans are checked by the Runtime in the same way.

| Command | Deletes | Keeps |
| --- | --- | --- |
| `profiles reset ID` | `baked/` except the fingerprint, `internal/`, `lepton-apkm/`, `Android/` in `external/` (app files, saves; also in `media0/`, its older name), the profile's library receipts | The shortcut, the library APK, the rest of `external/` and `media0/` (the user's files), the folder. The next launch creates a fresh profile there |
| `profiles remove ID…` | Every Lepton folder in it, its receipt, a stopped container, a standalone profile's shader cache; then the folder if nothing else is in it. Several IDs make one plan, confirmed once; one refusal refuses all. `--force` also takes ambiguous folders | The shortcut and library APK; any file Lepton did not create; never an unsafe folder |
| `profiles clean` | Orphans as for `remove`; finishes interrupted removals; receipts of missing profiles (when their parent folder exists) | Everything else |
| `uninstall PKG` | The library's files in `ROOT/PKG` (APK, OBBs, `.candidate`, `.previous`, receipts) | Profiles, shortcuts (refused while one exists), Container Storage, unknown files in the app folder |
| `… --remove-shortcuts` | Every account's shortcuts whose target is the library APK (renamed ones included) | Other shortcuts; `config.vdf` (a leftover tool mapping is harmless and `lepton-add-game` replaces it) |
| `… --remove-artwork` | `grid/<AppID>{,p,_hero,_logo,_icon}.*` and `<AppID>.json` of the removed shortcuts (non-Steam AppIDs only) | Other artwork |
| `… --remove-profiles` | The app's library profiles belonging to this library | Legacy profiles of the same package, Google Play, profiles whose library cannot be told |
| `uninstall --purge` | All of the above | Container Storage |
| `remove-from-steam PKG` | The app's shortcuts (and with `--remove-artwork` their artwork) | The app and its profiles |
| `library reset` | `uninstall --purge` of every app; leftovers of interrupted library operations (`.removed-*`, `.import-*`, `.metadata-*`, `.lepton-removing`) | The marker, Container Storage (unless `--delete-container-storage`, which empties it), anything else at the root |
| `library remove` | `reset`, then the marker, the setting (if it is the configured library) and its entry in the known libraries; the root folder only when empty and not a mount point | Container Storage unless asked; anything not the library's |
| `forget` | The setting only | Everything |

`library reset|remove --path DIR` works on a library that is not the
configured one, such as an old library at the top of an SD card that was
forgotten. It requires a valid marker at `DIR`, so an
empty mount point is refused. The root itself is never deleted
recursively: only app folders (`is_app_entry`), the marker, Container
Storage when asked and the known leftovers. Everything else, a Steam library
on the same card for example, is listed as kept.

### Plans, confirmation and execution

Every operation builds a `Plan` from the disk: actions (`delete`, `rmdir`,
`container`, `receipt`, `shortcut`, `artwork`, `marker`, `forget`), what is
kept and why, refusals, notes, the bytes to free, whether Steam must be
closed, and a digest of the actions. `--dry-run` prints it, and `--json`
prints it for front ends. Without `--yes` a terminal is asked and anything
else is refused. `execute` then does the following:

1. Takes the launcher's per-user lock (`XDG_RUNTIME_DIR/lepton.lock`, as
   `lepton_open_lock`), so no game starts meanwhile. For library files it
   also takes the library root's exclusive lock, which every managed launch
   holds shared, so it fails while a library game runs.
2. Builds the plan again and compares the digest with the confirmed one
   (`--expect`; Leptron always passes it). Any change refuses the run.
3. Refuses if the plan has refusals, or if it changes shortcuts while Steam
   runs. Steam rewrites `shortcuts.vdf` from memory when it exits.
4. Runs shortcut, artwork and container actions. Shortcuts are removed
   atomically, the remaining entries renumbered, and the previous file kept
   as `shortcuts.vdf.leptron-backup`. An entry whose target changed is kept.
5. Moves every entry to delete into `.lepton-removing/` of its folder, one
   rename each, which never follows a link. Before each move it checks that
   the parent path has no symbolic links and that nothing is mounted at or
   below the entry. A profile's `baked/` moves last. Moving a folder to
   another parent needs write permission on the folder itself, which
   Android's folders (owned by the user's subordinate IDs) do not give, so a
   refused rename is repeated in Podman's namespace
   (`podman unshare python3 -I -c 'os.rename(...)'`). It is never a copy.
6. Empties those trash folders: `podman unshare rm -rf --one-file-system`,
   which deletes files owned by the user's subordinate IDs and mode-000
   folders without sudo. Without Podman it makes folders writable and uses
   `shutil.rmtree`, which does not follow links.
7. Removes receipts, the marker, empty folders and the setting.

**Interruption.** After step 5 a profile is either still identified
(`baked/` is still there) or holds only `.lepton-removing`. Listing shows it
as `interrupted`, and `clean` (or the same command again) finishes it. Every
step can be run again: entries already gone are skipped, so running a
command twice is safe.

**Not automatic.** Nothing deletes profiles by itself. Installing, upgrading
or removing a Lepton tool never runs these commands (a test checks the
installer, `lepton-manage-installs`, the old release manager and the
runtime), and the launcher's own reset stays the explicit
`LEPTON_RESET_APP_DATA`.

### The launch option reset

`LEPTON_RESET_APP_DATA=true %command%` in a game's Steam launch options
resets the profile that launch uses, in Gaming Mode and Desktop Mode alike,
for library apps, APK shortcuts made before the library, Steam games and
Google Play (whose profile holds every game installed through it). An explicit
reset can start afresh on another Android image: the versioned entry
routes to the shared profile without requiring its old runtime to match.
The reset still checks that the profile is safe to delete. Its saved tool
assignment is updated on the next normal Steam launch after the reset option
is removed, so a refused reset does not change the assignment.

It uses the same reset as `profiles reset`: `check_kept_app_data` calls
`clear_baked_app_data`, which calls `android-library-runtime reset-profile`,
which calls `lepton_reset.launch_reset`. That function uses
`reset_actions` and `carry_out`, which `profiles reset` uses too. Only the
unpacked APK cache (`lepton-apkm/`) stays, because the launch is already
using it.

Version 0.4.0-leptron-1 refused this for library apps. Before the shared
reset, the launcher deleted only `baked/` with `rm -rf`. For a library app
that left the library's receipt (`.profiles/KEY.json`) still claiming an
installed version, kept the app's saves in `external/Android/`, and ran
outside the library's locking. The launch now does the following:

1. Resolves the route first (`lepton_library_resolve`). A library app needs
   its library to be available, so with the drive missing the launch stops
   before anything is deleted. The launch takes the library's shared lock,
   so it stops while `leptron` changes the library (exclusive lock). While
   it is held no `leptron` operation can start.
2. Holds the launcher's per-user lock from the start, so no other game is
   starting. Under `leptron update --now` (`LEPTON_LIBRARY_APPLY_ONLY`) it
   refuses: apply only updates an installed profile.
3. `clear_baked_app_data` checks the profile path (`STEAM_COMPAT_DATA_PATH`,
   not `/` or `HOME`, `baked/` not a link). Podman must confirm that the
   game's container is not running, and the host mount table must show
   nothing mounted in the profile. It then removes the stopped container.
4. `launch_reset` requires `LEPTON_RESET_APP_DATA=true` in its own
   environment. It refuses a folder with links where Lepton keeps a folder,
   with Proton files, or that cannot be read. A missing or different runtime
   fingerprint and a damaged receipt are allowed, because those are what the
   reset is for. It refuses if any running Lepton container names the
   profile, if anything is mounted in it (host or Podman's namespace), or if
   Podman cannot be asked. It does not check processes, because the launch
   itself has the profile in its environment, and the launcher lock covers
   other starting games.
5. It deletes through the same staging (`.lepton-removing/`, checked paths,
   no links followed) as `profiles reset`, removes the profile's receipts in
   every connected library, and keeps the fingerprint.
6. The launcher checks that only the fingerprint is left in `baked/`, then
   continues as for a new profile: a new receipt, and Android installs the
   library version afresh. Any failure stops the launch with the remaining
   files kept.

Nothing outside the profile is touched: the library's APK, split APKs, OBBs,
`config.json`, `.candidate`, `.previous`, Container Storage, other profiles
of the same app, Steam shortcuts and artwork.

**Left enabled.** The option stays in Steam until the player removes it, and
every launch with it resets the game again. Each reset is logged as a
warning. The player also gets a notice when the game closes: the launcher
writes `#lepton-notice` and the text to `LEPTON_MESSAGE_FILE`, and the
Gamescope bridge or direct-Wayland launcher shows it titled "Lepton: game
data was reset". A failure later in the same launch replaces the notice.

### Limitations

- A Google Play profile whose shortcut was deleted and that does not use the
  standard launch file path (an unusual hand-made shortcut) is listed as
  `unknown`. It is cleaned as an orphan only on positive evidence, and the
  plan shows it first.
- Profiles in a custom `leptron run --data-root` are found only through a
  library receipt. Legacy standalone profiles there are not found.
- Disk use counts blocks once per inode. When files cannot be read, it asks
  `podman unshare du`, and without Podman it reports a lower bound (`+`).

## Launcher changes outside the library

Each has a focused test:

| Change | Why | Prerequisite for the library? |
| --- | --- | --- |
| `podman_attach` runs Podman with a controlled environment (`test-podman-attach-env.sh`) | `env -i PATH=<Android path>` gave Podman Android's PATH, no `HOME`/`XDG_*`/`CONTAINERS_*`, needed `which`, and never passed the PATH into the container. Removing `env -i` entirely exposed Podman to Steam's `LD_PRELOAD` and runtime paths. Now Podman gets its own settings and the container gets Android's PATH with `--env` | No; a general fix |
| The profile's `external/` mounted as `/data/media/0`, shared folders mounted inside it (`test-shared-folders.sh`) | Replaces the `/lepton/profile-external` alias and links: Android's init mounts tmpfs over `/mnt` and `/tmp`, and its media scanner did not index linked storage (issue #64) | No; needed for shared folders to be reachable and indexed |
| Streamed install when Android can't read the Steam APK path (`test-steamlaunch-install-route.sh`) | Valve's `pm install` shortcut fails for APKs under a hidden `/mnt` library | No; legacy route |
| Vulkan layers remounted after a failed legacy install (`system/bin/cmd`) | The wrapper unmounts every app's layers before installing; a failed install left them unmounted | No; legacy route |
| Shared APKM unpacking (`android-library-runtime unpack`) | One implementation of the ABI split choice, used by legacy APKM launches and the library's split selection | Shared code |

## Maintenance releases and recovery

All v0.4.x tools preserve profiles for the same image variant. Base-only new Steam
shortcuts use the newest base; mixed variants prompt for a runtime. Scripts
can explicitly select any installed runtime using `--tool-id TOOL_ID`.
Changing the default does not reassign existing shortcuts. After external
profile/shortcut deletion, reuse the library APK and recreate its shortcut;
reimport is unnecessary. Reconnect unavailable drives before cleanup.
Reset preserves library APKs/OBBs and unrelated shared data; removing a shortcut
preserves its profile. See [management](../MAINTENANCE.md) for audit, repair,
profile cleanup and the separate stopped-container workflow.

## Moved to Leptron

Game management (launchers, reset and uninstall with or without app data),
retained app data and its recovery, application-menu entries, shell
completion, the guided install and updating an app already in the Library
were part of the in-bundle `leptron` until v0.5.0. They are Leptron's now:
see its [command reference](https://github.com/pjohno/leptron/blob/main/docs/cli.md)
and [Launcher guide](https://github.com/pjohno/leptron/blob/main/docs/launcher.md).

## XAPK imports and origin metadata (v0.4.2)

`leptron install`, `update` and `inspect` accept `.xapk` as well as `.apk` and
`.apkm` (in v0.4.2, the in-bundle importer; Leptron's importer accepts the
same files, and `.zip` downloads holding them). Each XAPK is converted into the existing single APK or APKM
library representation; OBBs use the existing package-named asset handling.
Archive manifest.json is advisory: Android APK manifests and certificate checks
supply package identity, versions, splits and signers. Android still makes the
final installation/signature decision. Importing does not establish ABI/runtime
compatibility; existing runtime architecture checks remain in force. XAPKs with
only unsupported 32-bit native ABIs are refused before import. ARM64 still
requires a selected runtime with suitable translation support.

Common flat APKPure layouts and nested APK paths are accepted. OBBs may appear
at the root, `Android/obb/PACKAGE/`, or `obb/PACKAGE/`, with valid main/patch
filenames. Multiple base apps, mismatched split identities, malformed ZIPs,
links, traversal, encrypted entries, conflicting paths and excessive expansion
are refused. Each APK may have up to 100,000 members (large apps ship tens of
thousands of resource files); an APKM or XAPK envelope, which holds only APKs,
OBBs and metadata, up to 10,000. Member counts and central directories over
64 MiB are refused from the ZIP end record before the directory is read. Every
archive is limited to 8 GiB total expansion, 4 GiB per member and a maximum
compression ratio of 1,000. Originals are never moved or changed.
Bundletool `.apks` archives are not yet supported.

Updates retain package identity, launcher targets, app data, user configuration
and origin provenance. Existing APKM targets stay APKM when an XAPK update has
only a base APK. An existing single APK cannot acquire splits through an update:
the existing stable-target policy refuses that format change. Exporting a new
launcher or automatically resetting data is not used to work around it.

Legacy entries without `origin` display `manual`; new manual imports record
`origin: {"type": "manual"}`. Future repository origins can add repository URL/ID,
package version, signing identity and verified-index provenance to that object.
Manual updates cannot replace a repository-managed application. No repository
networking, F-Droid trust keys or automated repository updates are included.

See [the maintenance guide](../MAINTENANCE.md) for compact/verbose/short lists,
shared standalone tool assignments and safe container commands. v0.4.2 changes
host tools while retaining the v0.4.x Android platform and runtime fingerprint
inputs. Release checks cover Python 3.9–3.15, real-process uploads, archive
ownership/modes/links/xattrs, profile preservation and real container lifecycle
behaviour; see [release validation](../RELEASING.md#bundle-to-bundle-maintenance-packaging).
Manual container shutdown and abandoned stopped-container cleanup have also
passed Steam Deck testing. [Container recovery](container-recovery.md) documents
the shutdown fix and the scope of validation.


### Case-sensitive APK resources

APK entry names are case-sensitive: resources such as `res/3Q.xml` and
`res/3q.xml` are distinct and valid, including in APKs inside APKM/XAPK files.
Import copies signed APK bytes unchanged. Only the outer APKM/XAPK envelope is
checked for case-insensitive extraction collisions. Exact duplicates, unsafe
paths, links, file/directory conflicts and resource limits remain enforced at
both levels; signature verification is unchanged. Rejections report the archive,
entry names and specific reason.

The superseded v0.4.2-beta.1 validator incorrectly applied case-insensitive
collision checks inside signed APKs, rejecting valid case-distinct resources.
The correction was included in the beta.2 candidate and is retained in beta.3. A signed PDF reader
and APKM/XAPK wrappers containing the same APK passed inspection/import with
byte-identical APK payloads and the same signing certificate. The tracked
[archive regression tests](../tests/test-v042.py) cover this distinction and
retain traversal, duplicate-name and conflicting-path rejection.
