# lepton-runtime: the interface of one Lepton tool

Every installed Lepton tool has `TOOL_ROOT/lepton-runtime`, next to
`lepton-x86_64-entry`. Anything outside the tool uses it to inspect, verify
and launch the tool, and to maintain the profiles it runs: Leptron, scripts
and people. The tool's internal files may move between releases; this command
stays. It reads none of Leptron's settings and writes none of its preferences.
It starts no daemons. Each call does its work and exits.

```
TOOL_ROOT/lepton-runtime [--json] COMMAND ...
```

## Results

- With `--json`, the command prints exactly one JSON object on stdout.
  Human-readable progress goes to stderr.
- Without `--json`, the command prints a message, or the result as JSON when
  there is no message.
- Every result has `status`: `ok`, `new`, `refused`, `confirmation-required`
  or `error`.
- A refusal also has `reason`, a stable code (see below), and `message`, text
  for a person.
- Callers ignore fields they do not know.

| Exit | Meaning |
|---|---|
| 0 | done (or nothing to do) |
| 1 | error (an I/O failure, for example) |
| 2 | usage: the request is invalid; nothing was read or changed |
| 3 | refused: nothing was changed; `reason` says why |
| 4 | busy: the profile, base or game is in use; try again later |
| 5 | confirmation required: the result holds the plan; repeat with `--yes` |

## Versions

`describe` reports `interface: {major, minor}` and `capabilities`.
- A caller requires the major version it was written for.
- A caller uses `minor` and `capabilities` to decide whether an optional
  operation is available.
- A new capability raises `minor`.
- A changed meaning raises `major`.

Interface 1.0 capabilities:
- `describe`, `verify`, `check`;
- `launch`, `launch-profile`, `launch-apply-only`, `launch-reset`,
  `launch-recover-base`, `launch-shared-folders`;
- `profile-status`, `profile-copy`;
- `reset`;
- `recover-base`, `recover-base-source`;
- `base-remove`;
- `sessions`, `stop`;
- `migrate`.

Interface 1.1 adds:
- `describe-1.1`: `describe` also reports `android.release`,
  `translator_info` and `location` (below). The 1.0 field `translator` keeps
  its meaning and type.
- `library-profile`: `launch` of a Library app always uses the app's own App
  Profile (below).

Interface 1.2 adds `profile-inspect`, `profile-reconstruct` and
`profile-reconstruct-undo`. See [Recovering an App Profile](app-profile-recovery.md).

Interface 1.5 adds `describe-gapps`: `describe` reports `"gapps": true`
when the bundle has Google apps (Leptron uses it for Google sign-in and to keep
an app on Runtimes of one kind).

Interface 1.7 adds `launch-google-sign-in` and `google-device-id`:
- `launch --google-sign-in` installs the app as usual, then opens the Play
  Store instead of the app, so the person can sign in to Google in the app's
  own profile. The sign-in stays with that profile. The session ends only
  when it is stopped (the Play Store restarts while Google services update).
  A Runtime without Google apps refuses it (reason `no-google-apps`), and it
  cannot be combined with `--apply-only`, `--reset` or `--recover-base`.
- `google-device-id --profile DIR` reports `device_id`, the profile's Google
  Services Framework ID, once Android has made one (else `null`), and
  `google_apps` for this Runtime. Google asks for this ID at
  google.com/android/uncertified when it says the device is not certified.
  The profile's database is only read.

Interface 1.14 adds `describe-form-factor`: `describe` reports
`"form_factor"`, `"phone"` for standard Lepton or `"tv"` for an Android TV
Runtime. Both can have the same version, so a manager needs this to tell them
apart. App data never moves between the two (`check` refuses it). A Runtime
that does not report the field is standard Lepton, except a TV Runtime made
before 1.14: its `BUNDLE.json` has `"form_factor": "tv"`.

