# Release validation: Leptron v0.4.0-beta.1

The candidate is branch `release/v0.4.0-beta`: `main` with the Android
Library (PR #44), library and profile management (PR #45), the launch option
reset and stale-profile cleanup (PR #46), and the release fixes below.
`v0.4.0-beta.0` was built from `main` for internal hardware testing on Steam
Deck, AMD and Intel.

Use a disposable library and profiles. Keep the logs, package versions,
Steam AppIDs and bundle checksums with the release review. Move the final
results into the pull request before merging. **Nothing below is a hardware
pass unless a result is recorded with its bundle ID.**

Functionality is frozen: what follows is validation. The checklist is
[at the end](#release-validation-checklist).

## Changes since v0.4.0-beta.0

| Change | Commit | Automated coverage | Hardware |
| --- | --- | --- | --- |
| `leptron run` profiles: a symbolic link at `~/.cache/lepton-shadercache/PACKAGE` was resolved, so its target (any folder) was planned for deletion as "shader cache". Only the cache folder's location is resolved now; a link is kept | `13fc729` | `test-profile-management.py` (`test_a_linked_shader_cache_is_never_followed`; failed before the fix) | Checklist H |
| `library reset`/`remove` also remove the profiles of apps uninstalled earlier; before, they were left behind and, once the library was forgotten, never offered by clean | `13fc729` | `test-profile-management.py` (`test_reset_includes_…`, `test_remove_includes_…`; failed before the fix) | Checklist H |
| Tool Update: prerelease wording (the beta is preselected until the first stable release), `MANAGER_VERSION` 4 so a later alpha install cannot put the older manager back | `ba5f8db` | `test-release-manager.py` (beta after alpha, update offered to an alpha install, version); the v0.3.0-alpha manager was run against a v0.4.0-beta.1 release list (below) | Checklist I |
| GApps entries renamed **Leptron: Add Google Game**, **Google Sign-in**, **Add Google Play to Steam**, **Google Play Artwork** (bundle suffix kept), with new icons (G badge and +, person, play, picture; light, dark, black; SVG and PNG), in every bundle; older bundles keep generic icons | this branch | `test-deploy-packaging.sh` (icons in the archive and installed; names and icons of the four entries; reinstall without duplicates; two GApps bundles and the base bundle side by side; removing one keeps the others' entries), `test-release-install.sh`, `test-google-play-gui.sh` (dialog title) | Checklist J |
| `lepton-customize` dropped `compat_tool/artwork`, so customised (GApps, NDK) bundles had no Leptron icons and their installer put generic icons back on the shared entries | this branch | `test-customize.py` (artwork kept in the stage; failed before the fix) | Checklist J |
| Add Google Game profiles listed as `google-game`; remove deletes their record file, reset keeps it | this branch | `test-profile-management.py` (`test_google_games_are_…`) | Checklist J |
| `leptron run`/`apply` keep the profile in `<library>/compatdata/<package>`; an old-location profile that belongs to the library is used in place, an uncertain one stops with the `--data-root` choices; `--data-root` still wins. Discovery, IDs, sizes, clean, purge and library reset/remove cover library `compatdata`, never deleting it as a whole. The launcher allows exactly that profile location inside the library | this branch | `test-android-library.py` (`test_run_and_apply_choose_the_same_profile`: every selection case, a library path with a space), `test-profile-management.py` (`LibraryProfileTests`: three profiles of one package, two libraries, sizes, uninstalled app, clean, purge, reset/remove with ambiguous, linked and unrelated entries, disconnected card, linked `compatdata`), `test-shared-folders.sh` (mounts and refusals with the profile in the library; misplaced profiles refused) | Checklist K |
| Release notes, documentation | this branch | — | — |

The launch option reset for library games (`c54cd8c`) and stale-profile
cleanup in Manage Games (`f044ab0`) were in `main` after beta.0 was built.
A package-only bundle of them on the beta.0 stage was installed on a Steam
Deck and briefly checked (2026-12-01): the new code was confirmed installed
and "seemed to work". That is not yet a recorded pass of checklists E and H.

## Changes since v0.4.0-leptron-1

The bundle tested on hardware before beta.0:

| Change | Commit | Automated coverage | Hardware |
| --- | --- | --- | --- |
| Confirmation before initialising a library in a folder with other files; `--yes`; damaged markers are errors | `e63d3b8` | `test-android-library.py` (missing, empty, valid, occupied, damaged; interactive and `--yes`; rollback) | Checklist B |
| Leptron names and icon for the desktop and menu entries; upgrade replaces them | `71b859e` | `test-deploy-packaging.sh`, `test-release-install.sh` (names, icon, upgrade from old names, no duplicates) | Checklist A |
| Steam account choice in the desktop tools, issue #43 | `b4b6a09` | `test-steam-account-choice.sh`, `test-add-game-tool-selection.py`, `test-google-play-gui.sh`, `test-google-game-gui.sh`, `test-android-library.py` (`add-to-steam` with two accounts) | Checklist D |
| An interrupted library update is finished by the next launch | `1183f60` | `test-library-launch.sh` (real launcher functions and runtime helper; failed before the fix) | Checklist E |
| FAT32, exFAT and NTFS library locations refused with a clear error | `b60f2d3` | `test-android-library.py` (mount table parsing, every refused type, link failure leaves nothing) | Checklist B |
| `leptron inspect`, `status --json`, `init --json` | `3cd383d` | `test-android-library.py` (every relation, nothing changed) | Through Install Game |
| Install Game installs into the Android Library | `1290dee` | `test-install-game-gui.py`: the real GUI, `leptron`, library and `lepton-add-game` with scripted dialogs | Checklists C, D, E |
| Unmanaged shortcuts no longer created; docs present one system | `b012a00` | `test-add-game-tool-selection.py` (refused outside the library; library apps and `--unmanaged`), `test-library-launch.sh` (legacy launches) | Checklist F |
| A new library is refused at a drive's top folder (also with `--yes`), with the corrected path; Install Game offers `Android_Library` inside; `list`/`status` ignore unrelated package-like names | `c107645` | `test-android-library.py` (empty and occupied mount points, `--yes`, `--dry-run --json`, custom names, an existing top-level library still listed, adopted and forgotten, unrelated items ignored, damaged and interrupted entries reported), `test-install-game-gui.py` (SD card top folder declined and accepted) | Checklist B |
| `LEPTON_RESET_APP_DATA=true` resets Android Library games (was refused) through the same reset as `leptron profiles reset`; a notice when the game closes says to remove the option; folders owned by subordinate IDs are moved in Podman's namespace (also fixes `profiles reset`/`remove` on the Deck) | `c54cd8c` | `test-launch-reset.sh` (real launcher functions and runtime helper: library files, splits, OBBs, Container Storage, shortcut, artwork and other profiles kept; refused while running, mounted, busy, unavailable, linked, under `apply`, without Podman; option left enabled), `test-profile-management.py` (same result as `profiles reset`; refusals; rename fallback), `test-keep-app-data.sh`, `test-persistence-subuid.sh` (real Podman, subordinate-UID folders) | Checklist E |
| Manage Games: profiles of earlier releases recognised (Lepton 3 and pre-fingerprint layouts); "needs your check" vs "NOT SAFE TO DELETE" with reasons; Open folder; Delete it anyway (`--force`) after a warning; Delete several profiles (one plan); leftover mounts of stopped containers; processes named | `f044ab0` | `test-profile-management.py` (`LegacyProfileTests`, look-alikes, several IDs, mount recovery and the whole-folder mount check), `test-manage-games-gui.py` (unsafe opened never deleted, warning declined and accepted, several with zenity and kdialog) | Checklist H |

### Automated results (2026-11-30, at `b012a00` with this commit's test update)

Fedora 44 host, `image-14/tests/run-workflow-tests.sh`:

- Rerun at `c107645` (drive top-folder refusal and listings): same result,
  443 Python unit tests (5 new), 86 shell-test PASS lines; the only failure is
  still `test_interrupted_am_with_stale_lock` (below).
- Every test passed except `test-source-reset.py`
  `test_interrupted_am_with_stale_lock`, which fails the same way on `main`
  (checked in a clean `main` worktree) and is unrelated to these changes. The
  suite stops at the first failure, so the tests after it were run separately
  with the same commands: all passed.
- 86 shell-test PASS lines; 438 Python unit tests in 29 files, with one
  failure (above) and 8 skipped. The skips are optional real-integration tests
  that need a real bundle, Google inputs or a Podman image
  (`LEPTON_TEST_COMPLETE_BUNDLE`, `LEPTON_TEST_BASE_BUNDLE`,
  `LEPTON_TEST_BASE_STAGE`/`LEPTON_TEST_GOOGLE_INPUTS`,
  `LEPTON_TEST_PODMAN_IMAGE`).
- `test-install-game-gui.py` (12 tests): first install with the default
  library; an existing library with an APKM (kdialog); a custom location,
  an occupied folder (new folder inside, the folder itself after a warning,
  declined); a refused location chosen again; cancelling at the name, the
  account list and "exit Steam" (the app stays in the library); the same file
  again (no duplicate; a second, non-default account); a newer file staged
  from the GUI, another update from the command line, the shortcut's AppID and
  the Android profile kept, the downloaded file deleted; an older, damaged,
  same-version and other-format file refused with nothing changed; Steam still
  running; an unavailable library; no Steam account.

## Build and install a candidate

Package a previously validated Android stage from this checkout. This keeps
the stage's rootfs and sysbake; no Android rebuild is needed. The library
needs the extractor's `--json` mode, so rebuild the extractor first.
Packaging refuses an extractor without it.

```bash
make -C compat_tool/liblepton/apk_extractor install-native
bundle_id=v0.4.0-library-unified-1
bundle_dir="$HOME/lepton-test-bundles"
bash image-14/scripts/internal/deploy-compat-x86_64.sh --package-only --execute \
  --stage-dir "$VALIDATED_STAGE" --bundle-dir "$bundle_dir" --bundle-id "$bundle_id"
cd "$bundle_dir" && sha256sum -c "lepton-x86_64-$bundle_id.tar.gz.sha256"
```

Fedora (Intel or AMD), from the Wayland session:
`bash "lepton-x86_64-$bundle_id.install.sh" --install-profile local-desktop`.
Steam Deck, from Konsole in Desktop Mode, then restart Steam:
`bash "lepton-x86_64-$bundle_id.install.sh" --install-profile steamos`.
Use an NDK stage for the ARM64 tests and a GApps stage for Google Play.

## Test APKs

Real apps: the ARM64-only Crossy Road APKM (Unity, extracted libraries) and
AAAAXY APK (libraries loaded from the APK), plus x86_64 and multi-ABI APKs.

The update fixture (`tests/runtime/build-library-update-fixtures.sh`) still
needs a JDK and SDK Build Tools to *build*, on a development machine only.
Copy the whole set to the test machines so all versions share signing keys.
To make key-rotation variants of an existing fixture with only a Java
runtime, use AOSP's prebuilt `apksigner.jar`:

```bash
AS() { java -jar "$AOSP/prebuilts/sdk/tools/linux/lib/apksigner.jar" "$@"; }
for k in a b c; do keytool -genkeypair -keystore $k.jks -storepass testpass -keypass testpass \
  -alias $k -keyalg RSA -keysize 2048 -validity 3650 -dname "CN=Lepton test $k"; done
AS rotate --out lineage --old-signer --ks a.jks --ks-pass pass:testpass --new-signer --ks b.jks --ks-pass pass:testpass
AS sign --ks a.jks --ks-pass pass:testpass --out v1-a.apk v1.apk
AS sign --ks a.jks --ks-pass pass:testpass --next-signer --ks b.jks --ks-pass pass:testpass \
  --lineage lineage --out v2-rotated.apk v2.apk
AS sign --ks c.jks --ks-pass pass:testpass --out v2-c.apk v2.apk   # unrelated key
```

## Results so far

### This round: SDK-free library, staged updates, managed NDK preparation

Fedora 44, AMD, a disposable copy of the installed `v0.4.0-test-ndk` bundle
with this branch's launcher, library and extractor. There was no `aapt2`,
`apksigner` or `LEPTON_ANDROID_BUILD_TOOLS`. The library was on a second
drive in a path with spaces, standing in for an SD card.

| Test | Result |
| --- | --- |
| Import without SDK tools | Crossy Road APKM (180 MB) imported in 3.5 s; `strace` showed only the bundled extractor run, no Java, `aapt2` or `apksigner` |
| ARM64 managed vs unmanaged (Crossy Road) | Managed: Android verified 7.15.0; 52 SEVL and 52 WFE patched in `libunity.so` in Android's own `/data/app` directory; tiered chosen. The same APKM unmanaged gave identical counts and choice. Second managed launch used tiered from the recorded choice, with no reinstall or re-patching. Unity started and the activity was displayed. Without GApps, its ads and Firebase SDKs log missing Google Play services and continue |
| ARM64, libraries in the APK (AAAAXY) | Managed and unmanaged both: nothing extracted to patch, light mode kept; the NDK shim was active |
| Reinstall and update of ARM64 code | Found and fixed: an identical reinstall goes to a new code directory with unpatched libraries, and the code identity now includes the directory. After the fix, relaunching patched the new directory before the app started |
| Data-preserving update (fixture) | v1 → stage v2 → `apply`: Android accepted it and the library promoted it, keeping v1 in `.previous`. The launch counter went 1 → 2 → 3 across updates and launches |
| Refused updates | Wrong key and unrelated key C: Android refused (`INSTALL_FAILED_UPDATE_INCOMPATIBLE`), the active APK and installed version were unchanged, `info` showed the refusal, the next launch played the installed version with its data, and `discard` removed it. Downgrade, truncated file and damaged member were refused on the host (the damaged-member traceback was found and fixed) |
| Signing-key rotation | v1 (key A) → v2 with lineage A→B: Android accepted it and kept the data. The optional `apksigner` read the `Signer (minSdkVersion=…)` format. A B-only APK was then accepted, as B is the current signer |
| Interrupted installation | Installer killed after the package-manager session was recorded: the launch stopped with the profile kept, and the next launch abandoned the session and installed again. Found and fixed: an interrupted identical reinstall had been recorded as committed |
| Steam Stop | SIGTERM to the process group: HOME sent, Android powered off cleanly, profile retained |
| Container Storage | Files copied both ways between the host and `/storage/emulated/0/Container Storage` with default sharing |
| Library drive removed | `status` reported it unavailable. A managed launch through the compatibility entry stopped with "This game is in the Android Library, which is not available", and the desktop dialog showed the reconnect/forget advice. An unmanaged APK launched and logged "Container Storage not shared this launch". Nothing was created at the missing path. After reconnecting, launches and files were back |
| `forget` and a second library | `forget` kept all files; `init --path` set up a second library and later re-adopted the first by its marker |
| Host workflow suite | `run-workflow-tests.sh` passed (86 PASS lines) with the repository's environment-dependent Python skips |

### Earlier rounds (SDK-based implementation, before this round's changes)

| Environment | Observed result |
| --- | --- |
| Fedora, Intel | Signed APK and APKM updates preserved the launch counter across repeated shutdowns. Both APKM members and the test OBB remained available. Apply-only verified the replacement without opening the app. Interrupting the installer before and after Android's commit recovered the original counter. A regular app with storage access wrote to Container Storage with optional sharing disabled. |
| Fedora, Intel with disposable Steam files | Created a real shortcut VDF entry and launched through the Steam compatibility entry point with a separate compatdata path. The signed SDK-incompatible update failed in Android. Restoring the library APK and applying a valid signing-key rotation retained the saved counter. Shortcut, mapping and artwork checksums were unchanged. |
| Fedora, AMD | Updated an APKM library on a mounted ext4 drive. The counter survived the update and restart. An Android-side write appeared in Container Storage with optional sharing off. Simulating a missing drive left the replacement mount-point directory empty. A legacy OBB fixture in a secondary Steam library launched after falling back to streamed installation, and both OBB and Container Storage were visible. |
| Installed candidate `v0.4.0-android-library-test3` | Package and installer checksums passed. Removing and re-importing a running fixture's library entry after shutdown preserved the Android launch counter and the Container Storage file. |

## Outstanding

### Standard Steam Deck installation (candidate bundle)

- Confirm `leptron --help`, `install`, `update` and `info` work with no
  Java or SDK Build Tools installed.
- First `install` creates `~/Android_Library`; `add-to-steam`; launch in Gaming
  Mode; `update` a newer APK; confirm saved data, Steam AppID, artwork and
  controller layout are unchanged; Steam Stop ends it cleanly.
- A refused update in Gaming Mode shows a popup once, then the game plays.

### ARM64 on Steam Deck and Intel

- Repeat the Crossy Road and AAAAXY comparison on an NDK bundle. Update an
  ARM64 app to a real newer version (not only `reinstall`) and check that the
  mode is re-evaluated (light while the update installs, then the new
  choice). Test an ARM64 split APKM update.
- Early-exit fallback for a managed app in the tiered mode.

### Update failures without SDK Build Tools

- A signed APK whose minimum SDK is above 34 (now refused at `update`; also
  confirm a hand-edited candidate is refused by Android).
- Interruption just after Android's commit, on hardware (unit-tested; earlier
  rounds tested it with the previous code).
- Several updates staged before a profile has launched, with a Steam and a
  standalone profile on different installed versions.
- Power loss during promotion (`recover`).

### External storage on Steam Deck

- Library on a physical SD card; Container Storage read/write from an Android
  file manager; remove the card: managed apps fail with a popup, unmanaged
  apps and Google Play start, nothing is created at the mount point; reinsert.

### Google Play (GApps bundle)

- Sign in; install and update an app through the Play Store; Container
  Storage accessible; Play apps not imported into the library; works with
  optional sharing off; launches with the library drive removed.
- Crossy Road with Play services running in the background (no sign-in).

### Legacy regressions

- Existing shortcuts to downloaded APK and APKM files (made by earlier
  versions), Steam-distributed apps, secondary Steam libraries (now aliased
  when under `/mnt`), existing OBB support, existing profiles and fingerprint
  checks, hardware video acceleration. Such launches passed on Fedora AMD in
  the previous round.
- A profile created by the library refuses a launch of the same package from
  a copy of the APK outside the library, with a clear message.

## Release validation checklist

Run on a Steam Deck (SteamOS, Gaming and Desktop Mode) unless marked. Record
pass or fail, with the bundle ID, in the pull request.

**A. Installation and upgrade**
- Fresh install on a Deck that never had Lepton: the five Leptron entries
  (Install Game, Manage Games, Tool Update, Check Graphics, Manage Installs)
  on the desktop and in the menu, with their icons; only `leptron` in
  `~/.local/bin`.
- Upgrade over a Deck with `v0.3.0` or `v0.4.0-leptron-1`: the old Lepton
  entries are replaced, not duplicated; existing games still launch.
- Leptron: Tool Update, Check Graphics and Manage Installs open and work;
  Manage Installs removes an older install and keeps game data.
- Fedora AMD and Fedora Intel (experimental desktop): install with
  `--install-profile local-desktop`; Check Graphics reports the expected
  driver; one library game launches and keeps its saves.

**B. Library location**
- First Install Game with the default `~/Android_Library`.
- Another folder on an ext4 SD card (`/run/media/deck/...`): created, used,
  survives a reboot.
- A folder with other files: "Create folder inside", then "Use this folder"
  after the warning; the files are unchanged.
- An exFAT (or FAT32) card: refused with the ext4 message; nothing created.
- The SD card's top folder (`/run/media/deck/<card>`), picked in Install
  Game: it offers "Create folder inside"; accepting creates
  `<card>/Android_Library` and uses it; "Choose another folder" returns to
  the location choice with nothing created. Try an empty card and one with
  files. `leptron init --path /run/media/deck/<card> --yes` is refused and
  names `.../Android_Library`.
- A library already at a card's top folder (made with an earlier bundle):
  `leptron status` and `list` show only its apps (not the card's other
  folders), games launch, `leptron forget` works; nothing is moved.
- Card removed: library games stop with the reconnect message; legacy games,
  Steam games and Google Play start; reinsert and play.

**C. Install Game, one Steam account (touch only, no keyboard)**
- New APK and new APKM: installed, named, "exit Steam", shortcut in Gaming
  Mode; first launch installs; delete the downloaded file and launch again.
- `leptron list` and `leptron info` show the games; `leptron run` launches a
  separate standalone profile (its saves separate from Steam's).
- The same file again: "Add to Steam" says it is already in Steam; nothing
  duplicated.
- A newer version through Install Game, then another through `leptron
  update`: staged, installed on the next Steam launch, saves kept; the Steam
  AppID, artwork, controller layout and launch options unchanged.
- An older version: refused, nothing changed.
- Cancel at the name, and at "Steam is closed": the game stays in the
  library and Install Game says how to add it later.
- Tap "Steam is closed" with Steam still running: refused, Steam unchanged.

**D. Several Steam accounts (issue #43)**
- Two signed-in accounts: the list shows both names and IDs; add a game for
  the second account only; it appears only there. Cancel the list: nothing
  changes. The same game for the other account: a second shortcut there.
- Two accounts with the same profile name, if available.
- Google Play (GApps candidate): the account list, then the add and artwork
  import for the chosen account.

**E. Recovery**
- Interrupted Android installation (Stop during the first launch after an
  update): the next launch completes it with the data kept.
- Interrupted library file update: power off (or kill `leptron`) while a
  promoted update replaces the library APK; the next launch from Steam
  finishes it and plays the new version.
- Reset from Steam, library game (disposable saves): add
  `LEPTON_RESET_APP_DATA=true %command%` in Gaming Mode and launch. The
  game starts with fresh data and installs again from the library. When it
  closes, a "game data was reset" message asks to remove the option. The
  library APK (and splits of an `.apkm`), OBBs, Container Storage, the Steam
  AppID, artwork and controller layout are unchanged. `leptron info` shows
  the profile installed again. Launch again with the option still set: reset
  again. Remove it: saves now persist. Repeat once from Desktop Mode.
- The same reset with the game running from another session (SSH), and with
  the library's SD card removed: refused, nothing deleted, a popup says why.
- A refused profile (another tool's fingerprint): follow the popup's reset
  advice; the game starts with the new tool.

**F. Legacy and other routes**
- A shortcut made by an earlier version straight to a downloaded APK still
  launches with its saves; nothing in it was changed.
- A Steam-distributed Android app (if available) launches.
- Google Play (GApps candidate): sign-in, an installed game, Container
  Storage; not imported into the library.

**G. Desktop PCs (Fedora, experimental)**
- KDE Plasma (kdialog) and GNOME (zenity): Install Game end to end,
  including the account list with two accounts.

## Profile and library management

Part of this release (PR #45 and #46):
`leptron profiles list|info|reset|remove|clean`, `uninstall
--remove-profiles|--remove-shortcuts|--remove-artwork|--purge`,
`remove-from-steam`, `library reset|remove [--path]`, `list --json`, sizes in
`status --json`, and **Leptron: Manage Games**. The design is in
[android-library.md](compat_tool/android-library.md#profiles-uninstalling-and-cleaning-up).

| Area | Automated coverage |
| --- | --- |
| Discovery, types, orphans, IDs, multiple Steam libraries, damaged metadata, look-alikes, unreadable shortcuts | `test-profile-management.py` (`DiscoveryTests`) |
| Reset, remove, shared Google Play, running/mounted/starting profiles, symlinks, orphans, unavailable library and SD card, interrupted removal, changed plans | `test-profile-management.py` (`ProfileOperationTests`) |
| Default uninstall unchanged, purge with renamed shortcuts and two accounts, artwork, damaged apps, `remove-from-steam` | `test-profile-management.py` (`UninstallTests`) |
| Library reset/remove, SD card top-folder library (old receipts, forgotten, `--path`), Container Storage, dry runs change nothing | `test-profile-management.py` (`LibraryTests`) |
| Shortcut removal and renumbering, artwork scope; no tool cleans up automatically | `test-profile-management.py` |
| The GUI end to end (zenity and kdialog), cancel, shared profile, ambiguous folders, Steam running | `test-manage-games-gui.py` |
| Receipts record their library | `test-android-library.py` |
| Menu entry, link and packaging | `test-deploy-packaging.sh` |
| Clean-slate script uses the same identification | `test-deck-clean-slate.sh` |

**H. Managing games and profiles (Steam Deck, disposable data)**
- Upgrade: **Leptron: Manage Games** appears once on the desktop and in the
  menu, opens by touch in Desktop Mode, and disappears when Manage Installs
  removes the last install. No profile is changed by the upgrade.
- Icons: Manage Games has the plain Leptron icon; Install Game (+), Tool
  Update (arrows), Manage Installs (spanner) and Check Graphics (display)
  have their badges, in the menu and on the desktop, after a fresh install
  and after upgrading over the previous test bundle.
- Installed games: sizes and states shown; details match `leptron info`.
- Reset a game started from Steam: confirmation lists `baked`, `internal` and
  `external/Android` and keeps the shortcut and shared files; the next
  Gaming Mode launch installs it again with fresh data; the Steam AppID,
  artwork and controller layout are unchanged.
- Remove a profile, then launch from the shortcut: a new empty profile.
- Remove Steam shortcut and Uninstall with Steam running: asked to exit
  Steam; nothing changed until it is closed; afterwards the shortcut is
  gone in Gaming Mode.
- Completely remove a game that has a Steam profile, a `leptron run`
  profile and custom artwork: everything listed goes; another game's
  artwork and shortcuts stay; Steam starts normally.
- While a game runs (Gaming Mode), try reset/remove from Desktop Mode or
  over SSH: refused as running; nothing changed.
- Delete a shortcut in Steam, then "Find and clean orphaned profiles": only
  that profile is offered. Google Play's profile (GApps) is listed as
  shared, never offered by clean, and asks twice to delete.
- Library on an SD card: remove the card; profiles show "library not
  connected" and nothing is offered by clean; reinsert; normal again.
- A library at a card's top folder made with `v0.4.0-leptron-1` (games
  installed, a Steam game on the same card): **Remove the library**; the
  card's `steamapps` and other files stay, the Steam game still launches,
  Container Storage is kept; then a new library at `<card>/Android_Library`.
- Power off during a large Remove completely (a game with a big profile):
  after reboot the profile shows "removal interrupted"; clean finishes it.
- `podman ps -a` before and after: only stopped containers of removed
  profiles disappear; nothing else changes.
- Stale data from earlier versions (keep a copy of `compatdata` first):
  profiles of games tested with `v0.1`-`v0.3` alphas or Valve's Lepton
  appear with their package; leftovers whose shortcut is gone are offered
  by "Find and clean". Folders marked "needs your check" show why; **Open
  the folder** opens Dolphin there; **Delete it anyway** warns, lists only
  Lepton's folders, and keeps any other file. A compatdata folder that
  also has a Proton prefix shows "NOT SAFE TO DELETE" and offers no
  deletion.
- **Delete several profiles…**: tick five or more stale profiles,
  including one needing a check; one warning, one list, one confirmation;
  only those go. A running game, Google Play and unsafe folders are not
  offered.

**I. Tool Update and the beta (after the draft release exists, before publishing)**
- On a Deck with `v0.3.0-alpha` installed, open its **Tool Update** (version 3):
  the draft is not offered. After publishing as a prerelease, it lists
  `v0.4.0-beta.1` first, preselected, and offers it as the update of the
  alpha install. Installing replaces Tool Update with version 4 (title
  "Leptron: Tool Update", "Install the latest prerelease (beta)").
- Afterwards, installing the `v0.3.0-alpha` bundle again (alongside) keeps
  Tool Update at version 4.
- Automated so far (2026-12-01): the `v0.3.0-alpha` manager code, given a
  release list with `v0.2.0-alpha`, `v0.3.0-alpha` and `v0.4.0-beta.1`,
  discovered all three, preselected `v0.4.0-beta.1`, offered it as the update
  of both alpha installs, and expects the same asset names as this release's
  tooling. Its installer arguments (`--new`, `--into`, `--steam-compat`,
  `--pause`) are still accepted.

**J. GApps bundle (one you built yourself; Google files never go into the base release)**
- Customise the beta.1 base bundle into a GApps bundle (`lepton-customize`)
  and install it beside the base install: four entries named **Leptron: Add
  Google Game / Google Sign-in / Add Google Play to Steam / Google Play
  Artwork (<bundle>)**, with the G icons, on the desktop and in the menu; the
  base install's five entries keep their Leptron icons.
- Install it again (update): still four Google entries, not eight.
- Install a second GApps bundle: its four entries are added, named with its
  bundle. Remove one with Manage Installs: only its entries go.
- Install a GApps bundle made before beta.1: generic icons on its Google
  entries, no errors.
- With the GApps tool selected, a library game installs and plays from
  Steam; Container Storage is visible in it and in Google Play.
- Manage Games: Google Play is listed as SHARED, never offered by "Find and
  clean" or "Delete several profiles", and asks a second time before reset
  or delete. A game added with Add Google Game is listed as a Google game;
  reset keeps it in Google Sign-in's list; delete removes it from there.
- Existing Google Play and Add Google Game shortcuts after upgrading: the
  same AppIDs, artwork and saves; the sign-in is kept when the runtime
  fingerprint is unchanged.

**K. `leptron run` profiles in the library (Deck and one desktop)**
- With the library in `~/Android_Library`: `leptron run <game>` creates
  `~/Android_Library/compatdata/<package>`; play, quit, run again: saves
  kept. `leptron apply` after `leptron update` updates that same profile
  (check `leptron info`: one standalone receipt).
- Library on an ext4 SD card in a folder with a space: the same; remove the
  card: `leptron run` stops with the reconnect message; Manage Games no
  longer lists that profile and offers nothing for it; reinsert.
- A Deck with a `leptron run` profile from beta.0 in
  `~/.local/share/lepton-compat-data/<package>`: `leptron run` says it is
  using the existing profile and the saves are there; nothing is created in
  the library. Remove that profile's receipt by hand (disposable copy):
  `leptron run` stops with the two `--data-root` choices.
- `leptron run <game> --data-root ~/elsewhere`: uses `~/elsewhere/<package>`.
- Manage Games: the profile shows as `leptron run`, with its size; reset and
  delete work; "Find and clean" offers it after `leptron uninstall` of the
  game; the library page shows "leptron run data". Reset and remove the
  library: `compatdata` goes only when empty.
- Shared folders and Container Storage visible in a `leptron run` game whose
  profile is in the library; `LEPTON_SHARED_FOLDERS` naming the library is
  refused.
- Steam shortcuts and their `compatdata` are unchanged throughout.
