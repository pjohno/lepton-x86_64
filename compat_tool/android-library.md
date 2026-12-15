# Android Library: design and maintenance notes

How the Android Library installs, updates and recovers sideloaded apps, and
why. The user-facing workflow is in the
[README](../README.md#manage-sideloaded-apps-with-android-library), and
recovery is in the
[installation guide](../INSTALL-STEAM-DECK.md#android-library-profiles-and-recovery).

| Code | Responsibility |
| --- | --- |
| `tools/leptron` | Command line: argument parsing, messages, `info`, `status` and `inspect` reports. `status --json`, `init --dry-run --json` and `inspect --json` are what the desktop tool reads, so it makes no decision of its own |
| `tools/lepton_library_core.py` | The Library format the runtime relies on: app entries, locks, the `.update` journal, promoting or rejecting a staged update |
| `tools/android_library.py` | Library management built on it: location, initialisation, APK import and staging |
| `tools/android-library-runtime` | Called by the launcher: launch decisions, Android package-manager installs, receipts |
| `tools/lepton_host.py` | Runtime host primitives: processes, Podman, mounts, the launcher lock, safe deletion |
| `tools/android_profiles.py` | Profile discovery, and the plans that reset or remove profiles, uninstall apps completely and reset or remove the library ([below](#profiles-uninstalling-and-cleaning-up)) |
| `tools/lepton-manage-games` | Leptron: Manage Games, a zenity/kdialog front end to those `leptron` commands; it reads their JSON and makes no decision of its own |
| `tools/lepton_steam.py` | Reading Steam shortcuts and library folders (shared with `lepton-add-game`); removing shortcuts while Steam is closed |
| `liblepton/android_library.sh` | Launcher integration: every managed-route decision goes through its functions |
| `liblepton/ndk_auxv/runtime.sh` | NDK preparation for both routes |
| `liblepton/apk_extractor` | `apk-info-extractor --json`: package metadata without the Android SDK |

## Two installation routes

| Route | Used for | How the app is installed | Who updates it |
| --- | --- | --- | --- |
| **Managed** | Every sideloaded APK or APKM installed by Leptron: Install Game or `leptron install` | Android's package manager, natively, into `/data/app` in the profile | `leptron update` (or a newer file in Install Game); Android verifies and keeps data |
| **Legacy (baked overlay)** | Steam-distributed games, Steam shortcuts to APK files made before the library, Google sign-in games of GApps installs, development runs | Valve's route: installed once, code moved into the `app_overlay` and bind-mounted back | Replaced when the APK file changes |
| **Google Play** | Apps installed from the Play Store in the shared Google Play profile | The Play Store | The Play Store |

Managed installation is the only public route for new sideloaded apps:
Leptron: Install Game is a front end to `leptron` (status, `init`, `inspect`,
`install`/`update`, `add-to-steam`) and makes no library decision of its own,
and `lepton-add-game` refuses a shortcut to an APK outside the library unless
given the internal `--unmanaged` (used by the Google game tool and for
development). The legacy route stays supported, because Steam-distributed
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
resolved; the package ID is used instead (`add-to-steam --name` overrides
it). Bundles refuse an extractor without `--json`.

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
- **Changing the association.** `leptron forget` removes the settings
  file only. `init --path` adopts an existing library by its marker.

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
`suggestion` (`<location>/Android_Library`); Leptron: Install Game offers to
create that folder. A library created at a drive's top folder before this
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

`leptron profiles`, `uninstall --purge`, `remove-from-steam` and `library
reset|remove` let a user reclaim storage without knowing where Lepton keeps
anything. Leptron: Manage Games is their front end. All of them are in
`tools/android_profiles.py`. They reuse the library's receipts, markers and
locks, `lepton_steam.py`'s shortcut reading, and the launcher's runtime
fingerprint.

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
touches them, and they are never orphans. `profiles remove --force` (and
"Delete it anyway" in Manage Games, after a warning) deletes only Lepton's
own folder names in one. Any other file is kept, and so is the folder then.
They cannot be reset.

**Never deleted (`unsafe`, listed in `blockers`).** Proton files beside
Lepton's (`pfx`, `version`, `config_info`, `tracked_files`, `pfx.lock`), a
symbolic link or file where Lepton keeps a folder, or a folder that cannot
be read. No command deletes anything in it, not even `--force`. Manage
Games only explains it and opens it in the file manager.

| Type | Recognised by | Notes |
| --- | --- | --- |
| `library` | `baked/lepton-managed.json` | The library is its recorded identity (`library` in the receipt, written by `android-library-runtime` since this change), else the library whose receipt names the profile |
| `google-play` | The Google Play shortcut's target, or its fixed AppID (`crc32('"<target>"Google Play (Lepton)') \| 0x80000000`) when the shortcut is gone | Shared: every Play Store game and the sign-in. Never orphaned; reset or remove needs `--shared` |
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

Steam, the desktop menu, `leptron run` and `leptron apply` use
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
it. Without a display, the refusal names the `leptron profiles import`
procedure. Two profiles with data are never silently merged or chosen. Old CLI data that
positively belongs to another Library is left alone. Import copies data into the
Library with confirmation and retains its source.

`lepton-play` creates `ROOT/compatdata` (mode 0700, no inherited ACL) and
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
again. The old four-file fingerprint (`lepton-runtime-fingerprint`) is still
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
a launch waiting meanwhile never runs on the folder that was replaced. `leptron profiles list` and `info` show the profile ID and pin.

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
  also fills the identity cache. `compat_tool/tools/lepton_runtime.py verify
  TOOL/compat_tool` reports whether an installed tool still matches that
  record, and what differs; it never changes anything. `leptron tools runtimes` shows each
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
- **Remove** (`leptron tools remove`, Manage Installs): the preview lists the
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
leptron profiles import PACKAGE --dry-run        # what would happen
leptron profiles import PACKAGE --from steam     # or standalone, a profile ID, or a folder
leptron profiles import PACKAGE --keep library   # the library's profile wins; others set aside
leptron profiles import PACKAGE --from steam --replace-existing   # the library's profile becomes a backup
```

- Only a profile whose Android Library receipt names the game is imported,
  and only while it is not running (its lock is held for the whole copy).
- The copy is made with `cp -a` in Podman's user namespace into a folder
  inside the locked target, and put in place when complete (`baked/` last).
  The original is never changed: remove it with `leptron profiles remove`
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

### Moving a game to another Android image: `leptron migrate`

A game's data never moves to another Android image by itself. To move it:

```sh
leptron migrate PACKAGE --list               # installed tools, and why each is or is not eligible
leptron migrate PACKAGE --runtime TOOL --dry-run
leptron migrate PACKAGE --runtime TOOL       # asks first; --yes for scripts
leptron profiles backups [PACKAGE]
leptron profiles restore BACKUP_ID           # the current profile becomes a backup
leptron profiles discard-backup BACKUP_ID
leptron profiles recover PACKAGE             # undo an interrupted migration
```

Only the library's profile (`ROOT/compatdata/PACKAGE`) is migrated; import a
Steam profile first. A migration:

1. checks, changing nothing: the profile has data, is not running and is not
   in the middle of another operation; its runtime is known (a profile
   without `profile.json`, made before v0.5.0, is refused); its base is in
   the base store or in an installed tool; there is room for a full backup
   copy plus 10 %; the destination tool's launcher honours runtime pins
   (v0.5.0 or later); and the move between the two images is not known to be
   incompatible (below). Every reason is listed.
2. under the profile's lock: stores the base, copies the whole profile to
   `ROOT/.lepton/backups/PACKAGE/<id>/` (with `backup.json`), and marks the
   profile `migrating`, pinned to the new image on its own base.
3. starts Android once on the new image through the destination tool, in
   `leptron apply`'s mode: no game is started; Android boots, runs its update
   path, and the library's package is reconciled and verified; then it shuts
   down. Only this start may use the `migrating` profile (a one-time token).
4. on success marks the profile `ready` and keeps the backup. If Android does
   not finish, or the command is interrupted, the backup is put back and the
   profile is exactly as it was.

If the machine stops during step 3, every launch refuses the profile and
says to run `leptron profiles recover PACKAGE`, which puts the backup back.
`leptron profiles restore` brings back any backup later; whatever was played
since is not lost, because the profile it replaces becomes a backup too.

#### Verified, unverified and known-incompatible moves

Every move between two images is classed; `--list` and the plan show the
class and every reason.

| Class | When | What happens |
| --- | --- | --- |
| known-incompatible | the same image; adding or removing Google services; an older Android (SDK) or security patch (keys in Android Keystore have been upgraded to the newer patch level and cannot be used again); a different platform signing certificate (or, for pins without one, different build tags such as `release-keys` / `test-keys`); losing the ARM64 translator; an unknown SDK or translator; an image reporting the same Android build fingerprint (Android would not run its update path); a pair recorded as incompatible | refused |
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

### Disk space: `leptron storage`

Image transitions keep data on purpose: the original base of every profile,
a full backup for each migration, restore and replacing import, and the Steam
or standalone profile an import copied from.

```sh
leptron storage                  # profiles, backups, stored bases, leftovers, with sizes
leptron storage --json
leptron storage reclaim --dry-run
leptron storage reclaim          # asks first; --yes for scripts
```

The report marks profiles an import superseded and every backup with the
command that deletes it (`leptron profiles remove`, `leptron profiles
discard-backup`); those hold game data and are never deleted by `reclaim`.
`reclaim` deletes only:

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
   (`--expect`; Manage Games always passes it). Any change refuses the run.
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
installer, Manage Installs, Tool Update, `lepton-play`, the runtime and the
add-game tools), and the launcher's own reset stays the explicit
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
which calls `android_profiles.launch_reset`. That function uses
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
   starting. Under `leptron apply` (`LEPTON_LIBRARY_APPLY_ONLY`) it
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
- `deck-clean-slate.sh --game-data` stays self-contained, because it must
  work with broken installs and it removes them. It uses the same
  identification rule and deletes only Lepton's folders, but it scans only
  Steam's main library and `lepton-compat-data`, not a library's
  `compatdata`.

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

## Management tool identity

`leptron --version` or `leptron version` reports the executing tool from its own
bundle metadata. `leptron version --verbose` also displays architecture, image
variant, Android version/API, tool ID and the resolved installation path. This
works without Steam, Podman or Android running; missing legacy fields are
reported as unknown, with read-only platform-property fallbacks where available.

`leptron tools list` displays separated installation blocks, including the default
management tool, status and warnings. `tools list --json` preserves the existing
machine-readable format.

## Game management and app data (v0.4.1)

**Android Library** stores APKs, OBBs, updates and application metadata. The
**Steam Library** and Linux **application menu** hold launchers. Creating either
launcher reuses the library files; it does not copy the APK or create app data.
**Steam app data** and **standalone app data** store installed Android application
state, saved progress, settings and sign-ins. They remain separate.

`Leptron: Manage Games → Installed games → Game` offers View game details,
Add to/Remove from Steam, Add to/Remove from application menu, Reset game data,
Uninstall game, and Advanced profile management. Launcher actions reflect current
resources. Reset appears when app data exists. Multiple Steam data folders are
identified by AppID/account individually. Retained app data has its own top-level
page even when its game is uninstalled or no compatible runtime is installed.

```bash
leptron install game.apk
leptron list                         # game blocks, launchers, app data and sizes
leptron info org.example.game
leptron add-to-steam org.example.game --tool-id TOOL_ID
leptron add-to-menu org.example.game --tool-id TOOL_ID
leptron remove-from-steam org.example.game --dry-run
leptron remove-from-menu org.example.game --yes
leptron reset org.example.game --standalone --dry-run
leptron reset org.example.game --steam
leptron reset org.example.game --profile PROFILE_ID
leptron reset org.example.game --all
leptron uninstall org.example.game --remove-launchers
leptron uninstall org.example.game --purge
```

Reset delegates to the existing Android-profile planner. It removes installed app
data, progress, settings and accounts, retaining library files, launchers, runtime
fingerprints and unrelated shared Documents/Downloads. With multiple data folders,
an interactive reset asks which one; noninteractive reset needs explicit selection.
`--steam` selects every applicable Steam data folder; use `--profile ID` for one.
All destructive actions retain `--dry-run`, confirmation, locking, running/mount
checks and confirmation digests. The advanced `profiles` commands remain supported.

The GUI uninstall dialogue offers **Uninstall and keep app data** or **Uninstall
and delete app data**, showing affected paths and estimated recoverable space.
Existing CLI uninstall defaults remain unchanged: launcher removal is explicit.
`--remove-launchers` removes Steam and owned menu launchers while retaining data;
`--purge` deletes positively identified app data and owned launchers/artwork too.
Common Container Storage and unrelated files are kept. Removing a launcher alone
never deletes saved data. Existing JSON and TSV list interfaces remain unchanged;
`list --details-json` supplies the additive resource report used by the GUI.
Storage is measured without following symlinks; unavailable/incomplete usage is a
lower bound. Disconnected storage is not reported as empty.

### Retention and recovery

Retention intent lives outside the library app and tool directories, under
`$XDG_DATA_HOME/lepton-retained-data` (normally `~/.local/share/`). Records include
library identity, package, data path/device/inode, Steam/standalone category,
original tool ID/version when known, fingerprint and Steam account/AppID metadata.
They survive uninstall, launcher removal and tool replacement. Ordinary orphan
cleanup preserves these records and their data even with no compatible runtime.
A damaged registry disables automatic data cleanup rather than guessing intent.

```bash
leptron retained list
leptron retained info RECORD_ID --json
# Reinstall the library APK before recovering app data:
leptron retained recover RECORD_ID --tool-id MATCHING_TOOL --dry-run
# Steam: create the new shortcut, choose its compatible tool in Steam, then exit Steam:
leptron retained recover RECORD_ID --tool-id MATCHING_TOOL --appid NEW_APPID --steam-user ACCOUNT_ID
# Optionally specify --steam-library /path/to/SteamLibrary.
leptron retained remove RECORD_ID --dry-run
leptron retained remove RECORD_ID --yes
```

The fingerprint is authoritative: another tool version is accepted only with the
identical existing Android/sysbake fingerprint. Unknown, missing or mismatched
identities refuse recovery and preserve data; they are never invented or rewritten.
Reinstall the original runtime if no compatible tool remains. Tool removal warns
when the complete remaining installation set has no matching runtime for active or
retained data.

Steam recovery can atomically move data to an explicitly selected changed AppID;
it never overwrites or merges existing destination data. The selected account must
match recorded ownership and its shortcut must target the reinstalled library APK.
The target shortcut's Steam compatibility assignment must already name the selected
matching runtime. Recovery never changes existing Steam assignments. Interrupted
moves keep a durable journal and can be retried. Cross-account and cross-filesystem
moves are conservatively refused; original data remains protected. Standalone
recovery preserves recognised older standalone locations. Launching deliberately
retained standalone data asks for explicit recovery first. Deliberately deleting
retained data works without an installed APK or matching runtime, subject to the
same identity, mount and in-use checks. Unavailable or changed data is preserved.

### Application menu

Managed `.desktop` files go under `$XDG_DATA_HOME/applications`, normally
`~/.local/share/applications`; no physical desktop icon is created. Launchers use
the game's label and available library/Steam artwork, with a generic Games icon
when artwork is unavailable. Only small artwork assets are copied. A stable host
dispatcher invokes `leptron run` against the original library identity and selected
tool, including when general management selects an older installation. Switching
the configured library never launches the same package from another library.
The usual runtime fingerprint guard still applies. If the selected tool is removed, the launcher can use the newest remaining tool
only with its recorded exact runtime fingerprint. Missing compatible tools or
libraries produce visible errors. Re-add the menu launcher with a compatible tool to change runtime.
Owned receipts and exact desktop-content hashes prevent replacement or deletion
of unrelated or externally edited entries. Paths and Exec arguments use desktop
quoting and percent escaping, without shell evaluation.

### Bash, Zsh and Fish completion

The installer updates owned user-level definitions automatically. Completion reads
the current library on every request; games appear/disappear without restarting the
shell. Commands, nested commands and flags come from the actual CLI parser.
Packages, installed tool IDs, app-data/profile identifiers and APK/APKM/XAPK paths are
dynamic. Steam/menu eligibility is filtered when cheaply established; ambiguous
cases fall back to valid library packages. Completion performs no APK hashing,
recursive size measurement, container queries, management operations or lock/journal
recovery. A short deadline returns silently when discovery is unavailable. No extra
Python packages are required. Existing low-level `lepton` completion is untouched.

- Bash: `$XDG_DATA_HOME/bash-completion/completions/leptron` is auto-loaded by
  bash-completion. The default path is
  `~/.local/share/bash-completion/completions/leptron`. Without bash-completion,
  run `source "${XDG_DATA_HOME:-$HOME/.local/share}/bash-completion/completions/leptron"`
  in Bash after installation. Completion handles both `--tool-id VALUE` and
  `--tool-id=VALUE`, quoted filenames and directory continuation.
- Fish: `$XDG_CONFIG_HOME/fish/completions/leptron.fish` loads automatically.
- Zsh: the definition is installed under `$XDG_DATA_HOME/zsh/site-functions`.
  If that directory is not already in `fpath`, add it **before** your existing
  `compinit` invocation:

  ```zsh
  fpath=("${XDG_DATA_HOME:-$HOME/.local/share}/zsh/site-functions" $fpath)
  autoload -Uz compinit
  compinit -i
  ```

`compinit -i` skips insecure completion directories instead of loading their
contents. Correct ownership and permissions on the intended directory and its
parents if the definition is skipped; do not use `compinit -u` to trust insecure
paths. Interactive Zsh Tab-key tests cover commands, packages, filenames with
spaces and continued directory paths, including an insecure-directory fixture.

The installer does not edit shell startup files or overwrite user-owned completion
definitions. Open a new shell or reload the shell's completion setup after
updating; changes to the library itself appear on the next completion request.
PATH must include `~/.local/bin` for shell command-name completion;
`lep<Tab> add-to-s<Tab> org.and<Tab>` then completes the installed library package.
Completion follows the parser of the management CLI currently resolved by
`leptron`. General management follows the newest valid base installation;
per-application tool assignments select game runtimes independently. Older
management installations provide only the commands they implement.

Recovery also checks every shortcut sharing the target AppID. It refuses a
collision with another game or an account outside the recorded owners. If
retained app data was placed inside a tool installation using `--data-root`,
removal, replacement and clean-slate cleanup refuse to delete that installation.
Keep it until the data has been explicitly dealt with; a surviving registry alone
would not protect data inside a removed directory. Unidentified data remains
unavailable for automatic recovery and protected from ordinary cleanup.

### Guided install (v0.5.0)

After a new install in a terminal, `leptron install` offers the rest of the
setup, one question at a time. Each answer can be no:

1. **Lepton compatibility tool.** Every new game gets one; there is no default
   tool. With one tool installed it is used. Otherwise the guide lists every
   installed tool and you choose by number. The choice is stored as the
   game's tool (`leptron config PACKAGE tool set`), so `leptron run`, the
   menu entry and Steam all start on
   it. App data that already exists keeps the tool it was made with.
2. **Steam shortcut,** only when Steam is installed and usable. The shortcut
   uses the selected versioned tool directly. Steam must be closed: the guide waits for you to exit it,
   or skips this step.
3. **Application menu entry** (`leptron add-to-menu`).
4. **Launch now,** through Steam (when it has a shortcut) or standalone.

The shortcut name is the app's name from the APK. When the APK has none, the
guide asks once and stores the answer as the app's name for every shortcut.

Without a terminal nothing is asked. The game still gets its tool: the only
one installed, or the one `--runtime` names. With several tools installed and
no `--runtime`, `leptron install` refuses and installs nothing. Install Game
asks for the tool in a window before installing. The other steps run only if
their option is given:

```bash
leptron install game.apk --runtime lepton_x86_64_v0_5_0 --steam-shortcut --menu-shortcut --launch no
leptron install game.apk --runtime lepton_x86_64_v0_5_0 --no-steam-shortcut --name "My Game"
leptron install game.apk --no-guide --runtime TOOL_ID   # in a terminal: ask nothing
```

`--userdata DIR` chooses the Steam account when there are several. After an
update or a repeated install, too, only the steps named by options run:
launchers you removed stay removed.

A game that runs without a tool (installed before v0.5.0) gets one on its
first `leptron run`: the only tool installed, or the one you choose in a
terminal; it is then recorded.

The guide never changes an existing tool assignment (a different `--runtime`
is ignored, with a note) and never duplicates a shortcut. An existing Steam
shortcut or menu entry is reported and kept as it is. The steps reuse the
individual commands, each of which still works on its own. A step that fails
(Steam running, no Steam, a shortcut that cannot be written) is reported at
the end with the command that retries it. The app stays installed, and
`leptron install` still exits 0.

### Installing an application that is already in the library

`leptron install FILE` reads the actual APK/APKM package and version metadata.
There is one library entry per Android package, regardless of download filename.
For an existing package, an identical file reports already installed; an identical
pending update reports already prepared. Different contents with the same version,
downgrades and APK/APKM format switches are refused. Explicit advanced
`update --replace-same-version` remains available with its existing safety checks.

A newer version displays the current and proposed versions and asks whether to
update in an interactive terminal. In automation, use either:

```bash
leptron update new-game.apk
leptron install new-game.apk --update
```

`install --yes` only authorises first-use library initialisation as before; it does
not approve updates. `--dry-run` previews without confirmation or file changes.
Inspection confirmations bind the exact APK bytes and current library/update state;
if either changes while confirmation is open, review again. `inspect --json` exposes
an additive `update_token`; `install/update --expect TOKEN` can bind an operation to
that inspection. `inspect --no-launchers` does not query Steam.

Install Game offers the same update confirmation, then finishes. Existing and
already-prepared applications never enter its new-install launcher selection flow.
Updates preserve Steam AppIDs, targets, compatibility selections, launch options,
artwork, menu launchers and both types of app data. Removed launchers stay removed;
a game with no launchers stays that way. Add launchers explicitly through Manage
Games, `add-to-steam` or `add-to-menu`. Repeating those commands for an existing
user/entry keeps its configuration; a conflicting explicit runtime choice is
refused rather than duplicating or changing the entry.

Updates still use the existing internal prepared/previous APK transaction. The
stable library target is replaced only after Android accepts the update, including
its signing checks; existing runtime fingerprint validation is unchanged.


## XAPK imports and origin metadata (v0.4.2)

`leptron install`, `update` and `inspect` accept `.xapk` as well as `.apk` and
`.apkm`. The desktop Install Game chooser and Bash/Zsh/Fish completion accept
XAPK filenames. Each XAPK is converted into the existing single APK or APKM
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