Interface 1.13 adds `library-launch-settings`: a Library app's saved
`launch_settings` (`video_hwaccel`, `gamepad_hotplug`) apply at its launch,
from Leptron or Steam, unless the launch sets `LEPTON_VIDEO_HWACCEL` or
`LEPTON_GAMEPAD_HOTPLUG` itself. See
[Saved launch switches](android-library.md#saved-launch-switches).

Interface 1.12 adds `runtime-remove-never-blocked-by-checks`: the person
can always remove a Runtime (decision 193). Only something running from it
is a blocker (its files are in use: stop it, then remove). Everything else
is a warning that says what happens: data from before v0.5.0 (no
`profile.json`), unavailable Libraries or Steam Libraries, unreadable
records, an unverified, changed or damaged Runtime, the old default, and
data inside the Runtime's folder (deleted with it). A base that cannot be
copied before removal no longer stops it: the result's `warnings` name the
profile, which needs the Runtime again (or a migration) to start. Lepton
still refuses only when it cannot tell which installation to delete, and
when the plan changed after the preview (preview again).

Interface 1.11 adds `runtime-remove-leaves-references`: Library apps that
prefer the Runtime and Steam shortcuts that use it no longer block removal.
They are named in `warnings` (and still listed in `assignments` and
`steam_selections`); the person chooses another Runtime for them later.
Removal never edits Steam's settings.

Interface 1.10 adds `runtime-remove-switches`: the `runtime-dependencies
--remove` plan names the Steam apps that start with the Runtime
(`steam_selections`, leaving out Steam's selections of deleted shortcuts)
instead of refusing, so a manager can switch them and the Library apps in
`assignments` before removal. A profile left without its image is a
warning, not a blocker; a base never preserved is copied into place
(`preserve_bases`) before the Runtime is removed. An old installer's
settings file for the Runtime (`~/.config/lepton-x86_64/TOOL_ID.env`) is
removed with it instead of blocking removal.

Interface 1.9 adds `google-play-data-remove`: `google-play-data list` reports
the shared Android data of the old **Google Play (Lepton)** shortcut (games
installed through it, their saves and the sign-in), which has no Library
receipt. `google-play-data remove [--yes --expect DIGEST]` deletes it after a
checked plan. The plan names each folder and its identity; anything using it
(a running session, a process, a mount) blocks removal.

Interface 1.8 adds `runtime-remove-other`: `runtime-dependencies --target
DIR [--remove [--yes --expect DIGEST]]` runs the same checked removal for
another installed, managed Runtime at DIR, typically an older one without
`runtime-remove-registered`. The checks and the plan are the same as for
removing the Runtime itself: dependent App Profiles, Library assignments, its
exact Steam registration, Steam closed and no running sessions. `--target`
cannot name the Runtime itself and cannot be combined with `--previous`.
While an app runs from a Library, removal is refused as `busy`, naming the app.

Interface 1.4 adds `profile-other`, `launch-start-fresh` and
`uninstall-with-other-data`. A Library app's data outside its App Profile
(Steam's profile for an old shortcut, the old `leptron run` folder, or a
profile its receipts name) can always be listed, set aside or deleted, so it
never stops the app from being played:

- `profile-other list` reports each folder with its origin, Steam AppID,
  the Lepton version that made it, whether it predates v0.5.0, and its size.
  A receipt whose folder is gone is listed with `exists: false`.
- `profile-other remove` deletes one listed folder and the receipts naming
  it, after `--yes --expect DIGEST`. It is refused while anything uses it.
- `profile-other set-aside` records that the folder is kept but not used.
- A launch that older data would block asks the player whether to start
  afresh (Start fresh, then a second confirmation) or exit. With data in
  both Steam's profile and the App Profile, the player can keep the
  Library's data (the Steam data is set aside) or start afresh.
- `LEPTON_RESET_APP_DATA=true` also deletes the launch's older data: Steam's
  profile for the shortcut and the old `leptron run` folder of the package.
- `profile-retention uninstall` and `uninstall-delete` leave other data in
  place when nothing uses it, and list it in the plan (`other_profiles`).

## Commands

| Command | Does |
|---|---|
| `describe` | Reports the tool's identity: tool ID, display name, root, image and base IDs, Android version, variant and translator. Also reports whether Steam registers it here, and where it is installed. |
| `verify` | Checks the tool's Android image and base, and its installation record, against what was installed (reason `modified`). Launcher scripts are not covered. It never repairs anything. |
| `check --profile P [--package PKG] [--library L]` | Read-only: reports whether this tool may run the profile. Result `ok` or `new`, or a refusal. |
| `profile status --profile P [--library L]` | Reports the profile's metadata, the state of its preserved base, whether a launch holds it, and the containers that use it. |
| `profile copy --from P --library L --package PKG [--replace-existing] [--yes]` | Copies a profile into a Library app's profile, with its base preserved in the Library. |
| `profile inspect --profile P [--source-runtime TOOL]... [--library L] [--package PKG]` | Reads recovery evidence and reports whether missing or damaged metadata can be reconstructed. |
| `profile reconstruct --profile P --source-runtime TOOL [--library L] [--package PKG] [--yes]` | Previews or reconstructs metadata. Asserted recovery also requires `--accept-asserted --backup PATH`. |
| `profile reconstruct --profile P --undo [--yes]` | Restores the original metadata state while reconstruction is still unused and unchanged. |
| `launch [options] TARGET` | Starts an APK or APKM the way Steam would. Replaces the calling process. |
| `reset --profile P [--library L] [--expect DIGEST] [--yes]` | Resets the profile's Android data, as `LEPTON_RESET_APP_DATA=true` does. |
| `profile-other list\|remove\|set-aside --library L --library-id ID --package PKG [--profile P] [--yes] [--expect DIGEST]` | Lists, deletes or sets aside a Library app's data outside its App Profile (interface 1.4). |
| `recover-base --profile P [--library L] [--source TOOL] [--yes]` | Preserves a missing or damaged pinned base again, from an identical verified base. |
| `base remove STORE BASE_ID [--yes]` | Deletes one preserved base that no profile pins and no launch holds. |
| `sessions` | Lists Lepton's containers. |
| `stop SESSION` | Stops one container gracefully. App data is kept. |
| `migrate plan\|apply\|backups\|restore\|recover --library L ...` | Plans, applies and undoes migrations of Library apps. `apply` needs `--expect`, the digest from `plan`; an unverified migration also needs `--accept-unverified`. A backup is always kept. |

### Launch options

`launch` takes every option as an argument, not as a variable inherited from
the caller. Inherited `LEPTON_LIBRARY_APPLY_ONLY`, `LEPTON_RESET_APP_DATA`,
`LEPTON_RECOVER_BASE`, `LEPTON_GOOGLE_SIGNIN` and `LEPTON_STANDALONE_PROFILE`
are removed.

| Option | Effect |
|---|---|
| `--profile DIR` | The profile to use. For a Library app, the only accepted profile is its own (below). Otherwise the default is the package's standalone profile, `~/.local/share/lepton-compat-data/PACKAGE`. |
| `--shader-cache DIR` | The shader cache. The default is `~/.cache/lepton-shadercache/PACKAGE`. |
| `--package PKG` | The app's package. The default is read from TARGET. |
| `--app-id N` | Names the container. The default is derived from the package, as for `lepton-play`. |
| `--apply-only` | Installs the Library app's pending update, then stops. |
| `--reset` | Resets the profile first. The launcher checks that this is safe. |
| `--recover-base` | Recovers a missing or damaged base first, from an identical one. |
| `--shared-folders LIST` | `LEPTON_SHARED_FOLDERS` for this launch. |
| `--google-sign-in` | Installs the app, then opens the Play Store to sign in to Google (1.7; Runtimes with Google apps only). |

A Library app's APK (`LIBRARY/PACKAGE/PACKAGE.apk`) is recognised from the
target and the Library marker. No settings are needed.

**One App Profile per Library app (1.1).** A Library app always launches
with `LIBRARY/compatdata/PACKAGE`, whichever way it is started: Steam,
`leptron run` or this command. Without `--profile` that
profile is used; the same profile given explicitly is accepted; any other
`--profile` is refused (reason `library-profile`) and nothing is created or
changed. `check`, `profile status`, `profile copy`, `reset`, `recover-base`
and `migrate` still work on any profile, so older data can be inspected and
brought into the Library app. An External App (any other APK) is unchanged,
also when it has the same package as a Library app: App Profiles are
independent, and only one launch at a time may use any one App Profile.

### describe fields added in 1.1

| Field | Content |
|---|---|
| `android.release` | The Android release, such as `"14"`, from the image's build fingerprint; null when unknown |
| `translator_info` | `{name, version, revision}` of the ARM64 Translator, or null without one. `name` is `Leptronator` or `Google NDK translation`. Bundles do not record a translator version yet, so `version` is null; `revision` is the Leptronator source commit when the bundle's provenance records it |
| `location` | `steam` (registered by its own `compatibilitytool.vdf` in Steam's folder), `standalone` (in `$XDG_DATA_HOME/lepton/compatibilitytools.d`) or `other`. External Steam registrations are read by the caller from Steam's folder |

### Library recognition

Commands that take a profile find its Android Library in this order:
1. an explicit `--library`, which must hold a valid marker;
2. the Library around `LIBRARY/compatdata/PACKAGE`;
3. the Library recorded in the profile's `baked/lepton-managed.json`, while
   that Library's marker still names it.

## Reasons

| Reason | Exit | Meaning |
|---|---|---|
| `usage` | 2 | Invalid request. |
| `profile` | 3 | Not a usable profile folder (`/` or the home folder, for example). |
| `library` | 3 | Invalid Android Library marker. |
| `package` | 3 | The profile belongs to another package, or the package cannot be read. |
| `library-profile` | 3 | A launch of a Library app named another profile than the app's own (1.1). |
| `unsupported` | 3 | Android data from before the v0.5.0 baseline, without `profile.json`. |
| `metadata` | 3 | Damaged profile metadata. |
| `state` | 3 | An interrupted migration, import or restore. |
| `image` | 3 | The profile needs another Android image. |
| `migration-required` | 3 | As `image`, for a Library app; the result holds the migration plan and digest. |
| `base-missing` | 3 | The profile's preserved base is missing. |
| `base-corrupt` | 3 | The profile's preserved base is damaged. |
| `base-unavailable` | 3 | The base's store, such as the Library's drive, is not available. |
| `tool` | 3 | This tool's Android runtime cannot be read. |
| `modified` | 3 | `verify` found installed files that differ from the installation record. |
| `in-use` | 3 | A profile pins the base. |
| `store` | 3 | Not a base store. |
| `changed` | 3 | The plan changed since it was confirmed. |
| `unverified` | 3 | The migration is unverified, and `--accept-unverified` was not given. |
| `import`, `migration`, `podman`, `stop`, `runtime` | 3 | The operation refused; `message` says why. |
| `busy`, `base-busy` | 4 | A game or launch is using it. |
| `confirmation-required` | 5 | Review the plan, then repeat with `--yes` (and `--expect` where the plan has a digest). |

## Installing a Runtime alone

A bundle's installer (`*.install.sh`, which is `lepton-install-bundle`)
installs the Lepton Runtime alone with `--runtime-only`. That mode is how
Leptron installs Runtimes:

```
lepton-x86_64-*.install.sh --runtime-only [--dest steam|standalone]
    [--steam-root DIR] [--replace [--keep-previous]] [--status-file FILE]
```

- Without `--dest`, a new Runtime goes into Steam's compatibility tools
  folder when a supported Steam is found, and otherwise into
  `$XDG_DATA_HOME/lepton/compatibilitytools.d`. A standalone Runtime is
  registered with Steam (`<steam>/compatibilitytools.d/TOOL_ID.vdf`) when
  Steam is available.
- It writes only the Runtime's folder (with its `settings.json`), its Steam
  registration and the status file, plus Lepton's own identity cache in
  `$XDG_CACHE_HOME/lepton` (also kept in the installed Runtime as
  `compat_tool/.lepton-runtime-identity.json`). It writes no commands, menu entries, release
  manager, `~/.config/lepton-x86_64` file or default tool, and never asks a
  question or opens a window.
- An existing installation is never replaced without `--replace`. A replaced
  copy is removed only when it had the same Android image and base, holds no
  saved app profiles and `--keep-previous` was not given; otherwise it is kept
  as `DIR.previous-DATE`. Its `settings.json` is kept. A failure after the old
  copy was moved restores it and its registration.
- `--status-file` (an absolute path in an existing folder) receives one JSON
  object when the installer ends: `status` (`ok` or `failed`), `tool_id`,
  `root`, `layout` (`steam` or `standalone`), `registration` (the `.vdf`, or
  null), `checked_only`, `reason`, `message`, `rolled_back`, and, once the
  bundle has been read, its identity (`bundle_id`, `image_id`, `base_id`)
  and `replaces` (the folder a `--replace` would replace). With `--check`
  nothing is changed and `root` and `layout` give the planned destination.
  Reasons: `exists`, `steam-unavailable`, `host-check`, `checksum`,
  `rolled-back` and `failed`.

Without `--runtime-only`, for people who install bundles by hand, the
installer may ask questions (new tool or replace, which folder, older
installs to remove) and also writes `~/.config/lepton-x86_64/TOOL_ID.env`.
Since v0.5.0 it installs the Runtime alone either way: no commands, menu
entries, completions or release manager. It removes the ones an earlier
version of the same install put there, and leaves everything else alone.

### Checked removal of one installed Runtime

The optional `runtime-remove-registered` capability extends
`runtime-dependencies --remove` to canonical standalone and native Steam
installations. Pass known Libraries with repeated `--library-ref PATH ID`.
Preview returns a plan, including blockers, target identity, registration
or null, and a digest. A planned result can still contain blockers.
Apply with the same references and `--yes --expect DIGEST`. Leptron
separately protects its own new-app selection.

The Runtime checks installation records, launcher and Library state,
app assignments, preserved data, dependencies, sessions and mounts. It
requires Steam to be closed when present and checks compatibility mappings
and registration ownership. Library apps that prefer the Runtime
(`plan.assignments`) and Steam apps it starts (`plan.steam_selections`;
Steam's leftover selections of deleted shortcuts are ignored) are warnings
since 1.11; a manager can switch exactly those items first.
Removal never removes app data: a profile left without its image is a
warning (`plan.warnings`), and a profile whose base was never preserved
(`plan.preserve_bases`) gets its own copy from the Runtime before removal. An external registration must exactly match
the installer's generated file. Ambiguous installations are retained;
modified ones are removed with a warning (1.12). Missing inventory modules cause refusal. Successful application
returns `state=removed`, path and confirmed digest.

The matching registration is retired before tree deletion. An interruption
can leave an unregistered partial installation. Inspect it before retrying.
There is no automatic repair, reassignment or profile deletion.
Since interface 1.10 (`runtime-remove-switches`) the plan carries
`steam_selections`, `warnings` and `preserve_bases`.
