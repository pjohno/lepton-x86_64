# Leptron {{VERSION}}

**Run Android games and applications on Linux.**

**Beta.** Leptron is an independent community project that runs Android 14
games and apps (APK and APKM) on x86_64 Linux, from Steam or with the
`leptron` command. It builds on Valve's Lepton, installed as a Steam
compatibility tool, and on Waydroid. It is not affiliated with or endorsed by
Valve. This is the first beta: the Steam Deck is the main target, and
desktop Linux and the features marked experimental below are still
experimental.

- Version: `{{VERSION}}`
- Source commit: `{{COMMIT}}`
- Released: {{DATE}}
- Release files: {{AUTHENTICATION}}

## Supported hardware

**Steam Deck** (SteamOS) is the main target. **Desktop PCs** with a Wayland
desktop can install this release; desktop use is experimental (tested on
Fedora GNOME and KDE Plasma, with mouse and keyboard input). **Fedora and
other SELinux-enforcing systems** need a one-time SELinux policy module, or
Android never finishes starting: see
[one-time SELinux setup](https://github.com/pjohno/lepton-x86_64/blob/{{COMMIT}}/compat_tool/LOCAL-DESKTOP.md#one-time-selinux-setup-fedora).

Steam Deck / AMD RADV is the established hardware-accelerated path. Intel
Gen9 (Skylake) and newer have experimental ANV/Iris support **only in bundles
containing `vendor/lib64/hw/vulkan.intel.so`**. The launcher selects AMD
first, then Intel, with `LEPTON_VULKAN_DRIVER=radeon|intel` overrides.
Unsupported GPUs can try slow software rendering: install with
`--allow-non-amd` and launch with `LEPTON_FORCE_SOFTWARE=true %command%`.

## Install

**First time** (Steam Deck, Desktop Mode):

1. Download these three files into the same folder (for example `Downloads`):
   - `lepton-x86_64-{{VERSION}}.tar.gz`
   - `lepton-x86_64-{{VERSION}}.tar.gz.sha256`
   - `lepton-x86_64-{{VERSION}}.install.sh`
2. Run the installer. In Dolphin, right-click an empty part of that folder,
   choose **Open Terminal Here**, and enter:

   ```
   bash lepton-x86_64-{{VERSION}}.install.sh
   ```

The installer needs an internet connection; it doesn't need root or a password.

**From an earlier version:** open **Lepton: Install / Update / Repair** (from
v0.3.0-alpha and earlier) or **Leptron: Tool Update**. It offers this beta as
the update of an alpha install. Your games and their saves are kept (see
"Game data" below). The new desktop entries replace the old ones.

Then add games with **Leptron: Install Game**. See
[INSTALL-STEAM-DECK.md](https://github.com/pjohno/lepton-x86_64/blob/{{COMMIT}}/INSTALL-STEAM-DECK.md)
for details, including installing by double-click.

## What's included

- **Included:** the Android 14 (x86_64) image, the Lepton compatibility tool,
  the Steam integration, the `leptron` command and five desktop utilities:
  **Leptron: Install Game**, **Manage Games**, **Tool Update**, **Check
  Graphics** and **Manage Installs**.
- **Downloaded during installation:** Google's Android Debug Bridge (adb). The
  installer downloads the official Platform-Tools from Google and checks the
  pinned version and SHA256. adb is not redistributed here.
- **Not included:** Google apps (GApps), ARM64 NDK translation and Widevine
  DRM. They need Google files that each user prepares and adds locally
  ([GAPPS.md](https://github.com/pjohno/lepton-x86_64/blob/{{COMMIT}}/GAPPS.md),
  [CUSTOMIZING.md](https://github.com/pjohno/lepton-x86_64/blob/{{COMMIT}}/CUSTOMIZING.md)).
  Such locally customised bundles are not published or supported releases.
  Notes below that mention ARM64 games, Google Play or Widevine apply only to
  them.

## Changes since v0.3.0-alpha

**Leptron.** The project is now called Leptron, with a new icon and logo.
The desktop and menu entries are **Leptron: Install Game**, **Manage Games**,
**Tool Update**, **Check Graphics** and **Manage Installs**, each with its
own icon; upgrading replaces the old "Lepton: …" entries. The Steam
compatibility tool keeps the name Lepton.

**The Android Library: one place for your sideloaded games.**
- **Install Game and `leptron` install into it.** Both install APK and APKM
  files into the Android Library: `~/Android_Library`, or a folder you choose
  the first time, such as one on an ext4 SD card. Steam shortcuts point to
  the library's copy, so the downloaded file is no longer needed.
- **Native installation, data kept on update.** Android installs each game
  natively, checks its signature, and keeps its data when it is updated. A
  newer file (in Install Game, or `leptron update`) is staged and installed
  on the next launch. A refused update or an older file changes nothing.
- **No Java or Android SDK.** APK details come from the bundled extractor.
- **One command.** `leptron` is the only command added to your `PATH`:
  `install`, `update`, `run` (play without Steam, in a separate profile),
  `add-to-steam`, `list`, `info`, `status`, `uninstall`, `profiles`,
  `library` and more (`leptron --help`).
- **Safe library locations.** A folder that already holds files becomes the
  library only after you confirm, and its files are kept. FAT32, exFAT and
  NTFS drives are refused before anything is created. A new library at a
  drive's top folder is refused, with `<drive>/Android_Library` offered
  instead.
- **SD cards.** A library on a removed card is reported as not connected.
  Its games stop with a message and nothing is created at the empty mount
  point. Other games, Steam games and Google Play still start.
- **Interruptions recovered.** An update interrupted while the library's
  files were being replaced, or while Android was installing, is finished by
  the next launch.
- **`leptron run` keeps its data in the library.** A game played with
  `leptron run` (no Steam) keeps its Android profile in the library's
  `compatdata/<package>` folder, so it moves with the library, for example
  to an SD card. A profile from an earlier version, in
  `~/.local/share/lepton-compat-data`, keeps being used where it is when it
  belongs to the library; nothing is moved. Steam games keep their data in
  Steam's folders, as before.
- **ARM64 games** (in bundles with NDK translation you build yourself): the
  library's ARM64 apps are prepared for translation after every
  installation and update.

**Managing games and storage: Leptron: Manage Games.** A touch-friendly
tool, also available as `leptron` commands:
- **Installed games:** sizes and states; reset a game's data, remove a
  profile or its Steam shortcut, uninstall it (keeping its saves), or remove
  it completely with its artwork.
- **Android profiles:** every Lepton profile, including those of earlier
  versions. Open a profile's folder, reset or delete it, delete several at
  once, or find and clean orphaned profiles (shortcut deleted, app
  uninstalled).
  - **Needs your check:** a folder Lepton cannot be sure about. It is never
    deleted automatically, only with "Delete it anyway" after a warning.
  - **Not safe to delete:** Proton files, links, or an unreadable folder.
    Never deleted.
- **Android Library:** reset or remove the library (Container Storage is
  kept unless you ask), forget it, or move to a new location.
- **Every deletion asks first.** It shows what will be deleted and kept and
  the space freed, then asks. Running games, mounted data and Steam's own
  files are never touched. Steam shortcuts are changed only while Steam is
  closed.

**Resetting a game.** `LEPTON_RESET_APP_DATA=true %command%` in a game's
launch options now works for library games too, in Gaming Mode and Desktop
Mode. It deletes the same data as **Reset game data** in Manage Games, and
keeps the game, its shortcut and your shared files. A message when the game
closes reminds you to remove the option: while it is set, every launch
resets the game again.

**Shared folders and Container Storage.**
- **Nothing shared unless asked:** no host folder is shared by default.
  `LEPTON_SHARED_FOLDERS` names the folders a game sees, each read-only
  unless it ends in `:rw` (`LEPTON_SHARED_FOLDERS="Pictures,Documents:rw"`).
  Clear popups explain a folder that can't be shared.
- **Android's own folders kept:** Documents, Downloads, Videos, Music and
  Pictures appear as `Shared` inside Android's own folder of that kind
  (`Pictures/Shared`), so screenshots and files games save stay in the
  profile, and read-only folders keep working thumbnails.
- **Gallery and music apps:** Android now indexes shared storage and shared
  folders ([#64](https://github.com/pjohno/lepton-x86_64/issues/64)). The
  first launch with many files takes longer (about 70 s for 20,000 files),
  later launches a few seconds.
- **Container Storage:** no longer shared automatically; an existing folder
  and its files are kept. Share it explicitly with
  `LEPTON_SHARED_FOLDERS="Container Storage=~/Android_Library/Container Storage"`.

**Several Steam accounts on one computer**
([#43](https://github.com/pjohno/lepton-x86_64/issues/43)). Install Game no
longer fails with "Found 3 Steam users". With more than one account it shows
a tap-only list of them; with one it uses it. `leptron add-to-steam` lists
the accounts and the option to choose one.

**Video and audio.**
- **Hardware video decoding (experimental, off by default).**
  `LEPTON_VIDEO_HWACCEL=true` in an app's launch options decodes H.264, HEVC
  (including Main10), VP9 and, on AMD, AV1 on the GPU through VA-API. The
  GPU writes frames straight into Android's buffers. 4K60 10-bit HEVC played
  at full rate in VLC on the tested Intel, AMD and Steam Deck GPUs.
- **Intel media audio** (music and video apps) works without access to the
  host's DMA-BUF heap, and no longer drops out every few seconds
  ([#30](https://github.com/pjohno/lepton-x86_64/issues/30)).
- **Opus audio** is decoded in floating point on x86_64, so loud music no
  longer crackles.

**GApps bundles you build yourself.**
- **Renamed entries:** the Google entries are now **Leptron: Add Google Game**,
  **Leptron: Google Sign-in**, **Leptron: Add Google Play to Steam** and
  **Leptron: Google Play Artwork**. Each keeps its bundle name, and each has
  a Leptron icon with a G and the tool's badge.
- **Customised bundles keep the icons:** a bundle customised from this
  release keeps the Leptron icons; earlier customised bundles lost them.
- **Google games in Manage Games:** games added with Add Google Game are
  listed as Google games and can be reset or deleted there.
- **Shared Google Play profile:** it is never cleaned up automatically, and
  resetting or deleting it asks a second time.

**Building and recovery** (for people building their own bundles).
- `prepare-x86_64.sh --add-projects` adds new Android projects to an
  existing checkout, and a reset restores missing ones.
- Incremental image builds accept the hardware composer patches.
- Customising refuses stage folders with a default ACL before doing
  anything.
- Launcher-only repackaging of a validated stage is documented
  (RELEASING.md).

## Game data, earlier versions and limitations

- **Earlier shortcuts keep working.** Steam shortcuts that earlier versions
  made straight to a downloaded APK still launch, with their saves. Leptron
  never changes or deletes them, and no longer creates new ones. There is no
  migration: installing such a game into the library gives it a new
  shortcut and a new, separate Android profile, so its earlier saves stay
  with the old shortcut.
- **Runtime fingerprints.** Each profile records the Android runtime (image
  and sysbake) that created it. A tool with a different runtime stops with a
  message naming the tool that created the data, and never changes or resets
  it. Select that tool in the game's Properties > Compatibility, or reset the
  game's data. Profiles made by v0.3.0-alpha are refused by this release
  unless both use the same Android runtime.
  <!-- Maintainer: replace the last sentence with the result of comparing this bundle's fingerprint with v0.3.0-alpha's (they differ whenever the image was rebuilt). -->
- **Game compatibility varies:** many games work, some don't, and some need
  Google services or ARM64 translation, which this release does not include.
- **Video:** Android's software decoders are the default. Hardware decoding
  is opt-in and experimental:
  - HDR is shown as SDR;
  - 4K60 is not guaranteed on other hardware or while a game loads the GPU;
  - it has been tested with VLC, not with other apps.
  Playback in apps such as YouTube is not established, and Widevine (in
  customised bundles) does not guarantee playback.
- **Add Google Game bypasses the Android Library** (GApps bundles you build
  yourself): such games keep their own profile and are updated through the
  Play Store or by adding the newer file again, not with `leptron update`.
- **Steam's Stop button** gives the game a few seconds to save before Android
  shuts down. A game that only saves at certain points can still lose
  progress since its last save; close the game from inside the game.
- **Desktop PCs** are experimental: only Fedora GNOME and KDE Plasma on
  Wayland have been tested. X11 is not supported, and SELinux-enforcing
  systems need the policy module (see Supported hardware).
- **Controller hotplug** (`LEPTON_GAMEPAD_HOTPLUG=true`) is experimental and
  gives Android access to all input devices.

<!-- Maintainer: check the image facts above against the bundle's tools/IMAGE-PROVENANCE.txt (patches 0014-0030 must be in the image for the video and audio notes), record the hardware results in the pull request, and empty "Changes since" after publishing. -->
